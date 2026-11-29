# 05 依赖关系

## 5.1 外部运行时依赖

来源：[requirements.txt](../../requirements.txt)。锁文件见 `requirements-lock.txt`，
可选/重型依赖见 `requirements-optional.txt`。

| 包 | 版本 | 用途 |
|---|---|---|
| numpy | 2.4.4 | 数值计算；深度模型手写实现 |
| pandas | 2.3.3 | 数据/特征矩阵 |
| scipy | 1.17.1 | 统计分布、优化 |
| scikit-learn | 1.8.0 | 树模型、Logistic、GMM、缩放、RFE |
| joblib | 1.5.3 | 并行/模型序列化 |
| lightgbm | 4.6.0 | Stacking 基学习器 |
| hmmlearn | 0.3.3 | HMM 生态依赖（本项目另有自实现 HMM） |
| schedule | 1.2.2 | 定时调度 |
| psutil | 7.2.2 | 进程/内存监控 |
| fastapi | 0.136.1 | `src/ai/api.py`、`src/tools/api_layer.py` |
| uvicorn | 0.45.0 | ASGI 服务 |
| requests | 2.33.1 | 网络抓取 |
| python-dotenv | 1.2.2 | 环境变量 |

### 重要约束

- **numpy 2.4.4 与 TensorFlow 不兼容**；`requirements.txt` 明确禁止在生产环境安装
  TF/torch，否则可能破坏 LightGBM/sklearn 运行环境。
- `torch`、`xgboost`、`openai`、`llama-cpp-python`、`beautifulsoup4`、`lxml`
  在 `requirements-optional.txt` 中全部**注释掉**，代码通过受保护导入降级。
- 因此当前生产中的 Mamba/iTransformer 是纯 numpy 实现，不是 PyTorch 模型。

## 5.2 内部依赖分层

```
main.py
├─ src.core.config / config_effective
├─ src.core.data.collector
├─ src.core.features.engineer
├─ src.core.models.enhanced_predictor
├─ src.app.auto_scheduler_v8
└─ src.app.analyze_and_send

src.app.auto_scheduler_v8
├─ src.app.tasks.{training,prediction,reporting,feedback}
├─ src.app.scheduler.{helpers,task_retry_mgr}
├─ src.core.workflow.orchestrator
├─ src.core.adaptive.{super_learning,signal_gate,horizon_drift,integration}
├─ src.core.analysis.{structural_break_monitor,changepoint_ledger,...}
├─ src.core.learning.{experience_replay,counterfactual_ledger}
├─ src.core.fusion.{weight_arbiter,ledger,window_winners_fusion}
├─ src.core.monitoring.{alert_center,health_aggregator,cycle_invariants}
├─ src.core.observability.*
├─ src.core.self_learn_guidance.*
└─ src.research.*

src.core.models.enhanced_predictor
├─ src.core.models.{advanced_sequence,mamba_predictor,itransformer_predictor,
│                    bayesian_uncertainty,calibration_matrix,conformal_set_builder,
│                    online_regret_weights,model_version_manager}
├─ src.core.fusion.{weight_arbiter,ledger}
├─ src.core.adaptive.{adaptive_lr,regime_router}
├─ src.core.ssl_pretrain.bridge
└─ src.core.utils.*
```

### 依赖方向约束

- `app` → `core` 单向；`core` 不导入 `app`（`task_train` 等薄壳通过调度器调用 `app.tasks`）。
- `core.models` 可依赖 `core.features`/`core.adaptive`/`core.fusion`；反向依赖需避免。
- `monitor/` 只依赖标准库 + `src.core.utils.logger`/`psutil`，不依赖业务模型。
- `scripts/` 可依赖所有层，但**不得被生产代码导入**。
- `src/ai/` 是归档层，生产代码零引用；新代码禁止导入。

### 运行时动态加载

代码大量使用**函数内延迟导入**（lazy import）来：
1. 打破循环依赖；
2. 让可选依赖缺失时降级；
3. 保证 `PL5_SSL_PRETRAIN=0` 等关闭路径零副作用。

典型位置：`EnhancedPL5Predictor.predict` 内导入 `ssl_pretrain.bridge`；
`AutoSchedulerV8` 各 `task_*` 内导入模型/分析模块。

## 5.3 关键数据与状态产物

完整契约见 [config/state_registry.yaml](../../config/state_registry.yaml)。下表是主链最关键的 20 余项。

| 产物 | 生产者 | 主要消费者 | 频率 | 模式 |
|---|---|---|---|---|
| `data/processed/pl5_processed.csv` | `PL5DataCollectorV8.update_data` | `FeatureEngineerV9` | 每日 | production_input |
| `models/data_version.json` | `DataVersionManager` | 调度/学习契约 | 每日 | production_state |
| `models/feature_versions/latest.json` | `FeatureVersionManager.save_feature_version` | 特征工程/训练/预测 | 训练时 | production_input |
| `models/feature_config_v9.json` | `FeatureConfig` | 特征工程 | 变更时 | production_input |
| `models/enhanced_predictor_v10.pkl` | `EnhancedPL5Predictor.save_models` | 预测/验证 | 训练时 | production_input |
| `models/model_version_log.json` | `ModelVersionManager` | 回滚/审计 | 训练时 | production_state |
| `logs/prediction_archive.json` | `task_reconcile_archive` | 评估/复盘/经验回放 | 每日 | production_input |
| `models/evaluation_feedback.json` | `task_evaluate` | 训练/学习契约 | 每日 | production_input |
| `models/learning_history.json` | `SelfLearningSystem.record_*` | 学习契约/建议 | 每日 | production_input |
| `models/suggestion_history.json` | `SelfLearningSystem` | 建议应用/回滚 | 每日 | production_state |
| `models/super_learning_state.json` | `SuperLearningCoordinator` | 下一周期训练 | 每周期 1 条 | production_input |
| `models/signal_gate_state.json` | `signal_gate.run_signal_gate_sweep` | 预测/学习契约/OC | 每日 | production_input |
| `models/horizon_drift_state.json` | `horizon_drift` | signal gate/OC | 每日 | observation |
| `models/structural_break_state.json` | `StructuralBreakMonitor` | 预测/训练/学习契约 | 每日 | production_input |
| `models/iid_breakout_state.json` | `iid_breakout_monitor` | signal gate | 每日 | observation |
| `models/changepoint_events.json` | `changepoint_ledger` | 分析/建议 | 每日 | observation |
| `models/self_evolution_log.json` | `SelfEvolutionEngine` | 学习契约/报告 | 每日 | production_input |
| `models/adaptive_lr_state.json` | `AdaptiveLRController` | 学习契约/训练 | 每日 | observation |
| `logs/regret_weights.json` | `online_regret_weights` | `EnhancedPL5Predictor` | 每日 | production_input |
| `logs/regime_state.json` | `regime_router` | `EnhancedPL5Predictor` | 每日 | production_input |
| `logs/applied_strategy_weights.json` | `SelfLearningSystem.apply_suggestion` | `EnhancedPL5Predictor` | 变更时 | production_input |
| `logs/experience_replay_policy.json` | `sync_experience_replay_policy` | `EnhancedPL5Predictor` | 每日 | production_input |
| `logs/experience_replay/*.jsonl` | `record_*` | merit/replay/反事实 | 每日 | production_state |
| `logs/fusion_weight_arbitration_<cycle>.jsonl` | `FusionWeightArbiter` | 审计/OC | 每日 | production_state |
| `models/observability_center_state.json` | `observability_center_sweep` | OC/健康 | 每日 | observation |
| `models/observability_center_decisions.json` | `oc_decision_sweep` | 学习契约 | 每日 | observation |
| `models/system_health.json` | `health_aggregator` | 运维/不变量 | 每日 | observation |
| `logs/cycle_invariants.json` | `cycle_invariants` | 运维/终态 | 每日 | observation |
| `models/alert_state.json` / `logs/alerts.json` | `AlertCenter` | 运维 | 实时 | production_state |
| `logs/scheduler_v8_status.json` | `AutoSchedulerV8` | guard/sentinel | 每日 | production_state |
| `logs/workflow_state.pkl` | `IntelligentWorkflowOrchestrator` | 续跑/终态 | 每日 | production_state |
| `logs/effective_config.json` | `config_effective` | 审计/排障 | 启动时 | observation |

> 状态文件的新鲜度阈值、原子性、owner/reader 均以 `state_registry.yaml` 为准；
> 新增状态文件必须登记，否则巡检视为未注册。

## 5.4 配置依赖

| 配置 | 主要消费者 | 关键键 |
|---|---|---|
| `config/model_config.yaml` | `ModelConfig`、`EnhancedPL5Predictor`、`SelfLearningSystem`、`AdaptiveLRController` | `stacking/hmm/copula/bsts`、`self_learning`、`rl_optimizer`、`signal_gate`、`horizon_drift`、`meta_selection` |
| `config/scheduler_config_v8.json` | `AutoSchedulerV8` | 时间表、`feature_experiments`、`prediction_enhancements`、`signal_gate`、`horizon_drift`、`learning_contract`、`observability_center`、`oc_decision`、`direction_admission_shadow` |
| `config/workflow_config.json` | `IntelligentWorkflowOrchestrator` | `retry`、`callback_chain_enabled`、`state` |
| `config/fusion_arbitration.json` | `FusionWeightArbiter` | `enabled/mode/bounds/ledger` |
| `config/state_registry.yaml` | `state_registry.check_registry` | 状态契约 |
| `config/stats_policy.yaml` | 统计原语检查 | canonical 实现 vs allowlist |
| `config/module_policy.yaml` | 模块归档检查 | 归档清单 |
| `config/shadow_gate_config.json` | 影子门控 | 影子赛道开关 |
| `config/alert_rules.json` | 告警规则 | 阈值/级别 |

### 配置优先级与单源

1. 启动时 `build_effective_config()` 读取四份配置；
2. 校验冲突（同一语义键多处定义且值不同）；
3. 落盘 `logs/effective_config.json`（含 hash）；
4. 生产消费者应优先读 effective config；历史代码仍直接读原文件，故修改时必须确认
   「哪个文件是该键的唯一真源」。

已知冲突点：

- `signal_gate` 同时出现在 `model_config.yaml` 与 `scheduler_config_v8.json`，
  生产消费者只读后者；前者已注明。
- `23:01`（README/guard）与 `create_scheduled_tasks.ps1` 的 `23:16` 不一致。

## 5.5 数据流依赖图（简化）

```
开奖数据
  └─ collector
       ├─ data/processed/pl5_processed.csv
       ├─ models/data_version.json
       └─ data/backups/*
            └─ feature_version_manager
                 └─ models/feature_versions/latest.json
                      └─ engineer (契约锁)
                           └─ enhanced_predictor.fit
                                ├─ models/enhanced_predictor_v10.pkl
                                └─ models/model_version_log.json
                                     └─ predict
                                          ├─ results/prediction_<period>.json
                                          └─ prediction_archive
                                               └─ evaluate/reconcile
                                                    ├─ evaluation_feedback.json
                                                    ├─ learning_history.json
                                                    └─ experience_replay/*
                                                         └─ super_learning
                                                              └─ super_learning_state.json
                                                                   └─ 下一周期 training
```

## 5.6 依赖风险

| 风险 | 说明 | 建议 |
|---|---|---|
| 巨型模块 | 4 个文件 >150KB，内部函数数百 | 按职责拆包，先加接口/测试再搬代码 |
| 延迟导入过多 | 循环依赖与可选依赖靠函数内 import 规避 | 用 `Protocol`/门面收敛，减少隐式时序 |
| 双配置源 | signal_gate、时间锚点 | 启动冲突校验 + 文档统一 |
| pkl 兼容 | sklearn/numpy 版本升级会使旧 pkl 失效 | 固定版本、模型元数据、加载失败可回滚 |
| Windows 绑定 | 计划任务、`CREATE_NO_WINDOW`、进程扫描规避 | 抽象进程/调度接口，便于迁移 |
| 无 torch/TF | 深度模型为手写 numpy | 若升级深度模型，使用隔离 venv |
| `src/ai`/`src/tools` 历史代码 | 误导入/误运行风险 | 保持归档标记，CI 加导入白名单 |
| 单实例 | 无并发/容灾 | 保持锁与守护；如需扩展，先拆分有状态服务 |
