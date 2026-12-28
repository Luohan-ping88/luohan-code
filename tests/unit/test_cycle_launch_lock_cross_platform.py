"""cycle_launch_lock 跨平台互斥语义回归。

02f161f 把该锁从「硬 import msvcrt」改为「Windows msvcrt / POSIX flock +
进程内标志」，并补了空文件 1 字节填充。它是 guard/sentinel 决定「谁去启动周期」
的唯一互斥原语，语义错了的表现是**周期静默不启动**或**双启动**，且原实现
在 Linux/CI 上直接 ImportError。改动前后均无任何直接测试（145-188 行零覆盖）。

本文件锁定：获取写盘契约、同进程二次进入判 Busy、释放后可重入、异常路径仍释放、
跨进程真实占用判 Busy、既有锁文件不被截断。
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time

import pytest

from monitor import pl5_proc_utils as pu


@pytest.fixture
def lock_path(tmp_path, monkeypatch):
    path = tmp_path / "nested" / "cycle_launch.lock"
    monkeypatch.setattr(pu, "_CYCLE_LAUNCH_LOCK_PATH", path)
    monkeypatch.setattr(pu, "_IN_PROCESS_LOCK", threading.Lock())
    return path


def test_acquire_creates_parent_dirs_and_pads_empty_file(lock_path):
    with pu.cycle_launch_lock(timeout=2.0):
        assert lock_path.exists()
        # Windows msvcrt 要求锁定区域已存在，空文件必须先补 1 字节
        assert lock_path.stat().st_size >= 1


def test_acquire_refreshes_mtime_so_recovery_cannot_steal_held_lock(lock_path):
    """持有期间刷新 mtime，避免自愈层把**仍在持有**的锁判陈旧删除。

    ``cycle_recovery`` 的判据是「mtime 超过 STALE_LOCK_SEC ⇒ 无持有者 ⇒ 可删」。
    本锁只在「判活 + 拉起」窗口内持有且从不写文件；若不刷新 mtime，仍被持有的
    锁在 15 分钟后会被判陈旧删除，POSIX 上 unlink 后新启动器可重建同名文件再次
    加锁 ⇒ 双拉周期（并发写 workflow_state/归档）。
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_bytes(b" ")
    old = time.time() - 3600.0
    os.utime(lock_path, (old, old))

    with pu.cycle_launch_lock(timeout=2.0):
        age = time.time() - lock_path.stat().st_mtime
        assert age < 5, "持有期间必须刷新锁文件 mtime（否则自愈层会误删活锁）"

    # 释放后内容契约不变（不得因刷新 mtime 截断既有字节）
    assert lock_path.read_bytes() == b" "


def test_second_entry_in_same_process_is_busy(lock_path):
    with pu.cycle_launch_lock(timeout=2.0):
        with pytest.raises(pu.CycleLaunchLockBusy):
            with pu.cycle_launch_lock(timeout=0.2):
                pass


def test_release_allows_reacquire(lock_path):
    with pu.cycle_launch_lock(timeout=2.0):
        pass
    assert pu._IN_PROCESS_LOCK.locked() is False

    with pu.cycle_launch_lock(timeout=2.0):
        pass


def test_exception_inside_context_still_releases(lock_path):
    with pytest.raises(RuntimeError):
        with pu.cycle_launch_lock(timeout=2.0):
            raise RuntimeError("cycle body failed")

    # 释放失败会让后续周期被判 Busy 而静默不启动
    with pu.cycle_launch_lock(timeout=2.0):
        pass


def test_existing_lock_file_content_is_preserved(lock_path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_bytes(b"existing-marker")

    with pu.cycle_launch_lock(timeout=2.0):
        pass

    # 以 a+b 打开：不得因获取锁而清空既有字节
    assert lock_path.read_bytes() == b"existing-marker"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX flock 跨进程语义")
def test_other_process_holding_lock_makes_us_busy(lock_path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    holder = (
        "import fcntl, sys, time\n"
        "f = open(sys.argv[1], 'a+b')\n"
        "f.write(b' ')\n"
        "f.flush()\n"
        "fcntl.flock(f.fileno(), fcntl.LOCK_EX)\n"
        "print('locked', flush=True)\n"
        "time.sleep(8)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", holder, str(lock_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout.readline().strip() == "locked"

        with pytest.raises(pu.CycleLaunchLockBusy):
            with pu.cycle_launch_lock(timeout=0.3):
                pass
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_windows_branch_locks_and_unlocks_one_byte(lock_path, monkeypatch):
    """模拟 msvcrt：锁定/解锁都必须是「第 0 字节起 1 字节」，否则 Windows 丢锁。"""
    calls: list[tuple[int, int]] = []

    class _FakeMsvcrt:
        LK_NBLCK = 2
        LK_UNLCK = 0

        @staticmethod
        def locking(fd, mode, nbytes):
            calls.append((mode, nbytes))

    monkeypatch.setattr(pu, "_msvcrt", _FakeMsvcrt())

    with pu.cycle_launch_lock(timeout=2.0):
        assert calls == [(2, 1)]

    assert calls == [(2, 1), (0, 1)]


def test_unlock_failure_is_logged_not_raised(lock_path, monkeypatch, caplog):
    """解锁失败必须留痕且不向外抛：吞掉会表现为后续周期静默 Busy。"""

    def _boom(fd):
        raise OSError("unlock failed")

    monkeypatch.setattr(pu, "_unlock_fd", _boom)

    with caplog.at_level(logging.ERROR):
        with pu.cycle_launch_lock(timeout=2.0):
            pass

    assert "锁释放失败" in caplog.text
    assert pu._IN_PROCESS_LOCK.locked() is False


