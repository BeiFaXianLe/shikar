"""脚本层周次口径回归测试（不联网、不读写 data/）。

- ``scripts/build_db.py:_current_week``：当期周由 2026 CSV 行数据推导，取出现次数最多的
  week（并列取字典序最大）；CSV 为空返回 None（不再硬编码具体周次）。
- ``scripts/fetch_fang.py:_iso_week``：用 ISO 8601 的 year+week 组合，跨年周不得出现
  "2021-W53" 这类自相矛盾的周次。
"""

from __future__ import annotations

import datetime
import importlib.util
import os
import sqlite3

from shikar import overview

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load_script(name):
    """按文件路径加载 ``scripts/<name>.py``（两个脚本模块级均无副作用）。"""
    path = os.path.join(_REPO_ROOT, "scripts", f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"_script_{name}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


build_db = _load_script("build_db")
fetch_fang = _load_script("fetch_fang")


# —— 缺陷 1：当期周不得硬编码 ——

def test_current_week_follows_data_w46():
    rows = [{"week": "2026-W45"}, {"week": "2026-W46"}, {"week": "2026-W46"}]
    assert build_db._current_week(rows) == "2026-W46"


def test_current_week_follows_data_w47():
    rows = [{"week": "2026-W46"}, {"week": "2026-W47"}, {"week": "2026-W47"}]
    assert build_db._current_week(rows) == "2026-W47"


# —— 缺陷 3：抓取去重键缺 week，导致周更数据从不累积 ——

def test_merge_rows_same_week_is_idempotent():
    """同一小区同一周跑两次只保留一行。"""
    rows = {}
    items = [{"xiaoqu_id": "X1", "xiaoqu_name": "小区一", "price": "50000"}]
    assert fetch_fang.merge_rows(rows, items, "北京", "2026-W46") == 1
    assert fetch_fang.merge_rows(rows, items, "北京", "2026-W46") == 0
    assert len(rows) == 1


def test_merge_rows_different_week_appends():
    """同一小区不同周跑两次 → 两行（周更数据真正累积）。"""
    rows = {}
    items = [{"xiaoqu_id": "X1", "xiaoqu_name": "小区一", "price": "50000"}]
    assert fetch_fang.merge_rows(rows, items, "北京", "2026-W46") == 1
    assert fetch_fang.merge_rows(rows, items, "北京", "2026-W47") == 1
    assert len(rows) == 2
    assert {k[2] for k in rows} == {"2026-W46", "2026-W47"}


def test_load_existing_key_includes_week(tmp_path, monkeypatch):
    """从 CSV 读入时键含 week，同小区两个周次不会被折叠成一行。"""
    out = tmp_path / "fang.csv"
    header = ",".join(fetch_fang.FIELDS)
    out.write_text(
        header + "\n"
        + "北京,朝阳,望京,X1,小区一,2026-W46,50000,10,2005,,fang.com\n"
        + "北京,朝阳,望京,X1,小区一,2026-W47,50500,10,2005,,fang.com\n",
        encoding="utf-8-sig",
    )
    monkeypatch.setattr(fetch_fang, "OUT", str(out))
    rows = fetch_fang.load_existing()
    assert len(rows) == 2
    assert {k[2] for k in rows} == {"2026-W46", "2026-W47"}


def test_build_db_has_no_hardcoded_current_week():
    """回归护栏：当期周必须来自数据，源码里不得再出现具体周次字面量。"""
    with open(build_db.__file__, "r", encoding="utf-8") as f:
        src = f.read()
    assert "2026-W46" not in src, "build_db.py 又写死了当期周"
    assert "current_week" in src, "build_db.py 未使用由数据推导的当期周"


def test_dedupe_2026_keeps_multiple_weeks():
    """去重键必须含 week：同小区 4 个周次不能被折叠成 1 行。"""
    rows = [
        {"city": "北京", "xiaoqu_id": "X1", "week": w}
        for w in ("2025-W05", "2025-W22", "2025-W40", "2026-W47")
    ]
    assert len(build_db.dedupe_2026(rows)) == 4
    # 完全重复的行才丢
    assert len(build_db.dedupe_2026(rows + rows[:1])) == 4


def test_build_db_end_to_end_multi_week_csv(tmp_path, monkeypatch):
    """端到端：多周 CSV 全部入库，当期周（W47）有温度、榜单非空。

    这是 testWorker 复验发现的缺口：旧去重键 (city, xiaoqu_id) 把 12 行截成 3 行
    （只剩首周），当期周没有温度、overview 必空。
    """
    data = tmp_path / "data"
    data.mkdir()
    header = "city,district,plate,xiaoqu_id,xiaoqu_name,week,price,supply,built_year,mom1_pct,source"
    (data / "history2019.csv").write_text(header + "\n", encoding="utf-8-sig")

    # 周度 16 期（每 4 周一步）：既满足门槛（跨度 ≥365 天），
    # 也落在 mom4 的 14–42 天窗口内，因此能真正算出温度。
    start = datetime.date(2025, 6, 2)
    weeks = []
    for i in range(16):
        d = start + datetime.timedelta(days=28 * i)
        y, w, _ = d.isocalendar()
        weeks.append(f"{y}-W{w:02d}")
    lines = [header]
    for i, name in enumerate(["A小区", "B小区", "C小区", "D小区"]):
        for j, w in enumerate(weeks):
            lines.append(
                f"北京,朝阳,望京,X{i},{name},{w},{50000 + i * 1000 + j * 500},10,2005,1.0,fang.com"
            )
    (data / "fang_2026.csv").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")

    monkeypatch.setattr(build_db, "DATA", str(data))
    build_db.main()

    last_week = weeks[-1]
    conn = sqlite3.connect(str(data / "shikar.db"))
    conn.row_factory = sqlite3.Row
    try:
        n = conn.execute("SELECT COUNT(*) FROM xiaoqu_metric_weekly").fetchone()[0]
        assert n == 64, f"多周行被丢弃，只剩 {n} 行"
        rows = conn.execute(
            "SELECT temperature FROM xiaoqu_metric_weekly WHERE week = ?", (last_week,)
        ).fetchall()
        assert len(rows) == 4
        assert all(r["temperature"] is not None for r in rows), "末期温度为空"
    finally:
        conn.close()

    ov_conn = sqlite3.connect(str(data / "shikar.db"))
    ov_conn.row_factory = sqlite3.Row
    try:
        ov = overview.compute_overview(ov_conn)
    finally:
        ov_conn.close()
    assert ov["week"] == last_week
    assert ov["cities"] and ov["cities"][0]["count"] == 4
    assert ov["cities"][0]["temperature"] is not None


def test_current_week_majority_wins_over_lexicographically_larger_minority():
    rows = [{"week": "2026-W46"}] * 3 + [{"week": "2026-W47"}]
    assert build_db._current_week(rows) == "2026-W46"


def test_current_week_tie_takes_lexicographic_max():
    rows = [{"week": "2026-W46"}, {"week": "2026-W47"}]
    assert build_db._current_week(rows) == "2026-W47"


def test_current_week_ignores_missing_week_and_empty_rows():
    assert build_db._current_week([]) is None
    assert build_db._current_week([{"week": ""}, {}]) is None


# —— 缺陷 2：ISO 周年 + 周号 ——

def test_iso_week_cross_year_uses_iso_year():
    # 2021-01-01 属于 ISO 2020 年第 53 周
    assert fetch_fang._iso_week(datetime.date(2021, 1, 1)) == "2020-W53"


def test_iso_week_matches_existing_library_format():
    assert fetch_fang._iso_week(datetime.date(2026, 11, 9)) == "2026-W46"
    assert fetch_fang._iso_week(datetime.date(2027, 1, 1)) == "2026-W53"


# —— 调用点集成：温度只能落在推导出的当期周上 ——
#
# 上面几例只测 _current_week 本身。若 main() 里把入参写错（例如传 rows2019
# 而非 cur），那些用例仍会全绿，但温度会被算到错误期次上。本用例跑真实的
# main()，从产物库反查哪一期拿到了 temperature。

def _rows2026(city="北京", xid="1", name="测试小区", week="2026-W46"):
    return [{
        "city": city, "district": "朝阳", "plate": "望京", "xiaoqu_id": xid,
        "xiaoqu_name": name, "week": week, "price": "60000", "supply": "100",
        "built_year": "2010", "mom1_pct": "-1.5", "source": "fang.com",
    }]


def _rows2019(city="北京", xid="9", name="测试小区",
              weeks=("2025-06", "2025-12", "2026-06")):
    """同一小区多期历史（季度粒度）。

    期次满足 sufficient() 的三条（≥3 期、跨度 ≥365 天、缺口 ≤365 天），
    但**相邻期次相隔约半年，超出 mom4 的 14–42 天窗口**——因此温度应为
    ``None``：门槛通过不代表有可算的分项。旧实现会在这种情况下编造 50，
    现改为诚实置空（docs/45 P0-1）。
    """
    return [{
        "city": city, "district": "朝阳", "plate": "望京", "xiaoqu_id": xid,
        "xiaoqu_name": name, "week": w, "price": "50000", "source": "lianjia",
        "lng": "116.48", "lat": "39.99",
    } for w in weeks]


def _rows_weekly(city="北京", xid="1", name="测试小区", weeks=16):
    """同一小区的**周度**历史（每 4 周一期，跨度满足门槛且落在 mom4 窗口内）。

    这是唯一能同时满足「门槛」与「mom4 日历窗口」的形态：每 4 周（28 天）
    一期、共 16 期，跨度约 420 天，相邻期次 28 天 ∈ [14, 42]。

    ``xid`` 默认与 :func:`_rows2026` 一致（同为「1」），使两者被视为**同一
    小区**的历史与当期行，而不是两个各不足期数的小区。
    """
    start = datetime.date(2025, 6, 2)
    out = []
    for i in range(weeks):
        d = start + datetime.timedelta(days=28 * i)
        y, w, _ = d.isocalendar()
        out.append({
            "city": city, "district": "朝阳", "plate": "望京", "xiaoqu_id": xid,
            "xiaoqu_name": name, "week": f"{y}-W{w:02d}",
            # 价格单调上升，保证 mom4 > 0 且可区分。
            "price": str(50000 + 500 * i), "source": "lianjia",
            "lng": "116.48", "lat": "39.99",
        })
    return out


def _run_main(monkeypatch, tmp_path, rows2026, rows2019):
    """在临时目录跑一次 main()，返回 {week: temperature} 映射。"""
    import sqlite3

    monkeypatch.setattr(build_db, "DATA", str(tmp_path))
    monkeypatch.setattr(
        build_db, "read_csv",
        lambda name: rows2026 if name == "fang_2026.csv" else rows2019,
    )
    build_db.main()

    conn = sqlite3.connect(str(tmp_path / "shikar.db"))
    try:
        return dict(conn.execute(
            "SELECT week, temperature FROM xiaoqu_metric_weekly"
        ).fetchall())
    finally:
        conn.close()


def test_temperature_covers_all_sufficient_periods(monkeypatch, tmp_path):
    """周度合格小区的**可算期次**都有温度（docs/26：合格即逐期给）。

    旧实现只给「当期周」写温度，其余期次留空——这是 build_db 自身的实现偏差，
    不是门槛口径。现统一走 pipeline.recompute，合格且有分项的期次都可算。

    注意：温度是**同城同期跨小区**归一化（PRD §6.2），样本 <4 时回退中性 50。
    这里只断言「有温度的行足够多」，区分度由多小区用例覆盖。
    """
    temps = _run_main(monkeypatch, tmp_path, _rows2026(week="2026-W46"), _rows_weekly())
    # 周度序列每期都能匹配到 28 天前的基准，因此除首期外都应有温度。
    non_null = [t for t in temps.values() if t is not None]
    assert len(non_null) >= 10, temps


def test_temperature_has_variance_with_multiple_communities(monkeypatch, tmp_path):
    """同城多小区时温度有区分度（不再是清一色 50）。

    这是 docs/45 P0-1 的验收：归一化改「同城同期跨小区」后，样本 ≥4 即能
    分出高低。用 6 个价格涨幅各异的周度小区构造。
    """
    rows = []
    for k in range(6):
        start = datetime.date(2025, 6, 2)
        for i in range(16):
            d = start + datetime.timedelta(days=28 * i)
            y, w, _ = d.isocalendar()
            rows.append({
                "city": "北京", "district": "朝阳", "plate": "望京",
                "xiaoqu_id": f"V{k}", "xiaoqu_name": f"小区{k}",
                "week": f"{y}-W{w:02d}",
                # 每个小区涨幅不同：k=0 涨得最多，k=5 最慢。
                "price": str(50000 + (6 - k) * 400 * i), "source": "lianjia",
                "lng": "116.48", "lat": "39.99",
            })

    monkeypatch.setattr(build_db, "DATA", str(tmp_path))
    monkeypatch.setattr(build_db, "read_csv", lambda name: rows if name == "fang_2026.csv" else [])
    build_db.main()

    conn = sqlite3.connect(str(tmp_path / "shikar.db"))
    try:
        temps = [r[0] for r in conn.execute(
            "SELECT temperature FROM xiaoqu_metric_weekly WHERE temperature IS NOT NULL"
        ).fetchall()]
    finally:
        conn.close()

    assert len(temps) >= 20, f"温度行太少：{len(temps)}"
    assert len(set(round(t, 1) for t in temps)) > 3, f"温度无区分度：{sorted(set(temps))}"


def test_quarterly_data_yields_no_temperature(monkeypatch, tmp_path):
    """季度粒度数据过门槛但算不出 mom4 → 温度为 None（不再编造 50）。

    这是 docs/45 P0-1 的核心：门槛（3 期/365 天/缺口）与 mom4（28 天窗口）
    是两道独立的闸，前者通过不代表有可算的分项。旧实现会在这种情形下
    硬编码 50，看起来「有温度」其实是假的。
    """
    temps = _run_main(monkeypatch, tmp_path, _rows2026(week="2026-W46"), _rows2019())
    assert all(t is None for t in temps.values()), f"季度数据不应有温度：{temps}"


def test_temperature_follows_csv_week_instead_of_hardcoded_one(monkeypatch, tmp_path):
    """CSV 换成 W47 后，W47 这一期必须在库——硬编码复发时会失败。"""
    temps = _run_main(monkeypatch, tmp_path, _rows2026(week="2026-W47"), _rows_weekly())
    assert "2026-W47" in temps, temps


def test_whitespace_in_week_does_not_block_temperature(monkeypatch, tmp_path):
    """week 带首尾空白时，推导值与入库值必须一致，否则该期静默丢失。"""
    temps = _run_main(monkeypatch, tmp_path, _rows2026(week=" 2026-W46 "), _rows_weekly())
    assert "2026-W46" in temps, temps


def test_build_db_uses_pipeline_gate():
    """门槛与派生指标只有一份实现：build_db 必须调用 pipeline，不得自带副本。"""
    from shikar import pipeline

    assert build_db.pipeline is pipeline
    assert build_db.pipeline.is_sufficient is pipeline.is_sufficient
    with open(build_db.__file__, "r", encoding="utf-8") as fh:
        src = fh.read()
    assert "def parse_week(" not in src, "build_db 又复制了一份周次解析"
    assert "def sufficient(" not in src, "build_db 又复制了一份充分性门槛"
    # 派生指标（mom4 / 温度 / 阶段）不再由 build_db 自己算，统一走 recompute；
    # 这样「同城同期跨小区」归一化样本池才完整（PRD §6.2）。
    assert "pipeline.recompute(" in src, "build_db 未调用 pipeline.recompute"


def test_build_db_and_recompute_agree_on_same_data(monkeypatch, tmp_path):
    """交叉对照：同一份数据，build_db 与 pipeline.recompute 的判定必须一致。

    只要有人把门槛拆成两份、或改了一处，这里就会红：先由 build_db 建库
    （内部已跑一次 recompute），再单独跑 recompute，两次数值必须完全相同。

    用**周度**数据：季度数据虽然过门槛，但算不出 mom4（14–42 天窗口），
    温度本就该是 None，用它做交叉对照看不出归一化是否一致。
    """
    import sqlite3

    from shikar import pipeline

    rows = []
    for k in range(6):
        start = datetime.date(2025, 6, 2)
        for i in range(16):
            d = start + datetime.timedelta(days=28 * i)
            y, w, _ = d.isocalendar()
            rows.append({
                "city": "北京", "district": "朝阳", "plate": "望京",
                "xiaoqu_id": f"S{k}", "xiaoqu_name": f"合格小区{k}",
                "week": f"{y}-W{w:02d}",
                "price": str(60000 + (6 - k) * 300 * i), "supply": "100",
                "built_year": "2010", "mom1_pct": "1.0", "source": "fang.com",
            })
    # 不足小区：只有 2 期，过不了门槛。
    rows += [{
        "city": "北京", "district": "朝阳", "plate": "望京", "xiaoqu_id": "S9",
        "xiaoqu_name": "不足小区", "week": w, "price": "60000", "supply": "100",
        "built_year": "2010", "mom1_pct": "1.0", "source": "fang.com",
    } for w in ("2026-W45", "2026-W47")]

    monkeypatch.setattr(build_db, "DATA", str(tmp_path))
    monkeypatch.setattr(
        build_db, "read_csv",
        lambda name: rows if name == "fang_2026.csv" else [],
    )
    build_db.main()

    conn = sqlite3.connect(str(tmp_path / "shikar.db"))
    conn.row_factory = sqlite3.Row
    try:
        def snapshot():
            return [
                (r["xiaoqu_id"], r["week"], r["mom4"], r["temperature"], r["stage"])
                for r in conn.execute(
                    "SELECT xiaoqu_id, week, mom4, temperature, stage "
                    "FROM xiaoqu_metric_weekly ORDER BY xiaoqu_id, week"
                )
            ]

        before = snapshot()
        assert any(t is not None for _, _, _, t, _ in before), "周度数据应能算出温度"
        assert all(t is None for xid, _, _, t, _ in before if xid == "北京|S9"), "不足小区不应有温度"

        pipeline.recompute(conn)
        after = snapshot()
        assert after == before, "recompute 与 build_db 产出的派生指标不一致"
    finally:
        conn.close()


def test_cross_check_detects_divergent_thresholds(monkeypatch, tmp_path):
    """交叉对照的灵敏度：同一库上把 recompute 的门槛调严，判定必须翻转。

    这不是产品行为，而是证明「两条路径一旦参数分叉，交叉对照能抓到」。
    数据为周度 16 期：默认门槛（≥3 期）合格且有温度；recompute 传
    ``min_periods=99`` 后应变为不合格，于是分叉会被暴露。
    """
    import sqlite3

    from shikar import pipeline

    start = datetime.date(2025, 6, 2)
    rows = []
    # 需 ≥4 个同城小区，否则「同城同期」归一化样本不足、回退中性 50（PRD §6.2）。
    for k in range(4):
        for i in range(16):
            d = start + datetime.timedelta(days=28 * i)
            y, w, _ = d.isocalendar()
            rows.append({
                "city": "北京", "district": "朝阳", "plate": "望京",
                "xiaoqu_id": f"T{k}", "xiaoqu_name": f"周度小区{k}",
                "week": f"{y}-W{w:02d}",
                "price": str(60000 + (4 - k) * 400 * i), "supply": "100",
                "built_year": "2010", "mom1_pct": "1.0", "source": "fang.com",
            })

    monkeypatch.setattr(build_db, "DATA", str(tmp_path))
    monkeypatch.setattr(
        build_db, "read_csv",
        lambda name: rows if name == "fang_2026.csv" else [],
    )
    build_db.main()

    conn = sqlite3.connect(str(tmp_path / "shikar.db"))
    conn.row_factory = sqlite3.Row
    try:
        def has_temp() -> bool:
            return conn.execute(
                "SELECT COUNT(*) FROM xiaoqu_metric_weekly WHERE temperature IS NOT NULL"
            ).fetchone()[0] > 0

        assert has_temp() is True, "默认门槛下 16 期周度数据应合格"
        pipeline.recompute(conn, min_periods=99)
        assert has_temp() is False, "更严门槛下应判不合格；交叉对照未能发现分叉"
    finally:
        conn.close()
