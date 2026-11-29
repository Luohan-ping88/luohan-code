"""O-93 A1 / O-94 回归锁。

O-93·A1：`scripts/audit_gate_lock.py create` 不得无条件以自身 pid 覆写门锁。
        调用方常是寿命只有数秒的一次性进程（AI 自动化第一步），覆写后锁里
        记的是随即消失的 pid，run_audit_clean 的幂等守卫据 pid 存活判定会
        得出「无人持锁」→ 放行第二轮审计 → 两轮互相覆盖 exit.json/报告。

O-94：`scripts/pre_cycle_deep_audit.py::phase_autofix` 在 DRY_RUN 下必须**真的
        只读**。2026-10-16 审计降级为 DRY-RUN 时，P4 仍真实删除了
        daily_cycle_run_PROD_20261015.log，而报告自称「只读排查」。
"""
from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_GATE = _ROOT / "scripts" / "audit_gate_lock.py"
_AUDIT = _ROOT / "scripts" / "pre_cycle_deep_audit.py"


@pytest.fixture(scope="module")
def gate():
    for p in (str(_ROOT), str(_ROOT / "monitor")):
        if p not in sys.path:
            sys.path.insert(0, p)
    spec = importlib.util.spec_from_file_location("_gate_lock_under_test", _GATE)
    m = importlib.util.module_from_spec(spec)
    sys.modules["_gate_lock_under_test"] = m
    spec.loader.exec_module(m)
    return m


class _FakeProc:
    def __init__(self, cmd):
        self._c = cmd

    def cmdline(self):
        return self._c


def _install_lock(gate, monkeypatch, *, pid, cmd, age=10.0):
    """把门锁重定向到内存视图（绝不碰真实 logs/pre_cycle_audit.lock）。"""
    import time

    payload = {"pid": pid, "blocked": False, "reason": "pre-cycle audit running"}

    class _Path:
        name = "pre_cycle_audit.lock"

        def read_text(self, encoding="utf-8"):
            import json

            return json.dumps(payload)

        def stat(self):
            class _St:
                st_mtime = time.time() - age

            return _St()

    monkeypatch.setattr(gate, "PRE_AUDIT_LOCK_PATH", _Path())
    import psutil

    monkeypatch.setattr(psutil, "pid_exists", lambda p: p == pid)
    monkeypatch.setattr(psutil, "Process", lambda p: _FakeProc(cmd))


# ---------------------------------------------------------------------------
# O-93 A1
# ---------------------------------------------------------------------------


def test_a1_foreign_live_holder_refuses_overwrite(gate, monkeypatch, capsys):
    """他人（活着的审计进程）持锁 -> 拒绝覆写，且退出码仍为 0（幂等成功，非错误）。"""
    me = 999999
    _install_lock(gate, monkeypatch, pid=me,
                  cmd=["python.exe", "scripts/pre_cycle_deep_audit.py"])
    monkeypatch.setattr("os.getpid", lambda: 4242)

    class _Args:
        force = False

    rc = gate.cmd_create(_Args())
    out = capsys.readouterr().out
    assert rc == 0 and "LOCK_HELD_BY_PID" in out and "拒绝覆写" in out


def test_a1_no_holder_creates(gate, monkeypatch, capsys):
    """无有效持有者 -> 正常建锁（回归：不得把守卫写反成永远不建）。"""
    import pl5_proc_utils

    _install_lock(gate, monkeypatch, pid=1, cmd=["svchost.exe"], age=99 * 3600)
    monkeypatch.setattr("os.getpid", lambda: 4242)
    created = {}

    def _write(blocked=False, reason=""):
        created["ok"] = True
        return {"pid": 4242, "created": "2026-10-17T22:45:10"}

    monkeypatch.setattr(gate, "write_audit_lock", _write)
    monkeypatch.setattr("os.getpid", lambda: 4242)

    class _Args:
        force = False

    rc = gate.cmd_create(_Args())
    assert rc == 0 and created.get("ok") is True
    assert "LOCK_CREATED" in capsys.readouterr().out
    assert hasattr(pl5_proc_utils, "PRE_AUDIT_LOCK_PATH")


def test_a1_pid_reuse_not_treated_as_holder(gate, monkeypatch):
    """pid 存活但 cmdline 无关（Windows pid 复用）-> 不算持有者 -> 允许建锁。"""
    _install_lock(gate, monkeypatch, pid=777, cmd=["notepad.exe"])
    assert gate._live_audit_holder() is None


def test_a1_dead_pid_not_treated_as_holder(gate, monkeypatch):
    """pid 已死 -> 陈旧锁 -> 不算持有者。"""
    _install_lock(gate, monkeypatch, pid=888, cmd=["python.exe", "pre_cycle_deep_audit.py"])
    import psutil

    monkeypatch.setattr(psutil, "pid_exists", lambda p: False)
    assert gate._live_audit_holder() is None


# ---------------------------------------------------------------------------
# O-94：DRY-RUN 必须只读
# ---------------------------------------------------------------------------


def _phase_autofix_node():
    tree = ast.parse(_AUDIT.read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == "phase_autofix":
            return n
    raise AssertionError("phase_autofix 未找到")


def test_o94_dryrun_guard_exists():
    src = _AUDIT.read_text(encoding="utf-8")
    assert "if DRY_RUN:" in src


def test_o94_dryrun_guard_precedes_any_remove():
    """守卫必须出现在函数内**第一个删除动作之前**（顺序断言，非文本存在性）。"""
    fn = _phase_autofix_node()
    first_dry_run = None
    first_remove = None
    for i, st in enumerate(fn.body):
        if isinstance(st, ast.If):
            test = ast.unparse(st.test)
            if test == "DRY_RUN" and first_dry_run is None:
                first_dry_run = i
        if "remove" in ast.unparse(st) and first_remove is None:
            first_remove = i
    assert first_dry_run is not None, "缺少 DRY_RUN 早退守卫"
    assert first_remove is not None, "未找到删除动作（测试前提失效）"
    assert first_dry_run < first_remove, "DRY_RUN 守卫必须早于任何删除动作"


def test_o94_dryrun_guard_returns():
    src = ast.unparse(_phase_autofix_node())
    assert "if DRY_RUN:" in src and "return ph" in src


# ---------------------------------------------------------------------------
# N-1 / B-1：GATE_BLOCK 不得被静默降级（Rex 实测：保护期会从「到次日 22:01」
# 塌缩成「45 分钟」—— 带病系统在 45min 后被 guard 拉起）
# ---------------------------------------------------------------------------


def _future_iso(days=1):
    import datetime as _d

    return (_d.datetime.now() + _d.timedelta(days=days)).isoformat(timespec="seconds")


def _blocked_path(payload):
    import json as _json
    import time as _time

    class _P:
        name = "pre_cycle_audit.lock"

        def read_text(self, encoding="utf-8"):
            return _json.dumps(payload)

        def stat(self):
            class _S:
                st_mtime = _time.time() - 10.0

            return _S()

    return _P()


def test_b1_gate_block_preserved_at_entry():
    """未过期的 GATE_BLOCK 必须被保留，降级成「排查中」锁 = 45min 后带病放行。"""
    import importlib.util

    for p in (str(_ROOT), str(_ROOT / "monitor")):
        if p not in sys.path:
            sys.path.insert(0, p)
    spec = importlib.util.spec_from_file_location("_rac_block", _ROOT / "scripts" / "run_audit_clean.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    wrote = {"n": 0}

    class _PU:
        @staticmethod
        def write_audit_lock(blocked=False, reason="", valid_until=None):
            wrote["n"] += 1
            return {"pid": 1, "created": "x"}

    m._import_proc_utils = lambda: _PU
    m._read_gate_lock = lambda: ({"blocked": True, "valid_until": _future_iso(),
                                  "reason": "GATE_BLOCK"}, 10.0)
    assert m.create_gate_lock_at_entry() is True
    assert wrote["n"] == 0, "未过期 GATE_BLOCK 被降级了（会把保护期从次日 22:01 砍到 45min）"


def test_b1b_expired_gate_block_is_replaced():
    """已过期的 GATE_BLOCK 应允许重建（否则次日排查会被上一轮 BLOCK 卡死）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("_rac_block2", _ROOT / "scripts" / "run_audit_clean.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    wrote = {"n": 0}

    class _PU:
        @staticmethod
        def write_audit_lock(blocked=False, reason="", valid_until=None):
            wrote["n"] += 1
            return {"pid": 1, "created": "x"}

    m._import_proc_utils = lambda: _PU
    m._read_gate_lock = lambda: ({"blocked": True, "valid_until": _future_iso(days=-2)}, 10.0)
    assert m.create_gate_lock_at_entry() is True
    assert wrote["n"] == 1


def test_b1c_cli_create_refuses_to_downgrade_block(gate, monkeypatch, capsys):
    """audit_gate_lock create 同样不得降级未过期 GATE_BLOCK。"""
    monkeypatch.setattr(gate, "PRE_AUDIT_LOCK_PATH",
                        _blocked_path({"blocked": True, "valid_until": _future_iso(),
                                       "reason": "GATE_BLOCK"}))

    class _Args:
        force = False

    rc = gate.cmd_create(_Args())
    out = capsys.readouterr().out
    assert rc == 0 and "LOCK_BLOCK_UNTIL" in out and "拒绝降级" in out


def test_b1d_cli_create_force_allows_downgrade(gate, monkeypatch, capsys):
    """--force 是可用的逃生口（紧急人工处置）。"""
    monkeypatch.setattr(gate, "PRE_AUDIT_LOCK_PATH",
                        _blocked_path({"blocked": True, "valid_until": _future_iso()}))

    def _write(blocked=False, reason=""):
        return {"pid": 4242, "created": "x"}

    monkeypatch.setattr(gate, "write_audit_lock", _write)

    class _Args:
        force = True

    rc = gate.cmd_create(_Args())
    assert rc == 0 and "LOCK_CREATED" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# O-93·R1：第三个建锁入口（审计自身启动时）也必须继承 GATE_BLOCK
# ---------------------------------------------------------------------------


def _main_node():
    import ast as _a

    tree = _a.parse((_ROOT / "scripts" / "pre_cycle_deep_audit.py").read_text(encoding="utf-8"))
    for n in tree.body:
        if isinstance(n, _a.FunctionDef) and n.name == "main":
            return n
    raise AssertionError("main() 未找到")


def test_r1_audit_startup_inherits_gate_block():
    """审计启动时不得无条件 write_audit_lock(blocked=False)，须先判未过期 BLOCK。"""
    src = (_ROOT / "scripts" / "pre_cycle_deep_audit.py").read_text(encoding="utf-8")
    assert "_unexpired_gate_block()" in src
    assert "inherited_block" in src


def test_r1b_inherited_block_not_released_on_exception():
    """异常路径只释放本轮自建的排查锁，继承来的 GATE_BLOCK 必须保持有效。"""
    src = (_ROOT / "scripts" / "pre_cycle_deep_audit.py").read_text(encoding="utf-8")
    assert "if lock_held and not inherited_block:" in src


def test_r2_mode_field_written_by_wrapper():
    """exit.json 必须带 mode 字段，供幂等守卫区分 real / dry-run。"""
    src = (_ROOT / "scripts" / "run_audit_clean.py").read_text(encoding="utf-8")
    assert '_write_exit(status, exit_code=None, note="", mode=None):' in src
    assert 'prev.get("mode") == "real"' in src
