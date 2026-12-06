# 云端仓库回归测试覆盖补齐（2026-12-06）

## 1. 工作目录校验结果

| 校验项 | 证据 | 结果 |
|---|---|---|
| 执行目录 | `cd F:\cloud\luohan-code` | 通过 |
| 仓库根 | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code` | 通过 |
| 分支基线 | `HEAD == origin/main == 1f5dc44`（开工时） | 通过 |
| 工作目录护栏 | `python scripts/guard/workdir_boundary.py` → `{"ok": true, "root": "F:\\cloud\\luohan-code", "expected_root": "F:\\cloud\\luohan-code", "staged_count": 2, "errors": []}` | 通过 |

- 全程未读取、修改、创建、删除 `F:\PL5` 下任何文件，未在 `F:\PL5` 执行 git 命令。
- 未提交任何 `data/`、`models/`、`logs/`、`deliverables/` 运行态改动；仅显式 `git add` 两个新增测试文件。

## 2. 审查的提交（2026-11-25 ~ 2026-12-06 非文档提交）

| 提交 | 主题 | 对应测试 | 结论 |
|---|---|---|---|
| 87a5919 | 归档 pre_sale_prediction 兜底重算 uncertainty_detail | `tests/unit/test_uncertainty_detail_fallback.py`、`test_uncertainty_detail_archive.py` | 已覆盖 |
| c0b7d23 | 提交前工作目录边界校验 | `tests/test_workdir_boundary.py` | 已覆盖 |
| 0e577ca | 收尾记录残留子进程 | `tests/unit/test_run_cloud_daily_cycle_lingering.py` | 部分覆盖（仅 `_lingering_children`） |
| 89979d9 | 运行态回滚护栏 | `tests/unit/test_runtime_restore_guard.py` | 已覆盖 |
| 9858bfc | 归档附加元数据登记表 | `tests/unit/test_archive_metadata_registry.py` | 已覆盖 |
| 17e4b86 | final_prediction 前附加 uncertainty_detail | `tests/unit/test_uncertainty_detail_attachment.py` | 已覆盖 |
| c68fefd | 归档透传不确定性三分量 | `tests/unit/test_uncertainty_detail_archive.py` | 已覆盖 |
| 85a7e70 | 保形元数据透传 | `test_conformal_archive_passthrough.py`、`test_conformal_set_contract.py` | 已覆盖 |
| 4f09aef | 三门证据强化（全族 FDR + A2 多折） | `tests/unit/test_auto_feature_discovery_leakage.py` | 已覆盖 |
| 8b2b9aa | 特征发现按位置评估 | 同上 | 已覆盖 |
| 50eb95b | 特征发现调用点 kwargs 契约修复 | `tests/unit/test_feature_discovery_wiring.py` | 已覆盖 |
| 8723ba6 | drift live-evidence / halt 通知接线 | `tests/unit/test_drift_halt_wiring.py` | 已覆盖 |
| bdf7aff | 三分量不确定性分解 | `tests/unit/test_uncertainty_decomposition.py` | 已覆盖 |
| 045b17a | artifact TTL + stale fail-open | `tests/unit/test_artifact_freshness.py` | 已覆盖 |
| 6e53890 | drift 阈值收紧 + 降级通知邮件 | `test_degraded_notice.py`、`test_feature_discovery_wiring.py` | 已覆盖 |
| 93b8654 | 预警带 + 特征门解析修复 | `test_calibration_drift_guard.py` | 已覆盖 |
| 9297b6e | pl5_morphology 候选组 + 退化模型影子护栏 | `test_pl5_morphology_features.py`、`test_degenerate_model_guard.py` | 已覆盖 |
| 250ec9c | walkforward 数字偏置重校准 | `tests/unit/test_digit_bias_recalibration.py` | 已覆盖 |
| ec63287 | 技能基准 + 保 Top-k 概率收缩 | `test_probability_shrinkage.py` 仅覆盖 `predictor_runtime` | **缺口：`scripts/analysis/skill_benchmark.py` 0%** |
| 7779b7c | 云端日循环启动器 + 运行台账 | 仅 `test_run_cloud_daily_cycle_lingering.py` | **缺口：`main()` 退出码/台账 0%** |

本轮补齐上表两个缺口；其余提交均有对应测试，未发现无测试的新增函数。

## 3. 覆盖率前后对比

- 工具口径：pytest 9.0.2 + pytest-cov 7.1.0 + coverage 7.13.5，`--cov-report=term-missing`，语句覆盖率（statement），`--cov=scripts` 目录口径。
- 基线测量 commit：`1f5dc44`（工作区仅运行态文件改动，无源码改动）。
- 补测后测量 commit：`9568cb0`（本报告为其后一次提交）。

| 文件 | 基线 | 补测后 | 未覆盖行 |
|---|---|---|---|
| `scripts/run_cloud_daily_cycle.py` | 51%（70 语句，miss 34） | 99%（70 语句，miss 1） | 146（`__main__` 保护） |
| `scripts/analysis/skill_benchmark.py` | 0%（254 语句，miss 254） | 36%（254 语句，miss 162） | 158-404（`main()` 编排）、408 |

- 基线命令：`python -m pytest tests/unit/test_run_cloud_daily_cycle_lingering.py --cov=scripts`、`python -m pytest tests/unit/test_probability_shrinkage.py --cov=scripts/analysis`。
- 补测后命令：`python -m pytest tests/unit/test_run_cloud_daily_cycle_lingering.py tests/unit/test_run_cloud_daily_cycle_main.py tests/unit/test_skill_benchmark_primitives.py --cov=scripts --cov-report=term-missing`。

## 4. 新增测试与结果

新增 2 个文件、19 个用例，断言均为具体行为契约值（非“仅不抛错”）：

**tests/unit/test_run_cloud_daily_cycle_main.py（7 例）**
- 成功路径返回 0，且台账严格为 `start` + `finish` 两条，`finish.started_at` 与 `start.started_at` 一致；
- `last_run_success=False` → 退出码 1；
- 状态文件缺失 → 降级空快照并判失败（退出码 1）；
- 未捕获异常 → 退出码 2，`error == "RuntimeError: boom"`，状态字段完整；
- `_read_json` 对损坏/缺失文件返回 `{}`；
- `_status_snapshot` 只映射既定 7 个字段，`unrelated` 被剔除；
- `_append` 自动建父目录、保留中文（`ensure_ascii=False`）、多行 JSONL 可逐行解析。

**tests/unit/test_skill_benchmark_primitives.py（12 例）**
- `norm` 将 0/负值裁剪至 EPS 并归一化，具体分量可复现；
- `nll_vec` / `brier_vec` 精确值（`-log(0.5)`、`0.5`、`0.125` 等）；
- `topk_hit` 的 Top-1/Top-2/Top-3 命中矩阵；
- `wilson(5,10)` 95% CI ≈ (0.2366, 0.7634)，`wilson(0,0)` 返回 NaN；
- `newey_west_ci` 的 n=0/n=1 降级 NaN 边界、常量序列零宽区间、负自相关使区间收窄；
- `metrics` 空样本返回 `{"n": 0}`，非空样本 NLL/Brier/Top-1/Top-3 具体值；
- `load_jsonl` 遇半行即停止，只保留完整行；
- `load_history` 跳过非数字首列与字段不足行；
- `fit_weights` 偏向准确模型；优化器全部失败时回退均匀权重 1/6。

**执行结果**
- 新增用例独立运行：`19 passed`；
- 合并既有 `test_run_cloud_daily_cycle_lingering.py`：`24 passed`；
- `ruff check` 两个新增文件：`All checks passed!`；
- 未修改任何生产逻辑；本轮未发现需要修复的生产缺陷。

## 5. 提交 SHA

- 测试提交：`9568cb0` — `test(coverage): 补齐日循环入口主流程与技能基座统计原语回归`（2 files, +343）
- 本报告提交：紧随 `9568cb0` 的下一次提交（仅新增本文件）

## 6. 未覆盖遗留项

1. `scripts/analysis/skill_benchmark.py` 的 `main()`（158-404）仍未覆盖：该函数依赖仓库内真实数据文件（`data/raw/pl5_history.txt`、`data/archive/raw_model_scores.jsonl`、`fusion_trace.jsonl`）与 SLSQP 三折步行前推编排，属分析脚本端到端路径，建议后续以小型固定夹具（≥50 行训练样本）补一次端到端契约测试。
2. `scripts/run_cloud_daily_cycle.py` 第 146 行 `raise SystemExit(main())` 属进程入口保护，单测不触发，保持现状。
3. 本轮仅做定向 pytest + coverage，未执行全量长耗时套件，也未采集全仓覆盖率；`src/` 侧覆盖率沿用既有棘轮门禁。
