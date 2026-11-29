# 配置文件单一数据源清单（IN-09 / Task-09）

> 目的：列出所有配置文件的路径、配置内容（键）、**单一数据源 owner 模块**（加载它的代码位置），
> 并标注重复/多源风险。本文件为文档交付物，**未修改任何配置文件**。
> 注：`ruff.toml`/`pyproject.toml` 仅在本批次 Task-03 涉及 CI 相关编辑时方可改动；本次仅读取、未改。

## 1. `config/` 下 JSON / YAML

### config/alert_rules.json
- **配置内容**：`version`、`description`、`last_updated`、`rules`、`notification_channels`、`escalation`、`silence_periods`
- **用途**：告警规则与通知/升级/静默策略。
- **owner 模块**：**未找到任何加载方**（对 `alert_rules` 全词/子串在 src/ 与 scripts/ 均为 0 命中）。
- **风险**：疑似**死配置 / 孤儿配置**，建议核实是否被 `src/core/config.py` 的目录扫描动态加载，否则清理。

### config/config.json
- **配置内容**：`system`、`scheduler`、`prediction`、`model`、`data`、`cpp_core`
- **用途**：全局核心配置（系统/调度/预测/模型/数据/C++ 核心）。
- **owner 模块（多读取方）**：`src/ai/api.py`（寄生）、`src/app/analyze_and_send.py`、`src/app/auto_scheduler_v8.py`、`src/core/analysis/shadow_gate_registry.py`、`src/core/email/sender.py`、`src/core/evaluation/evaluator.py`、`src/core/features/dynamic_validator.py`、`feature_config_manager.py`、`feature_version_manager.py`、`src/core/strategy_evaluator.py`、`src/core/training/hyperparam_tuner.py`、`src/core/utils/log_manager.py`、`src/utils/process_guardian.py`
- **风险**：**单一数据源缺失**——13+ 模块直接读取同一文件，存在多源漂移风险。建议收敛为单一加载器（如 `src/core/config.py`）并对外暴露访问 API。

### config/draw_calendar.json
- **配置内容**：`source`、`generated_at`、`rule`、`suspensions`
- **用途**：开奖日历 / 休市规则。
- **owner 模块**：`src/core/adaptive/period_calendar.py`（单一加载）。

### config/email_config.example.json
- **配置内容**：`_comment`、`_security`、`smtp_server`、`smtp_port`、`from_email`、`to_email`、`auth_code`
- **用途**：邮件配置**模板**（含 `_comment`/`_security` 说明），非运行时配置。
- **owner 模块**：无（模板文件，供复制为 `email_config.json`）。

### config/email_config.json
- **配置内容**：`smtp_server`、`smtp_port`、`from_email`、`to_email`、`auth_code`
- **用途**：实际邮件发送配置。
- **owner 模块**：`src/app/analyze_and_send.py`、`src/app/auto_scheduler_v8.py`。

### config/guardian_config.json
- **配置内容**：`enabled`、`check_interval`、`max_restarts`、`restart_window`、`main_script`、`service_script`、`auto_start`、`health_check`、`scheduled_tasks`
- **用途**：进程守护（guardian）配置。
- **owner 模块**：`src/utils/process_guardian.py`（单一加载）。

### config/scheduler_config_v8.json
- **配置内容**：`data_fetch_time`、`evaluation_time`、`optimization_start`、`training_start`、`training_deadline`、`email_send_time`、`incremental_training_time`、多个增量训练/验证时间点、`enabled`、`monitoring_enabled`、`skip_recovery`、`last_completed_period`、各类实验/特性开关（`feature_experiments`、`shadow_feature_validation`、`prediction_enhancements`、`feature_auto_learning` 等）、`platform_bus`
- **用途**：V8 调度器每日 16+ 步周期的时间表与开关。
- **owner 模块（主 + 多读取方）**：主加载方 = `src/app/auto_scheduler_v8.py`；另被 `src/ai/api.py`（寄生）、`src/core/features/dynamic_validator.py`、`experiments_state.py`、`src/core/models/enhanced_predictor.py`、`src/core/models/prediction_enhancements_config.py`、`src/core/self_learn_guidance/__init__.py`、`src/core/workflow/orchestrator.py` 读取。
- **风险**：多读取方；主 owner 明确为 `auto_scheduler_v8.py`，其余建议改为经主加载方获取。

### config/system_config.json
- **配置内容**：`workflow`、`events`、`features`、`training`、`prediction`、`scheduling`、`logging`
- **用途**：系统级配置（工作流/事件/特征/训练/预测/调度/日志）。
- **owner 模块**：**未找到任何加载方**（对 `system_config` 子串在 src/ 与 scripts/ 均为 0 命中）。
- **风险**：疑似**孤儿配置**，建议核实是否由 `src/core/config.py` 目录扫描动态加载，否则清理或合并入 `config.json`。

### config/training_status.json
- **配置内容**：`note`、`skip_recovery`、`last_completed_period`、`last_training_time`、`last_training_date`、`status`
- **用途**：训练状态记录（断点续训）。
- **owner 模块**：`src/app/auto_scheduler_v8.py`、`src/app/analyze_and_send.py`、`src/ai/api.py`（寄生）。

### config/watchdog_config.json
- **配置内容**：`main_process`、`check_interval`、`max_restarts`、`restart_cooldown`、`prevent_sleep`
- **用途**：看门狗（watchdog）配置。
- **owner 模块**：`scripts/deploy/process_watchdog.py`（单一加载）。

### config/workflow_config.json
- **配置内容**：`enabled`、`time_window`、`retry`、`intelligent_scheduling`、`state`、`tasks`
- **用途**：工作流编排配置。
- **owner 模块**：`src/app/auto_scheduler_v8.py`（单一加载）。

### config/model_config.yaml
- **配置内容**：`stacking`、`hmm`、`copula`、`bsts`、`feature_engineering`、`self_learning`、`rl_optimizer`、`prediction`、`training`、`adaptive_learning`、`super_learning`、`drift_detection`、`strategy_adaptation`、`interpreter`、`meta_selection`、`signal_gate`、`horizon_drift`、`auth_code`、`email`、`recipient`
- **用途**：模型/训练/自适应学习/信号门等算法参数。
- **owner 模块（统一加载器）**：`src/core/config.py`（主）；另被 `src/core/self_learning.py`、`src/core/training/hyperparam_tuner.py`、`src/research/research_to_training_bridge.py` 读取。

## 2. 根目录配置（工具链 / 环境变量）

### pyproject.toml
- **配置内容**：`[tool.black]`（line-length=100, target-version=py312, extend-exclude）、`[tool.isort]`（profile=black, known_first_party, extend_skip）
- **用途**：black / isort 格式化与导入排序配置（CI `black --check` / `isort --check-only` 读取）。
- **owner**：工具链（black / isort CLI + CI），无代码模块加载。

### ruff.toml
- **配置内容**：`line-length=100`、`target-version=py312`、`[lint]`（select 多家族、ignore D/ANN、exclude 列表、`[lint.per-file-ignores]` 针对 `src/core/rl/__init__.py` 的 F401）
- **用途**：ruff lint 配置（CI `ruff check .` 读取）。
- **owner**：ruff CLI + CI。
- **异常**：其 `select` 列表含 `RLU` 选择器，当前锁定 ruff (0.16.0) 与镜像最新 (0.16.7) 均不支持 → `ruff check .` 在本环境报错（详见 ci_align 报告）。本轮**未修改** ruff.toml。

### pytest.ini
- **配置内容**：pytest 运行配置（测试发现 / 选项）。
- **用途**：pytest 测试运行配置。无 flake8 / pylint 配置（已核实）。
- **owner**：pytest CLI + CI。

### .env / .env.example
- **配置内容**：环境变量（路径 / 密钥 / 运行参数等，具体内容随部署而定）。
- **用途**：运行时环境变量。
- **owner**：进程环境（`os.getenv` / python-dotenv）；无单一代码模块"拥有"它，各模块按需读取自身所需变量。
- **说明**：`.env.example` 为模板。

## 3. 重复 / 多源风险汇总
| 配置 | 风险 | 建议 |
|------|------|------|
| `config/config.json` | 13+ 模块直接读取，缺单一 owner | 收敛到 `src/core/config.py` 统一加载 |
| `config/scheduler_config_v8.json` | 主 owner=auto_scheduler_v8.py，但 7+ 模块读 | 其余改经主加载方获取 |
| `config/alert_rules.json` | 无加载方（孤儿） | 核实是否被目录扫描加载，否则清理 |
| `config/system_config.json` | 无加载方（孤儿） | 同上；或与 config.json 合并 |
| `email_config.json` vs `email_config.example.json` | 模板/实例关系，非重复 | 保持现状 |
