# -*- coding: utf-8 -*-
"""C-03 回归测试：pl5_guard 日志判活通道须覆盖 .log.gz 轮转。

背景（2026-09-06 修复）：
- 生产日志压缩为 daily_cycle_run_PROD_*.log.gz 后，裸 .log 不存在；
- 修复前 `_latest_prod_log_mtime` 的 glob 只匹配 *.log -> 恒返 0.0，
  判活退化为 CPU 单通道（CPU 采样亦失败时会误判挂死）；
- 修复后 glob 为 *.log*，.log 与 .log.gz 都计入，取 max mtime。

全部用例 monkeypatch LOGS / _proc_cpu_total / _pipeline_state 到临时态，
绝不触碰生产 logs/ 与真实进程状态。
"""

import os
import time

import pytest

from monitor import pl5_guard as guard


def _touch(path, mtime):
    path.write_bytes(b"x")
    os.utime(path, (mtime, mtime))


class TestLatestProdLogMtime:
    def test_gz_only_returns_max_mtime(self, tmp_path, monkeypatch):
        """C-03 核心回归：只有 .log.gz 时不得返回 0.0。"""
        t1 = time.time() - 100
        t2 = time.time() - 50
        _touch(tmp_path / "daily_cycle_run_PROD_20260904.log.gz", t1)
        _touch(tmp_path / "daily_cycle_run_PROD_20260905.log.gz", t2)
        monkeypatch.setattr(guard, "LOGS", tmp_path)
        assert guard._latest_prod_log_mtime() == pytest.approx(t2)

    def test_mixed_log_and_gz_takes_max(self, tmp_path, monkeypatch):
        """裸 .log（周期运行中）与 .gz 并存时取最新。"""
        t_gz = time.time() - 200
        t_log = time.time() - 10
        _touch(tmp_path / "daily_cycle_run_PROD_20260905.log.gz", t_gz)
        _touch(tmp_path / "daily_cycle_run_PROD_20260905.log", t_log)
        monkeypatch.setattr(guard, "LOGS", tmp_path)
        assert guard._latest_prod_log_mtime() == pytest.approx(t_log)

    def test_empty_dir_returns_zero(self, tmp_path, monkeypatch):
        monkeypatch.setattr(guard, "LOGS", tmp_path)
        assert guard._latest_prod_log_mtime() == 0.0

    def test_missing_dir_returns_zero(self, tmp_path, monkeypatch):
        monkeypatch.setattr(guard, "LOGS", tmp_path / "no_such_dir")
        assert guard._latest_prod_log_mtime() == 0.0


class TestPipelineProgressLogChannel:
    """_pipeline_progress 的日志通道：CPU 采样失效时日志前进应刷新 progress。

    场景即 C-03 故障模式：裸 .log 被压缩为 .log.gz 后，日志通道仍须有效。
    """

    def _setup(self, tmp_path, monkeypatch):
        monkeypatch.setattr(guard, "_pipeline_state", {})
        monkeypatch.setattr(guard, "_proc_cpu_total", lambda pid: None)  # CPU 通道失效
        monkeypatch.setattr(guard, "LOGS", tmp_path)

    def test_gz_advance_refreshes_progress(self, tmp_path, monkeypatch):
        """gz mtime 前进 -> progress_time 刷新（修复前此通道恒失效）。"""
        self._setup(tmp_path, monkeypatch)
        pid = 999999
        gz = tmp_path / "daily_cycle_run_PROD_20260905.log.gz"
        _touch(gz, time.time() - 3600)
        t0 = guard._pipeline_progress(pid)
        # 模拟压缩/写入使 mtime 前进
        _touch(gz, time.time())
        # Windows time.time() 粒度 ~15.6ms：隔开两次采样保证时间戳可区分
        time.sleep(0.05)
        t1 = guard._pipeline_progress(pid)
        assert t1 > t0

    def test_static_log_no_progress(self, tmp_path, monkeypatch):
        """日志静止 + CPU 失效 -> progress_time 不刷新（不误放挂死进程的对称验证）。"""
        self._setup(tmp_path, monkeypatch)
        pid = 999998
        gz = tmp_path / "daily_cycle_run_PROD_20260905.log.gz"
        _touch(gz, time.time() - 3600)
        t0 = guard._pipeline_progress(pid)
        t1 = guard._pipeline_progress(pid)  # 同一 mtime
        assert t1 == t0
