# 审核范围报告 · pr-worktree-f76-slice-params

<!-- 生成：bash scripts/review.sh --base origin/main · 2026-12-04 13:12 -->
<!-- review-gate（scripts/review_check.py）校验：四栏必须填实、范围清单必须覆盖本次 diff 的每个文件、结论三选一。 -->

- 基线：`origin/main` @ `8b255c6`
- 分支：`worktree-f76-slice-params`
- 改动：2 个文件（+60 / -5）

> 已升级为全量范围，理由：单符号调用方 ≥ 8：FakeOpener.fetch（共 1 个）

## 范围

<!-- 第一列就是 diff 的文件清单，review-gate 逐个核对，少一个就红。
     第二列是「为什么在范围内」：机读证据已预填，审核人可补充判断。 -->

| 文件 | 为什么在范围内 |
|---|---|
| `backend/tests/test_fetch_coverage.py` | 测试改动：自身即验证 |
| `scripts/fetch_fang.py` | 改到符号：opener、_iso_week、get、parse、load_existing 等 8 个；仓库内引用 15 处；建议测试 test_fetch_coverage.py、test_week_logic.py |

## 影响面依据

<!-- 改动符号 → 一层调用方 → 判断结论。前两段由脚本填，判断结论由审核人写。 -->

### 改到的符号

| 文件 | 符号（定义行） |
|---|---|
| `backend/tests/test_fetch_coverage.py` | `_load_script`（L27）、`_html_with_items`（L42）、`_list_page_html`（L54）、`FakeOpener`（L59）、`FakeOpener.__init__`（L62）、`FakeOpener.fetch`（L69）、`test_fetch_respects_source_total_not_fixed_cap`（L99）、`test_fetch_retries_on_http_error_then_succeeds`（L123）、`test_fetch_retries_on_http_error_then_succeeds.flaky`（L130）、`test_fetch_persistent_error_marks_slice_incomplete`（L155） |
| `scripts/fetch_fang.py` | `opener`（L34）、`_iso_week`（L40）、`get`（L46）、`parse`（L52）、`load_existing`（L75）、`merge_rows`（L86）、`_get_with_retry`（L99）、`main`（L113） |

### 一层调用方

| 符号 | 调用方（file:line） | 处数 |
|---|---|---|
| `FakeOpener.fetch` | `backend/tests/test_fetch_coverage.py:103`、`backend/tests/test_fetch_coverage.py:162`、`backend/tests/test_fetch_coverage.py:186`、`backend/tests/test_similar_js.py:131`、`backend/tests/test_sources.py:67`、`backend/tests/test_sources.py:72`、`backend/tests/test_sources.py:75`、`backend/tests/test_sources.py:82`、`backend/tests/test_sources.py:85`、`backend/tests/test_sources.py:131`（+13 处） | 23 |
| `_load_script` | `backend/tests/test_backup_critical.py:35`、`backend/tests/test_fetch_coverage.py:36`、`backend/tests/test_poi_ownership.py:126`、`backend/tests/test_poi_ownership.py:173`、`backend/tests/test_poi_ownership.py:195`、`backend/tests/test_poi_ownership.py:203`、`backend/tests/test_week_logic.py:31`、`backend/tests/test_week_logic.py:32` | 8 |
| `merge_rows` | `backend/tests/test_week_logic.py:53`、`backend/tests/test_week_logic.py:54`、`backend/tests/test_week_logic.py:62`、`backend/tests/test_week_logic.py:63`、`scripts/fetch_fang.py:170` | 5 |
| `_html_with_items` | `backend/tests/test_fetch_coverage.py:90`、`backend/tests/test_fetch_coverage.py:92`、`backend/tests/test_fetch_coverage.py:223`、`backend/tests/test_fetch_coverage.py:230` | 4 |
| `FakeOpener` | `backend/tests/test_fetch_coverage.py:101`、`backend/tests/test_fetch_coverage.py:125`、`backend/tests/test_fetch_coverage.py:157`、`backend/tests/test_fetch_coverage.py:184` | 4 |
| `_iso_week` | `backend/tests/test_week_logic.py:190`、`backend/tests/test_week_logic.py:194`、`backend/tests/test_week_logic.py:195`、`scripts/fetch_fang.py:122` | 4 |
| `load_existing` | `backend/tests/test_week_logic.py:79`、`scripts/fetch_fang.py:127`、`scripts/sample_fang_preview.py:90` | 3 |
| `_list_page_html` | `backend/tests/test_fetch_coverage.py:77`、`backend/tests/test_fetch_coverage.py:220` | 2 |
| `FakeOpener.__init__` | `backend/shikar/commute.py:58`、`scripts/osm_poi.py:45` | 2 |
| `_get_with_retry` | `scripts/fetch_fang.py:136`、`scripts/fetch_fang.py:160` | 2 |
| `test_fetch_retries_on_http_error_then_succeeds.flaky` | `backend/tests/test_fetch_coverage.py:137` | 1 |
| `opener` | `scripts/fetch_fang.py:134` | 1 |

### 判断结论

仅 `main()` 在已取得列表页后解析中文名并编码进 ajax URL。生产唯一调用方 `deploy/refresh.sh` 的 CLI 不变；`load_existing` 被历史采样脚本复用但本次未改。无数据库、缓存、MQ 或并发改动；CSV 与 JOURNAL 契约不变。范围生成器把同名测试辅助符号误计为高扇出，实际生产影响仅为抓取 URL 参数，全量测试已覆盖既有调用方。

## 跑了哪些测试

<!-- 只跑建议测试；高扇出升级时跑全量。命令与实际输出都要贴，没跑就是没验证。 -->

建议测试：

```
cd backend && python -m pytest   # 已升级为全量范围
```

实际输出：

```
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 bash scripts/verify.sh
→ PASS backend/ + scripts/ 编译通过；Shell/JS/静态引用通过
→ 363 passed in 220.83s (0:03:40)；VERIFY PASS（跳过 0 项）
旧实现定向红测 → assert {101, 102} <= {901, 902}，exit=1
真实源站试抓 → 红庙 23 条；燕郊新增 104 条；两切片交集 0
燕郊 page 13 empty → incomplete=true，保留既有 P2 风险，不扩大本轮范围
```

## 结论

<!-- 三选一：只写 PASS / PASS+NOTES / FAIL，不要写「通过」「没问题」。 -->

结论：PASS+NOTES

理由：

开发范围自检：两处目标文件及门禁要求的范围报告均已覆盖，修复不改变接口或数据格式。提前空页仍返回 rc=0 的既有问题留待独立审核判断。
