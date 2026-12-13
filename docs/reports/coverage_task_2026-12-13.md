# 云端仓库回归测试覆盖补齐（2026-12-13）

## 1. 工作目录校验结果

| 校验项 | 证据 | 结果 |
|---|---|---|
| 执行目录 | `cd F:\cloud\luohan-code` | 通过 |
| 仓库根 | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code`，exit 0 | 通过 |
| 分支基线 | 开工时 `HEAD == origin/main == 7fd4f11` | 通过 |
| 工作目录护栏 | `python scripts/guard/workdir_boundary.py` → `{"ok": true, "root": "F:\\cloud\\luohan-code", "expected_root": "F:\\cloud\\luohan-code", "staged_count": 1, "errors": []}` | 通过 |

- 未读取、修改、创建、删除 `F:\PL5` 下任何文件；未在 `F:\PL5` 执行 git 命令。
- 未提交 `data/`、`models/`、`logs/` 运行态改动（仅提交 `src/`、`tests/`、`docs/` 三个文件）。

## 2. 审查的提交（2026-12-04 ~ 2026-12-13 非文档提交）

| 提交 | 主题 | 对应测试 | 结论 |
|---|---|---|---|
| `1b0643c` | feat(calibration): 重拟合写入健康自检，量化期级 Top8 连乘过度自信 | 仅 1 例 happy-path（diag 键与落盘） | **有缺口 → 本轮补齐**：新增 `_diagnostics()` 63 行 6 类分支（跳过未对账/短向量/缺映射、异常记录、min_periods 门槛、ECE 分桶）与 `refit_default` 诊断接线（`>0.10` WARNING、异常吞掉）全部无覆盖 |
| `8715f91` | fix(fusion): R-N4 min-floor 对 identity 透传豁免 | 既有融合测试 | 12-12 轮已确认覆盖 |
| `ecdbdeb` | fix(observability): M2 影子退化裁决无效日志降 WARNING | `test_shadow_invalid_log_severity.py`（5 例） | 纯函数覆盖；handler 日志接线（1389-1396）遗留 |
| `228b0aa` | fix(predict): 温度化数字偏置重校准恢复 Top8 响应 | `test_digit_bias_recalibration*.py`（21 例） | 12-11 轮已补至模块 100% |
| `b97ee21` / `271d817` / `ddd2aea` / `4b9c6a6` | fix(archive): 内部断号升级 FAIL / 空洞检测 / 断号闸门 / 告警降噪 | `test_reconcile_archive_handler_gap_gate.py` 等 | 12-07 ~ 12-10 轮已覆盖 |
| `87a5919` / `17e4b86` / `c68fefd` | fix(archive/prediction): uncertainty_detail 兜底重算与留痕 | `test_uncertainty_detail*` 等 | 12-06 轮已覆盖 |
| `10dc0a3` | fix(calibration): 对账后自动重拟合 | `test_calibration_matrix.py::TestRefitDefault` + 对账接线 3 例 | 12-12 轮已覆盖 |
| `0e2eea5` / `89979d9` / `c0b7d23` | chore(quality) 编码卫生 / guard 护栏 | 护栏自身为可执行校验 | 无需单测（非业务逻辑） |
| 其余 `docs(report)` / `test(...)` / `chore(gitignore)` | 报告、测试、配置 | — | 文档或已入库测试 |

## 3. 覆盖率前后对比

- 工具口径：pytest 9.0.2 + pytest-cov 7.1.0，`--cov=src --cov-report=term-missing:skip-covered`，语句覆盖率；仅定向跑相关用例，未跑全量长耗时套件，未采集全仓覆盖率。
- 基线测量 commit：`7fd4f11`（本轮开工 `origin/main`，代码状态 = `1b0643c`）。
- 补测后测量 commit：`8927739`（本轮测试提交）。
- 测量用例集：`tests/unit/test_calibration_matrix.py`。

| 文件 | 基线（7fd4f11） | 补测后（8927739） | 说明 |
|---|---|---|---|
| `src/core/models/calibration_matrix.py` | 80%（222 语句，miss 44） | **96%（224 语句，miss 9）** | miss 行由 `72-73,94-96,109,135-136,150,182,225-227,243-249,251-258,271,295,299,303,318-319,369-376,389-397,402-411` 收敛为 `408-417`；语句数 +2 来自生产缺陷修复 |

`1b0643c` 新增代码的缺口全部闭合（实测 miss 消除）：`295`（未对账/无 actual 跳过）、`299`（fused_probs < 10）、`303`（缺位置映射）、`318-319`（KeyError/TypeError/ValueError 跳过）、`320-321`（min_periods 门槛）、`369-376`（过度自信 WARNING 与诊断异常吞掉）。

## 4. 新增测试与结果

本轮新增 21 例（20 → 41），全部断言真实行为契约与具体值；未为迁就测试降低任何断言。

**诊断自检 `_diagnostics`（`TestDiagnostics`，4 例）**
- `test_skips_unreconciled_and_incomplete_records`：未对账 / 无 actual / fused_probs 9 维 → 全部跳过，`== {}`。
- `test_bad_actual_values_skip_record_without_poisoning_count`：actual 缺 `ge`（KeyError）与 `"x"`（ValueError）的记录被丢弃，`n_eval_periods == 1`、overconf 恒等式成立。
- `test_missing_position_mapping_skipped`：缺 `ge` 映射 → `calibrate_probs` 返 None 被跳过、`period_confidence` fail-closed → `{}`。
- `test_min_periods_gate`：默认门槛 30 下 20 期 → `{}`；`min_periods=20` 时 `n_eval_periods == 20`、`0 <= ece_top1_cal <= 1`。

**`refit_default` 诊断接线（`TestRefitDefault`，+4 例）**
- `test_diag_absent_below_min_periods`：20 期不写 `meta.diag`（内存与落盘双重断言）。
- `test_overconf_warning_logged_and_diag_persisted`：`joint_overconf=0.1348` → 日志含「过度自信 0.1348」「预测 0.3872 vs 实际 0.2524」「n=42」「cal_top8_min_pos」，且 diag 原样入 meta。
- `test_overconf_boundary_010_not_warned`：阈值严格大于，`0.10` 不告警但 diag 照写。
- `test_diagnostics_exception_is_swallowed`：自检抛 `RuntimeError("diag disk full")` → 仅 DEBUG「健康自检跳过」，`ok=True`、文件落盘、无 diag。

**load/save 与 TTL（`TestSaveLoad` +5 例、`TestLoadDefault` 3 例、`TestFitGuards` +3 例、`TestPeriodConfidence` +1 例、`TestLeakageBoundary` +1 例）**
- TTL：60 天 / 14 天 → 拒绝消费并告警「已过期 60.0 天 > 14.0 天」；10 天 → 告警「接近过期」但仍可用；年龄检查 `OSError` → fail-open 按可用处理（补丁只作用于无参 `stat()`，避免误伤 `Path.exists()`）。
- 契约：空 knots → None；save 抛 OSError → False + 告警；archive 缺失 → False + 告警；sklearn 缺失（`sys.modules["sklearn.isotonic"]=None`）→ False + 告警；单位置样本 < 75 → 该位置不出映射、整体 not ready；5 位置齐全但缺映射 → `period_confidence` 返 None。
- `load_default`：显式 `max_age_days` 不触发策略解析（并以 `AssertionError` 反向证明）；默认路径解析键 `calibration_matrix_max_age_days` 与默认值 `45.0`，取策略值 7.0；策略解析抛错 → 回退 45.0 + WARNING。

**生产缺陷修复（单独提交 `73677d3`，前后证据）**

`_collect_samples` 在校验 `actual` 之前执行 `n_periods += 1`，并按位置顺序逐位置 append，导致坏期被计入期数且只写入前几个位置的样本。

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 20 期归档坏 1 期（actual 缺 `ge`）的 `n_periods` | **20**（应 19） | **19** |
| 各位置样本数 | wan/qian/bai/shi=200，ge=**190**（半写入） | 五位置均 **190** |

修复方式：先完成 5 位置 `int`/`float` 转换，再计数与 append；坏期整体丢弃。合法数据行为完全不变。回归用例 `test_bad_actual_skipped_without_aborting` 同时断言期数与五位置样本数对称。

**执行结果**
- `tests/unit/test_calibration_matrix.py`：`41 passed`（1.64s）。
- O-8 生产零写入哨兵：`硬失败项 0 / 共享写槽追加 0 / 观察 0`。
- 聚焦回归：`test_calibration_matrix.py` + `test_reconcile_archive_handler_gap_gate.py` + `test_artifact_freshness.py` + `golden/test_fusion_determinism.py` + `test_cross_period_state.py` + `e2e/test_full_pipeline.py` → **97 passed**（119.75s）。
- `ruff check tests/unit/test_calibration_matrix.py src/core/models/calibration_matrix.py` → `All checks passed!`。
- 未修改任何测试以迁就生产逻辑；生产改动仅上述缺陷修复一处。

## 5. 提交 SHA

- 生产缺陷修复：`73677d3` — `fix(calibration): _collect_samples 坏期不再半写入样本/虚增期数`（1 file：`src/core/models/calibration_matrix.py`）。
- 覆盖补测：`8927739` — `test(calibration): 覆盖 _diagnostics/健康自检接线、TTL 拒绝与 load_default 降级等 21 例（2026-12-13）`（1 file：`tests/unit/test_calibration_matrix.py`）。
- 推送方式：`git push` 在 HTTPS 凭据阶段挂起（无 SSH 私钥、`gh` 未安装，`GIT_TERMINAL_PROMPT=0` 仍无响应），按任务要求改用 GitHub 接口 `push_files` 写入；随后 `git fetch origin main` + `git reset --soft origin/main` 对齐，`git diff origin/main` 无实际差异、`HEAD == origin/main`。
- 本报告提交：紧随测试提交的文档提交；远端 HEAD 以 `git rev-parse origin/main` 实测为准。

## 6. 未覆盖遗留项

1. `src/core/models/calibration_matrix.py` 仅剩 `408-417`（`__main__` CLI）：该入口会对生产 `data/archive/prediction_archive.json` 拟合并覆盖 `models/calibration_matrix.json`，执行即违反 O-8 生产零写入，**故不纳入测试**；如需覆盖，须先把默认路径参数化。
2. `refit_default` 的 `_arch.get("records", _arch)` 包装分支实际不可达：`fit_from_archive`/`_collect_samples` 不支持 `{"records": {...}}` 包装（会因缺 `period` 判 0 期而 not_ready），该行为防御性代码，无真实输入可触发。
3. `_diagnostics` 的 ECE 口径观察（未改代码）：`confs` 取校准后最大值，而 `hits` 用**原始** fused_probs 的 argmax；逐数字 isotonic 可能改变排序，两者口径不完全一致，使 `ece_top1_cal` 略偏。该字段为描述性诊断、不影响映射与输出，按"不修正数值"的既定决策保留，列入观察项。
4. `src/app/_scheduler_task_handlers.py` 其余任务函数仍为整模块低覆盖（历史遗留），本轮未涉及。
5. `task_direction_admission_shadow` 日志分级接线（1389-1396）仍需 M2 影子卡 + 回测器完整夹具，仍列遗留。
6. 本轮仅做定向 pytest + coverage，未执行全量 unit 长耗时套件，未采集全仓覆盖率。
