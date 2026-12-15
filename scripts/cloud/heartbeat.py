"""把本地日循环历史压缩成可入库的"心跳"文件（方案 A -> 方案 B 的交接点）。

为什么需要
----------
``logs/`` 被 .gitignore 排除，GitHub Actions 检出后看不到任何运行历史。
若兜底任务直接读历史文件，会永远判定"无记录"并天天误报。
因此方案 A 每轮结束把最近一轮摘要写进已跟踪目录 ``data/archive/``，
方案 B 只读这个心跳文件即可判断"主执行是否按时成功"。

只写一个小的 JSON（约 300 字节），不写日志、不改模型。
"""

from __future__ import annotations

import json
import os
import socket
from datetime import datetime
from pathlib import Path

from scripts.cloud import policy

HEARTBEAT_REL = Path("data") / "archive" / "cloud_cycle_heartbeat.json"
SCHEMA_VERSION = 1


def build_heartbeat(
    records: list[dict], now: datetime | None = None, enabled: bool = True
) -> dict:
    """从历史记录生成心跳字典（纯函数）。无记录时返回带空字段的心跳。

    ``enabled`` 表示"云端主执行是否已启用"：
      - 仓库内预置的初始心跳为 False（方案 A 尚未上线，方案 B 不得告警）；
      - 方案 A 每轮写入 True，此后方案 B 才按断档/失败判定。
    没有这个开关，CI 检出后看到空心跳会每天误报"无记录"。
    """
    now_local = policy.to_local(now) or datetime.now(policy.LOCAL_TZ)
    run = policy.latest_run(records)
    start = run["start"]
    finish = run["finish"]
    return {
        "schema": SCHEMA_VERSION,
        "enabled": bool(enabled),
        "updated_at": now_local.isoformat(),
        "last_started_at": None if start is None else start["at"].isoformat(),
        "last_finished_at": None if finish is None else finish["at"].isoformat(),
        "exit_code": None if finish is None else finish["exit_code"],
        "duration_sec": None if finish is None else finish.get("duration_sec"),
        "error": None if finish is None else finish.get("error"),
        "records": len(records),
        "host": socket.gethostname(),
    }


def write_heartbeat(
    root: Path,
    history_path: Path | None = None,
    out_path: Path | None = None,
    now: datetime | None = None,
    enabled: bool = True,
) -> Path:
    """读取历史并原子写入心跳文件，返回心跳路径。异常向上抛出（调用方决定是否吞）。"""
    root = Path(root)
    history_path = Path(history_path) if history_path else root / "logs" / (
        "cloud_daily_cycle_history.jsonl"
    )
    out_path = Path(out_path) if out_path else root / HEARTBEAT_REL

    try:
        text = history_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    heartbeat = build_heartbeat(policy.parse_history(text), now=now, enabled=enabled)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(json.dumps(heartbeat, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out_path)
    return out_path


def load_heartbeat(path: Path) -> dict | None:
    """读取心跳；不存在或无法解析返回 None。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None
