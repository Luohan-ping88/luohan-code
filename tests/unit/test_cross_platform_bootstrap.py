"""跨平台启动回归锁：monitor 主链在 POSIX（CI/Linux 云端）必须可导入、锁语义不变。

背景（本次修复）：
  * ``monitor/pl5_proc_utils.py`` 原为模块级 ``import msvcrt``，位于主链
    （``src/core/data/collector.py`` → 本模块），Linux 上 pytest 采集即 ImportError；
  * ``monitor/{pl5_guard,cycle_sentinel}.py`` 原在模块级取 ``subprocess.CREATE_NO_WINDOW``，
    POSIX 无该常量，同样导入即崩；
  * ``scripts/utility/auto_backup.py`` 原在 import 期 ``logging.basicConfig(FileHandler)``，
    任何导入方（含 pytest 采集）都会凭空创建 logs/backup.log，触发 O-8 生产零写入 HARD。

本文件只验证上述三点的回归面，全部使用 tmp_path 重定向，不触碰生产 logs/。
"""

import subprocess
import sys
from pathlib import Path

import pytest

import monitor.pl5_proc_utils as pu

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def tmp_lock(monkeypatch, tmp_path):
    """把跨进程锁文件重定向到 tmp_path，避免写生产 logs/cycle_launch.lock。"""
    lock_path = tmp_path / "cycle_launch.lock"
    monkeypatch.setattr(pu, "_CYCLE_LAUNCH_LOCK_PATH", lock_path)
    return lock_path


def test_lock_backend_matches_platform():
    """Windows 走 msvcrt，POSIX 走 fcntl；两者不得同时缺失。"""
    if sys.platform == "win32":
        assert pu._msvcrt is not None
    else:
        assert pu._msvcrt is None
        assert pu._fcntl is not None


def test_lock_acquire_release_reacquire(tmp_lock):
    with pu.cycle_launch_lock(timeout=1):
        assert tmp_lock.exists()
    with pu.cycle_launch_lock(timeout=1):
        pass  # 释放后可再次获取


def test_lock_reentrant_in_same_process_is_busy(tmp_lock):
    """与 Windows msvcrt 语义对齐：本进程内二次进入必须 Busy（POSIX flock 本身可重入）。"""
    with pu.cycle_launch_lock(timeout=1):
        with pytest.raises(pu.CycleLaunchLockBusy):
            with pu.cycle_launch_lock(timeout=0.2):
                pass


def test_lock_released_on_exception(tmp_lock):
    with pytest.raises(RuntimeError):
        with pu.cycle_launch_lock(timeout=1):
            raise RuntimeError("boom")
    with pu.cycle_launch_lock(timeout=1):
        pass


def test_lock_blocks_other_process(tmp_lock):
    """另一个真实子进程持锁时，本进程应判 Busy（跨进程互斥未退化为进程内锁）。"""
    code = (
        "import sys, time\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "import monitor.pl5_proc_utils as pu\n"
        f"pu._CYCLE_LAUNCH_LOCK_PATH = __import__('pathlib').Path({str(tmp_lock)!r})\n"
        "with pu.cycle_launch_lock(timeout=5):\n"
        "    print('held', flush=True)\n"
        "    time.sleep(5)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "held"
        with pytest.raises(pu.CycleLaunchLockBusy):
            with pu.cycle_launch_lock(timeout=0.3):
                pass
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_auto_backup_import_creates_no_log_file(tmp_path):
    """import 期不得创建 logs/backup.log（O-8：任何导入方都不应写生产文件）。"""
    code = (
        f"import sys; sys.path.insert(0, {str(ROOT)!r})\n"
        "import scripts.utility.auto_backup as m\n"
        "print('configured', m._log_configured)\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-500:]
    assert "configured False" in out.stdout
    assert not (tmp_path / "logs" / "backup.log").exists()
