# 云端仓库回归测试覆盖补齐（2026-12-07）

## 1. 工作目录校验结果

| 校验项 | 证据 | 结果 |
|---|---|---|
| 执行目录 | `cd F:\cloud\luohan-code` | 通过 |
| 仓库根 | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code` | 通过 |
| 分支基线 | 开工时 `HEAD == origin/main == 79603c2`；`git ls-remote origin main` → `79603c2...` | 通过 |
| 工作目录护栏 | `python scripts/guard/workdir_boundary.py` → `{"ok": true, "root": "F:\\cloud\\luohan-code", "expected_root": "F:\\cloud\\luohan-code", "staged_count": 1, "errors": []}` | 通过 |

- 未读取、修改、创建、删除 `F:\PL5` 下任何文件；未在 `F:\PL5` 执行 git 命令。
- 未提交 `data/`、`models/`、`logs/`、`deliverables/` 运行态改动；仅显式 `git add` 新增测试文件与报告。

## 2. 审查的提交（2026-11-27 ~ 2026-12-07 非文档提交）

| 提交 | 主题 | 对应测试 | 结论 |
|---|---|---|---|
| 271d817 | 断号闸门补内部空洞检测 | `tests/unit/test_archive_internal_gap.py` | 已覆盖 |
| ddd2aea | `task_reconcile_archive` 断号闸门 fail_task | 无 | **缺口：本轮补齐** |
| 1ad4a26 | 归档写后读回校验 + 断号闸门 | `tests/unit/test_archive_gap_and_write_verify.py` | 已覆盖 |
| 87a5919 | pre_sale 归档源兜底重算 uncertainty_detail | `test_uncertainty_detail_fallback.py`、`test_uncertainty_detail_archive.py` | 已覆盖 |
| c0b7d23 | 提交前工作目录边界校验 | `tests/test_workdir_boundary.py` | 已覆盖 |
| 0e577ca | 收尾记录残留子进程 | `test_run_cloud_daily_cycle_lingering.py` | 已覆盖 |
| 89979d9 | 运行态回滚护栏 | `tests/unit/test_runtime_restore_guard.py` | 已覆盖 |
| 9858bfc | 归档附加元数据登记表 | `tests/unit/test_archive_metadata_registry.py` | 已覆盖 |
| 17e4b86 | final_prediction 前附加 uncertainty_detail | `tests/unit/test_uncertainty_detail_attachment.py` | 已覆盖 |
| c68fefd | 归档透传不确定性三分量 | `tests/unit/test_uncertainty_detail_archive.py` | 已覆盖 |
| 85a7e70 | 保形元数据透传 | `test_conformal_archive_passthrough.py`、`test_conformal_set_contract.py` | 已覆盖 |
| 4f09aef / 8b2b9aa | 特征发现三门证据 / 按位置评估 | `test_auto_feature_discovery_leakage.py` | 已覆盖 |
| 50eb95b | 特征发现调用点 kwargs 契约修复 | `test_feature_discovery_wiring.py` | 已覆盖 |
| 8723ba6 | drift halt 通知接线 | `test_drift_halt_wiring.py` | 已覆盖 |
| bdf7aff | 三分量不确定性分解 | `test_uncertainty_decomposition.py` | 已覆盖 |
| 045b17a | artifact TTL + stale fail-open | `test_artifact_freshness.py` | 已覆盖 |
| 6e53890 | drift 阈值收紧 + 降级通知 | `test_degraded_notice.py` | 已覆盖 |
| 93b8654 | 预警带 + 特征门解析修复 | `test_calibration_drift_guard.py` | 已覆盖 |
| 9297b6e | morphology 候选组 + 退化模型护栏 | `test_pl5_morphology_features.py`、`test_degenerate_model_guard.py` | 已覆盖 |
| 250ec9c | walkforward 数字偏置重校准 | `test_digit_bias_recalibration.py` | 已覆盖 |
| ec63287 | 技能基准 + 保 Top-k 收缩 | 2026-12-06 轮补齐 `test_skill_benchmark_primitives.py` | 已覆盖 |
| 7779b7c | 云端日循环启动器 + 台账 | 2026-12-06 轮补齐 `test_run_cloud_daily_cycle_main.py` | 已覆盖 |

- 上一轮测试提交在远端历史重写后为 `ae33ffd`，报告为 `5cee51a`；开工时 `git ls-remote origin main == 79603c2`，与本轮开工 HEAD 一致，说明上一轮改动已在远端。
- 上一轮一次 HTTPS 推送因设备码认证被取消而失败（`fatal: User canceled device code authentication`），该失败未造成内容丢失；本轮开工时已确认 `origin/main` 包含 `ae33ffd`、`5cee51a`。

## 3. 覆盖率前后对比

- 工具口径：pytest 9.0.2 + pytest-cov 7.1.0 + coverage 7.13.5，`--cov-report=term-missing`，语句覆盖率，`--cov=src.app._scheduler_task_handlers`。
- 基线测量 commit：`79603c2`（本轮开工 HEAD）。
- 补测后测量 commit：`678d9fc`（本地测试提交）。

| 被测对象 | 基线 | 补测后 | 说明 |
|---|---|---|---|
| `src/app/_scheduler_task_handlers.py`（整模块） | **未采集**（既有归档测试未导入该模块，coverage 报 `module-not-imported`，等价 0%） | 10%（893 语句，覆盖 89） | 模块含大量非归档任务，本轮只针对新增断号闸门函数 |
| `task_reconcile_archive`（1477-1698） | 0%（模块从未被导入） | 除 1531-1656（经验回放回填块）外全覆盖 | 断号闸门、退出码、异常降级均已覆盖 |

- 基线命令：`python -m pytest tests/unit/test_archive_gap_and_write_verify.py tests/unit/test_archive_internal_gap.py --cov=src.app._scheduler_task_handlers` → 18 passed，覆盖率报告 `No data was collected`（模块未导入）。
- 补测后命令：`python -m pytest tests/unit/test_reconcile_archive_handler_gap_gate.py --cov=src.app._scheduler_task_handlers --cov-report=term-missing` → 12 passed，模块 10%，未覆盖行 `... 1531-1656 ...`。

## 4. 新增测试与结果

新增 `tests/unit/test_reconcile_archive_handler_gap_gate.py`（12 例），断言均为具体契约值：

- `latest_prediction_period` 取 final/pre_sale 的 `next_period` **最大值**（2026326/2026327 → 2026327）；
- `gap_ok=False` → 返回 False 且 `fail_task("reconcile_archive", "归档断号: <reason>")`，**不调用** `complete_task`；
- 旧版 summary 无 `gap_ok` 键 → 按 True 兼容，正常 `complete_task`；
- `final_prediction.json` 损坏 → 跳过并使用 pre_sale 期号；两文件缺失 → 传 `None`；
- `reconciled>0` → 调用一次 `build_audit`；
- `reconcile_all` 抛错 → 返回 False 且 `fail_task` 收到原始异常文本；
- 降级路径：`start_task` / `complete_task` / `fail_task` / `build_audit` / `replay_gate` 抛错均被吞掉，不改变主链返回值（分别为 True/True/False/True/True）。

**执行结果**
- 新增用例独立运行：`12 passed`；O-8 生产零写入哨兵：硬失败 0。
- 与归档既有测试合并：`30 passed`（`test_archive_gap_and_write_verify.py` + `test_archive_internal_gap.py` + 本文件）。
- `ruff check` 新增文件：`All checks passed!`。
- 未修改任何生产逻辑；本轮未发现需要修复的生产缺陷。

## 5. 提交 SHA

- 本地测试提交（HTTPS 推送前）：`678d9fc` — `test(archive): 覆盖 task_reconcile_archive 断号闸门 fail_task 与降级路径`（1 file, +241）
- 本地报告提交（HTTPS 推送前）：`479132a` — `docs(report): 2026-12-07 回归测试覆盖补齐报告`
- 远端内容提交：`d539177` — `test(coverage): 覆盖 task_reconcile_archive 断号闸门与降级路径 + 2026-12-07 报告`
  - 原因：`git push origin main` 因设备码认证被取消而失败（`fatal: User canceled device code authentication` / `No anonymous write access`），按任务要求改用 GitHub 接口（`push_files`）一次性写入测试与报告；
  - 说明：`d539177` 之后仅对本报告做过 SHA 准确性补充说明（纯文档提交）；远端最终 HEAD 以 `git rev-parse origin/main` 实测为准。
  - 对齐：`git fetch origin main` + `git reset --soft origin/main` 后，本地 `HEAD == origin/main`，测试与报告文件与远端一致（`git status` 无差异）。

## 6. 未覆盖遗留项

1. `task_reconcile_archive` 的经验回放回填块（1531-1656）仍未覆盖：该分支要求真实 `data/archive/prediction_archive.json` 存在，并调用 `record_prediction` / `record_prediction_outcome` 写回放台账；后续可用 tmp 归档 + 双函数桩补一次接线测试。
2. `src/app/_scheduler_task_handlers.py` 其余任务函数（如 1164-1475 等）仍无单测，属既有遗留，不在本轮新增提交范围。
3. 本轮仅做定向 pytest + coverage，未执行全量长耗时套件，也未采集全仓覆盖率。
