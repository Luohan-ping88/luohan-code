# -*- coding: utf-8 -*-
"""trace_id 上下文贯通（SDD Spec v2.1 §6.3，M4-T9）。

contextvar 承载全链路 trace_id：响应/审计/指标台账共用同一值。
单进程主链一期够用（async 安全）；独立 learner worker（二期）沿 contextvar
语义自然继承。
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar

__all__ = ["new_trace_id", "set_trace_id", "get_trace_id", "ensure_trace_id"]

_current: ContextVar[str | None] = ContextVar("pl5_current_trace_id", default=None)


def new_trace_id() -> str:
    return str(uuid.uuid4())


def set_trace_id(trace_id: str) -> None:
    """显式设置当前上下文 trace_id（入口调用点：调度主链 / API）。"""
    _current.set(trace_id)


def get_trace_id() -> str | None:
    """读当前 trace_id；未设置返回 None（不静默生成，防伪造关联）。"""
    return _current.get()


def ensure_trace_id() -> str:
    """无 trace_id 则生成并绑定；有则复用（幂等）。返回当前值。"""
    tid = _current.get()
    if tid is None:
        tid = new_trace_id()
        _current.set(tid)
    return tid
