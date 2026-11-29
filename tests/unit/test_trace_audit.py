# -*- coding: utf-8 -*-
"""trace + audit_log 合测（M4-T9，SDD Spec v2.1 §6.3 / §2.5）。

覆盖：contextvar 幂等/隔离、事件 schema 完整性、consumer fail-closed、
reason 自由文本拒绝、jsonl 落盘读回、trace_id 串联（审计↔响应同源）。
"""

from __future__ import annotations

import threading

import pytest

from src.core.self_learn_loop.audit_log import AUDIT_CONSUMERS, EVENT_TYPES, AuditError, AuditLog
from src.core.self_learn_loop.trace import ensure_trace_id, get_trace_id, new_trace_id, set_trace_id

# ---------- trace.py ----------


def test_ensure_trace_id_idempotent():
    tid = ensure_trace_id()
    assert tid == ensure_trace_id() == get_trace_id()


def test_set_and_get_roundtrip():
    tid = new_trace_id()
    set_trace_id(tid)
    assert get_trace_id() == tid


def test_fresh_context_returns_none():
    """新 context（线程）内未设置 → None（不静默伪造关联）。"""
    got: list = []

    def worker():
        got.append(get_trace_id())

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    assert got == [None]


def test_thread_isolation():
    """线程间 contextvar 隔离：主线程的 trace 不泄漏到子线程。"""
    ensure_trace_id()
    child: list = []

    def worker():
        child.append(get_trace_id())
        child.append(ensure_trace_id())  # 子线程内自建

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    assert child[0] is None
    assert child[1] is not None
    assert get_trace_id() != child[1]


# ---------- audit_log.py ----------


@pytest.fixture()
def audit(tmp_path) -> AuditLog:
    return AuditLog(logs_dir=tmp_path)


def test_all_event_types_have_consumers():
    """§2.5 硬约束：每个受控 event_type 都必须已声明 consumer。"""
    missing = [e for e in EVENT_TYPES if not AUDIT_CONSUMERS.get(e)]
    assert missing == []


def test_log_roundtrip_with_trace(audit):
    tid = new_trace_id()
    set_trace_id(tid)
    ev = audit.log("decision_apply", request_id="rid-1", object_info={"module": "decision_router"})
    assert ev["consumer"]["who"] == AUDIT_CONSUMERS["decision_apply"]["who"]  # consumer 自动注入
    events = audit.read_events(trace_id=tid)
    assert len(events) == 1
    assert events[0]["event_type"] == "decision_apply"
    assert events[0]["trace_id"] == tid


def test_unknown_event_type_rejected(audit):
    with pytest.raises(AuditError) as ei:
        audit.log("bogus_event")
    assert ei.value.reason_code == "INVALID_INPUT"


def test_consumer_missing_fail_closed(audit, monkeypatch):
    """无声明的 event_type 不得上线（模拟词表新增但漏声明 consumer）。"""
    import src.core.self_learn_loop.audit_log as al

    monkeypatch.setattr(al, "AUDIT_CONSUMERS", {k: v for k, v in AUDIT_CONSUMERS.items() if k != "rollback"})
    with pytest.raises(AuditError) as ei:
        audit.log("rollback")
    assert ei.value.reason_code == "CONSUMER_MISSING"


def test_free_text_reason_rejected(audit):
    with pytest.raises(AuditError) as ei:
        audit.log("gate_fail", reason_codes=["随便写的"])
    assert ei.value.reason_code == "INVALID_INPUT"


def test_schema_fields_complete(audit):
    ev = audit.build_event("register", request_id="r-9")
    for key in ("event_id", "trace_id", "request_id", "event_type", "ts", "subject", "object", "reason_codes", "consumer"):
        assert key in ev
    assert ev["subject"]["tenant"] == "default"  # P1-1 恒值


def test_trace_id_chain_decision_to_rollback(audit):
    """§6.3 验收口径：同一 trace_id 串联 decision→rollback。"""
    tid = ensure_trace_id()
    audit.log("decision_apply", request_id="r1", object_info={"decision": "apply"})
    audit.log("rollback", request_id="r1", reason_codes=["FALLBACK_ACTIVATED"], trace_id=tid)
    chained = audit.read_events(trace_id=tid)
    assert [e["event_type"] for e in chained] == ["decision_apply", "rollback"]


def test_corrupt_lines_skipped(audit, tmp_path):
    audit.log("register")
    with open(audit.path, "a", encoding="utf-8") as f:
        f.write("{{{broken json\n")
    audit.log("resume")
    assert len(audit.read_events()) == 2  # 损坏行跳过不炸
