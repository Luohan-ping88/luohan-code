# 大文件责任映射（IN-04 / Task-07）

> 范围：`src/` 下**行数 ≥ 1800** 的文件（实测 8 个，与初版清单一致）。
> 数据来源：逐文件实测行数 + AST 提取模块 docstring 与顶层 `def`/`class`。
> 责任与重构建议均基于文件实际内容，**非臆测**。

| 文件 | 行数 | 性质 |
|------|------|------|
| `src/app/auto_scheduler_v8.py` | 6892 | 生产 |
| `src/core/models/enhanced_predictor.py` | 4762 | 生产 |
| `src/core/self_learning.py` | 4156 | 生产 |
| `src/tools/application_tools.py` | 2837 | 生产 |
| `src/core/features/engineer.py` | 2813 | 生产 |
| `src/ai/api.py` | 2331 | **寄生层** |
| `src/core/models/advanced_sequence.py` | 2276 | 生产 |
| `src/ai/security.py` | 2100 | **寄生层** |

---

## 1. `src/app/auto_scheduler_v8.py`（6892 行）— 生产
**主要责任**：16 步每日周期编排器 / 调度器（"智能自动化分析系统 - 后台持续学习进化"）。
负责每日数据拉取、评估、训练、预测、增量学习等步骤的定时编排，以及任务重试、历史、并发槽管理。
**关键公共类/函数**：
- `AutoSchedulerV8`（核心编排类）
- `TaskRetryManager`（任务重试管理）
- `TaskHistoryManager`（任务历史）
- `create_windows_task`（注册 Windows 计划任务）
- `_out_of_sample_top1`、`_is_task_success`、`_task_slot_acquire/release/wait`（并发槽）
**建议 owner**：`src/app` 调度子系统。
**轻量重构建议**：
- 将 16 个步骤回调抽到 `src/app/_scheduler_steps/` 包（每步一模块）。
- 将 `TaskRetryManager`/`TaskHistoryManager` 抽到 `src/app/scheduler_retry.py` / `scheduler_history.py`。
- 将 Windows 任务注册与跨进程槽（`_task_slot_*`）拆为独立平台模块。

## 2. `src/core/models/enhanced_predictor.py`（4762 行）— 生产
**主要责任**：集成预测器 V10.0（RL 优化、贝叶斯推断、高级时序模型、Stacking 集成）。
**关键公共类/函数**：
- `EnhancedPL5Predictor`（主预测类）
- `StackingEnsemble`（集成器）
- `FeatureContractError`（特征契约异常）
- `_load_rl_modules`、`is_rl_experimental_enabled`、`_persist_raw_model_scores`、`_norm_cdf`、`_kendall_tau_significance`
**建议 owner**：`src/core/models` 团队。
**轻量重构建议**：
- 抽取 I/O 与持久化（`_persist_raw_model_scores`）→ `src/core/models/_predictor_io.py`。
- 抽取 RL 模块加载（`_load_rl_modules`）→ `src/core/models/_rl_loader.py`。
- 抽取贝叶斯/显著性统计 helper（`_norm_cdf`、`_kendall_tau_significance`）→ `src/core/models/_stats.py`。

## 3. `src/core/self_learning.py`（4156 行）— 生产
**主要责任**：自学习系统 V10.0 — 高质量优化建议引擎。
**关键公共类/函数**：
- `SelfLearningSystem`（主协调类）
- `OptimizationSuggestion`（建议数据类）
- `AlertLevel` / `SuggestionPriority` / `SuggestionStatus`（枚举）
- `_binom_cdf_le`、`_benjamini_hochberg`（多重检验校正）、`_eval_severe_failure`
**建议 owner**：`src/core` 自学习子系统。
**轻量重构建议**：
- 将统计 helper（`_binom_cdf_le`、`_benjamini_hochberg`）抽到 `src/core/_stats.py`（可与 #2 共用）。
- 将建议存储/状态机（`OptimizationSuggestion`、`SuggestionStatus`）拆为 `src/core/self_learning_store.py`。
- 主协调类 `SelfLearningSystem` 保留在文件内作为门面。

## 4. `src/tools/application_tools.py`（2837 行）— 生产
**主要责任**：PL5 应用工具层（Layer 3 - APPLICATION）— 面向终端用户的工具集合。
**关键公共类**（均为 Tool，无顶层函数）：
- `DailyReportTool`、`QuickPredictTool`、`BacktestTool`、`ComparisonTool`、`PL5FixTool`、`AlertTool`、`ExportTool`
**建议 owner**：`src/tools` 团队。
**轻量重构建议**：
- 7 个 Tool 各自独立成模块：`src/tools/app/daily_report.py`、`quick_predict.py`、`backtest.py`、`comparison.py`、`pl5_fix.py`、`alert.py`、`export.py`。
- 公共基类/注册逻辑抽到 `src/tools/app/_base.py`。

## 5. `src/core/features/engineer.py`（2813 行）— 生产
**主要责任**：特征工程模块 V10.0 — 高性能优化版。
**关键公共类/函数**：
- `FeatureEngineerV9`（主类）
- `FeatureImportanceAnalyzer`、`FeatureCacheManager`、`FeatureDriftDetector`、`FeatureScaler`、`FeatureConfig`
- vectorized helper：`_vectorized_rolling_skew/kurtosis/polyfit_trend/omission`、`_rolling_cond_prob/_rolling_std_safe`、`_compute_data_hash`、`_select_features_for_position`
**建议 owner**：`src/core/features` 团队。
**轻量重构建议**：
- 将 `FeatureCacheManager`→`cache.py`、`FeatureDriftDetector`→`drift.py`、`FeatureImportanceAnalyzer`→`importance.py` 拆到 `src/core/features/` 子模块。
- 将 vectorized helper 归并到 `src/core/features/_vectorized.py`。

## 6. `src/ai/api.py`（2331 行）— 【寄生层 · 0 生产引用】
**主要责任**："API服务层" — FastAPI 路由/中间件/JWT（寄生框架层，对生产代码零引用）。
**关键公共类/函数**：
- 57 个顶层函数（多为路由）：`login`、`logout`、`list_tools`、`execute_tool`、`create_agent`、`run_agent`、`create_workflow`、`run_workflow`、`health_check`…
- `RateLimitMiddleware`、`HTTPSRedirectMiddleware`、`HSTSMiddleware`、`LoginRequest`、`ConnectionManager`、`TrainingStatusManager`
**建议 owner**：归档/寄生 — **不建议纳入生产重构**。
**处理**：仅加 `ARCHIVE-TAG` 头注释（见 src_ai_parasitic_layer 报告），保持只读归档。

## 7. `src/core/models/advanced_sequence.py`（2276 行）— 生产
**主要责任**：高级时序模型模块 — 真正的 HMM 与多元 Copula、贝叶斯结构时间序列。
**关键公共类/函数**：
- `HiddenMarkovModel`、`MultivariateCopula`、`BayesianStructuralTimeSeries`
- `inv_gamma_sample`
**建议 owner**：`src/core/models` 团队。
**轻量重构建议**：
- 将 HMM / Copula / BSTS 各拆到 `src/core/models/sequence/{hmm,copula,bsts}.py`。
- 采样 helper（`inv_gamma_sample`）归并到 `src/core/models/sequence/_samplers.py`。

## 8. `src/ai/security.py`（2100 行）— 【寄生层 · 0 生产引用】
**主要责任**："安全加固" — 输入校验/权限/密钥/审计/防 DoS/漏洞扫描（寄生框架层，对生产代码零引用）。
**关键公共类/函数**：
- `InputValidator`、`PermissionManager`、`SecretsManager`、`SecurityAuditor`、`AntiDosProtection`、`VulnerabilityScanner`、`SecurityConfig`
- `get_scanner/validator/permission_manager/secrets_manager/auditor/anti_dos`、`secure_tool`、`extract_client_ip`、`_resolve_scan_root`
**建议 owner**：归档/寄生 — **不建议纳入生产重构**。
**处理**：仅加 `ARCHIVE-TAG` 头注释，保持只读归档。

---

## 汇总建议
- 6 个生产大文件均适合"按职责抽取子模块"的轻量重构，优先处理 `auto_scheduler_v8.py` 与 `enhanced_predictor.py`（最大且耦合高）。
- 2 个 `src/ai/*` 文件标记为**寄生层**，禁止并入生产架构；其存在仅为历史归档，后续可整体迁移至 `_archive/` 或独立仓库。

---

## 2026-11-30 拆分落地记录（big_file_gate 收口）

原则：**只搬运、不改逻辑**。原文件保留同名类/函数并通过继承或 re-export 暴露，导入路径与调用方零改动；
`scripts/lint/big_file_gate.py` 以新行数重新 snapshot，后续再增长即被门禁拦截。

| 原文件（拆分前） | 现文件（拆分后） | 迁出实现 |
|------|------|------|
| `src/app/auto_scheduler_v8.py` 8646 | 6224 | `_scheduler_task_handlers.py` 1679：任务处理器/学习契约/归档/咨询类方法，`AutoSchedulerV8(TaskHandlersMixin)` |
| `src/core/models/enhanced_predictor.py` 6287 | 4242 | `_predictor_weight_mixin.py` 1425：RL 状态、融合权重解析、策略权重、奖励反馈，`EnhancedPL5Predictor(WeightOptimizationMixin)` |
| `src/core/self_learning.py` 5585 | 3612 | `_self_learning_suggestions.py` 1373：观察/方向卡/知识简报生成；`_self_learning_types.py` 167：枚举与建议值对象，`SelfLearningSystem(SuggestionGeneratorMixin)` |
| `src/core/features/engineer.py` 3247 | 2044 | `feature_support.py` 682：重要性/缓存/漂移/标准化/配置；`_feature_utils.py` 178：滚动窗口与哈希工具 |
| `src/core/models/advanced_sequence.py` 2326 | 13（兼容再导出） | `sequence/hmm.py` 400、`sequence/copula.py` 637、`sequence/bsts.py` 911、`sequence/_sampling.py` |

配套调整：
- `tests/conftest.py` 的 O-8 隔离登记 `src.core.runtime_config`；收集期写生产的遗留脚本迁至 `scripts/smoke_feature_engineering.py`（需 `PL5_ALLOW_PRODUCTION_WRITE=1`）。
- 源码锚点守卫（fusion evidence、logger namespace、AST 接线守卫）改为同时扫描「原文件 + Mixin」两份真源。
- `config/scheduler_config_v8.json` 运行期只读，写回改为 `data/runtime/scheduler_config_v8.overrides.json`。

