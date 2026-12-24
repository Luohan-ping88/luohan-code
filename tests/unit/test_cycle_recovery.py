"""日循环自愈闭环回归：诊断 → 修复 → 重启 → 终态（不允许"只记录不动作"）。

O-8：全部写入落在 ``tmp_path``；配额文件用 ``PL5_RESTART_CAP_PATH`` 指到 tmp。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from monitor import cycle_recovery as cr  # noqa: E402


def _root(tmp_path: Path) -> Path:
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tmp").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _ledger(root: Path) -> list[dict]:
    p = root / "logs" / "cycle_recovery.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_diagnose_flags_stale_lock_and_corrupt_state(tmp_path):
    root = _root(tmp_path)
    lock = root / "logs" / "cycle_launch.lock"
    lock.write_text("x", encoding="utf-8")
    old = time.time() - cr.STALE_LOCK_SEC - 60
    os.utime(lock, (old, old))
    (root / "logs" / "workflow_state.json").write_text("{broken", encoding="utf-8")

    codes = {f["code"] for f in cr.diagnose(root)}
    assert "stale_launch_lock" in codes
    assert "corrupt_state" in codes


def test_fresh_lock_is_not_flagged(tmp_path):
    root = _root(tmp_path)
    (root / "logs" / "cycle_launch.lock").write_text("x", encoding="utf-8")
    assert "stale_launch_lock" not in {f["code"] for f in cr.diagnose(root)}


def test_repair_removes_lock_and_quarantines_corrupt_file(tmp_path):
    root = _root(tmp_path)
    lock = root / "logs" / "cycle_launch.lock"
    lock.write_text("x", encoding="utf-8")
    old = time.time() - cr.STALE_LOCK_SEC - 60
    os.utime(lock, (old, old))
    bad = root / "logs" / "workflow_state.json"
    bad.write_text("{broken", encoding="utf-8")

    actions = cr.repair(cr.diagnose(root), root)
    names = {a["action"] for a in actions}
    assert "remove_stale_lock" in names
    assert "quarantine_corrupt_state" in names
    assert not lock.exists()
    assert not bad.exists()
    assert list((root / "logs").glob("workflow_state.json.corrupt-*"))
    assert any(r["status"] == "REPAIRED" for r in _ledger(root))


def test_run_restarts_after_repair_and_records_terminal_state(tmp_path):
    root = _root(tmp_path)
    lock = root / "logs" / "cycle_launch.lock"
    lock.write_text("x", encoding="utf-8")
    old = time.time() - cr.STALE_LOCK_SEC - 60
    os.utime(lock, (old, old))

    state = {"alive": False, "launched": 0}

    def launch():
        state["launched"] += 1
        state["alive"] = True

    out = cr.run(
        launch,
        lambda: state["alive"],
        root=root,
        grace_sec=1,
        poll_sec=0,
        sleep=lambda _s: None,
    )
    assert out["status"] == "RESTARTED"
    assert out["attempts"] == 1
    assert state["launched"] == 1
    assert any(a["action"] == "remove_stale_lock" for a in out["actions"])
    assert _ledger(root)[-1]["status"] == "RESTARTED"


def test_run_skips_when_already_alive(tmp_path):
    root = _root(tmp_path)
    out = cr.run(lambda: None, lambda: True, root=root, grace_sec=0, sleep=lambda _s: None)
    assert out["status"] == "SKIPPED"


def test_run_escalates_after_attempts_exhausted(tmp_path):
    root = _root(tmp_path)
    out = cr.run(
        lambda: None,
        lambda: False,
        root=root,
        attempts=2,
        grace_sec=0,
        poll_sec=0,
        sleep=lambda _s: None,
    )
    assert out["status"] == "ESCALATED"
    assert out["code"] == "attempts_exhausted"
    assert out["attempts"] == 2
    assert _ledger(root)[-1]["status"] == "ESCALATED"


def test_unfixable_blocker_escalates_without_launch(tmp_path, monkeypatch):
    root = _root(tmp_path)
    monkeypatch.setattr(
        cr, "diagnose", lambda _root=None: [{"code": "disk_low", "detail": "x", "fixable": False}]
    )
    called = {"n": 0}

    def launch():
        called["n"] += 1

    out = cr.run(launch, lambda: False, root=root, grace_sec=0, sleep=lambda _s: None)
    assert out["status"] == "ESCALATED" and out["code"] == "unfixable_blocker"
    assert called["n"] == 0


def test_cap_override_allowed_once_per_window(tmp_path, monkeypatch):
    cap = tmp_path / "restart_cap.json"
    monkeypatch.setenv("PL5_RESTART_CAP_PATH", str(cap))
    cap.write_text(
        json.dumps({"window_key": "2026-12-24", "restart_count": 6}), encoding="utf-8"
    )

    first = cr.reset_restart_cap_once(root=tmp_path, reason="t", cap_max=6)
    assert first["reset"] is True
    assert json.loads(cap.read_text(encoding="utf-8"))["restart_count"] == 0

    # override 放行后又被消耗回上限 → 同轮第二次拒绝（防无限重启）
    st = json.loads(cap.read_text(encoding="utf-8"))
    st["restart_count"] = 6
    cap.write_text(json.dumps(st), encoding="utf-8")
    second = cr.reset_restart_cap_once(root=tmp_path, reason="t", cap_max=6)
    assert second["reset"] is False
    assert second["reason"] == "override_already_used"


def test_cap_not_reset_when_below_limit(tmp_path, monkeypatch):
    cap = tmp_path / "restart_cap.json"
    monkeypatch.setenv("PL5_RESTART_CAP_PATH", str(cap))
    cap.write_text(json.dumps({"window_key": "k", "restart_count": 2}), encoding="utf-8")
    assert cr.reset_restart_cap_once(root=tmp_path, cap_max=6)["reason"] == "not_exhausted"


def test_record_escalation_writes_terminal_line(tmp_path):
    cr.record_escalation(tmp_path, "interpreter_broken", "x")
    last = _ledger(tmp_path)[-1]
    assert last["status"] == "ESCALATED" and last["code"] == "interpreter_broken"
