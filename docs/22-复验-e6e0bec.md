# 复验报告 · PR #32 @ e6e0bec（2026-11-21，testWorker 独立复验）

> 口径：只陈述实测与 docs/20 对照，不下合入判断。环境：独立 worktree 检出 e6e0bec（393605f catalog 距离排序下推 + e6e0bec commute/api 公交错误分类），Python 3.14.3 / pytest 9.0.3，未触碰主工作区冻结改动，未合并 PR。
> **总结论：docs/21 三项修复目标（P1-2 错误分类 / P1-3 全局距离排序 / 回归用例）全部验证通过；但发现 1 项并发锁缺陷 FAIL（自 e66303d 起就存在，非本次引入），合入前需开发侧处理。**

## 1. 测试套件 —— PASS

| 项 | 实测 | 判定 |
|---|---|---|
| 全量 pytest | **266 passed in 63.62s**（与 Codex 自述一致） | PASS |
| 专项 | test_commute 18 + test_osm_poi 2 = 20 例逐条 -v，全 PASSED（含 docs/21 新增 3 例：空间排序 / 公交全失败 502 / 部分失败 200+partial） | PASS |

## 2. probe B：公交上游整体失败 —— PASS（真实 HTTP）

- 环境：临时种子库 + 独立实例 :8099（未配置 BAIDU_AK，即真实「上游全挂」）。
- 实测：`GET /api/commute?...&mode=transit` → **HTTP 502 + error_type=upstream**，`stats.failed=3 / attempted=3`（连续 3 次失败即短路，未烧完 40 个 OD 配额），响应含 `partial=true`（failed>0，与 docs/21 规格一致）。
- 部分失败（200+partial=true）的真实上游场景无法在本机构造（需能部分失败的 AK），由 mock 用例 `test_transit_partial_failure_returns_200_with_partial` 覆盖（266 全绿中）；真实部分失败场景标 **inconclusive**，待生产执行窗口。

## 3. probe C：全局距离排序 —— PASS

- 环境：自建 250 个带坐标小区（V001–V250，构造上最近的 50 个名称序最靠后），复现「250 命中、最近者名称序靠后」场景。
- 实测（直连 select_commute_candidates，与 server 相同的 BD09→WGS84 入参路径）：matched=256 / with_coords=250 / **candidates=200 且候选集 ≡ 全局真值最近 200（逐 id 集合相等）**，名称序前 50 的远端小区不再占名额；API 响应 items 全部来自候选集。P1-3「只在前 200 条内排序」缺陷确认已修。
- 用例有效性：3 条新用例在 266 全绿中通过（Codex 声称的「修复前必失败」未由我复跑，标按其自述采信、不做合入依据）。

## 4. 并发口径 —— **FAIL（新发现）**

- 缓存命中并发：6 并发同坐标对（命中后无写）多轮全 200 —— 与 e66303d 时一致。
- **冷缓存并发写（每轮 6 个全新坐标对，必现缓存未命中写）：driving 6 并发 ×10 轮 → 37–47×500「内部错误: database is locked」，仅 21–24×200**。transit 因上游全挂走 502，不受影响。
- **归因**：`commute_for` 中 `save()` 逐条 `execute` 但 `conn.commit()` 在整段 OSRM 网络循环之后——写事务横跨数秒网络调用；多个并发请求各持独立连接的未决写事务互等，`busy_timeout=5000` 耗尽 → `sqlite3.OperationalError: database is locked` → 未分类 → 500。
- **该缺陷自 e66303d 起就存在**：同一压测方法在 e66303d + 有坐标数据库上复现 39×500（我此前对 e66303d 的「60/60 零 500」是在缓存命中/空坐标库场景跑的，存在盲区，特此更正）。
- Codex 的 `test_concurrent_commute_distinct_coords_no_500` 通过的原因：OSRM 被 mock，事务微秒级完成，无真实持锁窗口——**该用例覆盖不到真实网络持锁场景**。
- 修复方向（供开发参考，非我的决定）：按批 commit 短事务（每批 OSRM 返回后立即提交）/ 启用 WAL / 写路径 BEGIN IMMEDIATE + 重试。任选其一后需用「冷缓存 6 并发 × 全新坐标」口径回归。

## 5. health 不阻塞 —— PASS

并发通勤轰炸期间连续采样 /api/health 4537 次，最大延迟 27.2ms，无阻塞。

## 结论对照 docs/20

- docs/21 的 P1-2 / P1-3 修复目标：实测通过。
- 新增 FAIL：并发冷缓存写锁死（e66303d 引入、e6e0bec 继承，测试未覆盖真实持锁窗口）——属 P1-1（并发 500）范畴的未清余项，按「P0/P1 必改未清不签字」规则处理，供审核权裁定。
- 验证环境已全部清理（实例 / worktree / 临时库 / 探针脚本）。
