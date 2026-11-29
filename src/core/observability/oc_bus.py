"""OC 统一观测总线（看得全）。

纯 stdlib，只追加 JSONL，统一事件 schema。所有 OC 采集器把事件写到这里；
不做任何控制流改动，绝不影响生产主链。

事件 schema（每条一行 JSON）:
    {
      "schema_version": "oc.bus/1.0",
      "ts": <unix float>, "ts_iso": "<UTC+8 iso>",
      "period": <str|null>, "task": <str|null>, "span": <str|null>,
      "source": <子系统名>, "kind": <事件类型>,
      "correlation_id": <12hex>, "payload": { ... }
    }
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

EVENT_SCHEMA_VERSION = "oc.bus/1.0"
_TZ = timezone(timedelta(hours=8))


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, _TZ).isoformat()


class OcBus:
    """只追加的观测事件总线。mode='w' 在初始化时清空既有总线文件。"""

    def __init__(self, path: Path, mode: str = "w"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._buf: list[dict] = []
        if mode == "w" and self.path.exists():
            # 离线构建每次产出全新总线；运行期若用 'a' 则追加。
            # 原地清空（保留文件，避免 read_text 在已删除文件上报错）。
            self.path.write_text("", encoding="utf-8")

    def emit(
        self,
        *,
        source: str,
        kind: str,
        payload: dict,
        period: Optional[str] = None,
        task: Optional[str] = None,
        span: Optional[str] = None,
        correlation_id: Optional[str] = None,
    ) -> dict:
        if correlation_id is None:
            correlation_id = uuid.uuid4().hex[:12]
        rec = {
            "schema_version": EVENT_SCHEMA_VERSION,
            "ts": time.time(),
            "ts_iso": _iso(time.time()),
            "period": period,
            "task": task,
            "span": span,
            "source": source,
            "kind": kind,
            "correlation_id": correlation_id,
            "payload": payload,
        }
        self._buf.append(rec)
        return rec

    def flush(self) -> int:
        if not self._buf:
            return 0
        with self.path.open("a", encoding="utf-8") as fh:
            for rec in self._buf:
                fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        n = len(self._buf)
        self._buf.clear()
        return n

    def count(self) -> int:
        return len(self._buf)
