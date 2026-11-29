# 超智能自学习系统 SDD Spec — v2.0 工程落地版（版本 B）

> **版本**: v2.0（工程落地版，基于 v1.1 需求评审版 + 09-19 全面核对）
> **日期**: 2026-09-19
> **修订依据**: `超智能自学习系统_SDD_Spec_v1.1_需求评审版_20260917.md`（版本 A）+ `docs/audit/spec_recheck_超智自学习Spec_20260919.md`（逐项缺口核对）
> **决策状态**: P0/P1 全部拍板维持（P0-1 种子场景=PL5、P0-2 回放+EWC、P1-1 单租户、P1-2 自主训练+外接默认关）
> **落地原则**: 一期宿主为本仓库单机主链；目录沿用现有 `src/core` 分层，**不新建空壳 domain/service/adapter/infra**；外部基础设施（PostgreSQL/Kafka/Prometheus）以可插拔适配器边界面貌出现，默认实现用现有 json+atomic_io / 任务链 / 指标台账。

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

### 1.3 版本 B 范围（补 v1.1 明确的三件输出）

- §2 接口协议全文（LearningRequest / LearningResponse / 错误码全文 / 幂等规约 / 审计事件）
- §3 目录结构与文件落点（映射到现有 `src/core`）
- §4 任务分工模板（Task 1~11 + Owner 槽位 + 完工条件）
- §5 验收命令（pytest / ruff / 基准脚本，逐项可执行）
- §6 关键模块设计要点（5-way 单一裁决点、EWC、可达性自检接线、trace_id 贯通）

---

## 2. 接口协议全文

### 2.1 统一请求 `LearningRequest`（对齐 v1.1 §3.3）

```json
{
  "request_id": "uuid4",                     // 幂等键，重复提交返回首次结果（§2.4）
  "trace_id": "uuid4",                       // 全链路追踪，响应/审计/指标共用
  "tenant_id": "default",                    // 一期恒 default
  "domain_id": "pl5_prediction",             // 一期恒 pl5_prediction
  "time_window": {"start": "2026-09-01T00:00:00+08:00", "end": "2026-09-19T23:59:59+08:00"},
  "risk_level": "low | mid | high",          // high 仅允许 observe/fallback
  "payload": {
    "feature_snapshot": {"schema_version": "20260624", "feature_cols": ["..."], "values": [...]},
    "suggestion_candidates": [{"type": "...", "params": {...}, "consumer_hint": "..."}]
  },
  "dry_run": false
}
```

字段规则（落地到 `request_validator.py` + 复用 `src/core/data/validator.py`）：
- `request_id`/`trace_id`: 必需，UUID 格式校验，非法即 REJECTED(`INVALID_INPUT`)
- `time_window`: ISO8601 含时区，禁 naive/aware 混比（PL5 教训）
- `risk_level`=high 时 decision 白名单 `{observe, fallback}`
- `payload` 特征快照必须带 `schema_version`，与 `feature_config_manager` 契约比对，不匹配即 REJECTED(`CONTRACT_MISMATCH`)

### 2.2 统一响应 `LearningResponse`（对齐 v1.1 §3.4）

```json
{
  "code": "SUCCESS | REJECTED | DEGRADED | ERROR",
  "decision": "apply | gray | review | fallback | observe",
  "request_id": "...", "trace_id": "...",
  "reason_codes": ["GATE_BELOW_THRESHOLD"],
  "action_profile": {"step_scale": 0.8, "circuit_breaker": "armed"},
  "evidence": {"gate": "admission_v2", "p_value": 0.003, "reachable": true},
  "rollback_ref": "version_id_or_null"
}
```

### 2.3 统一错误码表（落盘 `docs/error_codes.md`；`reason_codes` 为受控枚举，与审计/指标共用词表，禁止自由文本）

| code | reason_codes 示例 | 语义 | 一期映射到现有代码 |
|---|---|---|---|
| SUCCESS | — | 建议按 decision 执行/归口 | — |
| REJECTED | INVALID_INPUT / CONTRACT_MISMATCH / GATE_BELOW_THRESHOLD / OBSERVED_NOT_CONFIRMED / IDEMPOTENT_REPLAY | 拦截或幂等回放 | `admission_gate` BELOW_GATE、观测归口 |
| DEGRADED | FALLBACK_ACTIVATED / CIRCUIT_BREAKER_TRIPPED / STRUCTURALLY_UNREACHABLE / DEPENDENCY_DOWN | 降级执行 | `check_reachability` fail-closed、调度 retry |
| ERROR | CONSUMER_MISSING / INTERNAL_ERROR / SECURITY_VIOLATION | 拒绝执行，告警 | `unified_error_handler` |

受控词表注册表：`src/core/self_learn_loop/error_codes.py`，由 `docs/error_codes.md` 单源生成（对齐 config 单源范式）。

### 2.4 幂等规约（新实现，v1.1 验收依赖）

- **语义**: 同一 `request_id` 在 TTL 窗口（默认 24h）内重复提交 → 返回首次响应的缓存副本，不重复执行学习/推理；响应带 `reason_codes=["IDEMPOTENT_REPLAY"]`。
- **实现**: `src/core/self_learn_loop/idempotency.py`
  - 存储：日志目录 `logs/idempotency/<request_id>.json`（原子写），进程内 LRU 缓存（上限 10k，TTL 清理，对齐 TTL 限流清理范式）
  - 关键路径：校验 → 查幂等 → (缓存命中则回放) → 执行 → 写响应 + 标记
  - 仅缓存 `decision != ERROR` 的结果；ERROR 不缓存。
- **测试**: `tests/unit/test_idempotency.py`（重复提交 / TTL 过期 / ERROR 不缓存 / 并发同键）。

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

每个 `event_type` 必须声明 consumer（R4）；无消费者的 event_type 不得上线（`consumer_matrix.py` 核验）。

---

## 3. 目录结构与文件落点

**原则**: 不新建空壳目录；新模块落 `src/core/self_learn_loop/`（闭环专用子包），适配层落 `src/adapter/` 一个实际存在的目录（现有 `src/adapter` 为空目录，作为适配器落户点）。

### 3.1 新增文件清单

| Spec 职责 | 落点 | 动作 |
|---|---|---|
| 统一请求入口 + schema 校验 | `src/core/self_learn_loop/request_validator.py` | 新建（复用 `src/core/data/validator.py` 校验原语） |
| 统一错误码词表 | `src/core/self_learn_loop/error_codes.py` | 新建（由 `docs/error_codes.md` 生成） |
| 幂等 | `src/core/self_learn_loop/idempotency.py` | 新建 |
| 统一表征对象 | `src/core/self_learn_loop/representation.py` | 新建（包装 `feature_version_manager` 契约，含序列化/反序列化 + 契约校验） |
| 5-way 决策单一裁决点 | `src/core/self_learn_loop/decision_router.py` | 新建（§6.1，接入现有 gates） |
| 统一响应构造 | `src/core/self_learn_loop/response.py` | 新建 |
| 产出-消费矩阵核验（R2/V-R2-1） | `src/core/self_learn_loop/consumer_matrix.py` | 新建（扫描建议类目 ↔ consumer 声明） |
| trace_id 上下文 | `src/core/self_learn_loop/trace.py` | 新建（contextvar 贯通响应/审计/指标） |
| 审计日志落盘 | `src/core/self_learn_loop/audit_log.py` | 新建（原子写 jsonl，schema 见 §2.5） |
| 指标消费者注册表（R4） | `src/core/self_learn_loop/metric_consumer.py` | 新建（指标→消费者声明，无消费者拦截上线） |
| EWC 抗遗忘 | `src/core/learning/ewc.py` | 新建（§6.2，接入 `incremental_learning.py`） |
| 存储适配器 | `src/adapter/storage_adapter.py` | 新建（默认 json+atomic_io；二期换 PG 仅改此处） |
| 队列适配器 | `src/adapter/queue_adapter.py` | 新建（默认直连空实现；二期换 Kafka） |

### 3.2 复用（增强不重建）

| 现有模块 | 复用方式 |
|---|---|
| `src/core/self_learn_guidance/admission_gate.py` | 适用性门 + `check_reachability` 直接接入决策路由 |
| `src/core/adaptive/signal_gate.py` | 信号稳定门接入 |
| `src/core/data/validator.py` | 校验原语 |
| `src/core/learning/experience_replay.py` | 回放 + merit 账本（by_model_recent）作为 apply 决策输入 |
| `src/core/models/model_version_manager.py` + `src/agents/model_registry.py` | 版本注册/回滚，接入 `rollback_ref` |
| `src/core/utils/unified_error_handler.py` | 异常→错误码映射 |
| `src/core/utils/atomic_io.py` | 所有写路径 |
| `src/tools/orchestrator.py` / `src/core/events/event_bus.py` | 事件接线 |

---

## 4. 任务分工模板（Task 1~11）

Owner 槽位留空待填；完工条件 = §5 对应验收命令通过。

| # | 模块 | Owner | 依赖 | 交付物 | 完工条件 |
|---|---|---|---|---|---|
| 1 | 基线与边界 | ____ | — | `docs/baseline_report.md`（测试通过数/延迟/漂移基线） | `pytest tests -q` 全绿基线记录 |
| 2 | 输入治理 + 幂等 | ____ | 1 | `request_validator.py`、`idempotency.py`、`docs/error_codes.md` | T2 验收（§5.2） |
| 3 | 统一表征 + 契约 | ____ | 2 | `representation.py`、契约测试 | T3 验收 |
| 4 | 学习引擎（回放+EWC） | ____ | 3 | `ewc.py`、增量接入 | T4 验收（EWC 消融基线） |
| 5 | 三道门控 + 可达性 | ____ | 4 | gates 接入 + `consumer_matrix.py` | V-R1-1 |
| 6 | 决策路由（D/E 解耦） | ____ | 5 | `decision_router.py`、`response.py` | T6 验收（5-way 全覆盖） |
| 7 | 版本治理 + 灰度 | ____ | 6 | 生命周期全套（TTL/回滚/register 幂等） | V-R3-1~4 |
| 8 | 可观测 + 消费者定义 | ____ | 并行 | `metric_consumer.py`、告警接线 | V-R4-1 |
| 9 | 安全 + 审计 | ____ | 并行 | `audit_log.py`、`trace.py`、`docs/security-governance.md` | T9 验收 |
| 10 | 闭环可达性核验 | ____ | 5/7/8 | 产出-消费矩阵 + 跨日组合测试 | V-R2-1、V-R3-3 |
| 11 | 终验与交付 | ____ | 全部 | 回滚演练 + 验收报告 | §5 全绿 |

---

## 5. 验收命令（逐项可执行）

### 5.1 门禁基线（必须先全绿）

```bash
ruff check src scripts                 # 0 error（CI 同口径）
python -m pytest tests -q              # 全量回归，lastfailed 必须为空
```

### 5.2 各 Task 验收命令

| 验收项 | 命令 |
|---|---|
| T2 幂等 / 错误码 | `pytest tests/unit/test_idempotency.py tests/unit/test_unified_error_handler.py -q` |
| T3 表征契约 | `pytest tests/unit/test_preview_contract_failure.py tests/unit/test_feature_version_manager.py -q` |
| T4 EWC 消融 | `pytest tests/unit/test_ewc.py -q`（含"灾难性遗忘注入→EWC 缓解"用例） |
| V-R1-1 门控可达 | `pytest tests/unit/test_admission_reachability.py -q` |
| V-R2-1 产出-消费矩阵 | `pytest tests/unit/test_consumer_matrix.py -q`（新建） |
| V-R2-2 近期战绩 | `pytest tests/unit/test_replay_weight_alldegrade_guard.py tests/unit/test_recency_governance.py -q` |
| V-R3-1~3 生命周期 | `pytest tests/test_phase2_ab_ttl.py -q` |
| V-R3-4 坏模型回滚 | `pytest tests/unit/test_rollback_chain.py -q`（新建，注入坏模型→回滚≤5min→影响日志） |
| V-R4-1 指标消费者 | `pytest tests/unit/test_metric_consumer.py -q`（新建） |
| T6 5-way 决策 | `pytest tests/unit/test_decision_router.py -q`（apply/gray/review/fallback/observe 各路径） |
| 覆盖率门禁 | `python -m pytest tests -q --cov=src --cov-fail-under=80 --cov-report=term-missing`（关键模块 `--cov-fail-under=90`） |

### 5.3 性能基准（SLA P95<300ms / 超时 3s）

```bash
python scripts/benchmark/decision_latency.py   # 基准集实测，输出 P95/P99 到 docs/baseline_report.md
```

（`scripts/benchmark/` 为新建目录；一期先落决策链基准脚本。）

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
- **唯一裁决 D**（`decision_router.py` 的 `route()`）: 按以下优先序输出 `decision`——

| 条件 | decision | 一期接线 |
|---|---|---|
| 任一依赖异常 / 超时 / 门不可达 | fallback | `check_reachability` fail-closed、调度 retry |
| `admission_gate` BELOW_GATE / OBSERVED_NOT_CONFIRMED | observe → 观测台账 `observations.jsonl` | 现有归口 |
| signal_gate EDGE_DETECTED（影子期） | gray | `shadow_track` 影子跟踪 |
| 不确定度高 / 异议样本多 / 适用性分中位 | review | `bayesian_uncertainty` 输出 |
| 全门通过 + 低不确定度 | apply | merit 账本作为参数输入 |
| `risk_level=high` | 强制 observe/fallback 白名单 | §2.1 |

- **E = 执行内置信度降级**（不参与路径决策）：在 D 给定 decision 内，按置信度生成 `action_profile`（step_scale / circuit_breaker），接口仅 `decision` 传递，消除双判冲突。
- **D 是唯一写 `decision` 的地方**；现有 `regime_router` 3 态 / `super_learning.observe` 全部收敛为 D 的输入而非输出。

### 6.2 EWC 抗灾难性遗忘（P0-2 补齐项）

`src/core/learning/ewc.py`：
- 训练后计算 Fisher 信息矩阵（对角近似，top-k 参数），随模型版本固化到 `models/ewc/<version>/fisher.json`
- 增量训练 `partial_fit` 时惩罚项 `λ·Σ F_i·(θ_i − θ*_i)²` 注入 loss
- 接入 `incremental_learning.py` 的 `IncrementalModelWrapper`；EWC 关闭时行为逐位不变（默认 λ=0 直到 A/B 实验开启）

### 6.3 trace_id 贯通（对齐 v1.1 D6 / §5.3）

- `trace.py` 提供 contextvar `current_trace_id`；入口调用点（调度主链 + API）创建，响应/审计/指标台账均带同一值
- 验收：`docs/security-governance.md` 的审计样例可直接按 trace_id 串联 decision→rollback→指标

### 6.4 指标消费者注册表（R4 落地）

- `metric_consumer.py`：启动时扫描指标注册，无 consumer 声明的指标输出告警并在 `consumer_matrix.py` 拦截至观测面（不进建议面）
- 现有 `ALERT_PARAM_NOT_PERSISTED`（self_learning.py:3558 仅写台账）作为首个整改对象：补 consumer 声明或下线

---

## 7. 里程碑

| 里程碑 | 内容 | 出口条件 |
|---|---|---|
| M0 | 收口在途批次 + 全量回归绿 | lastfailed 清空，HEAD 干净 |
| M1 | 协议骨架（错误码/响应/幂等）+ 表征 | T2/T3 验收 |
| M2 | 决策路由 5-way + 门控接线 | T5/T6 验收 + V-R1 |
| M3 | EWC + 生命周期强化 | T4/T7 验收 + V-R3 |
| M4 | 矩阵核验 + 治理文档 + CI 门禁 | V-R2/V-R4 + §5 全绿 |
| M5 | 终验交付（回滚演练） | §8.2 防死验收全过 + 验收报告 |

---

> **文档结束**
> 关联文档：`超智能自学习系统_SDD_Spec_v1.1_需求评审版_20260917.md`、`docs/audit/spec_recheck_超智自学习Spec_20260919.md`