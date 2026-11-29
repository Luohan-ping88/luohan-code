"""实验注册表单测。"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.core.evaluation.experiment_registry import (
    append_experiment,
    load_registry,
    validate_experiment,
)


def _record(exp_id: str = "EXP-20261113-01", status: str = "draft") -> dict:
    return {
        "experiment_id": exp_id,
        "hypothesis": "校准后的 Stacking 在 lockbox 上 log loss 优于当前生产",
        "primary_metric": "log_loss",
        "status": status,
        "owner": "algorithm",
    }


def test_append_and_load(tmp_path: Path) -> None:
    path = tmp_path / "registry.json"
    registry = append_experiment(_record(), path)
    assert len(registry["experiments"]) == 1
    loaded = load_registry(path)
    assert loaded["experiments"][0]["experiment_id"] == "EXP-20261113-01"
    assert loaded["experiments"][0]["created_at"]


def test_duplicate_id_raises(tmp_path: Path) -> None:
    path = tmp_path / "registry.json"
    append_experiment(_record(), path)
    with pytest.raises(ValueError, match="已存在"):
        append_experiment(_record(), path)


def test_invalid_status_raises() -> None:
    with pytest.raises(ValueError, match="status"):
        validate_experiment(_record(status="done"))


def test_missing_fields_raise() -> None:
    with pytest.raises(ValueError, match="缺少"):
        validate_experiment({"experiment_id": "EXP-1", "status": "draft"})


def test_id_prefix_required() -> None:
    bad = _record()
    bad["experiment_id"] = "20261113-01"
    with pytest.raises(ValueError, match="EXP-"):
        validate_experiment(bad)
