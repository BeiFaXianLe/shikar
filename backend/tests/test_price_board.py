"""``shikar.priceboard`` 单期截面聚合单元测试（PRICE-DASH-01）。

覆盖 docs/51 §4.1 要求的场景：期次选择与单期过滤、区 / 板块取主数据、
中位数、价格带边界、最小样本门槛、榜单单边为空、区筛选、未知城市 / 区、空库。

全部用内存库构造，不依赖 ``data/shikar.db``。
"""

from __future__ import annotations

import sqlite3

import pytest

from shikar import storage
from shikar.priceboard import BANDS, MIN_SAMPLE, compute_price_board


def _conn() -> sqlite3.Connection:
    conn = storage.connect(":memory:")
    storage.init_db(conn)
    return conn


def _xq(
    conn: sqlite3.Connection,
    xid: str,
    city: str = "北京",
    district: str | None = "朝阳",
    plate: str | None = "望京",
) -> None:
    storage.upsert_xiaoqu(
        conn,
        {
            "id": xid, "city": city, "district": district, "plate": plate,
            "name": xid, "alias": None, "lng": None, "lat": None,
            "build_year": None, "households": None,
        },
    )


def _m(
    conn: sqlite3.Connection,
    xid: str,
    week: str,
    price: float | None = None,
    mom4: float | None = None,
    supply: int | None = None,
) -> None:
    storage.upsert_metric(
        conn,
        {"xiaoqu_id": xid, "week": week, "price": price, "mom4": mom4, "supply": supply},
    )


# --------------------------------------------------------------------------- #
# 期次与单期过滤
# --------------------------------------------------------------------------- #
def test_picks_latest_priced_week_and_excludes_2019() -> None:
    """期次取最新有价周；2019 行只进全库分母，不进本期 KPI。"""
    conn = _conn()
    _xq(conn, "X1")
    _m(conn, "X1", "2019-02", price=10000)
    _m(conn, "X1", "2026-W46", price=20000)
    _m(conn, "X1", "2026-W48", price=30000)
    _xq(conn, "X2")  # 仅 2019 历史：只进 all 分母
    _m(conn, "X2", "2019-02", price=99999)

    board = compute_price_board(conn, "北京")

    assert board["week"] == "2026-W48"
    assert board["source"] == "fang"
    assert board["coverage"]["n"] == 1
    assert board["coverage"]["priced"] == 1
    assert board["coverage"]["all"] == 2
    assert board["coverage"]["snapshot"] == 1
    assert board["kpi"]["median_price"] == pytest.approx(30000.0)
    assert sum(band["n"] for band in board["bands"]) == 1


def test_other_weeks_of_same_xiaoqu_do_not_leak_into_scope() -> None:
    """同一小区其他周的行不参与计数与中位数。"""
    conn = _conn()
    _xq(conn, "X1")
    _m(conn, "X1", "2026-W46", price=1_000_000)
    _m(conn, "X1", "2026-W48", price=30_000)
    _xq(conn, "X2")
    _m(conn, "X2", "2026-W46", price=2_000_000)  # 只有旧周，不进入 W48

    board = compute_price_board(conn, "北京")

    assert board["week"] == "2026-W48"
    assert board["coverage"]["n"] == 1
    assert board["kpi"]["median_price"] == pytest.approx(30_000.0)
    assert board["coverage"]["snapshot"] == 2  # 两周出现过的小区都算快照


# --------------------------------------------------------------------------- #
# 区 / 板块归属
# --------------------------------------------------------------------------- #
def test_district_and_plate_come_from_master_data() -> None:
    """区 / 板块取 xiaoqu 主数据；未分区不进区/板块排行，但计入 KPI。"""
    conn = _conn()
    _xq(conn, "X1", district="朝阳", plate="望京")
    _xq(conn, "X2", district="海淀", plate="中关村")
    _xq(conn, "X3", district=None, plate=None)
    for xid in ("X1", "X2", "X3"):
        _m(conn, xid, "2026-W48", price=50000)

    board = compute_price_board(conn, "北京")

    names = {d["district"] for d in board["districts"]}
    assert names == {"朝阳", "海淀"}
    assert set(board["available_districts"]) == {"朝阳", "海淀"}
    assert board["coverage"]["n"] == 3  # 未分区计入 KPI
    assert board["plates"]["qualified"] == 0


def test_district_without_valid_price_is_not_selectable() -> None:
    """本期有行但 price 全空 / ≤0 的区：不进下拉与区对比，但仍计入 coverage.n。"""
    conn = _conn()
    _xq(conn, "X1", district="朝阳")
    _m(conn, "X1", "2026-W48", price=50000)
    _xq(conn, "X2", district="海淀")
    _m(conn, "X2", "2026-W48", price=None)
    _xq(conn, "X3", district="海淀")
    _m(conn, "X3", "2026-W48", price=0)

    board = compute_price_board(conn, "北京")

    assert board["coverage"]["n"] == 3  # 海淀两行仍计入覆盖数
    assert board["coverage"]["priced"] == 1
    assert {d["district"] for d in board["districts"]} == {"朝阳"}
    assert board["available_districts"] == ["朝阳"]


# --------------------------------------------------------------------------- #
# 中位数
# --------------------------------------------------------------------------- #
def test_median_price_odd_sample() -> None:
    conn = _conn()
    for i, price in enumerate((10000, 20000, 30000)):
        _xq(conn, f"X{i}")
        _m(conn, f"X{i}", "2026-W48", price=price)

    board = compute_price_board(conn, "北京")
    assert board["kpi"]["median_price"] == pytest.approx(20000.0)
    assert board["kpi"]["supply_sum"] is None
    assert board["kpi"]["supply_median"] is None


def test_median_price_even_sample() -> None:
    conn = _conn()
    for i, price in enumerate((10000, 20000, 30000, 40000)):
        _xq(conn, f"X{i}")
        _m(conn, f"X{i}", "2026-W48", price=price)

    board = compute_price_board(conn, "北京")
    assert board["kpi"]["median_price"] == pytest.approx(25000.0)


# --------------------------------------------------------------------------- #
# 价格带边界
# --------------------------------------------------------------------------- #
def test_band_boundaries_are_left_closed_right_open() -> None:
    """19999/20000/39999/40000/99999/100000 各自落入正确档位。"""
    conn = _conn()
    prices = (19999, 20000, 39999, 40000, 99999, 100000)
    for i, price in enumerate(prices):
        _xq(conn, f"X{i}")
        _m(conn, f"X{i}", "2026-W48", price=price)

    board = compute_price_board(conn, "北京")
    counts = [band["n"] for band in board["bands"]]

    assert [band["label"] for band in board["bands"]] == [b[0] for b in BANDS]
    assert counts == [1, 2, 1, 0, 1, 1]
    assert len(board["bands"]) == 6  # 0 样本档也返回


# --------------------------------------------------------------------------- #
# 样本门槛
# --------------------------------------------------------------------------- #
def test_district_insufficient_threshold() -> None:
    conn = _conn()
    for i in range(9):
        _xq(conn, f"C{i}", district="朝阳")
        _m(conn, f"C{i}", "2026-W48", price=50000)
    for i in range(10):
        _xq(conn, f"H{i}", district="海淀")
        _m(conn, f"H{i}", "2026-W48", price=60000)

    board = compute_price_board(conn, "北京")
    by_name = {d["district"]: d for d in board["districts"]}

    assert by_name["朝阳"]["insufficient"] is True
    assert by_name["海淀"]["insufficient"] is False
    assert board["districts"][-1]["district"] == "朝阳"  # 不足项置底


def test_plate_below_min_sample_is_not_ranked() -> None:
    conn = _conn()
    for i in range(MIN_SAMPLE - 1):
        _xq(conn, f"P{i}", plate="小板块")
        _m(conn, f"P{i}", "2026-W48", price=50000, mom4=0.01)

    board = compute_price_board(conn, "北京")
    assert board["plates"]["qualified"] == 0
    assert board["plates"]["rising"] == []
    assert board["plates"]["falling"] == []


# --------------------------------------------------------------------------- #
# 榜单
# --------------------------------------------------------------------------- #
def test_plate_boards_single_side_empty_and_order() -> None:
    """全部为负时涨榜为空；跌榜按最负在前。"""
    conn = _conn()
    # 板块 A：10 条，-0.01 ~ -0.10
    for i in range(10):
        _xq(conn, f"A{i}", plate="甲板块")
        _m(conn, f"A{i}", "2026-W48", price=50000, mom4=-(i + 1) / 100)
    # 板块 B：10 条，-0.02 ~ -0.11
    for i in range(10):
        _xq(conn, f"B{i}", plate="乙板块")
        _m(conn, f"B{i}", "2026-W48", price=50000, mom4=-(i + 2) / 100)

    board = compute_price_board(conn, "北京")

    assert board["plates"]["qualified"] == 2
    assert board["plates"]["rising"] == []
    assert [item["plate"] for item in board["plates"]["falling"]] == ["乙板块", "甲板块"]
    assert board["plates"]["falling"][0]["median_mom"] == pytest.approx(-0.065)


def test_plate_boards_tie_break_by_name() -> None:
    conn = _conn()
    for plate in ("甲板块", "乙板块"):
        for i in range(10):
            _xq(conn, f"{plate}{i}", plate=plate)
            _m(conn, f"{plate}{i}", "2026-W48", price=50000, mom4=0.01)
    for i in range(10):
        _xq(conn, f"丙板块{i}", plate="丙板块")
        _m(conn, f"丙板块{i}", "2026-W48", price=50000, mom4=-0.01)

    board = compute_price_board(conn, "北京")

    # 并列按板块名升序（Python 字符串序：乙 U+4E59 < 甲 U+7532）。
    assert [item["plate"] for item in board["plates"]["rising"]] == ["乙板块", "甲板块"]
    assert [item["plate"] for item in board["plates"]["falling"]] == ["丙板块"]


# --------------------------------------------------------------------------- #
# 区筛选
# --------------------------------------------------------------------------- #
def test_district_filter_scopes_kpi_but_keeps_city_district_list() -> None:
    conn = _conn()
    for i, price in enumerate((10000, 20000)):
        _xq(conn, f"C{i}", district="朝阳", plate="望京")
        _m(conn, f"C{i}", "2026-W48", price=price, mom4=0.01)
    _xq(conn, "H0", district="海淀", plate="中关村")
    _m(conn, "H0", "2026-W48", price=100000, mom4=0.02)

    board = compute_price_board(conn, "北京", district="朝阳")

    assert board["coverage"]["n"] == 2
    assert board["coverage"]["all"] == 2
    assert board["kpi"]["median_price"] == pytest.approx(15000.0)
    assert {d["district"] for d in board["districts"]} == {"朝阳", "海淀"}
    assert set(board["available_districts"]) == {"朝阳", "海淀"}
    assert board["plates"]["qualified"] == 0  # 板块作用域只剩朝阳的 2 个样本


def test_unknown_district_and_known_district_with_zero_sample() -> None:
    conn = _conn()
    _xq(conn, "X1", district="朝阳")
    _m(conn, "X1", "2026-W48", price=50000)
    _xq(conn, "X2", district="海淀")  # 只有 2019 历史
    _m(conn, "X2", "2019-02", price=40000)

    unknown = compute_price_board(conn, "北京", district="不存在")
    assert unknown["district_known"] is False
    assert unknown["coverage"]["n"] == 0
    assert unknown["coverage"]["all"] == 0
    assert {d["district"] for d in unknown["districts"]} == {"朝阳"}  # 区对比仍是全城

    known_empty = compute_price_board(conn, "北京", district="海淀")
    assert known_empty["district_known"] is True
    assert known_empty["coverage"]["n"] == 0
    assert known_empty["coverage"]["all"] == 1
    assert known_empty["coverage"]["snapshot"] == 0


# --------------------------------------------------------------------------- #
# 错误与空数据
# --------------------------------------------------------------------------- #
def test_unknown_city_raises_value_error() -> None:
    conn = _conn()
    _xq(conn, "X1")
    with pytest.raises(ValueError):
        compute_price_board(conn, "上海")


def test_city_without_metrics_returns_null_week() -> None:
    conn = _conn()
    _xq(conn, "X1")

    board = compute_price_board(conn, "北京")

    assert board["week"] is None
    assert board["kpi"]["median_price"] is None
    assert board["kpi"]["median_mom"] is None
    assert board["coverage"]["n"] == 0
    assert board["coverage"]["all"] == 1
    assert board["districts"] == []
    assert [band["n"] for band in board["bands"]] == [0] * 6
    assert board["plates"]["qualified"] == 0


def test_2019_only_city_uses_lianjia_source() -> None:
    conn = _conn()
    _xq(conn, "X1")
    _m(conn, "X1", "2019-02", price=40000)

    board = compute_price_board(conn, "北京")

    assert board["week"] == "2019-02"
    assert board["source"] == "lianjia2019"
    assert board["coverage"]["n"] == 1
    assert board["coverage"]["snapshot"] == 0


def test_supply_zero_is_valid_but_missing_is_not_counted() -> None:
    conn = _conn()
    _xq(conn, "X1")
    _m(conn, "X1", "2026-W48", price=50000, supply=0)
    _xq(conn, "X2")
    _m(conn, "X2", "2026-W48", price=60000, supply=None)

    board = compute_price_board(conn, "北京")

    assert board["coverage"]["with_supply"] == 1
    assert board["kpi"]["supply_sum"] == 0
    assert board["kpi"]["supply_median"] == 0


def test_missing_mom_leaves_ratio_and_boards_empty() -> None:
    conn = _conn()
    for i in range(MIN_SAMPLE):
        _xq(conn, f"X{i}")
        _m(conn, f"X{i}", "2026-W48", price=50000, mom4=None)

    board = compute_price_board(conn, "北京")

    assert board["coverage"]["with_mom"] == 0
    assert board["kpi"]["median_mom"] is None
    assert board["plates"]["qualified"] == 0
