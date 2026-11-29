"""shikar.pipeline 计算管线单元测试。

覆盖本单验收边界：

* ``ingest`` 后行数正确、``mom4`` 计算正确（线性价格可验证）；
* ``temperature`` ∈ ``[0, 100]``、``stage`` 属于合法集合；
* 数据不足（<3 期 / 跨度 <12 月 / 缺口 >1 年）时 ``temperature`` 与
  ``stage`` 为 ``None``，``mom4`` 照常推导（docs/04 §2.2）；
* 重复 ``ingest`` 幂等（行数不增）；
* 两个小区数据互不影响。

全部使用 ``:memory:`` 库，无任何第三方依赖。
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from shikar import storage
from shikar.pipeline import ingest, recompute
from shikar.sources.base import MetricRecord

VALID_STAGES = {"冰点", "回暖", "温和", "升温", "过热", "降温", "下行"}


def _week_at(i: int, start: date = date(2024, 1, 1), step_days: int = 91) -> str:
    """第 ``i`` 期（默认从 2024-01-01 每 91 天一期），用于构造跨年序列。

    ``step_days=28`` 时即「每 4 周一期」，用于验证 ``mom4`` 的日历口径
    （基准期须落在 14–42 天窗口内）。
    """
    d = start + timedelta(days=step_days * i)
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


@pytest.fixture()
def conn():
    """返回一个已建表的 ``:memory:`` 连接，测试结束自动关闭。"""
    c = storage.connect()
    storage.init_db(c)
    try:
        yield c
    finally:
        c.close()


def _make_records(
    city: str,
    district: str,
    name: str,
    weeks: int = 8,
    base_price: float = 50000.0,
    step: float = 1000.0,
    xiaoqu_id: str = "",
    step_days: int = 91,
) -> list[MetricRecord]:
    """构造 ``weeks`` 期的线性价格记录（跨年、默认约 13 周一步长）。

    期次必须跨 ≥12 个月，否则按 docs/04 §2.2 会被判为「数据不足」，
    温度/阶段一律为 None。

    ``step_days=28`` 时每期相隔 4 周，用于验证 ``mom4`` 的日历口径
    （基准期须落在 14–42 天窗口内，取最接近 28 天的一期）。
    """
    records: list[MetricRecord] = []
    for i in range(weeks):
        records.append(
            MetricRecord(
                city=city,
                district=district,
                plate="板块",
                xiaoqu_id=xiaoqu_id,
                xiaoqu_name=name,
                week=_week_at(i, step_days=step_days),
                price=base_price + step * i,
                supply=100 + i,
                vol30=10 + i,
                bargain=0.10 - 0.005 * i,
                heat=50.0 + i,
            )
        )
    return records


def test_ingest_counts(conn):
    """ingest 后小区数、指标行数正确。"""
    records = _make_records("北京", "朝阳", "望京A", weeks=8)
    result = ingest(conn, records)
    assert result == {"xiaoqu": 1, "metrics": 8}

    series = storage.get_metric_series(conn, "北京|朝阳|望京A")
    assert len(series) == 8
    # 小区主数据写入正确。
    xqs = storage.list_xiaoqu(conn)
    assert len(xqs) == 1
    assert xqs[0]["name"] == "望京A"
    assert xqs[0]["city"] == "北京"


def test_mom4_correct_linear_price(conn):
    """每 4 周一期时，mom4 = price_t / price_{t-4周} - 1（日历口径）。"""
    base, step = 50000.0, 1000.0
    # step_days=28：每期相隔 4 周，落在 mom4 的 14–42 天窗口内。
    records = _make_records(
        "北京", "朝阳", "望京A", weeks=8, base_price=base, step=step, step_days=28
    )
    ingest(conn, records)

    series = storage.get_metric_series(conn, "北京|朝阳|望京A")
    # 第 0 期前面没有相隔 4 周的基准期，mom4 应为 None。
    assert series[0]["mom4"] is None

    for i in range(1, 8):
        expected = (base + step * i) / (base + step * (i - 1)) - 1.0
        assert series[i]["mom4"] == pytest.approx(expected)


def test_mom4_is_none_when_periods_too_far_apart(conn):
    """期次间隔超出 42 天窗口时，mom4 为 None（不拿数月前的价格冒充 4 周动量）。"""
    # 默认 step_days=91：相邻期次相差约 13 周，远超 42 天窗口。
    records = _make_records("北京", "朝阳", "望京B", weeks=8)
    ingest(conn, records)

    series = storage.get_metric_series(conn, "北京|朝阳|望京B")
    assert all(r["mom4"] is None for r in series)


def test_mom4_none_for_2019_to_2026_gap(conn):
    """2019-02 与 2026-W48 这类跨年孤立点，mom4 必须为 None（不是 -0.39 之类荒谬值）。"""
    records = [
        MetricRecord(city="北京", district="西城", plate="板块", xiaoqu_id="北京|西城|跨年G",
                     xiaoqu_name="跨年G", week="2019-02", price=70000.0),
        MetricRecord(city="北京", district="西城", plate="板块", xiaoqu_id="北京|西城|跨年G",
                     xiaoqu_name="跨年G", week="2026-W48", price=50000.0),
    ]
    ingest(conn, records)

    series = storage.get_metric_series(conn, "北京|西城|跨年G")
    assert all(r["mom4"] is None for r in series)


def test_temperature_range_and_stage(conn):
    """temperature ∈ [0,100]，stage 属于合法集合。"""
    records = _make_records("北京", "朝阳", "望京A", weeks=12)
    ingest(conn, records)

    series = storage.get_metric_series(conn, "北京|朝阳|望京A")
    for row in series:
        assert row["temperature"] is not None
        assert 0.0 <= row["temperature"] <= 100.0
        assert row["stage"] in VALID_STAGES


def test_short_history_has_no_temperature(conn):
    """数据不足（仅 2 期）时 temperature/stage 为 None，mom4 仍为 None（读数保留）。"""
    records = _make_records("北京", "海淀", "中关村B", weeks=2)
    ingest(conn, records)

    series = storage.get_metric_series(conn, "北京|海淀|中关村B")
    assert len(series) == 2
    for row in series:
        assert row["temperature"] is None
        assert row["stage"] is None
        # 不足 4 条，mom4 应为 None。
        assert row["mom4"] is None


def test_single_period_has_no_temperature(conn):
    """1 期：有读数，但没有任何结论字段。"""
    ingest(conn, _make_records("北京", "东城", "单期A", weeks=1))
    row = storage.get_metric_series(conn, "北京|东城|单期A")[0]
    assert row["temperature"] is None and row["stage"] is None
    assert row["price"] is not None


def test_two_periods_long_span_still_insufficient(conn):
    """2 期即使跨度 7 年，期数不够 → 仍不给温度。"""
    storage.upsert_xiaoqu(conn, {"id": "北京|西城|两期B", "city": "北京",
                                 "district": "西城", "name": "两期B"})
    weeks = ["2019-02", "2026-W46"]
    for w in weeks:
        storage.upsert_metric(conn, {
            "xiaoqu_id": "北京|西城|两期B", "week": w, "price": 50000.0,
        })
    recompute(conn, xiaoqu_ids=["北京|西城|两期B"])
    assert all(r["temperature"] is None for r in storage.get_metric_series(conn, "北京|西城|两期B"))


def test_three_periods_short_span_insufficient(conn):
    """3 期但跨度 <365 天 → 不足。"""
    storage.upsert_xiaoqu(conn, {"id": "北京|西城|短跨度C", "city": "北京",
                                 "district": "西城", "name": "短跨度C"})
    for i in range(3):
        storage.upsert_metric(conn, {
            "xiaoqu_id": "北京|西城|短跨度C", "week": _week_at(i, step_days=7),
            "price": 50000.0 + i * 100,
        })
    recompute(conn, xiaoqu_ids=["北京|西城|短跨度C"])
    assert all(r["temperature"] is None for r in storage.get_metric_series(conn, "北京|西城|短跨度C"))


def test_gap_larger_than_one_year_insufficient(conn):
    """3 期、首末跨度够，但中间缺口 >365 天 → 不足（最长段也只有 2 期）。"""
    storage.upsert_xiaoqu(conn, {"id": "北京|西城|大缺口D", "city": "北京",
                                 "district": "西城", "name": "大缺口D"})
    weeks = ["2023-W01", "2024-W30", "2026-W30"]
    for w in weeks:
        storage.upsert_metric(conn, {
            "xiaoqu_id": "北京|西城|大缺口D", "week": w, "price": 50000.0,
        })
    recompute(conn, xiaoqu_ids=["北京|西城|大缺口D"])
    assert all(r["temperature"] is None for r in storage.get_metric_series(conn, "北京|西城|大缺口D"))


def test_isolated_2019_point_does_not_poison_recent_segment(conn):
    """2019 孤点 + 近一年连续期次：按最长连续段判定，应合格（docs/45 P1-3）。

    旧行为：2019-02 到 2025-11 之间 6.75 年的缺口 >365 天 → 整条序列判死，
    该小区温度被置空——尽管它最近一年的数据完全充足。实测有 15 个小区被这样误杀。
    """
    xid = "北京|西城|孤点F"
    storage.upsert_xiaoqu(conn, {"id": xid, "city": "北京", "district": "西城", "name": "孤点F"})
    # 2019 孤点 + 近一年每 28 天一期（共 15 期，跨度 392 天）。
    storage.upsert_metric(conn, {"xiaoqu_id": xid, "week": "2019-02", "price": 70000.0})
    for i in range(15):
        storage.upsert_metric(conn, {
            "xiaoqu_id": xid, "week": _week_at(i, start=date(2025, 6, 2), step_days=28),
            "price": 50000.0 + 300 * i, "supply": 100.0, "vol30": 10.0,
        })

    from shikar.pipeline import is_sufficient
    weeks = [r["week"] for r in storage.get_metric_series(conn, xid)]
    assert is_sufficient(weeks, longest_segment=False) is False, "旧口径应判死（含 2019 孤点）"
    assert is_sufficient(weeks) is True, "新口径按最长段应判合格"

    recompute(conn, xiaoqu_ids=[xid])
    rows = storage.get_metric_series(conn, xid)
    assert any(r["temperature"] is not None for r in rows), "近段数据充足，应有温度"


def test_no_fabricated_neutral_temperature(conn):
    """四项分项全缺时温度必须为 None，不得编造 50（docs/45 P0-1）。

    构造：期次满足门槛，但相邻间隔 200 天（超出 mom4 的 14–42 天窗口），
    且 vol30/bargain/heat 全为空 → 没有任何可算分项 → 温度应为 None。
    """
    xid = "北京|西城|无分项H"
    storage.upsert_xiaoqu(conn, {"id": xid, "city": "北京", "district": "西城", "name": "无分项H"})
    for i in range(3):
        storage.upsert_metric(conn, {
            "xiaoqu_id": xid, "week": _week_at(i, step_days=200), "price": 50000.0 + i * 500,
        })
    recompute(conn, xiaoqu_ids=[xid])
    rows = storage.get_metric_series(conn, xid)
    assert all(r["temperature"] is None for r in rows), "无可用分项时不得给出 50"
    assert all(r["stage"] is None for r in rows)


def test_sufficient_community_keeps_temperature(conn):
    """3 期、跨度 ≥365 天、缺口 ≤365 天 → 正常给温度。"""
    storage.upsert_xiaoqu(conn, {"id": "北京|西城|合格E", "city": "北京",
                                 "district": "西城", "name": "合格E"})
    for i in range(3):
        storage.upsert_metric(conn, {
            "xiaoqu_id": "北京|西城|合格E", "week": _week_at(i, step_days=200),
            "price": 50000.0 + i * 500, "supply": 100.0, "vol30": 10.0,
        })
    recompute(conn, xiaoqu_ids=["北京|西城|合格E"])
    rows = storage.get_metric_series(conn, "北京|西城|合格E")
    assert all(r["temperature"] is not None for r in rows)
    assert all(0.0 <= r["temperature"] <= 100.0 for r in rows)
    assert all(r["stage"] in VALID_STAGES for r in rows)


def test_recompute_after_ingest_history_keeps_null(conn):
    """生产路径回归：ingest_history 写入 2 期后，recompute 不得补出 50 分温度。

    事故形态：build_db 已按门槛置空，refresh.sh 随后跑 recompute_metrics，
    若 recompute 没有同一门槛，会把全库重新填成中性 50。
    """
    storage.upsert_xiaoqu(conn, {
        "id": "北京|朝阳|历史两期", "city": "北京", "district": "朝阳", "name": "历史两期",
    })
    for week, price in (("2019-02", 60000.0), ("2026-W46", 49480.0)):
        storage.upsert_metric(conn, {
            "xiaoqu_id": "北京|朝阳|历史两期", "week": week, "price": price,
            "temperature": None, "stage": None,
        })
    recompute(conn)
    recompute(conn)  # 幂等：再跑一次结果不变
    rows = storage.get_metric_series(conn, "北京|朝阳|历史两期")
    assert len(rows) == 2
    assert all(r["temperature"] is None for r in rows)
    assert all(r["stage"] is None for r in rows)


def test_recompute_idempotent_for_sufficient_series(conn):
    """合格序列：两次 recompute 结果一致且非 NULL。"""
    storage.upsert_xiaoqu(conn, {
        "id": "北京|西城|合格F", "city": "北京", "district": "西城", "name": "合格F",
    })
    for i in range(5):
        storage.upsert_metric(conn, {
            "xiaoqu_id": "北京|西城|合格F", "week": _week_at(i, step_days=120),
            "price": 50000.0 + i * 700, "supply": 100.0, "vol30": 10.0,
        })
    recompute(conn)
    first = [(r["week"], r["temperature"], r["stage"]) for r in storage.get_metric_series(conn, "北京|西城|合格F")]
    recompute(conn)
    second = [(r["week"], r["temperature"], r["stage"]) for r in storage.get_metric_series(conn, "北京|西城|合格F")]
    assert first == second
    assert all(t is not None for _, t, _ in first)


def test_ingest_idempotent(conn):
    """重复 ingest 同一批记录行数不增。"""
    records = _make_records("北京", "朝阳", "望京A", weeks=8)
    first = ingest(conn, records)
    second = ingest(conn, records)
    assert first == second == {"xiaoqu": 1, "metrics": 8}

    series = storage.get_metric_series(conn, "北京|朝阳|望京A")
    assert len(series) == 8
    assert len(storage.list_xiaoqu(conn)) == 1


def test_two_xiaoqu_independent(conn):
    """两个小区数据互不影响（各自的 mom4 独立；归一化按同城，跨城互不干扰）。"""
    # 小区 A：价格上升；小区 B：价格下降。每 4 周一期以适配 mom4 日历口径。
    a = _make_records("北京", "朝阳", "望京A", weeks=8, base_price=50000.0, step=1000.0,
                      step_days=28)
    b = _make_records("天津", "和平", "和平C", weeks=8, base_price=30000.0, step=-500.0,
                      step_days=28)
    ingest(conn, a + b)

    assert len(storage.list_xiaoqu(conn)) == 2
    sa = storage.get_metric_series(conn, "北京|朝阳|望京A")
    sb = storage.get_metric_series(conn, "天津|和平|和平C")
    assert len(sa) == 8
    assert len(sb) == 8

    # A 价格上涨 → mom4 > 0；B 价格下降 → mom4 < 0。
    assert sa[-1]["mom4"] > 0
    assert sb[-1]["mom4"] < 0

    # 归一化按城市分组：A 在北京、B 在天津，互不干扰。
    # 只重算 A，B 的派生值不应改变。
    before_b = [(r["week"], r["mom4"], r["temperature"], r["stage"]) for r in sb]
    recompute(conn, xiaoqu_ids=["北京|朝阳|望京A"])
    after_b = [
        (r["week"], r["mom4"], r["temperature"], r["stage"])
        for r in storage.get_metric_series(conn, "天津|和平|和平C")
    ]
    assert before_b == after_b


def test_recompute_returns_rowcount(conn):
    """recompute 返回更新的行数。"""
    records = _make_records("北京", "朝阳", "望京A", weeks=8)
    ingest(conn, records)
    n = recompute(conn, xiaoqu_ids=["北京|朝阳|望京A"])
    assert n == 8

