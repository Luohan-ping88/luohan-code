# PL5 排列五机器学习预测系统 — 全面代码审查与重构优化 SDD Spec v2.0

> **文档版本**: v2.0  
> **产出日期**: 2026-09-07  
> **状态**: 待评审  
> **审查基线**: git commit `4731478` (refactor: deep_learning 特征组去重 + 契约护栏)  
> **审查范围**: 5 大模块 / 232 个 Python 文件 / 103099 行代码  
> **审查方法**: code-review 7 维度框架（安全 / 性能 / 正确性 / 可维护性 / 测试 / 可访问性 / 文档）  
> **前置文档**: `PL5_系统全面重构优化_SDD_Spec.md` v1.0（2026-09-06，已过时）

---

## 1. 项目/功能概述

### 1.1 功能名称

PL5 系统全面代码审查与重构优化 v2.0（PL5 System-Wide Code Review & Refactoring v2.0）

### 1.2 一句话目标

基于 5 大模块并行代码审查发现的 242 项问题（Critical 25 / Major 88 / Minor 89 / Nitpick 40），系统化消除全部 Critical 和 Major 级别缺陷，将系统安全评分从当前水平提升至可部署标准，同时不改变 6 模型融合预测核心业务逻辑。

### 1.3 业务背景

PL5 是一个排列五彩票号码预测系统，基于 6 模型融合（Stacking + HMM + Copula + BSTS + Mamba + iTransformer），通过 16 步日循环流水线完成「数据采集 -> 特征工程 -> 模型训练 -> 融合预测 -> 邮件推送 -> 闭环反馈」全链路自动化。

**v1.0 Spec 已解决问题**（截至 2026-09-07，基于 git 提交历史确认）：

| v1.0 编号 | 问题 | 状态 |
|-----------|------|------|
| F-01 | train_test_split 注入顺序错误 | 已解决 |
| F-02 | 正则反向引用错误 | 已解决 |
| F-03 | ModelFileLock 空操作 | 已解决 |
| F-04 | 假修复验证通过 | 已解决 |
| L-01~L-04 | Ruff Lint 清理（F401/F841/F541/F811） | 已解决 |
| S-04 | SQL 查询参数化（knowledge_graph.py） | 已解决（含 nosec 注释） |
| S-06 | QQ 邮箱授权码迁移至 .env | 已解决 |
| Q-01 | LSTM 特征训练集预测泄漏 | 已解决 |
| Q-02 | 统一原子写入实现 | 已解决 |
| Q-06 第一批 | 宽泛异常捕获补留痕（7 处） | 已解决 |

**当前系统状态**（2026-09-07 审查基线）：

| 维度 | v1.0 基线 | 当前状态 | v2.0 目标 |
|------|-----------|----------|-----------|
| 健康评分 | 0/100 | 已显著改善 | >= 85/100 |
| Critical 缺陷 | 未分类 | 25 项 | 0 项 |
| Major 缺陷 | 未分类 | 88 项 | <= 10 项 |
| pickle RCE 漏洞 | 21 处 | 5 处（predictor.py / predictor_v9.py / engineer.py / orchestrator.py / auto_scheduler_v8.py） | 0 处 |
| 宽泛异常捕获 | ~963 处 | 已增量清零，存量仍多 | 存量 <= 200 |
| 随机种子控制 | 未识别 | 全模块 np.random 无种子（30+ 处） | 全部参数化 |
| 安全配置漏洞 | 26 个 | 11 个 Critical（API 层 + security 模块） | 0 个 |
| 测试覆盖率 | 0% | 部分覆盖（约 15%） | >= 60% |
| 代码重复 | 未识别 | 三套预测器重复 / 特征列排除 8+ 处 / 日循环时间线 2 处 | 消除关键重复 |

**核心矛盾**：v1.0 修复消除了阻断性 BUG 和 Lint 问题，但深层架构问题暴露——安全模块自身存在严重漏洞（密钥非持久化、API 认证缺陷）、随机种子全模块缺失导致不可复现、三套错误处理体系并存导致跨模块异常捕获失效、核心预测路径存在死代码（RL 训练永不触发、自适应权重恒为 False）。

---

## 2. 功能范围 In-Scope / Out-of-Scope

### 2.1 In-Scope — 本次需要实现的功能清单

#### Phase 1: Critical 安全修复（C-01 ~ C-25，共 25 项）

**1A. pickle 反序列化 RCE 消除（5 处）**

| 编号 | 修复项 | 涉及文件 | 行号 | 风险 |
|------|--------|----------|------|------|
| C-01 | predictor.py 裸 pickle.load 替换为 RestrictedUnpickler | src/core/models/predictor.py | 676 | RCE |
| C-02 | predictor_v9.py 裸 pickle.load 替换为 RestrictedUnpickler | src/core/models/predictor_v9.py | 596 | RCE |
| C-03 | engineer.py 三处 pickle.load 替换为安全反序列化 | src/core/features/engineer.py | 318/635/739 | RCE |
| C-04 | orchestrator.py pickle.load 替换为 JSON-only 持久化 | src/core/workflow/orchestrator.py | 241 | RCE |
| C-05 | auto_scheduler_v8.py pickle.load 替换为 SafeUnpickler | src/app/auto_scheduler_v8.py | 148 | RCE |

**1B. API 安全漏洞修复（5 处）**

| 编号 | 修复项 | 涉及文件 | 行号 | 风险 |
|------|--------|----------|------|------|
| C-06 | 登录端点改用请求体传递凭据（Pydantic Body 模型） | src/ai/api.py | 672-673 | 凭据泄露 |
| C-07 | 工具列表端点添加认证依赖 | src/ai/api.py | 745-776 | 信息泄露 |
| C-08 | 安全配置修改端点添加白名单验证 | src/ai/api.py | 1608-1610 | 安全绕过 |
| C-09 | JWT 密钥文件写入后设置 600 权限 | src/ai/api.py | 97 | 密钥泄露 |
| C-10 | 安全扫描端点限制 directory 参数为项目根目录 | src/ai/api.py | 1618-1633 | 信息泄露 |

**1C. 安全模块自身缺陷修复（3 处）**

| 编号 | 修复项 | 涉及文件 | 行号 | 风险 |
|------|--------|----------|------|------|
| C-11 | 删除重复的 VulnerabilityScanner 类定义（保留第二个实现） | src/ai/security.py | 1446-1638 | 死代码/行为不一致 |
| C-12 | SecretsManager 加密盐持久化到文件 | src/ai/security.py | 738-758 | 重启后密钥丢失 |
| C-13 | export/import 密钥改用 PBKDF2-HMAC-SHA256 派生 | src/ai/security.py | 896/923 | 弱加密 |

**1D. 预测核心逻辑缺陷修复（3 处）**

| 编号 | 修复项 | 涉及文件 | 行号 | 风险 |
|------|--------|----------|------|------|
| C-14 | RL 历史 _states_history/_rewards_history 填充逻辑修复 | src/core/models/enhanced_predictor.py | 840-841 | RL 训练路径死代码 |
| C-15 | 权重键 "bayesian" 统一为 "bsts" | src/core/models/enhanced_predictor.py | 3598/3686/3833 | BSTS 权重丢失 |
| C-16 | multi_feature_fusion.py hit=False 硬编码修复为实际命中判断 | src/core/models/multi_feature_fusion.py | 598 | 自适应权重失效 |

**1E. 错误处理与日志修复（4 处）**

| 编号 | 修复项 | 涉及文件 | 行号 | 风险 |
|------|--------|----------|------|------|
| C-17 | error_handler.py STRATEGYY 拼写错误修正 | src/core/utils/error_handler.py | 619 | 回退策略判断失效 |
| C-18 | unified_error_handler.py 删除模块级 basicConfig | src/core/utils/unified_error_handler.py | 13-15 | 全局日志配置覆盖 |
| C-19 | knowledge_graph.py 全文件 print 替换为 logging | src/core/knowledge_graph.py | 全文件 | 生产可观测性丧失 |
| C-20 | self_learning.py mk.get("direction") 修正为 "trend" | src/core/self_learning.py | 2649 | 知识简报趋势方向丢失 |

**1F. 其他 Critical 修复（5 处）**

| 编号 | 修复项 | 涉及文件 | 行号 | 风险 |
|------|--------|----------|------|------|
| C-21 | strategy_evaluator.py overall 分母改为累加实际 total_tests | src/core/strategy_evaluator.py | 590 | 命中率系统性低估 |
| C-22 | config.py 模块级目录创建延迟到显式调用 | src/core/config.py | 38-47 | 导入副作用 |
| C-23 | config.py 数据源 URL 从 HTTP 改为 HTTPS 或加内容校验 | src/core/config.py | 50-53 | MITM 篡改 |
| C-24 | application_tools.py HTML 导出启用 escape=True | src/tools/application_tools.py | 2782 | 存储型 XSS |
| C-25 | test_ai_system.py eval() 替换为 ast.literal_eval 或 numexpr | tests/test_ai_system.py | 61 | 任意代码执行 |

#### Phase 2: Major 缺陷修复（M-01 ~ M-88，共 88 项）

**2A. 安全加固（15 项）**

| 编号 | 修复项 | 涉及文件 |
|------|--------|----------|
| M-01 | api.py 错误响应不再泄露 str(e)，改用通用消息 | src/ai/api.py (1808/1877/2066/2233) |
| M-02 | api.py 移除 traceback.print_exc()，改用 logger.exception() | src/ai/api.py (1879/2068/2235) |
| M-03 | api.py 根路由返回最小化信息 | src/ai/api.py (595-606) |
| M-04 | api_layer.py API Key 比较改用 secrets.compare_digest | src/tools/api_layer.py (205) |
| M-05 | security.py _get_client_ip 从 HTTP 头提取而非 UDP socket | src/ai/security.py (1052) |
| M-06 | security.py SecurityAuditor._save_logs 改为追加写入 | src/ai/security.py (986) |
| M-07 | security.py scan_file_system 限制扫描范围 | src/ai/security.py (1919) |
| M-08 | security.py SQL 注入检测模式收紧（移除裸引号/分号匹配） | src/ai/security.py (299) |
| M-09 | security.py 命令注入检测模式收紧 | src/ai/security.py (363) |
| M-10 | security.py AntiDosProtection.requests 添加清理机制 | src/ai/security.py (1396) |
| M-11 | security.py sanitize_string 改用编码方式而非黑名单移除 | src/ai/security.py (166) |
| M-12 | application_tools.py HTML 导出 title 参数转义 | src/tools/application_tools.py (2764/2776) |
| M-13 | performance_monitor.py SMTP 凭证从环境变量获取 + 日志脱敏 | src/core/monitoring/performance_monitor.py (50) |
| M-14 | email_sender.py __main__ 块移除凭据占位符默认值 | src/app/email_sender.py (494) |
| M-15 | auto_scheduler_v8.py 报警邮件 HTML 内容转义 | src/app/auto_scheduler_v8.py (1284) |

**2B. 正确性修复（20 项）**

| 编号 | 修复项 | 涉及文件 |
|------|--------|----------|
| M-16 | enhanced_predictor.py _thompson_weight_params 改用 .get() 防御 | enhanced_predictor.py (3837) |
| M-17 | enhanced_predictor.py _build_rl_state model_idx_map 扩展到 6 模型 | enhanced_predictor.py (2914) |
| M-18 | enhanced_predictor.py save_models 重试循环清理 temp 文件 | enhanced_predictor.py (4086) |
| M-19 | enhanced_predictor.py 裸 except Exception 补留痕（4 处） | enhanced_predictor.py (1387/2552/2686/2806) |
| M-20 | advanced_sequence.py 裸 except Exception 补留痕（16 处） | advanced_sequence.py (174/269/322/347/365/387/415/563/598/648/812/878/1059/1127/2051) |
| M-21 | self_learning.py should_trigger_retrain 删除死调用 L1177 | self_learning.py (1177) |
| M-22 | self_learning.py current_acc < 0.15 旧阈值更新为新口径 | self_learning.py (1062) |
| M-23 | auto_scheduler_v8.py tuple 成功判定逻辑修复 | auto_scheduler_v8.py (6582) |
| M-24 | analyze_and_send.py 期号推算统一使用 compute_next_period | analyze_and_send.py (527) |
| M-25 | main.py check_environment 返回实际检查结果 | main.py (28-59) |
| M-26 | pl5_intelligent_system.py 虚假指标 precision=recall=f1=accuracy 修复 | pl5_intelligent_system.py (239-251) |
| M-27 | intelligent_scheduler_integration.py HYBRID 模式改用确定性哈希 | intelligent_scheduler_integration.py (117) |
| M-28 | errors.py _get_uniform_prediction 固定输出修复 | errors.py (565-578) |
| M-29 | errors.py handle_network_failure import requests 移到文件顶部 | errors.py (600-609) |
| M-30 | unified_error_handler.py _convert_to_pl5_error import requests 修复 | unified_error_handler.py (442) |
| M-31 | continuous_review.py 候选规则分位-操作符映射修正 | continuous_review.py (693) |
| M-32 | continuous_review.py 删除死代码 np.array 未赋值行 | continuous_review.py (682) |
| M-33 | strategy_evaluator.py evaluate_all_strategies 消除全量特征计算浪费 | strategy_evaluator.py (850-854) |
| M-34 | collector.py period 排序改为数值排序 | collector.py (477) |
| M-35 | validator.py period min_value/max_value 检查实现 | validator.py (64-76) |

**2C. 性能优化（12 项）**

| 编号 | 修复项 | 涉及文件 |
|------|--------|----------|
| M-36 | self_learning.py mann_kendall_test O(n^2) 向量化 | self_learning.py (883-889) |
| M-37 | engineer.py 4 个逐行循环函数向量化 | engineer.py (1378/1424/1447/1478) |
| M-38 | engineer.py LSTM 模型训练添加缓存机制 | engineer.py (1524-1540) |
| M-39 | experience_replay.py _read_jsonl 改为分页/惰性迭代 | experience_replay.py (220/278/530/562) |
| M-40 | knowledge_graph.py _ingest_drifts 循环外加载 JSON | knowledge_graph.py (536-549) |
| M-41 | strategy_evaluator.py 回测迭代 INFO 日志改 DEBUG | strategy_evaluator.py (712) |
| M-42 | performance.py RateLimiter 改用 deque | performance.py (514) |
| M-43 | performance.py RateLimiter.wait() 改用 Condition | performance.py (523) |
| M-44 | performance.py PerformanceMonitor 支持嵌套监控 | performance.py (546) |
| M-45 | orchestrator.py execution_history 添加上限 | src/tools/orchestrator.py (432) |
| M-46 | multi_feature_fusion.py performance_history 添加窗口限制 | multi_feature_fusion.py (43-56) |
| M-47 | continuous_review.py not in 改用索引集合 | continuous_review.py (747) |

**2D. 可维护性与架构（25 项）**

| 编号 | 修复项 | 涉及文件 |
|------|--------|----------|
| M-48 | 三套错误类体系统一为单一模块 | error_handler.py / errors.py / unified_error_handler.py |
| M-49 | auto_scheduler_v8.py 特征列排除列表提取为模块常量 | auto_scheduler_v8.py (5135-5670 等 8+ 处) |
| M-50 | analyze_and_send.py 870 行函数拆分 | analyze_and_send.py (164-1032) |
| M-51 | auto_scheduler_v8.py 6731 行按职责拆分 | auto_scheduler_v8.py |
| M-52 | email_sender.py 300 行内联 HTML 模板外置 | email_sender.py (123-488) |
| M-53 | pl5_intelligent_system.py 废弃文件替换为转发脚本 | pl5_intelligent_system.py |
| M-54 | predictor.py / predictor_v9.py / enhanced_predictor.py 重复子模型提取到 base_models.py | models/ 全部 |
| M-55 | api.py 日循环时间线代码提取公共函数 | api.py (1900-2238) |
| M-56 | self_learning.py L1310 非原子写改用 atomic_write | self_learning.py (1310) |
| M-57 | experience_replay.py 非原子写改用 atomic_write | experience_replay.py (451/500) |
| M-58 | auto_feature_learner.py 非原子写改用 atomic_write | auto_feature_learner.py (150/442) |
| M-59 | strategy_evaluator.py save_evaluation_feedback 改用 atomic_write_json | strategy_evaluator.py (382) |
| M-60 | signal_gate.py 硬编码相对路径替换为 config 路径常量 | signal_gate.py (297/335/362) |
| M-61 | knowledge_graph.py 全文件 print 替换为 logger（与 C-19 合并执行） | knowledge_graph.py |
| M-62 | knowledge_graph.py _ingest_suggestions 子串匹配改用结构化字段 | knowledge_graph.py (598) |
| M-63 | feedback_learning.py __init__ 改为依赖注入 | feedback_learning.py (34-36) |
| M-64 | feedback_learning.py 中文字符串解析改为结构化字段 | feedback_learning.py (383/805) |
| M-65 | auto_feature_learner.py pd.concat 长度不匹配修复 | auto_feature_learner.py (396) |
| M-66 | auto_feature_learner.py 置换检验早停策略调整 | auto_feature_learner.py (336) |
| M-67 | mamba_predictor.py 所有权重矩阵初始化参数化种子 | mamba_predictor.py (60-275) |
| M-68 | advanced_sequence.py HMM/Copula 采样参数化种子 | advanced_sequence.py (210/986/1000/1022/1030) |
| M-69 | enhanced_predictor.py _get_bayesian_weights_with_uncertainty 参数化种子 | enhanced_predictor.py (3840) |
| M-70 | config.py DATA_SOURCES HTTP 改 HTTPS（与 C-23 合并） | config.py (50) |
| M-71 | config.py setup_logging 添加 DeprecationWarning | config.py (80) |
| M-72 | infrastructure.py print 替换为 logger | infrastructure.py (181) |
| M-73 | errors.py ConfigSafeLoader 默认权重更新 | errors.py (347-354) |
| M-74 | alerting.py hash() 替换为 hashlib.md5 | alerting.py (34) |
| M-75 | performance_monitor.py 基线更新频率修正 | performance_monitor.py (108) |
| M-76 | orchestrator.py DATA_FETCH_TIME 与 TASK_SCHEDULED_TIMES 统一 | workflow/orchestrator.py (14/18) |
| M-77 | async_support.py 优先级队列老化机制 | async_support.py |
| M-78 | orchestrator.py 条件函数异常区分记录 | tools/orchestrator.py (876/1023) |
| M-79 | mamba_predictor.py NaN/Inf 检查 | mamba_predictor.py |
| M-80 | engineer.py _add_granger_features 重命名或实现真正格兰杰检验 | engineer.py (1187) |
| M-81 | engineer.py pd.DataFrame(centroids) 死代码删除 | engineer.py (1978) |
| M-82 | engineer.py basic_cols DRY 提取为常量 | engineer.py (2578/2602) |
| M-83 | pl5_launcher.py venv 路径硬编码改用 sys.executable | pl5_launcher.py (44) |
| M-84 | api.py RateLimitMiddleware 添加锁保护 | api.py (207-331) |
| M-85 | api.py import asyncio 移到文件顶部 | api.py (1539) |
| M-86 | api.py 死代码 line.lower()/task_name.lower() 修复 | api.py (1387/2001) |
| M-87 | error_handler.py retry_with_exponential_backoff last_good 返回时告警 | error_handler.py (730) |
| M-88 | infrastructure.py 数值列类型转换逻辑修复 | infrastructure.py (176-177) |

**2E. 测试覆盖补充（16 项）**

| 编号 | 修复项 | 涉及文件 |
|------|--------|----------|
| T-01 | enhanced_predictor.py 补充 fit/predict/reward 计算单元测试 | tests/unit/test_enhanced_predictor.py（新建） |
| T-02 | advanced_sequence.py 补充 HMM/Copula/BSTS 单元测试 | tests/unit/test_advanced_sequence.py（新建） |
| T-03 | mamba_predictor.py 补充 SSM 核心单元测试 | tests/unit/test_mamba_predictor.py（新建） |
| T-04 | multi_feature_fusion.py 补充自适应权重单元测试 | tests/unit/test_multi_feature_fusion.py（新建） |
| T-05 | security.py 补充输入验证/权限/密钥管理单元测试 | tests/unit/test_security.py（新建） |
| T-06 | api.py 补充认证/工具执行/安全配置单元测试 | tests/unit/test_api.py（新建） |
| T-07 | auto_feature_learner.py 补充三重门控逻辑测试 | tests/unit/test_auto_feature_learner.py（新建） |
| T-08 | knowledge_graph.py 补充摄取/查询/置换检验测试 | tests/unit/test_knowledge_graph.py（新建） |
| T-09 | experience_replay.py 补充 Wilson 区间/merit 聚合测试 | tests/unit/test_experience_replay.py（新建） |
| T-10 | feedback_learning.py 补充策略性能/8码优化测试 | tests/unit/test_feedback_learning.py（新建） |
| T-11 | self_learning.py 补充 MK 检验/参数护栏测试 | tests/unit/test_self_learning.py（新建/扩展） |
| T-12 | strategy_evaluator.py 补充回测/策略评估测试 | tests/unit/test_strategy_evaluator.py（新建） |
| T-13 | orchestrator.py 补充工作流执行/条件分支测试 | tests/unit/test_workflow_orchestrator.py（新建） |
| T-14 | signal_gate.py 补充 FDR/置换检验测试 | tests/unit/test_signal_gate.py（新建） |
| T-15 | continuous_review.py 补充 FDR-BH/置换零分布测试 | tests/unit/test_continuous_review.py（新建） |
| T-16 | collector.py 补充数据采集/降级/缓存测试 | tests/unit/test_collector.py（新建/扩展） |

#### Phase 3: Minor 缺陷修复（89 项）

按模块分组，每组按维度归类。Minor 级问题不阻塞合并，但影响长期可维护性。包括但不限于：

- **安全**：validate_float 接受 bool（security.py）、validate_url 正则过宽（security.py）、IPv6 不支持压缩表示法（security.py）
- **性能**：_compute_data_hash 逐列低效（engineer.py）、缓存双重复制（engineer.py）、neighbors N+1 查询（knowledge_graph.py）、cpu_percent 阻塞（performance_monitor.py）
- **正确性**：浮点精确比较 p[d]==0.0（signal_gate.py）、shift(-1) 末行 NaN（engine.py）、regime_router WEAK_SIGNAL 边界（regime_router.py）、datetime.utcnow() 弃用（api.py）
- **可维护性**：路径推导 4 级 parent（5 处）、魔法数字密集（20+ 处）、print 替代 logger（6 处）、缺类型标注（全模块）
- **测试**：测试覆盖不足（多个模块仅 3-10 个测试函数）、np.random.seed 全局种子（test_predictor.py）

#### Phase 4: Nitpick 清理（40 项）

代码风格、命名建议、文档补全等。包括但不限于：

- 模块级 docstring 补全（advanced_sequence.py 等）
- 函数长度超 80 行拆分（_fuse_strategies_cross_window 等）
- lambda 包装静态方法改直接引用（application_tools.py）
- _wilson 返回类型标注（experience_repair.py）
- 格式异常空行修正（continuous_review.py）
- _match 死参数删除（experience_replay.py）

### 2.2 Out-of-Scope — 明确列出本次不实现的内容

| 编号 | 排除项 | 排除理由 |
|------|--------|----------|
| X-01 | 新增预测模型或替换现有模型 | 不改业务逻辑，融合策略经四重门验证 |
| X-02 | 修改 6 模型融合权重或融合策略 | 权重调整需独立科研流程 |
| X-03 | 更换数据源（17500.cn） | 数据采集逻辑正常 |
| X-04 | 前端仪表盘重构 | 前端非核心路径 |
| X-05 | Docker/CI-CD 流水线改造 | CI 配置已存在且可用 |
| X-06 | 数据库迁移（SQLite -> PostgreSQL） | 知识图谱 SQLite 满足需求 |
| X-07 | 深度模型推理确定性指纹机制变更 | 已有 DEEP_MODEL_CODE_VERSION 机制 |
| X-08 | 知识图谱 Schema 变更 | 属性图结构稳定 |
| X-09 | 新增 Feature Flag 系统 | 当前配置管理足够 |
| X-10 | pl5_daily.py 隐身启动机制完全移除 | 跨工作区进程扫描器仍存在 |
| X-11 | RL（强化学习）模块功能扩展 | C-14 仅修复历史填充，不扩展 RL 能力 |
| X-12 | AI API 服务功能扩展或重构 | 仅修复安全漏洞，不扩展功能 |
| X-13 | 性能基准测试自动化 | 属于后续迭代 |
| X-14 | pl5_intelligent_system.py 完全删除 | 仅替换为转发脚本，保留兜底能力 |

---

## 3. 需求与行为规约

### 3.1 主流程

系统优化主流程按优先级串行推进，每个 Phase 完成后执行验证门控：

```
Phase 1: Critical 安全修复（C-01 ~ C-25）
  |
  +-- 1A. pickle RCE 消除（C-01 ~ C-05）   -- 可并行，5 个文件独立
  +-- 1B. API 安全漏洞（C-06 ~ C-10）       -- 可并行，均在 api.py
  +-- 1C. 安全模块缺陷（C-11 ~ C-13）       -- 串行，均在 security.py
  +-- 1D. 预测核心逻辑（C-14 ~ C-16）       -- 可并行，3 个文件独立
  +-- 1E. 错误处理与日志（C-17 ~ C-20）     -- 可并行，4 个文件独立
  +-- 1F. 其他 Critical（C-21 ~ C-25）      -- 可并行，5 个文件独立
  |
  +-- Gate 1  验证: ruff check + pytest + bandit + grep -r "pickle.load"
              ----------------------------------------------------------------
Phase 2: Major 缺陷修复（M-01 ~ M-88）
  |
  +-- 2A. 安全加固（M-01 ~ M-15）           -- 可并行
  +-- 2B. 正确性修复（M-16 ~ M-35）          -- 可并行
  +-- 2C. 性能优化（M-36 ~ M-47）            -- 可并行
  +-- 2D. 可维护性与架构（M-48 ~ M-88）      -- 部分串行（M-48 统一错误类需先做）
  +-- 2E. 测试覆盖（T-01 ~ T-16）            -- 可并行，各模块独立
  |
  +-- Gate 2  验证: ruff check + pytest >= 60% + bandit + 人工抽查
              ----------------------------------------------------------------
Phase 3: Minor 缺陷修复（89 项）
  |
  +-- 按模块分组并行推进
  |
  +-- Gate 3  验证: ruff check + pytest >= 60% + 代码审查
              ----------------------------------------------------------------
Phase 4: Nitpick 清理（40 项）
  |
  +-- 批量自动化处理 + 人工微调
  |
  +-- Gate 4  验证: ruff check 0 + pytest >= 60% + 最终审查
```

### 3.2 分支场景 / 异常边界场景

| 场景 | 触发条件 | 预期行为 |
|------|----------|----------|
| 旧 pkl 模型文件加载 | RestrictedUnpickler 遇到白名单外类 | 拒绝加载并记录安全日志，提示用户重新训练模型 |
| SecretsManager 盐文件缺失 | 首次启动或文件被删除 | 生成新盐并持久化，记录 warning 日志 |
| 安全配置修改请求含非法键 | update_security_config 收到非白名单键 | 拒绝该键并返回 400 + 合法键列表 |
| RL 历史填充后数据为空 | _states_history 长度为 0 | fit_rl_online 提前返回，记录 info 日志 |
| 权重键映射后 BSTS 缺失 | adjust_weights_by_history 后无 "bsts" 键 | 使用 DEFAULT_WEIGHTS["bsts"] 兜底 |
| hit 判断逻辑数据不足 | prediction_archive 中无对应期号 | hit=False，记录 warning，不中断流程 |
| overall total_tests 为 0 | 所有位置 total_tests 均为 0 | 命中率返回 0.0 而非除零异常 |
| config.py 被导入但目录不可创建 | 只读文件系统或权限不足 | 记录 warning，不抛异常，延迟到运行时按需创建 |
| 数据源 HTTPS 不可用 | 服务器不支持 HTTPS | 回退到 HTTP + 内容校验（MD5 hash 比对） |
| 重复请求安全扫描 | 同一 directory 在 60s 内重复请求 | 返回缓存结果而非重新扫描 |

### 3.3 输入定义

| 输入项 | 类型 | 必填 | 说明 | 示例 |
|--------|------|------|------|------|
| 审查发现清单 | List[Dict] | 是 | 242 项问题，每项含编号/文件/行号/级别/维度/描述/建议 | `[{"id":"C-01","file":"predictor.py","line":676,"level":"Critical",...}]` |
| 项目根路径 | str | 是 | PL5 项目根目录绝对路径 | `F:\PL5` |
| git 基线 commit | str | 是 | 审查基线版本 | `4731478` |
| ruff 配置 | file | 是 | ruff.toml 规则配置 | `F:\PL5\ruff.toml` |
| bandit 配置 | file | 是 | .bandit.yaml 安全扫描配置 | `F:\PL5\.bandit.yaml` |
| pytest 配置 | file | 是 | pytest.ini 测试配置 | `F:\PL5\pytest.ini` |

### 3.4 输出定义

| 输出项 | 类型 | 说明 | 示例 |
|--------|------|------|------|
| SDD Spec 文档 | .md | 本文档，8 部分结构 + 疑问清单 | `PL5_全面代码审查_SDD_Spec_v2.md` |
| 修复后代码 | .py | 在现有源文件上增量修改 | `src/core/models/predictor.py`（修改后） |
| 验证报告 | .md | 每个 Gate 的验证结果记录 | `docs/audit/gate_verification_v2.md` |
| 新增测试文件 | .py | T-01 ~ T-16 对应的测试文件 | `tests/unit/test_security.py` |

---

## 4. 架构 & 技术约束

### 4.1 技术栈

| 层 | 技术 | 版本 | 状态 |
|----|------|------|------|
| 语言 | Python | 3.12+ | 已确认 |
| ML 框架 | scikit-learn | requirements-lock.txt 锁定 | 已确认 |
| 深度学习 | PyTorch / Keras | 可选依赖 | 已确认 |
| 数据处理 | pandas / numpy | requirements-lock.txt 锁定 | 已确认 |
| Web 框架 | FastAPI / Uvicorn | requirements.txt | 已确认 |
| 数据库 | SQLite3（知识图谱） | Python 内置 | 已确认 |
| 配置 | YAML + JSON | pyyaml | 已确认 |
| Lint | ruff | ruff.toml | 已确认 |
| 安全扫描 | bandit | .bandit.yaml | 已确认 |
| 测试 | pytest | pytest.ini | 已确认 |
| 容器化 | Docker / docker-compose | Dockerfile | 已确认 |

### 4.2 数据库 / 存储

| 存储 | 用途 | 访问方式 | 约束 |
|------|------|----------|------|
| SQLite | 知识图谱（nodes/edges/properties） | sqlite3.connect | 添加 check_same_thread=False |
| JSONL | 经验回放 merit_ledger | _read_jsonl | 改为分页迭代，限制内存 |
| .pkl | 模型序列化 | pickle/joblib | 全部改用 RestrictedUnpickler |
| .json | 配置/状态/决策历史 | json.load/dump | 统一使用 atomic_write_json |
| .txt | 原始数据（pl5_history.txt） | 文件 I/O | 保持不变 |

### 4.3 外部依赖

| 依赖 | 用途 | 约束 |
|------|------|------|
| 17500.cn | 数据源 | URL 改 HTTPS 或加内容校验 |
| smtp.qq.com | 邮件推送 | 凭证从 .env 读取，不从配置文件读取 |
| HuggingFace | 模型下载 | 本地缓存 + 哈希校验 |
| Google DNS (8.8.8.8) | _get_client_ip 获取本机 IP | 移除此方法，改从 HTTP 头提取 |

### 4.4 编码约束

| 约束 | 规则 | 理由 |
|------|------|------|
| 目录 | 修改在现有 src/ 结构上进行，不新建顶层目录 | 增量修改原则 |
| 命名 | 函数/变量用 snake_case，类用 PascalCase，常量用 UPPER_SNAKE | PEP 8 |
| 禁止项 | 禁止裸 pickle.load/pickle.dump | 安全 |
| 禁止项 | 禁止 eval()/exec() | 安全 |
| 禁止项 | 禁止 except Exception 无留痕吞异常 | 可观测性 |
| 禁止项 | 禁止全局 np.random 无种子 | 可复现性 |
| 禁止项 | 禁止 print() 替代 logger | 日志规范 |
| 禁止项 | 禁止模块级 basicConfig | 日志配置隔离 |
| 禁止项 | 禁止 f-string 直接插入 HTML | XSS 防护 |
| 禁止项 | 禁止 `!=` 比较 API Key/密码/令牌 | 时序攻击防护 |
| 性能 | 单函数不超过 200 行，圈复杂度不超过 15 | 可维护性 |
| 性能 | O(n^2) 以上循环必须有注释说明或向量化 | 性能 |
| 安全 | 文件操作使用 atomic_write/atomic_replace | 数据完整性 |
| 安全 | 文件权限敏感文件设置 0o600 | 密钥保护 |

---

## 5. 已做出的关键技术决策

| 编号 | 决策项 | 决策 | 理由 | 状态 |
|------|--------|------|------|------|
| D-01 | pickle 反序列化方案 | 全部替换为 RestrictedUnpickler 白名单机制 | enhanced_predictor.py 已有 SafeUnpickler 实现，复用而非引入 joblib | 已确认 |
| D-02 | 工作流状态持久化 | 从 pickle 迁移到 JSON-only | orchestrator.py 已有 JSON 读取逻辑（L233-234），移除 pickle 路径 | 已确认 |
| D-03 | SecretsManager 密钥持久化 | 盐持久化到 config/.secrets_salt 文件（权限 600） | 比环境变量更灵活，不依赖运维配置 | 已确认 |
| D-04 | 密钥导出/导入加密 | PBKDF2-HMAC-SHA256（100000 次迭代）+ 随机盐 | 替代裸 SHA-256，抗暴力破解 | 已确认 |
| D-05 | 登录认证方式 | Pydantic Body 模型传递凭据 | FastAPI 最佳实践，凭据不暴露在 URL | 已确认 |
| D-06 | API Key 比较 | secrets.compare_digest | 常量时间比较，防时序攻击 | 已确认 |
| D-07 | 错误类体系统一 | 以 error_handler.py 的 PL5BaseError 为基类，errors.py 和 unified_error_handler.py 标记 deprecated 并 re-export | error_handler.py 功能最完整（熔断器/恢复管理器） | 待确认 |
| D-08 | 随机种子策略 | 全模块注入 `rng = np.random.default_rng(seed)`，seed 从 ModelConfig 读取 | 可复现性，不引入全局种子污染 | 已确认 |
| D-09 | RL 历史填充 | 在 update_with_feedback 中 append _build_rl_state() 和 total_reward | 最小改动修复，不改变 RL 算法逻辑 | 已确认 |
| D-10 | 权重键统一 | 全部使用 "bsts" 键，移除 "bayesian" 别名 | 与 DEFAULT_WEIGHTS 对齐 | 已确认 |
| D-11 | knowledge_graph 日志 | 添加 `logger = logging.getLogger(__name__)`，全文件 print 替换 | 与项目统一日志规范对齐 | 已确认 |
| D-12 | config.py 目录创建 | 延迟到 `init_dirs()` 显式调用 | 消除导入副作用 | 已确认 |
| D-13 | HTML 转义 | pandas to_html 使用 escape=True（默认值） | 消除 XSS | 已确认 |
| D-14 | pl5_intelligent_system.py 处置 | 替换为 3 行转发脚本指向 pl5_daily.py | 保留兜底能力，消除 562 行废弃代码 | 待确认 |
| D-15 | auto_scheduler_v8.py 拆分 | 按职责拆分为 scheduler_core.py / task_handlers/ / strategy_fusion.py / verification.py | 消除 6731 行单文件，降低回归风险 | 待确认 |

---

## 6. 任务拆解

### Task-01: pickle RCE 消除（C-01 ~ C-05）

| 属性 | 值 |
|------|-----|
| 职责 | 替换 5 处裸 pickle.load 为 RestrictedUnpickler 或 JSON |
| 目标文件 | predictor.py, predictor_v9.py, engineer.py, workflow/orchestrator.py, auto_scheduler_v8.py |
| 前置依赖 | 无 |
| 并行度 | 可与其他 Task 并行 |
| 预计工时 | 2h |

### Task-02: API 安全漏洞修复（C-06 ~ C-10）

| 属性 | 值 |
|------|-----|
| 职责 | 修复 api.py 的 5 个 Critical 安全漏洞 |
| 目标文件 | src/ai/api.py |
| 前置依赖 | 无 |
| 并行度 | 可与其他 Task 并行（文件不重叠） |
| 预计工时 | 3h |

### Task-03: 安全模块缺陷修复（C-11 ~ C-13）

| 属性 | 值 |
|------|-----|
| 职责 | 修复 security.py 的 3 个 Critical 缺陷 |
| 目标文件 | src/ai/security.py |
| 前置依赖 | 无 |
| 并行度 | 可与 Task-01/02 并行（文件不重叠） |
| 预计工时 | 3h |

### Task-04: 预测核心逻辑修复（C-14 ~ C-16）

| 属性 | 值 |
|------|-----|
| 职责 | 修复 RL 历史填充、权重键统一、hit 硬编码 |
| 目标文件 | enhanced_predictor.py, multi_feature_fusion.py |
| 前置依赖 | 无 |
| 并行度 | 可与其他 Task 并行 |
| 预计工时 | 4h |

### Task-05: 错误处理与日志修复（C-17 ~ C-20）

| 属性 | 值 |
|------|-----|
| 职责 | 修复拼写错误、basicConfig、knowledge_graph 日志、属性名错误 |
| 目标文件 | error_handler.py, unified_error_handler.py, knowledge_graph.py, self_learning.py |
| 前置依赖 | 无 |
| 并行度 | 可与其他 Task 并行 |
| 预计工时 | 3h |

### Task-06: 其他 Critical 修复（C-21 ~ C-25）

| 属性 | 值 |
|------|-----|
| 职责 | 修复 strategy_evaluator 分母、config 目录副作用、HTTP URL、HTML XSS、eval() |
| 目标文件 | strategy_evaluator.py, config.py, application_tools.py, test_ai_system.py |
| 前置依赖 | 无 |
| 并行度 | 可与其他 Task 并行 |
| 预计工时 | 3h |

### Task-07: 安全加固（M-01 ~ M-15）

| 属性 | 值 |
|------|-----|
| 职责 | 15 项 Major 安全加固 |
| 目标文件 | api.py, api_layer.py, security.py, application_tools.py, performance_monitor.py, email_sender.py, auto_scheduler_v8.py |
| 前置依赖 | Task-02, Task-03（同文件修改需协调） |
| 并行度 | 跨文件可并行，同文件串行 |
| 预计工时 | 6h |

### Task-08: 正确性修复（M-16 ~ M-35）

| 属性 | 值 |
|------|-----|
| 职责 | 20 项 Major 正确性修复 |
| 目标文件 | enhanced_predictor.py, advanced_sequence.py, self_learning.py, auto_scheduler_v8.py, analyze_and_send.py, main.py, pl5_intelligent_system.py, intelligent_scheduler_integration.py, errors.py, unified_error_handler.py, continuous_review.py, strategy_evaluator.py, collector.py, validator.py |
| 前置依赖 | Task-04, Task-05（同文件修改需协调） |
| 并行度 | 跨文件可并行，同文件串行 |
| 预计工时 | 8h |

### Task-09: 性能优化（M-36 ~ M-47）

| 属性 | 值 |
|------|-----|
| 职责 | 12 项 Major 性能优化 |
| 目标文件 | self_learning.py, engineer.py, experience_replay.py, knowledge_graph.py, strategy_evaluator.py, performance.py, orchestrator.py, multi_feature_fusion.py, continuous_review.py |
| 前置依赖 | Task-05, Task-08（同文件修改需协调） |
| 并行度 | 跨文件可并行，同文件串行 |
| 预计工时 | 6h |

### Task-10: 可维护性与架构（M-48 ~ M-88）

| 属性 | 值 |
|------|-----|
| 职责 | 41 项 Major 可维护性与架构改进 |
| 目标文件 | 全模块（按子任务分批） |
| 前置依赖 | M-48（统一错误类）必须先做，其余可并行 |
| 并行度 | 子任务间可并行 |
| 预计工时 | 16h |

### Task-11: 测试覆盖补充（T-01 ~ T-16）

| 属性 | 值 |
|------|-----|
| 职责 | 新建 16 个测试文件，覆盖核心模块 |
| 目标文件 | tests/unit/ 下 16 个新文件 |
| 前置依赖 | Task-04 ~ Task-10（被测代码需先修复） |
| 并行度 | 16 个文件可全并行 |
| 预计工时 | 12h |

### Task-12: Minor + Nitpick 批量清理（Phase 3 + 4）

| 属性 | 值 |
|------|-----|
| 职责 | 89 项 Minor + 40 项 Nitpick 修复 |
| 目标文件 | 全模块 |
| 前置依赖 | Phase 1 + Phase 2 完成 |
| 并行度 | 按模块分组并行 |
| 预计工时 | 8h |

### 任务依赖关系图

```
Task-01 (pickle)     ---\
Task-02 (API安全)    ----+---> Gate 1 --+--> Task-07 (安全加固)
Task-03 (安全模块)   ----/               |
Task-04 (预测逻辑)   ----\              +--> Task-08 (正确性)
Task-05 (错误日志)   -----+---> Gate 1 --+--> Task-09 (性能)
Task-06 (其他Crit)   ----/              |
                                         +--> Task-10 (架构) -- M-48 先行
                                         |
                                         +--> Task-11 (测试) -- 依赖 T4~T10
                                         |
                                         +--> Task-12 (Minor+Nit) -- 依赖 Phase 1+2
                                         |
                                    Gate 2 --> Gate 3 --> Gate 4
```

---

## 7. 验收标准

### Phase 1 验收（Gate 1）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-01 | pickle.load 零残留 | `grep -rn "pickle\.load" src/ --exclude="*safe*"` | 0 匹配（RestrictedUnpickler/SafeUnpickler 除外） |
| V-02 | pickle.dump 零残留 | `grep -rn "pickle\.dump" src/` | 0 匹配（或替换为 joblib.dump） |
| V-03 | API 登录凭据不在 URL | 检查 api.py login 端点参数标注 | 使用 Body() 或 Pydantic 模型 |
| V-04 | 工具列表需认证 | 检查 api.py list_tools 端点 | 有 Depends(get_current_user) |
| V-05 | 安全配置白名单验证 | 检查 update_security_config | 仅允许预定义键 |
| V-06 | JWT 密钥文件权限 | 检查 key_file.chmod | 0o600 |
| V-07 | VulnerabilityScanner 无重复定义 | `grep -n "class VulnerabilityScanner" security.py` | 1 匹配 |
| V-08 | SecretsManager 盐持久化 | 检查盐文件存在且可读 | config/.secrets_salt 存在 |
| V-09 | RL 历史可填充 | 单元测试：调用 update_with_feedback 后 _states_history 非空 | len > 0 |
| V-10 | 权重键全部为 "bsts" | `grep -rn '"bayesian"' src/core/models/` | 0 匹配（注释除外） |
| V-11 | hit 逻辑实现实际判断 | 单元测试：提供命中数据后 hit=True | 通过 |
| V-12 | STRATEGYY 拼写修正 | `grep -rn "STRATEGYY" src/` | 0 匹配 |
| V-13 | 无模块级 basicConfig | `grep -n "basicConfig" src/core/utils/unified_error_handler.py` | 0 匹配 |
| V-14 | knowledge_graph 使用 logger | `grep -n "print(" src/core/knowledge_graph.py` | 0 匹配（demo 除外） |
| V-15 | mk.get("trend") 修正 | `grep -n "direction" src/core/self_learning.py` | 0 匹配（注释除外） |
| V-16 | overall 分母累加实际值 | 单元测试：部分位置跳过后命中率正确 | 通过 |
| V-17 | config.py 无模块级目录创建 | 检查模块级代码无 mkdir 调用 | 0 匹配 |
| V-18 | HTML 导出 escape=True | 检查 to_html 调用 | escape=True 或未传（默认） |
| V-19 | test 中无 eval() | `grep -rn "eval(" tests/` | 0 匹配（ast.literal_eval 除外） |
| V-20 | bandit High 级问题清零 | `bandit -r src/ -c .bandit.yaml` | 0 High |

### Phase 2 验收（Gate 2）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-21 | ruff check 零问题 | `ruff check src/ scripts/ tests/` | 0 issues |
| V-22 | pytest 通过率 >= 60% | `pytest tests/ -v --tb=short` | pass / (pass+fail) >= 60% |
| V-23 | pytest 无 error | `pytest tests/ --tb=line` | 0 errors |
| V-24 | 裸 except Exception 增量为零 | git diff 检查新增代码 | 0 新增 |
| V-25 | np.random 全局调用清零 | `grep -rn "np\.random\.\(rand\|randn\|choice\|shuffle\|seed\)" src/` | 0 匹配（或注释说明） |
| V-26 | API 错误响应不泄露内部信息 | 检查 except 块返回值 | 无 str(e) / traceback |
| V-27 | API Key 比较使用 compare_digest | 检查 api_layer.py | secrets.compare_digest |
| V-28 | 三套错误类统一 | 检查 errors.py / unified_error_handler.py | 标记 deprecated + re-export |
| V-29 | 16 个新测试文件存在 | `ls tests/unit/test_*.py` | >= 16 个新文件 |
| V-30 | 经验回放分页迭代 | 单元测试：大量记录不 OOM | 通过 |

### Phase 3+4 验收（Gate 3+4）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-31 | Minor 修复完成率 >= 80% | 逐条核对 | 89 项中完成 >= 71 项 |
| V-32 | Nitpick 修复完成率 >= 60% | 逐条核对 | 40 项中完成 >= 24 项 |
| V-33 | 全模块无 print 替代 logger | `grep -rn "print(" src/ --include="*.py"` | 0 匹配（__main__ demo 除外） |
| V-34 | 全模块无 4 级 parent 路径推导 | `grep -rn "parent\.parent\.parent\.parent" src/` | 0 匹配 |
| V-35 | 测试通过率 >= 60% | `pytest tests/` | pass / total >= 60% |

### 代码质量验收（全阶段通用）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-36 | 无新增 Critical/Major 问题 | Phase 完成后重新审查 | 0 新增 |
| V-37 | 6 模型融合预测结果不变 | 修改前后对比预测输出 | top_k 集合差异 <= 1（允许种子变化导致的微调） |
| V-38 | 日循环可完整执行 | `python pl5_daily.py --dry-run` | 16 步全部完成 |
| V-39 | git diff 可审查 | 所有修改有清晰 commit message | 每个修复独立 commit 或按 Task 分组 |
| V-40 | 无调试代码残留 | `grep -rn "breakpoint()\|pdb\|print.*debug\|TODO.*temp" src/` | 0 匹配 |

---

## 8. 文档产出要求

### 8.1 接口文档

| 文档 | 范围 | 格式 | 产出时机 |
|------|------|------|----------|
| API 端点文档 | api.py 全部端点（修改后） | FastAPI 自动生成 /docs | Phase 1 完成后 |
| RestrictedUnpickler 使用说明 | 白名单类列表 + 扩展方法 | 模块 docstring | Phase 1 完成后 |
| SecretsManager 持久化说明 | 盐文件位置 + 恢复流程 | 模块 docstring | Phase 1 完成后 |
| 错误类继承图 | 统一后的类层次结构 | Markdown + 图 | Phase 2 完成后 |

### 8.2 代码注释

| 约束 | 规则 |
|------|------|
| 模块级 docstring | 每个被修改文件必须有模块级 docstring，列出主要类和职责 |
| 方法 docstring | 公共方法必须有 Args/Returns/Raises 说明 |
| 安全注释 | 安全相关修改必须有注释说明风险和缓解措施 |
| 变更注释 | 非显而易见的修改添加注释说明 "为何修改"（不只说 "修改了什么"） |
| 删除注释 | 删除的代码在 commit message 中说明删除理由 |

### 8.3 调用示例

```python
# RestrictedUnpickler 使用示例
from src.core.models.enhanced_predictor import SafeUnpickler
with open(model_path, "rb") as f:
    model = SafeUnpickler(f).load()

# SecretsManager 持久化示例
from src.ai.security import SecretsManager
sm = SecretsManager()  # 首次: 生成盐并持久化; 后续: 从文件加载
sm.set("api_key", "secret_value")  # 加密存储

# API 登录请求示例
POST /api/auth/login
Content-Type: application/json
{"username": "admin", "password": "xxx"}

# API Key 常量时间比较示例
import secrets
if not secrets.compare_digest(expected_key, provided_key or ""):
    raise HTTPException(401)

# 随机种子注入示例
rng = np.random.default_rng(seed=42)
transition_matrix = rng.rand(n_states, n_states)
```

---

## Spec 疑问清单

以下问题需要用户确认后才能进入代码实现阶段：

### Q-01: 错误类体系统一方案
**问题**：三套错误类体系（error_handler.py / errors.py / unified_error_handler.py）并存，D-07 建议以 error_handler.py 为基类统一。但 collector.py 等模块从 errors.py 导入异常类，统一后需要更新所有导入路径。
**需确认**：
1. 是否同意以 error_handler.py 为唯一基类？
2. errors.py 和 unified_error_handler.py 是保留为 re-export 兼容层，还是直接删除并全局替换导入？
3. 统一后是否需要保留 ConfigSafeLoader（errors.py 中）？

### Q-02: pl5_intelligent_system.py 处置方式
**问题**：D-14 建议替换为 3 行转发脚本。但该文件可能被 process_guardian.py 作为兜底入口调用。
**需确认**：
1. 是否确认替换为转发脚本？还是直接删除？
2. process_guardian.py 是否仍在使用？如果废弃，是否一并清理？

### Q-03: auto_scheduler_v8.py 拆分策略
**问题**：D-15 建议拆分 6731 行文件。但该文件是核心调度器，拆分风险较高。
**需确认**：
1. 是否在本次 Spec 范围内进行拆分？还是仅做内部重构（提取常量/消除重复）而不拆分文件？
2. 如果拆分，拆分后的模块名和目录结构是否认可？
3. 拆分是否放到 Phase 3（Minor）而非 Phase 2（Major）？

### Q-04: 随机种子全局策略
**问题**：D-08 建议全模块注入 `rng = np.random.default_rng(seed)`，seed 从 ModelConfig 读取。但 mamba_predictor.py 有 12+ 处 np.random.randn，advanced_sequence.py 有 4+ 处，修改量较大。
**需确认**：
1. 是否所有 np.random 调用都参数化，还是仅核心模型训练路径？
2. seed 值是固定值（如 42）还是从配置文件读取（允许用户调整）？
3. 是否需要添加 `--random-seed` 命令行参数覆盖配置？

### Q-05: 测试覆盖率目标
**问题**：V-22 和 V-35 设定 60% 通过率目标。但当前测试覆盖约 15%，新增 16 个测试文件可能无法一步到位达到 60%。
**需确认**：
1. 60% 是指"测试通过率"（pass/total）还是"代码覆盖率"（coverage%）？
2. 如果是覆盖率，是否使用 pytest-cov？目标 60% 是否合理？
3. 是否允许部分测试标记 `@pytest.mark.skip` 暂时跳过难以测试的路径？

### Q-06: 安全配置白名单
**问题**：C-08 要求 update_security_config 端点添加白名单验证。需要确定哪些配置键允许通过 API 修改。
**需确认**：
1. 哪些 SecurityConfig 属性允许通过 API 修改？哪些必须通过配置文件/环境变量修改？
2. `ENABLE_CSRF_PROTECTION` 等关键安全开关是否完全禁止通过 API 关闭？
3. 是否需要二次确认机制（如修改安全开关需要额外密码）？

### Q-07: config.py 数据源 HTTPS
**问题**：C-23 要求数据源 URL 从 HTTP 改为 HTTPS。但 17500.cn 可能不支持 HTTPS。
**需确认**：
1. 17500.cn 是否支持 HTTPS？如不支持，是否接受回退到 HTTP + 内容校验方案？
2. 内容校验使用什么方式？MD5 hash 比对？还是数据格式/范围校验？

### Q-08: RL 模块修复范围
**问题**：C-14 修复 RL 历史填充，但 M-17 指出 _build_rl_state 的 model_idx_map 仅含 4 模型（缺 mamba/itransformer）。X-11 排除 RL 功能扩展。
**需确认**：
1. model_idx_map 扩展到 6 模型算"修复"还是"扩展"？
2. 如果 RL 训练路径修复后效果不佳（因为 RL 算法本身可能不成熟），是否回退？

### Q-09: pl5_daily.py 隐身机制
**问题**：X-10 排除完全移除隐身启动机制。但 A-01（v1.0）提到进程隔离方案加固。
**需确认**：
1. 本次是否需要加固进程隔离（v1.0 的 A-01）？还是仅记录为已知技术债？
2. 跨工作区进程扫描器的行为是否需要协调？

### Q-10: Phase 执行顺序
**问题**：Phase 1 的 6 个 Task 可以并行，但部分 Task 修改同一文件（如 auto_scheduler_v8.py 在 Task-01 和 Task-08 中都被修改）。
**需确认**：
1. 是否接受同文件修改串行执行（避免冲突）？
2. 还是使用 git 分支管理并行修改后合并？

### Q-11: 验收标准 V-37（预测结果不变）
**问题**：V-37 要求 6 模型融合预测结果不变，但随机种子修复（D-08）必然改变模型初始化，导致预测结果变化。
**需确认**：
1. "top_k 集合差异 <= 1" 是否可接受？
2. 还是要求"修复前后使用相同随机种子时结果一致"？
3. 是否需要建立预测结果回归测试基线？

### Q-12: 旧 Spec 文件处理
**问题**：旧 Spec `PL5_系统全面重构优化_SDD_Spec.md` 已过时但仍在仓库中。
**需确认**：
1. 是否删除旧文件？还是保留作为历史参考？
2. 新 Spec 文件名 `PL5_全面代码审查_SDD_Spec_v2.md` 是否认可？

---

> **文档结束**
> 
> 本 Spec 文档为评审就绪状态。请逐条审阅上述 8 部分内容和 12 个疑问清单，确认或修改后回复。确认后将进入代码实现阶段，按 Task-01 ~ Task-12 的依赖关系并行推进。
