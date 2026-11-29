"""方案D：闭环监督邮件摘要纯函数单测（只读聚合，不参与判定）。"""
from __future__ import annotations

import json
from pathlib import Path

from src.app.tasks.reporting import build_closed_loop_summary


def _write(d: Path, name: str, obj: dict) -> None:
    (d / name).write_text(json.dumps(obj), encoding="utf-8")


def test_summary_empty_when_files_missing(tmp_path):
    assert build_closed_loop_summary(tmp_path) == ""


def test_summary_renders_mode_decision_and_verify_totals(tmp_path):
    _write(tmp_path, "auto_action_state.json", {
        "mode": "apply", "decision_count": 2,
        "last_decision": {"super_action": "validate_signal", "final_action": "observe",
                          "decision": "blocked"},
    })
    _write(tmp_path, "auto_action_verify_state.json", {
        "cycle": "2026313",
        "tracking": {"validate_signal": {"verified": 3, "failed": 1, "ineffective": 0}},
        "breaker": {"validate_signal": {"open": False}},
        "guard": {"all_closed": True},
    })
    s = build_closed_loop_summary(tmp_path)
    assert "闭环监督 mode=apply 决策2次" in s
    assert "最近:validate_signal→observe(blocked)" in s
    assert "验证 verified=3/failed=1/ineffective=0" in s
    assert "熔断:closed" in s


def test_summary_reports_open_breaker(tmp_path):
    _write(tmp_path, "auto_action_verify_state.json", {
        "tracking": {},
        "breaker": {"validate_signal": {"open": True}, "collect_more_data": {"open": True}},
    })
    s = build_closed_loop_summary(tmp_path)
    assert "熔断:OPEN" in s and "validate_signal" in s and "collect_more_data" in s


def test_summary_malformed_files_returns_empty(tmp_path):
    (tmp_path / "auto_action_state.json").write_text("not json", encoding="utf-8")
    assert build_closed_loop_summary(tmp_path) == ""
