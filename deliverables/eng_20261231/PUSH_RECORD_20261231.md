# 推送记录 · 2026-12-31 夜间轮（收尾版：远端已推送成功）

> 本文档在推送完成后回填。本地提交未再改动任何代码，仅补文档与归档。

## 1. 最终状态（已闭合）

| 项 | 值 |
|---|---|
| **本轮推送结果（主会话执行）** | **`4573488..20d15e5` 成功，fast-forward，未 force** |
| 推送后校验 SHA | `20d15e54263fef2b9dc900f4edafed5551cc9747`（2026-12-31 23:55 左右） |
| **收尾时实测远端 `origin/main`** | **`7adf57e4ef9aa118e2ed8a44900a50b6b155b573`** |
| 远端在本轮推送后的新增提交 | `7adf57e`「fix(period): 跨年 2026-12-31 后期号归零为 2027001（不再延续 2026 编号）」——**非本轮产物**，由其他任务在主会话之后推入；`20d15e5` 已确认是它的祖先 |
| 本轮起点（基线） | `4573488a9f3e3686abd3f25410752962263711c6` |
| 收尾文档提交 | 收尾文档提交（仅文档）随本次 docs-only 推送 **fast-forward 进入 `main`**；推送后远端 `main` 以 `git ls-remote origin refs/heads/main` 回读为准（本文档不写任何本地提交 SHA，避免自引用漂移） |

## 2. 本轮提交列表（`4573488..main`，按时间顺序）

| # | 提交 | 类型 | 内容 |
|---|---|---|---|
| 1 | `45c1ec6` | 落地轨 | `scripts/run_daily_core.py` 输入指纹复用 + `tests/unit/test_run_daily_core_cache_20261231.py`（6 条锁）+ 门禁日志 |
| 2 | `36cb8eb` | 探索轨 | 命题 P28/P28.1/P29/P30/P31/P32、`w1`–`w5` + 机检脚本、事前登记、实验日志、路线图、结果 JSON |
| 3 | `d35856b` | 合并 | **合并提交**（父：`4573488` + `36cb8eb`；`36cb8eb` 父链含 `45c1ec6`） |
| 4 | `b89e202` | 文档 | 日循环实跑报告与产物、py-spy 热点定位、前向登记打分、推送记录初版 |
| 5 | `b950b49` | 文档 | 更正归档文件计数（64 个 / 17 MB） |
| 6 | `eaccf35` | 文档 | 回填收口 SHA 引用、重建 bundle |
| 7 | `20d15e5` | 文档 | 文档引用改用合并提交 `d35856b`（避免自查 SHA 造成的循环） |

> 说明：第 3 步之后 `d35856b..20d15e5` 的后四个提交**全部是文档**，不含任何代码/测试/配置改动。

## 3. 推送过程（两段，均如实保留）

### 3.1 本沙箱：被凭据阻断

```
$ git push origin main
致命错误: could not read Username for 'https://github.com': terminal prompts disabled
```

- 依据：`gh auth status` → `You are not logged into any GitHub hosts`；环境无 `GH_TOKEN`/`GITHUB_TOKEN`。
- 按边界处理：**不接触、不写入任何凭据**，不配置 `credential.*`；改为生成 bundle 交接。

### 3.2 主会话：推送成功

- 结果：`git push` 成功 **`4573488..20d15e5`**，**fast-forward，无 force**。
- 推送后校验：`20d15e54263fef2b9dc900f4edafed5551cc9747 refs/heads/main`。

### 3.3 收尾复核：远端已再次前进（非本轮产物）

- 收尾时用 `git ls-remote origin refs/heads/main` + `git fetch origin main` **独立复核**：
  远端 `main` = **`7adf57e4ef9aa118e2ed8a44900a50b6b155b573`**，`git merge-base --is-ancestor 20d15e5 origin/main` → **是**，
  即本轮推送已完整落在远端历史上，`7adf57e` 是其后的独立提交。
- 处理：仅做**本地文档提交 rebase 到 `origin/main`**（无 push、无 force、不改代码），
  使收尾文档提交线性接在远端 `main` 之后；该提交随后续 **docs-only 推送 fast-forward 进入 `main`**，
  推送后远端 `main` 以 `git ls-remote origin refs/heads/main` 回读为准（此处不写本地提交 SHA）。
- **结论：本轮推送目标已达成且未被覆盖**；`7adf57e` 的归属不在本任务范围，未做任何改动。

## 4. bundle 校验描述（**已更正**）

- 产物：`main-20261231.bundle`（15 MB，`git bundle list-heads` → `20d15e5… refs/heads/main`）。
- **本沙箱内** `git bundle verify` 通过（"这个归档包记录一个完整历史"）——但这是**因为本仓库已包含全部对象**，
  该结论**不能**说明 bundle 在空仓库里自足。
- **实测**：在**不含前置对象**的外部仓库直接 `git fetch <bundle>` **失败（缺少前置对象）**，
  必须先把基线对象取到（`git fetch origin 4573488` 或先 clone 远端）才能安装。
- 结论：**该 bundle 不是对象自足的独立包**，使用时必须满足前置 `4573488`。
- 改进（下一轮执行）：
  1. 打包用 `git bundle create <f> --all`（或显式声明前置并写进文档：`4573488..main`）；
  2. 打包完成后**在一个干净临时克隆里做一次安装校验**（`git clone … && git fetch <bundle> && git merge --ff-only`），
     校验通过再交接；
  3. 归档清单里同时记录 bundle 的 `list-heads` 与前置 SHA。

## 5. 复现/使用步骤（前置已满足时）

```bash
# A. 正常路径（远端已含 20d15e5）
git fetch --all && git log --oneline -1 origin/main    # 期望 20d15e5

# B. 仅当需要从 bundle 恢复时：先满足前置，再安装
git clone <repo> work && cd work                       # 或 git init + git fetch origin 4573488
git fetch /path/to/main-20261231.bundle main:refs/remotes/handoff/main
git merge --ff-only refs/remotes/handoff/main
git rev-parse HEAD                                     # 期望 20d15e5
```

## 6. F 盘镜像与部署（只列步骤，不执行本地写入）

- `F:\cloud\luohan-code` 镜像：在**无运行、工作树干净**的窗口执行
  `git fetch && git merge --ff-only origin/main`，期望落到 **当前远端 `7adf57e`**
  （若只同步到本轮产物则至少应为 `20d15e5`）。
- 生产侧无需新增依赖、无需迁移数据；落地改动只影响 `scripts/run_daily_core.py`（云端/手动入口），
  不改变生产 16 步主链行为，可选择同步或不同步。
