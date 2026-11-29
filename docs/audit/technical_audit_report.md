# PL5 排列五智能分析系统 — 全面技术审计报告

> 审计日期：2026-07-20
> 审计范围：系统工作流程 / 训练逻辑 / 代码质量 / 运行时 BUG / 性能瓶颈 / 智能与日循环一致性 / 启动脚本
> 配套文档：[测试计划 test_plan.md](./test_plan.md)
> 状态：**已实施核心修复（进程识别、证据链 D1/D2/D4、动态特征组安全回退、启动脚本统一）**，其余缺陷已登记并给出修复方案。

---

## 0. 执行摘要

| 维度 | 评级 | 关键结论 |
|------|------|----------|
| 工作流程完整性与效率 | 良 | 14 步日循环链清晰，依赖编排替代固定时间；续跑自恢复设计合理 |
| 训练逻辑科学性与可扩展性 | 中 | 时序对齐与 CV 设计科学；但 **HPO 退化为固定最简配置**、**增量训练从未真正执行** |
| 代码质量 | 中 | 注释充分；但存在 **三处重复且脆弱的进程匹配逻辑**、God Object（auto_scheduler_v8.py 3852 行 / enhanced_predictor.py 3077 行）、全局可变单例 |
| 运行时 BUG | 高 | 已发现并修复：进程误杀、证据键错位(D1)、状态误报(D2)、陈旧证据污染(D4)；另登记 3 项待修 |
| 性能瓶颈 | 中 | 每周期全量重训 + 2000+ 特征全量训练为内存/耗时主因；验证回测存在乐观偏差 |
| 智能/日循环一致性 | 中 | 顺序正确；最终预测未真正综合佐证；动态特征组机制合理但失败回退不安全 |
| 启动脚本 | 良 | 已统一进程识别，消除脚本内联子串匹配 |

**最高优先级修复（已完成）**：重启误杀非本系统进程问题——根因是 `pl5_process_manager.py` / `process_guardian.py` / `stop_pl5_processes.py` 三处各用「命令行包含项目路径字符串或标识符子串」做匹配，会误杀在本目录临时运行的脚本、pytest、甚至任意含 `auto_scheduler_v8` 子串的进程。已收敛为单一权威模块 `src/utils/pl5_process_identity.py`，采用 **PID 文件 + 严格命令行解析（模块方式 `-m src.app.auto_scheduler_v8` / 脚本必须解析到项目根下的白名单入口）**，并经二次校验，**绝不误杀外部进程**。

---

## 一、系统工作流程完整性与效率评估

- **完整流程（14 步日循环链）**：`data_fetch → reconcile_archive → evaluation → optimization → training → incremental_training → first/second/third_prediction_verification → deep_strategy_optimization → prediction_preview → final_prediction → final_prediction_verification → pre_sale_prediction → send_report`，与调度定义一致（`auto_scheduler_v8.py:505-521`）。
- **效率**：采用「锚定起止时间 + 依赖链自动触发」替代固定时刻轮询，调度开销低；`data_fetch` 幂等且每轮重跑保证数据最新；任务间强制 GC 释放模型栈，内存基线控制较好。
- **改进点**：单任务失败不阻断后续（设计取舍），但缺少「关键证据缺失即熔断预测」的闸门（见第六章 2.2）。

## 二、训练逻辑科学性与可扩展性

- **科学（✔）**：`_fit_position_models` 与 HPO `_temporal_aligned_Xy` 均做 `X[i]→y[i+1]` 时序对齐，使用 `TimeSeriesSplit`（无 shuffle），无显式数据泄漏。
- **HPO 失效（✘）**：`hyperparam_tuner.py` 因彩票为 i.i.d.，所有候选 CV≈0.10，选择逻辑退化为「永远取最复杂最低者」，叠加 `_HP_CAPS`/`//2` 把树数压到 ≤100、深度 ≤4 → 优化无实际信号；`_HP_CACHE_DAYS=0` 导致每周期强制 15min 空转（见 `hyperparam_tuner.py:40`、`auto_scheduler_v8.py:1634`）。
- **增量训练失效（✘）**：`task_incremental_train`（`auto_scheduler_v8.py:1382`）正常分支只做回测校验，**从不调用 `fit(incremental=True)`**；`fit(incremental=True)` 路径（`enhanced_predictor.py:1079`）是死代码。
- **可扩展性**：特征层参数化较好；但新增模型需改 260 行 `fit` God 方法，Mamba/iTransformer 超参硬编码（`enhanced_predictor.py:718-743`），扩展成本高。

## 三、代码质量检测

- **规范一致性**：中文注释充分、日志规范；但残留大量 `debug-point` 调试注释区（如 `auto_scheduler_v8.py:1066-1085`），应清理。
- **重复代码（重点缺陷）**：进程匹配逻辑在 3 处各实现一份（已修复统一）。
- **架构合理性**：`auto_scheduler_v8.py`(3852 行)、`enhanced_predictor.py`(3077 行) 为 God Object；`model_evaluator.py:329` 模块级单例含可变 `evaluation_history`/`tuning_history`，并发任务可污染（建议改用实例注入或线程局部）。
- **裸 except**：较少，多用 `Exception`，可接受。

## 四、运行时 BUG 识别与分类

| 编号 | 严重度 | 位置 | 描述 | 状态 |
|------|--------|------|------|------|
| B1 | **严重** | 进程匹配三处 | 重启误杀非本系统进程（子串匹配） | ✅ 已修复 |
| B2 | 高 | `auto_scheduler_v8.py:1308-1352` + `2488` | 证据键错位：`prediction_verification.json` 顶层键为 `verification_predictions`，一致性计算只认 `predictions` → 最终佐证永不计入 | ✅ 已修复(D1) |
| B3 | 高 | `auto_scheduler_v8.py:2203` | 状态失真：`last_successful_run` 无条件写入，失败轮次仍报成功 | ✅ 已修复(D2) |
| B4 | 中 | `auto_scheduler_v8.py:517/518` + 无清理点 | 陈旧证据污染：本轮 `final_prediction` 可能读到上轮 `prediction_verification.json` | ✅ 已修复(D4) |
| B5 | 中 | `dynamic_validator.py:247/261` | 验证失败时回退 `select_top=None`（全 2000+ 特征）→ OOM 风险 | ✅ 已修复 |
| B6 | 中 | `auto_scheduler_v8.py:1740-1744` | 验证回测乐观偏差：用训练同批数据作 `recent_data` 输入，准确率虚高 | ⏳ 待修（建议独立前向验证） |
| B7 | 中 | `auto_scheduler_v8.py:2011→2016` | `report_info['send_result']` 直接 json.dump 外部返回值，含 numpy 类型即崩溃 | ⏳ 待修（建议统一序列化包装） |
| B8 | 低 | `hyperparam_tuner.py:68` / `engineer.py:181-331` | `n_estimators=200` 等硬编码，与 HPO 注入脱节 | ⏳ 待修 |

## 五、性能瓶颈定位

- **训练/特征工程**：每周期全量重训（无 warm_start）；HPO(15min) + stacking OOF 交叉验证 + HMM 参数自动选择(6 次 fit) + BSTS + Mamba/iTransformer；`select_top=None` 时 2000+ 特征 RFE/scaler 开销大（B5 已消除此路径）。
- **内存**：`fit` 中 Mamba/iTransformer 与 stacking OOF 矩阵同时驻留；predict 已串行化降内存；Mamba/TF 会话可能未显式释放（建议 `del` + `gc` + `cuda.empty_cache` 若有 GPU）。
- **并发**：`LOKY_MAX_CPU_COUNT=1` 等已设（历史 OOM 教训），当前为单线程安全模式。
- **响应时间**：接口/预测路径短；瓶颈在夜间批训练窗口。

## 六、智能机制与日循环一致性专项审计

### 2.1 动态特征组应用一致性（客户需求：训练中智能动态应用多个特征组检验最优）

- **机制**：`task_train` → `_get_best_feature_config(force_validate=True)` → `DynamicFeatureValidator.validate_and_update_features()`，对候选网格 `select_top ∈ {None,50,100,150} × method ∈ {rfe, model_based}` 逐一验证，以 **top-8 准确率** 为统一指标选优（`dynamic_validator.py:164-229`）。
- **切换条件**：清晰——比较各组合 top-k 准确率取最大。
- **权重/选择计算**：RFE 与 model_based（基于模型重要性）做特征选择，非特征加权；与 stacking 元学习器权重是两回事，需文档区分。
- **评估指标统一性**：验证用 top-8 准确率，佐证一致性用 top-3 Jaccard 交集（k 与度量不一致），建议统一 k 或明确说明。
- **一致性修复**：验证失败时原回退 `select_top=None`（全特征）已改为安全上限 100（B5），与 `config.py:131` 默认一致，杜绝 OOM 退化。

### 2.2 日循环多步骤佐证流程

- **执行顺序**：正确（见第一章）。
- **数据传递**：`first/second/third_prediction_verification.json` 用 `predictions` 键；`prediction_verification.json` 用 `verification_predictions` 键 → 一致性计算漏计（B2/D1 已修复）。
- **异常处理**：单任务失败仅记 `FAILED` 继续，无熔断闸门；状态误报（B3/D2 已修复）。
- **最终预测逻辑**：`final_prediction` 仅用 `overall_consistency` 对概率锐化，未综合多次预测值本身；`pre_sale_prediction` 与 `send_report` 不消费佐证/一致性；`deep_strategy.best_strategy` 孤立（D3，建议下游消费或明确标注为参考）。
- **改进建议**：增加「佐证份数 < 阈值则禁止生成对外预测」的闸门。

### 2.3 进程检测逻辑缺陷修复（客户重点要求）

- **根因**：三处独立实现的子串匹配（`pl5_process_manager.get_pl5_processes` 仅要求「命令行含项目根路径**或** `auto_scheduler_v8`」；`process_guardian` 7 标识符子串；`stop_pl5_processes` 同样逻辑）。任何在 PL5 目录临时运行的脚本、pytest、或命令行含 `auto_scheduler_v8` 子串的进程都会被杀。
- **新方案**（`src/utils/pl5_process_identity.py`，单一权威实现）：
  1. **PID 文件优先**：启动时写 `logs/pl5_runtime.pid`，停止时仅对其中 PID 终止，并**二次校验**该 PID 仍属本系统（防 PID 复用误杀）。
  2. **模块方式**：命令行精确为 `python -m src.app.auto_scheduler_v8`（解析 token + 要求 cwd/可执行文件在项目根下）。
  3. **脚本方式**：脚本参数必须解析到 `PROJECT_ROOT` 下的白名单入口（如 `prevent_sleep.py`/`auto_scheduler_v8.py`），他处同名脚本不误杀。
  4. **绝不**使用整行子串匹配。
- **验证**：13 个单元用例（含历史误杀场景：项目内临时脚本、pytest 含子串、他处同名模块、命令行含项目路径但非脚本、非 python 进程）全部通过。
- **影响面**：`stop_pl5_processes.py`、`pl5_process_manager.py`、`process_guardian.py`、以及 `start_daemon.bat`/`stop_service.bat` 内联匹配全部改为调用本模块。

## 七、启动脚本审计（客户需求三）

| 脚本 | 结论 |
|------|------|
| `start.bat` | 交互式入口；依赖检查用 `python` 直调，未用统一进程识别（仅用于预检，无杀伤，可接受）；版本标记 V11.0 |
| `start_daemon.bat` | 守护启动器；原内联双重进程匹配已替换为 `scripts\deploy\check_pl5_processes.py`；版本标记 V10.3（与 start.bat 不一致，建议统一到当前 V10.7） |
| `start_pl5_foreground.bat` / `start_pl5_reliable.bat` | 前台启动；无杀伤逻辑；版本标记分别为 V10.3 / V11.0 |
| `stop_service.bat` | 停止器；杀伤逻辑已统一到 `stop_pl5_processes.py`（安全）；验证步骤已用 `check_pl5_processes.py` |
| `start_sentinel.py` | 哨兵服务入口；依赖 `monitor.sentinel_service`，与进程识别解耦，无杀伤 |
| `scripts/deploy/check_pl5_processes.py` | **新增**，统一存在性检查（支持 `--expect-running`） |

**一致性结论**：杀伤逻辑已完全统一到单一模块；残留问题是版本号标记不一致（V10.3 / V11.0 混用），建议统一为实际版本 `V10.7`，并在各脚本顶部集中定义版本常量。

## 八、已实施修复清单（缺陷 → 代码映射）

| 缺陷 | 修复文件 | 关键改动 |
|------|----------|----------|
| B1 进程误杀 | `src/utils/pl5_process_identity.py`（新）、`stop_pl5_processes.py`、`pl5_process_manager.py`、`process_guardian.py`、`start_daemon.bat`、`stop_service.bat`、`check_pl5_processes.py`（新） | 统一严格识别 + PID 文件 + 二次校验 |
| B2/D1 证据键错位 | `auto_scheduler_v8.py:1349` | 一致性计算兼容 `verification_predictions` |
| B3/D2 状态误报 | `auto_scheduler_v8.py:2199` | 仅全成功记 `last_successful_run`，新增 `last_run_success`/`last_failed_tasks` |
| B4/D4 陈旧污染 | `auto_scheduler_v8.py` 新增 `_clear_stale_verification_files` | 新周期清理上轮 5 个证据文件 |
| B5 特征回退 OOM | `dynamic_validator.py:247/261` | 失败回退 `select_top=100` 安全上限 |

## 九、测试与验收

详见 [test_plan.md](./test_plan.md)。核心验收指标：
- **安全**：`stop_pl5_processes.py --dry-run` 在包含外部 python 进程的环境下，列杀列表**仅含**本系统进程。
- **功能**：D1 修复后，`_calculate_verification_consistency` 对含 `verification_predictions` 的输入能计入最终佐证。
- **性能**：特征选择失败回退不再产生 2000+ 特征全量训练。
- **兼容**：启动脚本在 Python 3.12/3.13 下均可执行，无硬编码路径。
