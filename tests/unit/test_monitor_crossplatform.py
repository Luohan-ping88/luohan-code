"""跨平台可运行性回归（2026-12-19 云端 P0）。

背景：云端（Linux）副本实测主链 data_fetch 直接失败——
``No module named 'msvcrt'``，DEP-GATE 把 29 步主链全部 BLOCKED。根因有两处
「Windows-only 依赖在模块级无条件求值」：

1. ``monitor/pl5_proc_utils.py`` 顶层 ``import msvcrt``（被
   ``src/core/data/collector.py`` 导入，属主链依赖）；
2. ``monitor/pl5_guard.py`` / ``monitor/cycle_sentinel.py`` 顶层
   ``subprocess.CREATE_NEW_PROCESS_GROUP | ...``（POSIX 无该常量）。

本文件用**子进程导入**验证（避免 guard/sentinel 的模块级副作用污染测试进程），
并验证跨平台字节锁仍然互斥。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _import_ok(module: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


@pytest.mark.skipif(os.name == "nt", reason="Windows 上 msvcrt 本就存在，本用例针对 POSIX")
class TestPosixImport:
    def test_proc_utils_imports_without_msvcrt(self):
        """主链依赖：缺 msvcrt 也必须能导入（data_fetch 的导入点）。"""
        proc = _import_ok("monitor.pl5_proc_utils")
        assert proc.returncode == 0, proc.stderr

    def test_guard_imports_on_posix(self):
        proc = _import_ok("monitor.pl5_guard")
        assert proc.returncode == 0, proc.stderr

    def test_sentinel_imports_on_posix(self):
        proc = _import_ok("monitor.cycle_sentinel")
        assert proc.returncode == 0, proc.stderr

    def test_detach_flags_degrade_to_zero(self):
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import monitor.pl5_guard as g, monitor.cycle_sentinel as c;"
                "print(int(g._DETACH_FLAGS), int(c._DETACH_FLAGS))",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip().splitlines()[-1] == "0 0"


class TestLaunchLockPortability:
    def test_mutual_exclusion_and_reentry(self):
        """同一路径第二次获取必须 Busy；释放后可重入（fcntl/flock 与 msvcrt 同语义）。"""
        from monitor.pl5_proc_utils import CycleLaunchLockBusy, cycle_launch_lock

        with cycle_launch_lock(timeout=2.0):
            with pytest.raises(CycleLaunchLockBusy):
                with cycle_launch_lock(timeout=0.3):
                    pass
        with cycle_launch_lock(timeout=2.0):
            pass  # 释放后可再次获取

    def test_lock_file_not_left_empty(self):
        """锁文件必须至少 1 字节：Windows msvcrt.locking 要求锁定区域存在。"""
        from monitor.pl5_proc_utils import _CYCLE_LAUNCH_LOCK_PATH, cycle_launch_lock

        with cycle_launch_lock(timeout=2.0):
            pass
        assert _CYCLE_LAUNCH_LOCK_PATH.exists()
        assert _CYCLE_LAUNCH_LOCK_PATH.stat().st_size >= 1
