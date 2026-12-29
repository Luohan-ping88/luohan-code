# 2026-12-29 推送与版本记录

| 项 | 值 |
|---|---|
| 基线 `main` | `dac93e11075ae55b977916c30338902f8ae202af` |
| 探索/工程分支 | `research/radical-20261229`（自基线拉出） |
| 工程修复提交 | `14f3bd2` `fix(daily-core): 手动入口剔除 date 列 + PL5_OFFLINE 离线模式 + 核心六段执行器` |
| 探索产出提交 | `2ed46d8` `research(radical-20261229): 命题18-21 + 四方向实验 + 日循环运行归档` |
| 合并提交（`--no-ff`） | `d0c198955e6dde4888857d6dfa05408cf8209a19` |
| 推送目标 | `origin/main`（GitHub `Luohan-ping88/luohan-code`） |
| 合并方式 | `git merge --no-ff research/radical-20261229`，未改写历史、未 force-push |

## 变更范围

- 代码：`main.py`（契约 fallback 标签集补 `date`；预测两处列集同步）、
  `src/core/data/collector.py`（`PL5_OFFLINE` 离线模式与来源标注）、
  `scripts/run_daily_core.py`（新增，核心六段执行器）、
  `tests/unit/test_offline_mode_20261229.py`（新增 8 项单测）。
- 文档：`deliverables/radical_20261229/`（20 份：命题/实验日志/路线图/代码/数据/6 份结果 JSON）、
  `deliverables/nightly_20261229/`（主报告、质量梳理、门控决策、日循环产物与日志）、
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

## 远端一致性

- 推送后 `origin/main` 的 SHA 由推送命令回显写入共享归档
  `/home/trae/pl5-archive/2026-12-29/engineering/`；本轮不触碰本地 `F:\PL5`，
  不执行任何从本地盘的同步。
