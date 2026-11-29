"""Lockbox（封存评测集）读取与守卫。

Lockbox 的用途
-------------
把最近一段期号冻结为**只用于最终验收**的样本：调参、特征选择、模型选择、
阈值调整都不得读取它。本模块只提供读取/判定/断言，不负责生成。

文件形态
--------
``experiments/lockbox/lockbox_<timestamp>.json``::

    {
      "schema": "pl5.lockbox/1.0",
      "created_at": "...",
      "source": "data/processed/pl5_processed.csv",
      "source_sha256": "...",
      "n_periods": 500,
      "period_start": 2025803,
      "period_end": 2026302,
      "periods": [2025803, ...]
    }

``latest.json`` 指向最近一次生成的 lockbox（内容相同或为指针）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_LOCKBOX_DIR = ROOT / "experiments" / "lockbox"


def _read_json(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"lockbox 必须是 JSON object: {path}")
    return raw


def load_lockbox(path: str | Path) -> dict[str, Any]:
    """读取 lockbox 文件并做最小校验。"""
    p = Path(path)
    data = _read_json(p)
    periods = data.get("periods")
    if not isinstance(periods, list) or not periods:
        raise ValueError(f"lockbox 缺少非空 periods: {p}")
    data["periods"] = [int(x) for x in periods]
    return data


def load_latest_lockbox(directory: str | Path = DEFAULT_LOCKBOX_DIR) -> dict[str, Any] | None:
    """读取 ``latest.json``；不存在返回 ``None``。"""
    p = Path(directory) / "latest.json"
    if not p.exists():
        return None
    return load_lockbox(p)


def lockbox_periods(lockbox: dict[str, Any]) -> set[int]:
    """返回 lockbox 的期号集合。"""
    return {int(x) for x in lockbox.get("periods", [])}


def is_locked(period: int | str, lockbox: dict[str, Any] | None) -> bool:
    """判断某期是否被 lockbox 封存。"""
    if not lockbox:
        return False
    return int(period) in lockbox_periods(lockbox)


def assert_unlocked(
    periods: Iterable[int | str],
    lockbox: dict[str, Any] | None,
    *,
    context: str = "",
) -> None:
    """若给定期号与 lockbox 有交集则抛出 ``RuntimeError``。

    典型用法：在任何调参/特征选择/模型选择的训练入口前调用，
    防止误用封存样本。
    """
    if not lockbox:
        return
    locked = lockbox_periods(lockbox)
    overlap = sorted({int(p) for p in periods} & locked)
    if overlap:
        prefix = f"{context}: " if context else ""
        raise RuntimeError(
            f"{prefix}检测到 lockbox 期号被用于训练/调参（禁止）: "
            f"{overlap[:10]}{'...' if len(overlap) > 10 else ''}"
        )
