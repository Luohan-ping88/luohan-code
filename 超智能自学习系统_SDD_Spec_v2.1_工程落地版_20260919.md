# 超智能自学习系统 SDD Spec — v2.1 工程落地版（版本 B）

> **版本**: v2.1（工程落地版；基于 v2.0 逐条核验修订）
> **日期**: 2026-09-19
> **修订依据**: `超智能自学习系统_SDD_Spec_v1.1_需求评审版_20260917.md`（版本 A）+ `docs/audit/spec_recheck_超智自学习Spec_20260919.md`（逐项缺口核对）+ **v2.0 逐条核验报告（2026-09-19，21 项发现：高 4 / 中 11 / 低 6，全部闭环于本版）**
> **决策状态**: P0/P1 全部拍板维持（P0-1 种子场景=PL5、P0-2 回放+EWC、P1-1 单租户、P1-2 自主训练+外接默认关）
> **落地原则**: 一期宿主为本仓库单机主链；目录沿用现有 `src/core` 分层，**不新建空壳 domain/service/adapter/infra**（含不新建 `src/adapter`——【修订】v2.0 声称其为"现有空目录"，实测不存在）；外部基础设施（PostgreSQL/Kafka/Prometheus）以可插拔适配器边界面貌出现，默认实现用现有 json+atomic_io / 任务链 / 指标台账。

> **修订标注约定**: 变更处标【修订】并附一句理由；未标注处与 v2.0 逐字一致。

---

## 1. 落地总则与边界

### 1.1 一期边界（对齐 v1.1 §5.2 / §5.4 / X2 / X4）

| 项 | 一期取值 | 二期可替换点 |
|---|---|---|
| 宿主进程 | 现有 `auto_scheduler_v8` 主链（单机，≤8GB 内存门范式） | 独立 learner worker |
| 存储 | 现有 `models/*.json` + `logs/*.jsonl` + `src/core/utils/atomic_io.py` 原子写 | PostgreSQL |
| 消息 | 无（任务链顺序编排） | Kafka `learning.tasks` |
| 观测 | 现有 `logs/` 台账 + `monitor/` + `config/alert_rules.json` | Prometheus + OpenTelemetry |
| 多租户 | `tenant_id="default"` 恒值，字段预留 | 隔离逻辑 |

### 1.2 开工前置（09-19 核对报告 §7，强制）

1. **先收口在途批次**：工作树 9 文件 +746 行（phase2_ab_gate 重构、pre_cycle_deep_audit、run_audit_clean、intelligent_time_scheduler、test_phase2_ab_ttl、test_pre_cycle_rvr 等）必须先提交，跑通全量回归。
2. **清场 lastfailed**：`scripts/test_audit_clean_schtask.py` 4 条 + `test_experience_replay_baseline` 1 条失败须归零；已删除测试的 stale 条目清空。
3. 未收口前不叠加本版本 B 的任何新改动。
4. 【修订】**前置实况锚定**：2026-09-19 12:00 复核 `git status --porcelain` 仍为 18 条（9 个在途 M 文件 + 审计文档 untracked），本节前置继续有效；M0 出口以「porcelain 仅剩 spec/docs 类文档」为准。

### 1.3 版本 B 范围（补 v1.1 明确的三件输出）

- §2 接口协议全文（LearningRequest / LearningResponse / 错误码全文 / 幂等规约 / 审计事件）
- §3 目录结构与文件落点（映射到现有 `src/core`）**+ 新增文件 ↔ 验收测试一一对应清单（§3.3）**【修订】补齐 v2.0 缺失的测试清单，使「新增文件清单与验收测试一一对应」可自查
- §4 任务分工模板（Task 1~11 + Owner 槽位 + 完工条件）
- §5 验收命令（pytest / ruff / 基准脚本，逐项可执行）
- §6 关键模块设计要点（5-way 单一裁决点、EWC、可达性自检接线、trace_id 贯通）
- 【修订】§8 二期缓造清单（显式声明 v2.0 未覆盖的 09-19 报告缺口 #5 余项，杜绝「无声缺失」）

---

## 2. 接口协议全文

### 2.1 统一请求 `LearningRequest`（对齐 v1.1 §3.3）

```json
{
  "request_id": "uuid4",                     // 幂等键，重复提交返回首次结果（§2.4）
  "trace_id": "uuid4",                       // 全链路追踪，响应/审计/指标共用（§6.3）
  "tenant_id": "default",                    // 一期恒 default
  "domain_id": "pl5_prediction",             // 一期恒 pl5_prediction
  "time_window": {"start": "2026-09-01T00:00:00+08:00", "end": "2026-09-19T23:59:59+08:00"},
  "risk_level": "low | mid | high",          // high 触发 §6.1 钳制规则（仅允许 observe/fallback）
  "payload": {
    "feature_snapshot": {"schema_version": "v20260918_234651_3b467893", "feature_cols": ["..."], "values": [...]},
    "suggestion_candidates": [{"type": "...", "params": {...}, "consumer_hint": "..."}]
  },
  "dry_run": false
}
```

字段规则（落地到 `request_validator.py` + 复用 `src/core/data/validator.py`）：
- `request_id`/`trace_id`: 必需，UUID 格式校验，非法即 REJECTED(`INVALID_INPUT`)
- `time_window`: ISO8601 含时区，禁 naive/aware 混比（PL5 教训）
- `risk_level`=high 时 decision 白名单 `{observe, fallback}`（钳制语义见 §6.1 末）
- 【修订】`payload` 特征快照必须带 `schema_version`（**格式 = `feature_version_manager` 的 version_id：`vYYYYMMDD_HHMMSS_<hash8>`**，示例取自 2026-09-18 实测版本），与 `src/core/features/feature_version_manager.py` 契约（contract pkl `state["feature_cols"]`，171 列真源）比对，不匹配即 REJECTED(`CONTRACT_MISMATCH`)——【修订】v2.0 此处误写 `feature_config_manager`（该模块为 FeatureConfig 特征配置器，不承载 171 列契约），且示例 "20260624" 与真实版本号格式不符，实现者会被误导。

### 2.2 统一响应 `LearningResponse`（对齐 v1.1 §3.4）

```json
{
  "code": "SUCCESS | REJECTED | DEGRADED | ERROR",
  "decision": "apply | gray | review | fallback | observe",
  "request_id": "...", "trace_id": "...",
  "reason_codes": ["GATE_BELOW_THRESHOLD"],
  "action_profile": {"step_scale": 0.8, "circuit_breaker": "armed | tripped | off"},
  "evidence": {"gate": "admission_v2", "p_value": 0.003, "reachable": true},
  "rollback_ref": "version_id_or_null"
}
```

【修订】**code ↔ decision 规范映射**（v2.0 两轴正交但无映射，实现者必然各自发明；`decision_router.route()` 按此表同时产出 code 与 decision，`response.py` 构造器强制校验）：

| decision | code | 典型 reason_codes |
|---|---|---|
| apply / gray | SUCCESS | —（gray 可附 SHADOW_PERIOD） |
| review / observe | REJECTED | GATE_BELOW_THRESHOLD / OBSERVED_NOT_CONFIRMED / NEED_HUMAN_REVIEW |
| fallback | DEGRADED | FALLBACK_ACTIVATED / STRUCTURALLY_UNREACHABLE / DEPENDENCY_DOWN / CIRCUIT_BREAKER_TRIPPED |
| （内部异常时 decision 强制 fallback） | ERROR | INTERNAL_ERROR / SECURITY_VIOLATION / CONSUMER_MISSING |

注：`NEED_HUMAN_REVIEW`【修订】为新增 reason_code（review 路径此前在词表中无落点，枚举不自洽）。

### 2.3 统一错误码表（落盘 `docs/error_codes.md`；`reason_codes` 为受控枚举，与审计/指标共用词表，禁止自由文本）

| code | reason_codes 全集 | 语义 | 一期映射到现有代码 |
|---|---|---|---|
| SUCCESS | —（gray 附 SHADOW_PERIOD） | 建议按 decision 执行/归口 | — |
| REJECTED | INVALID_INPUT / CONTRACT_MISMATCH / GATE_BELOW_THRESHOLD / OBSERVED_NOT_CONFIRMED / NEED_HUMAN_REVIEW / IDEMPOTENT_REPLAY | 拦截、转人工或幂等回放 | `admission_gate`/`signal_gate` BELOW_GATE、观察类归口 |
| DEGRADED | FALLBACK_ACTIVATED / CIRCUIT_BREAKER_TRIPPED / STRUCTURALLY_UNREACHABLE / DEPENDENCY_DOWN | 降级执行 | `check_reachability` fail-closed、调度 retry |
| ERROR | CONSUMER_MISSING / INTERNAL_ERROR / SECURITY_VIOLATION | 拒绝执行，告警 | `unified_error_handler` |

受控词表注册表：`src/core/self_learn_loop/error_codes.py`，以 `docs/error_codes.md` 为单源**双向同步**（对齐 config 单源范式），并以下列契约测试锁死：`tests/unit/test_error_codes_sync.py` 断言 py 词表 ≡ docs 表格解析结果（对齐 `OBSERVATION_CATEGORIES` frozenset 严格等值契约测试范式）。【修订】v2.0 只说"由 docs 单源生成"未定义同步校验机制，词表与文档漂移无护栏。

> 【修订】`OBSERVED_NOT_CONFIRMED` 澄清：它是**本词表新增的 reason_code**，语义映射现有「观察类归口」行为（P-4：观察类只写 `logs/self_learning_observations.jsonl` 绝不入 apply）——src/ 现有代码中**不存在**同名 verdict 常量（现有 verdict 仅 `VERDICT_EDGE`/`VERDICT_BELOW_GATE`，signal_gate.py:56-57，admission_gate 复用），不得误读为"已有常量接线"。

### 2.4 幂等规约（新实现，v1.1 验收依赖）

- **语义**: 同一 `request_id` 在 TTL 窗口（默认 24h）内重复提交 → 返回首次响应的缓存副本，**并在其 `reason_codes` 末尾追加 `IDEMPOTENT_REPLAY`（原 reason_codes 全部保留）**【修订】v2.0 "返回缓存副本"与"响应带 reason_codes=[IDEMPOTENT_REPLAY]"字面冲突（覆盖会丢失原始拒绝原因）；不重复执行学习/推理。
- **实现**: `src/core/self_learn_loop/idempotency.py`
  - 存储：日志目录 `logs/idempotency/<request_id>.json`（原子写），进程内 LRU 缓存（上限 10k，TTL 清理，对齐 TTL 限流清理范式）
  - **磁盘 GC**【修订】：v2.0 只定义了进程内 LRU 的 TTL，磁盘 jsonl/json 只增不减（24/7 系统）——补充：启动时清扫过期文件 + 每周期任务链顺带 purge（对齐既有顺带清理范式），保留上限 50k 文件
  - 关键路径：校验 → 查幂等 → (缓存命中则回放) → 执行 → 写响应 + 标记
  - 仅缓存 `code != "ERROR"` 的结果；ERROR 不缓存。【修订】v2.0 写作 "decision != ERROR"，但 decision 枚举（apply/gray/review/fallback/observe）无 ERROR 取值，属轴错位
- **测试**: `tests/unit/test_idempotency.py`（重复提交 / TTL 过期 / ERROR 不缓存 / 并发同键 / 磁盘 GC）。

### 2.5 审计事件 schema（落盘 `docs/security-governance.md`，R4 消费者声明）

```json
{
  "event_id": "uuid4", "trace_id": "...", "request_id": "...",
  "event_type": "decision_apply | decision_review | gate_fail | fallback | rollback | register | resume",
  "ts": "2026-09-19T10:30:00+08:00",
  "subject": {"user": "system", "tenant": "default"},
  "object": {"module": "...", "model_version": "...", "decision": "..."},
  "reason_codes": ["..."],
  "consumer": {"who": "audit_dashboard", "when": "daily", "action": "..."}
}
```

每个 `event_type` 必须声明 consumer（R4）；无消费者的 event_type 不得上线（`consumer_matrix.py` 核验）。`trace_id` 与 §6.3 contextvar 同源。【修订】补 trace 同源声明，v2.0 两节各自表述未挂钩。

---

## 3. 目录结构与文件落点

**原则**: 不新建空壳目录；新模块统一落 `src/core/self_learn_loop/`（闭环专用子包，含适配器）。【修订】v2.0 称"适配层落 `src/adapter/`（现有为空目录）"——**实测 `src/adapter` 不存在**，按「不新建空壳目录」约束改为同包子目录落点，二期换 PG/Kafka 时再随迁移整体抽出为独立 adapter 包（届时目录有实体文件，不再是空壳）。

### 3.1 新增文件清单（src）

| Spec 职责 | 落点 | 动作 | 验收测试 |
|---|---|---|---|
| 统一请求入口 + schema 校验 | `src/core/self_learn_loop/request_validator.py` | 新建（复用 `src/core/data/validator.py` 校验原语） | `tests/unit/test_request_validator.py`（新建）【修订】v2.0 无对应测试 |
| 统一错误码词表 | `src/core/self_learn_loop/error_codes.py` | 新建（与 `docs/error_codes.md` 双向同步） | `tests/unit/test_error_codes_sync.py`（新建）【修订】同上 |
| 幂等 | `src/core/self_learn_loop/idempotency.py` | 新建 | `tests/unit/test_idempotency.py`（新建） |
| 统一表征对象 | `src/core/self_learn_loop/representation.py` | 新建（包装 `feature_version_manager` 契约，含序列化/反序列化 + 契约校验） | `tests/unit/test_representation.py`（新建）【修订】v2.0 T3 验收只跑既有测试，新建模块无专属测试 |
| 5-way 决策单一裁决点 | `src/core/self_learn_loop/decision_router.py` | 新建（§6.1，接入现有 gates） | `tests/unit/test_decision_router.py`（新建） |
| 统一响应构造 | `src/core/self_learn_loop/response.py` | 新建（强制校验 §2.2 code↔decision 映射）【修订】补职责：映射表唯一执行点 | 随 `test_decision_router.py` 覆盖 |
| 产出-消费矩阵核验（R2/V-R2-1） | `src/core/self_learn_loop/consumer_matrix.py` | 新建（扫描建议类目 ↔ consumer 声明） | `tests/unit/test_consumer_matrix.py`（新建） |
| trace_id 上下文 | `src/core/self_learn_loop/trace.py` | 新建（contextvar 贯通响应/审计/指标） | `tests/unit/test_trace_audit.py`（新建，与 audit_log 合测）【修订】v2.0 无对应测试 |
| 审计日志落盘 | `src/core/self_learn_loop/audit_log.py` | 新建（原子写 jsonl，schema 见 §2.5） | `tests/unit/test_trace_audit.py`（新建）【修订】同上 |
| 指标消费者注册表（R4） | `src/core/self_learn_loop/metric_consumer.py` | 新建（指标→消费者声明，无消费者拦截上线） | `tests/unit/test_metric_consumer.py`（新建） |
| EWC 抗遗忘 | `src/core/learning/ewc.py` | 新建（§6.2，接入 `incremental_learning.py`） | `tests/unit/test_ewc.py`（新建） |
| 存储适配器 | `src/core/self_learn_loop/storage_adapter.py`【修订】落点自 `src/adapter/` 改入（目录不存在，见原则句） | 新建（默认 json+atomic_io；二期换 PG 仅改此处） | 随 `test_idempotency.py`/`test_consumer_matrix.py` 存储路径覆盖 + `test_trace_audit.py` 原子写断言【修订】补最小覆盖 |
| 队列适配器 | `src/core/self_learn_loop/queue_adapter.py`【修订】落点同上 | 新建（默认直连空实现；二期换 Kafka） | 一期为直通空实现，随 Task 11 终验冒烟（不入单元门禁）【修订】显式声明免测理由 |

### 3.2 复用（增强不重建）

| 现有模块 | 复用方式 |
|---|---|
| `src/core/self_learn_guidance/admission_gate.py` | 适用性门 + `check_reachability` 直接接入决策路由（verdict 常量 `VERDICT_EDGE`/`VERDICT_BELOW_GATE` 与 signal_gate 同源） |
| `src/core/adaptive/signal_gate.py` | 信号稳定门接入（`VERDICT_EDGE="EDGE_DETECTED"`；影子经 `src/core/analysis/shadow_track_adapters.py` 的 `is_shadow_enabled`/`shadow_propose`）【修订】补影子接线实证模块名，v2.0 只写 "shadow_track" 未给落点 |
| `src/core/data/validator.py` | 校验原语 |
| `src/core/learning/experience_replay.py` | 回放 + merit 账本（by_model_recent）作为 apply 决策输入 |
| `src/core/features/feature_version_manager.py`【修订】补行：契约真源（171 列）唯一比对入口，§2.1 schema_version 校验落此 | 契约校验 |
| `src/core/models/model_version_manager.py` + `src/agents/model_registry.py` | 版本注册/回滚，接入 `rollback_ref` |
| `src/core/utils/unified_error_handler.py` | 异常→错误码映射 |
| `src/core/utils/atomic_io.py` | 所有写路径 |
| `src/tools/orchestrator.py` / `src/core/events/event_bus.py` | 事件接线 |

### 3.3 新增测试文件清单（与 §3.1 一一对应）【修订·新增节】

| 测试文件 | 覆盖对象 | 对应验收项 |
|---|---|---|
| `tests/unit/test_request_validator.py` | request_validator.py | T2 |
| `tests/unit/test_error_codes_sync.py` | error_codes.py ↔ docs/error_codes.md | T2 |
| `tests/unit/test_idempotency.py` | idempotency.py（含磁盘 GC） | T2 |
| `tests/unit/test_representation.py` | representation.py | T3 |
| `tests/unit/test_ewc.py` | ewc.py | T4 |
| `tests/unit/test_decision_router.py` | decision_router.py + response.py | T6 |
| `tests/unit/test_consumer_matrix.py` | consumer_matrix.py | V-R2-1 |
| `tests/unit/test_rollback_chain.py` | model_version_manager 回滚链 | V-R3-4 |
| `tests/unit/test_metric_consumer.py` | metric_consumer.py | V-R4-1（T8） |
| `tests/unit/test_trace_audit.py` | trace.py + audit_log.py | T9 |

---

## 4. 任务分工模板（Task 1~11）

Owner 槽位留空待填；完工条件 = §5 对应验收命令通过。

| # | 模块 | Owner | 依赖 | 交付物 | 完工条件 |
|---|---|---|---|---|---|
| 1 | 基线与边界 | ____ | — | `docs/baseline_report.md`（测试通过数/延迟/漂移基线） | `pytest tests -q` 全绿基线记录 |
| 2 | 输入治理 + 幂等 | ____ | 1 | `request_validator.py`、`error_codes.py`、`idempotency.py`、`docs/error_codes.md` | T2 验收（§5.2） |
| 3 | 统一表征 + 契约 | ____ | 2 | `representation.py`、`test_representation.py` 契约测试 | T3 验收 |
| 4 | 学习引擎（回放+EWC） | ____ | 3 | `ewc.py`、增量接入 | T4 验收（EWC 消融基线） |
| 5 | 三道门控 + 可达性 | ____ | 4 | gates 接入 | V-R1-1 |
| 6 | 决策路由（D/E 解耦） | ____ | 5 | `decision_router.py`、`response.py` | T6 验收（5-way 全覆盖） |
| 7 | 版本治理 + 灰度 | ____ | 6 | 生命周期全套（TTL/回滚/register 幂等） | V-R3-1~4 |
| 8 | 可观测 + 消费者定义 | ____ | 1（与 2~7 并行）【修订】"并行"补基线依赖与并行对象，消除歧义 | `metric_consumer.py`、告警接线 | V-R4-1 |
| 9 | 安全 + 审计 | ____ | 1（与 2~7 并行）【修订】同上 | `audit_log.py`、`trace.py`、`docs/security-governance.md` | T9 验收 |
| 10 | 闭环可达性核验 | ____ | 5/7/8 | `consumer_matrix.py`【修订】自 Task 5 移入：v2.0 该文件同时出现在 Task 5 交付物与 Task 10 验收（V-R2-1），交付/验收错位 + 跨周期 | 产出-消费矩阵 + 跨日组合测试 | V-R2-1、V-R3-3 |
| 11 | 终验与交付 | ____ | 全部 | 回滚演练 + 验收报告 + `docs/test-plan.md`（一期简版）【修订】补 09-19 报告缺口 #5 中可一期落地的文档 | §5 全绿 |

---

## 5. 验收命令（逐项可执行）

### 5.1 门禁基线（必须先全绿）

> 【修订】**执行环境强制**：本机实测会话 env 直跑全量 pytest 必现 safe-delete 伪影（同 turn 删≥50 文件即杀进程）——下列所有 pytest/ruff 命令统一在**干净 env 上下文**执行（`scripts/run_audit_clean.build_clean_env()` 包装，或计划任务上下文），否则 M0「全量回归绿」不可复现。

```bash
ruff check src scripts                 # 0 error（CI 同口径；只跑 read-only，禁 --fix）
python -m pytest tests -q              # 全量回归，lastfailed 必须为空（干净 env）
```

### 5.2 各 Task 验收命令

| 验收项 | 命令 |
|---|---|
| T2 幂等 / 错误码 / 校验器 | `pytest tests/unit/test_idempotency.py tests/unit/test_error_codes_sync.py tests/unit/test_request_validator.py tests/unit/test_unified_error_handler.py -q`【修订】v2.0 漏 request_validator 与 error_codes_sync 两个新建测试 |
| T3 表征契约 | `pytest tests/test_preview_contract_failure.py tests/unit/test_representation.py -q`【修订】v2.0 路径错误（该测试实存于 `tests/` 根而非 `tests/unit/`）且引用了不存在的 `tests/unit/test_feature_version_manager.py`（全仓无此文件），改为实存路径 + 新建表征测试 |
| T4 EWC 消融 | `pytest tests/unit/test_ewc.py -q`（含"灾难性遗忘注入→EWC 缓解"用例，**合成小模型**，禁在全量数据上跑） |
| V-R1-1 门控可达 | `pytest tests/unit/test_admission_reachability.py -q` |
| V-R2-1 产出-消费矩阵 | `pytest tests/unit/test_consumer_matrix.py -q`（新建） |
| V-R2-2 近期战绩 | `pytest tests/unit/test_replay_weight_alldegrade_guard.py tests/unit/test_recency_governance.py -q` |
| V-R3-1~3 生命周期 | `pytest tests/test_phase2_ab_ttl.py -q` |
| V-R3-4 坏模型回滚 | `pytest tests/unit/test_rollback_chain.py -q`（新建，注入坏模型→回滚≤5min→影响日志） |
| V-R4-1 指标消费者 | `pytest tests/unit/test_metric_consumer.py -q`（新建） |
| T6 5-way 决策 | `pytest tests/unit/test_decision_router.py -q`（apply/gray/review/fallback/observe 各路径 + §2.2 code↔decision 映射断言）【修订】补映射断言 |
| T9 trace/审计 | `pytest tests/unit/test_trace_audit.py -q`（新建）【修订】v2.0 Task 9 完工条件"T9 验收"在验收表中无对应行 |
| 覆盖率门禁 | `python -m pytest tests -q --cov=src --cov-fail-under=80 --cov-report=term-missing`（关键模块 `--cov-fail-under=90`；**M4 起 CI 启用，首期阈值以 Task 1 baseline_report 实测为准校准后再硬化**）【修订】v2.0 未分阶段，一次性 80% 门在基线未知时可能不可达，违反「验收命令可执行」原则 |

### 5.3 性能基准（SLA P95<300ms / 超时 3s）

```bash
F:/PL5/venv/Scripts/python.exe scripts/benchmark/decision_latency.py   # 基准集实测，输出 P95/P99 到 docs/baseline_report.md
```

（`scripts/benchmark/` 为新建目录，含实体脚本，不违反「不新建空壳目录」；【修订】命令补 venv python 绝对路径——本机多 python 共存，裸 `python` 会落到无依赖的系统解释器。）

### 5.4 CI 追加（`.github/workflows/ci-cd.yml`）

```yaml
- name: Run pytest + coverage
  run: |
    python -m pytest tests -q --cov=src --cov-fail-under=80 --cov-report=term-missing
```

---

## 6. 关键模块设计要点

### 6.1 5-way 决策单一裁决点（D/E 解耦落地，对齐 v1.1 §3.1）

- **输入**: 建议候选 + 门控结果（数据质量门 / 信号稳定门 / 适用性门）
- **唯一裁决 D**（`decision_router.py` 的 `route()`）: 按以下优先序输出 `decision`（code 按 §2.2 映射表同产）——

| 条件 | decision | 一期接线 |
|---|---|---|
| 任一依赖异常 / 超时 / 门不可达 | fallback | `check_reachability` fail-closed、调度 retry |
| `admission_gate`/`signal_gate` BELOW_GATE / 观察类归口未确认【修订】v2.0 写 "OBSERVED_NOT_CONFIRMED" 如为现有常量——实测 src/ 无此常量（仅文档措辞），改为行为描述 + reason_codes 新枚举（§2.3 注） | observe | 观察类只写 `logs/self_learning_observations.jsonl` 绝不入 apply（P-4，guidance_bridge.py:63）【修订】v2.0 写 "observations.jsonl" 文件名不精确 |
| signal_gate EDGE_DETECTED（影子期） | gray | `src/core/analysis/shadow_track_adapters.py` 影子跟踪（`is_shadow_enabled`/`shadow_propose`）【修订】补实证落点 |
| 不确定度高 / 异议样本多 / 适用性分中位 | review | `bayesian_uncertainty` 输出 |
| 全门通过 + 低不确定度 | apply | merit 账本作为参数输入 |

- **钳制规则（全局，非优先序 tier）**【修订】：`risk_level=high` 时，无论上述路由结果如何，最终 decision 强制收敛到 `{observe, fallback}`（apply/gray/review 一律降为 observe，reason 追加 `RISK_CLAMPED`）——【修订】v2.0 将其排在优先序表末行，会被误读为最低优先级条件；`RISK_CLAMPED`【修订】为新增 reason_code（钳制发生必须可观测）。
- **E = 执行内置信度降级**（不参与路径决策）：在 D 给定 decision 内，按置信度生成 `action_profile`（step_scale / circuit_breaker），接口仅 `decision` 传递，消除双判冲突。
- **D 是唯一写 `decision` 的地方**；现有 `regime_router` 3 态 / `super_learning.observe` 全部收敛为 D 的输入而非输出。

### 6.2 EWC 抗灾难性遗忘（P0-2 补齐项）

`src/core/learning/ewc.py`：
- 训练后计算 Fisher 信息矩阵（对角近似，top-k 参数），随模型版本固化到 `models/ewc/<version>/fisher.json`
- 增量训练 `partial_fit` 时惩罚项 `λ·Σ F_i·(θ_i − θ*_i)²` 注入 loss（接入点：`IncrementalModelWrapper.partial_fit`，incremental_learning.py:238）
- 接入 `incremental_learning.py` 的 `IncrementalModelWrapper`（:206）；EWC 关闭时行为逐位不变（默认 λ=0 直到 A/B 实验开启）
- 【修订】补内存护栏：Fisher 计算 top-k 默认 ≤1e5 参数、`models/ewc/` 保留最近 3 个版本自动清理——7907MB 单机，对齐 PL5_NUM_THREADS / 内存门（>85% 拦截）范式，防 EWC 成为新的内存风险点。

### 6.3 trace_id 贯通（对齐 v1.1 D6 / §5.3）

- `trace.py` 提供 contextvar `current_trace_id`；入口调用点（调度主链 + API）创建，响应/审计/指标台账均带同一值
- 验收：`docs/security-governance.md` 的审计样例可直接按 trace_id 串联 decision→rollback→指标

### 6.4 指标消费者注册表（R4 落地）

- `metric_consumer.py`：启动时扫描指标注册，无 consumer 声明的指标输出告警并在 `consumer_matrix.py` 拦截至观测面（不进建议面）。**边界声明**【修订】：R4（指标面）与 R2（建议/产出面）是两张注册表——metric_consumer 管「指标→消费者」，consumer_matrix 管「建议/观察类目→消费者」，拦截动作联动但注册数据不混用，v2.0 两文件职责表述有重叠歧义。
- 现有 `ALERT_PARAM_NOT_PERSISTED`（`src/core/self_learning.py` 写点，行号随在途批次漂移【修订】，v2.0 硬编码 :3558）作为首个整改对象：补 consumer 声明或下线

---

## 7. 里程碑

| 里程碑 | 内容 | 出口条件 |
|---|---|---|
| M0 | 收口在途批次 + 全量回归绿 | lastfailed 清空，HEAD 干净（porcelain 仅剩 spec/docs）【修订】补判定口径 |
| M1 | 协议骨架（错误码/响应/幂等）+ 表征 | T2/T3 验收 |
| M2 | 决策路由 5-way + 门控接线 | T5（=V-R1-1）/T6 验收【修订】v2.0 "T5/T6 + V-R1" 重复计项（Task 5 完工条件即 V-R1-1） |
| M3 | EWC + 生命周期强化 | T4/T7 验收 + V-R3 |
| M4 | 矩阵核验 + 治理文档 + CI 门禁 | V-R2/V-R4 + §5 全绿（覆盖率门此里程碑起启用） |
| M5 | 终验交付（回滚演练） | **v1.1 §8.2** 防死验收全过 + 验收报告【修订】v2.0 裸写 "§8.2"，该节属 v1.1（v2.x 全文无 §8），补文档限定消除悬空引用 |

---

## 8. 二期缓造清单（显式声明）【修订·新增节】

09-19 核对报告缺口 #5 余项中，以下**一期不做、显式登记**（区别于"无声缺失"），二期随对应基础设施一并立项：

| 项 | 缓造理由 |
|---|---|
| `docs/release-process.md` | 一期无独立发布流（版本治理由 Task 7 生命周期覆盖） |
| `docs/security-governance.md` 之外的治理文档拆分 | security-governance 一期由 Task 9 落；其余并入二期 |
| `config/quality-rules.yaml` | 一期质量规则内置于测试断言（consumer_matrix / error_codes_sync 契约测试） |
| `schemas/*.json` | 一期 schema 以 §2 JSON 示例 + request_validator 代码为准；JSON Schema 化属二期接口固化 |
| 独立 `src/adapter/` 包 / PG / Kafka / Prometheus | 一期边界（§1.1）；self_learn_loop 内适配器届时整体迁出 |

---

> **文档结束**
> 关联文档：`超智能自学习系统_SDD_Spec_v1.1_需求评审版_20260917.md`、`docs/audit/spec_recheck_超智自学习Spec_20260919.md`、`超智能自学习系统_SDD_Spec_v2.0_工程落地版_20260919.md`（v2.1 修订底稿）
> **v2.0 → v2.1 修订摘要**：21 项核验发现全闭环——事实修正 3（src/adapter 不实 / feature_config_manager 误名 / OBSERVED_NOT_CONFIRMED 非现有常量）、验收可执行性修复 4（T3 路径与不存在测试 / T2 补测试 / T9 补行 / 干净 env 强制）、自洽性补全 6（code↔decision 映射 / IDEMPOTENT_REPLAY 追加语义 / decision→code 轴错位 / NEED_HUMAN_REVIEW+RISK_CLAMPED 新枚举 / circuit_breaker 枚举 / consumer 双注册表边界）、闭环错位修复 3（consumer_matrix Task 5→10 / Task 8-9 依赖 / M2 重复计项）、治理补全 3（§3.3 测试清单 / §8 缓造清单 / EWC 内存护栏）。
