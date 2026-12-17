"""云端 Linux 可运行性回归（2026-12-17）。

背景：云端日循环 ``scripts/deploy/cloud/run_cycle.sh`` 面向 Linux，但
``monitor/pl5_proc_utils.py`` 曾在模块级无条件 ``import msvcrt``（Windows 专属），
导致 ``import src.core.data.collector`` 直接 ModuleNotFoundError，整条主链
（采集→特征→训练→预测）在 Linux 上无法导入。此外 ``run_full_pipeline`` 在
重叠执行时曾裸 ``return``（None），日循环入口读到的仍是上一轮
``last_run_success=True``，把「未执行」误报为「成功」。

本文件锁定两条行为契约：
1. ``cycle_launch_lock`` 在任意平台都能真实互斥（POSIX 走 fcntl，Windows 走 msvcrt）；
2. 拿不到运行锁时 ``run_full_pipeline`` 必须显式返回 False。
"""

from __future__ import annotations

import pytest

from monitor import pl5_proc_utils as pu
from src.app.auto_scheduler_v8 import AutoSchedulerV8


def test_cycle_launch_lock_mutual_exclusion(monkeypatch, tmp_path):
    """同一进程内二次获取必须被判定为 Busy（验证锁真实生效，而非空转）。"""
    monkeypatch.setattr(pu, "_CYCLE_LAUNCH_LOCK_PATH", tmp_path / "cycle_launch.lock")

    with pu.cycle_launch_lock(timeout=1.0):
        with pytest.raises(pu.CycleLaunchLockBusy):
            with pu.cycle_launch_lock(timeout=0.1):
                pass

    # 释放后应可再次获取（无陈旧锁残留）
    with pu.cycle_launch_lock(timeout=1.0):
        pass


def test_run_full_pipeline_returns_false_when_lock_busy(monkeypatch):
    """重叠执行时必须显式返回 False，避免调用方把上一轮状态当成本轮成功。"""
    scheduler = object.__new__(AutoSchedulerV8)
    monkeypatch.setattr(scheduler, "_acquire_run_lock", lambda: False)

    assert scheduler.run_full_pipeline() is False
