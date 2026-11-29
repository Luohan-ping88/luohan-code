# -*- coding: utf-8 -*-
"""审计事件落盘（SDD Spec v2.1 §2.5，M4-T9；R4 消费者声明机制）。

- schema（§2.5）：event_id / trace_id / request_id / event_type / ts / subject /
  object / reason_codes / consumer —— 每个字段必填，缺一拒绝（fail-closed）。
- **event_type 必须在 ``AUDIT_CONSUMERS`` 声明 consumer**，未声明的事件类型不得
  上线（§2.5 硬约束）；consumer 由本模块自动注入（单一事实源，调用方不可伪造）。
- 落盘：``logs/audit_events.jsonl`` 追加写（逐行 json + flush，进程内锁保序）；
  供审计面板按 trace_id 串联 decision→rollback→指标。
- reason_codes 必须全部命中受控词表（复用 error_codes.REASONS，禁自由文本）。
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.self_learn_loop.error_codes import REASONS
from src.core.self_learn_loop.trace import get_trace_id

__all__ = ["AuditError", "AUDIT_CONSUMERS", "AuditLog", "get_audit_log"]

EVENT_TYPES: tuple[str, ...] = (
    "decision_apply",
    "decision_review",
    "gate_fail",
    "fallback",
    "rollback",
    "register",
    "resume",
)

# R4：每个 event_type 的消费者声明（who/when/action）——§2.5 硬约束
AUDIT_CONSUMERS: dict[str, dict[str, str]] = {
    "decision_apply": {"who": "knowledge_graph", "when": "daily", "action": "摄取进因果链"},
    "decision_review": {"who": "human_review_queue", "when": "on_demand", "action": "人工评审消费"},
    "gate_fail": {"who": "pre_cycle_audit", "when": "daily", "action": "RVR 复检登记"},
    "fallback": {"who": "monitor_dashboard", "when": "realtime", "action": "降级告警"},
    "rollback": {"who": "audit_dashboard", "when": "daily", "action": "回滚链审计"},
    "register": {"who": "phase2_ab_gate", "when": "on_event", "action": "A/B 实验台账"},
    "resume": {"who": "phase2_ab_gate", "when": "on_event", "action": "TTL 复活审计"},
}


class AuditError(ValueError):
    """审计事件非法（schema 缺字段 / event_type 无消费者 / reason 自由文本）。"""

    def __init__(self, reason_code: str, message: str):
        super().__init__(f"[{reason_code}] {message}")
        self.reason_code = reason_code


class AuditLog:
    def __init__(self, logs_dir: str | Path | None = None):
        base = Path(logs_dir) if logs_dir else Path("logs")
        base.mkdir(parents=True, exist_ok=True)
        self.path = base / "audit_events.jsonl"
        self._lock = threading.Lock()

    # ---------- 构造 ----------

    def build_event(
        self,
        event_type: str,
        *,
        request_id: str = "",
        object_info: dict[str, Any] | None = None,
        reason_codes: list[str] | None = None,
        trace_id: str | None = None,
        user: str = "system",
        tenant: str = "default",
    ) -> dict:
        """构造并校验一条审计事件（consumer 自动注入）。非法抛 AuditError。"""
        if event_type not in EVENT_TYPES:
            raise AuditError("INVALID_INPUT", f"未知 event_type: {event_type!r}")
        consumer = AUDIT_CONSUMERS.get(event_type)
        if not consumer:
            # §2.5：无消费者的 event_type 不得上线（fail-closed）
            raise AuditError("CONSUMER_MISSING", f"event_type {event_type!r} 未声明消费者，禁止上线")
        for r in reason_codes or []:
            if r not in REASONS:
                raise AuditError("INVALID_INPUT", f"reason {r!r} 不在受控词表（禁自由文本）")
        tid = trace_id or get_trace_id() or ""
        event = {
            "event_id": str(uuid.uuid4()),
            "trace_id": tid,
            "request_id": request_id,
            "event_type": event_type,
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "subject": {"user": user, "tenant": tenant},
            "object": dict(object_info or {}),
            "reason_codes": list(reason_codes or []),
            "consumer": dict(consumer),
        }
        # §2.5 字段完整性：缺一拒绝
        required = ("event_id", "trace_id", "request_id", "event_type", "ts", "subject", "object", "reason_codes", "consumer")
        missing = [k for k in required if k not in event or event[k] in (None,)]
        if missing:
            raise AuditError("INVALID_INPUT", f"审计事件缺字段: {missing}")
        return event

    # ---------- 落盘 ----------

    def append(self, event: dict) -> None:
        """追加一条已构造事件到 jsonl（逐行 + flush；进程内锁保序）。"""
        line = json.dumps(event, ensure_ascii=False)
        with self._lock:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()

    def log(
        self,
        event_type: str,
        *,
        request_id: str = "",
        object_info: dict[str, Any] | None = None,
        reason_codes: list[str] | None = None,
        trace_id: str | None = None,
        user: str = "system",
        tenant: str = "default",
    ) -> dict:
        """构造 + 落盘一步到位。"""
        event = self.build_event(
            event_type,
            request_id=request_id,
            object_info=object_info,
            reason_codes=reason_codes,
            trace_id=trace_id,
            user=user,
            tenant=tenant,
        )
        self.append(event)
        return event

    # ---------- 读取 ----------

    def read_events(self, trace_id: str | None = None) -> list[dict]:
        """读回事件（可按 trace_id 过滤）；文件缺失/损坏行跳过（观测面只读容错）。"""
        if not self.path.exists():
            return []
        out: list[dict] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if trace_id is None or ev.get("trace_id") == trace_id:
                out.append(ev)
        return out


_singleton: AuditLog | None = None
_singleton_lock = threading.Lock()


def get_audit_log() -> AuditLog:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = AuditLog()
        return _singleton
