"""OC 运行时发射器：主链任务边界的只读埋点（看得透）。

在 auto_scheduler_v8.execute_with_retry 中被调用，纯观测、fail-open、
不改动任何控制流。写入 logs/oc_bus_runtime.jsonl（与离线构建的 oc_bus.jsonl 分离，
避免被离线构建 mode='w' 截断）。纯 stdlib。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

# OC_RUNTIME_ENABLED=False 时完全静默（仍 fail-open）。默认开启：纯只读追加，零行为变更。
OC_RUNTIME_ENABLED = True

# oc_runtime.py -> observability(0)/core(1)/src(2)/PL5(3)
# ⚠️ 命名契约（勿改回 _RUNTIME_BUS / _RUNTIME_DEGRADED_LOG）：tests/conftest.py 的 O-8
# 生产写路径隔离按「全大写 + _PATH/_DIR/_FILE 后缀」反射重定向；以 _BUS/_LOG 结尾会让
# 本模块的写路径**逃出隔离清单**，全量 pytest 会真实追加生产 logs/oc_bus_runtime.jsonl
# （2026-10-14 实测：test_o77 触发 execute_with_retry ⇒ 6 条 span 落生产）。
_RUNTIME_BUS_PATH = Path(__file__).resolve().parents[3] / "logs" / "oc_bus_runtime.jsonl"
_RUNTIME_DEGRADED_LOG_PATH = (
    Path(__file__).resolve().parents[3] / "logs" / "oc_runtime_degraded.log"
)

# 进程内降级计数（落盘也失败时的最后凭证，可经 state 暴露）
_DEGRADED_COUNT = 0


def _record_degraded(kind: str, err: Exception) -> None:
    """fail-open 但**不得静默**：写一条降级痕迹到独立小文件 + 进程内计数。

    仅失败路径调用；自身任何异常都不外抛（连降级日志都写不了时只留内存计数）。
    """
    global _DEGRADED_COUNT
    _DEGRADED_COUNT += 1
    try:
        line = json.dumps(
            {"ts": time.time(), "kind": kind, "error": repr(err)},
            ensure_ascii=False,
        )
        _RUNTIME_DEGRADED_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _RUNTIME_DEGRADED_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass  # 最后兜底：仅内存计数


def _safe_duration_ms(start_time) -> float | None:
    """安全计算耗时（毫秒）。start_time 缺失/类型非法一律回退 None，绝不外抛。"""
    if not start_time:
        return None
    try:
        return round((time.time() - start_time) * 1000, 1)
    except Exception:
        return None


def emit_span(
    *,
    task_name: str,
    phase: str,
    start_time: float | None = None,
    ok: bool | None = None,
    bus_path: Path | None = None,
) -> None:
    """发出一条运行时 span 事件。任何异常都被吞掉，绝不外抛。"""
    if not OC_RUNTIME_ENABLED:
        return
    try:
        rec = {
            "schema_version": "oc.runtime/1.0",
            "ts": time.time(),
            "ts_iso": datetime.now(timezone(timedelta(hours=8))).isoformat(),
            "task": task_name,
            "phase": phase,
            "ok": ok,
            "duration_ms": _safe_duration_ms(start_time),
            "correlation_id": uuid.uuid4().hex[:12],
        }
        target = Path(bus_path) if bus_path else _RUNTIME_BUS_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except Exception as e:
        _record_degraded("emit_span", e)
