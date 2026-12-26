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
    # per-file 基线默认不存在 → 只走全局棘轮，保证本文件用例彼此独立。
    monkeypatch.setattr(
        coverage_gate, "PER_FILE_BASELINE_PATH", tmp_path / "coverage_per_file_baseline.json"
    )
    return tmp_path, baseline


def _report(tmp_path: Path, percent: float, files: dict | None = None) -> Path:
    payload = {"totals": {"percent_covered": percent}}
    if files is not None:
        payload["files"] = {
            path: {"summary": {"percent_covered": pct}} for path, pct in files.items()
        }
    report = tmp_path / "coverage.json"
    report.write_text(json.dumps(payload), encoding="utf-8")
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


# ── per-file 棘轮（2026-12-25）──────────────────────────────────────────
def _per_file_env(tmp_path, monkeypatch, files: dict) -> Path:
    baseline = tmp_path / "coverage_per_file_baseline.json"
    baseline.write_text(
        json.dumps({"scope": "src/app/", "files": files}), encoding="utf-8"
    )
    monkeypatch.setattr(coverage_gate, "PER_FILE_BASELINE_PATH", baseline)
    return baseline


def test_per_file_regression_is_blocked(env, tmp_path, monkeypatch, capsys):
    tmp_path, _ = env
    _per_file_env(tmp_path, monkeypatch, {"src/app/big.py": 60.0})
    report = _report(tmp_path, 45.15, files={"src/app/big.py": 58.0})
    assert coverage_gate.check(report) == 1
    assert "per-file" in capsys.readouterr().out


def test_per_file_without_regression_passes(env, tmp_path, monkeypatch):
    tmp_path, _ = env
    _per_file_env(tmp_path, monkeypatch, {"src/app/big.py": 60.0})
    assert coverage_gate.check(_report(tmp_path, 45.15, files={"src/app/big.py": 60.4})) == 0


def test_per_file_missing_from_report_only_warns(env, tmp_path, monkeypatch, capsys):
    tmp_path, _ = env
    _per_file_env(tmp_path, monkeypatch, {"src/app/removed.py": 60.0})
    assert coverage_gate.check(_report(tmp_path, 45.15, files={"src/app/other.py": 10.0})) == 0
    assert "WARN" in capsys.readouterr().out


def test_snapshot_writes_per_file_scope(env, tmp_path, monkeypatch):
    tmp_path, _ = env
    baseline = _per_file_env(tmp_path, monkeypatch, {})
    monkeypatch.setattr(
        coverage_gate,
        "collect_provenance",
        lambda: {
            "measured_commit": "abc123",
            "measured_tree_sha": "tree456",
            "ci_run_url": None,
            "is_shallow": True,
        },
    )
    report = _report(
        tmp_path,
        45.15,
        files={"src/app/a.py": 12.345, "src/core/b.py": 99.0},
    )
    assert coverage_gate.snapshot(report) == 0
    payload = json.loads(baseline.read_text(encoding="utf-8"))
    assert payload["files"] == {"src/app/a.py": 12.35}  # 只登记 scope 内文件
    assert payload["measured_commit"] == "abc123"
    assert payload["measured_tree_sha"] == "tree456"
    assert payload["ci_run_url"] is None
    assert payload["measured_by"].count("--cov=") == 1
    assert payload["verify_commands"]


def test_snapshot_supports_multiple_scopes(env, tmp_path, monkeypatch):
    tmp_path, _ = env
    baseline = tmp_path / "coverage_per_file_baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "scope": "src/app/ + src/core/evaluation/",
                "scopes": ["src/app/", "src/core/evaluation/"],
                "files": {},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(coverage_gate, "PER_FILE_BASELINE_PATH", baseline)
    monkeypatch.setattr(
        coverage_gate,
        "collect_provenance",
        lambda: {
            "measured_commit": "c",
            "measured_tree_sha": "t",
            "ci_run_url": "https://ci/run/1",
            "is_shallow": False,
        },
    )
    report = _report(
        tmp_path,
        45.15,
        files={
            "src/app/a.py": 10.0,
            "src/core/evaluation/b.py": 20.0,
            "src/core/other/c.py": 30.0,
        },
    )
    assert coverage_gate.snapshot(report) == 0
    payload = json.loads(baseline.read_text(encoding="utf-8"))
    assert payload["files"] == {
        "src/app/a.py": 10.0,
        "src/core/evaluation/b.py": 20.0,
    }
    assert payload["scopes"] == ["src/app/", "src/core/evaluation/"]
    assert payload["ci_run_url"] == "https://ci/run/1"
    assert payload["measured_by"] == (
        "python -m pytest tests/unit --cov=src/app --cov=src/core/evaluation --cov-report=json"
    )


def test_snapshot_per_file_does_not_touch_global_baseline(env, tmp_path, monkeypatch):
    tmp_path, global_baseline = env
    per_file = tmp_path / "coverage_per_file_baseline.json"
    per_file.write_text(
        json.dumps({"scopes": ["src/app/", "src/core/evaluation/"], "files": {}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(coverage_gate, "PER_FILE_BASELINE_PATH", per_file)
    monkeypatch.setattr(
        coverage_gate,
        "collect_provenance",
        lambda: {
            "measured_commit": "c",
            "measured_tree_sha": "t",
            "ci_run_url": None,
            "is_shallow": True,
        },
    )
    report = _report(
        tmp_path,
        12.0,
        files={"src/core/evaluation/a.py": 33.0},
    )
    assert coverage_gate.snapshot_per_file(report) == 0
    # 全局基线保持 45.15，不被局部 scope 的总量覆盖
    assert json.loads(global_baseline.read_text(encoding="utf-8"))["total_percent"] == 45.15
    payload = json.loads(per_file.read_text(encoding="utf-8"))
    assert payload["files"] == {"src/core/evaluation/a.py": 33.0}
    assert payload["measured_commit"] == "c"


def test_verify_provenance_shallow_reports_commands(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "shallow").write_text("abc\n", encoding="utf-8")
    monkeypatch.setattr(coverage_gate, "ROOT", tmp_path)
    baseline = {"measured_commit": "abc123", "measured_tree_sha": "tree456"}
    assert coverage_gate.verify_provenance(baseline) == 3
    out = capsys.readouterr().out
    assert "浅克隆" in out
    assert "git cat-file -e abc123^{commit}" in out


def test_verify_provenance_non_shallow_matches_tree(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(coverage_gate, "ROOT", tmp_path)
    monkeypatch.setattr(
        coverage_gate, "_git", lambda *args: "tree456" if "rev-parse" in args else ""
    )
    assert (
        coverage_gate.verify_provenance(
            {"measured_commit": "abc123", "measured_tree_sha": "tree456"}
        )
        == 0
    )


def test_verify_provenance_detects_tree_mismatch(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(coverage_gate, "ROOT", tmp_path)
    monkeypatch.setattr(
        coverage_gate, "_git", lambda *args: "other" if "rev-parse" in args else ""
    )
    assert (
        coverage_gate.verify_provenance(
            {"measured_commit": "abc123", "measured_tree_sha": "tree456"}
        )
        == 1
    )
    assert "tree 不匹配" in capsys.readouterr().out
