# 复验报告 · PR #43 @ 49318f6（pstack 工程化：CI 门禁 / PR 模板 / 幂等发布 / 一键 verify，2026-11-23 23:0x，代码审核智能体）

> 被测：`49318f6`（已合入 main，main 当前头 `8989625`）。验证环境：独立 worktree `D:/AI-workspace/狩猎/shikar-verify-main`（detached HEAD `8989625`，不在开发分支上，不改任何文件）。
> 验证者：**代码审核智能体**（非本 PR 作者；作者为开发智能体 / 宝拉）。
> 复验口径：按 PR #43 正文「完成条件」逐条复跑，CI 绿不算验证结论；线上事实一律现连 `192.144.183.46` 只读核。
> **结论一句话：`PASS+NOTES`——门禁四件套（CI 入口统一、PR 模板三段式、幂等发布、一键 verify）在 main 与线上均实测成立；但 PR 自身从未被「独立验证」栏位签过，且今天 7 个 PR 是靠这套门禁里唯一那项 CI 绿的「替代品」放行的，流程缺口不在本 PR 代码本身。**

## 1. 一键 verify：本地与 CI 同一入口 —— PASS

本机（Git Bash，Python 3.14.3）独立 worktree 实跑：

```
$ bash scripts/verify.sh
shikar verify · 2026-11-23 23:05:19 · 8989625
== Python 语法 (compileall) ==
PASS  backend/ + scripts/ 编译通过
== Shell 语法 (bash -n) ==
PASS  deploy/*.sh + scripts/verify.sh 语法通过
== 前端静态资源 ==
PASS  web/*.js 语法通过
PASS  web/index.html 本地资源引用齐全
== pytest ==
PASS  345 passed in 173.17s (0:02:53)
VERIFY PASS（跳过 0 项）
```

独立全量 pytest（不经 verify.sh，直接 `cd backend && python -m pytest -v -p no:cacheprovider`）：**345 passed in 173.45s**，与 verify.sh 汇总行一致。

## 2. CI 确实调用同一个入口 —— PASS

`.github/workflows/ci.yml`（main 版本）三个 job：

| job 名 | 触发 | 实际跑什么 |
|---|---|---|
| `verify（pytest + 静态门禁）` | pull_request / push main | `run: bash scripts/verify.sh` —— 与本地同一入口 ✓ |
| `shellcheck（发布脚本）` | 同上 | `shellcheck -S warning deploy/release.sh deploy/set-gh-token.sh deploy/install-timers.sh scripts/verify.sh` |
| `依赖漏洞体检（仅定时/手动，不阻断合并）` | schedule / workflow_dispatch | `pip-audit`，`continue-on-error: true`，不阻断 ✓ |

CI run 实测（`gh run list`）：main 上 `45187938594`（8989625）、`45148687516`（e6acc74）、`45148330589`（6956771）三条 push run 全 `success`。

## 3. PR 模板三段式与独立验证三态 —— PASS（结构成立，内容空缺）

`.github/pull_request_template.md` 现存章节齐全：`## 目标` / `## 完成条件` / `## 不做` / `## 改动` / `## 证据` / `## 关联` / `## 审核（三段式，见 docs/19 §5）`（必改 P0/P1 表、建议改 P2 表、可接受风险 P3 表）/ `## 独立验证（由**没有参与实现**的人填写）`（验证者字段 + `PASS` / `PASS+NOTES` / `FAIL` 三态复选框 + 「作者不要勾上面的结论；勾了也不算」）/ `## 合并`（「人工确认可以合并」）。

**同时复跑发现（这是本 PR 之外的流程缺口，不判本 PR FAIL）**：该模板从 13:49 起生效，但今天 7 个已合并 PR 的正文里，这三张审核表与独立验证三态**全是未勾选的空模板**（`#43` 正文里仍是 `验证者：<待填>` 与三个未勾选复选框），却全部被合并。**模板存在 ≠ 门禁存在**——没有任何脚本读这两栏，合并按钮只认 CI 绿。

## 4. 发布脚本幂等 / 可干跑 / 失败自动回滚 / 不碰 data —— PASS（线上实测）

线上 `/opt/shikar` 只读干跑（**不执行发布**）：

```
$ ssh ubuntu@192.144.183.46 'cd /opt/shikar && bash deploy/release.sh --dry-run --yes'
[23:08:23] 发布：/opt/shikar  目标 ref=main  dry-run=1
[23:08:23] 目标提交：27e963d  fix(deploy): 发布成功后把 HEAD 对齐到发布提交，消除幽灵改动 (#53)
[23:08:23] 代码已是 27e963d（幂等跳过同步）
[23:08:23] 健康检查通过（第 1s）：http://127.0.0.1:8080/api/health
[23:08:24] 冒烟检查通过：/api/overview 有 week 且有城市数据
[23:08:24] 服务健康，无需操作
EXIT=0
```

干跑后核对：`.deployed-release` 内容未被改动（`COMMIT=27e963d… RELEASE_ID=20261123-170942 AT=2026-11-23T17:10:26+0800`），未生成新发布点，服务仍 `active`。

- 幂等：同一 ref 重复跑 → 「代码已是 27e963d（幂等跳过同步）」，退出 0 ✓
- 可干跑：`--dry-run` 存在且生效，退出 0、零改动 ✓
- 失败自动回滚：`deploy/release.sh` 中 `report_rollback()` 按「还原成功/失败」「重启成功/失败」「健康通过/未通过」三态分别给出退出码与提示（`release.sh:116-144`），回滚只依赖 `.releases/<ID>/code.tar.gz` ✓
- 不碰 `data/`：脚本头注释与实现均限定只同步 `backend/ web/ scripts/ deploy/`，`data/` 与 `.secrets/` 明确排除；线上 `data/shikar.db` 的 size/mtime 在干跑前后未变（`259547136 @ 2026-11-23 11:07:11.978629957`）✓

## 5. 结论

| 判定项 | 结果 |
|---|---|
| CI 与本地同一入口 | PASS |
| PR 模板三段式 + 独立验证三态结构 | PASS |
| 发布脚本幂等 / 干跑 / 回滚 / 不碰 data | PASS |
| 本 PR 是否被「独立验证」签过 | **否**（正文三态空缺；本次补签） |

**最终结论：`PASS+NOTES`**

**可接受风险（P3）**：本 PR 只提供工具与模板，不负责执行；今天流程没跑起来是「没有拦截」的问题，不是本 PR 交付物有缺陷。已在合并门禁主线（`scripts/check_pr_review.sh` + CI 流程门禁 job + 分支保护 required check）中另案处理，与本复验互不重叠。

**建议改（P2）**：把 `deploy/release.sh --dry-run` 与幂等路径纳入 CI 或运维巡检，避免「幂等」只在上线当天被人工验证过一次。
