# 03 主要模块职责

> 状态标记：**主链** = 生产日循环直接调用；**旁路** = 只写观测/台账、不改预测数值；
> **支撑** = 被主链间接依赖；**实验** = 未接入生产；**归档** = 禁止生产导入。

## 3.1 入口层（仓库根）

| 文件 | 职责 | 状态 |
|---|---|---|
| [main.py](../../main.py) | 统一 CLI：`train/predict/analyze/schedule/status`；环境检查、有效配置快照、`schedule --once` 退出保障 | 主链 |
| [pl5_daily.py](../../pl5_daily.py) | stealth 入口：`runpy` 运行 `main.py`，命令行不含 `main.py` | 主链 |
| [pl5_launcher.py](../../pl5_launcher.py) | 幂等启动 keepalive/watchdog/pipeline；启动前清理 workflow 状态 | 主链 |
| [start_sentinel.py](../../start_sentinel.py) | 哨兵入口，转 `monitor.cycle_sentinel` | 支撑 |
| `start_*.bat` / `stop_service.bat` | Windows 启动/停止脚本 | 支撑 |
| [pl5_intelligent_system.py](../../pl5_intelligent_system.py) | 早期统一封装，研究/调试用 | 实验 |

## 3.2 `src/app` — 应用与调度层

| 文件/目录 | 职责 | 状态 |
|---|---|---|
| [auto_scheduler_v8.py](../../src/app/auto_scheduler_v8.py) | **唯一执行器**：任务映射、依赖图、运行锁、重试、26 步主链、终态裁决 | 主链 |
| [tasks/training.py](../../src/app/tasks/training.py) | 深度训练：数据、特征、HPO、学习决策、候选校验、保存 | 主链 |
| [tasks/prediction.py](../../src/app/tasks/prediction.py) | 最终预测：佐证一致性、特征准备、`EnhancedPL5Predictor.predict` | 主链 |
| [tasks/reporting.py](../../src/app/tasks/reporting.py) | 报告生成与邮件发送 | 主链 |
| [tasks/feedback.py](../../src/app/tasks/feedback.py) | 反馈学习/评估相关任务 | 主链 |
| [analyze_and_send.py](../../src/app/analyze_and_send.py) | 分析结果格式化、HTML 注入、邮件发送 | 主链 |
| [email_sender.py](../../src/app/email_sender.py) | SMTP 发送（HTML/plain） | 支撑 |
| [scheduler/helpers.py](../../src/app/scheduler/helpers.py) | 调度辅助：样本外 Top-1、任务成功判定等 | 支撑 |
| [scheduler/task_retry_mgr.py](../../src/app/scheduler/task_retry_mgr.py) | 重试管理 | 支撑 |
| [scheduler/win_task.py](../../src/app/scheduler/win_task.py) | Windows 计划任务封装 | 支撑 |

## 3.3 `src/core` — 核心引擎

### 3.3.1 根级模块

| 文件 | 职责 | 状态 |
|---|---|---|
| [config.py](../../src/core/config.py) | 目录常量、`ModelConfig`（YAML 读取/默认值/类型化 getter） | 支撑 |
| [config_effective.py](../../src/core/config_effective.py) | 合并 scheduler/model/workflow/system 配置，落盘有效配置快照 | 支撑 |
| [config_v8.py](../../src/core/config_v8.py) | V8 配置兼容层 | 支撑 |
| [constants.py](../../src/core/constants.py) | Top-K/最小部署数等常量 | 支撑 |
| [self_learning.py](../../src/core/self_learning.py) | **自学习建议引擎**：诊断、告警、重训判定、结构化建议、应用/回滚 | 主链 |
| [feedback_learning.py](../../src/core/feedback_learning.py) | 反馈分析：策略绩效、问题识别、walk-forward 边缘、改进建议 | 主链 |
| [strategy_evaluator.py](../../src/core/strategy_evaluator.py) | 策略效果评估（Top-8 口径、跨窗口） | 主链 |
| [evidence_guard.py](../../src/core/evidence_guard.py) | 证据新鲜度/周期一致性守卫，fail-closed | 主链 |
| [state_registry.py](../../src/core/state_registry.py) | 状态注册表校验 | 支撑 |
| [knowledge_graph.py](../../src/core/knowledge_graph.py) | 知识图谱（SQLite `knowledge_graph/graph.db`） | 旁路 |
| [knowledge_graph_tech_collection.py](../../src/core/knowledge_graph_tech_collection.py) | 技术收集入库 | 旁路 |

### 3.3.2 `core/data`

| 文件 | 职责 |
|---|---|
| [collector.py](../../src/core/data/collector.py) | `PL5DataCollectorV8`：网络抓取→解析→本地→备份四级回退；交叉校验；落盘/版本/备份 |
| [cross_validator.py](../../src/core/data/cross_validator.py) | 网络数据与本地权威数据逐期比对，防网络污染 |
| [validator.py](../../src/core/data/validator.py) | 数据校验（测试契约保留） |
| [archive_continuity.py](../../src/core/data/archive_continuity.py) | 预测归档连续性检查 |
| [config.py](../../src/core/data/config.py) | 数据目录/路径配置 |

### 3.3.3 `core/features`

| 文件 | 职责 |
|---|---|
| [engineer.py](../../src/core/features/engineer.py) | `FeatureEngineerV9`：21 组特征、契约锁、去相关、NaN 护栏、swb/cyclic 注入 |
| [feature_selector.py](../../src/core/features/feature_selector.py) | RFE/模型特征选择 |
| [feature_version_manager.py](../../src/core/features/feature_version_manager.py) | 特征契约快照保存/加载/一致性校验 |
| [feature_config_manager.py](../../src/core/features/feature_config_manager.py) | 特征配置管理 |
| [decorrelate.py](../../src/core/features/decorrelate.py) | 高互相关特征剪枝，掩码持久化 |
| [cyclic_features.py](../../src/core/features/cyclic_features.py) | 期号频谱/谐波特征（默认关，过门才开） |
| [auto_feature_learner.py](../../src/core/features/auto_feature_learner.py) | 候选特征发现（FDR/置换/OOS 三门，默认关） |
| [dynamic_validator.py](../../src/core/features/dynamic_validator.py) | 动态特征验证 |
| [feature_group_gate.py](../../src/core/features/feature_group_gate.py) | 特征组准入 |
| [group_ablation.py](../../src/core/features/group_ablation.py) | 特征组消融 |
| [exploration/](../../src/core/features/exploration/) | 重要性、遗传、符号特征探索（实验/旁路） |

### 3.3.4 `core/models`

| 文件 | 职责 |
|---|---|
| [enhanced_predictor.py](../../src/core/models/enhanced_predictor.py) | **主预测器**：6 模型训练/推理/融合/权重/保存加载 |
| [predictor.py](../../src/core/models/predictor.py) / [predictor_v9.py](../../src/core/models/predictor_v9.py) | 早期预测器（legacy） |
| [advanced_sequence.py](../../src/core/models/advanced_sequence.py) | HMM（GMM 发射）、多元 Copula、BSTS |
| [mamba_predictor.py](../../src/core/models/mamba_predictor.py) | 纯 numpy Selective SSM / Mamba 预测器 |
| [itransformer_predictor.py](../../src/core/models/itransformer_predictor.py) | 纯 numpy iTransformer 预测器 |
| [base_model.py](../../src/core/models/base_model.py) | 模型基类/接口 |
| [incremental_learning.py](../../src/core/models/incremental_learning.py) | 增量学习 |
| [model_version_manager.py](../../src/core/models/model_version_manager.py) | 模型版本/备份/回滚 |
| [calibration_matrix.py](../../src/core/models/calibration_matrix.py) | 校准矩阵 |
| [model_inference_calibration.py](../../src/core/models/model_inference_calibration.py) | 推理校准 |
| [conformal_set_builder.py](../../src/core/models/conformal_set_builder.py) | 共形预测集合 |
| [bayesian_uncertainty.py](../../src/core/models/bayesian_uncertainty.py) | 贝叶斯不确定性量化 |
| [mc_uncertainty.py](../../src/core/models/mc_uncertainty.py) | MC-Dropout 期级不确定性（影子） |
| [epistemic_threshold.py](../../src/core/models/epistemic_threshold.py) | 认知不确定性阈值 |
| [online_regret_weights.py](../../src/core/models/online_regret_weights.py) | 在线 regret 权重 |
| [uniform_reference.py](../../src/core/models/uniform_reference.py) | 均匀分布参照 |
| [multi_feature_fusion.py](../../src/core/models/multi_feature_fusion.py) | 多特征组合融合（实验） |
| [fast_elimination_predictor.py](../../src/core/models/fast_elimination_predictor.py) / [ensemble_elimination_predictor.py](../../src/core/models/ensemble_elimination_predictor.py) | 消除式预测器 |
| [advanced_temporal.py](../../src/core/models/advanced_temporal.py) | 其他时序模型 |

### 3.3.5 `core/adaptive`

| 文件 | 职责 |
|---|---|
| [super_learning.py](../../src/core/adaptive/super_learning.py) | **统一学习契约**：证据/信号/风险/冷却/上下文五门 |
| [engine.py](../../src/core/adaptive/engine.py) | `SelfEvolutionEngine`：漂移→学习模式→自适应 LR→策略→解释器 |
| [adaptive_lr.py](../../src/core/adaptive/adaptive_lr.py) | 反馈驱动学习率控制器 |
| [drift_detector.py](../../src/core/adaptive/drift_detector.py) / [horizon_drift.py](../../src/core/adaptive/horizon_drift.py) | 漂移检测 |
| [signal_gate.py](../../src/core/adaptive/signal_gate.py) | 逐期信号门控/选择性预测 |
| [regime_router.py](../../src/core/adaptive/regime_router.py) | 制度路由（IID/WEAK/BREAKOUT） |
| [strategy_adaptor.py](../../src/core/adaptive/strategy_adaptor.py) | 策略动态切换/组合 |
| [interpreter.py](../../src/core/adaptive/interpreter.py) | 模型解释器 |
| [orientation_head.py](../../src/core/adaptive/orientation_head.py) | 取向特征影子学习器 |
| [marginal_shadow.py](../../src/core/adaptive/marginal_shadow.py) | 边缘影子 |
| [integration.py](../../src/core/adaptive/integration.py) | `run_self_evolution()` 门面 |
| [period_calendar.py](../../src/core/adaptive/period_calendar.py) | 期号/日历/新鲜度（FRESH/HOLD/ALERT） |
| [pl5_basic_features.py](../../src/core/adaptive/pl5_basic_features.py) | 基础模式特征计算 |
| [gate_api.py](../../src/core/adaptive/gate_api.py) | 门控 API |

### 3.3.6 `core/analysis`

| 文件 | 职责 |
|---|---|
| [structural_break_monitor.py](../../src/core/analysis/structural_break_monitor.py) | 短窗结构突变监测（SWB），输出 `over/under_digits` |
| [changepoint_ledger.py](../../src/core/analysis/changepoint_ledger.py) | 变化点台账 |
| [iid_breakout_monitor.py](../../src/core/analysis/iid_breakout_monitor.py) | iid 破缺监测 |
| [direction_arbiter.py](../../src/core/analysis/direction_arbiter.py) | 方向仲裁（revert/momentum/regime） |
| [local_state_kinetics.py](../../src/core/analysis/local_state_kinetics.py) | 局部状态动力学 |
| [polarization_state.py](../../src/core/analysis/polarization_state.py) | 偏振状态 |
| [regime_exploiter.py](../../src/core/analysis/regime_exploiter.py) | 制度利用 |
| [run_length.py](../../src/core/analysis/run_length.py) | 连续长度特征 |
| [delta_pattern.py](../../src/core/analysis/delta_pattern.py) | 差分模式 |
| [window_drift.py](../../src/core/analysis/window_drift.py) | 窗口漂移 |
| [deviation_kinetics.py](../../src/core/analysis/deviation_kinetics.py) | 偏离动力学 |
| [shadow_track*.py](../../src/core/analysis/) | 影子赛道注册/适配/裁决 |
| [d2_reeval_policy.py](../../src/core/analysis/d2_reeval_policy.py) | D2 复评策略 |
| [iid_scope.py](../../src/core/analysis/iid_scope.py) / [segmentation_equivalence.py](../../src/core/analysis/segmentation_equivalence.py) | iid 范围/分段等价性 |

### 3.3.7 `core/evaluation`

| 文件 | 职责 |
|---|---|
| [evaluator.py](../../src/core/evaluation/evaluator.py) | 预测结果评估器 |
| [walkforward_evaluator.py](../../src/core/evaluation/walkforward_evaluator.py) | Walk-forward Top-K 评估、二项检验、FDR |
| [strict_scoring.py](../../src/core/evaluation/strict_scoring.py) | 严格评分纯函数：log score、Brier 分解、收缩诊断 |
| [conformal.py](../../src/core/evaluation/conformal.py) | 共形预测 |
| [coverage_guard.py](../../src/core/evaluation/coverage_guard.py) | 覆盖率守卫 |
| [optimization_gate.py](../../src/core/evaluation/optimization_gate.py) | 优化准入 |
| [weight_set_evaluator.py](../../src/core/evaluation/weight_set_evaluator.py) | 权重集合评估 |
| [monthly_scorecard.py](../../src/core/evaluation/monthly_scorecard.py) | 月度评分卡 |

### 3.3.8 `core/learning`

| 文件 | 职责 |
|---|---|
| [experience_replay.py](../../src/core/learning/experience_replay.py) | 经验回放库：训练/预测记录、merit ledger、replay |
| [counterfactual_ledger.py](../../src/core/learning/counterfactual_ledger.py) | 反事实台账：采纳组 vs 跳过组，RDD 阈值有效性 |
| [replay_gate.py](../../src/core/learning/replay_gate.py) | 回放准入 |

### 3.3.9 `core/fusion`

| 文件 | 职责 |
|---|---|
| [weight_arbiter.py](../../src/core/fusion/weight_arbiter.py) | 融合权重仲裁（7 候选→单点裁决→硬契约→台账） |
| [ledger.py](../../src/core/fusion/ledger.py) | 仲裁台账 |
| [artifact_registry.py](../../src/core/fusion/artifact_registry.py) | 产物注册 |
| [window_winners_fusion.py](../../src/core/fusion/window_winners_fusion.py) | 多窗口胜者融合（影子） |

### 3.3.10 `core/workflow`

| 文件 | 职责 |
|---|---|
| [orchestrator.py](../../src/core/workflow/orchestrator.py) | `IntelligentWorkflowOrchestrator`：任务状态、周期、依赖、续跑、终态 |
| [task_dependency_manager.py](../../src/core/workflow/task_dependency_manager.py) | 任务依赖管理 |
| [intelligent_time_scheduler.py](../../src/core/workflow/intelligent_time_scheduler.py) | 智能时间调度 |

### 3.3.11 `core/monitoring` / `core/monitor` / `core/observability`

| 目录 | 职责 |
|---|---|
| `monitoring/` | 四维 SLO 健康、告警中心、周期不变量、PSI、状态契约、模型退化、性能/过程监控 |
| `monitor/` | 熵漂移、校准漂移守卫等模型侧监测 |
| `observability/` | OC 决策核心、状态、采集器、轨迹、假设池、genome 回放、控制面 |

关键文件：

- [health_aggregator.py](../../src/core/monitoring/health_aggregator.py#L168)
- [alert_center.py](../../src/core/monitoring/alert_center.py#L81)
- [cycle_invariants.py](../../src/core/monitoring/cycle_invariants.py#L48)
- [model_degeneracy.py](../../src/core/monitoring/model_degeneracy.py)
- [state_contract.py](../../src/core/monitoring/state_contract.py)
- [oc_control.py](../../src/core/observability/oc_control.py)
- [oc_decision.py](../../src/core/observability/oc_decision.py)
- [oc_state.py](../../src/core/observability/oc_state.py)
- [oc_collectors.py](../../src/core/observability/oc_collectors.py)
- [oc_learning_writeback.py](../../src/core/observability/oc_learning_writeback.py)

### 3.3.12 `core/self_learn_guidance` / `self_learn_health` / `self_learn_loop`

| 子包 | 职责 | 状态 |
|---|---|---|
| `self_learn_guidance/` | 方向卡、准入/非劣性门、供给契约、引导桥、计算配额、过程治理 | 旁路/门控 |
| `self_learn_health/` | 自学习健康度量：桶注册、熵、校准、平稳性、merit 质量 | 旁路 |
| `self_learn_loop/` | 决策路由、审计日志、错误码、trace | 旁路 |

### 3.3.13 `core/ssl_pretrain`

自监督预训练**离线对照工具**。默认 `PL5_SSL_PRETRAIN=0`，未接入生产主链；
启用态也只产出 `.tmp/` 下的对照报告，不训练权重、不写 pkl。
详见 [__init__.py](../../src/core/ssl_pretrain/__init__.py)。

### 3.3.14 其他核心子包

| 子包 | 职责 |
|---|---|
| `core/calibration/` | 校准回环（`calibration_loop.py`） |
| `core/cache/` | 特征缓存（`feature_cache.py`）、多级缓存 |
| `core/curriculum/` | 难度/进度/测试（课程学习，实验） |
| `core/detection/` | 检测框架 |
| `core/events/` | 事件总线 |
| `core/knowledge/` | RAG 系统（实验） |
| `core/modules/` | 模块注册/加载/组合/AB（治理） |
| `core/policies/` | 策略库/选择/融合/评估/进化 |
| `core/rl/` | Bandit/PPO/DQN/经验回放（`torch` 可选，缺失回退） |
| `core/stats/` | BH-FDR 等统计原语 canonical 实现 |
| `core/training/` | 早停、超参调优、LR 调度、优化器 |
| `core/utils/` | 原子 IO、日志、并行、资源管理、安全求值、错误处理 |

## 3.4 `src/research` — 科研验证平台

| 文件 | 职责 |
|---|---|
| [experiment_runner.py](../../src/research/experiment_runner.py) | 四重门实验执行（OOS + 二项 + FDR-BH + 置换） |
| [research_ledger.py](../../src/research/research_ledger.py) | 追加式科研台账 |
| [logic_registry.py](../../src/research/logic_registry.py) | 逻辑注册表 |
| [production_logics.py](../../src/research/production_logics.py) | 生产基线逻辑注册 |
| [continuous_review.py](../../src/research/continuous_review.py) | 自动化复盘、知识库、策略挖掘 |
| [rolling_window_monitor.py](../../src/research/rolling_window_monitor.py) | 滚动窗口短期变化监测 |
| [hyperparam_validator.py](../../src/research/hyperparam_validator.py) | 超参提案 walk-forward 复核 |
| [research_to_training_bridge.py](../../src/research/research_to_training_bridge.py) | 科研→训练交接 |
| [review_to_research_bridge.py](../../src/research/review_to_research_bridge.py) | 复盘→科研交接 |
| [feature_combinator.py](../../src/research/feature_combinator.py) | 特征组合 |
| [legacy_yield_audit.py](../../src/research/legacy_yield_audit.py) | 历史产出审计 |

## 3.5 `src/agents` — 多 Agent（实验）

- `orchestrator.py`、`base_agent.py`、`data_agent.py`、`training_agent.py`、
  `evaluation_agent.py`、`research_agent.py`、`optimization_agent.py`、
  `experiment_agent.py`、`monitor.py`；
- `coordination/`：协议、投票、对齐、记忆。

未接入生产主链；生产编排由 `AutoSchedulerV8` + `IntelligentWorkflowOrchestrator` 完成。

## 3.6 `src/platforms` / `src/tools` / `src/utils`

| 目录 | 职责 | 状态 |
|---|---|---|
| [platforms/artifact_bus.py](../../src/platforms/artifact_bus.py) | 四平台产物总线（复盘→科研→训练→预测→反馈） | 支撑 |
| [tools/](../../src/tools/) | API 层、核心工具、应用工具、基础设施、异步支持、方向卡 RDD join | 工具/实验 |
| [utils/process_guardian.py](../../src/utils/process_guardian.py) | 进程守护 | 支撑 |
| [utils/pl5_process_identity.py](../../src/utils/pl5_process_identity.py) | 进程身份 | 支撑 |
| [utils/pl5_process_manager.py](../../src/utils/pl5_process_manager.py) | 进程管理 | 支撑 |

## 3.7 `monitor/` — 进程守护

| 文件 | 职责 |
|---|---|
| [pl5_guard.py](../../monitor/pl5_guard.py) | 自愈看门狗：管线/keepalive 不在则重拉；重启配额；依赖指纹自重载 |
| [cycle_sentinel.py](../../monitor/cycle_sentinel.py) | 日循环哨兵 |
| [pl5_keepalive.py](../../monitor/pl5_keepalive.py) / [prevent_sleep.py](../../monitor/prevent_sleep.py) | 防休眠/保活 |
| [stop_stale_cycle.py](../../monitor/stop_stale_cycle.py) | 超时停滞清理 |
| [pl5_proc_utils.py](../../monitor/pl5_proc_utils.py) | 进程识别/安全环境/周期判定（单一真源） |
| [system_monitor.py](../../monitor/system_monitor.py) / [system_checker.py](../../monitor/system_checker.py) | 系统监控/检查 |
| [agent_monitor.py](../../monitor/agent_monitor.py) | Agent 监控 |
| [performance_monitor.py](../../monitor/performance_monitor.py) / [perfect_monitor.py](../../monitor/perfect_monitor.py) | 性能/完美监控（遗留） |
| [alert_system.py](../../monitor/alert_system.py) | 遗留告警（统一告警中心在 `core/monitoring`） |

## 3.8 `scripts/` / `cpp_core/` / `frontend/` / `tests/`

| 目录 | 内容 |
|---|---|
| `scripts/`（231 个） | `deploy/` 部署、`audit/` 审计、研究/诊断/维护/校验脚本；含 `create_scheduled_tasks.ps1`、`build_observability_center.py`、`archive_zero_fanin.py`、`check_evolution_discipline.py` 等 |
| `cpp_core/` | `feature_calculator.cpp/h`、pybind11 `bindings.cpp`、`pl5_core.py`、`setup.py`（可选加速） |
| `frontend/` | `dashboard.html`、`login.html` |
| `tests/`（247 个） | unit/integration/e2e/performance；`pytest.ini` 定义标记 |
| `workflows/` | 编排器持久化 JSON |
| `knowledge_graph/` | `graph.db` |

## 3.9 模块状态总览

| 状态 | 典型模块 |
|---|---|
| 生产主链 | `app.auto_scheduler_v8`、`app.tasks.*`、`core.data.collector`、`core.features.engineer`、`core.models.enhanced_predictor`、`core.self_learning`、`core.adaptive.super_learning`、`core.evaluation.*`、`core.workflow.orchestrator` |
| 生产旁路/门控 | `core.adaptive.signal_gate`、`core.analysis.structural_break_monitor`、`core.learning.experience_replay`、`core.learning.counterfactual_ledger`、`core.observability.*`、`core.self_learn_guidance/*`、`core.self_learn_health/*` |
| 支撑/治理 | `core.config*`、`core.state_registry`、`core.monitoring.*`、`core.fusion.*`、`core.utils.*` |
| 实验 | `src/agents`、`src/tools` 部分、`core.rl`、`core.curriculum`、`core.models.multi_feature_fusion` |
| 归档 | `src/ai/*`、`_archive/*` |
