"""统一的「降级」语义（2026-12-29 落地项 P1-2 的最小可落地切片）。

修复前：``src/`` 中有 1318 处 ``except Exception``，失败常被降级为 WARNING 后继续，
却没有任何结构化信号，日循环可以「20/20 成功」而实际空转。

本模块提供唯一的降级入口：
    with degrade("data.load_local", reason="network_unavailable"):
        ...
- 记录一条结构化 ``[DEGRADED]`` 日志（含操作名、异常类型、原因）；
- 累加进程级计数器，供运行报告/健康检查读取（:func:`degraded_snapshot`）；
- ``reraise=True`` 时保留原异常语义（用于「必须失败」的路径）。

注意：本模块只做「留痕 + 计数」，不改变原有控制流；调用点按需逐步迁移。
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime

from src.core.utils.logger import setup_logging

logger = setup_logging(__name__)

_LOCK = threading.Lock()
_EVENTS: list["DegradedEvent"] = []


@dataclass(frozen=True)
class DegradedEvent:
    operation: str
    error_type: str
    message: str
    reason: str = ""
    at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict:
        return {
            "operation": self.operation,
            "error_type": self.error_type,
            "message": self.message,
            "reason": self.reason,
            "at": self.at,
        }


def record_degraded(operation: str, exc: BaseException, reason: str = "") -> DegradedEvent:
    event = DegradedEvent(
        operation=operation,
        error_type=type(exc).__name__,
        message=str(exc)[:500],
        reason=reason,
    )
    with _LOCK:
        _EVENTS.append(event)
    logger.warning(
        "[DEGRADED] op=%s error=%s reason=%s message=%s",
        event.operation,
        event.error_type,
        reason or "-",
        event.message,
    )
    return event


@contextmanager
def degrade(operation: str, *, reason: str = "", reraise: bool = False):
    """把操作内部异常统一登记为降级事件。"""
    try:
        yield
    except Exception as exc:  # 降级入口按设计捕获全部异常（ruff.toml 未启用 BLE001）
        record_degraded(operation, exc, reason)
        if reraise:
            raise


def degraded_snapshot(reset: bool = False) -> dict:
    """当前进程的降级事件快照（可直接写入运行报告）。"""
    with _LOCK:
        events = [e.to_dict() for e in _EVENTS]
        if reset:
            _EVENTS.clear()
    by_op: dict[str, int] = {}
    for e in events:
        by_op[e["operation"]] = by_op.get(e["operation"], 0) + 1
    return {"count": len(events), "by_operation": by_op, "events": events}
