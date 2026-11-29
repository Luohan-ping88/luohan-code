"""Prospective lockbox 构建与评估单测。"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from scripts.experiments.build_prospective_lockbox import build
from scripts.experiments.run_prospective_lockbox_eval import build_report


def _write_processed(path: Path, periods: list[int]) -> None:
    df = pd.DataFrame(
        {
            "period": periods,
            "wan": [1] * len(periods),
            "qian": [2] * len(periods),
            "bai": [3] * len(periods),
            "shi": [4] * len(periods),
            "ge": [5] * len(periods),
        }
    )
    df.to_csv(path, index=False)


def test_build_prospective_sync(tmp_path: Path) -> None:
    csv_path = tmp_path / "processed.csv"
    _write_processed(csv_path, [2026301, 2026302, 2026303, 2026304, 2026305])
    data = build(start_period=2026303, min_periods=2, processed_path=csv_path, sync=True)
    assert data["periods"] == [2026303, 2026304, 2026305]
    assert data["n_periods"] == 3
    assert data["status"] == "ready_for_eval"
    assert data["start_period"] == 2026303


def test_build_prospective_open_when_insufficient(tmp_path: Path) -> None:
    csv_path = tmp_path / "processed.csv"
    _write_processed(csv_path, [2026301, 2026302])
    data = build(start_period=2026303, min_periods=2, processed_path=csv_path, sync=True)
    assert data["periods"] == []
    assert data["status"] == "open"


def test_eval_not_ready_when_lockbox_empty(tmp_path: Path) -> None:
    lockbox = tmp_path / "prospective.json"
    lockbox.write_text(json.dumps({"periods": []}), encoding="utf-8")
    csv_path = tmp_path / "processed.csv"
    _write_processed(csv_path, [2026301, 2026302])
    archive = tmp_path / "archive.json"
    archive.write_text("{}", encoding="utf-8")
    report = build_report(lockbox, csv_path, archive, min_periods=2)
    assert report["status"] == "NOT_READY"


def test_eval_waiting_production(tmp_path: Path) -> None:
    csv_path = tmp_path / "processed.csv"
    _write_processed(csv_path, [2026301, 2026302, 2026303, 2026304])
    lockbox = tmp_path / "prospective.json"
    lockbox.write_text(json.dumps({"periods": [2026303, 2026304]}), encoding="utf-8")
    archive = tmp_path / "archive.json"
    archive.write_text("{}", encoding="utf-8")
    report = build_report(lockbox, csv_path, archive, min_periods=2)
    assert report["status"] == "WAITING_PRODUCTION"
    assert report["production"]["covered"] == 0
    assert "frequency_expanding" in report["baselines"]
    assert "uniform" in report["baselines"]
    assert report["paired"]["frequency_vs_uniform"]["n"] == 10
