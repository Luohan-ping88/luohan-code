# PL5 六维监督报告 — 2026-11-22

> 总览：**🟡 WARN**  ｜  生成于 2026-11-22T08:50:15.873432+08:00
> 本报告为只读观测态势感知，不替代 recheck 深度复检与审计门，不作生产决策依据。

## 维度总览

| 维度 | 判定 | 关键证据 |
|---|---|---|
| ① 训练推理运行态 | WARN | workflow_status=completed, train_tasks={'training': 'completed', 'incremental_training': 'completed'}, workflow_age_hours=6.9 |
| ② 逻辑策略 | PASS | info_sentinel_alert=False, info_sentinel_n_period=87, info_sentinel_age_hours=26.4 |
| ③ 智能学习回灌机制 | PASS | last_learning_action=logic_adjustment_and_validation, last_learning_confidence=0.5, learning_decision_age_hours=8.5 |
| ④ 函数的应用 | WARN | n_feature_tests=20, n_passed_gate=0, n_structurally_unreachable=5 |
| ⑤ 超参数选定与激活策略 | PASS | best_hyperparams_applied=True, selected_models=['stacking'], best_hyperparams_age_hours=8.5 |
| ⑥ 链路闭环态 | WARN | cycle_invariants_passed=True, cycle_invariants_checks=6, cycle_invariants_failed=[] |

## ① 训练推理运行态

- **判定**：WARN
- **证据源**：`logs/workflow_state.json + models/learning_history.json`
- **证据时间**：2026-11-22T01:55:42.965414+08:00
- **细节**：
  - workflow_status: completed
  - train_tasks: {"training": "completed", "incremental_training": "completed"}
  - workflow_age_hours: 6.9
  - last_learning_top8_accuracy: 0.7866666666666666
  - learning_age_hours: 9.1
  - model_degeneracy: [退化登记] 窗口 2026230~2026311（89 期, len==8）；DEGENERATE=['copula']，NEAR_FROZEN=['hmm', 'bsts']

## ② 逻辑策略

- **判定**：PASS
- **证据源**：`logs/information_sentinel.json + models/signal_gate_state.json`
- **证据时间**：2026-11-21T06:23:17
- **细节**：
  - info_sentinel_alert: false
  - info_sentinel_n_period: 87
  - info_sentinel_age_hours: 26.4
  - signal_gate_verdict: BELOW_GATE
  - signal_gate_edge_detected: false
  - signal_gate_age_hours: 6.9

## ③ 智能学习回灌机制

- **判定**：PASS
- **证据源**：`models/learning_decision_history.json + experiments/lockbox/ + models/super_learning_state.json`
- **证据时间**：2026-11-22T08:26:47.439663+08:00
- **细节**：
  - last_learning_action: logic_adjustment_and_validation
  - last_learning_confidence: 0.5
  - learning_decision_age_hours: 8.5
  - n_feedback_records: 20
  - lockbox_n_periods: 9
  - lockbox_gaps: 0
  - lockbox_age_hours: 0.4
  - super_learning_last_action: validate_signal

## ④ 函数的应用

- **判定**：WARN
- **证据源**：`models/feature_gate_state.json + models/best_feature_config.json`
- **证据时间**：2026-11-22T00:46:35+08:00
- **细节**：
  - n_feature_tests: 20
  - n_passed_gate: 0
  - n_structurally_unreachable: 5
  - n_skipped: 0
  - feature_coverage: 0.0
  - configured_feature_method: rfe
  - feature_gate_age_hours: 8.1

## ⑤ 超参数选定与激活策略

- **判定**：PASS
- **证据源**：`models/best_hyperparams.json + models/strategy_combo_weights.json + models/adaptive_lr_state.json`
- **证据时间**：2026-11-22T00:17:57.058800+08:00
- **细节**：
  - best_hyperparams_applied: true
  - selected_models: ["stacking"]
  - best_hyperparams_age_hours: 8.5
  - n_strategy_combos: 6
  - strategy_weights_age_hours: 8.1
  - adaptive_lr_best: {"base_lr": 0.1, "n_estimators": 100, "schedule_type": "cosine"}

## ⑥ 链路闭环态

- **判定**：WARN
- **证据源**：`logs/cycle_invariants.json + models/system_health.json + logs/scheduler_v8_status.json`
- **证据时间**：2026-11-22T01:55:42.473164+08:00
- **细节**：
  - cycle_invariants_passed: true
  - cycle_invariants_checks: 6
  - cycle_invariants_failed: []
  - cycle_invariants_age_hours: 6.9
  - system_health_overall: degraded
  - system_health_critical: 0
  - system_health_degraded: 1
  - scheduler_last_run_success: true
  - scheduler_success_count: 27
  - scheduler_total: 27
  - scheduler_failed_tasks: []
  - scheduler_blocked_tasks: []
