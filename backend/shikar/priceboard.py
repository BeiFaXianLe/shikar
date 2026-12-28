"""房价看板单期截面聚合：按「城市（+区）+ 单一周」汇总价格、覆盖与榜单。

设计口径见 ``docs/50-需求分析-房价看板.md`` 与
``docs/51-技术方案-房价看板.md``（PRICE-DASH-01），要点：

* **只取一个期次**：所选城市中 ``week`` 最大、且至少有一条 ``price`` 非空的周；
  同一小区其他周的行一律不参与任何统计，2019 行永不进入本期截面；
* **区 / 板块归属取主数据**（``xiaoqu.district`` / ``xiaoqu.plate``），不取指标行
  ——2026-W48 源文件的 ``district`` 全为空，按指标行分组会让区对比整块为空；
* **只读、纯标准库**：仅用 ``sqlite3`` / ``statistics`` / ``typing``，不写库、不持
  有全局状态；
* **返回普通字典**，可直接 JSON 序列化，接口层不做二次加工。

聚合规则：

* 覆盖分母 ``all`` = 该范围 ``xiaoqu`` 总数；``snapshot`` = 该范围在 2026 两周
  快照中出现过的去重小区数；``n`` = 本期有指标行的小区数；
* 价格中位数 / 近月环比中位数按**小区等权**计算，缺失返回 ``None``；
* 价格带固定六档、左闭右开，0 样本档也返回；
* 区对比始终基于全城市行（不受区筛选影响），价格样本 <10 标 ``insufficient``
  并置底；空区名计入 KPI / 分布，但不进入区 / 板块排行；
* 板块榜取板块内 ``mom4`` 非空样本的中位数，样本 <10 不参与排名；涨榜只含
  >0、跌榜只含 <0，各至多 10 条，并列按板块名升序。
"""

from __future__ import annotations

import sqlite3
import statistics
from typing import Optional

__all__ = ["MIN_SAMPLE", "BANDS", "compute_price_board"]

#: 区价格 / 板块环比 / 价格分布共用的最小样本门槛。
MIN_SAMPLE = 10

#: 价格带六档：``(标签, 下界含, 上界不含)``；上界为 ``None`` 表示无上界。
BANDS: list[tuple[str, int, Optional[int]]] = [
    ("<2万", 0, 20000),
    ("2–4万", 20000, 40000),
    ("4–6万", 40000, 60000),
    ("6–8万", 60000, 80000),
    ("8–10万", 80000, 100000),
    ("≥10万", 100000, None),
]

#: 榜单最多返回的条数。
_TOP_N = 10


def _median(values: list[float]) -> Optional[float]:
    """统计中位数；空列表返回 ``None``（不做舍入，交给前端展示）。"""
    if not values:
        return None
    return statistics.median(values)


def _band_counts(prices: list[float]) -> list[dict]:
    """按六档统计价格样本数（左闭右开，0 样本档保留）。"""
    out: list[dict] = []
    for label, lo, hi in BANDS:
        if hi is None:
            n = sum(1 for p in prices if p >= lo)
        else:
            n = sum(1 for p in prices if lo <= p < hi)
        out.append({"label": label, "lo": lo, "hi": hi, "n": n})
    return out


def _count_denominators(
    conn: sqlite3.Connection, city: str, district: Optional[str]
) -> tuple[int, int]:
    """返回 ``(全库小区数 all, 2026 快照去重小区数 snapshot)``（按筛选范围）。"""
    where = ["x.city = ?"]
    params: list = [city]
    if district is not None:
        where.append("x.district = ?")
        params.append(district)
    clause = " AND ".join(where)

    all_count = int(
        conn.execute(f"SELECT COUNT(*) FROM xiaoqu x WHERE {clause}", params).fetchone()[0]
    )
    snapshot = int(
        conn.execute(
            "SELECT COUNT(DISTINCT m.xiaoqu_id) "
            "FROM xiaoqu_metric_weekly m JOIN xiaoqu x ON x.id = m.xiaoqu_id "
            f"WHERE {clause} AND m.week LIKE '2026-%'",
            params,
        ).fetchone()[0]
    )
    return all_count, snapshot


def _empty_payload(
    city: str,
    district: Optional[str],
    district_known: bool,
    all_count: int,
    snapshot: int,
) -> dict:
    """无期次时的空结构：KPI 全 ``None``、价格带六档全 0、列表为空。"""
    return {
        "city": city,
        "district": district,
        "week": None,
        "source": "fang",
        "district_known": district_known,
        "coverage": {
            "n": 0,
            "priced": 0,
            "with_mom": 0,
            "with_supply": 0,
            "snapshot": snapshot,
            "all": all_count,
        },
        "kpi": {
            "median_price": None,
            "median_mom": None,
            "supply_sum": None,
            "supply_median": None,
        },
        "bands": _band_counts([]),
        "districts": [],
        "plates": {
            "min_sample": MIN_SAMPLE,
            "qualified": 0,
            "rising": [],
            "falling": [],
        },
        "available_districts": [],
    }


def _district_rows(city_rows: list[tuple]) -> list[dict]:
    """由全城市行生成区对比（仅含有价样本的区，未分区不计入）。

    每行 ``(district, plate, price, mom4, supply)``（district 可能为空）。
    区 ``n`` 为有价样本数；样本 <10 标 ``insufficient`` 并置底，同值按区名升序。
    """
    grouped: dict[str, dict[str, list]] = {}
    for district, _plate, price, mom4, _supply in city_rows:
        if not district:
            continue
        bucket = grouped.setdefault(district, {"prices": [], "moms": []})
        if price is not None and price > 0:
            bucket["prices"].append(price)
        if mom4 is not None:
            bucket["moms"].append(mom4)

    out: list[dict] = []
    for name, bucket in grouped.items():
        prices = bucket["prices"]
        if not prices:
            continue
        out.append(
            {
                "district": name,
                "n": len(prices),
                "median_price": statistics.median(prices),
                "median_mom": _median(bucket["moms"]),
                "insufficient": len(prices) < MIN_SAMPLE,
            }
        )
    out.sort(
        key=lambda d: (d["insufficient"], -(d["median_price"] or 0.0), d["district"])
    )
    return out


def _available_districts(city_rows: list[tuple]) -> list[str]:
    """下拉用区列表：只收录本期有价样本 > 0 的区，按区中位价降序。

    有行但价格全空 / ≤0 的区不进入下拉（与 :func:`_district_rows` 的
    「仅含有价样本的区」保持一致）；这些行仍计入 ``coverage.n``。
    """
    grouped: dict[str, list[float]] = {}
    for district, _plate, price, _mom4, _supply in city_rows:
        if not district or price is None or price <= 0:
            continue
        grouped.setdefault(district, []).append(price)
    return sorted(
        grouped,
        key=lambda name: (-statistics.median(grouped[name]), name),
    )


def _plate_boards(scope_rows: list[tuple]) -> dict:
    """板块近月环比榜：板块内 ``mom4`` 非空样本的中位数，样本 <10 不排名。"""
    grouped: dict[str, list[float]] = {}
    for _district, plate, _price, mom4, _supply in scope_rows:
        if not plate or mom4 is None:
            continue
        grouped.setdefault(plate, []).append(mom4)

    qualified: list[dict] = []
    for plate, moms in grouped.items():
        if len(moms) < MIN_SAMPLE:
            continue
        qualified.append(
            {"plate": plate, "n": len(moms), "median_mom": statistics.median(moms)}
        )

    rising = sorted(
        (item for item in qualified if item["median_mom"] > 0),
        key=lambda item: (-item["median_mom"], item["plate"]),
    )[:_TOP_N]
    falling = sorted(
        (item for item in qualified if item["median_mom"] < 0),
        key=lambda item: (item["median_mom"], item["plate"]),
    )[:_TOP_N]
    return {
        "min_sample": MIN_SAMPLE,
        "qualified": len(qualified),
        "rising": rising,
        "falling": falling,
    }


def compute_price_board(
    conn: sqlite3.Connection,
    city: str,
    district: Optional[str] = None,
) -> dict:
    """聚合某城市（可再限定区）最新有价周的单期截面。

    :param conn: 已打开的 SQLite 连接（只读使用）。
    :param city: 城市名；``xiaoqu`` 中不存在时抛 ``ValueError``。
    :param district: 可选的行政区；取 ``xiaoqu.district`` 精确匹配。区名不存在
        不报错，返回 ``district_known=False`` 的空作用域数据。
    :return: 结构与 ``docs/51`` §2.2 一致的字典。
    :raises ValueError: 城市未知（API 层转 400）。
    """
    if not city:
        raise ValueError("缺少必填参数: city")

    exists = conn.execute(
        "SELECT 1 FROM xiaoqu WHERE city = ? LIMIT 1", (city,)
    ).fetchone()
    if exists is None:
        raise ValueError(f"未知城市: {city}")

    district_known = True
    if district is not None:
        district_known = (
            conn.execute(
                "SELECT 1 FROM xiaoqu WHERE city = ? AND district = ? LIMIT 1",
                (city, district),
            ).fetchone()
            is not None
        )

    all_count, snapshot = _count_denominators(conn, city, district)

    week_row = conn.execute(
        "SELECT MAX(m.week) FROM xiaoqu_metric_weekly m "
        "JOIN xiaoqu x ON x.id = m.xiaoqu_id "
        "WHERE x.city = ? AND m.price IS NOT NULL AND m.price > 0",
        (city,),
    ).fetchone()
    week: Optional[str] = week_row[0] if week_row is not None else None
    if week is None:
        return _empty_payload(city, district, district_known, all_count, snapshot)

    # 一次性取该城市该周全部行，Python 侧聚合（数据量 ≤ 1000 行）。
    city_rows = conn.execute(
        "SELECT x.district, x.plate, m.price, m.mom4, m.supply "
        "FROM xiaoqu_metric_weekly m JOIN xiaoqu x ON x.id = m.xiaoqu_id "
        "WHERE x.city = ? AND m.week = ?",
        (city, week),
    ).fetchall()

    # 作用域：区筛选只影响 KPI / 分布 / 板块榜，区对比与下拉始终用全城市行。
    if district is None:
        scope_rows = city_rows
    elif district_known:
        scope_rows = [row for row in city_rows if row[0] == district]
    else:
        scope_rows = []

    prices = [row[2] for row in scope_rows if row[2] is not None and row[2] > 0]
    moms = [row[3] for row in scope_rows if row[3] is not None]
    supplies = [row[4] for row in scope_rows if row[4] is not None]

    kpi = {
        "median_price": _median(prices),
        "median_mom": _median(moms),
        "supply_sum": sum(supplies) if supplies else None,
        "supply_median": _median(supplies),
    }
    coverage = {
        "n": len(scope_rows),
        "priced": len(prices),
        "with_mom": len(moms),
        "with_supply": len(supplies),
        "snapshot": snapshot,
        "all": all_count,
    }
    return {
        "city": city,
        "district": district,
        "week": week,
        "source": "lianjia2019" if week.startswith("2019") else "fang",
        "district_known": district_known,
        "coverage": coverage,
        "kpi": kpi,
        "bands": _band_counts(prices),
        "districts": _district_rows(city_rows),
        "plates": _plate_boards(scope_rows),
        "available_districts": _available_districts(city_rows),
    }
