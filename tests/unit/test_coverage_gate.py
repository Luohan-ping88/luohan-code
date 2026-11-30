"""coverage_gate 棘轮门禁回归：回退阻断、持平通过、提升可棘轮。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_MODULE_PATH = (
    Path(__file__).resolve().parents[2] / "scripts" / "lint" / "coverage_gate.py"
)
_spec = importlib.util.spec_from_file_location("coverage_gate", _MODULE_PATH)
coverage_gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(coverage_gate)


@pytest.fixture
def env(tmp_path, monkeypatch):
    baseline = tmp_path / "coverage_baseline.json"
    baseline.write_text(
        json.dumps({"total_percent": 45.15, "target_percent": 80.0}), encoding="utf-8"
    )
    monkeypatch.setattr(coverage_gate, "BASELINE_PATH", baseline)
    return tmp_path, baseline


def _report(tmp_path: Path, percent: float) -> Path:
    report = tmp_path / "coverage.json"
    report.write_text(
        json.dumps({"totals": {"percent_covered": percent}}), encoding="utf-8"
    )
    return report


def test_regression_is_blocked(env, capsys):
    tmp_path, _ = env
    assert coverage_gate.check(_report(tmp_path, 44.0)) == 1
    assert "FAIL" in capsys.readouterr().out


def test_no_regression_passes(env):
    tmp_path, _ = env
    assert coverage_gate.check(_report(tmp_path, 45.15)) == 0


def test_improvement_passes_and_prompts_ratchet(env, capsys):
    tmp_path, _ = env
    assert coverage_gate.check(_report(tmp_path, 46.5)) == 0
    assert "snapshot" in capsys.readouterr().out


def test_snapshot_raises_baseline(env):
    tmp_path, baseline = env
    assert coverage_gate.snapshot(_report(tmp_path, 46.5)) == 0
    assert json.loads(baseline.read_text(encoding="utf-8"))["total_percent"] == 46.5
    # 棘轮后，旧水平即为回退
    assert coverage_gate.check(_report(tmp_path, 45.15)) == 1


def test_missing_report_is_error(env, tmp_path):
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(coverage_gate, "DEFAULT_REPORT", tmp_path / "absent.json")
    try:
        assert coverage_gate.main(["--check"]) == 2
    finally:
        monkeypatch.undo()
