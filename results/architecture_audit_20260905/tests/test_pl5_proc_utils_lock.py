# -*- coding: utf-8 -*-
"""F-8 跨进程启动互斥锁功能测试（cycle_launch_lock）。

被测对象：monitor/pl5_proc_utils.cycle_launch_lock —— guard 与 sentinel
防 TOCTOU 双拉的 msvcrt 字节锁（logs/cycle_launch.lock）。

关键性质（Windows msvcrt）：
1. 获取/释放正常，重入获取（先释放后）可行；
2. 已被持有时，第二获取者在 timeout 后抛 CycleLaunchLockBusy（互斥）；
3. 锁文件残留（上次进程退出后 OS 已自动释放字节锁）不影响再次获取。

全部用例 monkeypatch _CYCLE_LAUNCH_LOCK_PATH 到 tmp_path，绝不触碰
生产 logs/cycle_launch.lock（避免与运行中 guard/sentinel 互锁）。
"""

import threading

import pytest

from monitor import pl5_proc_utils as ppu


def test_lock_acquire_and_release(tmp_path, monkeypatch):
    lock = tmp_path / "cycle_launch.lock"
    monkeypatch.setattr(ppu, "_CYCLE_LAUNCH_LOCK_PATH", lock)
    with ppu.cycle_launch_lock(timeout=2.0):
        pass  # 持有期内无异常即获取成功
    # 释放后应可再次获取（重入等价场景）
    with ppu.cycle_launch_lock(timeout=2.0):
        pass


def test_lock_mutual_exclusion(tmp_path, monkeypatch):
    """线程 A 持锁期间，线程 B 获取必须超时抛 CycleLaunchLockBusy。"""
    lock = tmp_path / "cycle_launch.lock"
    monkeypatch.setattr(ppu, "_CYCLE_LAUNCH_LOCK_PATH", lock)

    held = threading.Event()
    release = threading.Event()

    def holder():
        with ppu.cycle_launch_lock(timeout=2.0):
            held.set()
            release.wait(10.0)

    th = threading.Thread(target=holder, daemon=True)
    th.start()
    try:
        assert held.wait(5.0), "holder 未能在 5s 内获取锁"
        with pytest.raises(ppu.CycleLaunchLockBusy):
            with ppu.cycle_launch_lock(timeout=0.4):
                pass  # 不应到达这里
    finally:
        release.set()
        th.join(10.0)
    assert not th.is_alive(), "holder 线程未正常退出"

    # 持有者释放后，锁应可再次获取
    with ppu.cycle_launch_lock(timeout=2.0):
        pass


def test_lock_stale_file_does_not_block(tmp_path, monkeypatch):
    """上次进程留下的锁文件（内容残留）不阻塞获取 —— 字节锁随进程退出释放。"""
    lock = tmp_path / "cycle_launch.lock"
    lock.write_bytes(b"stale-bytes-from-dead-process")
    monkeypatch.setattr(ppu, "_CYCLE_LAUNCH_LOCK_PATH", lock)
    with ppu.cycle_launch_lock(timeout=2.0):
        pass
    # 锁文件本身不删除（设计如此：OS 字节锁无陈旧文件风险）
    assert lock.exists()
