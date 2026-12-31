"""运行锁降级/校验分支回归锁（2026-12-31）。

``FilePidLockBackend`` 是日循环「只允许一个调度实例运行」的最后防线。它此前只被
覆盖了「同 pid 重入 / 他进程存活拒绝」两条主路；一旦锁文件损坏或 pid 探测异常，
错误处理决定两种严重生产风险：

* 判定过松 ⇒ 两个调度实例并发跑主链（重复写归档/重复发邮件）；
* 判定过紧 ⇒ 陈旧锁永远不释放，日循环此后一次都跑不起来。

本锁固定这些**降级分支**的真实语义（读损坏 / 时间戳非法 / 陈旧锁抢占 /
释放守卫 / 写失败清理临时文件）。全部用假时钟 + 临时目录 + 注入存活探测，
不起进程、不碰生产锁文件。

⚠️ 刻意不测 ``acquire``/``release`` 里「不可解析且较新」的分支：不可解析内容
读不出 ``started_at``，``_age_hours`` 必为 ``inf``，该分支在实现上不可达，测了
只会锁住死代码。
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.app import pipeline_parts as pp
from src.app.pipeline_parts import FilePidLockBackend

TZ = timezone(timedelta(hours=8))


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 31, 1, 0, 0, tzinfo=TZ)

    def __call__(self):
        return self.now


class _Recorder:
    def __init__(self) -> None:
        self.records: list[str] = []

    def warning(self, msg, *args, **kwargs):
        self.records.append(msg % args if args else msg)

    def info(self, msg, *args, **kwargs):
        self.records.append(msg % args if args else msg)

    def has(self, needle: str) -> bool:
        return any(needle in r for r in self.records)


def _backend(tmp_path, *, pid=4242, alive=None, log=None, stale_hours=12.0):
    return FilePidLockBackend(
        tmp_path,
        clock=_Clock(),
        pid=pid,
        alive=alive or (lambda _p: False),
        stale_hours=stale_hours,
        log=log or _Recorder(),
    )


# ── pid 存活探测 ────────────────────────────────────────────────────
@pytest.mark.unit
def test_default_pid_alive_alive_and_dead(monkeypatch):
    monkeypatch.setattr(os, "kill", lambda _pid, _sig: None)
    assert pp._default_pid_alive(1234) is True

    def _gone(_pid, _sig):
        raise ProcessLookupError

    monkeypatch.setattr(os, "kill", _gone)
    assert pp._default_pid_alive(1234) is False, "OSError ⇒ 判定进程已死（可抢占）"


@pytest.mark.unit
def test_default_pid_alive_invalid_pid_is_conservatively_alive(monkeypatch):
    """pid 越界/非法触发 ValueError/OverflowError：无法判定 ⇒ 保守判活，避免误抢占。"""
    log = _Recorder()
    monkeypatch.setattr(pp, "logger", log)
    monkeypatch.setattr(os, "kill", lambda _pid, _sig: (_ for _ in ()).throw(OverflowError("pid 越界")))

    assert pp._default_pid_alive(10**12) is True
    assert log.has("保守判活")


# ── 读损坏 / 时间戳非法 ─────────────────────────────────────────────
@pytest.mark.unit
def test_read_unparsable_marks_and_warns(tmp_path):
    log = _Recorder()
    (tmp_path / ".scheduler_run_lock").write_text("{not json", encoding="utf-8")
    backend = _backend(tmp_path, log=log)

    assert backend.read() == {"__unparsable__": True}
    assert log.has("不可解析")


@pytest.mark.unit
@pytest.mark.parametrize("payload", [{}, {"pid": 1}, {"pid": 1, "started_at": "not-a-date"}])
def test_age_hours_returns_inf_when_timestamp_missing_or_invalid(tmp_path, payload):
    (tmp_path / ".scheduler_run_lock").write_text(json.dumps(payload), encoding="utf-8")
    assert _backend(tmp_path)._age_hours() == float("inf")


# ── 陈旧锁抢占 ──────────────────────────────────────────────────────
@pytest.mark.unit
def test_acquire_takes_over_aged_unparsable_lock(tmp_path):
    """不可解析的锁无 started_at ⇒ 视为已老化 ⇒ 抢占并重写为当前 pid（不永久卡死）。"""
    (tmp_path / ".scheduler_run_lock").write_text("garbage", encoding="utf-8")
    backend = _backend(tmp_path)

    assert backend.acquire() is True
    written = json.loads((tmp_path / ".scheduler_run_lock").read_text(encoding="utf-8"))
    assert written["pid"] == 4242


@pytest.mark.unit
def test_acquire_takes_over_dead_pid_lock(tmp_path):
    """持有者 pid 已死（陈旧锁）⇒ 抢占重写，不让死进程永久占锁。"""
    clock = _Clock()
    (tmp_path / ".scheduler_run_lock").write_text(
        json.dumps({"pid": 7777, "started_at": clock().isoformat()}), encoding="utf-8"
    )
    backend = _backend(tmp_path, alive=lambda _p: False)

    assert backend.acquire() is True
    written = json.loads((tmp_path / ".scheduler_run_lock").read_text(encoding="utf-8"))
    assert written["pid"] == 4242


# ── 释放守卫 ────────────────────────────────────────────────────────
@pytest.mark.unit
def test_release_noop_when_lock_absent(tmp_path):
    _backend(tmp_path).release()  # 不抛异常即可
    assert not (tmp_path / ".scheduler_run_lock").exists()


@pytest.mark.unit
def test_release_keeps_foreign_pid_lock(tmp_path):
    """释放时若锁归属他进程 ⇒ 绝不删除（避免误删活实例的锁）。"""
    (tmp_path / ".scheduler_run_lock").write_text(
        json.dumps({"pid": 9999, "started_at": _Clock()().isoformat()}), encoding="utf-8"
    )
    _backend(tmp_path).release()
    assert (tmp_path / ".scheduler_run_lock").exists()


@pytest.mark.unit
def test_release_deletes_own_lock(tmp_path):
    backend = _backend(tmp_path)
    backend.write()
    backend.release()
    assert not (tmp_path / ".scheduler_run_lock").exists()


@pytest.mark.unit
def test_release_swallows_unlink_failure(tmp_path, monkeypatch):
    """删除锁失败不得打断周期收口：仅告警，不抛出。"""
    backend = _backend(tmp_path)
    backend.write()
    log = _Recorder()
    backend.log = log
    monkeypatch.setattr(
        Path, "unlink", lambda self, *a, **k: (_ for _ in ()).throw(OSError("busy"))
    )
    backend.release()  # 不应抛
    assert log.has("释放运行锁失败")


# ── 写失败清理临时文件 ──────────────────────────────────────────────
@pytest.mark.unit
def test_write_cleans_temp_file_when_replace_fails(tmp_path, monkeypatch):
    backend = _backend(tmp_path)
    captured: dict[str, str] = {}
    real_mkstemp = tempfile.mkstemp

    def _mkstemp(*a, **k):
        fd, path = real_mkstemp(*a, **k)
        captured["tmp"] = path
        return fd, path

    monkeypatch.setattr(tempfile, "mkstemp", _mkstemp)
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("replace boom")))

    with pytest.raises(OSError):
        backend.write()

    assert captured["tmp"] and not Path(captured["tmp"]).exists(), "写失败必须清理临时文件"
