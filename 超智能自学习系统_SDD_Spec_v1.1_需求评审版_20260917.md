# 超智能自学习系统 SDD Spec — v1.1 需求评审版（版本 A）

> **版本**: v1.1（评审版 A，基于 v1.0 草稿 + 核对意见修订）
> **日期**: 2026-09-17
> **修订依据**: `docs/audit/超智自学习Spec_核对意见_20260917.md`（评审）+ `docs/audit/spec_recheck_超智自学习Spec_20260917.md`（逐条复验）
> **决策状态**: 4 项 P0/P1 决策盲区**已拍板**（§9，授权拍板，客户可复核改判）；5 个结构性缺口**已全部补齐**
> **证据基础**: PL5 自学习五轮审计实证（`docs/audit/self_learning_audit_20260913.md` §2/§9~§12、`delivery_v6_20260915.md`、`delivery_recency_gates_20260916.md`、P-6b 复活洞修复 2026-09-17）

***

## 1. 项目目标与业务背景

### 1.1 一句话目标

构建一个**能力持续进化、行为可审计、风险可控回退**的自学习系统：学习产出的每一条建议要么进入受控消费（apply/gray），要么显式归口观测（observe），**不允许存在无消费者的产出**。

### 1.2 问题清单（v1.0 保留，全部经 PL5 实证）

| # | 问题 | PL5 实证 |
|---|---|---|
| P1 | 静态闭环：建议产出多、落地少 | 14 类建议仅 1 类真实闭环（audit §2） |
| P2 | 链路失真：门控数学不可达 | 四重门 m≥11 闭式死锁（audit §11） |
| P3 | 适应不足：近期信号权重≈0 | 训练层近期权重 0.28%（audit §12） |
| P4 | 无回退：实验/版本无生命周期 | A/B running 21 天无 evaluate（audit §10） |
| P5 | 治理不足：观测断链 | ALERT_PARAM_NOT_PERSISTED 无消费者（audit §10 机制5） |

### 1.3 闭环定义（v1.1 新增，防"理想闭环 vs 实际死锁"）

闭环 = 产出 → **可达**的门控 → **可消费**的介质 → **有归属**的消费者 → **可回滚**的效果，五环缺一即判定断链，断链产出入观测报告并触发告警。生命周期类机制（TTL/自动评估/自动回滚）必须验收**跨日组合行为**，不得仅验收单点逻辑（P-6b 教训：TTL 单测 5/5 过但被每日 register 复活架空）。

## 2. 功能范围

### 2.1 In-Scope（13 项，v1.0 保留）

学习初始化、输入治理、统一表征、增量学习、自适应决策、不确定性+OOD、适用性路由、版本治理（实验生命周期）、可观测、安全治理、测试基建、**建议闭环核验（v1.1 新增）**、**门控可达性自检（v1.1 新增）**。

### 2.2 Out-of-Scope（v1.1 新增，防范围蔓延；违反即评审后另立 Spec）

| # | 不做 | 理由 |
|---|---|---|
| X1 | 强化学习在线探索 | 高风险动作面，需独立评审与护栏设计 |
| X2 | 联邦学习 / 分布式训练 | 一期单机单域，无跨域数据面 |
| X3 | 外部大模型服务接入 | 仅预留适配器接口，默认关（§9 决策 P1-2） |
| X4 | 跨租户实时混部 | 一期单租户（§9 决策 P1-1） |
| X5 | 无监督自动改写生产配置 | 一切生产写入走 apply/gray 门 + 审计 |
| X6 | 自动 promote 全量 | 晋级仅输出建议，人工确认后显式执行（PL5 phase2 范式） |

### 2.3 性能/安全约束

独立成节（§5.3），不再混排于编码约束。

## 3. 需求与行为规约

### 3.1 主流程（七阶段 A~G，v1.1 明确 D/E 解耦）

```
A 输入治理 → B 统一表征 → C 学习/建议生成 → D 适用性与执行方式决策
  → E 执行（含内置信度降级） → F 可观测 → G 审计与闭环核验
```

- **D = 执行方式决策**（单一裁决点）：输入候选建议 + 门控结果，输出 `decision ∈ {apply, gray, review, fallback, observe}`。**只有 D 有权改变执行路径**。
- **E = 执行内置信度降级**（不做路径决策）：在 D 给定的方式内，按置信度选择保守参数（如降低步长、缩小时窗、加严熔断），输出 `action_profile`。D/E 以 `decision` 为唯一接口解耦，消除双判冲突。

### 3.2 分支与异常（9 类保留 + 2 类 PL5 实证高发）

v1.0 的 9 类保留。v1.1 强制新增：

| # | 异常 | 规约 |
|---|---|---|
| E10 | **学习产出断头路** | 每类建议生成时必须声明 `consumer`（消费方+消费时机）；G 阶段核验产出-消费矩阵，无消费者的类目禁止进入建议面（只能入观测报告） |
| E11 | **门控结构性不可达** | 见 §6-D5 可达性自检：判定条件数理不可达时 fail-closed 告警 + 显式降级，禁止静默死锁 |

### 3.3 输入定义（v1.1 补齐，v1.0 为占位）

统一请求体 `LearningRequest`：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| request_id | string(uuid) | ✅ | 幂等键，重复提交返回首次结果 |
| trace_id | string | ✅ | 全链路追踪（响应/审计日志/指标共用，§6-D6） |
| tenant_id | string | ✅ | 一期恒 `"default"`（单租户），字段预留（§9 P1-1） |
| domain_id | string | ✅ | 业务域，一期恒 `"pl5_prediction"`（种子场景） |
| time_window | {start,end} | ✅ | 学习数据窗口（ISO8601，含时区；禁 naive/aware 混比——PL5 教训） |
| risk_level | enum | ✅ | low/mid/high；high 仅允许 observe/fallback |
| payload | object | ✅ | 特征快照 + 建议候选（schema versioned，§6-D3） |
| dry_run | bool | ❌ | 默认 false；true 时全链路只评估不落盘 |

### 3.4 输出定义与统一响应（v1.1 补齐整节）

统一响应 `LearningResponse`：

```json
{
  "code": "SUCCESS | REJECTED | DEGRADED | ERROR",
  "decision": "apply | gray | review | fallback | observe",
  "request_id": "...", "trace_id": "...",
  "reason_codes": ["GATE_BELOW_THRESHOLD", "INSUFFICIENT_SAMPLE", "..."],
  "action_profile": {"step_scale": 0.8, "circuit_breaker": "armed"},
  "evidence": {"gate": "admission_v2", "p_value": 0.003, "reachable": true},
  "rollback_ref": "version_id_or_null"
}
```

统一错误码表（节选，全表落 `docs/error_codes.md`）：

| code | reason_codes 示例 | 语义 |
|---|---|---|
| SUCCESS | — | 建议按 decision 执行/归口 |
| REJECTED | GATE_BELOW_THRESHOLD / OBSERVED_NOT_CONFIRMED | 未达准入门，转观测 |
| DEGRADED | FALLBACK_ACTIVATED / CIRCUIT_BREAKER_TRIPPED | 降级执行，审计留痕 |
| ERROR | INVALID_INPUT / CONSUMER_MISSING | 拒绝执行，告警 |

`reason_codes` 为受控枚举，与审计日志、指标标签共用同一词表；**禁止自由文本错误进入结构化字段**。

## 4. 关键技术决策（D1~D6，v1.1 加固）

| # | 决策 | v1.1 加固 |
|---|---|---|
| D1 | 分层架构 + 可插拔学习引擎 | 不变 |
| D2 | 持续学习 + 适用性控制 + 安全回退三组合 | 回退链全部可注入故障测试 |
| D3 | 统一 Representation API | **补序列化稳定性**：特征契约 versioned schema + 契约校验（预测/训练双方同一契约、只加不改；对齐 PL5 contract-lock 范式） |
| D4 | 模型版本 + 灰度 + 自动回滚 | **生命周期组合验收**（见 V-R3 组，含 P-6b 教训）：① TTL 以 `registered_at` 首次启动锚计时，**任何自动路径不得重写该锚**；② 自动 register 幂等且**不得复活 paused/completed**（人工 resume 唯一恢复口）；③ 超龄/坏版本自动 pause + 评估报告；④ 坏模型注入→自动回滚→影响分析日志 |
| D5 | 三道门控（数据质量/信号稳定/适用性） | **每门内置可达性自检**：门给出闭式可达判据（如置换门 `p_min=(count+1)/(n_perm+1)`，判据 `m/(n_perm+1) ≥ α` 即结构不可达）→ fail-closed 告警 `structurally_unreachable` + 显式降级；迁移自 PL5 `check_reachability`（admission_gate.py:204） |
| D6 | 统一审计 | 响应/审计日志/指标共用 trace_id；审计事件同样必须有消费者定义（R4） |

## 5. 架构与技术约束

### 5.1 技术栈（v1.0 推荐组合确认）

Python 3.12 + PyTorch + FastAPI + PostgreSQL + Kafka + Prometheus + OpenTelemetry。

### 5.2 进程边界（v1.1 明确，防学习阻塞在线推理）

- **learner worker 独立进程**消费 Kafka `learning.tasks` topic，与在线推理 API 不同进程不同资源池；
- 学习产物经版本化 artifact 落对象存储，在线侧只读加载，禁止跨进程共享可变状态；
- 内存受限环境（≤8GB 单机）遵循 PL5 内存门范式：>85% 拦截、>80% 降批。

### 5.3 性能/安全约束（独立成节，v1.1 给初始值）

| 项 | 初始值 | 说明 |
|---|---|---|
| 在线决策延迟 | P95 < 300ms（P99 < 800ms） | 验收用基准集实测 |
| 单请求超时 | 3s | 超时即 fallback，不重试放大队列 |
| 重试上限 | 3 次（指数退避） | 每个外部调用必须声明重试上限 + 更廉价 fallback（ PL5 铁律） |
| 单日学习预算 | 学习任务 ≤ 主链时长 25% | 超预算自动降频（对齐 PL5 21:55 审计门预算模式） |
| 安全 | 全链路审计；禁止裸 except 吞错（留痕化）；敏感配置不入库 | 对齐 PL5 silent-except 留痕规范 |

### 5.4 多租户（消除 v1.0 前摆矛盾）

一期单租户单域：`tenant_id="default"`、`domain_id="pl5_prediction"`；"禁止跨租户直接访问敏感数据"约束**保留在安全节但标注二期生效**；接口字段本期预留不实现隔离逻辑。

## 6. 防死措施（R1~R4，PL5 实证硬教训移植，验收强制）

| # | 措施 | 来源教训 | 内置要求 |
|---|---|---|---|
| R1 | 每道门控配可达性自检 | 四重门 m≥11 死锁、每日 104 卡全拒（audit §11，闭式） | 闭式判据 + fail-closed 告警 + 显式降级；禁止"阈值/样本量使判定永远不可能通过"的静默死锁 |
| R2 | 学习产出必须有可消费介质 + 产出-消费矩阵 | 14 类仅 1 闭环、参数 old 恒=100 值不累积、merit 全历史饱和（audit §2/§10） | 每类建议声明 consumer；战绩统计用近期窗口（迁移 `by_model_recent` 近 100 期 Wilson 范式）；矩阵纳入 G 阶段核验 |
| R3 | 版本治理 TTL + 自动评估 + 自动回滚 | A/B 21 天无 evaluate（audit §10）；**P-6b 复活洞（2026-09-17 实证修复）** | 时间锚不可被自动路径重写；register 幂等不复活；跨日组合行为验收（V-R3-3） |
| R4 | 每个指标/审计事件必须有消费者定义 | ALERT_PARAM_NOT_PERSISTED 无下游（audit §10 机制5） | 指标定义时声明"谁读、何时读、读到做什么"；无消费者的指标不得上线 |

## 7. 任务拆解（v1.1：修 Task 7 编号；补基线锚点与闭环核验）

| Task | 内容 | 依赖 | 关键产出 |
|---|---|---|---|
| Task 1 | 基线与边界（**含质量基线报告**：现状测试通过数/延迟基线/漂移基线，防"越改越坏无法归因"） | — | baseline report |
| Task 2 | 输入治理 + 统一响应/错误码 | 1 | schema + 校验器 |
| Task 3 | 统一表征 API + 契约序列化（versioned） | 2 | representation API + 契约测试 |
| Task 4 | 学习引擎（**回放 + EWC 混合**，§9 P0-2） | 3 | learner worker + 消融基线 |
| Task 5 | 三道门控 + 可达性自检（R1） | 4 | gates + reachability checker |
| Task 6 | 自适应决策（D/E 解耦落地） | 5 | decision engine |
| Task 7 | 版本治理与灰度（D4 全套：TTL/自动评估/自动回滚/register 幂等） | 6 | lifecycle manager |
| Task 8 | 可观测 + 消费者定义（R4） | 并行 | metrics + alert 消费方清单 |
| Task 9 | 安全治理 + 审计（trace_id 贯通） | 并行 | audit log schema |
| Task 10 | **闭环可达性核验**（产出-消费矩阵 + 门控可达性 + 跨日生命周期组合测试） | 5/7/8 | closed-loop verifier |
| Task 11 | 终验与交付（含回滚演练） | 全部 | 验收报告 |

## 8. 验收标准（v1.1 补版本回滚项；响应结构因 §3.4 而可测）

### 8.1 功能验收（v1.0 保留）

decision 与评分一致性、幂等（重复 request_id 返回首次结果）、依赖故障降级路径。

### 8.2 防死验收（v1.1 新增，全部可注入故障测试）

| # | 验收项 | 通过标准 |
|---|---|---|
| V-R1-1 | 门控可达性 | 构造 m≥阈值的候选集 → 触发 `structurally_unreachable` 告警 + fail-closed 降级，**不得出现静默全拒** |
| V-R2-1 | 产出-消费矩阵 | 全部建议类目 100% 归类（apply/gray/observe）；observe 类注入后验证**不进 apply 面**且入观测报告 |
| V-R2-2 | 近期战绩 | merit 消费近期窗口版；构造"全历史饱和、近期退化"用例 → 决策方向由近期主导 |
| V-R3-1 | TTL 超龄 | 实验 age > TTL → 自动 paused + 评估报告落盘 |
| V-R3-2 | **register 不复活**（P-6b） | paused/completed 态下调用自动 register → 状态不变、返回拒绝；人工 resume → 恢复且时间锚重写 |
| V-R3-3 | **跨日组合** | 模拟"日循环每日 register + TTL 到期"连续 30 天 → 实验至多 paused 一次且**保持 paused**，不得出现 pause→复活循环 |
| V-R3-4 | 坏模型回滚 | 注入坏模型 → 自动回滚触发 ≤5min → 影响分析日志存在、trace_id 贯通 |
| V-R4-1 | 指标消费者 | 每个上线指标有 consumer 声明；抽查无消费者指标 → 上线门禁拦截 |

### 8.3 代码质量

单测覆盖 ≥80%，门控/生命周期/回滚模块 ≥90%；`ruff` 0 error；禁裸 except（留痕化）。

## 9. 已拍板决策记录（授权拍板，客户可复核改判）

| # | 决策 | 拍板值 | 依据 |
|---|---|---|---|
| P0-1 | 业务场景 + 验收量化 | **一期收敛到 1 个种子场景：PL5 排列五预测信号与建议闭环**（`domain_id="pl5_prediction"`）；验收初始值：P95<300ms、超时 3s、门控稳态 `structurally_unreachable=0`、建议类目闭环归口 100%、回滚演练 ≤5min | 本仓库即首个落地场，护栏诉求（保守决策/回退/审计）与 PL5 完全一致；14 类建议/四重门/台账基础设施可直接复用；不收敛则 Spec 永远抽象无法落地 |
| P0-2 | 学习引擎策略 | **回放 + EWC 混合起步**；Meta-Learning / Expert Mixture / Adapter 后置 | 低成本、可解释、防遗忘直接；EWC 天然覆盖"灾难性遗忘控制" In-Scope 项 |
| P1-1 | 多租户 | **一期单租户单域**，字段预留不实现隔离；二期再评 | 消除 v1.0"禁止跨租户"与未定多租户的前摆矛盾 |
| P1-2 | 自主训练 / 外接大模型 | **一期自主训练**（在线增量 + 基线预训练）；外部大模型仅可选适配器**默认关** | 决定基础设施范围与合规边界；与 Out-of-Scope X3 一致 |

## 10. 版本路线

- **版本 A（本文档）**：需求评审版 —— P0/P1 已有拍板默认值，供评审确认/改判。
- **版本 B（工程落地版）**：P0/P1 确认后出具 —— 补接口协议全文、目录结构、任务分工模板、验收命令（pytest/benchmark 脚本）。

## 11. 文档产出清单（v1.1 补"风险与治理决策记录"）

接口文档、代码注释、示例、设计文档、测试报告、审计日志 schema、**RDR（风险与治理决策记录）**：每轮决策留痕（决策/依据/待决状态/改判历史），对齐 PL5 "Spec + 审计报告 + 疑问清单"三件套经验。

***

> **修订摘要（v1.0 → v1.1）**：补 Out-of-Scope（6 项）；补 3.3 输入字段表 + 3.4 输出/响应 schema/错误码表；D/E 职责解耦；D4 生命周期组合验收（P-6b）；D5 每门可达性自检；Task 编号修复 + Task 1 基线锚 + Task 10 闭环核验；验收补 V-R1~V-R4 共 7 项；4 项 P0/P1 拍板；SLA 初始值；多租户矛盾消除；RDR 文档类型。
