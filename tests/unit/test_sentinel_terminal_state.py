"""cycle_sentinel 判活终态机回归（d98d1b9 重写 190 行，原覆盖仅 60%）。

该哨兵是「日循环今天到底跑没跑」的最后一道闸：判活后进入
defer / override / 重启 / ESCALATED 五类终态。任何一条判错的表现都是
**当日周期静默不跑**（客户硬约束禁止）或**双启动抢 workflow_state**。
此前 352-438 段（defer、override 失败、低内存、解释器坏、闭环 ESCALATED）
完全无测试，本文件逐条锁定退出码与可审计留痕。
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path

import pytest

MONITOR_DIR = Path(__file__).resolve().parents[2] / "monitor"
if str(MONITOR_DIR) not in sys.path:
    sys.path.insert(0, str(MONITOR_DIR))

import cycle_sentinel as cs  # noqa: E402


class _NullLock(contextlib.AbstractContextManager):
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


def _null_lock(*_a, **_k):
    return _NullLock()


def _pin(monkeypatch, *, alerts, escalations, launched, closed_loop=None):
    """钉住全部前置门，只留目标终态分支可观测。"""
    monkeypatch.setattr(cs, "expire_stale_alerts", lambda *_a, **_k: 0)
    monkeypatch.setattr(
        cs,
        "raise_alert",
        lambda level, *_a, **k: alerts.append((level, k.get("dedup_key"))),
    )
    monkeypatch.setattr(cs, "resolve_alert", lambda *_a, **_k: None)
    monkeypatch.setattr(cs, "find_keepalive_pid", lambda: 1)
    monkeypatch.setattr(cs, "find_watchdog_pid", lambda: 1)
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: None)
    monkeypatch.setattr(cs, "today_cycle_done", lambda *_a, **_k: False)
    monkeypatch.setattr(cs, "pre_audit_lock_active", lambda: False)
    monkeypatch.setattr(cs, "read_restart_cap", lambda *_a, **_k: (0, "2026-12-25"))
    monkeypatch.setattr(cs, "_free_mem_mb", lambda: 99999.0)
    monkeypatch.setattr(cs, "_interpreter_ok", lambda: True)
    monkeypatch.setattr(cs, "cycle_launch_lock", _null_lock)
    monkeypatch.setattr(cs, "_launch", lambda *a, **k: launched.append(a) or 1)
    monkeypatch.setattr(
        cs,
        "_record_escalation",
        lambda code, detail="": escalations.append(code) or {},
    )
    monkeypatch.setattr(
        cs,
        "_closed_loop_restart",
        lambda: closed_loop or {"status": "RESTARTED", "attempt": 1, "actions": []},
    )


def test_pipeline_alive_resolves_alert_and_returns_zero(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: 12345)

    assert cs.main() == 0
    assert launched == []
    # 只关心 pipeline 相关告警；系统健康快照的状态与本用例无关
    assert all(key != "pipeline_down" for _lvl, key in alerts)


def test_pre_audit_lock_defers_launch(monkeypatch, caplog):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "pre_audit_lock_active", lambda: True)
    monkeypatch.setattr(
        cs,
        "read_audit_lock_info",
        lambda: {"blocked": True, "reason": "deep-audit", "valid_until": "12:00", "pid": 7, "age_sec": 5},
    )

    with caplog.at_level("INFO"):
        assert cs.main() == 0

    assert launched == []
    assert "defer_held=5s" in caplog.text


def test_cap_override_unavailable_escalates(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "read_restart_cap", lambda *_a, **_k: (6, "2026-12-25"))
    monkeypatch.setattr(
        cs, "_cap_override_once", lambda count: {"reset": False, "reason": "override_already_used"}
    )

    assert cs.main() == 2
    assert escalations == ["restart_cap_escalated"]
    assert ("critical", "pipeline_down") in alerts
    assert launched == []


def test_cap_override_ok_then_closed_loop_restarts(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "read_restart_cap", lambda *_a, **_k: (6, "2026-12-25"))
    monkeypatch.setattr(cs, "_cap_override_once", lambda count: {"reset": True, "reason": "ok"})

    assert cs.main() == 0
    assert escalations == []
    assert launched == []


def test_low_free_mem_defers_restart(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "_free_mem_mb", lambda: 100.0)

    assert cs.main() == 3
    assert escalations == ["free_mem_defer"]
    assert ("warning", "free_mem") in alerts
    assert launched == []


def test_broken_interpreter_returns_four_without_launch(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "_interpreter_ok", lambda: False)

    assert cs.main() == 4
    assert escalations == ["interpreter_broken"]
    assert launched == []


def test_closed_loop_escalated_returns_five(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(
        monkeypatch,
        alerts=alerts,
        escalations=escalations,
        launched=launched,
        closed_loop={"status": "ESCALATED", "code": "launch_failed", "attempt": 2, "actions": []},
    )

    assert cs.main() == 5
    assert ("critical", "pipeline_down") in alerts


@pytest.mark.parametrize("status", ["RESTARTED", "SKIPPED"])
def test_closed_loop_success_statuses_return_zero(monkeypatch, status):
    alerts, escalations, launched = [], [], []
    _pin(
        monkeypatch,
        alerts=alerts,
        escalations=escalations,
        launched=launched,
        closed_loop={"status": status, "attempt": 1, "actions": [{"action": "launch"}]},
    )

    assert cs.main() == 0
    assert all(key != "pipeline_down" for _lvl, key in alerts)


def test_record_escalation_forwards_to_ledger(monkeypatch):
    import monitor.cycle_recovery as cr

    calls = []
    monkeypatch.setattr(cr, "record_escalation", lambda root, code, detail="": calls.append((code, detail)) or {"ok": True})

    assert cs._record_escalation("free_mem_defer", "100MB < 400MB") == {"ok": True}
    assert calls == [("free_mem_defer", "100MB < 400MB")]


def test_record_escalation_write_failure_is_non_blocking(monkeypatch):
    """台账写失败不得改变 main 的退出码语义，只允许告警。"""
    import monitor.cycle_recovery as cr

    def _boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(cr, "record_escalation", _boom)

    assert cs._record_escalation("interpreter_broken") == {}


def test_cap_override_once_forwards_audited_reason(monkeypatch):
    import monitor.cycle_recovery as cr

    seen = {}
    monkeypatch.setattr(
        cr,
        "reset_restart_cap_once",
        lambda root, reason="", cap_max=0: seen.update(reason=reason, cap_max=cap_max) or {"reset": True},
    )

    assert cs._cap_override_once(6) == {"reset": True}
    assert seen["cap_max"] == cs.MAX_RESTARTS_PER_DAY
    assert "cycle_sentinel" in seen["reason"]


def test_cap_override_once_failure_returns_reset_false(monkeypatch):
    import monitor.cycle_recovery as cr

    def _boom(*_a, **_k):
        raise OSError("read-only fs")

    monkeypatch.setattr(cr, "reset_restart_cap_once", _boom)

    out = cs._cap_override_once(6)
    assert out["reset"] is False
    assert out["reason"].startswith("exception:")


def test_lock_held_by_other_launcher_returns_zero(monkeypatch):
    """guard 已持有跨进程锁时，sentinel 不得重复决策（否则双拉周期）。"""
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)

    def _busy(*_a, **_k):
        raise cs.CycleLaunchLockBusy("held by guard")

    monkeypatch.setattr(cs, "cycle_launch_lock", _busy)

    assert cs.main() == 0
    assert launched == []
