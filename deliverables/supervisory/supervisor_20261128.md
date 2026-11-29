# PL5 六维监督报告 — 2026-11-28

> 总览：**🔴 FAIL**  ｜  生成于 2026-11-28T01:32:08.353585+08:00
> 本报告为只读观测态势感知，不替代 recheck 深度复检与审计门，不作生产决策依据。

## 维度总览

| 维度 | 判定 | 关键证据 |
|---|---|---|
| ① 训练推理运行态 | FAIL | workflow_status=running, train_tasks={'training': 'completed', 'incremental_training': 'completed'}, workflow_age_hours=0.0 |
| ② 逻辑策略 | PASS | info_sentinel_alert=False, info_sentinel_n_period=93, info_sentinel_age_hours=19.2 |
| ③ 智能学习回灌机制 | PASS | last_learning_action=logic_adjustment_and_validation, last_learning_confidence=0.5, learning_decision_age_hours=1.7 |
| ④ 函数的应用 | WARN | n_feature_tests=20, n_passed_gate=0, n_structurally_unreachable=5 |
| ⑤ 超参数选定与激活策略 | PASS | best_hyperparams_applied=True, selected_models=['stacking'], best_hyperparams_age_hours=1.7 |
| ⑥ 链路闭环态 | WARN | cycle_invariants_passed=True, cycle_invariants_checks=6, cycle_invariants_failed=[] |

## 下一步行动建议（按优先级）

> 规则派生、仅供人工研判，不自动执行；P0=立即处置 / P1=排查确认 / P2=补齐观测或维持。

| 优先级 | 维度 | 建议 | 说明 |
|---|---|---|---|
| 🔴 P0 | training_runtime | 训练主链未 completed | workflow_status=running：检查 training/incremental_training 失败原因并重跑失败段。 |
| 🔴 P0 | training_runtime | 复核模型退化登记 | 存在退化模型登记：确认是否应降权/回退；对比 learning_history 末行 top8_accuracy 是否持续下滑。 |
| 🟡 P1 | function_application | 无任何特征通过门 | 20 项特征全被挡：复核 feature_gate 阈值与 best_feature_config.feature_selection_method，确认是否全被旁路。 |
| 🟡 P1 | closed_loop | 系统健康 degraded | 排查 degraded_reasons，确认是否为已知常态退化项。 |

## ① 训练推理运行态

- **判定**：FAIL
- **证据源**：`logs/workflow_state.json + models/learning_history.json`
- **证据时间**：2026-11-28T01:32:07.995622+08:00
- **细节**：
  - workflow_status: running
  - train_tasks: {"training": "completed", "incremental_training": "completed"}
  - workflow_age_hours: 0.0
  - last_learning_top8_accuracy: 0.7733333333333333
  - learning_age_hours: 2.3
  - model_degeneracy: [退化登记] 窗口 2026230~2026316（94 期, len==8）；DEGENERATE=['copula']，NEAR_FROZEN=['hmm', 'bsts']

## ② 逻辑策略

- **判定**：PASS
- **证据源**：`logs/information_sentinel.json + models/signal_gate_state.json`
- **证据时间**：2026-11-27T06:22:47
- **细节**：
  - info_sentinel_alert: false
  - info_sentinel_n_period: 93
  - info_sentinel_age_hours: 19.2
  - signal_gate_verdict: BELOW_GATE
  - signal_gate_edge_detected: false
  - signal_gate_age_hours: 0.0

## ③ 智能学习回灌机制

- **判定**：PASS
- **证据源**：`models/learning_decision_history.json + experiments/lockbox/ + models/super_learning_state.json`
- **证据时间**：2026-11-28T01:32:07.053362+08:00
- **细节**：
  - last_learning_action: logic_adjustment_and_validation
  - last_learning_confidence: 0.5
  - learning_decision_age_hours: 1.7
  - n_feedback_records: 20
  - lockbox_n_periods: 15
  - lockbox_gaps: 0
  - lockbox_age_hours: 0.0
  - super_learning_last_action: validate_signal

## ④ 函数的应用

- **判定**：WARN
- **证据源**：`models/feature_gate_state.json + models/best_feature_config.json`
- **证据时间**：2026-11-28T00:21:00+08:00
- **细节**：
  - n_feature_tests: 20
  - n_passed_gate: 0
  - n_structurally_unreachable: 5
  - n_skipped: 0
  - feature_coverage: 0.0
  - configured_feature_method: rfe
  - feature_gate_age_hours: 1.2

## ⑤ 超参数选定与激活策略

- **判定**：PASS
- **证据源**：`models/best_hyperparams.json + models/strategy_combo_weights.json + models/adaptive_lr_state.json`
- **证据时间**：2026-11-27T23:51:32.032178+08:00
- **细节**：
  - best_hyperparams_applied: true
  - selected_models: ["stacking"]
  - best_hyperparams_age_hours: 1.7
  - n_strategy_combos: 6
  - strategy_weights_age_hours: 1.2
  - adaptive_lr_best: {"base_lr": 0.1, "n_estimators": 100, "schedule_type": "cosine"}

## ⑥ 链路闭环态

- **判定**：WARN
- **证据源**：`logs/cycle_invariants.json + models/system_health.json + logs/scheduler_v8_status.json`
- **证据时间**：2026-11-27T01:40:50.524664+08:00
- **细节**：
  - cycle_invariants_passed: true
  - cycle_invariants_checks: 6
  - cycle_invariants_failed: []
  - cycle_invariants_age_hours: 23.9
  - system_health_overall: degraded
  - system_health_critical: 0
  - system_health_degraded: 1
  - scheduler_last_run_success: true
  - scheduler_success_count: 29
  - scheduler_total: 29
  - scheduler_failed_tasks: []
  - scheduler_blocked_tasks: []
  - auto_action_mode: apply
  - auto_action_decision_count: 5
  - auto_action_consecutive_degraded: 0
  - auto_action_last: {"super_action": "full_retrain", "final_action": "observe", "decision": "blocked", "will_execute": false, "reason": "链路不健康(overall=FAIL, closed_loop=WARN)，阻断训练"}
  - auto_action_verify_cycle: 2026316
  - auto_action_verify_totals: {"verified": 0, "failed": 0, "ineffective": 0, "pending": 0}
  - auto_action_open_actions: []
  - auto_action_guard_all_closed: true
