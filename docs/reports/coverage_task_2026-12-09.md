# 云端仓库回归测试覆盖补齐（2026-12-09）

## 1. 工作目录校验结果

| 校验项 | 证据 | 结果 |
|---|---|---|
| 执行目录 | `cd F:\cloud\luohan-code` | 通过 |
| 仓库根 | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code` | 通过 |
| 分支基线 | 开工时 `HEAD == origin/main == 0a14bd6` | 通过 |
| 工作目录护栏 | `python scripts/guard/workdir_boundary.py` → `{"ok": true, "root": "F:\\cloud\\luohan-code", "expected_root": "F:\\cloud\\luohan-code", "staged_count": 2, "errors": []}` | 通过 |

- 未读取、修改、创建、删除 `F:\PL5` 下任何文件；未在 `F:\PL5` 执行 git 命令。
- 未提交 `data/`、`models/`、`logs/`、`deliverables/` 运行态改动；工作区 `data/archive/audit_report.*` 的日循环产物未纳入提交。

## 2. 审查的提交（2026-12-08 ~ 2026-12-09 非文档提交）

| 提交 | 主题 | 对应测试 | 结论 |
|---|---|---|---|
| e2d3df4 | 稳定性审计文档与测试初版 | `tests/unit/test_prediction_stability_audit.py` | 已覆盖核心阈值 |
| f41277e | `prediction_archive.py` 新增 `_terminal_repeat_streak` / `_distribution_stats` / `build_stability_audit`，`reconcile_all` 接入稳定性结果 | 同上 9 例 | 新函数主路径已覆盖；**写盘失败降级、告警逐条/溢出日志分支未覆盖 → 本轮补齐** |
| c95ee59 | 删除 1 行冗余 | — | 无行为变化 |
| 4ed8570 / a03a6d5 | `task_reconcile_archive` 调用参数微调 | `test_reconcile_archive_handler_gap_gate.py` | 已覆盖 |
| 0e2eea5 | 清理源码乱码 + 编码卫生守卫 | `tests/unit/test_source_encoding_hygiene.py` | 已覆盖 |
| 0a14bd6 | 定时任务执行报告 | — | 文档，不审查 |

**额外发现（测试隔离缺陷，非生产逻辑）**：`f41277e` 让 `reconcile_all` 默认调用 `build_stability_audit(write=True)`，写 `STABILITY_JSON`；既有对账测试只隔离了 `ARCHIVE_DIR/ARCHIVE_JSON/REPORTS_DIR`，未隔离 `STABILITY_JSON`，导致 `test_archive_gap_and_write_verify.py` 运行后触发 O-8 哨兵“硬失败项 1”（生产写入）。本轮修复测试夹具，未修改生产代码。

## 3. 覆盖率前后对比

- 工具口径：pytest 9.0.2 + pytest-cov 7.1.0 + coverage 7.13.5，`--cov=scripts --cov-report=term-missing`，语句覆盖率。
- 基线测量 commit：`0a14bd6`（本轮开工 HEAD）。
- 补测后测量 commit：`e0a7b8f`（本地测试提交）。
- 测量用例集：`test_prediction_stability_audit.py`、`test_archive_gap_and_write_verify.py`、`test_archive_internal_gap.py`、`test_archive_gap_noise_routing.py`、`test_archive_metadata_registry.py`。

| 被测对象 | 基线 | 补测后 | 说明 |
|---|---|---|---|
| `scripts/prediction_archive.py` | 47%（707 语句，miss 378） | 48%（707 语句，miss 371） | 缺失行 `1122-1123`、`1221-1227` 消除 |
| `build_stability_audit` 写盘失败降级（1122-1123） | 未覆盖 | 覆盖 | 新增 `test_report_write_failure_is_swallowed` |
| `reconcile_all` 告警逐条 + `>20` 溢出汇总（1220-1227） | 未覆盖 | 覆盖 | 新增 `test_reconcile_all_logs_alerts_and_overflow` |
| O-8 生产零写入哨兵 | 硬失败 1（既有对账测试泄漏写盘） | 硬失败 0 | 两处夹具补 `STABILITY_JSON` 隔离 |

## 4. 新增测试与结果

**`tests/unit/test_prediction_stability_audit.py`（+3 例）**
- `test_report_write_failure_is_swallowed`：`ARCHIVE_DIR` 指向普通文件 → `mkdir` 失败，仍返回 `n_periods=3`、`shi.top8_set_streak=3`、告警非 0，并记录“报告写盘失败”WARNING；
- `test_write_false_does_not_touch_disk`：`write=False` 时 `STABILITY_JSON` 目标文件不存在；
- `test_reconcile_all_logs_alerts_and_overflow`：10 期完全静止归档 → `alert_count == 35`（5 位置 × (1 Top8 + 6 底模)），逐条 WARNING 只打印前 20 条（Top8 告警可见 3 个位置），并输出“其余 15 条告警”汇总，且 `gap_ok=True`（不阻断主链）。

**测试隔离修复（2 个夹具）**
- `test_archive_gap_and_write_verify.py`、`test_archive_gap_noise_routing.py` 的 `archive_env` 增加 `STABILITY_JSON` 重定向到 tmp_path。

**执行结果**
- 新增/修改用例运行：`44 passed`；O-8 硬失败 0（修复前该组测试硬失败 1）。
- `ruff check` 三个改动文件：`All checks passed!`。
- 未修改任何生产逻辑。

## 5. 提交 SHA

- 测试隔离修复：`7eaf4b9` — `test(archive): 隔离稳定性审计写盘，修复对账测试 O-8 生产写入`（2 files, +3）
- 新增回归测试：`e0a7b8f` — `test(stability): 覆盖审计报告写盘失败降级、write=False 与告警溢出汇总`（1 file, +49）
- 远端测试提交：`6055449` — 三个测试文件内容与本地一致
  - 原因：`git push origin main` 在凭据交互阶段挂起超时（设备码认证不可用），按任务要求改用 GitHub 接口写入；
  - 对齐：`git fetch origin main` + `git reset --soft origin/main` 后，本地 `HEAD == origin/main`，测试文件与远端一致。
- 本报告提交：紧随 `6055449` 的文档提交（远端 HEAD 以 `git rev-parse origin/main` 实测为准）。

## 6. 未覆盖遗留项

1. `reconcile_all` 的匹配对账与 HTML 渲染路径（1153-1172）仍无覆盖：需要构造 CSV 命中归档期的夹具（现有多数测试使用空 CSV）。
2. `_run_enhancement_updates`（1250-1323）、`_run_weekly_feature_discovery`（1368-1406）、`analyze_root_cause` / `build_audit`（1414-1570）、渲染函数（1706-1844）等属既有遗留分支，不属 12-08/12-09 新增代码。
3. 本轮仅做定向 pytest + coverage，未执行全量长耗时套件，也未采集全仓覆盖率。
