# PL5 排列五智能预测系统 — Code Wiki

> **2026-11-13 更新提示**：本文件为 2026-10-30 版整合文档，部分数字/口径已落后。
> 最新代码级 Wiki 见 [code_wiki/README.md](code_wiki/README.md)（含架构、模块、关键类、
> 依赖、运行方式、智能学习模型深潜与升级方案）。
>
> 本仓库是一个面向“中国体育彩票 · 排列五（PL5）”的**智能预测与自学习系统**。
> 它综合了多模型集成预测、特征工程、自学习/反馈闭环、智能调度、多 Agent 协作、研究验证平台与进程守护体系，并提供了 REST API 与前端页面。
>
> 本文档面向开发者，系统化梳理整体架构、模块职责、关键类与函数、依赖关系与运行方式。
> 代码中的路径约定：未特别说明时均以 **项目根目录 `f:\PL5`** 为基准。

---

## 目录

1. [项目概览](#1-项目概览)
2. [整体架构](#2-整体架构)
3. [主要模块职责](#3-主要模块职责)
4. [关键类与函数说明](#4-关键类与函数说明)
5. [依赖关系](#5-依赖关系)
6. [项目运行方式](#6-项目运行方式)
7. [配置体系](#7-配置体系)
8. [测试与质量门禁](#8-测试与质量门禁)
9. [附录：特征工程矩阵与核心流程](#9-附录特征工程矩阵与核心流程)

---

## 1. 项目概览

### 1.1 定位与核心能力

PL5 系统围绕“下一期开奖的 5 个位置（万/千/百/十/个）各自 Top-k 推荐号码”构建，核心闭环如下：

- **数据采集** → **特征工程（21 组）** → **多模型融合预测（Top-8）** → **自学习/反馈闭环** → **智能调度与邮件报告**。
- 强调**特征契约模式**：训练期保存特征列，预测期严格对齐，杜绝特征漂移与数据泄漏。
- 具备**自演进**能力：结构突变监测、漂移检测、策略自适应、超级学习协调器（SuperLearningCoordinator）能自动触发增量/全量重训。
- 提供**研究平台**：四重门裁定（FDR-BH + 置换零分布检验）验证新特征/策略是否真正有效，再由研究到生产的桥接落地。
- 提供 **AI 服务层 / 多 Agent 协作 / REST API / 前端看板**。

### 1.2 技术栈

| 分类 | 选型 |
|------|------|
| 语言 | Python 3.10–3.12（`pyproject.toml` / `pytest.ini` / `python_requires`） |
| 数据/计算 | numpy、pandas、scipy、scikit-learn、joblib |
| 模型 | LightGBM（Stacking 基学习器）、hmmlearn（HMM）、Copula、BSTS（贝叶斯结构时间序列）、EVM、贝叶斯不确定性、共形预测 |
| AI 服务 | fastapi、uvicorn |
| 调度/监控 | schedule、psutil |
| 工具 | requests、python-dotenv |
| C++ 加速 | `cpp_core`（可选，pybind11 绑定 / setup.py 构建） |
| 测试 | pytest、bandit、lint 脚本 |

> 精确全量依赖见 `requirements-lock.txt`（pip freeze）；重型/可选见 `requirements-optional.txt`；开发/质量工具见 `requirements-dev.txt`。

---

## 2. 整体架构

### 2.1 分层架构

系统采用**分层 + 领域模块**设计，共分六大层次：

```
┌───────────────────────────────────────────────────────────────┐
│  入口/启动层   main.py · pl5_launcher · pl5_daily · start_*.bat │
├───────────────────────────────────────────────────────────────┤
│  应用/调度层   src/app/auto_scheduler_v8【唯一执行器】          │
│                · analyze_and_send · 邮件发送                   │
├───────────────────────────────────────────────────────────────┤
│  核心引擎层   src/core/  data·features·models·adaptive·       │
│                self_learning·learning·analysis·training·rl·   │
│                workflow·knowledge·fusion·policies·            │
│                monitoring·evidence_guard·config_effective·    │
│                stats                                          │
├───────────────────────────────────────────────────────────────┤
│  智能体层     src/agents/  编排器·数据/训练/评估/研究/优化      │
│                （实验态，未接入生产主链）                       │
├───────────────────────────────────────────────────────────────┤
│  AI 服务层    src/ai/  （已归档，实验态遗留，零生产引用）       │
├───────────────────────────────────────────────────────────────┤
│  平台/研究层  src/platforms/artifact_bus · src/research/*      │
│                src/tools/ · src/utils/                        │
└───────────────────────────────────────────────────────────────┘
        │ 进程守护：monitor/（cycle_sentinel·pl5_guard·keepalive）
        │ C++ 加速：cpp_core/
        │ 测试：tests/ · 脚本：scripts/ · 前端：frontend/
```

### 2.2 核心业务流水线（预测闭环）

```
PL5DataCollector.update_data()
   │  得到历史开奖 df（期号 + wan/qian/bai/shi/ge 五位置）
   ▼
FeatureEngineer.extract_all_features(df, select_top=None)
   │  生成 21 组特征 + 末端后处理（cyclic/swb），经 decorrelate → RFE 选择
   │  特征契约锁（honor_contract）保证与训练特征集对齐
   ▼
EnhancedPL5Predictor  (V10.x)
   │  fit/save_models/load_models/predict
   │  内含 Stacking·HMM·BSTS·Copula·EVM·Mamba·iTransformer·共形
   ▼
predict(latest_features, recent_data, top_k=8)
   │  逐位输出 Top-8 号池（含 Top3、各模型权重、排除项）
   ▼
自学习闭环
   │  FeedbackLearning / SieForzentral SelfLearning / 结构突变 / 信号门控
   │  SuperLearningCoordinator → 触发 incremental/full retrain
   ▼
AutoSchedulerV8.run_full_pipeline()【唯一执行器】
   │  22:45 PL5_PreCycleAuditGate 审计门 → GATE_PASS 后由 guard/keepalive 拉起 pl5_daily → schedule --once
   │  （23:20 PL5_DailyCycle 仅作幂等兜底，走 scripts/ensure_cycle_launch.py → guard._maybe_restart）
   │  按任务依赖图顺序执行（生产 30 步；上游失败/超时 → 下游 BLOCKED）
   │  第 0 步 math_theory（23:00 起 1–2h，数学假设/证明/实验/证据链；降级不阻断）
   │  data → 训练 → 验证 → 预测 → 报告邮件
   │  → 影子扫描（signal/horizon/admission/oc）
   │  → task_learning_contract（每周期单点，幂等）
   │  → observability_center_sweep（OC + system_health SLO + cycle_invariants）
```

### 2.3 目录结构总览

```
f:\PL5
├─ main.py                 # 统一入口 (train/predict/analyze/schedule/status)
├─ pl5_launcher.py         # 日循环守护启动器
├─ pl5_daily.py            # stealth 触发 schedule --once
├─ pl5_intelligent_system.py
├─ start_sentinel.py / start_*.bat / stop_service.bat
├─ config/                 # model_config.yaml · scheduler_config_v8.json ·
│                          # alert_rules.json · workflow_config.json 等
├─ src/
│  ├─ core/                # 核心引擎（预测/特征/学习/调度基础）
│  ├─ app/                 # 调度与邮件应用层
│  ├─ agents/              # 多 Agent 编排层
│  ├─ ai/                  # AI 服务与工具层
│  ├─ research/            # 研究验证平台
│  ├─ platforms/           # 平台产物总线
│  ├─ tools/               # 工具层
│  └─ utils/               # 进程管理
├─ monitor/                # 进程守护监控层
├─ cpp_core/               # C++ 加速模块（可选）
├─ scripts/                # 部署/诊断/维护/研究脚本
├─ frontend/               # dashboard.html · login.html
├─ tests/                  # unit/integration/e2e/performance
├─ workflows/              # 编排器持久化 json
├─ docs/                   # 架构/审计/部署/性能/测试文档
├─ knowledge_graph/        # 知识图谱 (graph.db)
└─ requirements*.txt / pyproject.toml / Dockerfile / docker-compose.yml
```

---

## 3. 主要模块职责

### 3.1 入口层（根目录）

| 文件 | 职责 |
|------|------|
| `main.py` | **统一 CLI 入口**：`train` / `predict` / `analyze` / `schedule [--once]` / `status`；环境自检，并负责 `schedule --once` 的进程退出保障（释放 run lock 与 loky 资源后 `os._exit`）。 |
| `pl5_launcher.py` | 启动 keep-alive、watchdog，并在未运行时以子进程方式拉起 `pl5_daily.py schedule --once`，负责日循环防重复启动。 |
| `pl5_daily.py` | stealth 日循环脚本，用 `runpy` 运行 `main.py`，规避进程名被外部扫描器识别。 |
| `pl5_intelligent_system.py` | 智能系统统一入口（较早期的封装，供研究与调试）。 |
| `start_sentinel.py` / `start_*.bat` | Windows 一键启动守护与前/后台进程脚本；`start_sentinel.py` 入口转 `monitor.cycle_sentinel`。 |

### 3.2 `src/core` — 核心引擎

| 子模块 | 职责 |
|--------|------|
| `data/` | 数据采集（`collector.PL5DataCollector`）、数据校验（`validator`，测试契约保留）、数据配置。 |
| `features/` | 特征工程流水线：21 组特征计算、去相关剪枝（`decorrelate`）、特征选择（RFE / `feature_selector`）、特征契约对齐（`feature_version_manager`）、特征配置管理（`feature_config_manager` / `feature_config_v9.json`）、自学习特征（`auto_feature_learner`）、循环/谐波特征（`cyclic_features`）。 |
| `models/` | **预测模型族**：主预测器（`predictor`/`predictor_v9`）、增强预测器（`enhanced_predictor`，核心入口）、消除/集成预测器、增量学习、版本管理、共形预测集合、校准（`calibration_matrix`/`model_inference_calibration`）、不确定性（`bayesian_uncertainty`/`mc_uncertainty`/`epistemic_threshold`）、贝叶斯融合、Mamba/iTransformer、在线懊悔权重、均匀参照（`uniform_reference`）。 |
| `adaptive/` | 自适应机制：自适应学习率、漂移检测（`drift_detector`/`horizon_drift`）、信号门控（`signal_gate`）、制度路由（`regime_router`）、策略自适应、**超级学习**（`super_learning`）、边缘影子（`marginal_shadow`）。 |
| `learning/` | 反事实台账（`counterfactual_ledger`）、经验回放（`experience_replay`）。 |
| `analysis/` | 结构突变监测（`structural_break_monitor`）、iid 破缺监测、方向仲裁（`direction_arbiter`）。 |
| `self_learning.py` | 顶层自学习系统（评估记录、Top-8 命中率、建议生成）。 |
| `feedback_learning.py` | 反馈学习闭环（基于命中反馈调整）。 |
| `strategy_evaluator.py` | 策略效果评估（Top-8 口径）。 |
| `training/` | 训练基础设施：早停、超参调优、LR 调度、优化器。 |
| `rl/` | 强化学习组件：Bandit、PPO、DQN、经验回放、贝叶斯推理。 |
| `workflow/` | 智能工作流编排器（`orchestrator`，active_tasks/依赖门控/finalize_cycle）、任务依赖管理、智能时间调度器。 |
| `knowledge/` | RAG 知识系统。 |
| `fusion/` | 窗口胜者融合（`window_winners_fusion`）。 |
| `policies/` | 策略演化/选择/融合/评估库。 |
| `monitoring/` | **统一监控**：告警中心（`alert_center`，生命周期/去重）、健康聚合器（`health_aggregator`，四维 SLO）、周期终态验真（`cycle_invariants`）、性能/过程监控、PSI、状态契约、模型退化检测。 |
| `evidence_guard.py` | 证据新鲜度/周期一致性守卫（学习契约 fail-closed）。 |
| `config_effective.py` | 配置单源合并（scheduler/model/workflow/system → `logs/effective_config.json`）。 |
| `stats/` | 统计原语 canonical 实现（BH-FDR 等，全仓单份）。 |
| `utils/` | 原子 IO、日志、并行（Windows 降级）、资源管理、安全求值、sklearn 兼容、错误处理（`error_handler`）。 |
| `config.py` / `config_v8.py` | 目录定义（`ROOT_DIR/DATA_DIR/MODELS_DIR/LOGS_DIR/...`），`ModelConfig` 统一配置管理器。 |
| `constants.py` | Top-8 口径阈值等常量。 |

### 3.3 `src/app` — 应用/调度层

| 文件 | 职责 |
|------|------|
| `auto_scheduler_v8.py` | **核心调度器** `AutoSchedulerV8`：构建 `task_map` 任务链与 26 项依赖图、`run_full_pipeline` **唯一执行器**（依赖门控 + `finalize_cycle` 终态裁决 + BLOCKED 告警）、单任务执行、定时调度、重试/GC/状态记录；影子扫描与学习契约/OC 固定在 `send_report` 之后。 |
| `analyze_and_send.py` | 推理研究分析并发送邮件；读取日循环佐证链结果；邮件去重/熔断（`email_send_lock.json`）。 |
| `email_sender.py` | SMTP 邮件发送器（HTML/plain）。 |

> 2026-10-25 起 `intelligent_scheduler_integration.py` 已归档（`_archive/`，见 `config/module_policy.yaml`）；
> 回调链执行路径默认关闭（`config/workflow_config.json`），由主循环统一执行。

### 3.4 `src/agents` — 智能体层

| 文件 | 职责 |
|------|------|
| `orchestrator.py` | 多 Agent 编排器：调度 data/training/evaluation/research/optimization 智能体，按阶段执行完整研发流水线（实验态，未接入生产主链）。 |
| `base_agent.py` | 统一任务/结果契约（`AgentTask` / `AgentResult`）与执行骨架。 |
| `data_agent.py` / `training_agent.py` / `evaluation_agent.py` / `research_agent.py` / `optimization_agent.py` / `experiment_agent.py` | 各领域智能体。 |
| `coordination/` | 协作协议（`protocol`）、消息队列、集体投票（`voting`）、共享记忆（`memory`）、对齐（`alignment`）。 |

### 3.5 `src/ai` — AI 服务层【已归档声明：寄生框架层，实验态】

> ⚠️ 经审计对生产代码（`src/app`、`src/core`、`src/tools`、`src/agents`、`src/research`）**零引用**。
> **禁止从生产代码导入**；`python -m src.ai.api` 不应在生产环境运行。以下保留作归档参考。

| 子模块 | 职责 |
|--------|------|
| `api.py` | **REST API 入口**（FastAPI）：认证、工具执行、Agent 创建/运行、工作流、安全扫描、性能接口、健康检查。 |
| `agents/` | AI Agent 编排器：注册/创建/调度多个 AI Agent，任务选择与执行。 |
| `models/` | 模型管理：本地/OpenAI/HF 后端，`model_manager` 统一管理。 |
| `tools/` | 工具注册（`registry`）、内置工具、PL5 工具适配器（`pl5.py` / `pl5_tool.py`）、计算/代码/搜索工具、`pl5.py` 批注册。 |
| `memory/` | 短/长/向量记忆、会话与执行记忆。 |
| 其余 | 异常处理、模型保护、监控、安全、用户、系统健康、性能、异步支持。 |

### 3.6 `src/research` — 研究平台

| 文件 | 职责 |
|------|------|
| `experiment_runner.py` | 科研滚动样本外验证 + **四重门裁定**（滚动窗 → OOS 命中 → 置换零分布检验 → FDR-BH/置换整合 → `edge_detected` / verdict）。 |
| `research_ledger.py` | 研究台账。 |
| `continuous_review.py` / `review_to_research_bridge.py` | 复盘结果 → 研究过渡链路。 |
| `research_to_training_bridge.py` | 研究成果 → 训练落地桥接。 |
| `feature_combinator.py` / `hyperparam_validator.py` | 特征组合与超参验证。 |
| `production_logics.py` / `logic_registry.py` | 生产逻辑注册与追溯。 |
| `rolling_window_monitor.py` | 滚动窗口监测。 |
| `legacy_yield_audit.py` | 旧口径收益审计。 |

### 3.7 `src/platforms` / `src/tools` / `src/utils`

- `platforms/artifact_bus.py`：**平台产物总线**，定义复盘/科研/训练/预测/知识图谱间的产物契约与流转路径（单一真相源）。
- `tools/`：工具层 —— `core_tools.py`（核心工具）、`api_layer.py`、`application_tools.py`、`infrastructure.py`、`orchestrator.py`、`base.py`、`async_support.py`。
- `utils/`：进程身份（`pl5_process_identity`）、进程管理（`pl5_process_manager`）、进程守护（`process_guardian`）。

### 3.8 `monitor` — 进程守护监控层

| 文件 | 职责 |
|------|------|
| `cycle_sentinel.py`（`start_sentinel.py` 入口）/ `stop_stale_cycle.py` | 日循环哨兵与超时停滞清理。 |
| `pl5_guard.py` / `pl5_keepalive.py` / `pl5_proc_utils.py` | 保活、重启配额、进程工具。 |
| `system_monitor.py` / `system_checker.py` / `agent_monitor.py` | 系统级监控与检查。 |
| `performance_monitor.py` / `perfect_monitor.py` / `prevent_sleep.py` | 性能/完美监控、防休眠。 |
| `alert_system.py`（遗留） | 旧告警脚本，生产告警统一走 `src/core/monitoring/alert_center.py`。 |

### 3.9 `cpp_core` — C++ 加速模块（可选）

`bindings.cpp` + `feature_calculator.{cpp,h}` + `pl5_core.py`，经 `setup.py`/`build_cpp.bat` 编译，加速特征计算。无编译产物时可纯 Python 兜底。

### 3.10 `scripts` — 工具/部署/实验脚本

- `deploy/`：环境检查、依赖安装、配置初始化、进程 watchdog、回滚、Windows 服务、密钥管理。
- `lint/`：`check_no_new_broad_except.py`（代码质量门禁）。
- `utility/`：备份/恢复/清理日志、重训脚本 `retrain_model_v11.py`、冒烟测试、训练+邮件。
- 大量 `_verify_*` / `_smoke_*` / `_test_*` / 诊断脚本（特征契约、结构突变、跨期状态、研究平台等验证）。

### 3.11 `frontend` / `knowledge_graph` / `workflows`

- `frontend/dashboard.html`、`login.html`：AI 服务可视化看板。
- `knowledge_graph/`：知识图谱存储（`graph.db`）与检查脚本。
- `workflows/*.json`：编排器持久化的工作流状态。

---

## 4. 关键类与函数说明

### 4.1 数据层

- `PL5DataCollector`（`src/core/data/collector.py`）：`update_data()` 拉取远程（`lecai`）或本地（`pl5_history.txt`）数据，解析为标准 DataFrame（`period`, `full_number`, `wan/qian/bai/shi/ge`），内置重试与校验。
- `DataValidator`（`src/core/data/validator.py`）：`validate()` 按 `BASIC/STANDARD/STRICT/COMPLETE` 级别做结构/逐行/数据集级/时序连续性校验，返回 `ValidationResult`。

### 4.2 特征工程

- `FeatureEngineer.extract_all_features(df, select_top=None)`（`src/core/features/engineer.py`）：**主流水线**。
  1. 初始化缓存、读取 `feature_config_v9.json` 启用集合、补 `full_number`；
  2. 依序计算 21 个特征组（并行/串行可控）；先执行 `apply_decorrelate` 去相关剪枝（改善稳定性）；
  3. 无效特征 mask 剔除 → 自适应特征选择 → **契约锁 `honor_contract`**（在 RFE 前锁定特征集，防止漂移）；
  4. 标准化/漂移检测 → 末端追加 cyclic / swb 特征（不被剪枝、不被选择）。
- `FeatureSelector`（`feature_selector.py`）：多方法重要性 → 投票 → 去相关 → 最优特征数，输出特征子集。
- `Decorrelate.apply_decorrelate`（`decorrelate.py`）：基于相关系数阈值移除冗余列，保护契约列，输出剪枝报告与条件数变化。
- `FeatureVersionManager`（`feature_version_manager.py`）：对当前特征集与保存版本做哈希比对，识别新增/缺失特征。
- `FeatureConfigManager`（`feature_config_manager.py` / `feature_config_v9.json`）：`DEFAULT_CONFIG` 定义 21 组默认开关与参数，`get_enabled_features()` 读取启用集合，支持 `update_config()` 覆盖。

> 21 个特征组及默认开关，见[附录 9.2](#92-特征组与算法明细21组)。

### 4.3 预测模型族（`src/core/models`）

| 类/文件 | 职责 |
|---------|------|
| `predictor.py` PL5Predictor (V8.0) / `predictor_v9.py` | 整合 StackingEnsemble、HMM、BSTS、EVM、Copula；`predict()` 对每个位置输出 Top-8 并按权重融合概率。 |
| `enhanced_predictor.py` EnhancedPL5Predictor (V10.x) | **模型与自学习核心入口**：在基础之上引入 RL 自适应权重、贝叶斯不确定性、Thompson Sampling、增量学习、自适应学习率、共形集合、短窗突变混合等。`fit` / `save_models` / `load_models` / `predict(..., top_k=8)`。 |
| `ensemble_elimination_predictor.py` / `fast_elimination_predictor.py` | 排除法预测族：用排除规则缩小号码池后再预测（`enhanced/pl5_elimination`、`hybrid_strategy` 变体已于 2026-10-25 归档）。 |
| `baseline_predictor.py` / `advanced_sequence.py` / `advanced_temporal.py` | 基线 / 高级序列 / 高级时序预测。 |
| `incremental_learning.py` | 增量学习（滚动更新模型）。 |
| `conformal_set_builder.py` | 共形预测集合：对单位置融合概率生成保形覆盖集；校准不足时安全回退固定 Top-k。 |
| `calibration_matrix.py` / `model_inference_calibration.py` | 推理校准矩阵（含过期拒绝）与模型校准。 |
| `model_version_manager.py` | 模型版本管理与对比。 |
| `bayesian_uncertainty.py` / `mc_uncertainty.py` / `epistemic_threshold.py` / `multi_feature_fusion.py` / `online_regret_weights.py` | 贝叶斯/MC/认知不确定性、多特征融合、在线懊悔权重。 |
| `mamba_predictor.py` / `itransformer_predictor.py` | 现代序列模型。 |
| `uniform_reference.py` / `probability_export.py` / `prediction_enhancements_config.py` | 均匀参照、概率导出、预测增强开关（Top-8 口径相关）。 |

### 4.4 自学习/反馈/超级学习

- `src/core/self_learning.py`：记录评估结果与逐位 **Top-8 命中率**，维护学习历史与建议历史；`_generate_data_and_model_suggestions` 基于 Top-8 口径阈值（如 `_TOP8_STD_HIGH`、`_TOP8_ALERT_BELOW`）生成建议。
- `src/core/feedback_learning.py`：`FeedbackLearning` 依据真实开奖与预测命中做反馈闭环调整。
- `src/core/adaptive/super_learning.py`：`SuperLearningCoordinator` 综合 `drift_report` / `signal_report` / `strategy_report` / `lr_recommendation` 四份上下文，结合 Top-8 口径自适应判断，输出 `incremental_retrain` / `full_retrain` / `validate_signal` 等学习动作（上下文门控评估依赖非空报告）。
- `src/core/adaptive/signal_gate.py`：信号门控（Top-8 口径），过滤噪声建议。
- `src/core/analysis/structural_break_monitor.py`：结构突变监测，为自适应与重训提供依据。
- `src/core/learning/counterfactual_ledger.py` / `experience_replay.py`：反事实台账与经验回放，供强化/在线学习。
- `src/core/evidence_guard.py`：`EvidenceGuard` 学习证据守卫——校验证据新鲜度与周期一致性（fail-closed），证据过期/跨周期混用时拒绝产出契约。
- **学习契约**（`AutoSchedulerV8.task_learning_contract`，任务23）：每周期主链末尾**单点**评估（幂等），汇总本期 self_evolve/signal/horizon/evaluation 证据生成统一契约；训练侧只消费**上一周期**契约，禁止当期值泄漏。

### 4.5 调度与应用层

- `AutoSchedulerV8`（`src/app/auto_scheduler_v8.py`）：
  - `__init__`：加载配置、初始化工作流编排器与智能时间调度器、构建 `task_map`。
  - `_build_task_map()`：定义 `custom_tasks` 完整任务链（`math_theory` → `data_fetch` → 训练 → 预测 → 验证 → `send_report`）及任务名→处理函数映射；动态挂链逻辑见 `src/app/scheduler/chain_wiring.py`。
  - `run_full_pipeline()`：依 `custom_tasks` 顺序执行，含续跑跳过、错误分类、重试、GC 释放、状态记录。
  - `run()/run_task()`：定时调度与单任务执行。生产入口为 `pl5_daily.py schedule --once`，由 L1 `monitor/pl5_guard.py` 在 22:45 审计门放行后拉起（周期锚点 23:01）；Windows 计划任务 `PL5_DailyCycle` 每日 23:20 调用 `scripts/ensure_cycle_launch.py` 作为幂等兜底（复用 `guard._maybe_restart` 的全部护栏）。
- **数学理论阶段**（`src/core/research/math_theory_lab.py` + `math_theory_bridge.py` + `src/app/tasks/math_theory.py`）：
  主链第 0 步（`math_theory_phase.enabled`，默认开；`start_time=23:00`，`budget_min` 代码夹到 [60,120] 分钟）。
  提假设 → 证明/反例 → 置换/bootstrap 实验 → 证据链（`logs/math_theory/`）→ 白名单有界输入
  （`models/math_theory_directive.json`）。降级（超时/异常/历史不足）时 knobs 为空、任务恒返回 True；
  消费端只认同周期 `status=ok`（训练 `feature_selection_method`；预测 `probability_shrinkage_alpha` /
  `digit_bias_strength` 只降不升）。状态文件已在 `config/state_registry.yaml` 登记。
- `analyze_and_send()`（`analyze_and_send.py`）：推理研究 → 生成分析报告（读取佐证链结果、策略信息）→ 邮件去重/熔断 → 发送。
- `EmailSender`（`email_sender.py`）：SMTP 发送 HTML/plain 邮件。

### 4.6 编排与工作流基础

- `src/core/workflow/orchestrator.py`：`TaskOrchestrator`，定义任务顺序、依赖关系、配置映射；`can_start` / `find_next` 支撑依赖链推进；任务状态持久化于 `workflows/*.json`；`finalize_cycle()` 周期末统一终态裁决（BLOCKED 任务落为 failed + `error=blocked_by`）。
- `src/core/workflow/task_dependency_manager.py`：26 项任务依赖图与 DEP-GATE 门控——上游失败/超时 → 下游 BLOCKED 并告警。
- `src/core/workflow/intelligent_time_scheduler.py`：判断任务链是否可在开奖前完成，生成最优任务序列。

### 4.7 Agent 与协作

- `src/agents/orchestrator.py`：多 Agent 编排，按阶段推进数据采集→特征→研究→训练→评估→反馈→报告。
- `src/agents/coordination/`：`protocol`（消息头/优先级/队列）、`voting`（多数/加权/共识/排序投票 + 法定人数）、`memory`（短/长/工作记忆）、`alignment`（对齐）。
- `src/ai/agents/agent_orchestrator.py`：AI 层 Agent 编排与任务选择执行。

### 4.8 研究平台

- `src/research/experiment_runner.py`：滚动 OOS 命中 + **四重门**（滚动窗 → OOS → 置换零分布 → FDR-BH/置换整合 → `edge_detected` 与 verdict）。

### 4.9 平台产物总线

- `src/platforms/artifact_bus.py`：定义复盘/科研/训练/预测/知识图谱产物契约与流转路径，是跨平台协作的单一真相源。

---

## 5. 依赖关系

### 5.1 外部依赖（`requirements.txt` 核心快照）

```
numpy==2.4.4  pandas==2.3.3  scipy==1.17.1  scikit-learn==1.8.0  joblib==1.5.3
lightgbm==4.6.0  hmmlearn==0.3.3
schedule==1.2.2  psutil==7.2.2
fastapi==0.136.1  uvicorn==0.45.0
requests==2.33.1  python-dotenv==1.2.2
```

### 5.2 关键内部依赖链

```
main.py ──► src.app.auto_scheduler_v8.AutoSchedulerV8
                ├── src.core.workflow.orchestrator / task_dependency_manager
                ├── src.core.workflow.intelligent_time_scheduler
                ├── src.core.data.collector.PL5DataCollector
                ├── src.core.features.engineer.FeatureEngineer
                ├── src.core.models.enhanced_predictor.EnhancedPL5Predictor
                ├── src.core.self_learning / feedback_learning
                ├── src.core.adaptive.super_learning / signal_gate
                ├── src.core.analysis.structural_break_monitor
                └── src.app.analyze_and_send / email_sender
src.agents.orchestrator ──► data_agent/training_agent/... ──► src.core（实验态编排，未接入生产主链）
src.platforms.artifact_bus ──► src.research.* ──► research_to_training_bridge ──► src.core
src.ai.api ──► src.ai.models.model_manager ──► src.ai.tools.registry(+pl5) ──► src.ai.memory
monitor/* + src.utils/process_*  ──► 守护 main/pl5_daily 进程
```

### 5.3 数据/产物流（单一真相源）

- 原始数据：`data/raw/pl5_history.txt`（或远程 lecai）。
- 特征版本：`models/feature_config_v9.json`、`MODELS_DIR` 下特征版本快照。
- 模型产物：`models/*.pkl`、`models/data_version.json`。
- 训练信息/日志/结果：`logs/training_info.json`、`logs/`、`results/prediction_<期号>.json`。
- 经验/台账：`logs/experience_replay/`（`merit_ledger.json`、`prediction_records.jsonl`、`training_records.jsonl`）。
- 工作流状态：`workflows/*.json`；知识图谱：`knowledge_graph/graph.db`。
- 邮件去重锁：`email_send_lock.json`；调度锁：`.scheduler_run_lock`。

---

## 6. 项目运行方式

### 6.1 环境准备

```bash
# 安装核心依赖（Python 3.10–3.12）
pip install -r requirements.txt
# 可选：重型模型 / 开发工具
pip install -r requirements-optional.txt
pip install -r requirements-dev.txt
# 初始化配置与目录（可选）
python scripts/deploy/init_config.py
```

### 6.2 统一入口命令（`main.py`）

```bash
python main.py train              # 训练流程（可选 --sequential 顺序执行）
python main.py predict            # 预测流程（自动加载模型，缺失则即时训练）
python main.py analyze            # 分析并发送邮件
python main.py schedule           # 启动定时调度器
python main.py schedule --once    # 执行单次完整流水线后退出
python main.py status             # 查看数据/模型/训练状态
python main.py --help             # 帮助
```

### 6.3 智能系统 / 快速启动

```bash
python pl5_launcher.py            # 日循环守护启动器（拉起 pl5_daily → schedule --once）
python start_sentinel.py          # 启动哨兵守护（入口转 monitor.cycle_sentinel）
python start.bat                  # Windows 一键启动
```

> 生产环境由 `monitor/pl5_guard.py`（L1）+ `cycle_sentinel.py`（L2）自愈拉起 `pl5_daily.py schedule --once`（23:01 周期锚点，22:45 审计门放行后），无需常驻手动进程；计划任务 `PL5_DailyCycle`（23:20）为幂等兜底，正常时立即空转退出。

### 6.4 AI 服务（REST API）

> ⚠️ `src/ai` 已归档为实验态遗留（见 §3.5），生产环境**不应运行**；以下命令仅供研究调试参考。

```bash
python -m src.ai.api             # 启动 FastAPI 服务
# 访问 http://localhost:8000/dashboard （登录页 /login）
# 认证：POST /api/auth/login → token → 工具/Agent/工作流/安全/性能接口
```

### 6.5 部署

- 容器：`docker build -f Dockerfile .` / `docker-compose up -d`。
- 脚本部署：`scripts/deploy/deploy.py`、`deploy.bat`，含 `pre_deploy_check`、`rollback`、`install_dependencies`、`setup_windows_service`。
- 细节见 `docs/deployment/DEPLOYMENT_GUIDE.md`、`docs/deployment/AUTOMATED_DEPLOYMENT.md`。

### 6.6 监控守护体系

- `monitor/cycle_sentinel.py`（经 `start_sentinel.py` 启动）+ `pl5_guard.py` + `pl5_keepalive.py`：日循环哨兵、主进程保活、停滞清理（`stop_stale_cycle.py`）。
- `monitor/system_monitor.py` / `performance_monitor.py` / `system_checker.py`：系统/性能监控；`alert_system.py` 为遗留脚本，统一告警已收敛至 `src/core/monitoring/alert_center.py`（产生→去重→确认→恢复生命周期，规则见 `config/alert_rules.json`）。
- C++ 加速（可选）：`cd cpp_core && build_cpp.bat`。

---

## 7. 配置体系

| 文件 | 内容 |
|------|------|
| `config/model_config.yaml` | 模型超参：Stacking 基学习器/元学习器/权重、HMM、Copula、BSTS、特征工程组开关与窗口。由 `src/core/config.ModelConfig` 加载（支持嵌套键访问与环境变量覆盖 `PL5_*`）。 |
| `config/scheduler_config_v8.json` | 调度器配置（含实验开关如 `cyclic_enabled`、定时锚点等）。 |
| `config/workflow_config.json` | 工作流任务链配置（回调链默认关闭，主循环统一执行）。 |
| `config/alert_rules.json` | 监控告警规则。 |
| `config/state_registry.yaml` | 状态注册表（43 项）：各状态文件的 owner/writer/reader/写入节奏/原子性约定，跨模块状态契约真源。 |
| `config/stats_policy.yaml` | 统计策略参数（BH-FDR α 等），实现收敛于 `src/core/stats/`（全仓单份）。 |
| `config/module_policy.yaml`（+ `module_archive_overrides.yaml`） | 模块治理策略与归档退役清单（配合 `_archive/` 与 `module_archive_manifest.json`，SHA256 可回滚）。 |
| `logs/effective_config.json` | **配置单源合并产物**（非手写配置）：`src/core/config_effective.py` 将 scheduler/model/workflow/system 四类配置合并快照 + hash，供审计与问题定位。 |
| `config/guardian_config.json` / `watchdog_config.json` / `system_config.json` / `training_status.json` | 守护、看门狗、系统与训练状态。 |
| `src/core/features/feature_config_v9.json` | 21 组特征开关与参数（可被 `FeatureConfigManager` 在线覆盖）。 |
| `src/core/email/config.example.json` | 邮件 SMTP 配置模板（真实凭据不入库）。 |

> 硬性约定：含凭据的配置文件需加入 `.gitignore`，并保留 `config.example.json` 模板供用户填写。

---

## 8. 测试与质量门禁

- 测试入口：`pytest`（`pytest.ini` 配置）。
  - `tests/unit/`：单测（数据、特征、模型、自学习决策、策略注入门、错误处理等）。
  - `tests/integration/`：数据流、工作流、系统集成。
  - `tests/e2e/test_full_pipeline.py`：端到端全流程。
  - `tests/performance/test_system_performance.py`：性能测试。
- 质量门禁：`scripts/lint/check_no_new_broad_except.py`（禁止新增宽泛 `except`）；`scripts/deploy/pre_deploy_check.py`。
- 验证脚本：`scripts/` 下大量 `_verify_*` 用于验证特征契约、结构突变、自学习修复、跨期状态等。
- 审计/部署/测试文档：`docs/audit/`、`docs/deployment/`、`docs/testing/`、`docs/performance/`。

---

## 9. 附录：特征工程矩阵与核心流程

### 9.1 特征工程流水线（`extract_all_features` 执行顺序）

```
输入 df (period, full_number, wan/qian/bai/shi/ge)
 → 读取 feature_config_v9.json 启用集合
 → 依序计算 21 个特征组（并行/串行）
 → apply_decorrelate 去相关剪枝（稳定性优化）
 → 无效特征 mask 剔除
 → 自适应特征选择（RFE）
 → honor_contract 契约锁（锁定训练特征集，防漂移）
 → 标准化 / 漂移检测
 → 末端追加 cyclic / swb 特征（不被剪枝、不被选择）
```

### 9.2 特征组与算法明细（21 组）

| 特征组 | 默认 | 算法要点 |
|--------|:----:|----------|
| `volatility_range` | ✅ | 波动率移动范围（黄金分割+波动率+极值/动量整合，窗 5/8/13/21） |
| `entropy` | ❌ | 香农熵（窗 10/20/30） |
| `markov` | ✅ | 一阶/二阶马尔可夫转移熵 |
| `chaos` | ❌ | 混沌特征（Hurst 指数、Lyapunov，窗 10/20/50） |
| `fourier` | ✅ | 傅里叶分量（n=3） |
| `cross_correlation` | ❌ | 互相关（max_lag=5） |
| `extreme` | ✅ | 极值特征（窗 10/20） |
| `pattern` | ✅ | 形态模式（consecutive / repeat） |
| `momentum` | ✅ | 动量特征（窗 3/5） |
| `garch` | ❌ | GARCH 波动率（窗 20/50） |
| `granger` | ❌ | 格兰杰因果 |
| `pl5_specific` | ✅ | 排列五特定特征 |
| `cross_period_state` | ❌ | 跨期位置动态交互依赖特征（V-cps，需验证门确认） |
| `cross_period_dynamic` | ✅ | 跨期位置间动态交互增强版（V2：多期联合概率、状态转移波动） |
| `centroid` | ✅ | 帕普斯定理质心特征（V3：质心位置/距离/速度/加速度/方向一致性等，窗 5/10/20/30） |
| `pl5_basic_patterns` | ❌ | 排列五基本模式（V-basic：逐位奇偶/大小/质合/重复/相邻 + 全号聚合 + 交互，需 OOS 增益门） |
| `time_series` | ✅ | 基础滚动统计 |
| `statistical` | ✅ | 统计特征 |
| `nonlinear` | ✅ | 非线性特征 |
| `pattern_recognition` | ✅ | 模式识别 |
| `deep_learning` | ✅ | 深度学习风格序列特征 |
| （后处理）`cyclic` / `swb` | — | 频谱周期谐波 / 短窗结构突变（末端追加，不被剪枝/选择） |

### 9.3 特征选择与去相关

- 多方法重要性 → 投票 → 去相关 → 最优特征数（`feature_selector`）。
- 去相关贪心剪枝：按相关系数阈值移除冗余列，保护契约列（`decorrelate.apply_decorrelate`）。
- **Feature Contract Pattern**：训练期保存特征列（快照落 `models/feature_versions/`，当前 171 列），预测期按该列子集对齐并补零缺失列，保证固定列数与顺序。

### 9.4 关键链路红线（工程约定）

- 预测/验证任务必须与训练保持**完全一致的特征集合（列名、顺序、数量）**。
- 特征禁止使用预测时不可得的**未来/当期号码值**，避免数据泄漏。
- 自学习建议阈值采用 **Top-8 口径**（如 `_TOP8_STD_HIGH`、`_TOP8_ALERT_BELOW`），杜绝旧口径（std/acc 阈值）造成的噪声建议。
- 所有文件读写基于 `ROOT_DIR` / `MODELS_DIR` / `LOGS_DIR` 绝对路径，避免 cwd 依赖问题。

---

*Code Wiki 由仓库结构分析生成。若代码演进，请同步更新各章节中的版本号（V10.x）、特征组开关与阈值常量。*