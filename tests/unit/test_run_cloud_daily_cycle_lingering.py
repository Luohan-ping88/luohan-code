"""scripts/run_cloud_daily_cycle.py 收尾留痕逻辑的单元测试。

只覆盖 _lingering_children()：该函数把结果写入每日 finish 记录，
属于可观测契约，需要锁定其降级行为。通过注入假 psutil 避免依赖真实进程。
"""

import importlib.util
import sys
import types
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "run_cloud_daily_cycle", ROOT / "scripts" / "run_cloud_daily_cycle.py"
)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


# 2023-11-14 00:00:00 UTC；Windows 上 fromtimestamp(0.0) 会抛 OSError，
# 生产中 create_time 永远是真实进程启动时间（正数），故用有效时间戳。
_VALID_TS = 1_700_000_000.0


class _FakeProc:
    def __init__(self, pid, cmdline, status="running", create_time=_VALID_TS,
                 cpu=(0.0, 0.0), rss=1024 * 1024, fail=False):
        self.pid = pid
        self._cmdline = cmdline
        self._status = status
        self._create_time = create_time
        self._cpu = cpu
        self._rss = rss
        self._fail = fail

    @contextmanager
    def oneshot(self):
        if self._fail:
            raise RuntimeError("access denied")
        yield self

    def cmdline(self):
        return self._cmdline

    def status(self):
        return self._status

    def create_time(self):
        return self._create_time

    def cpu_times(self):
        return self._cpu

    def memory_info(self):
        return types.SimpleNamespace(rss=self._rss)


def _install_psutil(children, process_fail=False):
    fake = types.ModuleType("psutil")

    def _Process(_pid):
        if process_fail:
            raise RuntimeError("no such process")

        class _P:
            def children(self, recursive=True):
                return children

        return _P()

    fake.Process = _Process
    sys.modules["psutil"] = fake


def _remove_psutil():
    sys.modules.pop("psutil", None)


def test_psutil_missing_returns_unavailable():
    sys.modules["psutil"] = None
    try:
        res = mod._lingering_children()
    finally:
        _remove_psutil()
    assert res["available"] is False
    assert "error" in res


def test_no_lingering_children():
    _install_psutil([])
    try:
        res = mod._lingering_children()
    finally:
        _remove_psutil()
    assert res == {"available": True, "count": 0, "processes": []}


def test_matching_child_recorded_others_excluded():
    match = _FakeProc(
        1234, ["python", "scripts/run_cloud_daily_cycle.py"],
        create_time=1_700_000_000.0, cpu=(1.2, 0.3), rss=2 * 1024 * 1024,
    )
    other = _FakeProc(5678, ["python", "unrelated_task.py"])
    _install_psutil([match, other])
    try:
        res = mod._lingering_children()
    finally:
        _remove_psutil()
    assert res["available"] is True
    assert res["count"] == 1
    proc = res["processes"][0]
    assert proc["pid"] == 1234
    assert proc["status"] == "running"
    assert proc["cpu_sec"] == 1.5
    assert proc["rss_mb"] == 2.0
    assert "started_at" in proc


def test_failing_child_is_skipped():
    bad = _FakeProc(1, ["python", "run_cloud_daily_cycle.py"], fail=True)
    good = _FakeProc(2, ["python", "run_cloud_daily_cycle.py"])
    _install_psutil([bad, good])
    try:
        res = mod._lingering_children()
    finally:
        _remove_psutil()
    assert res["count"] == 1
    assert res["processes"][0]["pid"] == 2


def test_process_lookup_failure_is_reported():
    _install_psutil([], process_fail=True)
    try:
        res = mod._lingering_children()
    finally:
        _remove_psutil()
    assert res["available"] is True
    assert "error" in res
