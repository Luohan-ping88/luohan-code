"""实验注册表（experiment registry）——预注册与状态追踪。

目的
----
把「先看结果再定标准」变为「先注册假设与停止规则，再运行」。每条实验至少包含：

- ``experiment_id``：唯一 ID（建议 ``EXP-YYYYMMDD-NN``）。
- ``hypothesis``：可证伪假设。
- ``primary_metric``：主指标（建议 ``log_loss``）。
- ``status``：draft/running/passed/failed/archived/blocked。
- ``owner``：负责人。

本模块只读写 ``config/experiment_registry.json``，不参与预测/训练。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_REGISTRY = ROOT / "config" / "experiment_registry.json"

VALID_STATUS = frozenset({"draft", "running", "passed", "failed", "archived", "blocked"})
REQUIRED_FIELDS = ("experiment_id", "hypothesis", "primary_metric", "status", "owner")


def _now() -> str:
    return datetime.now().astimezone().isoformat()


def load_registry(path: str | Path = DEFAULT_REGISTRY) -> dict[str, Any]:
    """读取注册表；不存在时返回空骨架。"""
    p = Path(path)
    if not p.exists():
        return {
            "schema": "pl5.experiment_registry/1.0",
            "updated_at": _now(),
            "experiments": [],
        }
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"experiment registry 必须是 JSON object: {p}")
    if not isinstance(raw.get("experiments"), list):
        raw["experiments"] = []
    return raw


def validate_experiment(record: dict[str, Any]) -> None:
    """校验实验记录；不合法抛 ``ValueError``。"""
    if not isinstance(record, dict):
        raise ValueError("experiment 必须是 dict")
    missing = [k for k in REQUIRED_FIELDS if not str(record.get(k, "")).strip()]
    if missing:
        raise ValueError(f"experiment 缺少必填字段: {missing}")
    status = str(record["status"]).strip().lower()
    if status not in VALID_STATUS:
        raise ValueError(f"status 非法: {status}; 允许 {sorted(VALID_STATUS)}")
    record["status"] = status
    exp_id = str(record["experiment_id"]).strip()
    if not exp_id.startswith("EXP-"):
        raise ValueError(f"experiment_id 建议以 EXP- 开头: {exp_id}")


def append_experiment(
    record: dict[str, Any],
    path: str | Path = DEFAULT_REGISTRY,
) -> dict[str, Any]:
    """追加一条实验记录并原子写回；返回完整注册表。"""
    validate_experiment(record)
    registry = load_registry(path)
    existing = {str(x.get("experiment_id")) for x in registry["experiments"]}
    if str(record["experiment_id"]) in existing:
        raise ValueError(f"experiment_id 已存在: {record['experiment_id']}")
    item = dict(record)
    item.setdefault("created_at", _now())
    registry["experiments"].append(item)
    registry["updated_at"] = _now()

    from src.core.utils.atomic_io import atomic_write_json

    atomic_write_json(Path(path), registry)
    return registry
