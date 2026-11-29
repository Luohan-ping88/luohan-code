"""Lockbox 读取/守卫/冻结脚本单测。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.core.evaluation.lockbox import (
    assert_unlocked,
    is_locked,
    load_lockbox,
    lockbox_periods,
)

ROOT = Path(__file__).resolve().parents[2]


def _write_lockbox(path: Path, periods: list[int]) -> Path:
    payload = {
        "schema": "pl5.lockbox/1.0",
        "periods": periods,
        "n_periods": len(periods),
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_load_and_query_lockbox(tmp_path: Path) -> None:
    path = _write_lockbox(tmp_path / "lockbox.json", [2026300, 2026301, 2026302])
    data = load_lockbox(path)
    assert lockbox_periods(data) == {2026300, 2026301, 2026302}
    assert is_locked(2026301, data) is True
    assert is_locked("2026303", data) is False
    assert is_locked(2026301, None) is False


def test_assert_unlocked_raises_on_overlap(tmp_path: Path) -> None:
    data = load_lockbox(_write_lockbox(tmp_path / "lockbox.json", [2026300, 2026301]))
    with pytest.raises(RuntimeError, match="lockbox"):
        assert_unlocked([2026299, 2026300], data, context="unit")


def test_assert_unlocked_passes_without_overlap(tmp_path: Path) -> None:
    data = load_lockbox(_write_lockbox(tmp_path / "lockbox.json", [2026300]))
    assert_unlocked([2026298, 2026299], data)


def test_freeze_lockbox_script_builds_last_periods(tmp_path: Path) -> None:
    csv_path = tmp_path / "processed.csv"
    df = pd.DataFrame(
        {
            "period": [2026298, 2026299, 2026300, 2026301, 2026302],
            "wan": [1, 2, 3, 4, 5],
            "qian": [1, 2, 3, 4, 5],
            "bai": [1, 2, 3, 4, 5],
            "shi": [1, 2, 3, 4, 5],
            "ge": [1, 2, 3, 4, 5],
        }
    )
    df.to_csv(csv_path, index=False)

    spec = importlib.util.spec_from_file_location(
        "freeze_lockbox",
        ROOT / "scripts" / "experiments" / "freeze_lockbox.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    lockbox = module.build_lockbox(csv_path, 3)
    assert lockbox["n_periods"] == 3
    assert lockbox["periods"] == [2026300, 2026301, 2026302]
    assert lockbox["period_start"] == 2026300
    assert lockbox["period_end"] == 2026302
    assert len(lockbox["source_sha256"]) == 64
    assert np.issubdtype(type(lockbox["period_start"]), np.integer)
