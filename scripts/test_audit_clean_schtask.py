"""P-6c 回归：run_audit_clean 计划任务逃逸链路（全隔离，不触真实 schtasks）。

背景（2026-09-16 实证）：自动化会话死亡 → Job 对象连带硬杀审计 → 锁残留 →
guard 45min 老化 fail-open，RVR 门失效。修复：wrapper 默认经一次性计划任务
逃逸执行 + 退出文件轮询透传。本测试全部用 tmp 退出文件 + mock subprocess，
不创建/删除任何真实计划任务，不触碰生产 logs/。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scripts.run_audit_clean as rac


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    """隔离退出文件 + 禁用真实 schtasks/time。

    on_create_exit 模拟「任务上下文的 inline 跑完并写退出文件」：
    外层 main 会先清退出文件再建任务，故由 fake /create 触发时写入。"""
    calls = {"create": [], "delete": []}
    state = {"on_create_exit": None}

    def fake_schtasks(cmd):
        if cmd[:2] == ["schtasks", "/create"]:
            calls["create"].append(cmd)
            if state["on_create_exit"] is not None:
                rac._write_exit("finished", exit_code=state["on_create_exit"])
            return _Proc(0)
        if cmd[:2] == ["schtasks", "/delete"]:
            calls["delete"].append(cmd)
            return _Proc(0)
        raise AssertionError("unexpected schtasks call: %r" % (cmd,))

    monkeypatch.setattr(rac, "EXIT_FILE", tmp_path / "pre_cycle_audit_exit.json")
    monkeypatch.setattr(rac, "_schtasks", fake_schtasks)
    monkeypatch.setattr(rac.time, "sleep", lambda s: None)
    # [D-4/隔离补] 禁止测试触碰生产 logs/：轮询日志、互斥锁、门锁全部重定向/桩掉，
    # 否则 _run_inline 会 open logs/pre_cycle_audit_run_<date>.log、run_mutex 会 open
    # logs/pre_cycle_audit_run.lock、_dispatch 会真调 write_audit_lock 写门锁。
    monkeypatch.setattr(rac, "LOG_DIR", tmp_path)
    monkeypatch.setattr(rac, "_RUN_LOCK_PATH", tmp_path / "pre_cycle_audit_run.lock")
    monkeypatch.setattr(rac, "create_gate_lock_at_entry", lambda dry_run=False: True)
    return SimpleNamespace(calls=calls, state=state, tmp=tmp_path)


class _Proc:
    def __init__(self, rc):
        self.returncode = rc
        self.stdout = ""
        self.stderr = ""


class SimpleNamespace:
    def __init__(self, **kw):
        self.__dict__.update(kw)


# ---------------------------------------------------------------------------
# 调度时刻与任务动作
# ---------------------------------------------------------------------------

def test_dispatch_start_always_future_and_hhmm():
    """触发时刻 = floor(now+90s)，恒在未来且为合法 HH:MM。"""
    for base in ["2026-09-17 21:55:00", "2026-09-17 21:57:49", "2026-09-17 21:59:20"]:
        now = datetime.strptime(base, "%Y-%m-%d %H:%M:%S")
        hhmm = rac._dispatch_start_hhmm(now)
        assert len(hhmm) == 5 and hhmm[2] == ":"
        fire = datetime.strptime("2026-09-17 " + hhmm, "%Y-%m-%d %H:%M")
        assert now < fire <= now.replace(second=0) + timedelta(minutes=2)


def test_task_action_uses_absolute_paths_and_inline():
    act = rac._task_action(["--dry-run"])
    assert act.startswith(str(rac.VENV_PY))
    assert "--inline" in act
    assert "--dry-run" in act
    # F:\PL5 路径无空格 → 动作串无引号需求
    assert '"' not in act


# ---------------------------------------------------------------------------
# 默认模式：建任务 → 轮询退出文件 → 透传
# ---------------------------------------------------------------------------

def test_default_flow_creates_task_and_passthrough_exit_code(isolated, monkeypatch):
    """happy path：任务创建成功，任务侧写退出文件 finished rc=2 → main 返回 2。"""
    isolated.state["on_create_exit"] = 2

    rc = rac.main([])

    assert rc == 2
    assert len(isolated.calls["create"]) == 1
    cmd = isolated.calls["create"][0]
    assert cmd[cmd.index("/tn") + 1] == rac.TASK_NAME
    assert cmd[cmd.index("/sc") + 1] == "once"
    assert cmd[cmd.index("/tr") + 1].startswith(str(rac.VENV_PY))
    assert "--inline" in cmd[cmd.index("/tr") + 1]
    assert len(isolated.calls["delete"]) == 1  # 尽力清理


def test_default_flow_creates_task_with_passthrough_args(isolated):
    isolated.state["on_create_exit"] = 0
    rc = rac.main(["--dry-run"])
    assert rc == 0
    tr = isolated.calls["create"][0][isolated.calls["create"][0].index("/tr") + 1]
    assert "--dry-run" in tr


def test_default_flow_timeout_returns_4(isolated, monkeypatch):
    """超时未决 → rc=4（不杀任务上下文进程，晨检看退出文件）。"""
    clock = {"t": 0.0}
    monkeypatch.setattr(rac.time, "monotonic", lambda: clock["t"])

    def fake_sleep(s):
        clock["t"] += s + rac.WAIT_TIMEOUT_S  # 一次 sleep 跳过整个预算

    monkeypatch.setattr(rac.time, "sleep", fake_sleep)
    rc = rac.main([])
    assert rc == 4


def test_create_failure_falls_back_to_inline(isolated, monkeypatch):
    """schtasks /create 失败 → 回退会话内直跑（旧行为保底）。"""
    calls = {"inline": 0}

    def fake_inline(args, selfcheck=False):
        calls["inline"] += 1
        return 5

    monkeypatch.setattr(rac, "_run_inline", fake_inline)
    monkeypatch.setattr(rac, "_schtasks", lambda cmd: _Proc(1))
    rc = rac.main([])
    assert rc == 5
    assert calls["inline"] == 1


def test_kill_switch_disables_schtasks(isolated, monkeypatch):
    """PL5_AUDIT_DISABLE_SCHTASKS=1 → 旧内联直跑，不碰 schtasks。"""
    monkeypatch.setenv(rac.KILL_SWITCH_ENV, "1")
    calls = {"inline": 0}

    def fake_inline(args, selfcheck=False):
        calls["inline"] += 1
        return 0

    monkeypatch.setattr(rac, "_run_inline", fake_inline)
    rc = rac.main([])
    assert rc == 0
    assert calls["inline"] == 1
    assert isolated.calls["create"] == []


# ---------------------------------------------------------------------------
# inline 运行器：退出文件 + 干净 env 加固
# ---------------------------------------------------------------------------

def test_inline_writes_exit_file_and_unbuffered_env(isolated, monkeypatch):
    """inline：首写 running → 子进程结束写 finished(exit_code)；env 含 PYTHONUNBUFFERED=1。"""
    captured = {}

    def fake_call(cmd, cwd, env, stdin, stdout, stderr):
        captured["env_keys"] = set(env)
        captured["cmd"] = cmd
        # 模拟子进程先读 running 态
        raw = json.loads(rac.EXIT_FILE.read_text(encoding="utf-8"))
        assert raw["status"] == "running"
        return 2

    monkeypatch.setattr(rac.subprocess, "call", fake_call)
    rc = rac._run_inline([])
    assert rc == 2
    assert "PYTHONUNBUFFERED" in captured["env_keys"]
    assert captured["env_keys"] >= {"PATH", "PL5_NUM_THREADS", "PYTHONIOENCODING"}
    data = json.loads(rac.EXIT_FILE.read_text(encoding="utf-8"))
    assert data["status"] == "finished"
    assert data["exit_code"] == 2


def test_inline_selfcheck_runs_probe_not_audit(isolated, monkeypatch):
    """selfcheck：命令为 venv python -c 探针，不引用 pre_cycle_deep_audit.py。"""
    captured = {}

    def fake_call(cmd, **kw):
        captured["cmd"] = cmd
        return 0

    monkeypatch.setattr(rac.subprocess, "call", fake_call)
    rc = rac._run_inline([], selfcheck=True)
    assert rc == 0
    assert "-c" in captured["cmd"]
    assert str(rac.AUDIT) not in captured["cmd"]


def test_inline_missing_venv_writes_exit_3(isolated, monkeypatch):
    monkeypatch.setattr(rac, "VENV_PY", isolated.tmp / "no_such_python.exe")
    rc = rac._run_inline([])
    assert rc == 3
    data = json.loads(rac.EXIT_FILE.read_text(encoding="utf-8"))
    assert data["status"] == "finished" and data["exit_code"] == 3


def test_read_exit_ignores_running_and_garbage(isolated):
    assert rac._read_exit() is None  # 文件缺失
    rac._write_exit("running")
    assert rac._read_exit() is None  # running 非 finished
    rac.EXIT_FILE.write_text("not-json", encoding="utf-8")
    assert rac._read_exit() is None  # 损坏
