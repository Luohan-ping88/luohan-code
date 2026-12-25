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


# ============ 2026-12-26 补全：薄封装/引导/main 剩余分支 ============


def test_closed_loop_launch_once_raises_on_cap_denied(monkeypatch):
    """闭环内每次拉起前必须重查配额；耗尽时抛错让 recovery_run 走 override/ESCALATED。"""
    import monitor.cycle_recovery as cr

    monkeypatch.setattr(cs, "bump_and_check_restart_cap", lambda *_a, **_k: (False, 6))
    captured = {}

    def fake_run(launch_fn, alive_fn, **kw):
        captured["launch"] = launch_fn
        return {"status": "ESCALATED", "code": "restart_cap_denied"}

    monkeypatch.setattr(cr, "run", fake_run)
    cs._closed_loop_restart()

    with pytest.raises(RuntimeError, match="restart_cap_denied"):
        captured["launch"]()


def test_launch_forwards_to_launch_detached(monkeypatch):
    """_launch 只是薄封装，必须把 VENV_PY/script/root/logs_dir/dry_run 完整转发。"""
    seen = {}

    def fake(venv, script, log_name, args=None, root=None, logs_dir=None, logger=None, dry_run=False):
        seen.update(venv=venv, script=script, log_name=log_name, args=args, root=root, dry_run=dry_run)
        return 7

    monkeypatch.setattr(cs, "launch_detached", fake)
    rc = cs._launch(Path("x.py"), "x.log", args=["schedule", "--once"])

    assert rc == 7
    assert seen["venv"] == cs.VENV_PY
    assert seen["script"] == Path("x.py")
    assert seen["log_name"] == "x.log"
    assert seen["args"] == ["schedule", "--once"]
    assert seen["root"] == cs.ROOT


def test_free_mem_reads_psutil(monkeypatch):
    class _VM:
        available = 2 * 1024 * 1024 * 1024  # 2 GiB

    monkeypatch.setattr("psutil.virtual_memory", lambda: _VM())
    assert cs._free_mem_mb() == 2048.0


def test_free_mem_failure_falls_back_to_99999(monkeypatch, caplog):
    """psutil 故障不得让内存门永远卡住重启：兜底 99999.0 放行并留痕。"""
    def _boom():
        raise RuntimeError("psutil broken")

    monkeypatch.setattr("psutil.virtual_memory", _boom)
    with caplog.at_level("WARNING"):
        assert cs._free_mem_mb() == 99999.0
    assert "99999" in caplog.text


def test_interpreter_ok_forwards_to_gate(monkeypatch):
    seen = {}

    def fake(venv, component=None, owner=None, logger=None):
        seen.update(venv=venv, component=component, owner=owner)
        return True

    monkeypatch.setattr(cs, "interpreter_gate", fake)
    assert cs._interpreter_ok() is True
    assert seen["venv"] == cs.VENV_PY
    assert seen["component"] == "cycle_sentinel"
    assert seen["owner"] == "sentinel"


def test_keepalive_missing_is_relaunched(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    seq = iter([None, None])  # 锁外 None + 锁内 None -> 真的缺失，需要拉起
    monkeypatch.setattr(cs, "find_keepalive_pid", lambda: next(seq, 1))

    assert cs.main() == 0
    assert any("pl5_keepalive" in str(a[0]) for a in launched)


def test_watchdog_missing_is_relaunched(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "find_watchdog_pid", lambda: None)

    assert cs.main() == 0
    assert any("pl5_guard" in str(a[0]) for a in launched)


def test_today_cycle_done_skips_restart(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "today_cycle_done", lambda *_a, **_k: True)

    assert cs.main() == 0
    assert launched == []


def test_pipeline_started_by_other_inside_lock_skips(monkeypatch):
    """拿到锁后发现 pipeline 已被另一启动器拉起：必须返回 0，绝不二次拉起。"""
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    seq = iter([None, 999])  # :310 锁外 None，:391 锁内已存在
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: next(seq, 999))

    assert cs.main() == 0
    assert launched == []


def test_dry_run_does_not_launch(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "DRY_RUN", True)

    assert cs.main() == 0
    assert launched == []


def test_module_bootstrap_inserts_sys_path():
    """从任意 cwd 直接跑脚本（计划任务入口）：HERE/ROOT 必须被幂等插入 sys.path。"""
    import subprocess

    code = (
        "import sys, runpy\n"
        "sys.path = [p for p in sys.path if 'luohan-code' not in p]\n"
        f"runpy.run_path(r'{cs.__file__}', run_name='bootstrap_probe')\n"
        "mon = [p for p in sys.path if p.endswith('monitor')]\n"
        "root = [p for p in sys.path if p.endswith('luohan-code')]\n"
        "print('MON', len(mon), 'ROOT', len(root))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        cwd="/tmp",
    )
    assert out.returncode == 0, out.stderr[-500:]
    assert "MON 1 ROOT 1" in out.stdout


def test_expire_stale_alerts_nonzero_is_logged(monkeypatch, caplog):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(cs, "expire_stale_alerts", lambda *_a, **_k: 3)
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: 1)

    with caplog.at_level("WARNING"):
        assert cs.main() == 0
    assert "退场僵尸告警" in caplog.text


def test_expire_stale_alerts_failure_is_non_blocking(monkeypatch, caplog):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)

    def _boom(*_a, **_k):
        raise RuntimeError("alert store corrupt")

    monkeypatch.setattr(cs, "expire_stale_alerts", _boom)
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: 1)

    with caplog.at_level("WARNING"):
        assert cs.main() == 0
    assert "alert expire failed" in caplog.text


def test_health_critical_raises_critical_alert(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    monkeypatch.setattr(
        "src.core.monitoring.health_aggregator.read_health_snapshot",
        lambda: {"overall": "critical", "critical_reasons": ["db_down"]},
    )
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: 1)

    assert cs.main() == 0
    assert ("critical", "overall") in alerts


def test_health_healthy_resolves_overall_alert(monkeypatch):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    resolved = []
    monkeypatch.setattr(cs, "resolve_alert", lambda *_a, **k: resolved.append(k.get("dedup_key")))
    monkeypatch.setattr(
        "src.core.monitoring.health_aggregator.read_health_snapshot",
        lambda: {"overall": "healthy"},
    )
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: 1)

    assert cs.main() == 0
    assert "overall" in resolved


def test_health_snapshot_failure_is_non_blocking(monkeypatch, caplog):
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)

    def _boom():
        raise RuntimeError("snapshot missing")

    monkeypatch.setattr("src.core.monitoring.health_aggregator.read_health_snapshot", _boom)
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: 1)

    with caplog.at_level("WARNING"):
        assert cs.main() == 0
    assert "system_health consume failed" in caplog.text


def test_keepalive_lock_busy_skips_keepalive_launch(monkeypatch):
    """keepalive 的跨进程锁被占：只跳过 keepalive 拉起，不影响 main 返回 0。"""
    alerts, escalations, launched = [], [], []
    _pin(monkeypatch, alerts=alerts, escalations=escalations, launched=launched)
    seq = iter([None])  # 锁外判 None -> 进入 keepalive 分支
    monkeypatch.setattr(cs, "find_keepalive_pid", lambda: next(seq, 1))

    def _busy(*_a, **_k):
        raise cs.CycleLaunchLockBusy("held")

    monkeypatch.setattr(cs, "cycle_launch_lock", _busy)
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: 1)  # pipeline 已活，避开 pipeline 锁

    assert cs.main() == 0
    assert launched == []
