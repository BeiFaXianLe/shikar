# 复验报告 · PR #53 @ 27e963d（发布成功后把 HEAD 对齐到发布提交，消除幽灵改动，2026-11-23 23:3x，代码审核智能体）

> 被测：`27e963d`（已合入 main）。验证环境：独立 worktree `D:/AI-workspace/狩猎/shikar-verify-main`（detached `8989625`）＋ 线上 `192.144.183.46` 只读核对。
> 验证者：**代码审核智能体**（非作者）。
> **结论一句话：`PASS`——`align_git_head()` 在服务器 `deploy/release.sh` 里真实存在且已生效（服务器 HEAD = `.deployed-release` 的 COMMIT = `27e963d`），走的是 `reset --mixed`（不动工作区，`data/` 未被触碰），幂等路径同样调用；线上只有 `.gitignore` 与 `docs/` 两条真实落后差异，不存在「幽灵改动」。**

## 1. `align_git_head()` 存在且在两条路径上都被调用 —— PASS

服务器 `/opt/shikar/deploy/release.sh` 实测行号与内容：

```
239:# 把 HEAD 与 index 对齐到发布的提交，但**不动工作区**（reset --mixed）。
244:align_git_head() {
246:  git -C "$APP_DIR" reset --mixed "$1" >/dev/null 2>&1 || \
254:  align_git_head "$TARGET"      ← 幂等路径
362:  # 把 HEAD 与 index 对齐到本次发布的提交（原因见 align_git_head）
363:  align_git_head "$TARGET"      ← 成功路径
```

与提交 `27e963d` 的 `deploy/release.sh` `git diff` 为**空**，即线上跑的就是本 PR 的代码 ✓。

## 2. 幂等路径同样对齐 —— PASS（线上实测）

```
$ bash deploy/release.sh --dry-run --yes
[23:08:23] 目标提交：27e963d  fix(deploy): 发布成功后把 HEAD 对齐到发布提交，消除幽灵改动 (#53)
[23:08:23] 代码已是 27e963d（幂等跳过同步）
[23:08:23] 健康检查通过（第 1s）：http://127.0.0.1:8080/api/health
[23:08:24] 冒烟检查通过：/api/overview 有 week 且有城市数据
[23:08:24] 服务健康，无需操作
EXIT=0
```

幂等路径（`254: align_git_head "$TARGET"`）确实被走到，且干跑后 `.deployed-release` 未被改写（仍是 `RELEASE_ID=20261123-170942` / `AT=2026-11-23T17:10:26+0800`）✓。

## 3. 「不动 data/」 —— PASS

线上 `data/` 指纹实测，与 PR #53 正文记录逐字相同：

```
$ stat -c "%n %s %y" /opt/shikar/data/shikar.db /opt/shikar/data/fang_2026.csv
/opt/shikar/data/shikar.db 259547136 2026-11-23 11:07:11.978629957 +0800
/opt/shikar/data/fang_2026.csv 323706 2026-11-23 16:36:23.094191670 +0800
```

`reset --mixed` 只重置 HEAD 与 index、不碰工作区，因此 `data/`（受版本控制且每周被 `refresh.sh` 写入）不会被回退——实现层面与实测一致 ✓。PR 正文「不用 `git reset --hard`」这一设计决定正确。

## 4. 「幽灵改动」是否消除 —— PASS

```
$ git -C /opt/shikar status --porcelain
 M .gitignore
 M "docs/发布与回滚.md"
```

**没有任何 `backend/` `web/` `scripts/` `deploy/` 条目**——即「刚发布的文件被报成未提交改动」这一原始症状确实消除 ✓。剩下两条是 `.gitignore` 与 `docs/` 不在发布同步范围导致的**真实落后**（详见 `docs/52-复验-PR50-服务器git归位与产物隔离.md` 第 3 节），不是本 PR 的回归。

## 5. 全量门禁 —— PASS

`bash scripts/verify.sh` → **VERIFY PASS（跳过 0 项），345 passed**（见 `docs/50-复验-PR43-pstack工程化.md` 第 1 节）。

## 6. 结论

**最终结论：`PASS`**

- 无阻断项。
- 关联 NOTES（记在 #50 的复验里，不在本 PR 判）：服务器 `.gitignore` 未随发布同步，ignore 规则只存在于 `.git/info/exclude`，换机即失效。
