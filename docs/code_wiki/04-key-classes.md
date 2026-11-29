# 04 关键类与函数

> 只列生产主链/门控相关的核心对象；实验与归档模块不展开。行号以 2026-11-13 工作区为准。

## 4.1 调度与编排

### AutoSchedulerV8

文件：[auto_scheduler_v8.py](../../src/app/auto_scheduler_v8.py#L93)

| 成员 | 行 | 说明 |
|---|---|---|
| `__init__()` | 96 | 加载 scheduler/workflow 配置、生成有效配置快照、初始化 orchestrator、构建 `task_map` |
| `load_config()` | 155 | 读取 `scheduler_config_v8.json`；缺键用默认值并告警 |
| `_build_task_map()` | 519 | 注册 30 个任务处理器；启动自检：主链处理器缺失即 `raise RuntimeError` |
| `_build_task_dependencies()` | 846 | 构建单一依赖图；仅保留当前链中存在的依赖 |
| `_sync_chain_tasks_into_orchestrator_state()` | 898 | 把动态插入的扫描任务补登记到 orchestrator 状态表（不入 `task_order`） |
| `_acquire_run_lock()` / `_release_run_lock()` | 1202 / 1351 | 周期运行锁，含陈旧锁清理、失败计数、fail-open 策略 |
| `execute_with_retry()` | 1554 | 指数退避重试 + 结构化日志 + OC span |
| `task_fetch_data()` | 1636 | 数据采集；成功后触发 `task_feedback_learning()` |
| `task_evaluate()` | 1702 | 评估上期预测、写 `evaluation_feedback.json` |
| `task_optimize()` | 1857 | 策略/参数优化 |
| `task_incremental_train()` | 2883 | 加载模型并校验；模型缺失/过期则全量训练兜底 |
| `task_train()` | 3233 | 薄壳，转 [run_train](../../src/app/tasks/training.py#L23) |
| `task_self_evolve()` | 3239 | 调 `run_self_evolution()`；故障隔离，恒返回 True |
| `task_send_report()` | 3347 | 薄壳，转 `run_send_report` |
| `task_research_sweep()` | 3353 | 科研四重门扫描 |
| `task_signal_gate_sweep()` | 3556 | 逐期信号门控 |
| `task_horizon_drift_sweep()` | 3659 | 多视界漂移 |
| `task_process_monitor()` | 3703 | 过程监控证据 |
| `task_lateral_supply_sweep()` | 3823 | 侧边界供给裁决（影子） |
| `task_learning_artifact_sweep()` | 3963 | 学习产物观测 |
| `task_learning_contract()` | 4129 | 统一学习契约唯一评估点 |
| `task_observability_center_sweep()` | 4395 | OC 快照 + `system_health` |
| `task_oc_decision_sweep()` | 4527 | OC 决策面（影子） |
| `task_direction_admission_shadow()` | 4734 | 方向卡准入影子 |
| `task_reconcile_archive()` | 5066 | 预测归档对账 |
| `task_continuous_review()` | 5584 | 自动化复盘 |
| `task_final_prediction()` | 6317 | 薄壳，转 `run_final_prediction` |
| `run_full_pipeline()` | 5829 | **唯一执行器**：锁→遍历任务→依赖门控→重试→阻断→耗时/预算→告警→终态 |
| `_assess_freshness()` | 6300 | 数据新鲜度闸门（FRESH/HOLD/ALERT） |
| `run()` | 7967 | 定时模式入口（生产主链走 `run_full_pipeline`） |

### IntelligentWorkflowOrchestrator

文件：[orchestrator.py](../../src/core/workflow/orchestrator.py#L69)

| 成员 | 行 | 说明 |
|---|---|---|
| `__init__` | 88 | 状态文件、任务表、周期、调度时间 |
| `_init_state()` | 164 | 初始化任务状态 |
| `_load_state()` | 247 | 读取并校验周期状态 |
| `get_task_status()` | 409 | 返回 `pending/running/completed/failed` |
| `set_active_tasks()` | 414 | 登记主链实际任务 |
| `finalize_cycle()` | 424 | 主链结束时裁决 `completed/failed`，写 `end_time` |
| `start_task()/complete_task()/fail_task()` | 477/502/591 | 任务生命周期 |
| `get_next_pending_task()` | 470 | 回调链用（默认关闭） |
| `detect_missed_tasks()` | 709 | 漏任务检测 |

## 4.2 数据与特征

### PL5DataCollectorV8

文件：[collector.py](../../src/core/data/collector.py#L277)

| 成员 | 行 | 说明 |
|---|---|---|
| `fetch_from_network(source_name="lecai")` | 318 | 网络抓取，失败抛 `NetworkError` |
| `parse_raw_data(raw_text)` | 419 | 文本解析为 `period + wan/qian/bai/shi/ge` |
| `load_local_data()` | 579 | 本地回退 |
| `update_data()` | 640 | 四级回退：网络→本地→备份→抛错；交叉校验；写 processed/备份/版本 |
| `get_latest_period()` | 809 | 版本→processed→原始数据 |

辅助类：`DataValidator`（106）、`DataVersionManager`（153）、`find_period_gaps()`（238）。

### FeatureEngineerV9

文件：[engineer.py](../../src/core/features/engineer.py#L939)

| 成员 | 行 | 说明 |
|---|---|---|
| `__init__` | 942 | 缓存、配置、scaler、漂移检测器、并行开关 |
| `extract_all_features(df, select_top=100, feature_selection_method="rfe", enable_scaler=False, detect_drift=False, honor_contract=False)` | 2344 | 主入口：缓存键→21 组并行计算→契约锁→RFE→NaN 护栏→swb/cyclic/遗漏池 |
| `_compute_feature_group(df, group_name)` | 2311 | 单组分发 |
| `_select_features(df, n_features, method)` | 2891 | RFE/模型选择 |
| `_extract_short_window_break_features(df)` | 3031 | SWB 特征注入 |
| `_add_*` 系列 | 1017–2310 | 21 组特征实现 |
| `_compute_optimal_feature_count()` | 2989 | 自适应特征数（默认关） |

辅助类：

| 类 | 行 | 用途 |
|---|---|---|
| `FeatureImportanceAnalyzer` | 208 | 重要性、RFE、模型选择 |
| `FeatureCacheManager` | 393 | 特征缓存（LRU，键含输入指纹/参数/开关） |
| `FeatureDriftDetector` | 483 | PSI/KS 漂移检测 |
| `FeatureScaler` | 653 | 分组标准化/缺失填充 |
| `FeatureConfig` | 800 | 21 组默认开关与配置读写 |

契约工具：

- `purge_ridealong_from_contract()`（[engineer.py:926](../../src/core/features/engineer.py#L926)）：
  剔除 R8 遗漏池契约外列。
- [FeatureVersionManager](../../src/core/features/feature_version_manager.py#L49)：
  `save_feature_version()` / `load_feature_version()` / `check_feature_consistency()`。

## 4.3 模型与预测

### EnhancedPL5Predictor

文件：[enhanced_predictor.py](../../src/core/models/enhanced_predictor.py#L1082)

| 成员 | 行 | 说明 |
|---|---|---|
| `DEFAULT_WEIGHTS` | 1095 | 6 模型默认权重 |
| `_CONTRACT_6` | 1105 | `stacking/hmm/copula/bsts/mamba/itransformer` |
| `__init__` | 1136 | 初始化 6 模型、RL/Thompson、特征列、权重、增强配置、版本管理 |
| `fit(df, feature_cols, parallel=True, incremental=False)` | 1283 | 逐位置训练；Stacking/HMM/Copula/BSTS/Mamba/iTransformer；贝叶斯量化器；RL 初始化 |
| `_fit_position_models()` | 1751 | 单位置训练与 OOS 元特征 |
| `_incremental_update_position_models()` | 2058 | 增量更新 |
| `_align_features_to_model()` | 2212 | 预测期特征对齐；严重失配返回 `refused` |
| `predict(features, recent_original_data=None, top_k=8, use_rl=True, use_uncertainty=True, period=None, feature_names=None, model_weights=None, ensemble_method_override=None)` | 2714 | 6 模型推理→权重仲裁→融合→反饥饿→SWB→人工校正→Top-K |
| `_apply_dynamic_weights_if_enabled()` | 2471 | regret/regime/自学习/经验回放权重叠加 |
| `_apply_short_window_break_blend()` | 2594 | SWB 后验混合 |
| `apply_strategy_weights()` | 4186 | 应用策略权重 |
| `_resolve_fusion_weights()` | 4374 | 融合权重单点收敛口（仲裁/legacy） |
| `_compute_temperature()` | 4738 | 温度平滑 |
| `_top_k_voting()` | 4757 | Top-K 投票分布 |
| `update_with_feedback()` | 4996 | Thompson/性能历史更新 |
| `adjust_weights_by_history()` | 5137 | 历史权重调整 |
| `save_models()` | 5511 | 保存 pkl + 元数据/版本 |
| `load_models(validate_integrity=True, auto_migrate=True)` | 5712 | 加载并校验 |
| `validate_candidate_model()` | 5689 | 候选模型非劣性校验 |
| `validate_model_integrity()` | 6007 | 完整性校验 |
| `rollback_to_version()/rollback_to_backup()` | 6015/6030 | 回滚 |

内部融合关键常量/分支：

- `fusion_mode`：`consensus`（默认，出现次数优先）或 `weighted`（0.65 概率 + 0.25 投票），
  由 `PL5_FUSION_MODE` 覆盖（[L1170-1183](../../src/core/models/enhanced_predictor.py#L1170)）。
- 反饥饿：`STACKING_MIN_PROB` / `STACKING_MIN_RATIO`，只抬饥饿 digit，再从健康位按比例扣减。
- 共识融合评分：`_score = cnt * 10 + (9 - avg_rank)`（[L3256-3276](../../src/core/models/enhanced_predictor.py#L3256)）。

### StackingEnsemble

文件：[enhanced_predictor.py:310](../../src/core/models/enhanced_predictor.py#L310)

- 基学习器：`RandomForestClassifier` + `LGBMClassifier`（可选 `XGBClassifier`）。
- 元学习器：`LogisticRegression` / SGD ElasticNet，5 折 CV。
- 关键方法：`fit_position_models()`（567）、`predict_proba_position()`（709）、
  `_compute_enhanced_meta_features()`（485）、`_select_best_meta_learner()`（640）。

### 统计模型（advanced_sequence.py）

| 类 | 行 | 关键方法 | 说明 |
|---|---|---|---|
| `HiddenMarkovModel` | 21 | `fit`（186）、`predict_proba`（335）、`state_posterior`（380）、`score`（447） | GMM 发射、BIC/AIC 选状态、前向滤波 |
| `MultivariateCopula` | 485 | `fit`（727）、`select_best_copula`（775）、`simulate`（1025）、`get_joint_probability`（1097） | Gaussian/t/Clayton/Gumbel；Kendall τ |
| `BayesianStructuralTimeSeries` | 1231 | `fit`（1787）、`predict`（1879）、`predict_with_intervals`（1910）、`partial_fit`（2024）、`spectral_decomposition`（2186） | 趋势/季节/异常/后验采样 |

### 深度模型（纯 numpy）

| 类 | 文件/行 | 关键方法 | 训练范围 |
|---|---|---|---|
| `SelectiveSSMCore` | [mamba_predictor.py:31](../../src/core/models/mamba_predictor.py#L31) | `forward`（98） | 参数随机初始化，不训练 |
| `MambaBlock` | [mamba_predictor.py:155](../../src/core/models/mamba_predictor.py#L155) | `forward`（197） | 不训练 |
| `MambaSequencePredictor` | [mamba_predictor.py:234](../../src/core/models/mamba_predictor.py#L234) | `fit`（312）、`predict_proba`（430） | **只更新 `head_W/head_b`**；block 参数冻结 |
| `MultiPositionMambaPredictor` | [mamba_predictor.py:550](../../src/core/models/mamba_predictor.py#L550) | `fit`（583）、`predict`（616） | 逐位置包装 |
| `InvertedMultiHeadAttention` | [itransformer_predictor.py:29](../../src/core/models/itransformer_predictor.py#L29) | `forward`（59） | 不训练 |
| `iTransformerPredictor` | [itransformer_predictor.py:199](../../src/core/models/itransformer_predictor.py#L199) | `fit`（337）、`predict_proba`（451） | **只更新 `heads_W/heads_b`**；block 参数冻结 |

> 这是 07/08 两篇的核心事实：当前 Mamba/iTransformer 的「深度」部分只是随机特征变换，
> 真正被学习的只有最后一层线性分类头。它们对融合的贡献需要按这个事实重新评估。

### 不确定性与校准

| 模块 | 关键类/函数 | 说明 |
|---|---|---|
| 贝叶斯量化 | `EnhancedBayesianQuantifier`（[bayesian_uncertainty.py](../../src/core/models/bayesian_uncertainty.py)） | 校准/不确定性 |
| MC-Dropout | `mc_forward_fn`（[enhanced_predictor.py:2677](../../src/core/models/enhanced_predictor.py#L2677)） | 影子期级 EPU，默认关 |
| 共形 | [conformal_set_builder.py](../../src/core/models/conformal_set_builder.py)、[evaluation/conformal.py](../../src/core/evaluation/conformal.py) | Top-K 覆盖集合 |
| 校准矩阵 | [calibration_matrix.py](../../src/core/models/calibration_matrix.py) | 概率校准 |
| 严格评分 | [strict_scoring.py](../../src/core/evaluation/strict_scoring.py#L1) | log score、Brier 分解、收缩诊断 |

## 4.4 自学习与决策

### SelfLearningSystem

文件：[self_learning.py](../../src/core/self_learning.py#L498)

| 成员 | 行 | 说明 |
|---|---|---|
| `record_evaluation(accuracy, extra=None, top8_accuracy=None)` | 615 | 记录评估；兼容新旧口径 |
| `record_prediction_accuracy(per_position_topk, edge=None, extra=None)` | 643 | 记录逐位 Top-K + walk-forward 边缘 |
| `diagnose_weaknesses(min_samples=5)` | 671 | 基于 `model_position_hits` 找薄弱位置/模型；不足样本标 `insufficient_evidence` |
| `check_performance_alert()` | 1084 | WARNING/URGENT 告警 |
| `evaluate_recent_performance(window=0)` | 1211 | 近期表现/趋势 |
| `should_trigger_retrain()` | 1341 | Top-8 基线→Mann-Kendall→综合分→动态阈值→URGENT |
| `decide_learning_action()` | 1424 | 规则化决策：`collect_more_data / full_retrain / incremental_retrain / logic_* / monitor_and_validate` |
| `generate_structured_suggestions()` | 2002 | 结构化建议（参数/数据/模型/策略/经验回放等） |
| `apply_suggestion(suggestion_id=None, category=None, dry_run=False, human_approved=False)` | 4633 | 应用建议；`advisory_only` 需人工批准 |
| `rollback_suggestion()` | 5199 | 回滚 |
| `auto_apply_suggestions()` | 5276 | 自动应用（受 confidence/priority/A-B/白名单门控） |

关键常量：

- `_TOP8_BASELINE=0.80`、`_TOP8_WARN_BELOW=0.77`、`_TOP8_ALERT_BELOW=0.74`；
- `_TOP8_STD_HIGH=0.25`、`_OLD_STD_HIGH=0.06`；
- `_TOP3_BASELINE=0.30`、`_TOP3_WARN_BELOW=0.27`、`_TOP3_ALERT_BELOW=0.24`；
- severe 判定：逐组合精确二项 + BH + 族wise Monte Carlo（`_SEVERE_ALPHA=0.05`）。

### SuperLearningCoordinator

文件：[super_learning.py](../../src/core/adaptive/super_learning.py#L39)

| 成员 | 行 | 说明 |
|---|---|---|
| `evaluate(performance_records, drift_report=None, signal_report=None, strategy_report=None, lr_recommendation=None, current_learning_rate=None, strict_context=False, canary_passed=False, cycle="unknown", oc_evidence=None, context_refs=None, context_fresh=None, force=False, idempotent_same_cycle=False)` | 93 | 五门评估，输出统一学习契约 |
| `load_last_decision()` | 289 | 最近契约 |
| `load_previous_decision(current_cycle, max_age_cycles=2)` | 294 | 严格早于当前周期的契约（训练消费） |
| `load_previous_super_learning_decision()` | 328 | 模块级便捷函数 |

五门：

| 门 | 条件 |
|---|---|
| `evidence` | `sample_size >= min_samples`（默认 10） |
| `signal` | verdict ∈ `EDGE/EDGE_DETECTED/PASS/SIGNAL`；可被影子 PROMOTE 覆盖（warn-only） |
| `risk` | drift 非 severe/critical、volatility ≤ 口径上限（Top-8 0.25 / 旧 0.08）、策略集中度 ≤0.8、LR 变化 ≤0.2 |
| `cooldown` | 本周期未评估过、且 cycle 不同 |
| `context` | `context_fresh != False`；`strict_context` 时要求 drift/strategy/lr 均非 None |

动作选择（顺序）：

```
disabled -> observe
context_fresh=False -> collect_more_data
evidence 不足 -> collect_more_data
drift severe/critical -> cooldown ? full_retrain : observe
signal 未过 -> validate_signal
全门通过且 confidence>=0.65 -> incremental_retrain
否则 -> monitor_and_validate
```

`auto_apply_allowed = auto_apply && canary_passed && all(gates) && action in {incremental_retrain, full_retrain}`。

### SelfEvolutionEngine

文件：[engine.py](../../src/core/adaptive/engine.py#L37)

- 组合 `AdaptiveLRController`、`DriftDetector`、`StrategyAdaptor`、`SuperLearningCoordinator`、`ModelInterpreter`；
- `run()`（86）逐段执行并写 `models/self_evolution_log.json`；
- 任一段异常只记录状态，不影响整体。

### 信号门与结构突变

| 对象 | 行 | 说明 |
|---|---|---|
| `detect_signal()` | [signal_gate.py:158](../../src/core/adaptive/signal_gate.py#L158) | 由 6 模型分布计算期级信号分 |
| `evaluate_signal_gate()` | [signal_gate.py:606](../../src/core/adaptive/signal_gate.py#L606) | 历史子集显著性检验；`max` 或 `legacy` 模式 |
| `run_signal_gate_evaluation()` | 729 | 单次评估 |
| `run_signal_gate_sweep()` | 950 | 周期扫描，写 `signal_gate_state.json` |
| `StructuralBreakMonitor.monitor()` | [structural_break_monitor.py:243](../../src/core/analysis/structural_break_monitor.py#L243) | 短窗卡方/FDR、条件可预测性、输出 over/under_digits |
| `to_feature_dict()` | 628 | 转特征 |
| `run_monitor()` | 641 | 周期入口 |

### 融合权重仲裁

文件：[weight_arbiter.py](../../src/core/fusion/weight_arbiter.py#L596)

- `FusionContext`（558）：显式权重、策略权重、RL、动态权重、weight_set 推荐、
  applied_strategy_weights、evaluation_feedback 等候选。
- `resolve_fusion_weights(ctx, cfg)`（1366）：候选全收→单点裁决→硬契约校验→台账。
- 硬契约：
  - `strategy_override` 模式必须 identity passthrough；
  - `learned_delta/arbitrated` 输出前仅归一化一次；
  - `|sum-1|<=1e-9`；
  - `min >= w_min_floor`（默认 0.02）；
  - `|Δ|∞ <= max_linf_delta`（默认 0.10）。
- 当前配置：`enabled=true, mode=strategy_override`，因此数值与原基线逐位一致。

### 经验回放与反事实

| 函数 | 行 | 说明 |
|---|---|---|
| `record_training()` | [experience_replay.py:104](../../src/core/learning/experience_replay.py#L104) | 记录训练产物 |
| `record_prediction()` | 145 | 记录预测产物 |
| `record_prediction_outcome()` | 240 | 记录开奖结果/命中 |
| `record_prediction_skipped()` | 278 | 记录跳过（覆盖率可达成） |
| `merit_ledger()` | 444 | 按特征组/策略/模型聚合 Wilson 下界 |
| `sync_experience_replay_policy()` | 728 | 生成提权/降权决策 |
| `replay()` | 847 | 回放/汇总 |
| `CounterfactualLedger` | [counterfactual_ledger.py](../../src/core/learning/counterfactual_ledger.py) | 采纳 vs 跳过，RDD 阈值有效性 |

## 4.5 治理与可观测

| 对象 | 行 | 说明 |
|---|---|---|
| `EvidenceGuard` | [evidence_guard.py:105](../../src/core/evidence_guard.py#L105) | `check()/check_many()/all_fresh()/summary()`；校验 period/age |
| `build_health_snapshot()` | [health_aggregator.py:168](../../src/core/monitoring/health_aggregator.py#L168) | 四维 SLO + 组件 + 退化 + 状态契约 |
| `check_cycle_invariants()` | [cycle_invariants.py:48](../../src/core/monitoring/cycle_invariants.py#L48) | 6 项周期终态检查 |
| `AlertCenter` | [alert_center.py:81](../../src/core/monitoring/alert_center.py#L81) | 告警生命周期/去重/恢复 |
| `load_registry()` / `check_registry()` | [state_registry.py:51](../../src/core/state_registry.py#L51) / 115 | 状态文件契约校验 |
| `build_effective_config()` / `snapshot_effective_config()` | [config_effective.py:153](../../src/core/config_effective.py#L153) / 240 | 配置合并/快照 |
| `ModelConfig` | [config.py:117](../../src/core/config.py#L117) | YAML 配置类型化访问 |

## 4.6 典型调用链

### 训练

```
main.cmd_train
→ PL5DataCollectorV8.update_data
→ FeatureEngineerV9.extract_all_features(honor_contract=True)
→ _resolve_contract_feature_cols (main.py)
→ EnhancedPL5Predictor.fit
   → _fit_position_models ×5
      → StackingEnsemble.fit_position_models
      → HiddenMarkovModel.fit
      → MultivariateCopula.fit
      → BayesianStructuralTimeSeries.fit
   → MultiPositionMambaPredictor.fit
   → iTransformerPredictor.fit
→ validate_candidate_model
→ save_models
```

### 预测

```
run_final_prediction
→ 读取三次佐证/一致性
→ 数据/特征（契约锁）
→ _ensure_model_ready
→ _apply_selected_strategy_to_predictor
→ EnhancedPL5Predictor.predict
   → _align_features_to_model
   → 6 模型逐位置推理
   → _resolve_fusion_weights
   → 加权/共识融合
   → 反饥饿 / top3_gap / SWB / 人工校正
   → top_k=8
→ prediction_<period>.json
```

### 学习契约

```
task_learning_contract
→ EvidenceGuard.check_many(8 源)
→ 读取 signal/horizon/structural_break/feedback/self_evolution/OC
→ SuperLearningCoordinator.evaluate(idempotent_same_cycle=True)
→ models/super_learning_state.json
→ 下一周期 run_train 读取 load_previous_decision
```
