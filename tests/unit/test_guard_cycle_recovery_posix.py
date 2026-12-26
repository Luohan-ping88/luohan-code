"""guard / cycle_recovery 的 POSIX 实测：陈旧锁、损坏状态、tmp 清理、配额 override
与 RESTARTED / SKIPPED / ESCALATED 三类终态。

背景：自愈闭环的历史验收全部跑在 Windows 计划任务环境。云端副本与 CI 是 POSIX，
旧实现里 ``msvcrt`` / Windows 路径 / 权限假设会让这些分支**在 Linux 上根本走不到**，
于是「终态保证」只在单一平台上被证明过。本文件用 tmp_path 里的真实文件，在 POSIX
上把五类修复动作与三类终态各跑一遍。

O-8：全部写入落在 ``tmp_path``；配额文件经 ``PL5_RESTART_CAP_PATH`` 指向 tmp；
guard 依赖（进程探测 / 内存 / 解释器 / 告警）全部桩死，不触碰生产进程与日志。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 与 test_restart_cap_cycle_window / test_o22 同一取法：monitor 目录进 sys.path 后
# 以**短名**导入 pl5_guard（包外禁止 `import monitor.pl5_guard`，见 O-76：那会在导入方
# 进程里挂 FileHandler 并打幻影 [GUARD-START]）。先占住 root logger，使模块级
# basicConfig 变成 no-op，避免为生产 logs/pl5_guard.log 建 handler。
MONITOR_DIR = ROOT / "monitor"
if str(MONITOR_DIR) not in sys.path:
    sys.path.insert(0, str(MONITOR_DIR))
if not logging.getLogger().handlers:
    logging.getLogger().addHandler(logging.NullHandler())

from monitor import cycle_recovery as cr  # noqa: E402

TERMINAL = {"RESTARTED", "SKIPPED", "ESCALATED"}


def _root(tmp_path: Path) -> Path:
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tmp").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _ledger(root: Path) -> list[dict]:
    p = root / "logs" / "cycle_recovery.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def _age(path: Path, seconds: int) -> None:
    old = time.time() - seconds
    os.utime(path, (old, old))


class _Launcher:
    """launch 回调：记录调用次数，可选在首次调用时写下「进程已活」状态。"""

    def __init__(self, alive_after: int = 0):
        self.calls = 0
        self.alive_after = alive_after
        self.state = {"alive": False}

    def __call__(self):
        self.calls += 1
        if self.calls > self.alive_after:
            self.state["alive"] = True

    def is_alive(self) -> bool:
        return bool(self.state["alive"])


# ══════════════════════════════════════════════════════════════════════
# 一、cycle_recovery：五类修复动作（POSIX 真实文件）
# ══════════════════════════════════════════════════════════════════════
def test_posix_stale_lock_is_removed_before_launch(tmp_path):
    root = _root(tmp_path)
    lock = root / "logs" / "cycle_launch.lock"
    lock.write_text("stale", encoding="utf-8")
    _age(lock, cr.STALE_LOCK_SEC + 120)

    launcher = _Launcher(alive_after=0)
    out = cr.run(launcher, launcher.is_alive, root=root, attempts=1, grace_sec=1, poll_sec=0, sleep=lambda _s: None)

    assert out["status"] == "RESTARTED"
    assert not lock.exists(), "陈旧启动锁必须在拉起前删除（POSIX 上同样要走到）"
    assert any(a.get("action") == "remove_stale_lock" for a in out["actions"])
    assert _ledger(root)[-1]["status"] == "RESTARTED"


def test_posix_fresh_lock_is_never_removed(tmp_path):
    root = _root(tmp_path)
    lock = root / "logs" / "cycle_launch.lock"
    lock.write_text("live", encoding="utf-8")  # 新鲜锁 = 可能有活进程持有

    launcher = _Launcher(alive_after=0)
    out = cr.run(launcher, launcher.is_alive, root=root, attempts=1, grace_sec=1, poll_sec=0, sleep=lambda _s: None)

    assert out["status"] == "RESTARTED"
    assert lock.exists(), "新鲜锁不得被自愈层抢删（防双拉）"
    assert not any(a.get("action") == "remove_stale_lock" for a in out["actions"])


def test_posix_corrupt_state_is_quarantined_then_restarted(tmp_path):
    root = _root(tmp_path)
    bad = root / "logs" / "workflow_state.json"
    bad.write_text("{not json", encoding="utf-8")

    launcher = _Launcher(alive_after=0)
    out = cr.run(launcher, launcher.is_alive, root=root, attempts=1, grace_sec=1, poll_sec=0, sleep=lambda _s: None)

    assert out["status"] == "RESTARTED"
    assert not bad.exists(), "损坏状态应被移走，由下次启动重建"
    quarantined = list((root / "logs").glob("workflow_state.json.corrupt-*"))
    assert quarantined, "损坏状态必须留证据（隔离为 .corrupt-<ts>）"
    assert any(a.get("action") == "quarantine_corrupt_state" for a in out["actions"])


def test_posix_stale_tmp_cleanup_only_old_tmp_files(tmp_path):
    root = _root(tmp_path)
    old_tmp = root / "tmp" / "old.tmp"
    new_tmp = root / "tmp" / "new.tmp"
    old_keep = root / "tmp" / "keep.txt"
    for p in (old_tmp, new_tmp, old_keep):
        p.write_text("x", encoding="utf-8")
    _age(old_tmp, cr.STALE_TMP_SEC + 3600)
    _age(old_keep, cr.STALE_TMP_SEC + 3600)

    findings = cr.diagnose(root)
    codes = {f["code"] for f in findings}
    assert "stale_tmp" in codes

    actions = cr.repair(findings, root)
    assert any(a.get("action") == "clean_stale_tmp" and a.get("removed") == 1 for a in actions)
    assert not old_tmp.exists(), "超过 1 天的 *.tmp 应被清理"
    assert new_tmp.exists(), "新鲜 *.tmp 不得误删"
    assert old_keep.exists(), "非 *.tmp 文件不得被清理"


def test_posix_quota_override_allowed_once_per_window(tmp_path, monkeypatch):
    cap = tmp_path / "restart_cap.json"
    monkeypatch.setenv("PL5_RESTART_CAP_PATH", str(cap))
    cap.write_text(
        json.dumps({"restart_day": "2026-12-26", "restart_count": cr.DEFAULT_CAP_MAX}),
        encoding="utf-8",
    )

    first = cr.reset_restart_cap_once(root=tmp_path, reason="t", cap_max=cr.DEFAULT_CAP_MAX)
    assert first["reset"] is True
    state = json.loads(cap.read_text(encoding="utf-8"))
    assert state["restart_count"] == 0
    assert len(state["overrides"]) == 1, "override 必须留审计记录"

    # 模拟 override 后又被消耗回上限 → 同一启动轮第二次被拒
    state["restart_count"] = cr.DEFAULT_CAP_MAX
    cap.write_text(json.dumps(state), encoding="utf-8")
    second = cr.reset_restart_cap_once(root=tmp_path, reason="t", cap_max=cr.DEFAULT_CAP_MAX)
    assert second["reset"] is False
    assert second["reason"] == "override_already_used"


def test_posix_quota_override_write_failure_escalates(tmp_path, monkeypatch):
    blocker = tmp_path / "restart_cap.json"
    blocker.mkdir()  # 路径是目录 → 原子写必然失败
    monkeypatch.setenv("PL5_RESTART_CAP_PATH", str(blocker))

    # 配额文件读不出 dict 时按空状态处理 → 用 cap_max=0 制造「已耗尽」
    out = cr.reset_restart_cap_once(root=tmp_path, reason="t", cap_max=0)

    assert out["reset"] is False
    assert str(out["reason"]).startswith("write_failed")
    last = _ledger(tmp_path)[-1]
    assert last["status"] == "ESCALATED"
    assert last["code"] == "cap_override_write_failed"


# ══════════════════════════════════════════════════════════════════════
# 二、cycle_recovery：三类终态（每次调用必须落到其中之一）
# ══════════════════════════════════════════════════════════════════════
def test_posix_terminal_restarted(tmp_path):
    root = _root(tmp_path)
    launcher = _Launcher(alive_after=0)
    out = cr.run(launcher, launcher.is_alive, root=root, attempts=3, grace_sec=1, poll_sec=0, sleep=lambda _s: None)
    assert out["status"] in TERMINAL and out["status"] == "RESTARTED"
    assert out["attempts"] == 1


def test_posix_terminal_skipped(tmp_path):
    root = _root(tmp_path)
    out = cr.run(lambda: pytest.fail("已在运行不应再拉起"), lambda: True, root=root)
    assert out["status"] == "SKIPPED"
    assert out["attempts"] == 0
    assert _ledger(root)[-1]["code"] == "already_running"


def test_posix_terminal_escalated_after_attempts_exhausted(tmp_path):
    root = _root(tmp_path)
    launcher = _Launcher(alive_after=99)  # 永远拉不活
    out = cr.run(
        launcher, launcher.is_alive, root=root, attempts=2, grace_sec=0.01, poll_sec=0, sleep=lambda _s: None
    )
    assert out["status"] == "ESCALATED"
    assert out["code"] == "attempts_exhausted"
    assert out["attempts"] == 2
    statuses = [r["status"] for r in _ledger(root)]
    assert statuses[-1] == "ESCALATED"
    assert "RESTARTED" not in statuses, "未判活不得记成 RESTARTED"


# ══════════════════════════════════════════════════════════════════════
# 三、pl5_guard._maybe_restart：三类终态与配额 override 的分派
# ══════════════════════════════════════════════════════════════════════
@pytest.fixture()
def guard(monkeypatch):
    import pl5_guard as g  # noqa: PLC0415 - 与 O-76 允许的短名取法一致
    from src.core.monitoring import alert_center

    calls: dict[str, list] = {"raise": [], "resolve": []}
    monkeypatch.setattr(alert_center, "raise_alert", lambda *a, **k: calls["raise"].append((a, k)))
    monkeypatch.setattr(alert_center, "resolve_alert", lambda *a, **k: calls["resolve"].append((a, k)))

    monkeypatch.setattr(g, "pre_audit_lock_active", lambda: False)
    monkeypatch.setattr(g, "today_cycle_done", lambda *a, **k: False)
    monkeypatch.setattr(g, "read_restart_cap", lambda *a, **k: (0, "2026-12-26"))
    monkeypatch.setattr(g, "_free_mem_mb", lambda: 4096.0)
    monkeypatch.setattr(g, "find_pipeline_pid", lambda *a, **k: None)
    monkeypatch.setattr(g, "_interpreter_ok", lambda: True)
    monkeypatch.setattr(g, "cycle_launch_lock", lambda *a, **k: contextlib.nullcontext())
    return g, calls


def test_guard_terminal_restarted_resolves_alerts(guard, monkeypatch):
    g, calls = guard
    monkeypatch.setattr(g, "_closed_loop_restart", lambda reason: {"status": "RESTARTED", "attempt": 1, "actions": []})
    g._maybe_restart("unit-test")
    assert calls["resolve"], "RESTARTED 必须收敛既有告警"
    assert not calls["raise"]


def test_guard_terminal_skipped_does_not_alert(guard, monkeypatch):
    g, calls = guard
    monkeypatch.setattr(g, "_closed_loop_restart", lambda reason: {"status": "SKIPPED", "code": "already_running"})
    g._maybe_restart("unit-test")
    assert not calls["raise"] and not calls["resolve"]


def test_guard_terminal_escalated_raises_critical(guard, monkeypatch):
    g, calls = guard
    monkeypatch.setattr(
        g,
        "_closed_loop_restart",
        lambda reason: {"status": "ESCALATED", "code": "attempts_exhausted", "attempts": 3},
    )
    g._maybe_restart("unit-test")
    assert calls["raise"], "ESCALATED 必须升级到责任人级告警（不得只写日志）"
    severity, _source, _message = calls["raise"][-1][0][:3]
    assert severity == "critical"


def test_guard_cap_exhausted_without_override_escalates(guard, monkeypatch):
    g, calls = guard
    from monitor import cycle_recovery

    monkeypatch.setattr(g, "read_restart_cap", lambda *a, **k: (g.MAX_RESTARTS, "2026-12-26"))
    escalations: list[tuple] = []
    monkeypatch.setattr(
        cycle_recovery,
        "reset_restart_cap_once",
        lambda *a, **k: {"reset": False, "reason": "override_already_used"},
    )
    monkeypatch.setattr(
        cycle_recovery, "record_escalation", lambda *a, **k: escalations.append((a, k))
    )
    monkeypatch.setattr(
        g, "_closed_loop_restart", lambda reason: pytest.fail("配额未放行时不得进入拉起流程")
    )

    g._maybe_restart("unit-test")

    assert escalations, "配额无法 override 时必须写 ESCALATED 终态"
    assert calls["raise"], "配额无法 override 时必须告警责任人"
    assert calls["raise"][-1][0][0] == "critical"


def test_guard_cap_exhausted_with_override_continues(guard, monkeypatch):
    g, calls = guard
    from monitor import cycle_recovery

    monkeypatch.setattr(g, "read_restart_cap", lambda *a, **k: (g.MAX_RESTARTS, "2026-12-26"))
    monkeypatch.setattr(
        cycle_recovery,
        "reset_restart_cap_once",
        lambda *a, **k: {"reset": True, "used_before": g.MAX_RESTARTS},
    )
    seen: dict[str, bool] = {"called": False}

    def _restart(reason):
        seen["called"] = True
        return {"status": "RESTARTED", "attempt": 1, "actions": []}

    monkeypatch.setattr(g, "_closed_loop_restart", _restart)
    g._maybe_restart("unit-test")
    assert seen["called"], "override 生效后必须继续尝试拉起"
    assert not calls["raise"]
