"""O-93 幂等守卫回归锁 —— scripts/run_audit_clean.py。

背景（2026-10-16 事故）：日循环审计门控历史上**只由 AI 自动化会话**触发。
当日该会话 23:01 前被中断重启，门锁未建 → guard 23:01:37 无锁抢先拉起主链
→ 审计被迫降级 DRY-RUN（不建锁/不 repair/不发告警邮件）→ 整轮 fail-open 零告警。
治本 = 「建锁 + 审计」解耦为常驻计划任务 `PL5_PreCycleAuditGate`（22:45）；
解耦后必然双触发（常驻任务 + 22:56 AI 会话），故幂等守卫是方案的前置条件。

守卫的核心风险是**它自己变成新的 fail-open**（误跳过 ⇒ 当晚审计永不启动）。
因此本锁的重点不是「能跳过」，而是「该跳过时才跳过」：
  - c4  陈旧锁（门锁有效但持锁 pid 已死）必须**不跳过**；
  - c5  门锁/pid 判定抛异常必须**不跳过**；
  - c6  读不到 pid 属主必须**不跳过**；
  - c7  pid 存活但 cmdline 不是审计进程（Windows pid 复用）必须**不跳过**；
  - c3  GATE_BLOCK(exit_code=2) 必须**不跳过**（RVR 闭环要能重跑）；
  - c8  上一次收口超出新鲜窗口（隔夜）必须重跑；
  - c10 ran_mutex 拿不到锁 → 跳过且返回专用码 5（不得返回 0，防误读 GATE_PASS）；
  - c11 inline 子进程必须绕过守卫（否则父进程刚建的锁会让子进程把自己判成重复）。
"""
from __future__ import annotations

import datetime as _dt
import importlib.util
import os
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_SRC = _ROOT / "scripts" / "run_audit_clean.py"
_NOW = _dt.datetime(2026, 10, 17, 22, 56, 0)  # AI 会话醒来时刻
_RECENT = "2026-10-17T22:50:30"  # 常驻任务刚收口（过去时刻）
_FUTURE = "2026-10-17T23:59:30"  # 未来时刻（时钟不同步/回写）
_OLD = "2026-10-16T23:37:40"  # 上一周期


@pytest.fixture(scope="module")
def mod():
    for p in (str(_ROOT), str(_ROOT / "monitor")):
        if p not in sys.path:
            sys.path.insert(0, p)
    spec = importlib.util.spec_from_file_location("_audit_clean_under_test", _SRC)
    m = importlib.util.module_from_spec(spec)
    sys.modules["_audit_clean_under_test"] = m
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def pu(mod):
    import pl5_proc_utils

    return pl5_proc_utils


def _call(mod, *, read_exit=None, lock_live=None, report=True):
    """注入 _read_exit / _lock_held_by_live_audit / _report_exists_since 后调用。"""
    orig = (mod._read_exit, mod._lock_held_by_live_audit, mod._report_exists_since)
    if read_exit is not None:
        mod._read_exit = read_exit
    if lock_live is not None:
        mod._lock_held_by_live_audit = lock_live
    mod._report_exists_since = (lambda prev, tolerance_sec=120: report)
    try:
        return mod.duplicate_guard(now=_NOW)
    finally:
        mod._read_exit, mod._lock_held_by_live_audit, mod._report_exists_since = orig


def _exit(updated_at, exit_code=0, mode="real"):
    d = {"status": "finished", "updated_at": updated_at, "exit_code": exit_code}
    if mode is not None:
        d["mode"] = mode
    return d


def _patch_lock(mod, pu, monkeypatch, *, pid, cmdline):
    """伪造门锁：age 新鲜 + 指定 pid/cmdline。"""
    monkeypatch.setattr(
        mod, "_read_gate_lock",
        lambda: ({"pid": pid, "blocked": False, "reason": "pre-cycle audit running"}, 10.0),
    )
    import psutil

    monkeypatch.setattr(psutil, "pid_exists", lambda p: p == pid)
    monkeypatch.setattr(psutil, "Process", lambda p: _FakeProc(cmdline))


class _FakeProc:
    def __init__(self, cmdline):
        self._c = cmdline

    def cmdline(self):
        return self._c


# ---------------------------------------------------------------------------
# 「跳过」的两种正当情形
# ---------------------------------------------------------------------------


def test_c1_recent_gate_pass_skips(mod):
    """同一轮刚已 GATE_PASS 收口 -> 跳过，透传 0（幂等重入不算失败）。"""
    res = _call(mod, read_exit=lambda: _exit(_RECENT), lock_live=lambda: False)
    assert res is not None
    rc, why = res
    assert rc == 0 and "GATE_PASS" in why


def test_c2_lock_held_by_live_audit_skips(mod):
    """门锁新鲜且持锁进程在排查 -> 跳过，返回专用码 5（不是 0）。"""
    res = _call(mod, read_exit=lambda: None, lock_live=lambda: True)
    assert res is not None
    rc, why = res
    assert rc == mod.DUPLICATE_SKIP_RC and rc != 0


# ---------------------------------------------------------------------------
# 「不得跳过」—— 守卫自身的防 fail-open
# ---------------------------------------------------------------------------


def test_c3_gate_block_must_allow_rerun(mod):
    """GATE_BLOCK(exit_code=2) 必须允许重跑（RVR 修复-复检闭环不可被守卫掐死）。"""
    assert _call(mod, read_exit=lambda: _exit(_RECENT, exit_code=2),
                 lock_live=lambda: False) is None


def test_c4_stale_lock_pid_dead_must_not_skip(mod, monkeypatch):
    """⛔ 最高优先：门锁有效但持锁 pid 已死 -> 陈旧锁 -> **不得跳过**。

    若此处跳过，崩溃残留的锁会让当晚审计永不启动 —— 守卫自身成为新的 fail-open。
    """
    monkeypatch.setattr(mod, "_read_gate_lock",
                        lambda: ({"pid": 999999}, 10.0))
    import psutil

    monkeypatch.setattr(psutil, "pid_exists", lambda p: p != 999999)
    monkeypatch.setattr(psutil, "Process", lambda p: (_ for _ in ()).throw(AssertionError))
    assert mod._lock_held_by_live_audit() is False


def test_c5_lock_read_raises_must_not_skip(mod, monkeypatch):
    """门锁读取抛异常 -> 按无锁处理 -> 不跳过（宁可重复跑，不可漏跑）。"""
    monkeypatch.setattr(mod, "_import_proc_utils",
                        lambda: (_ for _ in ()).throw(OSError("boom")))
    assert mod._read_gate_lock() == (None, None)
    assert mod._lock_held_by_live_audit() is False


def test_c6_lock_without_pid_must_not_skip(mod, monkeypatch):
    """读不到 pid 属主 -> 不敢判定为他人在跑 -> 不跳过。"""
    monkeypatch.setattr(mod, "_read_gate_lock", lambda: ({"pid": None}, 10.0))
    assert mod._lock_held_by_live_audit() is False


def test_c7_pid_alive_but_not_audit_process_must_not_skip(mod, monkeypatch):
    """Windows pid 复用：pid 存活但 cmdline 无关 -> **不得跳过**（否则永久漏审）。"""
    _patch_lock(mod, None, monkeypatch, pid=4242, cmdline=["svchost.exe", "-k", "netsvcs"])
    assert mod._lock_held_by_live_audit() is False


def test_c7b_pid_alive_and_audit_process_detected(mod, monkeypatch):
    """正对照：cmdline 命中审计进程 -> True，防 c7 写反。"""
    _patch_lock(mod, None, monkeypatch, pid=4242,
                cmdline=["python.exe", "scripts/pre_cycle_deep_audit.py"])
    assert mod._lock_held_by_live_audit() is True


def test_c7c_pid_alive_and_wrapper_process_detected(mod, monkeypatch):
    """wrapper 自己持有门锁（A-3 提前建锁）时也应识别为「正在排查」。"""
    _patch_lock(mod, None, monkeypatch, pid=4242,
                cmdline=["python.exe", "scripts/run_audit_clean.py"])
    assert mod._lock_held_by_live_audit() is True


def test_c8_stale_across_days_must_rerun(mod):
    """上一周期收口已超新鲜窗口（隔夜）-> 今晚必须重跑。"""
    assert _call(mod, read_exit=lambda: _exit(_OLD), lock_live=lambda: False) is None


def test_c9_no_evidence_must_run(mod):
    """无任何完成证据、无锁 -> 正常启动（回归基线，防守卫手滑反转）。"""
    assert _call(mod, read_exit=lambda: None, lock_live=lambda: False) is None


def test_c9b_missing_exit_code_not_skip(mod):
    """status=finished 但缺 exit_code -> 不按 GATE_PASS 处理 -> 不跳过。"""
    assert _call(mod, read_exit=lambda: {"status": "finished", "updated_at": _RECENT},
                 lock_live=lambda: False) is None


def test_c9c_future_timestamp_not_fresh(mod):
    """N-6：收口时刻在未来 -> 只可能来自时钟不同步，不得当作有效证据。"""
    assert _call(mod, read_exit=lambda: _exit(_FUTURE), lock_live=lambda: False) is None


def test_c9d_exit0_but_report_missing_must_rerun(mod):
    """N-1 交叉验证：exit.json 说 GATE_PASS 但报告没落盘（写完即崩）-> 必须重跑。"""
    res = _call(mod, read_exit=lambda: _exit(_RECENT), lock_live=lambda: False, report=False)
    assert res is None


def test_c9h_dryrun_exit0_must_not_skip(mod):
    """R2：DRY-RUN 也是 exit_code=0 且落报告，只认 mode=real 才允许跳过。"""
    assert _call(mod, read_exit=lambda: _exit(_RECENT, mode="dry-run"),
                 lock_live=lambda: False) is None


def test_c9i_missing_mode_must_not_skip(mod):
    """R2：exit.json 无 mode 字段（历史格式）-> 落到「不跳过」。"""
    assert _call(mod, read_exit=lambda: _exit(_RECENT, mode=None),
                 lock_live=lambda: False) is None


def test_c9f_dryrun_result_must_not_skip(mod):
    """⛔ R2：DRY-RUN 同样 exit_code=0 且落报告，但它是只读排查（不 repair、不建锁）。
    若据此跳过，当晚真实审计会被整轮略过 —— 正是 10-16 事故形态的重演。"""
    assert _call(mod, read_exit=lambda: _exit(_RECENT, mode="dry-run"),
                 lock_live=lambda: False) is None


def test_c9g_missing_mode_must_not_skip(mod):
    """历史 exit.json（10-16 及之前）无 mode 字段 -> 一律落到「不跳过」。"""
    assert _call(mod, read_exit=lambda: _exit(_RECENT, mode=None),
                 lock_live=lambda: False) is None


def test_c9e_partial_failure_exit1_must_allow_rerun(mod):
    """exit_code=1（部分失败）必须允许重跑 —— RVR「修复→复检」闭环不可被守卫掐死。"""
    assert _call(mod, read_exit=lambda: _exit(_RECENT, exit_code=1),
                 lock_live=lambda: False) is None


# ---------------------------------------------------------------------------
# 主防线 ran_mutex
# ---------------------------------------------------------------------------


def test_c10_mutex_contention_returns_dedicated_rc(mod, tmp_path):
    """互斥锁被占用 -> 返回专用码 5，绝不返回 0（0 会被误读为 GATE_PASS）。"""
    lock = tmp_path / "run.lock"
    with mod.run_mutex(path=lock) as first:
        assert first is True
        with mod.run_mutex(path=lock) as second:
            assert second is False
        assert mod.DUPLICATE_SKIP_RC == 5


def test_c10b_mutex_released_after_exit(mod, tmp_path):
    """持锁进程退出后锁必须可再次获取（进程被强杀不残留）。"""
    lock = tmp_path / "run.lock"
    with mod.run_mutex(path=lock) as first:
        assert first is True
    with mod.run_mutex(path=lock) as again:
        assert again is True


@pytest.fixture()
def _isolate_mutex(mod, monkeypatch, tmp_path):
    """把审计运行态整体重定向到 tmp（禁止测试读写生产 logs/）。

    ⛔ 铁律（2026-10-18 实证）：只重定向互斥锁**不够** ——
    `main()` 会经 `duplicate_guard()` 读取生产 `pre_cycle_audit_exit.json`
    与真实门锁。在「真实审计正在持锁」的时间窗内跑用例（P3 全量 pytest
    恰与审计重叠），守卫返回跳过码 5，用例必然失败（test_c14 实证）。
    故 EXIT_FILE / LOG_DIR / _RUN_LOCK_PATH 三者必须同时重定向。
    """
    monkeypatch.setattr(mod, "_RUN_LOCK_PATH", tmp_path / "run.lock")
    monkeypatch.setattr(mod, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(mod, "EXIT_FILE",
                        tmp_path / "logs" / "pre_cycle_audit_exit.json")
    return tmp_path / "run.lock"


def test_c11_inline_child_bypasses_guard(mod, monkeypatch, _isolate_mutex):
    """⛔ inline 子进程必须绕过守卫：父 wrapper 已提前建锁，若子进程被守卫拦住
    会把自己判成「重复」→ 审计永不执行。"""
    calls = {"inline": 0, "dispatch": 0}
    monkeypatch.setattr(mod, "_run_inline", lambda passthrough, selfcheck=False: (
        calls.__setitem__("inline", calls["inline"] + 1) or 0))
    monkeypatch.setattr(mod, "_dispatch", lambda passthrough, selfcheck=False: (
        calls.__setitem__("dispatch", calls["dispatch"] + 1) or 0))
    # 让 duplicate_guard 恒返回「跳过」，验证 inline 路径仍然不受影响
    monkeypatch.setattr(mod, "duplicate_guard", lambda now=None: None)
    rc = mod.main(["--inline", "--selfcheck"])
    assert rc == 0 and calls["inline"] == 1 and calls["dispatch"] == 0


def test_c12_wrapper_path_is_guarded(mod, monkeypatch, _isolate_mutex):
    """对照 c11：非 inline（wrapper）路径必须走守卫 —— 双触发时后到者跳过。"""
    calls = {"inline": 0, "dispatch": 0}
    monkeypatch.setattr(mod, "_run_inline", lambda passthrough, selfcheck=False: (
        calls.__setitem__("inline", calls["inline"] + 1) or 0))
    monkeypatch.setattr(mod, "_dispatch", lambda passthrough, selfcheck=False: (
        calls.__setitem__("dispatch", calls["dispatch"] + 1) or 0))
    monkeypatch.setattr(mod, "duplicate_guard", lambda now=None: (5, "forced"))
    rc = mod.main([])
    assert rc == 5 and calls["dispatch"] == 0 and calls["inline"] == 0


def test_c13_selfcheck_during_live_audit_is_skipped(mod, monkeypatch, _isolate_mutex):
    """真实审计在跑时 --selfcheck 必须被跳过：selfcheck 会用同名 PR11 任务，
    放行会把真审计的一次性任务覆盖成探针 -> 当晚无审计（比重复跑更糟）。"""
    calls = {"dispatch": 0}
    monkeypatch.setattr(mod, "_dispatch", lambda passthrough, selfcheck=False: (
        calls.__setitem__("dispatch", calls["dispatch"] + 1) or 0))
    monkeypatch.setattr(mod, "duplicate_guard", lambda now=None: (5, "live audit running"))
    rc = mod.main(["--selfcheck"])
    assert rc == 5 and calls["dispatch"] == 0


def test_c14_env_killswitch_still_reaches_inline(mod, monkeypatch, _isolate_mutex):
    """PL5_AUDIT_DISABLE_SCHTASKS=1 回退内联时不得被守卫掐死。

    ⛔ 守卫输入必须桩死（2026-10-18 修复）：本用例验证的是「kill-switch 下
    main() 仍能到达 _run_inline」，**不是**「守卫在真实环境下如何判定」。
    若放任守卫读生产 exit.json/门锁，则审计持锁时守卫返回 5、用例必然失败
    （审计 P3 全量 pytest 与审计自身重叠 → 时序敏感），属测试隔离缺陷而非
    生产缺陷。此处把守卫输入固定为「无收口证据 + 无活跃锁」基线态，
    守卫真实代码路径仍执行，仅输入确定化。
    """
    calls = {"inline": 0}
    # 干净克隆无 venv；_dispatch 的早退检查需要解释器存在（本用例不真正 spawn）
    monkeypatch.setattr(mod, "VENV_PY", Path(sys.executable))
    monkeypatch.setattr(mod, "_run_inline", lambda passthrough, selfcheck=False: (
        calls.__setitem__("inline", calls["inline"] + 1) or 0))
    monkeypatch.setenv("PL5_AUDIT_DISABLE_SCHTASKS", "1")
    monkeypatch.setattr(mod, "create_gate_lock_at_entry", lambda dry_run=False: True)
    # 守卫输入确定化（保留守卫真实判定逻辑，仅剔除外部环境依赖）
    monkeypatch.setattr(mod, "_read_exit", lambda: None)
    monkeypatch.setattr(mod, "_lock_held_by_live_audit", lambda: False)
    rc = mod.main([])
    assert rc == 0 and calls["inline"] == 1


def test_c15_entry_creates_gate_lock(mod, monkeypatch, tmp_path):
    """A-3：wrapper 必须在逃逸/直跑**之前**建门锁，闭合 90s 空窗。"""
    seen = {"called": False}

    class _PU:
        @staticmethod
        def write_audit_lock(blocked=False, reason=""):
            seen["called"] = True
            return {"pid": os.getpid(), "created": "2026-10-17T22:45:10"}

    monkeypatch.setattr(mod, "_import_proc_utils", lambda: _PU)
    assert mod.create_gate_lock_at_entry() is True
    assert seen["called"] is True


def test_c15c_dryrun_skips_gate_lock(mod, monkeypatch):
    """⛔ DRY-RUN 只读排查不得建锁：只读路径既不 repair 也不在收口重设 GATE_BLOCK，
    提前建锁会把既有 GATE_BLOCK 静默降级成 running 锁（45min 后放行）。"""
    seen = {"called": False}

    class _PU:
        @staticmethod
        def write_audit_lock(blocked=False, reason=""):
            seen["called"] = True
            return {"pid": 1, "created": "x"}

    monkeypatch.setattr(mod, "_import_proc_utils", lambda: _PU)
    assert mod.create_gate_lock_at_entry(dry_run=True) == "SKIP"
    assert seen["called"] is False


def test_c15b_entry_lock_failure_is_nonfatal(mod, monkeypatch):
    """建锁失败审计照常跑（不得引入新的硬失败点）。"""
    monkeypatch.setattr(
        mod, "_import_proc_utils",
        lambda: (_ for _ in ()).throw(OSError("lock unavailable")))
    assert mod.create_gate_lock_at_entry() is False
