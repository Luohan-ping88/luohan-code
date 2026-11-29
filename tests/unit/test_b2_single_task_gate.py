"""B2-1.4 回归锁：`--task` 单任务调用准入（启动互斥 + 同周期完成判定）。

验收（B2 方案一 1.4 原文）：
  * 同周期二次调用直接退出且不写 last_successful_run；
  * cycle_launch_lock 只包「判定」段，不包任务本体（SMTP 防死锁——慢任务/SMTP
    挂死不得长期占锁把 guard 的拉起决策饿死）。

实现纪律：判定先于 AutoSchedulerV8() 构造（构造有读状态等副作用，拒绝路径
不得触发）。测试全程 monkeypatch monitor.pl5_proc_utils 的三个入口（锁/进程
探测/完成判定），绝不触碰生产 logs/cycle_launch.lock 与状态文件。
"""
import contextlib
import os
import sys
from pathlib import Path

import pytest

import monitor.pl5_proc_utils as pu
import src.app.auto_scheduler_v8 as sched


@pytest.fixture()
def gate_calls(monkeypatch):
    """替身三件套：假锁（记录进出）/假进程探测/假完成判定，全部零生产副作用。"""
    calls = {"lock_enter": 0, "lock_exit": 0, "pid_calls": 0, "done_paths": []}

    @contextlib.contextmanager
    def _fake_lock(timeout=3.0):
        calls["lock_enter"] += 1
        yield
        calls["lock_exit"] += 1

    monkeypatch.setattr(pu, "cycle_launch_lock", _fake_lock)
    monkeypatch.setattr(pu, "find_pipeline_pid", lambda: None)
    monkeypatch.setattr(
        pu, "today_cycle_done", lambda p: calls["done_paths"].append(str(p)) or False
    )
    return calls


# ── 行为四态 ──────────────────────────────────────────────────────────
def test_gate_run_when_idle_and_cycle_not_done(gate_calls):
    assert sched._single_task_admission_gate("send_report") == "run"
    assert gate_calls["lock_enter"] == 1 and gate_calls["lock_exit"] == 1


def test_gate_skip_done_same_cycle(gate_calls, monkeypatch):
    """验收原文：同周期二次调用直接退出（skip_done），且不写任何状态。"""
    monkeypatch.setattr(pu, "today_cycle_done", lambda p: gate_calls["done_paths"].append(str(p)) or True)
    assert sched._single_task_admission_gate("send_report") == "skip_done"
    # 判定用的状态真源必须与 pl5_guard.STATUS 同一文件
    assert gate_calls["done_paths"], "today_cycle_done 未被调用"
    assert gate_calls["done_paths"][0].endswith("scheduler_v8_status.json")


def test_gate_refuse_when_pipeline_running(gate_calls, monkeypatch):
    monkeypatch.setattr(pu, "find_pipeline_pid", lambda: 22216)
    assert sched._single_task_admission_gate("fetch") == "refuse_running"
    # 并发拒绝短路：不得再评估完成判定（pipeline 在跑本身就是硬拒绝）
    assert gate_calls["done_paths"] == []


def test_gate_busy_when_lock_held(gate_calls, monkeypatch):
    @contextlib.contextmanager
    def _busy_lock(timeout=3.0):
        raise pu.CycleLaunchLockBusy("cycle_launch lock busy")
        yield  # pragma: no cover

    monkeypatch.setattr(pu, "cycle_launch_lock", _busy_lock)
    assert sched._single_task_admission_gate("send_report") == "busy"


# ── 接线纪律（防闸门被旁路）────────────────────────────────────────────
def test_gate_wired_before_scheduler_construction():
    """__main__ 内：闸门调用必须先于 AutoSchedulerV8() 构造，且 skip_done→exit(0)。"""
    src = Path(sched.__file__).read_text(encoding="utf-8")
    main_block = src.split('if __name__ == "__main__":', 1)[1]
    gate_pos = main_block.index("_single_task_admission_gate(args.task)")
    sched_pos = main_block.index("scheduler = AutoSchedulerV8()")
    assert gate_pos < sched_pos, "单任务准入闸门必须先于调度器构造（拒绝路径不得触发构造副作用）"
    assert 'if _verdict == "skip_done":' in main_block
    assert 'if _verdict in ("refuse_running", "busy"):' in main_block


def test_lock_wraps_decision_only():
    """锁内只有判定（find_pipeline_pid/today_cycle_done）——AST 级确认锁体内
    没有任务执行调用（execute_with_retry 必须在锁外，SMTP 防死锁）。"""
    import ast

    src = Path(sched.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "_single_task_admission_gate"
    )
    with_node = next(
        n for n in ast.walk(fn) if isinstance(n, ast.With)
    )
    stmt_src = ast.dump(with_node)
    assert "execute_with_retry" not in stmt_src
    assert "task_fetch_data" not in stmt_src and "task_send_report" not in stmt_src
    # 判定调用必须在锁体内
    assert "find_pipeline_pid" in stmt_src and "today_cycle_done" in stmt_src


def test_o76_import_discipline_in_gate():
    """闸门内对 monitor 的导入只允许 pl5_proc_utils（O-76 豁免清单纪律）。"""
    src = Path(sched.__file__).read_text(encoding="utf-8")
    gate_src = src[src.index("def _single_task_admission_gate"):]
    gate_src = gate_src[: gate_src.index('if __name__')]
    assert "monitor.pl5_guard" not in gate_src
    assert "monitor.pl5_keepalive" not in gate_src
    assert "from monitor.pl5_proc_utils import" in gate_src


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
