# 2026-12-29 推送与版本记录

| 项 | 值 |
|---|---|
| 基线 `main` | `dac93e11075ae55b977916c30338902f8ae202af` |
| 探索/工程分支 | `research/radical-20261229`（自基线拉出，已 `--no-ff` 合并回本地 `main`） |
| 工程修复提交 | `14f3bd2` `fix(daily-core): 手动入口剔除 date 列 + PL5_OFFLINE 离线模式 + 核心六段执行器` |
| 探索产出提交 | `2ed46d8` `research(radical-20261229): 命题18-21 + 四方向实验 + 日循环运行归档` |
| 合并提交（`--no-ff`） | `d0c198955e6dde4888857d6dfa05408cf8209a19` |
| 本地 `main` HEAD | 见 `git rev-parse main`（随本文件所在提交递增） |
| 远端 `origin/main` | **未更新**，仍为 `dac93e1`（推送被凭据阻断，见下） |

## 推送状态（如实记录）

```
$ git push origin main
致命错误：could not read Username for 'https://github.com': terminal prompts disabled
```

- 环境事实：`GIT_TERMINAL_PROMPT=0`；`git config` 无 `credential.helper`；
  `~/.git-credentials` 不存在；`gh auth status` = 未登录任何 GitHub 主机。
- 因此本轮**无法完成 GitHub 推送**。`git ls-remote`（只读）可用，远端 `main` 仍为 `dac93e1`。
- 处置：已生成本地增量 bundle，供具备凭据的会话直接快进合并，避免重新计算：

```
/home/trae/pl5-archive/2026-12-29/engineering/luohan-code-main-20261229.bundle
  生成：git bundle create <path> dac93e1..main
  使用：git fetch <path> main:refs/heads/import-20261229
        git switch main && git merge --ff-only import-20261229 && git push origin main
```

- 本地 `main` 与云端工作树**完全一致**（`git status` 除忽略目录外无差异）。
- 未改写历史、未 force-push、未触碰任何凭据。

## 变更范围

- 代码：`main.py`（契约 fallback 标签集补 `date`；预测两处列集同步）、
  `src/core/data/collector.py`（`PL5_OFFLINE` 离线模式与来源标注）、
  `scripts/run_daily_core.py`（新增，核心六段执行器）、
  `tests/unit/test_offline_mode_20261229.py`（新增 8 项单测）。
- 文档：`deliverables/radical_20261229/`（20 份：命题/实验日志/路线图/代码/数据/6 份结果 JSON）、
  `deliverables/nightly_20261229/`（主报告、质量梳理、门控决策、日循环产物与日志、本记录）、
  `deliverables/DOCS_INDEX.md`（新增第 20/21 条）。
- 运行态数据：`data/processed/pl5_processed.csv`、`data/raw/pl5_history.txt`、
  `data/raw/backups/pl5_backup.csv`、`data/quality/cross_validation_report.json`、
  `models/data_version.json`、`models/model_version_log.json`、`models/adaptive_lr_state.json`
  （均由 2026-12-29 日循环真实写入，非手工编辑）。

## 门控与回滚

- 落地项 L1–L3 门控：单测 8/8、O-8 生产零写入哨兵 0 硬失败、真实运行成功。
- 回滚点：`git revert d0c1989`（整轮）或分项 `git revert 14f3bd2`（仅工程修复）。
- 探索轨道负结果不回滚：B2″/DA-CTW/ASM lag=3/压缩弱记忆的 FAIL 结论保留在
  `deliverables/radical_20261229/docs/ROADMAP.md` C 区。

---

## 追加（2026-12-29 计划闭环轮）

| 项 | 值 |
|---|---|
| 远端 `origin/main`（推送前基线） | `729e229e01f44419d37044382953da544e671c23`（上一轮成果已由其它会话推送，含 `PL5_OFFLINE` 与 `run_daily_core.py`） |
| 本轮提交 | `ec38e10` `feat(closure): 2026-12-29 计划六条逐条闭环（B11/B9/B2pp/B14 + P0-1/P0-2 + degrade）` |
| 本地 `main` HEAD | `ec38e10db0a5c3fdc7d7986f17341064d18d3a30`（**快进**于远端，非 force） |
| 合并方式 | 先 `fetch`，因工作树曾回退导致分叉，改为把闭环补丁 cherry-pick 到 `origin/main` 之上（等价快进） |

推送尝试与结果（如实记录）：

```
$ git push origin main
致命错误：could not read Username for 'https://github.com': terminal prompts disabled
```

- 环境仍无 GitHub 凭据（无 `credential.helper`、无 `~/.git-credentials`、`gh` 未登录），
  故**远端 `main` 未被本轮更新**，仍为 `729e229`。
- 交接 bundle（可快进合并，无需重算）：

```
/home/trae/pl5-archive/2026-12-29/engineering/luohan-code-main-20261229.bundle   # 上一轮 dac93e1..729e229
/home/trae/pl5-archive/2026-12-29/engineering/luohan-code-closure-20261229.bundle # 本轮 729e229..ec38e10
git fetch <bundle> main:refs/heads/import-closure && git switch main && git merge --ff-only import-closure && git push origin main
```

- 本地 `main` 与云端工作树一致（`git status` 干净）；未 force-push、未改写历史、未触碰凭据。
