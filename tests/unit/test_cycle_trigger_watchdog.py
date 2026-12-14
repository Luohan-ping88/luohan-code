"""触发器看门狗单测（2026-12-14）：01:10 无 start ⇒ trigger_failure，不再写「未到点」。"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "cycle_trigger_watchdog", ROOT / "scripts" / "guard" / "cycle_trigger_watchdog.py"
)
watchdog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watchdog)

NOW = datetime(2026, 12, 14, 8, 0)


def _history(tmp_path, records):
    p = tmp_path / "cloud_daily_cycle_history.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records), encoding="utf-8")
    return p


def test_today_started_is_ok(tmp_path):
    h = _history(tmp_path, [{"event": "start", "started_at": "2026-12-14T07:56:52+08:00"}])
    res = watchdog.check_trigger(h, now=NOW)
    assert res["status"] == "ok"
    assert res["started_at"].startswith("2026-12-14")


def test_before_deadline_is_pending(tmp_path):
    h = _history(tmp_path, [{"event": "start", "started_at": "2026-12-13T01:00:01+08:00"}])
    res = watchdog.check_trigger(h, now=datetime(2026, 12, 14, 0, 30))
    assert res["status"] == "pending"
    res2 = watchdog.check_trigger(h, now=datetime(2026, 12, 14, 1, 9))
    assert res2["status"] == "pending"


def test_after_deadline_without_start_is_failure(tmp_path):
    h = _history(tmp_path, [{"event": "start", "started_at": "2026-12-13T01:00:01+08:00"}])
    res = watchdog.check_trigger(h, now=datetime(2026, 12, 14, 1, 11))
    assert res["status"] == "trigger_failure"
    assert "触发器失效" in res["detail"]
    assert "PL5_Cloud_DailyCycle" in res["detail"]


def test_missing_history_after_deadline_is_failure(tmp_path):
    res = watchdog.check_trigger(tmp_path / "absent.jsonl", now=NOW)
    assert res["status"] == "trigger_failure"


def test_finish_without_start_does_not_mask_failure(tmp_path):
    h = _history(tmp_path, [{"event": "finish", "finished_at": "2026-12-14T05:00:00+08:00"}])
    res = watchdog.check_trigger(h, now=NOW)
    assert res["status"] == "trigger_failure"


def test_malformed_lines_are_skipped(tmp_path):
    p = tmp_path / "cloud_daily_cycle_history.jsonl"
    p.write_text("{bad json\n" + json.dumps({"event": "start", "started_at": "2026-12-14T01:00:01"}), encoding="utf-8")
    assert watchdog.check_trigger(p, now=NOW)["status"] == "ok"


def test_custom_expected_and_grace(tmp_path):
    h = _history(tmp_path, [])
    assert watchdog.check_trigger(
        h, now=datetime(2026, 12, 14, 2, 5), expected="02:00", grace_minutes=10
    )["status"] == "pending"
    assert watchdog.check_trigger(
        h, now=datetime(2026, 12, 14, 2, 11), expected="02:00", grace_minutes=10
    )["status"] == "trigger_failure"


def test_cli_exit_codes(tmp_path):
    h = _history(tmp_path, [])
    # expected 00:00 + 0 宽限 ⇒ 一天中任意时刻都已过期限，确定性判失效
    assert watchdog.main(["--history", str(h), "--expected", "00:00", "--grace", "0"]) == 3
    today = datetime.now().astimezone()
    h2 = _history(tmp_path, [{"event": "start", "started_at": today.isoformat()}])
    assert watchdog.main(["--history", str(h2)]) == 0
    with pytest.raises(SystemExit):
        watchdog.main(["--grace", "abc"])
