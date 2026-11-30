# 复验报告 · PR #50 @ 2b33181（服务器 git 归位收尾 + 部署产物不再污染 git status，2026-11-23 23:2x，代码审核智能体）

> 被测：`2b33181`（已合入 main）。验证环境：独立 worktree `D:/AI-workspace/狩猎/shikar-verify-main`（detached `8989625`）＋ 线上 `192.144.183.46` 只读核对。
> 验证者：**代码审核智能体**（非作者）。
> **结论一句话：`PASS+NOTES`——「归位」这一半成立（服务器 HEAD 与 `.deployed-release` 一致、四条关键文件内容未被改动、`data/shikar.db` 指纹未变）；但「部署产物不再污染 git status」这一半**只做到一半**：`git status` 现在仍显示 `.gitignore` 与 `docs/发布与回滚.md` 为 M，且 `.gitignore` 的改动方向是**被删掉了 8 行**，与 PR 描述的「补三条 ignore 规则」相反。**

## 1. 归位本身 —— PASS

线上实测（只读）：

```
$ git -C /opt/shikar rev-parse --short HEAD
27e963d
$ cat /opt/shikar/.deployed-release
COMMIT=27e963d612ed190ec88021324d786f8de700810a
REF=main
RELEASE_ID=20261123-170942
AT=2026-11-23T17:10:26+0800
$ git -C /opt/shikar status --porcelain
 M .gitignore
 M "docs/发布与回滚.md"
```

- HEAD（`27e963d`）与 `.deployed-release` 的 `COMMIT` **完全一致** ✓
- `data/shikar.db` 指纹未变：`259547136 @ 2026-11-23 11:07:11.978629957`，与 PR #50 完成条件里记录的数值逐字相同 ✓
- 服务正常：`systemctl is-active shikar` → `active`；`/api/health` → `{"status": "ok"}` ✓

## 2. 归位未改动被跟踪文件内容 —— PASS（实测复核）

服务器工作区 `deploy/release.sh` 与提交 `27e963d` 的同名文件 `git diff` 为**空**，即服务器上的发布脚本与仓库版本逐字相同（`align_git_head` 的 `reset --mixed` 只动 HEAD 与 index，不动工作区）——**「归位未覆盖内容」这一条在代码与运行态两侧都成立** ✓。

## 3. 部署产物不污染 git status —— **部分 PASS，有实质偏差**

服务器的 `.git/info/exclude` 实测已含三条（这是本 PR 在服务器侧另做的部分）：

```
# 部署产物与历史备份（2026-11-23 加入，避免发布后 git status 变脏）
/.deployed-release
/.releases/
data/*.bak-*
```

实测效果：`git status --porcelain` 的输出里**没有** `backend/` `web/` `scripts/` `deploy/` 这些刚发布的代码目录，`.deployed-release` 与 `.releases/` 也没出现——**「刚发布的文件被报成未提交改动」这个原始症状确实消除了** ✓。

**但 `git status` 并非干净**，剩两条 M：

```
$ git -C /opt/shikar diff --stat .gitignore
 .gitignore | 8 --------
$ git -C /opt/shikar diff .gitignore
@@ -37,11 +37,3 @@
-
-# 部署产物（deploy/release.sh 生成，不能进版本库）
-# 不加这三条，每次发布后服务器 git status 都会变脏，下次就会有人以为代码漂移
-/.deployed-release
-/.releases/
-
-# 历史遗留的固定名/日期备份（old 时代的整库快照，非构建产物）
-data/*.bak-*
```

**方向是反的**：仓库 `main` 的 `.gitignore` 里**有**这三条 ignore 规则，而服务器工作区里的 `.gitignore` **没有**（比 main 少 8 行）。即服务器的文件内容比 main 旧。PR #50 正文写的是「`.gitignore` 补 `/.deployed-release`、`/.releases/`、`data/*.bak-*`」——在仓库侧属实，但服务器侧因为 `release.sh` 的同步范围只含 `backend/ web/ scripts/ deploy/`，**`.gitignore` 根本不会被同步过去**，于是服务器永远是旧版 .gitignore，只能靠 `.git/info/exclude` 打补丁。

**影响面**：

1. 服务器 `git status` 永远带 2 条 M（`.gitignore` 与 `docs/发布与回滚.md`），PR #53 正文里也是这么承认的（「它们落后于 main 属真实差异，不是幽灵改动」）。这**不是**本 PR 的回归，但意味着「归位后 git status 干净」这个原始诉求**没有真正达成**。
2. 更实际的风险：`.gitignore` 缺失期间若有人在服务器上 `git add -A` 或跑任何会写 index 的命令，`.deployed-release` / `.releases/` 会被当成待提交内容；`.git/info/exclude` 是**本机配置、不随仓库走**，一旦服务器重装或换机就彻底失效，而 `.gitignore` 里的那三条才是唯一随代码走的防线——而它恰好没同步过去。
3. `docs/发布与回滚.md` 的 M 同理（`docs/` 不在同步范围内）。

**处置建议（P2）**：

- 要么把 `.gitignore` 与 `docs/` 纳入 `release.sh` 的同步范围（但 `docs/` 会拉大同步面，需评估）；
- 要么在 `release.sh` 的 `align_git_head()` 之后追加一步「把 `.gitignore` 从目标提交取出覆盖到工作区」，让服务器与仓库一致；
- 要么承认「服务器 status 允许固定 2 条 M」，并在 `docs/发布与回滚.md` 里写死这条口径（现状已如此），同时把 `.git/info/exclude` 的三行改为「由 release.sh 幂等写入」，消除「换机即失效」的隐患。

以上三条都需要动 `release.sh`，属独立改动，**不在本次复验范围内**，交宝拉决定。

## 4. 结论

**最终结论：`PASS+NOTES`**

- PASS：归位成立（HEAD 与发布点一致）、关键文件内容未被覆盖、`data/shikar.db` 指纹未变、服务健康、「刚发布文件被报成未提交」这一原始症状已消除。
- NOTES（不阻断、需处置）：服务器 `git status` 仍固定 2 条 M；`.gitignore` 的 ignore 规则**没同步到服务器**，服务器侧完全依赖不随仓库走的 `.git/info/exclude`，换机即失效。
