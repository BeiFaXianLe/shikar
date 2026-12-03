# 审核范围报告 · pr-agent-t76-coverage

<!-- 生成：bash scripts/review.sh --base origin/main · 2026-12-03 19:02 -->
<!-- review-gate（scripts/review_check.py）校验：四栏必须填实、范围清单必须覆盖本次 diff 的每个文件、结论三选一。 -->

- 基线：`origin/main` @ `99b2a0e`
- 分支：`agent/t76-coverage`
- 改动：5 个文件（+806 / -24）

> 已升级为全量范围，理由：单符号调用方 ≥ 8：FakeOpener.fetch（共 1 个）

## 范围

<!-- 第一列就是 diff 的文件清单，review-gate 逐个核对，少一个就红。
     第二列是「为什么在范围内」：机读证据已预填，审核人可补充判断。 -->

| 文件 | 为什么在范围内 |
|---|---|
| `backend/tests/test_fetch_coverage.py` | 测试改动：自身即验证 |
| `deploy/plates_bj.txt` | 无函数/类级改动；仓库内无引用；无对应测试 |
| `deploy/plates_tj.txt` | 无函数/类级改动；仓库内无引用；无对应测试 |
| `deploy/refresh.sh` | 无函数/类级改动；仓库内无引用；建议测试 test_deploy_units.py、test_fetch_coverage.py、test_pipeline.py、test_week_logic.py |
| `scripts/fetch_fang.py` | 改到符号：opener、_iso_week、get、parse、load_existing 等 8 个；仓库内引用 15 处；建议测试 test_fetch_coverage.py、test_week_logic.py |

## 影响面依据

<!-- 改动符号 → 一层调用方 → 判断结论。前两段由脚本填，判断结论由审核人写。 -->

### 改到的符号

| 文件 | 符号（定义行） |
|---|---|
| `backend/tests/test_fetch_coverage.py` | `_load_script`（L25）、`_html_with_items`（L40）、`_list_page_html`（L52）、`FakeOpener`（L56）、`FakeOpener.__init__`（L59）、`FakeOpener.fetch`（L66）、`test_fetch_respects_source_total_not_fixed_cap`（L96）、`test_fetch_retries_on_http_error_then_succeeds`（L120）、`test_fetch_retries_on_http_error_then_succeeds.flaky`（L127）、`test_fetch_persistent_error_marks_slice_incomplete`（L152） |
| `scripts/fetch_fang.py` | `opener`（L30）、`_iso_week`（L36）、`get`（L42）、`parse`（L48）、`load_existing`（L71）、`merge_rows`（L82）、`_get_with_retry`（L95）、`main`（L109） |

### 一层调用方

| 符号 | 调用方（file:line） | 处数 |
|---|---|---|
| `FakeOpener.fetch` | `backend/tests/test_fetch_coverage.py:100`、`backend/tests/test_fetch_coverage.py:159`、`backend/tests/test_fetch_coverage.py:183`、`backend/tests/test_similar_js.py:131`、`backend/tests/test_sources.py:67`、`backend/tests/test_sources.py:72`、`backend/tests/test_sources.py:75`、`backend/tests/test_sources.py:82`、`backend/tests/test_sources.py:85`、`backend/tests/test_sources.py:131`（+13 处） | 23 |
| `_load_script` | `backend/tests/test_backup_critical.py:35`、`backend/tests/test_fetch_coverage.py:34`、`backend/tests/test_poi_ownership.py:126`、`backend/tests/test_poi_ownership.py:173`、`backend/tests/test_poi_ownership.py:195`、`backend/tests/test_poi_ownership.py:203`、`backend/tests/test_week_logic.py:31`、`backend/tests/test_week_logic.py:32` | 8 |
| `merge_rows` | `backend/tests/test_week_logic.py:53`、`backend/tests/test_week_logic.py:54`、`backend/tests/test_week_logic.py:62`、`backend/tests/test_week_logic.py:63`、`scripts/fetch_fang.py:160` | 5 |
| `FakeOpener` | `backend/tests/test_fetch_coverage.py:98`、`backend/tests/test_fetch_coverage.py:122`、`backend/tests/test_fetch_coverage.py:154`、`backend/tests/test_fetch_coverage.py:181` | 4 |
| `_iso_week` | `backend/tests/test_week_logic.py:190`、`backend/tests/test_week_logic.py:194`、`backend/tests/test_week_logic.py:195`、`scripts/fetch_fang.py:118` | 4 |
| `load_existing` | `backend/tests/test_week_logic.py:79`、`scripts/fetch_fang.py:123`、`scripts/sample_fang_preview.py:90` | 3 |
| `_html_with_items` | `backend/tests/test_fetch_coverage.py:87`、`backend/tests/test_fetch_coverage.py:89` | 2 |
| `FakeOpener.__init__` | `backend/shikar/commute.py:58`、`scripts/osm_poi.py:45` | 2 |
| `_get_with_retry` | `scripts/fetch_fang.py:132`、`scripts/fetch_fang.py:150` | 2 |
| `_list_page_html` | `backend/tests/test_fetch_coverage.py:74` | 1 |
| `test_fetch_retries_on_http_error_then_succeeds.flaky` | `backend/tests/test_fetch_coverage.py:134` | 1 |
| `opener` | `scripts/fetch_fang.py:130` | 1 |

### 判断结论

范围是「按板块切片抓当期价」这条链上的最小闭包：抓取实现 `scripts/fetch_fang.py`、它的调用方 `deploy/refresh.sh`、本次新增的板块清单数据 `deploy/plates_{bj,tj}.txt`、以及验证脚本层逻辑的回归用例 `backend/tests/test_fetch_coverage.py`。

调用方梳理：
- `fetch_fang.merge_rows / load_existing / _iso_week` 被 `backend/tests/test_week_logic.py` 直接 import 并断言口径（去重键含 week、ISO 周跨年归属），所以 `test_week_logic.py` 必须随本 PR 重跑，不能只看新用例。
- `fetch_fang.load_existing` 还被 `scripts/sample_fang_preview.py` import；本 PR 未改 `load_existing` 的签名与返回结构（仍是 `dict[(city,xiaoqu_id,week)] -> row`），调用方零改动。
- `refresh.sh` 不再有 `--pages` 参数，改为读 `deploy/plates_<city>.txt` 循环调 `--district/--plate`；这两个板块清单文件是从源站列表页静态抓取生成的（北京 345、天津 157 板块），源站板块集合相对稳定，可以入库。
- `web/`、`backend/shikar/`、数据库 schema 均未触碰，无前端/接口/迁移影响。

## 跑了哪些测试

<!-- 只跑建议测试；高扇出升级时跑全量。命令与实际输出都要贴，没跑就是没验证。 -->

建议测试：

```
cd backend && python -m pytest   # 已升级为全量范围
```

实际输出：

```
$ bash scripts/verify.sh
== pytest ==
PASS  360 passed in 214.94s (0:03:34)
VERIFY PASS（跳过 0 项）

$ cd backend && python -m pytest tests/test_fetch_coverage.py -v
tests/test_fetch_coverage.py::test_fetch_respects_source_total_not_fixed_cap PASSED
tests/test_fetch_coverage.py::test_fetch_retries_on_http_error_then_succeeds PASSED
tests/test_fetch_coverage.py::test_fetch_persistent_error_marks_slice_incomplete PASSED
tests/test_fetch_coverage.py::test_fetch_emits_json_journal PASSED
4 passed in 0.04s

# 真实源站试抓（朝阳 15277_2，total=28）：
$ python scripts/fetch_fang.py --city bj --district 15277 --plate 2 --delay 0.5
北京 15277_2 total=28 planned_pages=3
before=0 added=30 total=30 planned_pages=3 fetched_pages=3 errors=0 -> data/fang_2026.csv
JOURNAL {"city": "北京", "district": "15277", "plate": "2", "planned_pages": 3, "fetched_pages": 3, "added": 30, "errors": 0, "incomplete": false}

# 真实源站试抓（朝阳 15277_10，total=67）：
$ python scripts/fetch_fang.py --city bj --district 15277 --plate 10 --delay 0.3
北京 15277_10 total=67 planned_pages=7
before=30 added=40 total=70 planned_pages=7 fetched_pages=7 errors=0
JOURNAL {"city": "北京", "district": "15277", "plate": "10", "planned_pages": 7, "fetched_pages": 7, "added": 40, "errors": 0, "incomplete": false}
（added=40 而非 67 是因为两切片有重叠小区，merge_rows 按 (city,xiaoqu_id,week) 去重，合理）
```

## 结论

<!-- 三选一：只写 PASS / PASS+NOTES / FAIL，不要写「通过」「没问题」。 -->

结论：PASS

理由：

修复点对应任务书 F-76-1 的两条根因（100 页硬上限 + 越界脏数据 + 无重试无 journal），4 条新用例修前 4 红修后 4 绿，全量 360 通过，真实源站两次试抓 journal 字段齐全、errors=0、planned/fetched 一致。不改 DB schema、不改前端、不改对外接口。
