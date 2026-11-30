"""O-88 / D-6 / D-4+C-1 回归锁 —— scripts/run_audit_clean.py 加固。

覆盖三处长期静默失效的修复：
  (a) O-88：干净 env 白名单必须保留告警邮件凭据（否则 GATE_BLOCK 邮件永发不出），
      同时仍剥离安全删除守卫（PYTHONPATH / CODEBUDDY_SAFE_DELETE_*）。
  (b) D-6：_schtasks 必须带 timeout + GBK 解码，且超时/异常不抛（合成失败对象）。
  (c) D-4/C-1：逃逸/门锁降级事实必须落进 exit.json note（绝不 print-only）。

⛔ 全隔离：EXIT_FILE 一律重定向到 tmp，create_gate_lock_at_entry 被 stub，
   绝不写真实 logs/pre_cycle_audit.lock 或 pre_cycle_audit_exit.json。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import run_audit_clean as rac  # noqa: E402


@pytest.fixture(autouse=True)
def _available_venv(monkeypatch):
    """干净克隆没有 venv；把 VENV_PY 指向当前解释器，让用例验证自身逻辑。

    ``test_run_inline_missing_venv_keeps_degraded_note`` 会在用例内再覆盖为缺失路径。
    """
    monkeypatch.setattr(rac, "VENV_PY", Path(sys.executable))


class _Proc:
    """schtasks 假返回对象（只暴露调用方依赖的三个字段）。"""

    def __init__(self, rc):
        self.returncode = rc
        self.stdout = ""
        self.stderr = ""


# ---------------------------------------------------------------------------
# (a) O-88 邮件通道：凭据保留 + 守卫仍被剥离
# ---------------------------------------------------------------------------


def test_clean_env_keeps_email_creds_but_strips_guard():
    src = {
        "PL5_EMAIL": "a@b.c",
        "PL5_AUTH_CODE": "x",
        "PL5_RECIPIENT": "d@e.f",
        "PYTHONPATH": "C:/guard",
        "CODEBUDDY_SAFE_DELETE_BULK_GUARD": "1",
        "PATH": "x",
        "TEMP": "t",
    }
    env = rac.build_clean_env(src)
    # 告警邮件凭据必须存活（否则审计永远发不出 GATE_BLOCK 邮件）
    assert env["PL5_EMAIL"] == "a@b.c"
    assert env["PL5_AUTH_CODE"] == "x"
    assert env["PL5_RECIPIENT"] == "d@e.f"
    # 守卫传播通道必须仍被剥离（保留凭据不得把守卫带回来）
    assert "PYTHONPATH" not in env
    assert "CODEBUDDY_SAFE_DELETE_BULK_GUARD" not in env


# ---------------------------------------------------------------------------
# (b) D-6 schtasks 加固：timeout / GBK / 不抛
# ---------------------------------------------------------------------------


def test_schtasks_timeout_returns_124(monkeypatch):
    def boom(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd="x", timeout=60)

    monkeypatch.setattr(rac.subprocess, "run", boom)
    proc = rac._schtasks(["schtasks"])
    assert proc.returncode == 124


def test_schtasks_generic_exception_returns_125(monkeypatch):
    def boom(cmd, **kw):
        raise RuntimeError("nope")

    monkeypatch.setattr(rac.subprocess, "run", boom)
    proc = rac._schtasks(["schtasks"])
    assert proc.returncode == 125


def test_schtasks_passes_timeout_and_gbk(monkeypatch):
    captured = {}

    def fake(cmd, **kw):
        captured.update(kw)
        return _Proc(0)

    monkeypatch.setattr(rac.subprocess, "run", fake)
    proc = rac._schtasks(["schtasks"])
    assert proc.returncode == 0
    assert captured["timeout"] == 60
    assert captured["encoding"] == "gbk"
    assert captured["errors"] == "replace"
    assert captured["capture_output"] is True


# ---------------------------------------------------------------------------
# (c) D-4/C-1 降级留痕：去重登记 + inline 收口写 note
# ---------------------------------------------------------------------------


def test_degraded_notes_dedup():
    rac._DEGRADED_NOTES.clear()
    rac._note_degraded("A")
    rac._note_degraded("A")
    assert rac._degraded_note() == "A"


def test_run_inline_writes_degraded_note(tmp_path, monkeypatch):
    rac._DEGRADED_NOTES.clear()
    monkeypatch.setattr(rac, "EXIT_FILE", tmp_path / "exit.json")
    # ⛔ 禁止写真实 logs/：轮询日志重定向到 tmp（O-8 生产零写入）
    monkeypatch.setattr(rac, "LOG_DIR", tmp_path)
    monkeypatch.setattr(rac.subprocess, "call", lambda *a, **kw: 0)
    rac._note_degraded("A")
    rc = rac._run_inline([])
    assert rc == 0
    data = json.loads((tmp_path / "exit.json").read_text(encoding="utf-8"))
    assert data["status"] == "finished"
    assert "A" in data["note"]


# ---------------------------------------------------------------------------
# (d) 逃逸创建失败 → 降级事实必须落 exit.json
# ---------------------------------------------------------------------------


def test_dispatch_task_create_failure_records_escape_degraded(tmp_path, monkeypatch):
    rac._DEGRADED_NOTES.clear()
    monkeypatch.delenv(rac.KILL_SWITCH_ENV, raising=False)
    monkeypatch.setattr(rac, "EXIT_FILE", tmp_path / "exit.json")
    # 避免触碰真实生产门锁
    monkeypatch.setattr(rac, "create_gate_lock_at_entry", lambda dry_run=False: True)

    def fake_inline(args, selfcheck=False):
        rac._write_exit("finished", exit_code=0,
                        note=rac._degraded_note(), mode="real")
        return 0

    monkeypatch.setattr(rac, "_run_inline", fake_inline)
    monkeypatch.setattr(rac, "_schtasks", lambda cmd: _Proc(1))

    rc = rac._dispatch([], selfcheck=False)
    assert rc == 0
    data = json.loads((tmp_path / "exit.json").read_text(encoding="utf-8"))
    assert "ESCAPE_DEGRADED" in data["note"]


# ---------------------------------------------------------------------------
# (e) D-4 补：早退 / 超时分支也必须保留降级事实（verify-rac 发现）
# ---------------------------------------------------------------------------


def test_run_inline_spawn_failure_keeps_degraded_note(tmp_path, monkeypatch):
    """spawn 异常分支原写死 note 会丢降级事实 -> 必须并上 _degraded_note()。"""
    rac._DEGRADED_NOTES.clear()
    monkeypatch.setattr(rac, "EXIT_FILE", tmp_path / "exit.json")
    monkeypatch.setattr(rac, "LOG_DIR", tmp_path)

    def boom(*a, **kw):
        raise OSError("spawn boom")

    monkeypatch.setattr(rac.subprocess, "call", boom)
    rac._note_degraded("GATE_DEGRADED")
    rc = rac._run_inline([])
    assert rc == 3
    data = json.loads((tmp_path / "exit.json").read_text(encoding="utf-8"))
    assert "spawn failed" in data["note"]
    assert "GATE_DEGRADED" in data["note"]


def test_run_inline_missing_venv_keeps_degraded_note(tmp_path, monkeypatch):
    """venv 缺失早退分支同样不得覆盖降级事实。"""
    rac._DEGRADED_NOTES.clear()
    monkeypatch.setattr(rac, "EXIT_FILE", tmp_path / "exit.json")
    # 当前 VENV_PY 分支在 LOG_DIR 之前 return，但显式隔离以防将来重排
    monkeypatch.setattr(rac, "LOG_DIR", tmp_path)
    monkeypatch.setattr(rac, "VENV_PY", tmp_path / "no_such_python.exe")
    rac._note_degraded("ESCAPE_DISABLED")
    rc = rac._run_inline([])
    assert rc == 3
    data = json.loads((tmp_path / "exit.json").read_text(encoding="utf-8"))
    assert "venv python missing" in data["note"]
    assert "ESCAPE_DISABLED" in data["note"]


def test_dispatch_timeout_records_degradation(tmp_path, monkeypatch):
    """逃逸超时（rc=4）原先不写 exit.json -> 父进程降级事实丢失，必须补记。"""
    rac._DEGRADED_NOTES.clear()
    monkeypatch.delenv(rac.KILL_SWITCH_ENV, raising=False)
    monkeypatch.setattr(rac, "EXIT_FILE", tmp_path / "exit.json")
    monkeypatch.setattr(rac, "create_gate_lock_at_entry", lambda dry_run=False: False)
    monkeypatch.setattr(rac, "create_audit_task",
                        lambda args, selfcheck=False: (True, "ok"))
    monkeypatch.setattr(rac, "delete_audit_task", lambda: True)
    monkeypatch.setattr(rac, "wait_for_exit", lambda *a, **kw: None)

    rc = rac._dispatch([], selfcheck=False)
    assert rc == 4
    data = json.loads((tmp_path / "exit.json").read_text(encoding="utf-8"))
    assert data["status"] == "finished"
    assert data["exit_code"] == 4
    assert "AUDIT_GATE_DEGRADED" in data["note"]
