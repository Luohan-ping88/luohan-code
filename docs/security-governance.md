# 安全治理（SDD Spec v2.1 §2.5 / §6.3，M4-T9）

> **版本**: v1.0（2026-09-19）｜ 上游：`超智能自学习系统_SDD_Spec_v2.1_工程落地版_20260919.md`
> 本文是审计事件 schema 与消费者声明机制的**落盘文档**（v1.1 §3.4 引用、09-19 核对报告缺口 #5 之一）。

## 1. 审计事件 schema

落点：`src/core/self_learn_loop/audit_log.py` → `logs/audit_events.jsonl`（逐行原子追加）。

```json
{
  "event_id": "uuid4",
  "trace_id": "<§6.3 contextvar 同源>",
  "request_id": "<幂等键>",
  "event_type": "decision_apply | decision_review | gate_fail | fallback | rollback | register | resume",
  "ts": "2026-09-19T10:30:00+08:00",
  "subject": {"user": "system", "tenant": "default"},
  "object": {"module": "...", "model_version": "...", "decision": "..."},
  "reason_codes": ["<受控词表，禁自由文本>"],
  "consumer": {"who": "...", "when": "...", "action": "..."}
}
```

硬约束（fail-closed，`tests/unit/test_trace_audit.py` 锁定）：
1. 九个字段缺一拒绝（`INVALID_INPUT`）；
2. `event_type` 不在受控枚举拒绝；
3. **未声明 consumer 的 event_type 不得上线**（`CONSUMER_MISSING`）——consumer 由模块自动注入，调用方不可伪造；
4. `reason_codes` 逐项命中 `error_codes.REASONS` 受控词表。

## 2. event_type 消费者声明表（R4）

| event_type | who | when | action |
|---|---|---|---|
| decision_apply | knowledge_graph | daily | 摄取进因果链 |
| decision_review | human_review_queue | on_demand | 人工评审消费 |
| gate_fail | pre_cycle_audit | daily | RVR 复检登记 |
| fallback | monitor_dashboard | realtime | 降级告警 |
| rollback | audit_dashboard | daily | 回滚链审计 |
| register | phase2_ab_gate | on_event | A/B 实验台账 |
| resume | phase2_ab_gate | on_event | TTL 复活审计 |

## 3. trace_id 贯通（§6.3）

- `trace.trace.ensure_trace_id()` 在入口（调度主链 / API）创建，`contextvar` 承载；
- 响应（`response.build_response`）、审计（`audit_log`）、指标台账取 `get_trace_id()` 同源填充；
- 验收：本文件 §2 表登记的审计面板可按 trace_id 串联 decision→rollback→指标。

## 4. 双注册表边界（§6.4 修订）

| 注册表 | 管辖面 | 落点 | 核验命令 |
|---|---|---|---|
| `consumer_matrix`（R2） | 建议/观察**产出面**（无消费者类目强制降级 observation-only，P-4 同构） | `src/core/self_learn_loop/consumer_matrix.py` | `pytest tests/unit/test_consumer_matrix.py -q` |
| `metric_consumer`（R4） | **指标面**（无消费者指标拦截 + 告警） | `src/core/self_learn_loop/metric_consumer.py` | `pytest tests/unit/test_metric_consumer.py -q` |

拦截动作联动、注册数据不混用。

## 5. 首个整改闭环（P5）

`ALERT_PARAM_NOT_PERSISTED`（原仅写台账无消费者）已在 `metric_consumer` 登记真实消费者
`pre_cycle_deep_audit._consume_param_alerts`（O-4，48h 窗口审计消费）——09-19 晨检实测近 48h 告警数 0，消费链路运行中。
