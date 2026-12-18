# -*- coding: utf-8 -*-
"""cycle_launch_lock 跨平台互斥回归锁（2026-12-18）。

背景缺陷：`monitor/pl5_proc_utils.py` 模块级无条件 `import msvcrt`，POSIX 上
ModuleNotFoundError 连带整条数据链不可导入；修复为 msvcrt/fcntl 双实现后，
必须证明「互斥语义」没有退化成无锁（否则 guard/sentinel 双拉周期 TOCTOU 复发）。

本用例用**真实子进程**持锁，再验证父进程非阻塞获取被判 Busy；子进程退出后
父进程可正常获取。两个方向都测：真互斥 + 释放后可重入。
"""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "monitor"))

import pl5_proc_utils as pu  # noqa: E402

_CHILD = r"""
import sys, time
sys.path.insert(0, r"{root}")
sys.path.insert(0, r"{monitor}")
import pl5_proc_utils as pu
from pathlib import Path
pu._CYCLE_LAUNCH_LOCK_PATH = Path(r"{lock}")
with pu.cycle_launch_lock(timeout=2.0):
    print("LOCKED", flush=True)
    time.sleep(1.2)
"""


def test_lock_is_mutually_exclusive(tmp_path):
    lock = tmp_path / "cycle_launch.lock"
    code = _CHILD.format(root=str(ROOT), monitor=str(ROOT / "monitor"), lock=str(lock))
    child = subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout.readline().strip() == "LOCKED", "子进程未能取得锁"
        pu._CYCLE_LAUNCH_LOCK_PATH = lock
        with pytest.raises(pu.CycleLaunchLockBusy):
            with pu.cycle_launch_lock(timeout=0.3):
                pytest.fail("锁被占用时父进程不应取得锁")
    finally:
        child.wait(timeout=10)

    # 子进程退出后锁必须可重入（OS 释放，无陈旧锁）
    with pu.cycle_launch_lock(timeout=1.0):
        pass


def test_lock_released_after_exception(tmp_path):
    """上下文内抛异常也必须释放锁（finally 路径）。"""
    pu._CYCLE_LAUNCH_LOCK_PATH = tmp_path / "cycle_launch.lock"
    with pytest.raises(RuntimeError):
        with pu.cycle_launch_lock(timeout=1.0):
            raise RuntimeError("boom")
    with pu.cycle_launch_lock(timeout=1.0):
        pass
