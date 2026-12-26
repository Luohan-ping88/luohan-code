# 测试证据（2026-12-26）

解释器：`/home/trae/venv-pl5/bin/python`（Python 3.13.5）
依赖：numpy 2.5.1 / pandas 3.0.5 / scikit-learn 1.9.0 / LightGBM 4.6.0 / pytest 9.1.0
仓库：`/workspace/luohan-code-5p08g7lh`，分支 `closeout/2026-12-26`，提交 `505273a`（基线 `1c8c6ab`）

## 1. 全量 unit 回归

```bash
python -m pytest tests/unit -q -o addopts="" --tb=line -p no:cacheprovider
```

| 轮次 | 结果 | 说明 |
|---|---|---|
| 基线（改动前） | `32 failed, 3839 passed, 20 skipped` | 其中 1 条是本轮正在改写的隔离锁临时红；**既有红灯 31 条** |
| 最终（`505273a`） | **`3903 passed, 20 skipped, 0 failed`** | 31 条红灯全部转绿 + 新增 30 条用例；0 skip 新增、0 删除测试 |

20 条 skipped 为基线即存在的版本/平台条件跳过，本轮未新增、未扩大。

原始日志：`evidence/unit_final.log`（最终轮）。

## 2. 31 条红灯逐条转绿（定向复跑）

```bash
python -m pytest $(cat prev_failed.txt) -q   # 基线失败 node-id 清单
# => 30 passed（第 31 条为被重命名的 feature_config 用例，已在下方组内通过）
```

| 组 | 用例数 | 最终 |
|---|---|---|
| `test_predictor`（Copula/Predictor fit·predict·save_load） | 5 | ✅ |
| `test_o93_audit_duplicate_guard` | 3 | ✅ |
| `test_o67_git_resolver` | 2 | ✅ |
| `test_o56_process_monitor_status_tag` | 4 | ✅ |
| `test_o41_nan_guard_subchannel_dup_safe` | 1 | ✅ |
| `test_o37_logger_namespace` | 1 | ✅ |
| `test_o35_decision_impact_gate` | 4 | ✅ |
| `test_o110_evidence_age_regression` | 2 | ✅ |
| `test_logger_handler_resilience`（root 目录占位） | 1 | ✅ |
| `test_gate_api_surface`（扇入 31→30） | 1 | ✅ |
| `test_fixes_b6_b7_version` | 1 | ✅ |
| `test_feature_config_validation` | 4 | ✅ |
| `test_data_validation::test_ensure_types` | 1 | ✅ |
| `test_a10_interpreter_path_lock` | 1 | ✅ |
| **合计** | **31** | **31 ✅ / 0 skip** |

## 3. 本轮新增用例

| 文件 | 条数 | 覆盖 |
|---|---|---|
| `tests/unit/test_gate_v2_shadow.py` | 12 | 模式/路径优先级、双写字段、分歧映射、off 零写入、I/O 失败不抛、零漂移、接线方法、配置默认 shadow |
| `tests/unit/test_gate_v2_isolation.py`（重写） | 2 | 仅允许 `auto_scheduler_v8` 惰性导入 `gate_v2.shadow`；模块顶层导入判违规 |
| `tests/unit/test_smtp_e2e_local_capture.py` | 3 | 本地 SMTP 真实协议 + MIME 双段断言；535；连接不可达 |
| `tests/unit/test_guard_cycle_recovery_posix.py` | 14 | 陈旧锁/新鲜锁、损坏状态隔离、tmp 清理、配额 override、override 写失败、三类终态、guard 分派与配额分派 |

## 4. gate_v2 真实数据对照

```bash
PL5_REPO=/workspace/luohan-code-5p08g7lh \
python /workspace/pl5-closeout-20261226/scripts/gate_v2_shadow_realdata.py \
  --out /workspace/pl5-closeout-20261226/evidence
```

- 数据：`prediction_archive.json` 96 期 / 480 个位置-期；`raw_model_scores.jsonl` 530 个位置-期；
- `off`：0 条、无文件；`shadow`：评估链 9 + 预测链 9 = **18 行**；
- 零漂移：`evaluation_result` 与 legacy 裁决块 SHA256 前后一致；
- 分歧：`HOLD→FAIL` 12、`HOLD→INCONCLUSIVE` 4、`INSUFFICIENT→INCONCLUSIVE` 2。

## 5. 静态门禁

```bash
ruff check src scripts                 # All checks passed!
python scripts/lint/big_file_gate.py --check        # 全绿（engineer.py 仍在 2279 上限内）
python scripts/lint/check_no_new_broad_except.py --check   # 1281 == 基线（净增 0）
```

`bandit` 未安装（`No module named bandit`），本轮无法执行，已在 known-issues 标注。
