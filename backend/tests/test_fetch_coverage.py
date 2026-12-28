"""F-76-1 当期价覆盖扩面 —— 抓取层回归测试（不联网、不读写真实 data/）。

根因（11-30 日志 + 探针实测）：
- 源站 list_ajax 对超过 total 的页码会**重复返回前段数据**而非空页，
  所以 `fetch_fang.py` 现有 `if not items: break` 永不触发；
  真正导致截断的是 refresh.sh 写死的 ``--pages 100``（100 页×10=1000 条/城/期）。
- 现有脚本不区分空页/限流，也不输出每轮 journal，
  运维看不出「抓完了 100 页」到底是「源站只有 100 页」还是「被 100 上限截断」。

本文件用 monkeypatch 替换网络层，复现上述两类缺陷，修复后同一用例必须通过。
"""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import sys
import urllib.parse

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load_script(name):
    path = os.path.join(_REPO_ROOT, "scripts", f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"_script_{name}_f76", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


fetch_fang = _load_script("fetch_fang")


# —— 测试夹具：用假的 opener/get 模拟源站 ——


def _html_with_items(ids):
    body = "".join(
        f'<li dataflag="bg" data-bg="{{&quot;newcode&quot;:&quot;{i}&quot;}}">'
        f"<h3>小区{i}</h3>"
        f'<span class="">朝阳-望京-测试</span>'
        f"<em>{30000 + i}</em>元/平"
        f"</li>"
        for i in ids
    )
    return body


def _list_page_html(total, district="朝阳", commerce="红庙"):
    return (f"<script>pageConfig.total='{total}';"
            f"pageConfig.district='{district}';pageConfig.commerce='{commerce}';</script>")


class FakeOpener:
    """按 (kind, key, page) 路由的假的源站。"""

    def __init__(self, plate_totals, city, fail_pages=None):
        # plate_totals: {(district_id, plate_id): total_count}
        self.plate_totals = plate_totals
        self.city = city
        self.fail_pages = fail_pages or {}
        self.calls = []

    def fetch(self, url, ref):
        self.calls.append(url)
        # 列表页（带 total）
        if "_list_pinggu_" in url and "list_ajax" not in url:
            # 提取 d_p
            tail = url.rsplit("_list_pinggu_", 1)[1].strip("/")
            d, p = tail.split("_")
            total = self.plate_totals.get((d, p), 0)
            return _list_page_html(total, "海淀", "北京大学")
        # ajax 页
        if "list_ajax_" in url:
            tail = url.rsplit("list_ajax_", 1)[1]
            head, _, qs = tail.partition("/")
            d, p = head.split("_")
            page = int(qs.split("page=")[1].split("&", 1)[0])
            if (d, p, page) in self.fail_pages:
                raise RuntimeError("HTTP 429 Too Many Requests")
            total = self.plate_totals.get((d, p), 0)
            start = (page - 1) * 10
            if start >= total:
                # 源站越界行为：重复前段（非空），以此暴露「按空页停」逻辑不够
                return _html_with_items(list(range(1, min(11, total + 1))))
            ids = list(range(start + 1, min(start + 11, total + 1)))
            return _html_with_items(ids)
        raise AssertionError(f"unexpected url {url}")


# —— 缺陷 1：分页截断（100 页上限 + 越界非空导致永不 break） ——


def test_fetch_respects_source_total_not_fixed_cap(tmp_path, monkeypatch, capsys):
    """total=250（25 页）的板块，必须抓满 25 页；不被旧 --pages 100 截断，也不被越界脏数据误导。"""
    fake = FakeOpener({("15277", "2"): 250}, "bj")
    monkeypatch.setattr(fetch_fang, "opener", lambda: fake)
    monkeypatch.setattr(fetch_fang, "get", lambda op, url, ref: op.fetch(url, ref))
    monkeypatch.setattr(fetch_fang.time, "sleep", lambda s: None)
    out = tmp_path / "fang.csv"
    monkeypatch.setattr(fetch_fang, "OUT", str(out))
    monkeypatch.setattr(
        sys, "argv",
        ["fetch_fang.py", "--city", "bj", "--district", "15277", "--plate", "2", "--delay", "0"],
    )
    rc = fetch_fang.main()
    assert rc == 0
    captured = capsys.readouterr().out
    # journal 必须出现 planned/fetched/added
    assert "planned_pages=25" in captured
    assert "fetched_pages=25" in captured
    assert "added=250" in captured


# —— 缺陷 2：空页与限流必须区分 ——


def test_fetch_retries_on_http_error_then_succeeds(tmp_path, monkeypatch, capsys):
    """单页 429 一次后恢复：必须重试成功，不得静默 break。"""
    fake = FakeOpener({("15277", "2"): 30}, "bj")
    # 第 2 页第一次失败、第二次成功（flaky 包装，不让底层 fake 永远失败）
    state = {"failed": False}
    orig_fetch = fake.fetch

    def flaky(url, ref):
        if "list_ajax_15277_2" in url and "page=2" in url and not state["failed"]:
            state["failed"] = True
            raise RuntimeError("HTTP 429 Too Many Requests")
        return orig_fetch(url, ref)

    monkeypatch.setattr(fetch_fang, "opener", lambda: fake)
    monkeypatch.setattr(fetch_fang, "get", lambda op, url, ref: flaky(url, ref))
    monkeypatch.setattr(fetch_fang.time, "sleep", lambda s: None)
    out = tmp_path / "fang.csv"
    monkeypatch.setattr(fetch_fang, "OUT", str(out))
    monkeypatch.setattr(
        sys, "argv",
        ["fetch_fang.py", "--city", "bj", "--district", "15277", "--plate", "2", "--delay", "0"],
    )
    rc = fetch_fang.main()
    captured = capsys.readouterr().out
    # 必须重试而非直接 break
    assert rc == 0
    assert "retry" in captured.lower()
    assert "added=30" in captured
    # 没有静默提前中断
    assert "fetched_pages=3" in captured


def test_fetch_persistent_error_marks_slice_incomplete(tmp_path, monkeypatch, capsys):
    """持续 429 重试到上限后：journal 必须明确 incomplete/errors，不得伪装抓完。"""
    fake = FakeOpener({("15277", "2"): 100}, "bj")
    monkeypatch.setattr(fetch_fang, "opener", lambda: fake)
    def always_fail_2(op, url, ref):
        if "list_ajax_15277_2" in url and "page=2" in url:
            raise RuntimeError("HTTP 429 Too Many Requests")
        return op.fetch(url, ref)
    monkeypatch.setattr(fetch_fang, "get", always_fail_2)
    monkeypatch.setattr(fetch_fang.time, "sleep", lambda s: None)
    out = tmp_path / "fang.csv"
    monkeypatch.setattr(fetch_fang, "OUT", str(out))
    monkeypatch.setattr(
        sys, "argv",
        ["fetch_fang.py", "--city", "bj", "--district", "15277", "--plate", "2", "--delay", "0"],
    )
    rc = fetch_fang.main()
    captured = capsys.readouterr().out
    # 非零返回码 + journal 含 errors
    assert rc != 0
    assert "errors=" in captured
    assert "incomplete" in captured.lower() or "errors=1" in captured.replace(" ", "")


# —— 缺陷 3：journal 必须可机读（JSON 行） ——


def test_fetch_emits_json_journal(tmp_path, monkeypatch, capsys):
    """每轮结束输出一行 JSON journal，含 city/district/plate/planned/fetched/added/errors。"""
    fake = FakeOpener({("15277", "2"): 25}, "bj")
    monkeypatch.setattr(fetch_fang, "opener", lambda: fake)
    monkeypatch.setattr(fetch_fang, "get", lambda op, url, ref: op.fetch(url, ref))
    monkeypatch.setattr(fetch_fang.time, "sleep", lambda s: None)
    out = tmp_path / "fang.csv"
    monkeypatch.setattr(fetch_fang, "OUT", str(out))
    monkeypatch.setattr(
        sys, "argv",
        ["fetch_fang.py", "--city", "bj", "--district", "15277", "--plate", "2", "--delay", "0"],
    )
    fetch_fang.main()
    lines = capsys.readouterr().out.strip().splitlines()
    journal_lines = [l for l in lines if l.startswith("JOURNAL ")]
    assert journal_lines, f"no JOURNAL line in output: {lines}"
    j = json.loads(journal_lines[-1][len("JOURNAL "):])
    assert j["city"] == "北京"
    assert j["district"] == "15277"
    assert j["plate"] == "2"
    assert j["planned_pages"] == 3
    assert j["fetched_pages"] == 3
    assert j["added"] == 25
    assert j["errors"] == 0


def test_slice_urls_use_chinese_names_and_return_distinct_ids(tmp_path, monkeypatch):
    """两个板块必须携带各自中文名；假源站据此切片，禁止整城列表冒充新增。"""
    slices = [
        ("1", "44", "朝阳", "红庙", [101, 102]),
        ("987", "5499", "燕郊", "燕郊", [201, 202]),
    ]
    slice_names = {(d, p): (district, commerce) for d, p, district, commerce, _ in slices}
    seen_ids = {}

    def fake_get(op, url, ref):
        if "_list_pinggu_" in url:
            d, p = url.rsplit("_list_pinggu_", 1)[1].strip("/").split("_")
            return _list_page_html(20, *slice_names[(d, p)])
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        if query.get("district") is None or query.get("commerce") is None:
            return _html_with_items([901, 902])
        d, p = url.rsplit("list_ajax_", 1)[1].split("/", 1)[0].split("_")
        district, commerce = slice_names[(d, p)]
        assert query.get("district") == [district]
        assert query.get("commerce") == [commerce]
        ids = next(item[4] for item in slices if item[:2] == (d, p))
        seen_ids[(d, p)] = set(ids)
        return _html_with_items(ids)

    monkeypatch.setattr(fetch_fang, "opener", lambda: object())
    monkeypatch.setattr(fetch_fang, "get", fake_get)
    monkeypatch.setattr(fetch_fang.time, "sleep", lambda s: None)
    monkeypatch.setattr(fetch_fang, "OUT", str(tmp_path / "fang.csv"))

    for d, p, district, commerce, ids in slices:
        monkeypatch.setattr(sys, "argv", [
            "fetch_fang.py", "--city", "bj", "--district", d, "--plate", p, "--delay", "0",
        ])
        assert fetch_fang.main() == 0
        with open(fetch_fang.OUT, encoding="utf-8-sig", newline="") as f:
            written_ids = {int(r["xiaoqu_id"]) for r in csv.DictReader(f)}
        assert set(ids) <= written_ids

    assert len(seen_ids) == 2
    assert seen_ids[("1", "44")].isdisjoint(seen_ids[("987", "5499")])




def test_district_from_explicit_label_or_matching_slice(tmp_path, monkeypatch):
    output = tmp_path / "snapshot.csv"
    monkeypatch.setattr(fetch_fang,"OUT",str(output))
    monkeypatch.setattr(fetch_fang,"opener",lambda: object())
    monkeypatch.setattr(fetch_fang.time,"sleep",lambda _: None)
    page = (_html_with_items([1])
            + _html_with_items([2]).replace("朝阳-望京-测试","亦庄")
            + _html_with_items([3]).replace("朝阳-望京-测试","次渠"))
    monkeypatch.setattr(fetch_fang,"get",lambda op,url,ref:
                        page if "ajax" in url else _list_page_html(3,"大兴","亦庄"))
    monkeypatch.setattr(sys,"argv",["fetch","--city","bj","--district","1","--plate","2"])
    assert fetch_fang.main()==0
    with output.open(encoding="utf-8-sig",newline="") as f:
        assert [(r["district"],r["plate"]) for r in csv.DictReader(f)] == [
            ("朝阳","望京-测试"),("大兴","亦庄"),("","次渠")]
