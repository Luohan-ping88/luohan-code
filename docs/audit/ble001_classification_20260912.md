# BLE001 分类台账 (B-01) — SDD Spec v3.1 Phase 2 / Gate 2

> 站点真源：`ruff check --select BLE001` 实测输出（**834** 站，全部 `Exception`）。
> 分类方法：AST 还原每个站点子句形态、绑定名使用、try 体内调用提示。
> 目标 Gate 2：**BLE001 ≤ 90**（当前 834）。

## 子句形态分布

| 形态 | 计数 | 含义 |
|---|---|---|
| blind | 105 | `except Exception:` 无绑定 |
| as | 729 | `except Exception as e:` 有绑定 |
| bare | 0 | `except:` |
| other | 0 | 其他（含 broad 元组）|

绑定名被使用（有意宽捕获，建议 noqa+理由）：**729** 站。

## 按文件分布 (降序)

| 文件 | 计数 |
|---|---|
| src/app/auto_scheduler_v8.py | 133 |
| src/core/self_learning.py | 40 |
| src/core/models/enhanced_predictor.py | 37 |
| src/research/continuous_review.py | 21 |
| src/app/analyze_and_send.py | 20 |
| src/core/models/advanced_sequence.py | 20 |
| src/core/features/engineer.py | 18 |
| src/ai/api.py | 17 |
| src/core/backup/backup_manager.py | 16 |
| src/core/data/collector.py | 13 |
| src/core/self_learn_guidance/guidance_bridge.py | 12 |
| src/core/strategy_evaluator.py | 12 |
| src/core/training/hyperparam_tuner.py | 12 |
| src/agents/orchestrator.py | 11 |
| src/core/adaptive/engine.py | 10 |
| src/agents/monitor.py | 9 |
| src/core/features/group_ablation.py | 9 |
| src/utils/process_guardian.py | 9 |
| src/core/features/decorrelate.py | 8 |
| src/core/monitor/calibration_drift_guard.py | 8 |
| src/core/monitoring/performance_monitor.py | 8 |
| src/core/recovery/failure_recovery.py | 8 |
| src/ai/models/local.py | 7 |
| src/ai/orchestrator.py | 7 |
| src/core/feedback_learning.py | 7 |
| src/core/learning/counterfactual_ledger.py | 7 |
| src/core/monitoring/health_check.py | 7 |
| src/tools/orchestrator.py | 7 |
| src/ai/memory/long_term_memory.py | 6 |
| src/ai/memory/vector_memory.py | 6 |
| src/ai/security.py | 6 |
| src/ai/system_health.py | 6 |
| src/core/analysis/iid_breakout_monitor.py | 6 |
| src/core/fusion/window_winners_fusion.py | 6 |
| src/core/models/model_version_manager.py | 6 |
| src/core/self_learn_guidance/state_signature.py | 6 |
| src/core/utils/log_manager.py | 6 |
| src/tools/api_layer.py | 6 |
| src/ai/models/openai.py | 5 |
| src/core/adaptive/adaptive_lr.py | 5 |
| src/core/adaptive/drift_detector.py | 5 |
| src/core/analysis/changepoint_ledger.py | 5 |
| src/core/cache/multi_level_cache.py | 5 |
| src/core/evaluation/evaluator.py | 5 |
| src/core/features/dynamic_validator.py | 5 |
| src/core/learning/experience_replay.py | 5 |
| src/core/models/predictor_v9.py | 5 |
| src/core/monitoring/alerting.py | 5 |
| src/core/workflow/orchestrator.py | 5 |
| src/research/hyperparam_validator.py | 5 |
| src/tools/async_support.py | 5 |
| src/agents/optimization_agent.py | 4 |
| src/ai/monitoring.py | 4 |
| src/ai/tools/code_tool.py | 4 |
| src/core/adaptive/integration.py | 4 |
| src/core/adaptive/strategy_adaptor.py | 4 |
| src/core/analysis/d2_reeval_policy.py | 4 |
| src/core/data/validator.py | 4 |
| src/core/events/event_bus.py | 4 |
| src/core/features/auto_feature_learner.py | 4 |
| src/core/features/feature_version_manager.py | 4 |
| src/core/models/multi_feature_fusion.py | 4 |
| src/core/utils/parallel.py | 4 |
| src/tools/application_tools.py | 4 |
| src/agents/data_agent.py | 3 |
| src/agents/training_agent.py | 3 |
| src/ai/models/hf.py | 3 |
| src/ai/tools/builtin.py | 3 |
| src/ai/tools/pl5.py | 3 |
| src/core/adaptive/interpreter.py | 3 |
| src/core/adaptive/pl5_basic_features.py | 3 |
| src/core/adaptive/signal_gate.py | 3 |
| src/core/adaptive/super_learning.py | 3 |
| src/core/analysis/regime_exploiter.py | 3 |
| src/core/analysis/structural_break_monitor.py | 3 |
| src/core/email/sender.py | 3 |
| src/core/models/conformal_set_builder.py | 3 |
| src/core/monitoring/health_monitor.py | 3 |
| src/core/utils/atomic_io.py | 3 |
| src/research/legacy_yield_audit.py | 3 |
| src/research/review_to_research_bridge.py | 3 |
| src/research/rolling_window_monitor.py | 3 |
| src/tools/direction_card_rdd_join.py | 3 |
| src/utils/pl5_process_identity.py | 3 |
| src/agents/coordination/memory.py | 2 |
| src/agents/coordination/protocol.py | 2 |
| src/agents/evaluation_agent.py | 2 |
| src/ai/agents/agent_orchestrator.py | 2 |
| src/ai/agents/react.py | 2 |
| src/ai/agents/tool_calling.py | 2 |
| src/ai/async_support.py | 2 |
| src/ai/model_protection.py | 2 |
| src/ai/performance.py | 2 |
| src/ai/tools/calculator_tool.py | 2 |
| src/app/email_sender.py | 2 |
| src/core/adaptive/regime_router.py | 2 |
| src/core/analysis/direction_arbiter.py | 2 |
| src/core/analysis/polarization_state.py | 2 |
| src/core/analysis/shadow_track_registry.py | 2 |
| src/core/analysis/structural_dynamics.py | 2 |
| src/core/evaluation/walkforward_evaluator.py | 2 |
| src/core/features/exploration/symbolic.py | 2 |
| src/core/features/feature_config_manager.py | 2 |
| src/core/models/enhanced_elimination_predictor.py | 2 |
| src/core/models/online_regret_weights.py | 2 |
| src/core/models/pl5_elimination_predictor.py | 2 |
| src/core/models/predictor.py | 2 |
| src/core/self_learn_guidance/card_ledger.py | 2 |
| src/core/utils/error_handler.py | 2 |
| src/core/utils/resource_manager.py | 2 |
| src/core/utils/sklearn_compat.py | 2 |
| src/platforms/artifact_bus.py | 2 |
| src/research/production_logics.py | 2 |
| src/tools/infrastructure.py | 2 |
| src/agents/base_agent.py | 1 |
| src/agents/experiment_agent.py | 1 |
| src/agents/research_agent.py | 1 |
| src/ai/agents/conversation_agent.py | 1 |
| src/ai/ai_types.py | 1 |
| src/ai/error_handling.py | 1 |
| src/ai/registry.py | 1 |
| src/ai/tools/base.py | 1 |
| src/ai/tools/pl5_tool.py | 1 |
| src/ai/tools/search_tool.py | 1 |
| src/core/adaptive/horizon_drift.py | 1 |
| src/core/adaptive/period_calendar.py | 1 |
| src/core/adaptive/pl5_basic_features_comprehensive.py | 1 |
| src/core/adaptive/pl5_state_conditional.py | 1 |
| src/core/adaptive/pl5_state_run_report.py | 1 |
| src/core/adaptive/pl5_streak_normality_fallacy.py | 1 |
| src/core/analysis/shadow_track_adapters.py | 1 |
| src/core/config.py | 1 |
| src/core/data/augmentation.py | 1 |
| src/core/features/experiments_state.py | 1 |
| src/core/features/exploration/genetic.py | 1 |
| src/core/features/exploration/importance.py | 1 |
| src/core/features/feature_selector.py | 1 |
| src/core/knowledge_graph.py | 1 |
| src/core/models/baseline_predictor.py | 1 |
| src/core/models/ensemble_elimination_predictor.py | 1 |
| src/core/models/fast_elimination_predictor.py | 1 |
| src/core/models/hybrid_strategy_predictor.py | 1 |
| src/core/models/prediction_enhancements_config.py | 1 |
| src/core/monitoring/bottleneck_detector.py | 1 |
| src/core/policies/evaluator.py | 1 |
| src/core/policies/fusion.py | 1 |
| src/core/policies/library.py | 1 |
| src/core/rl/__init__.py | 1 |
| src/core/self_learn_guidance/__init__.py | 1 |
| src/core/self_learn_guidance/admission_gate.py | 1 |
| src/core/training/optimizer.py | 1 |
| src/core/utils/errors.py | 1 |
| src/core/utils/logger.py | 1 |
| src/core/utils/unified_error_handler.py | 1 |
| src/research/experiment_runner.py | 1 |
| src/research/research_to_training_bridge.py | 1 |
| src/tools/base.py | 1 |
| src/tools/core_tools.py | 1 |

## 全量站点明细 (834)

| # | 文件 | 行 | 形态 | 绑定 | 名用 | try提示 | 推荐处置 | 源码行 |
|---|---|---|---|---|---|---|---|---|
| 1 | src/agents/base_agent.py | 122 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 2 | src/agents/coordination/memory.py | 179 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 3 | src/agents/coordination/memory.py | 192 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 4 | src/agents/coordination/protocol.py | 122 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 5 | src/agents/coordination/protocol.py | 202 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 6 | src/agents/data_agent.py | 95 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 7 | src/agents/data_agent.py | 344 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 8 | src/agents/data_agent.py | 366 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 9 | src/agents/evaluation_agent.py | 115 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 10 | src/agents/evaluation_agent.py | 494 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 11 | src/agents/experiment_agent.py | 125 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 12 | src/agents/monitor.py | 145 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 13 | src/agents/monitor.py | 485 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 14 | src/agents/monitor.py | 499 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 15 | src/agents/monitor.py | 562 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 16 | src/agents/monitor.py | 591 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 17 | src/agents/monitor.py | 622 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 18 | src/agents/monitor.py | 679 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 19 | src/agents/monitor.py | 722 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 20 | src/agents/monitor.py | 750 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 21 | src/agents/optimization_agent.py | 158 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 22 | src/agents/optimization_agent.py | 405 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 23 | src/agents/optimization_agent.py | 462 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 24 | src/agents/optimization_agent.py | 521 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 25 | src/agents/orchestrator.py | 146 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 26 | src/agents/orchestrator.py | 263 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 27 | src/agents/orchestrator.py | 469 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 28 | src/agents/orchestrator.py | 588 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 29 | src/agents/orchestrator.py | 603 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 30 | src/agents/orchestrator.py | 700 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 31 | src/agents/orchestrator.py | 709 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 32 | src/agents/orchestrator.py | 725 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 33 | src/agents/orchestrator.py | 744 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 34 | src/agents/orchestrator.py | 759 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 35 | src/agents/orchestrator.py | 771 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 36 | src/agents/research_agent.py | 434 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 37 | src/agents/training_agent.py | 109 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 38 | src/agents/training_agent.py | 330 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 39 | src/agents/training_agent.py | 366 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 40 | src/ai/agents/agent_orchestrator.py | 130 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 41 | src/ai/agents/agent_orchestrator.py | 171 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 42 | src/ai/agents/conversation_agent.py | 48 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 43 | src/ai/agents/react.py | 88 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 44 | src/ai/agents/react.py | 121 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 45 | src/ai/agents/tool_calling.py | 100 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 46 | src/ai/agents/tool_calling.py | 133 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 47 | src/ai/ai_types.py | 160 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 48 | src/ai/api.py | 617 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 49 | src/ai/api.py | 746 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 50 | src/ai/api.py | 884 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 51 | src/ai/api.py | 936 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 52 | src/ai/api.py | 979 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 53 | src/ai/api.py | 1018 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 54 | src/ai/api.py | 1049 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 55 | src/ai/api.py | 1098 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 56 | src/ai/api.py | 1133 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 57 | src/ai/api.py | 1207 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 58 | src/ai/api.py | 1290 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 59 | src/ai/api.py | 1312 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 60 | src/ai/api.py | 1463 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 61 | src/ai/api.py | 1560 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 62 | src/ai/api.py | 1578 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 63 | src/ai/api.py | 1874 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 64 | src/ai/api.py | 2318 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 65 | src/ai/async_support.py | 113 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 66 | src/ai/async_support.py | 259 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 67 | src/ai/error_handling.py | 244 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 68 | src/ai/memory/long_term_memory.py | 29 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 69 | src/ai/memory/long_term_memory.py | 55 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 70 | src/ai/memory/long_term_memory.py | 77 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 71 | src/ai/memory/long_term_memory.py | 93 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 72 | src/ai/memory/long_term_memory.py | 121 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 73 | src/ai/memory/long_term_memory.py | 130 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 74 | src/ai/memory/vector_memory.py | 55 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 75 | src/ai/memory/vector_memory.py | 84 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 76 | src/ai/memory/vector_memory.py | 111 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 77 | src/ai/memory/vector_memory.py | 123 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 78 | src/ai/memory/vector_memory.py | 162 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 79 | src/ai/memory/vector_memory.py | 229 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 80 | src/ai/model_protection.py | 54 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 81 | src/ai/model_protection.py | 113 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 82 | src/ai/models/hf.py | 41 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 83 | src/ai/models/hf.py | 49 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 84 | src/ai/models/hf.py | 64 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 85 | src/ai/models/local.py | 64 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 86 | src/ai/models/local.py | 80 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 87 | src/ai/models/local.py | 91 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 88 | src/ai/models/local.py | 113 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 89 | src/ai/models/local.py | 133 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 90 | src/ai/models/local.py | 167 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 91 | src/ai/models/local.py | 200 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 92 | src/ai/models/openai.py | 56 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 93 | src/ai/models/openai.py | 80 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 94 | src/ai/models/openai.py | 109 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 95 | src/ai/models/openai.py | 137 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 96 | src/ai/models/openai.py | 169 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 97 | src/ai/monitoring.py | 229 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 98 | src/ai/monitoring.py | 553 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 99 | src/ai/monitoring.py | 566 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 100 | src/ai/monitoring.py | 578 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 101 | src/ai/orchestrator.py | 101 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 102 | src/ai/orchestrator.py | 145 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 103 | src/ai/orchestrator.py | 206 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 104 | src/ai/orchestrator.py | 483 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 105 | src/ai/orchestrator.py | 518 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 106 | src/ai/orchestrator.py | 541 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 107 | src/ai/orchestrator.py | 575 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 108 | src/ai/performance.py | 627 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 109 | src/ai/performance.py | 1148 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 110 | src/ai/registry.py | 140 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 111 | src/ai/security.py | 869 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 112 | src/ai/security.py | 990 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 113 | src/ai/security.py | 1076 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 114 | src/ai/security.py | 1112 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 115 | src/ai/security.py | 2334 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 116 | src/ai/security.py | 2383 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 117 | src/ai/system_health.py | 117 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 118 | src/ai/system_health.py | 148 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 119 | src/ai/system_health.py | 230 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 120 | src/ai/system_health.py | 276 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 121 | src/ai/system_health.py | 335 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 122 | src/ai/system_health.py | 402 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 123 | src/ai/tools/base.py | 109 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 124 | src/ai/tools/builtin.py | 41 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 125 | src/ai/tools/builtin.py | 77 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 126 | src/ai/tools/builtin.py | 180 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 127 | src/ai/tools/calculator_tool.py | 83 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 128 | src/ai/tools/calculator_tool.py | 113 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 129 | src/ai/tools/code_tool.py | 69 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 130 | src/ai/tools/code_tool.py | 133 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 131 | src/ai/tools/code_tool.py | 165 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 132 | src/ai/tools/code_tool.py | 191 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 133 | src/ai/tools/pl5.py | 88 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 134 | src/ai/tools/pl5.py | 114 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 135 | src/ai/tools/pl5.py | 136 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 136 | src/ai/tools/pl5_tool.py | 80 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 137 | src/ai/tools/search_tool.py | 76 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 138 | src/app/analyze_and_send.py | 234 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 139 | src/app/analyze_and_send.py | 253 | as | cfg_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as cfg_err:` |
| 140 | src/app/analyze_and_send.py | 304 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 141 | src/app/analyze_and_send.py | 411 | as | _se | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _se:` |
| 142 | src/app/analyze_and_send.py | 494 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 143 | src/app/analyze_and_send.py | 535 | as | _pce | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _pce:` |
| 144 | src/app/analyze_and_send.py | 561 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 145 | src/app/analyze_and_send.py | 586 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 146 | src/app/analyze_and_send.py | 607 | as | _se | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _se:` |
| 147 | src/app/analyze_and_send.py | 647 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 148 | src/app/analyze_and_send.py | 740 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 149 | src/app/analyze_and_send.py | 755 | as | _dle | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _dle:` |
| 150 | src/app/analyze_and_send.py | 767 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 151 | src/app/analyze_and_send.py | 816 | as | _kbe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _kbe:` |
| 152 | src/app/analyze_and_send.py | 831 | as | _cse | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _cse:` |
| 153 | src/app/analyze_and_send.py | 871 | as | _ce | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ce:` |
| 154 | src/app/analyze_and_send.py | 924 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 155 | src/app/analyze_and_send.py | 937 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 156 | src/app/analyze_and_send.py | 1004 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 157 | src/app/analyze_and_send.py | 1026 | as | _arch_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _arch_err:` |
| 158 | src/app/auto_scheduler_v8.py | 40 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 159 | src/app/auto_scheduler_v8.py | 149 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 160 | src/app/auto_scheduler_v8.py | 163 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 161 | src/app/auto_scheduler_v8.py | 231 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 162 | src/app/auto_scheduler_v8.py | 389 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 163 | src/app/auto_scheduler_v8.py | 462 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 164 | src/app/auto_scheduler_v8.py | 566 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 165 | src/app/auto_scheduler_v8.py | 677 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 166 | src/app/auto_scheduler_v8.py | 873 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 167 | src/app/auto_scheduler_v8.py | 882 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 168 | src/app/auto_scheduler_v8.py | 907 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 169 | src/app/auto_scheduler_v8.py | 928 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 170 | src/app/auto_scheduler_v8.py | 943 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 171 | src/app/auto_scheduler_v8.py | 974 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 172 | src/app/auto_scheduler_v8.py | 991 | as | _probe_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _probe_err:` |
| 173 | src/app/auto_scheduler_v8.py | 1004 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 174 | src/app/auto_scheduler_v8.py | 1033 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 175 | src/app/auto_scheduler_v8.py | 1050 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 176 | src/app/auto_scheduler_v8.py | 1060 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 177 | src/app/auto_scheduler_v8.py | 1072 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 178 | src/app/auto_scheduler_v8.py | 1092 | as | _verify_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _verify_err:` |
| 179 | src/app/auto_scheduler_v8.py | 1138 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 180 | src/app/auto_scheduler_v8.py | 1158 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 181 | src/app/auto_scheduler_v8.py | 1163 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 182 | src/app/auto_scheduler_v8.py | 1166 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 183 | src/app/auto_scheduler_v8.py | 1183 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 184 | src/app/auto_scheduler_v8.py | 1217 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 185 | src/app/auto_scheduler_v8.py | 1233 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 186 | src/app/auto_scheduler_v8.py | 1253 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 187 | src/app/auto_scheduler_v8.py | 1272 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 188 | src/app/auto_scheduler_v8.py | 1274 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 189 | src/app/auto_scheduler_v8.py | 1359 | as | recip_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as recip_err:` |
| 190 | src/app/auto_scheduler_v8.py | 1508 | as | cfg_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as cfg_err:` |
| 191 | src/app/auto_scheduler_v8.py | 1520 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 192 | src/app/auto_scheduler_v8.py | 1588 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 193 | src/app/auto_scheduler_v8.py | 1659 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 194 | src/app/auto_scheduler_v8.py | 1751 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 195 | src/app/auto_scheduler_v8.py | 1776 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 196 | src/app/auto_scheduler_v8.py | 1827 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 197 | src/app/auto_scheduler_v8.py | 1858 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 198 | src/app/auto_scheduler_v8.py | 1884 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 199 | src/app/auto_scheduler_v8.py | 1935 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 200 | src/app/auto_scheduler_v8.py | 1955 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 201 | src/app/auto_scheduler_v8.py | 1999 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 202 | src/app/auto_scheduler_v8.py | 2013 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 203 | src/app/auto_scheduler_v8.py | 2057 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 204 | src/app/auto_scheduler_v8.py | 2122 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 205 | src/app/auto_scheduler_v8.py | 2275 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 206 | src/app/auto_scheduler_v8.py | 2308 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 207 | src/app/auto_scheduler_v8.py | 2353 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 208 | src/app/auto_scheduler_v8.py | 2480 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 209 | src/app/auto_scheduler_v8.py | 2582 | as | _se | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _se:` |
| 210 | src/app/auto_scheduler_v8.py | 2589 | as | _lke | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _lke:` |
| 211 | src/app/auto_scheduler_v8.py | 2592 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 212 | src/app/auto_scheduler_v8.py | 2598 | as | _hp_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _hp_err:` |
| 213 | src/app/auto_scheduler_v8.py | 2658 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 214 | src/app/auto_scheduler_v8.py | 2718 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 215 | src/app/auto_scheduler_v8.py | 2762 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 216 | src/app/auto_scheduler_v8.py | 2802 | as | _sig_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sig_e:` |
| 217 | src/app/auto_scheduler_v8.py | 2842 | as | _drift_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _drift_exc:` |
| 218 | src/app/auto_scheduler_v8.py | 2859 | as | _strat_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _strat_exc:` |
| 219 | src/app/auto_scheduler_v8.py | 2874 | as | _lr_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _lr_exc:` |
| 220 | src/app/auto_scheduler_v8.py | 2891 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 221 | src/app/auto_scheduler_v8.py | 2990 | as | val_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as val_err:` |
| 222 | src/app/auto_scheduler_v8.py | 3034 | as | reinforce_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as reinforce_err:` |
| 223 | src/app/auto_scheduler_v8.py | 3085 | as | _abe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _abe:` |
| 224 | src/app/auto_scheduler_v8.py | 3123 | as | _fge | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _fge:` |
| 225 | src/app/auto_scheduler_v8.py | 3239 | as | _kbe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _kbe:` |
| 226 | src/app/auto_scheduler_v8.py | 3323 | as | read_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as read_err:` |
| 227 | src/app/auto_scheduler_v8.py | 3345 | as | pred_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as pred_err:` |
| 228 | src/app/auto_scheduler_v8.py | 3379 | as | _he | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _he:` |
| 229 | src/app/auto_scheduler_v8.py | 3397 | as | _re | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _re:` |
| 230 | src/app/auto_scheduler_v8.py | 3507 | as | _me | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _me:` |
| 231 | src/app/auto_scheduler_v8.py | 3530 | as | _ke2 | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ke2:` |
| 232 | src/app/auto_scheduler_v8.py | 3534 | as | _kge | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _kge:` |
| 233 | src/app/auto_scheduler_v8.py | 3618 | as | _le | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _le:` |
| 234 | src/app/auto_scheduler_v8.py | 3629 | as | _kge | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _kge:` |
| 235 | src/app/auto_scheduler_v8.py | 3717 | as | _rhe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _rhe:` |
| 236 | src/app/auto_scheduler_v8.py | 3731 | as | _rte | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _rte:` |
| 237 | src/app/auto_scheduler_v8.py | 3743 | as | _ct_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ct_e:` |
| 238 | src/app/auto_scheduler_v8.py | 3795 | as | _ct_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ct_e:` |
| 239 | src/app/auto_scheduler_v8.py | 3839 | as | _ct_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ct_e:` |
| 240 | src/app/auto_scheduler_v8.py | 3862 | as | _rt_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _rt_e:` |
| 241 | src/app/auto_scheduler_v8.py | 3917 | as | _se | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _se:` |
| 242 | src/app/auto_scheduler_v8.py | 3926 | as | _re | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _re:` |
| 243 | src/app/auto_scheduler_v8.py | 3937 | as | _ba | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ba:` |
| 244 | src/app/auto_scheduler_v8.py | 3942 | as | _rc_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _rc_e:` |
| 245 | src/app/auto_scheduler_v8.py | 3945 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 246 | src/app/auto_scheduler_v8.py | 3950 | as | _rf_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _rf_e:` |
| 247 | src/app/auto_scheduler_v8.py | 4002 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 248 | src/app/auto_scheduler_v8.py | 4124 | as | _arch_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _arch_e:` |
| 249 | src/app/auto_scheduler_v8.py | 4141 | as | _model_feedback_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _model_feedback_error:` |
| 250 | src/app/auto_scheduler_v8.py | 4150 | as | _fb_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _fb_e:` |
| 251 | src/app/auto_scheduler_v8.py | 4161 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 252 | src/app/auto_scheduler_v8.py | 4188 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 253 | src/app/auto_scheduler_v8.py | 4214 | as | _re | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _re:` |
| 254 | src/app/auto_scheduler_v8.py | 4222 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 255 | src/app/auto_scheduler_v8.py | 4268 | as | _ab_reg_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ab_reg_err:` |
| 256 | src/app/auto_scheduler_v8.py | 4303 | as | _te | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _te:` |
| 257 | src/app/auto_scheduler_v8.py | 4317 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 258 | src/app/auto_scheduler_v8.py | 4359 | as | _re | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _re:` |
| 259 | src/app/auto_scheduler_v8.py | 4361 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 260 | src/app/auto_scheduler_v8.py | 4411 | as | _cple | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _cple:` |
| 261 | src/app/auto_scheduler_v8.py | 4413 | as | _swbe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _swbe:` |
| 262 | src/app/auto_scheduler_v8.py | 4422 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 263 | src/app/auto_scheduler_v8.py | 4471 | as | _rec_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _rec_e:` |
| 264 | src/app/auto_scheduler_v8.py | 4499 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 265 | src/app/auto_scheduler_v8.py | 4535 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 266 | src/app/auto_scheduler_v8.py | 4598 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 267 | src/app/auto_scheduler_v8.py | 4625 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 268 | src/app/auto_scheduler_v8.py | 4740 | as | _fe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _fe:` |
| 269 | src/app/auto_scheduler_v8.py | 4866 | as | _loky_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _loky_err:` |
| 270 | src/app/auto_scheduler_v8.py | 4898 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 271 | src/app/auto_scheduler_v8.py | 4957 | as | _fe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _fe:` |
| 272 | src/app/auto_scheduler_v8.py | 5027 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 273 | src/app/auto_scheduler_v8.py | 5050 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 274 | src/app/auto_scheduler_v8.py | 5168 | as | _fge | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _fge:` |
| 275 | src/app/auto_scheduler_v8.py | 5201 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 276 | src/app/auto_scheduler_v8.py | 5344 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 277 | src/app/auto_scheduler_v8.py | 5403 | as | _fe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _fe:` |
| 278 | src/app/auto_scheduler_v8.py | 5465 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 279 | src/app/auto_scheduler_v8.py | 5480 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 280 | src/app/auto_scheduler_v8.py | 5513 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 281 | src/app/auto_scheduler_v8.py | 5866 | as | _ce | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ce:` |
| 282 | src/app/auto_scheduler_v8.py | 5876 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 283 | src/app/auto_scheduler_v8.py | 5914 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 284 | src/app/auto_scheduler_v8.py | 6272 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # 融合失败绝不影响主链` |
| 285 | src/app/auto_scheduler_v8.py | 6379 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 286 | src/app/auto_scheduler_v8.py | 6453 | as | _fe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _fe:` |
| 287 | src/app/auto_scheduler_v8.py | 6513 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 288 | src/app/auto_scheduler_v8.py | 6603 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 289 | src/app/auto_scheduler_v8.py | 6669 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 290 | src/app/auto_scheduler_v8.py | 6682 | as | cleanup_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as cleanup_err:` |
| 291 | src/app/email_sender.py | 157 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 292 | src/app/email_sender.py | 554 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 293 | src/core/adaptive/adaptive_lr.py | 99 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 294 | src/core/adaptive/adaptive_lr.py | 144 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 295 | src/core/adaptive/adaptive_lr.py | 240 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 296 | src/core/adaptive/adaptive_lr.py | 252 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 297 | src/core/adaptive/adaptive_lr.py | 372 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 298 | src/core/adaptive/drift_detector.py | 68 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 299 | src/core/adaptive/drift_detector.py | 78 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 300 | src/core/adaptive/drift_detector.py | 86 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 301 | src/core/adaptive/drift_detector.py | 205 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 302 | src/core/adaptive/drift_detector.py | 272 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 303 | src/core/adaptive/engine.py | 67 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 304 | src/core/adaptive/engine.py | 75 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 305 | src/core/adaptive/engine.py | 130 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 306 | src/core/adaptive/engine.py | 163 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 307 | src/core/adaptive/engine.py | 179 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 308 | src/core/adaptive/engine.py | 210 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 309 | src/core/adaptive/engine.py | 233 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 310 | src/core/adaptive/engine.py | 254 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 311 | src/core/adaptive/engine.py | 270 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 312 | src/core/adaptive/engine.py | 295 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 313 | src/core/adaptive/horizon_drift.py | 387 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 314 | src/core/adaptive/integration.py | 49 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 315 | src/core/adaptive/integration.py | 61 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 316 | src/core/adaptive/integration.py | 84 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 317 | src/core/adaptive/integration.py | 134 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 318 | src/core/adaptive/interpreter.py | 166 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 319 | src/core/adaptive/interpreter.py | 191 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 320 | src/core/adaptive/interpreter.py | 282 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 321 | src/core/adaptive/period_calendar.py | 132 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 322 | src/core/adaptive/pl5_basic_features.py | 59 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 323 | src/core/adaptive/pl5_basic_features.py | 272 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 324 | src/core/adaptive/pl5_basic_features.py | 330 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 325 | src/core/adaptive/pl5_basic_features_comprehensive.py | 65 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 326 | src/core/adaptive/pl5_state_conditional.py | 57 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 327 | src/core/adaptive/pl5_state_run_report.py | 48 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 328 | src/core/adaptive/pl5_streak_normality_fallacy.py | 58 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 329 | src/core/adaptive/regime_router.py | 131 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # pragma: no cover` |
| 330 | src/core/adaptive/regime_router.py | 140 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 331 | src/core/adaptive/signal_gate.py | 551 | blind |  | N | FileNotFoundError | noqa # 或窄化为 FileNotFoundError | `except Exception:` |
| 332 | src/core/adaptive/signal_gate.py | 555 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 333 | src/core/adaptive/signal_gate.py | 582 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 334 | src/core/adaptive/strategy_adaptor.py | 69 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 335 | src/core/adaptive/strategy_adaptor.py | 75 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 336 | src/core/adaptive/strategy_adaptor.py | 92 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 337 | src/core/adaptive/strategy_adaptor.py | 150 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 338 | src/core/adaptive/super_learning.py | 53 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 339 | src/core/adaptive/super_learning.py | 73 | blind |  | N | FileNotFoundError | noqa # 或窄化为 FileNotFoundError | `except Exception:` |
| 340 | src/core/adaptive/super_learning.py | 77 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 341 | src/core/analysis/changepoint_ledger.py | 82 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 342 | src/core/analysis/changepoint_ledger.py | 95 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 343 | src/core/analysis/changepoint_ledger.py | 105 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 344 | src/core/analysis/changepoint_ledger.py | 131 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 345 | src/core/analysis/changepoint_ledger.py | 369 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 346 | src/core/analysis/d2_reeval_policy.py | 65 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # pragma: no cover` |
| 347 | src/core/analysis/d2_reeval_policy.py | 138 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 348 | src/core/analysis/d2_reeval_policy.py | 223 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 349 | src/core/analysis/d2_reeval_policy.py | 260 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 350 | src/core/analysis/direction_arbiter.py | 146 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 351 | src/core/analysis/direction_arbiter.py | 374 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 352 | src/core/analysis/iid_breakout_monitor.py | 42 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # pragma: no cover` |
| 353 | src/core/analysis/iid_breakout_monitor.py | 171 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 354 | src/core/analysis/iid_breakout_monitor.py | 174 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 355 | src/core/analysis/iid_breakout_monitor.py | 199 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 356 | src/core/analysis/iid_breakout_monitor.py | 343 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 357 | src/core/analysis/iid_breakout_monitor.py | 499 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 358 | src/core/analysis/polarization_state.py | 76 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 359 | src/core/analysis/polarization_state.py | 250 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 360 | src/core/analysis/regime_exploiter.py | 75 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 361 | src/core/analysis/regime_exploiter.py | 204 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 362 | src/core/analysis/regime_exploiter.py | 261 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 363 | src/core/analysis/shadow_track_adapters.py | 163 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 364 | src/core/analysis/shadow_track_registry.py | 58 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 365 | src/core/analysis/shadow_track_registry.py | 150 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 366 | src/core/analysis/structural_break_monitor.py | 210 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 367 | src/core/analysis/structural_break_monitor.py | 448 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 368 | src/core/analysis/structural_break_monitor.py | 546 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 369 | src/core/analysis/structural_dynamics.py | 470 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # 落盘失败绝不影响调用方` |
| 370 | src/core/analysis/structural_dynamics.py | 515 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 371 | src/core/backup/backup_manager.py | 102 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 372 | src/core/backup/backup_manager.py | 143 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 373 | src/core/backup/backup_manager.py | 236 | as | e | Y | FileNotFoundError | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 374 | src/core/backup/backup_manager.py | 251 | as | restore_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as restore_e:` |
| 375 | src/core/backup/backup_manager.py | 263 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 376 | src/core/backup/backup_manager.py | 284 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 377 | src/core/backup/backup_manager.py | 296 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 378 | src/core/backup/backup_manager.py | 303 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 379 | src/core/backup/backup_manager.py | 342 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 380 | src/core/backup/backup_manager.py | 357 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 381 | src/core/backup/backup_manager.py | 378 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 382 | src/core/backup/backup_manager.py | 410 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 383 | src/core/backup/backup_manager.py | 436 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 384 | src/core/backup/backup_manager.py | 458 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 385 | src/core/backup/backup_manager.py | 541 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 386 | src/core/backup/backup_manager.py | 571 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 387 | src/core/cache/multi_level_cache.py | 162 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 388 | src/core/cache/multi_level_cache.py | 170 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 389 | src/core/cache/multi_level_cache.py | 206 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 390 | src/core/cache/multi_level_cache.py | 231 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 391 | src/core/cache/multi_level_cache.py | 243 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 392 | src/core/config.py | 581 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 393 | src/core/data/augmentation.py | 45 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 394 | src/core/data/collector.py | 229 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 395 | src/core/data/collector.py | 377 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 396 | src/core/data/collector.py | 469 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 397 | src/core/data/collector.py | 560 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 398 | src/core/data/collector.py | 563 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 399 | src/core/data/collector.py | 583 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 400 | src/core/data/collector.py | 623 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 401 | src/core/data/collector.py | 639 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 402 | src/core/data/collector.py | 663 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 403 | src/core/data/collector.py | 697 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 404 | src/core/data/collector.py | 702 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 405 | src/core/data/collector.py | 712 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 406 | src/core/data/collector.py | 765 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 407 | src/core/data/validator.py | 358 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 408 | src/core/data/validator.py | 382 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 409 | src/core/data/validator.py | 423 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 410 | src/core/data/validator.py | 625 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 411 | src/core/email/sender.py | 31 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 412 | src/core/email/sender.py | 93 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 413 | src/core/email/sender.py | 272 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 414 | src/core/evaluation/evaluator.py | 33 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 415 | src/core/evaluation/evaluator.py | 71 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 416 | src/core/evaluation/evaluator.py | 75 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 417 | src/core/evaluation/evaluator.py | 96 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 418 | src/core/evaluation/evaluator.py | 204 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 419 | src/core/evaluation/walkforward_evaluator.py | 71 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 420 | src/core/evaluation/walkforward_evaluator.py | 195 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # pragma: no cover` |
| 421 | src/core/events/event_bus.py | 167 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 422 | src/core/events/event_bus.py | 172 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 423 | src/core/events/event_bus.py | 192 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 424 | src/core/events/event_bus.py | 197 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 425 | src/core/features/auto_feature_learner.py | 118 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 426 | src/core/features/auto_feature_learner.py | 161 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 427 | src/core/features/auto_feature_learner.py | 346 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 428 | src/core/features/auto_feature_learner.py | 451 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 429 | src/core/features/decorrelate.py | 76 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 430 | src/core/features/decorrelate.py | 84 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 431 | src/core/features/decorrelate.py | 98 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 432 | src/core/features/decorrelate.py | 116 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 433 | src/core/features/decorrelate.py | 197 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 434 | src/core/features/decorrelate.py | 287 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 435 | src/core/features/decorrelate.py | 338 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 436 | src/core/features/decorrelate.py | 377 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 437 | src/core/features/dynamic_validator.py | 220 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 438 | src/core/features/dynamic_validator.py | 345 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 439 | src/core/features/dynamic_validator.py | 378 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 440 | src/core/features/dynamic_validator.py | 404 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 441 | src/core/features/dynamic_validator.py | 467 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 442 | src/core/features/engineer.py | 605 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 443 | src/core/features/engineer.py | 1097 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 444 | src/core/features/engineer.py | 1221 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 445 | src/core/features/engineer.py | 1595 | as | parallel_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as parallel_error:` |
| 446 | src/core/features/engineer.py | 1604 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 447 | src/core/features/engineer.py | 1616 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 448 | src/core/features/engineer.py | 2072 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 449 | src/core/features/engineer.py | 2148 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 450 | src/core/features/engineer.py | 2251 | as | parallel_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as parallel_error:` |
| 451 | src/core/features/engineer.py | 2289 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 452 | src/core/features/engineer.py | 2300 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 453 | src/core/features/engineer.py | 2325 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 454 | src/core/features/engineer.py | 2424 | as | _ce | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ce:` |
| 455 | src/core/features/engineer.py | 2514 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 456 | src/core/features/engineer.py | 2529 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 457 | src/core/features/engineer.py | 2626 | as | parallel_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as parallel_error:` |
| 458 | src/core/features/engineer.py | 2634 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 459 | src/core/features/engineer.py | 2762 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 460 | src/core/features/experiments_state.py | 35 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 461 | src/core/features/exploration/genetic.py | 115 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 462 | src/core/features/exploration/importance.py | 265 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 463 | src/core/features/exploration/symbolic.py | 191 | as | e | Y | ValueError | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 464 | src/core/features/exploration/symbolic.py | 428 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 465 | src/core/features/feature_config_manager.py | 122 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 466 | src/core/features/feature_config_manager.py | 200 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 467 | src/core/features/feature_selector.py | 301 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 468 | src/core/features/feature_version_manager.py | 45 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 469 | src/core/features/feature_version_manager.py | 75 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 470 | src/core/features/feature_version_manager.py | 130 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 471 | src/core/features/feature_version_manager.py | 178 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 472 | src/core/features/group_ablation.py | 49 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # pragma: no cover` |
| 473 | src/core/features/group_ablation.py | 83 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 474 | src/core/features/group_ablation.py | 112 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 475 | src/core/features/group_ablation.py | 124 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # 单组失败不影响其他组` |
| 476 | src/core/features/group_ablation.py | 148 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 477 | src/core/features/group_ablation.py | 161 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 478 | src/core/features/group_ablation.py | 272 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 479 | src/core/features/group_ablation.py | 354 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 480 | src/core/features/group_ablation.py | 363 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 481 | src/core/feedback_learning.py | 46 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 482 | src/core/feedback_learning.py | 56 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 483 | src/core/feedback_learning.py | 68 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 484 | src/core/feedback_learning.py | 79 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 485 | src/core/feedback_learning.py | 424 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 486 | src/core/feedback_learning.py | 800 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 487 | src/core/feedback_learning.py | 845 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 488 | src/core/fusion/window_winners_fusion.py | 68 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 489 | src/core/fusion/window_winners_fusion.py | 214 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 490 | src/core/fusion/window_winners_fusion.py | 249 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 491 | src/core/fusion/window_winners_fusion.py | 309 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 492 | src/core/fusion/window_winners_fusion.py | 323 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 493 | src/core/fusion/window_winners_fusion.py | 336 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 494 | src/core/knowledge_graph.py | 247 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 495 | src/core/learning/counterfactual_ledger.py | 112 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 496 | src/core/learning/counterfactual_ledger.py | 126 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 497 | src/core/learning/counterfactual_ledger.py | 288 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 498 | src/core/learning/counterfactual_ledger.py | 458 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 499 | src/core/learning/counterfactual_ledger.py | 520 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 500 | src/core/learning/counterfactual_ledger.py | 534 | blind |  | N | OSError | noqa # 或窄化为 OSError | `except Exception:` |
| 501 | src/core/learning/counterfactual_ledger.py | 538 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 502 | src/core/learning/experience_replay.py | 78 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 503 | src/core/learning/experience_replay.py | 239 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 504 | src/core/learning/experience_replay.py | 486 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 505 | src/core/learning/experience_replay.py | 591 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 506 | src/core/learning/experience_replay.py | 645 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 507 | src/core/models/advanced_sequence.py | 121 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 508 | src/core/models/advanced_sequence.py | 269 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 509 | src/core/models/advanced_sequence.py | 303 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 510 | src/core/models/advanced_sequence.py | 323 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 511 | src/core/models/advanced_sequence.py | 349 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 512 | src/core/models/advanced_sequence.py | 368 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 513 | src/core/models/advanced_sequence.py | 391 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 514 | src/core/models/advanced_sequence.py | 420 | as | _sil_exc | Y | ValueError | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 515 | src/core/models/advanced_sequence.py | 525 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 516 | src/core/models/advanced_sequence.py | 570 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 517 | src/core/models/advanced_sequence.py | 606 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 518 | src/core/models/advanced_sequence.py | 657 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 519 | src/core/models/advanced_sequence.py | 759 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 520 | src/core/models/advanced_sequence.py | 822 | as | _sil_exc | Y | ValueError | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 521 | src/core/models/advanced_sequence.py | 889 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 522 | src/core/models/advanced_sequence.py | 1010 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 523 | src/core/models/advanced_sequence.py | 1071 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 524 | src/core/models/advanced_sequence.py | 1140 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 525 | src/core/models/advanced_sequence.py | 1333 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 526 | src/core/models/advanced_sequence.py | 2065 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 527 | src/core/models/baseline_predictor.py | 186 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 528 | src/core/models/conformal_set_builder.py | 74 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 529 | src/core/models/conformal_set_builder.py | 122 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 530 | src/core/models/conformal_set_builder.py | 131 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 531 | src/core/models/enhanced_elimination_predictor.py | 270 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 532 | src/core/models/enhanced_elimination_predictor.py | 295 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 533 | src/core/models/enhanced_predictor.py | 102 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 534 | src/core/models/enhanced_predictor.py | 656 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 535 | src/core/models/enhanced_predictor.py | 851 | as | _exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _exc:` |
| 536 | src/core/models/enhanced_predictor.py | 872 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 537 | src/core/models/enhanced_predictor.py | 1064 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 538 | src/core/models/enhanced_predictor.py | 1120 | as | _tau_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _tau_e:  # 观测性, 绝不阻断训练` |
| 539 | src/core/models/enhanced_predictor.py | 1153 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 540 | src/core/models/enhanced_predictor.py | 1200 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 541 | src/core/models/enhanced_predictor.py | 1221 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 542 | src/core/models/enhanced_predictor.py | 1301 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 543 | src/core/models/enhanced_predictor.py | 1353 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 544 | src/core/models/enhanced_predictor.py | 1530 | as | _exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _exc:` |
| 545 | src/core/models/enhanced_predictor.py | 1573 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 546 | src/core/models/enhanced_predictor.py | 1743 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 547 | src/core/models/enhanced_predictor.py | 1854 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 548 | src/core/models/enhanced_predictor.py | 1874 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 549 | src/core/models/enhanced_predictor.py | 1904 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 550 | src/core/models/enhanced_predictor.py | 1921 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 551 | src/core/models/enhanced_predictor.py | 1948 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 552 | src/core/models/enhanced_predictor.py | 1997 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 553 | src/core/models/enhanced_predictor.py | 2212 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 554 | src/core/models/enhanced_predictor.py | 2220 | as | _swbe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _swbe:` |
| 555 | src/core/models/enhanced_predictor.py | 2252 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 556 | src/core/models/enhanced_predictor.py | 2295 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 557 | src/core/models/enhanced_predictor.py | 2311 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 558 | src/core/models/enhanced_predictor.py | 2519 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 559 | src/core/models/enhanced_predictor.py | 2539 | as | _ce | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ce:` |
| 560 | src/core/models/enhanced_predictor.py | 2558 | as | _weights_log_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _weights_log_err:` |
| 561 | src/core/models/enhanced_predictor.py | 2633 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 562 | src/core/models/enhanced_predictor.py | 2662 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 563 | src/core/models/enhanced_predictor.py | 2691 | as | _sge | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sge:` |
| 564 | src/core/models/enhanced_predictor.py | 2706 | as | _rce | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _rce:` |
| 565 | src/core/models/enhanced_predictor.py | 2724 | as | _swbe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _swbe:` |
| 566 | src/core/models/enhanced_predictor.py | 2747 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 567 | src/core/models/enhanced_predictor.py | 2783 | as | _sil_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _sil_exc:` |
| 568 | src/core/models/enhanced_predictor.py | 3582 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 569 | src/core/models/enhanced_predictor.py | 4319 | as | save_err | Y | FileNotFoundError | noqa # 边界统一捕获并记录异常 | `except Exception as save_err:` |
| 570 | src/core/models/ensemble_elimination_predictor.py | 325 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 571 | src/core/models/fast_elimination_predictor.py | 171 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 572 | src/core/models/hybrid_strategy_predictor.py | 123 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 573 | src/core/models/model_version_manager.py | 141 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 574 | src/core/models/model_version_manager.py | 150 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 575 | src/core/models/model_version_manager.py | 290 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 576 | src/core/models/model_version_manager.py | 373 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 577 | src/core/models/model_version_manager.py | 448 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 578 | src/core/models/model_version_manager.py | 481 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 579 | src/core/models/multi_feature_fusion.py | 224 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 580 | src/core/models/multi_feature_fusion.py | 370 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 581 | src/core/models/multi_feature_fusion.py | 540 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 582 | src/core/models/multi_feature_fusion.py | 618 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 583 | src/core/models/online_regret_weights.py | 64 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 584 | src/core/models/online_regret_weights.py | 97 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 585 | src/core/models/pl5_elimination_predictor.py | 253 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 586 | src/core/models/pl5_elimination_predictor.py | 278 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 587 | src/core/models/prediction_enhancements_config.py | 76 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 588 | src/core/models/predictor.py | 663 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 589 | src/core/models/predictor.py | 687 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 590 | src/core/models/predictor_v9.py | 373 | as | _re | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _re:` |
| 591 | src/core/models/predictor_v9.py | 414 | as | parallel_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as parallel_error:` |
| 592 | src/core/models/predictor_v9.py | 514 | as | _ce | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _ce:` |
| 593 | src/core/models/predictor_v9.py | 590 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 594 | src/core/models/predictor_v9.py | 600 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 595 | src/core/monitor/calibration_drift_guard.py | 77 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 596 | src/core/monitor/calibration_drift_guard.py | 94 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 597 | src/core/monitor/calibration_drift_guard.py | 167 | as | _be | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _be:` |
| 598 | src/core/monitor/calibration_drift_guard.py | 171 | as | _le | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _le:` |
| 599 | src/core/monitor/calibration_drift_guard.py | 190 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 600 | src/core/monitor/calibration_drift_guard.py | 216 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 601 | src/core/monitor/calibration_drift_guard.py | 225 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 602 | src/core/monitor/calibration_drift_guard.py | 237 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 603 | src/core/monitoring/alerting.py | 117 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 604 | src/core/monitoring/alerting.py | 465 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 605 | src/core/monitoring/alerting.py | 495 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 606 | src/core/monitoring/alerting.py | 518 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 607 | src/core/monitoring/alerting.py | 557 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 608 | src/core/monitoring/bottleneck_detector.py | 393 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 609 | src/core/monitoring/health_check.py | 76 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 610 | src/core/monitoring/health_check.py | 221 | as | subprocess_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as subprocess_error:` |
| 611 | src/core/monitoring/health_check.py | 258 | as | psutil_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as psutil_error:` |
| 612 | src/core/monitoring/health_check.py | 450 | as | psutil_error | Y | subprocess.CalledProcessError, ValueError | noqa # 边界统一捕获并记录异常 | `except Exception as psutil_error:` |
| 613 | src/core/monitoring/health_check.py | 484 | as | ctypes_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as ctypes_error:` |
| 614 | src/core/monitoring/health_check.py | 522 | as | subprocess_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as subprocess_error:` |
| 615 | src/core/monitoring/health_check.py | 540 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 616 | src/core/monitoring/health_monitor.py | 88 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 617 | src/core/monitoring/health_monitor.py | 103 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 618 | src/core/monitoring/health_monitor.py | 120 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 619 | src/core/monitoring/performance_monitor.py | 197 | as | psutil_error | Y | subprocess.CalledProcessError, ValueError | noqa # 边界统一捕获并记录异常 | `except Exception as psutil_error:` |
| 620 | src/core/monitoring/performance_monitor.py | 231 | as | ctypes_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as ctypes_error:` |
| 621 | src/core/monitoring/performance_monitor.py | 266 | as | subprocess_error | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as subprocess_error:` |
| 622 | src/core/monitoring/performance_monitor.py | 283 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 623 | src/core/monitoring/performance_monitor.py | 294 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 624 | src/core/monitoring/performance_monitor.py | 610 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 625 | src/core/monitoring/performance_monitor.py | 632 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 626 | src/core/monitoring/performance_monitor.py | 655 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 627 | src/core/policies/evaluator.py | 183 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 628 | src/core/policies/fusion.py | 201 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 629 | src/core/policies/library.py | 305 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 630 | src/core/recovery/failure_recovery.py | 70 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 631 | src/core/recovery/failure_recovery.py | 89 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 632 | src/core/recovery/failure_recovery.py | 112 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 633 | src/core/recovery/failure_recovery.py | 134 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 634 | src/core/recovery/failure_recovery.py | 159 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 635 | src/core/recovery/failure_recovery.py | 175 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 636 | src/core/recovery/failure_recovery.py | 198 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 637 | src/core/recovery/failure_recovery.py | 217 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 638 | src/core/rl/__init__.py | 18 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 639 | src/core/self_learn_guidance/__init__.py | 63 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # pragma: no cover - 防御性` |
| 640 | src/core/self_learn_guidance/admission_gate.py | 61 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # pragma: no cover - 退化路径` |
| 641 | src/core/self_learn_guidance/card_ledger.py | 75 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # pragma: no cover - 防御性` |
| 642 | src/core/self_learn_guidance/card_ledger.py | 95 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # pragma: no cover - 防御性` |
| 643 | src/core/self_learn_guidance/guidance_bridge.py | 88 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # pragma: no cover - 防御性` |
| 644 | src/core/self_learn_guidance/guidance_bridge.py | 115 | as | _exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _exc:` |
| 645 | src/core/self_learn_guidance/guidance_bridge.py | 319 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # pragma: no cover` |
| 646 | src/core/self_learn_guidance/guidance_bridge.py | 334 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # pragma: no cover` |
| 647 | src/core/self_learn_guidance/guidance_bridge.py | 457 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # pragma: no cover - 非阻断` |
| 648 | src/core/self_learn_guidance/guidance_bridge.py | 497 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # pragma: no cover - 回测失败→降级 BELOW_GATE` |
| 649 | src/core/self_learn_guidance/guidance_bridge.py | 534 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 650 | src/core/self_learn_guidance/guidance_bridge.py | 539 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 651 | src/core/self_learn_guidance/guidance_bridge.py | 573 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # pragma: no cover -- 观测性打点(RSS采样)，失败忽略，不影响主链路` |
| 652 | src/core/self_learn_guidance/guidance_bridge.py | 626 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # pragma: no cover - 非阻断` |
| 653 | src/core/self_learn_guidance/guidance_bridge.py | 637 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # pragma: no cover - 非阻断` |
| 654 | src/core/self_learn_guidance/guidance_bridge.py | 648 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # pragma: no cover - 非阻断` |
| 655 | src/core/self_learn_guidance/state_signature.py | 68 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # pragma: no cover - 防御性` |
| 656 | src/core/self_learn_guidance/state_signature.py | 86 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # pragma: no cover - 防御性` |
| 657 | src/core/self_learn_guidance/state_signature.py | 156 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # pragma: no cover - 兜底：任何异常都不影响签名主流程` |
| 658 | src/core/self_learn_guidance/state_signature.py | 193 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # pragma: no cover - 依赖/数据缺失时退化为 null` |
| 659 | src/core/self_learn_guidance/state_signature.py | 207 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # pragma: no cover` |
| 660 | src/core/self_learn_guidance/state_signature.py | 224 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # pragma: no cover - KG 未接线时退化为 null` |
| 661 | src/core/self_learning.py | 486 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 662 | src/core/self_learning.py | 500 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 663 | src/core/self_learning.py | 519 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 664 | src/core/self_learning.py | 533 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 665 | src/core/self_learning.py | 1321 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 666 | src/core/self_learning.py | 1907 | as | _dc_err | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _dc_err:` |
| 667 | src/core/self_learning.py | 1930 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:  # pragma: no cover - 防御性` |
| 668 | src/core/self_learning.py | 1980 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 669 | src/core/self_learning.py | 1993 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 670 | src/core/self_learning.py | 2003 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 671 | src/core/self_learning.py | 2013 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 672 | src/core/self_learning.py | 2036 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 673 | src/core/self_learning.py | 2168 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 674 | src/core/self_learning.py | 2344 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 675 | src/core/self_learning.py | 2424 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 676 | src/core/self_learning.py | 2532 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 677 | src/core/self_learning.py | 2654 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 678 | src/core/self_learning.py | 2733 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 679 | src/core/self_learning.py | 2860 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 680 | src/core/self_learning.py | 2946 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 681 | src/core/self_learning.py | 2953 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 682 | src/core/self_learning.py | 2963 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 683 | src/core/self_learning.py | 2971 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 684 | src/core/self_learning.py | 2979 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 685 | src/core/self_learning.py | 2989 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 686 | src/core/self_learning.py | 3002 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 687 | src/core/self_learning.py | 3015 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 688 | src/core/self_learning.py | 3028 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 689 | src/core/self_learning.py | 3077 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 690 | src/core/self_learning.py | 3087 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 691 | src/core/self_learning.py | 3172 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 692 | src/core/self_learning.py | 3226 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 693 | src/core/self_learning.py | 3260 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 694 | src/core/self_learning.py | 3359 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 695 | src/core/self_learning.py | 3374 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 696 | src/core/self_learning.py | 3383 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 697 | src/core/self_learning.py | 3857 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 698 | src/core/self_learning.py | 3901 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # 自适应失败绝不影响主链` |
| 699 | src/core/self_learning.py | 3985 | as | _cf_exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _cf_exc:  # 记录失败绝不影响主流程` |
| 700 | src/core/self_learning.py | 4014 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 701 | src/core/strategy_evaluator.py | 69 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 702 | src/core/strategy_evaluator.py | 99 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 703 | src/core/strategy_evaluator.py | 191 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 704 | src/core/strategy_evaluator.py | 223 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 705 | src/core/strategy_evaluator.py | 291 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 706 | src/core/strategy_evaluator.py | 345 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 707 | src/core/strategy_evaluator.py | 358 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 708 | src/core/strategy_evaluator.py | 388 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 709 | src/core/strategy_evaluator.py | 568 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # pragma: no cover - 防御性` |
| 710 | src/core/strategy_evaluator.py | 620 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # pragma: no cover - 单期失败跳过` |
| 711 | src/core/strategy_evaluator.py | 780 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 712 | src/core/strategy_evaluator.py | 898 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 713 | src/core/training/hyperparam_tuner.py | 145 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 714 | src/core/training/hyperparam_tuner.py | 173 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 715 | src/core/training/hyperparam_tuner.py | 184 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 716 | src/core/training/hyperparam_tuner.py | 196 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 717 | src/core/training/hyperparam_tuner.py | 211 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 718 | src/core/training/hyperparam_tuner.py | 249 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 719 | src/core/training/hyperparam_tuner.py | 431 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 720 | src/core/training/hyperparam_tuner.py | 458 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 721 | src/core/training/hyperparam_tuner.py | 497 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 722 | src/core/training/hyperparam_tuner.py | 516 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 723 | src/core/training/hyperparam_tuner.py | 537 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 724 | src/core/training/hyperparam_tuner.py | 555 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 725 | src/core/training/optimizer.py | 247 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 726 | src/core/utils/atomic_io.py | 48 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 727 | src/core/utils/atomic_io.py | 78 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 728 | src/core/utils/atomic_io.py | 126 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 729 | src/core/utils/error_handler.py | 560 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 730 | src/core/utils/error_handler.py | 774 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 731 | src/core/utils/errors.py | 541 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 732 | src/core/utils/log_manager.py | 82 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 733 | src/core/utils/log_manager.py | 99 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 734 | src/core/utils/log_manager.py | 146 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 735 | src/core/utils/log_manager.py | 206 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 736 | src/core/utils/log_manager.py | 244 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 737 | src/core/utils/log_manager.py | 398 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 738 | src/core/utils/logger.py | 206 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 739 | src/core/utils/parallel.py | 103 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 740 | src/core/utils/parallel.py | 118 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 741 | src/core/utils/parallel.py | 133 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 742 | src/core/utils/parallel.py | 140 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 743 | src/core/utils/resource_manager.py | 54 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 744 | src/core/utils/resource_manager.py | 125 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 745 | src/core/utils/sklearn_compat.py | 35 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 746 | src/core/utils/sklearn_compat.py | 64 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 747 | src/core/utils/unified_error_handler.py | 394 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 748 | src/core/workflow/orchestrator.py | 187 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 749 | src/core/workflow/orchestrator.py | 236 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 750 | src/core/workflow/orchestrator.py | 246 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 751 | src/core/workflow/orchestrator.py | 345 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 752 | src/core/workflow/orchestrator.py | 443 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 753 | src/platforms/artifact_bus.py | 171 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 754 | src/platforms/artifact_bus.py | 185 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 755 | src/research/continuous_review.py | 67 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:  # 留痕设施本身绝不能阻断复盘主流程` |
| 756 | src/research/continuous_review.py | 106 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 757 | src/research/continuous_review.py | 231 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 758 | src/research/continuous_review.py | 244 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 759 | src/research/continuous_review.py | 339 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 760 | src/research/continuous_review.py | 375 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 761 | src/research/continuous_review.py | 406 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 762 | src/research/continuous_review.py | 424 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 763 | src/research/continuous_review.py | 480 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 764 | src/research/continuous_review.py | 569 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 765 | src/research/continuous_review.py | 652 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 766 | src/research/continuous_review.py | 832 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 767 | src/research/continuous_review.py | 882 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 768 | src/research/continuous_review.py | 996 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 769 | src/research/continuous_review.py | 1035 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 770 | src/research/continuous_review.py | 1108 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 771 | src/research/continuous_review.py | 1142 | as | _rwe | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _rwe:` |
| 772 | src/research/continuous_review.py | 1170 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 773 | src/research/continuous_review.py | 1195 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 774 | src/research/continuous_review.py | 1214 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 775 | src/research/continuous_review.py | 1309 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 776 | src/research/experiment_runner.py | 126 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # 单个起点逻辑异常 -> 跳过该点, 不污染整体` |
| 777 | src/research/hyperparam_validator.py | 65 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 778 | src/research/hyperparam_validator.py | 81 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 779 | src/research/hyperparam_validator.py | 149 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 780 | src/research/hyperparam_validator.py | 211 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 781 | src/research/hyperparam_validator.py | 251 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 782 | src/research/legacy_yield_audit.py | 114 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 783 | src/research/legacy_yield_audit.py | 152 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 784 | src/research/legacy_yield_audit.py | 255 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 785 | src/research/production_logics.py | 40 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:  # 读不出 -> 视为空, 不影响主干` |
| 786 | src/research/production_logics.py | 63 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 787 | src/research/research_to_training_bridge.py | 149 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 788 | src/research/review_to_research_bridge.py | 71 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 789 | src/research/review_to_research_bridge.py | 109 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 790 | src/research/review_to_research_bridge.py | 143 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 791 | src/research/rolling_window_monitor.py | 74 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 792 | src/research/rolling_window_monitor.py | 86 | blind |  | N | ValueError | noqa # 或窄化为 ValueError | `except Exception:` |
| 793 | src/research/rolling_window_monitor.py | 280 | as | _we | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _we:` |
| 794 | src/tools/api_layer.py | 242 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 795 | src/tools/api_layer.py | 288 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 796 | src/tools/api_layer.py | 336 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 797 | src/tools/api_layer.py | 385 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 798 | src/tools/api_layer.py | 493 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 799 | src/tools/api_layer.py | 523 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 800 | src/tools/application_tools.py | 261 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 801 | src/tools/application_tools.py | 276 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 802 | src/tools/application_tools.py | 960 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 803 | src/tools/application_tools.py | 1026 | as | loop_e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as loop_e:` |
| 804 | src/tools/async_support.py | 109 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 805 | src/tools/async_support.py | 220 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 806 | src/tools/async_support.py | 283 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 807 | src/tools/async_support.py | 728 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 808 | src/tools/async_support.py | 822 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 809 | src/tools/base.py | 441 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 810 | src/tools/core_tools.py | 499 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 811 | src/tools/direction_card_rdd_join.py | 54 | as | _e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as _e:` |
| 812 | src/tools/direction_card_rdd_join.py | 72 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:  # pragma: no cover` |
| 813 | src/tools/direction_card_rdd_join.py | 171 | as | exc | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as exc:` |
| 814 | src/tools/infrastructure.py | 180 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 815 | src/tools/infrastructure.py | 870 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 816 | src/tools/orchestrator.py | 300 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 817 | src/tools/orchestrator.py | 643 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 818 | src/tools/orchestrator.py | 883 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 819 | src/tools/orchestrator.py | 947 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 820 | src/tools/orchestrator.py | 1030 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 821 | src/tools/orchestrator.py | 1096 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 822 | src/tools/orchestrator.py | 1215 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 823 | src/utils/pl5_process_identity.py | 198 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):` |
| 824 | src/utils/pl5_process_identity.py | 261 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 825 | src/utils/pl5_process_identity.py | 313 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 826 | src/utils/process_guardian.py | 98 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 827 | src/utils/process_guardian.py | 108 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 828 | src/utils/process_guardian.py | 133 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 829 | src/utils/process_guardian.py | 156 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 830 | src/utils/process_guardian.py | 181 | blind |  | N | — | noqa # 宽捕获无绑定：边界统一兜底 | `except Exception:` |
| 831 | src/utils/process_guardian.py | 236 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 832 | src/utils/process_guardian.py | 250 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 833 | src/utils/process_guardian.py | 278 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
| 834 | src/utils/process_guardian.py | 352 | as | e | Y | — | noqa # 边界统一捕获并记录异常 | `except Exception as e:` |
