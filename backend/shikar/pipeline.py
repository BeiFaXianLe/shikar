"""shikar 计算管线：把来源记录入库并计算温度 / 阶段等派生指标。

实现来源：``docs/03-PRD.md`` 第 6 节「指标与算法定义」，本单为「计算管线」：

* :func:`ingest` —— 把来源产出的 :class:`~shikar.sources.base.MetricRecord`
  写入库（小区主数据 + 周度指标），随后对受影响小区调用 :func:`recompute`；
* :func:`recompute` —— 对指定（或全部）小区按周升序重算 ``mom4`` /
  ``absorb`` / ``temperature`` / ``stage``，并回写。

设计原则：

* **仅用 Python 标准库**：只依赖 ``sqlite3`` / ``typing`` / ``math`` 等，不引入
  任何第三方包；
* **连接即用**：所有函数接收外部传入的 ``sqlite3.Connection``，不持有全局状态；
* **幂等**：写入走 ``storage.upsert_xiaoqu`` / ``storage.upsert_metric``
  （``ON CONFLICT ... DO UPDATE``），``recompute`` 只做 UPDATE，重复执行不产生
  重复行。

归一化说明（PRD §6.2）：百分位归一化思想遵循 §6.2，但 **MVP 阶段以「小区自身
历史」为样本**（每个小区各指标取截至当周最近 ``window`` 条已有数值），城市内跨
小区方案待数据充足再切换。这一点同样体现在 :func:`_normalize_series` 与
:func:`recompute` 的 docstring 中。

**缺失分项不记中性 50 分**（docs/45 报告 P0-1）：样本不足或原始值缺失的分项在
归一化后返回 ``None``，不参与温度加权；温度只对可用分项按权重重归一化。
"""

from __future__ import annotations

import math
import sqlite3
from datetime import date
from typing import Iterable, Mapping, Optional, Sequence

from shikar import scoring, storage  # noqa: F401  (storage 供直接调用)
from shikar.sources.base import MetricRecord

__all__ = ["ingest", "recompute"]

# 分项名称（与 storage 列名、scoring.compute_temperature 的入参键一致）。
_SUBSCORES: tuple[str, ...] = ("mom4", "absorb", "bargain", "heat")

# 数据充分性门槛（docs/04 §2.2/§2.4，与 scripts/build_db.py 的 sufficient() 同口径）：
# 期数 >= 3、首末跨度 >= 365 天、最大相邻缺口 <= 365 天，三者全满足才给温度/阶段。
MIN_PERIODS = 3
MIN_SPAN_DAYS = 365
MAX_GAP_DAYS = 365

# mom4（4 周价格动量）的日历对齐窗口：目标「4 周前」= 28 天，允许 ±7 天匹配期次。
# 窗口内取不到历史期次时 ``mom4 = None``——旧实现取「前第 4 条记录」，在月粒度 / 跨
# 2019 的稀疏序列里会变成「相隔 100 天到 7 年」，口径错误（docs/45 报告 P0-2）。
MOM4_TARGET_DAYS = 28
MOM4_TOLERANCE_DAYS = 7


def _parse_week(week: object) -> Optional[date]:
    """把 ``YYYY-Www`` / ``YYYY-MM`` 解析为日期（用于跨度与缺口判定）。

    与 ``scripts/build_db.py`` / ``scripts/ingest_history.py`` 写入的周次格式保持一致；
    不可解析返回 ``None``。
    """
    if not week:
        return None
    s = str(week)
    try:
        if "-W" in s:
            y, w = s.split("-W", 1)
            return date.fromisocalendar(int(y), int(w), 1)
        if "-" in s:
            y, m = s.split("-")[:2]
            return date(int(y), int(m), 1)
    except (TypeError, ValueError):
        return None
    return None


def _longest_continuous_segment(
    dates: Sequence[date],
    max_gap_days: int = MAX_GAP_DAYS,
) -> list[date]:
    """把升序期次按「相邻缺口 > ``max_gap_days``」切成连续段，返回最长的一段。

    用途：2019-02 与 2025-11 之间隔了 6.75 年，若按整条序列判缺口，该小区会因
    这个孤立点被判「数据不足」——而它 2025-11 之后的期次其实连续且充足
    （docs/45 P1-3）。按最长连续段判定，才反映「最近这段可用数据」的真实质量。

    :param dates: 升序去重的期次日期。
    :param max_gap_days: 相邻期次允许的最大缺口（天），超过即切段。
    :return: 最长连续段的日期列表（空输入返回空列表）。
    """
    if not dates:
        return []
    segments: list[list[date]] = []
    current: list[date] = [dates[0]]
    for d in dates[1:]:
        if (d - current[-1]).days <= max_gap_days:
            current.append(d)
        else:
            segments.append(current)
            current = [d]
    segments.append(current)
    return max(segments, key=len)


def is_sufficient(
    weeks: Iterable[object],
    *,
    min_periods: int = MIN_PERIODS,
    min_span_days: int = MIN_SPAN_DAYS,
    max_gap_days: int = MAX_GAP_DAYS,
    longest_segment: bool = True,
) -> bool:
    """判断某小区的期次是否足以给出温度/阶段（docs/04 §2.2）。

    ``longest_segment=True``（默认）时，先在「相邻缺口 > ``max_gap_days``」处把期次
    切成连续段，再对**最长的一段**应用三条门槛：跨年的孤立点（如 2019-02 与 2026
    之间隔 6.75 年）只把序列切成两段，不再把整条序列判死（docs/45 P1-3）。
    ``False`` 时退回旧行为（对整条序列判缺口），保留给对照与回滚。

    :param weeks: 该小区的期次集合（``YYYY-Www`` / ``YYYY-MM``，可重复、可非法）。
    :param min_periods: 最少期数。
    :param min_span_days: 首末期次的最小跨度（天）。
    :param max_gap_days: 相邻期次允许的最大缺口（天）。
    :param longest_segment: 是否按最长连续段判定，默认 ``True``。
    :return: 三条门槛全部满足时为 ``True``。
    """
    dates = sorted({d for d in (_parse_week(w) for w in weeks) if d is not None})
    if longest_segment:
        dates = _longest_continuous_segment(dates, max_gap_days)
    if len(dates) < min_periods:
        return False
    if (dates[-1] - dates[0]).days < min_span_days:
        return False
    gaps = [(dates[i + 1] - dates[i]).days for i in range(len(dates) - 1)]
    if gaps and max(gaps) > max_gap_days:
        return False
    return True


def _make_xiaoqu_id(city: str, district: str, xiaoqu_name: str) -> str:
    """由城市 / 区县 / 小区名拼接稳定 id。

    格式固定为 ``f"{city}|{district}|{xiaoqu_name}"``，保证同一输入永远得到
    同一 id（幂等的前提）。

    :param city: 城市名。
    :param district: 区县名。
    :param xiaoqu_name: 小区名称。
    :return: 稳定的小区 id。
    """
    return f"{city}|{district}|{xiaoqu_name}"


def _safe_float(value: object) -> Optional[float]:
    """把任意对象转为 ``float``，``None`` 或不可转换时返回 ``None``。"""
    if value is None:
        return None
    try:
        f = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def ingest(
    conn: sqlite3.Connection,
    records: Iterable[MetricRecord],
    weights: Optional[Mapping[str, float]] = None,
    *,
    min_periods: int = MIN_PERIODS,
    min_span_days: int = MIN_SPAN_DAYS,
    max_gap_days: int = MAX_GAP_DAYS,
) -> dict:
    """把一批来源记录写入库，并重算受影响小区的派生指标。

    对每条 :class:`~shikar.sources.base.MetricRecord`：

    1. ``xiaoqu_id`` 为空（或仅空白）时，用
       ``f"{city}|{district}|{xiaoqu_name}"`` 生成稳定 id；
    2. ``storage.upsert_xiaoqu`` 写入 / 更新小区主数据（``plate``、
       ``name=xiaoqu_name`` 等）；
    3. ``storage.upsert_metric`` 写入 / 更新周度指标（``price`` / ``supply`` /
       ``vol30`` / ``bargain`` / ``heat``），``mom4`` / ``mom13`` / ``absorb`` /
       ``temperature`` / ``stage`` 先留空（由 :func:`recompute` 计算）。

    写入完成后，对本次涉及的每个 ``xiaoqu_id`` 调用 :func:`recompute` 计算派生
    指标。重复调用同一批记录是幂等的（行数不增）。

    :param conn: 已打开的 SQLite 连接（需先 ``storage.init_db``）。
    :param records: 待写入的指标记录可迭代对象。
    :param weights: 可选温度权重覆盖，透传给 :func:`recompute`。
    :return: 形如 ``{"xiaoqu": 小区数, "metrics": 指标行数}`` 的统计字典；
        其中 ``xiaoqu`` 为影响的去重小区数，``metrics`` 为写入的记录条数。
    """
    affected: dict[str, None] = {}
    metric_rows = 0

    for rec in records:
        xid = (rec.xiaoqu_id or "").strip()
        if not xid:
            xid = _make_xiaoqu_id(rec.city, rec.district, rec.xiaoqu_name)

        storage.upsert_xiaoqu(
            conn,
            {
                "id": xid,
                "city": rec.city,
                "district": rec.district,
                "plate": rec.plate,
                "name": rec.xiaoqu_name,
            },
        )

        storage.upsert_metric(
            conn,
            {
                "xiaoqu_id": xid,
                "week": rec.week,
                "price": rec.price,
                "supply": rec.supply,
                "vol30": rec.vol30,
                "bargain": rec.bargain,
                "heat": rec.heat,
                # 派生指标先留空，交给 recompute 计算。
                "mom4": None,
                "mom13": None,
                "absorb": None,
                "temperature": None,
                "stage": None,
            },
        )

        affected[xid] = None
        metric_rows += 1

    if affected:
        recompute(
            conn,
            xiaoqu_ids=list(affected.keys()),
            weights=weights,
            min_periods=min_periods,
            min_span_days=min_span_days,
            max_gap_days=max_gap_days,
        )

    return {"xiaoqu": len(affected), "metrics": metric_rows}


def _mom4_series(series: Sequence[Mapping[str, object]]) -> list[Optional[float]]:
    """按**日历差**计算 4 周价格动量 ``mom4 = price_t / price_{4周前} - 1``。

    对每条记录，在它之前的期次里找偏移落在 ``28±7`` 天（即 21–35 天）内的最近
    一期作为基准；多条候选取最接近 28 天的那条（并列时取更早/更老的那期，
    21 天与 35 天同为偏 7 天，结果确定、可复现）。找不到（稀疏序列、跨年缺口，
    或当期/基准价为 0 或缺失）时该条 ``mom4`` 为 ``None``，不再退化成「前第 4 条记录」。

    入参顺序必须是**时间升序**（``recompute`` 已按解析日期重排）。

    :param series: 按日期升序的指标行序列（需含 ``week`` / ``price``）。
    :return: 与 ``series`` 等长的 ``mom4`` 列表（可含 ``None``）。
    """
    dates = [_parse_week(row.get("week")) for row in series]
    prices = [_safe_float(row.get("price")) for row in series]
    lo = MOM4_TARGET_DAYS - MOM4_TOLERANCE_DAYS
    hi = MOM4_TARGET_DAYS + MOM4_TOLERANCE_DAYS

    out: list[Optional[float]] = []
    for i, d_i in enumerate(dates):
        price_i = prices[i]
        # 当期价为 0 也是缺失值：否则会算出 mom4 = -100%，把自己钉成「降温最快」。
        if d_i is None or price_i in (None, 0.0):
            out.append(None)
            continue

        best_j = -1
        best_diff: Optional[int] = None
        for j in range(i):
            d_j = dates[j]
            price_j = prices[j]
            if d_j is None or price_j in (None, 0.0):
                continue
            gap = (d_i - d_j).days
            if lo <= gap <= hi:
                diff = abs(gap - MOM4_TARGET_DAYS)
                if best_diff is None or diff < best_diff:
                    best_diff = diff
                    best_j = j

        if best_j < 0:
            out.append(None)
        else:
            out.append(price_i / prices[best_j] - 1.0)  # type: ignore[operator]
    return out


def _percentile_series(
    values: Sequence[Optional[float]], window: int, min_history: int
) -> list[Optional[float]]:
    """对单个小区单个分项做「自身历史」百分位归一化。

    对第 ``i`` 个值，取其**截至当周（含）最近 ``window`` 条**的已有（非缺失）
    数值作为样本，调用 :func:`scoring.percentile_normalize`。当 ``values[i]``
    缺失或样本数 ``< min_history`` 时返回 ``None``（**不是**中性 50）——“无法
    估计分位”与“真实处于中位数”是两件事，前者不能参与温度加权（docs/45 P0-1）。

    :param values: 按周升序的分项原始值序列（可含 ``None``）。
    :param window: 采样窗口（最近多少条）。
    :param min_history: 最少样本数，不足则不计入可用分项；低于
        :data:`scoring.MIN_HISTORY_SAMPLES` 时自动抬到该值。
    :return: 与 ``values`` 等长的 0–100 归一化值列表（不可用处为 ``None``）。
    """
    # percentile_normalize 在样本 < MIN_HISTORY_SAMPLES 时返回中性 50；若调用方传入更小
    # 的 min_history，这种「无法估计」的 50 会被当成可用分项，又回到假 50 的老问题。
    min_history = max(min_history, scoring.MIN_HISTORY_SAMPLES)
    out: list[Optional[float]] = []
    for i, value in enumerate(values):
        if value is None:
            out.append(None)
            continue
        start = max(0, i - window + 1)
        samples = [v for v in values[start : i + 1] if v is not None]
        if len(samples) < min_history:
            out.append(None)
            continue
        out.append(scoring.percentile_normalize(value, samples))
    return out


def recompute(
    conn: sqlite3.Connection,
    xiaoqu_ids: Optional[Iterable[str]] = None,
    weights: Optional[Mapping[str, float]] = None,
    window: int = 52,
    min_history: int = 4,
    min_periods: int = MIN_PERIODS,
    min_span_days: int = MIN_SPAN_DAYS,
    max_gap_days: int = MAX_GAP_DAYS,
) -> int:
    """重算指定（或全部）小区的派生指标并回写数据库。

    对每个小区，按 ``week`` 升序取其全部历史行，逐行计算：

    * ``mom4`` = ``price_t / price_{4周前} - 1``：按**日历差**找偏移在 28±7 天内
      的最近一期作为基准，找不到则为 ``None``（不再取「前第 4 条记录」）；
    * ``absorb`` = ``vol30 / supply``（``supply`` 为空或 0 则为 ``None``）；
    * 对 ``mom4 / absorb / bargain / heat`` 四个分项各自归一化：以该小区
      **截至当周（含）最近 ``window`` 条**的已有数值为样本，调用
      :func:`scoring.percentile_normalize`；``value`` 缺失或样本数
      ``< min_history`` 时归一化为 ``None``（**不是**中性 50，不参与加权）；
    * **数据充分性（docs/04 §2.2）**：期数 ≥ ``min_periods``、首末跨度
      ≥ ``min_span_days``、最大缺口 ≤ ``max_gap_days``，三者全满足才继续；
      否则该小区所有期次 ``temperature=None``、``stage=None``（``mom4`` /
      ``absorb`` 仍照常写回——它们是读数，不是结论）；
    * ``temperature = scoring.compute_temperature({可用分项})``：只传有值的分项，
      权重在可用分项上重新归一化；一个可用分项都没有时温度也置 ``None``，不编造
      50 分；
    * ``stage = scoring.classify_stage(temperature, mom4 if mom4 is not None
      else 0.0)``；
    * ``UPDATE xiaoqu_metric_weekly SET mom4=?, absorb=?, temperature=?, stage=?
      WHERE xiaoqu_id=? AND week=?``。

    归一化遵循 PRD §6.2 的百分位思想；**MVP 先以「小区自身历史」为样本**（城市
    内跨小区方案待数据充足再切换）。

    :param conn: 已打开的 SQLite 连接。
    :param xiaoqu_ids: 待重算的小区 id 可迭代对象；``None`` 表示全部小区。
    :param weights: 可选温度权重覆盖，透传给
        :func:`scoring.compute_temperature`。
    :param window: 归一化采样窗口（最近多少条），默认 52。
    :param min_history: 归一化最少样本数，默认 4。
    :param min_periods: 数据充分性：最少期数，默认 3（与 build_db 同口径）。
    :param min_span_days: 数据充分性：首末期次最小跨度（天），默认 365。
    :param max_gap_days: 数据充分性：相邻期次最大缺口（天），默认 365。
    :return: 实际更新（UPDATE）的行数。
    """
    if xiaoqu_ids is None:
        ids = [r["id"] for r in storage.list_xiaoqu(conn)]
    else:
        ids = list(dict.fromkeys(xiaoqu_ids))

    updated = 0
    for xid in ids:
        series = storage.get_metric_series(conn, xid)
        n = len(series)
        if n == 0:
            continue

        # week 的字符串序 ≠ 日期序（"2026-12" < "2026-W46"，但日期在后）：
        # 月粒度与周粒度混排时按解析日期重排，保证 mom4 与窗口归一化都在时间轴上进行。
        series.sort(key=lambda r: _parse_week(r.get("week")) or date.min)

        # 数据充分性（docs/04 §2.2）：不足则温度/阶段置空，只保留读数（mom4/absorb）。
        sufficient = is_sufficient(
            [r.get("week") for r in series],
            min_periods=min_periods,
            min_span_days=min_span_days,
            max_gap_days=max_gap_days,
        )

        supplies = [_safe_float(r.get("supply")) for r in series]
        vols = [_safe_float(r.get("vol30")) for r in series]
        bargains = [_safe_float(r.get("bargain")) for r in series]
        heats = [_safe_float(r.get("heat")) for r in series]

        # mom4：price_t / price_{4周前} - 1（按日历差对齐，见 _mom4_series）。
        mom4s = _mom4_series(series)

        # absorb：vol30 / supply（supply 空或 0 时为 None）。
        absorbs: list[Optional[float]] = []
        for i in range(n):
            v = vols[i]
            s = supplies[i]
            if v is None or s is None or s == 0.0:
                absorbs.append(None)
            else:
                absorbs.append(v / s)

        # 四个分项各自「截至当周最近 window 条」百分位归一化。
        n_mom4 = _percentile_series(mom4s, window, min_history)
        n_absorb = _percentile_series(absorbs, window, min_history)
        n_bargain = _percentile_series(bargains, window, min_history)
        n_heat = _percentile_series(heats, window, min_history)

        for i, row in enumerate(series):
            mom4_val = mom4s[i]
            # 只把有值的分项交给温度公式，缺失分项不记 50（docs/45 P0-1）。
            available = {
                "mom4": n_mom4[i],
                "absorb": n_absorb[i],
                "bargain": n_bargain[i],
                "heat": n_heat[i],
            }
            available = {k: v for k, v in available.items() if v is not None}
            if sufficient and available:
                temperature = scoring.compute_temperature(available, weights)
                stage = scoring.classify_stage(
                    temperature, mom4_val if mom4_val is not None else 0.0
                )
            else:
                # 数据不足或没有任何可用分项：不给温度，也不编造中性 50。
                temperature = None
                stage = None

            cur = conn.execute(
                "UPDATE xiaoqu_metric_weekly "
                "SET mom4 = ?, absorb = ?, temperature = ?, stage = ? "
                "WHERE xiaoqu_id = ? AND week = ?",
                (mom4_val, absorbs[i], temperature, stage, xid, row["week"]),
            )
            updated += cur.rowcount

    conn.commit()
    return updated
