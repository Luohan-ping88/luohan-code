"""运行态入库门禁单元测试（P1·2026-12-29 eve）。

覆盖点：
1. 路径分类口径（deny / allow / ignore）；
2. 棘轮：新增运行态路径 → exit 1；不新增 → exit 0；清理后 → exit 0；
3. 按**路径集合**比对（删一增一也必须红，不能只比总数）；
4. 基线缺失 → exit 1（不静默放行）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.lint import runtime_vcs_gate as gate


@pytest.mark.parametrize(
    "path,expect",
    [
        ("data/archive/reports/email_2026191.html", "deny"),
        ("data/archive/fusion_trace.jsonl", "deny"),
        ("data/archive/cloud_cycle_heartbeat.json", "deny"),
        ("data/archive/audit_report.html", "deny"),
        ("data/processed/tmp4jn8xoy0", "deny"),
        ("data/processed/pl5_processed.csv.bak_20260815150530", "deny"),
        ("data/users.db", "deny"),
        ("models/feature_versions/latest.json", "deny"),
        ("models/enhanced_predictor_v10.pkl", "deny"),
        ("models/best_feature_config.json", "allow"),
        ("models/data_version.json", "allow"),
        ("data/raw/pl5_history.txt", "allow"),
        ("data/processed/pl5_processed.csv", "allow"),
        ("data/archive/prediction_archive.json", "allow"),
        ("src/app/auto_scheduler_v8.py", "ignore"),
    ],
)
def test_classify(path, expect):
    assert gate.classify(path) == expect


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path) -> Path:
    r = tmp_path / "repo"
    (r / "data" / "archive" / "reports").mkdir(parents=True)
    (r / "models").mkdir()
    (r / "scripts" / "lint").mkdir(parents=True)
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    # 一个允许入库的 models json（.gitignore 白名单口径）
    (r / "models" / "best_feature_config.json").write_text("{}", encoding="utf-8")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "seed")
    return r


def _write_baseline(repo: Path, paths: list[str]) -> None:
    (repo / gate.BASELINE).write_text(
        json.dumps({"denied_total": len(paths), "denied_paths": sorted(paths)},
                   ensure_ascii=False),
        encoding="utf-8",
    )


def test_scan_counts(repo):
    (repo / "data" / "archive" / "reports" / "email_1.html").write_text("x", encoding="utf-8")
    _git(repo, "add", "-f", "data/archive/reports/email_1.html")
    cur = gate.scan(repo)
    assert cur["tracked_total"] == 2
    assert cur["denied_total"] == 1
    assert cur["allowed_total"] == 1
    assert cur["denied"] == ["data/archive/reports/email_1.html"]


def test_ratchet_blocks_new_runtime_file(repo):
    (repo / "data" / "archive" / "reports" / "email_1.html").write_text("x", encoding="utf-8")
    _git(repo, "add", "-f", "data/archive/reports/email_1.html")
    _write_baseline(repo, [])
    assert gate.run_ratchet(repo) == 1


def test_ratchet_passes_when_baseline_covers(repo):
    (repo / "data" / "archive" / "reports" / "email_1.html").write_text("x", encoding="utf-8")
    _git(repo, "add", "-f", "data/archive/reports/email_1.html")
    _write_baseline(repo, ["data/archive/reports/email_1.html"])
    assert gate.run_ratchet(repo) == 0


def test_ratchet_set_based_not_count_based(repo):
    """删一个旧的、加一个新的：总数不变，但必须红（路径集合变了）。"""
    old = repo / "data" / "archive" / "reports" / "email_old.html"
    old.write_text("x", encoding="utf-8")
    _git(repo, "add", "-f", "data/archive/reports/email_old.html")
    _git(repo, "commit", "-qm", "old")
    _write_baseline(repo, ["data/archive/reports/email_old.html"])

    _git(repo, "rm", "-q", "--cached", "data/archive/reports/email_old.html")
    new = repo / "data" / "archive" / "reports" / "email_new.html"
    new.write_text("y", encoding="utf-8")
    _git(repo, "add", "-f", "data/archive/reports/email_new.html")

    cur = gate.scan(repo)
    assert cur["denied_total"] == 1  # 总数没变
    assert gate.run_ratchet(repo) == 1  # 但路径集合变了 -> 红


def test_ratchet_passes_after_cleanup(repo):
    f = repo / "data" / "archive" / "reports" / "email_1.html"
    f.write_text("x", encoding="utf-8")
    _git(repo, "add", "-f", "data/archive/reports/email_1.html")
    _git(repo, "commit", "-qm", "add")
    _write_baseline(repo, ["data/archive/reports/email_1.html"])
    _git(repo, "rm", "-q", "--cached", "data/archive/reports/email_1.html")
    assert gate.run_ratchet(repo) == 0


def test_missing_baseline_is_failure(repo):
    assert gate.run_ratchet(repo) == 1


def test_cli_report_mode_exit_zero(repo, capsys):
    assert gate.run_ratchet(repo, report=True) == 0
    out = capsys.readouterr().out
    assert "tracked_total" in out
