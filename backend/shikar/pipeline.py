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

# mom4（4 周价格动量）的日历窗口：基准期与当期的天数差必须落在 [14, 42] 天，
# 理想值为 28 天。超出窗口宁可不给值，也不拿数月/数年前的价格冒充「近月」。
TARGET_MOM4_DAYS = 28
MIN_MOM4_DAYS = 14
MAX_MOM4_DAYS = 42


def _parse_week(week: object) -> Optional[date]:
    """把 ``YYYY-Www`` / ``YYYY-MM`` 解析为日期（用于跨度与缺口判定）。

    与 ``scripts/build_db.py`` 的 ``parse_week`` 保持一致；不可解析返回 ``None``。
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
    """把升序期次按「相邻缺口 > ``max_gap_days``」切成若干连续段，返回最长的一段。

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

    三条门槛：期数 ≥ ``min_periods``、首末跨度 ≥ ``min_span_days``、
    相邻缺口 ≤ ``max_gap_days``。

    ``longest_segment=True``（默认）时，先在「相邻缺口 > ``max_gap_days``」处
    把期次切成连续段，再对**最长的一段**应用三条门槛。这样跨年的孤立点
    （如 2019-02 与 2026 之间隔 6.75 年）不会把整条序列判死——它只是把
    序列切成了两段，取信息量最大的那段（docs/45 P1-3）。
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


def _mom4_by_calendar(
    series: Sequence[Mapping[str, object]],
    prices: Sequence[Optional[float]],
    *,
    min_days: int = MIN_MOM4_DAYS,
    max_days: int = MAX_MOM4_DAYS,
    target_days: int = TARGET_MOM4_DAYS,
) -> list[Optional[float]]:
    """按**日历差**计算 4 周价格动量 ``price_t / price_base - 1``。

    与旧的「取索引 ``i-4``」不同，本实现找的是**日历上**距离当前期次约
    ``target_days``（默认 28 天）的最近一期，且该基准必须落在
    ``[min_days, max_days]`` 天内：

    * 找不到落在窗口内的基准 → ``None``（宁可不给，也不拿几个月前的价格冒充 4 周动量）；
    * 窗口内有多期 → 取最接近 ``target_days`` 的一期；
    * 基准价为空或 0 → 跳过该候选，继续往前找（不因个别空价丢掉整行）。

    这样 ``mom4`` 的语义始终是「约 4 周前到现在的价格变化」，与前端「近月环比」
    的展示口径一致；跨年/跨源的孤立点（如 2019-02 与 2026-W48 相差 2852 天）
    不再产生荒谬值。

    :param series: 按 ``week`` 升序的指标行（每行含 ``week``）。
    :param prices: 与 ``series`` 等长的价格序列（可含 ``None``）。
    :param min_days: 基准期允许的最小天数差。
    :param max_days: 基准期允许的最大天数差。
    :param target_days: 理想天数差，用于在窗口内择优。
    :return: 与 ``prices`` 等长的 mom4 列表。
    """
    out: list[Optional[float]] = []
    for i in range(len(prices)):
        current_price = prices[i]
        current_date = _parse_week(series[i].get("week"))
        if current_price is None or current_date is None:
            out.append(None)
            continue

        best_price: Optional[float] = None
        best_diff = None
        for j in range(i - 1, -1, -1):
            base_date = _parse_week(series[j].get("week"))
            if base_date is None:
                continue
            gap = (current_date - base_date).days
            if gap < min_days:
                # 太近（同一周或相邻周），继续往前找更合适的基准。
                continue
            if gap > max_days:
                # 已经超出窗口上界：期次升序，再往前只会更远，停止。
                break
            base_price = prices[j]
            if base_price in (None, 0.0):
                continue
            diff = abs(gap - target_days)
            if best_diff is None or diff < best_diff:
                best_diff = diff
                best_price = base_price

        if best_price is None:
            out.append(None)
        else:
            out.append(current_price / best_price - 1.0)
    return out


def _percentile_series(values: Sequence[Optional[float]], window: int, min_history: int) -> list[float]:
    """对单个小区单个分项做「自身历史」百分位归一化。

    对第 ``i`` 个值，取其**截至当周（含）最近 ``window`` 条**的已有（非缺失）
    数值作为样本，调用 :func:`scoring.percentile_normalize`。当 ``values[i]``
    缺失或样本数 ``< min_history`` 时返回中性值 ``50.0``。

    :param values: 按周升序的分项原始值序列（可含 ``None``）。
    :param window: 采样窗口（最近多少条）。
    :param min_history: 最少样本数，不足则回退 ``50.0``。
    :return: 与 ``values`` 等长的 0–100 归一化值列表。
    """
    out: list[float] = []
    for i, value in enumerate(values):
        if value is None:
            out.append(50.0)
            continue
        start = max(0, i - window + 1)
        samples = [v for v in values[start : i + 1] if v is not None]
        if len(samples) < min_history:
            out.append(50.0)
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
    normalize_by_city: bool = True,
    min_mom4_days: int = MIN_MOM4_DAYS,
    max_mom4_days: int = MAX_MOM4_DAYS,
) -> int:
    """重算指定（或全部）小区的派生指标并回写数据库。

    对每个小区，按 ``week`` 升序取其全部历史行，逐行计算：

    * ``mom4`` = ``price_t / price_{t-4周} - 1``，**按日历差匹配**基准期
      （基准与当期相距 14–42 天，取最接近 28 天的一期；找不到则为 ``None``）；
    * ``absorb`` = ``vol30 / supply``（``supply`` 为空或 0 则为 ``None``）；
    * 对 ``mom4 / absorb / bargain / heat`` 四个分项各自归一化：
      ``normalize_by_city=True``（默认）时以**同城同期所有小区**的值为样本
      （PRD §6.2「城市范围内百分位」）；否则退回「小区自身历史」样本。
      样本数 ``< min_history`` 时取中性 ``50.0``；
    * **数据充分性（docs/04 §2.2）**：期数 ≥ ``min_periods``、首末跨度
      ≥ ``min_span_days``、最大缺口 ≤ ``max_gap_days``，三者全满足才继续；
      否则该小区所有期次 ``temperature=None``、``stage=None``（``mom4`` /
      ``absorb`` 仍照常写回——它们是读数，不是结论）；
    * ``temperature = scoring.compute_temperature({...}, renormalize=True)``：
      **只按可用分项**加权并重新归一化权重。生产数据长期只有 ``mom4`` 一项
      可用，若按缺失项填中性 50 的老口径，温度会恒等于 50（看起来有值，
      实际是编造的）。缺失分项传 ``None``，由打分函数按可用部分归一；
    * ``stage = scoring.classify_stage(temperature, mom4 if mom4 is not None
      else 0.0)``；
    * ``UPDATE xiaoqu_metric_weekly SET mom4=?, absorb=?, temperature=?, stage=?
      WHERE xiaoqu_id=? AND week=?``。

    分两阶段执行：先算全部小区的原始分项并建「同城同期」样本池，再统一归一化
    与打分。这样归一化的样本不受遍历顺序影响，结果可复现。

    :param conn: 已打开的 SQLite 连接。
    :param xiaoqu_ids: 待重算的小区 id 可迭代对象；``None`` 表示全部小区。
    :param weights: 可选温度权重覆盖，透传给
        :func:`scoring.compute_temperature`。
    :param window: 「自身历史」归一化的采样窗口（最近多少条），默认 52。
    :param min_history: 归一化最少样本数，默认 4。
    :param min_periods: 数据充分性：最少期数，默认 3（与 build_db 同口径）。
    :param min_span_days: 数据充分性：首末期次最小跨度（天），默认 365。
    :param max_gap_days: 数据充分性：相邻期次最大缺口（天），默认 365。
    :param normalize_by_city: 是否按「同城同期跨小区」归一化（PRD §6.2），
        默认 ``True``；``False`` 退回旧的「小区自身历史」口径。
    :param min_mom4_days: ``mom4`` 基准期的最小天数差，默认 14。
    :param max_mom4_days: ``mom4`` 基准期的最大天数差，默认 42。
    :return: 实际更新（UPDATE）的行数。
    """
    all_rows = storage.list_xiaoqu(conn)
    city_of = {r["id"]: r.get("city") for r in all_rows}
    if xiaoqu_ids is None:
        ids = [r["id"] for r in all_rows]
    else:
        ids = list(dict.fromkeys(xiaoqu_ids))

    # —— 阶段 1：算原始分项，并收集「同城同期」样本池 ——
    # prepared[xid] = {"series", "mom4s", "absorbs", "bargains", "heats", "sufficient"}
    prepared: dict[str, dict] = {}
    pools: dict[tuple[str, str], dict[str, list[float]]] = {}

    for xid in ids:
        series = storage.get_metric_series(conn, xid)
        n = len(series)
        if n == 0:
            continue

        # 数据充分性（docs/04 §2.2）：不足则温度/阶段置空，只保留读数（mom4/absorb）。
        sufficient = is_sufficient(
            [r.get("week") for r in series],
            min_periods=min_periods,
            min_span_days=min_span_days,
            max_gap_days=max_gap_days,
        )

        prices = [_safe_float(r.get("price")) for r in series]
        supplies = [_safe_float(r.get("supply")) for r in series]
        vols = [_safe_float(r.get("vol30")) for r in series]
        bargains = [_safe_float(r.get("bargain")) for r in series]
        heats = [_safe_float(r.get("heat")) for r in series]

        # mom4：4 周（28 天）价格动量，**按日历差匹配**而非「前第 4 条记录」。
        # 旧实现取索引 i-4，在稀疏/跨源序列上会退化成「相对数月甚至数年前」的变化
        # （实测最极端跨度 2852 天，跨到 2019-02），且两周数据永远算不出。
        mom4s: list[Optional[float]] = _mom4_by_calendar(
            series, prices, min_days=min_mom4_days, max_days=max_mom4_days
        )

        # absorb：vol30 / supply（supply 空或 0 时为 None）。
        absorbs: list[Optional[float]] = []
        for i in range(n):
            v = vols[i]
            s = supplies[i]
            if v is None or s is None or s == 0.0:
                absorbs.append(None)
            else:
                absorbs.append(v / s)

        prepared[xid] = {
            "series": series,
            "mom4s": mom4s,
            "absorbs": absorbs,
            "bargains": bargains,
            "heats": heats,
            "sufficient": sufficient,
        }

        if normalize_by_city:
            city = city_of.get(xid)
            if city is None:
                continue
            for i, row in enumerate(series):
                week = row.get("week")
                if week is None:
                    continue
                bucket = pools.setdefault(
                    (city, week),
                    {"mom4": [], "absorb": [], "bargain": [], "heat": []},
                )
                for name, values in (
                    ("mom4", mom4s), ("absorb", absorbs),
                    ("bargain", bargains), ("heat", heats),
                ):
                    value = values[i]
                    if value is not None:
                        bucket[name].append(value)

    # —— 阶段 2：归一化 + 打分 + 回写 ——
    updated = 0
    for xid, data in prepared.items():
        series = data["series"]
        mom4s = data["mom4s"]
        absorbs = data["absorbs"]
        sufficient = data["sufficient"]
        city = city_of.get(xid)

        if normalize_by_city and city is not None:
            n_mom4 = _percentile_by_city(series, mom4s, pools, city, "mom4", min_history)
            n_absorb = _percentile_by_city(series, absorbs, pools, city, "absorb", min_history)
            n_bargain = _percentile_by_city(series, data["bargains"], pools, city, "bargain", min_history)
            n_heat = _percentile_by_city(series, data["heats"], pools, city, "heat", min_history)
        else:
            # 退回「小区自身历史」样本（旧口径，供测试与对照）。
            n_mom4 = _percentile_series(mom4s, window, min_history)
            n_absorb = _percentile_series(absorbs, window, min_history)
            n_bargain = _percentile_series(data["bargains"], window, min_history)
            n_heat = _percentile_series(data["heats"], window, min_history)

        for i, row in enumerate(series):
            mom4_val = mom4s[i]
            temperature = None
            stage = None
            if sufficient:
                temperature = scoring.compute_temperature(
                    {
                        # 缺失分项传 None：由 renormalize 只聚合可用项。
                        "mom4": _maybe_none(n_mom4[i], mom4s[i]),
                        "absorb": _maybe_none(n_absorb[i], absorbs[i]),
                        "bargain": _maybe_none(n_bargain[i], data["bargains"][i]),
                        "heat": _maybe_none(n_heat[i], data["heats"][i]),
                    },
                    weights,
                    renormalize=True,
                )
                # 四项全缺时 compute_temperature 返回 None（无数据），
                # 该期次不给阶段——阶段必须由真实温度推出，不能凭空判定。
                if temperature is not None:
                    stage = scoring.classify_stage(
                        temperature, mom4_val if mom4_val is not None else 0.0
                    )

            cur = conn.execute(
                "UPDATE xiaoqu_metric_weekly "
                "SET mom4 = ?, absorb = ?, temperature = ?, stage = ? "
                "WHERE xiaoqu_id = ? AND week = ?",
                (mom4_val, absorbs[i], temperature, stage, xid, row["week"]),
            )
            updated += cur.rowcount

    conn.commit()
    return updated


def _maybe_none(normalized: float, raw: Optional[float]) -> Optional[float]:
    """原始分项缺失时返回 ``None``（供权重重归一化排除该分项）。

    归一化序列对缺失值会填中性 ``50.0``；但打分时需要区分「真的中性」与
    「没有数据」，否则缺失项会按 50 参与加权、把温度拽向中性。
    """
    return None if raw is None else normalized


def _percentile_by_city(
    series: Sequence[Mapping[str, object]],
    values: Sequence[Optional[float]],
    pools: Mapping[tuple[str, str], Mapping[str, Sequence[float]]],
    city: str,
    name: str,
    min_history: int,
) -> list[float]:
    """按「同城同期跨小区」样本做百分位归一化（PRD §6.2）。

    对第 ``i`` 期，取该城市在**同一期次**上所有小区的该分项值作为样本；
    样本数 ``< min_history`` 时回退中性 ``50.0``（与旧口径一致）。

    :param series: 该小区的指标行（含 ``week``）。
    :param values: 该小区的原始分项序列。
    :param pools: ``(city, week) -> {分项: [值...]}`` 样本池。
    :param city: 该小区所属城市。
    :param name: 分项名（``mom4`` / ``absorb`` / ``bargain`` / ``heat``）。
    :param min_history: 最少样本数。
    :return: 与 ``values`` 等长的 0–100 归一化值列表。
    """
    out: list[float] = []
    for i, value in enumerate(values):
        if value is None:
            out.append(50.0)
            continue
        week = series[i].get("week")
        samples = pools.get((city, week), {}).get(name, [])
        if len(samples) < min_history:
            out.append(50.0)
            continue
        out.append(scoring.percentile_normalize(value, samples))
    return out
