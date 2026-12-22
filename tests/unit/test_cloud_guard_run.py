"""guard_run 集成单测：真实子进程 + 临时仓库，验证幂等、补跑、锁与失败传播。

用桩入口 ``scripts/run_cloud_daily_cycle.py`` 追加 start/finish 到历史文件，
避免跑真实的 4 小时日循环，同时保留"子进程 + 文件 + 锁"的真实路径。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone

from scripts.cloud import guard_run

TZ = timezone(timedelta(hours=8))

STUB = '''
import json, os, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

p = Path("logs/cloud_daily_cycle_history.jsonl")
p.parent.mkdir(parents=True, exist_ok=True)
tz = timezone(timedelta(hours=8))
now = datetime.now(tz)
code = int(os.environ.get("PL5_STUB_EXIT", "0"))
with p.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"event": "start", "started_at": now.isoformat(), "pid": os.getpid()}) + "\\n")
    f.write(json.dumps({"event": "finish", "finished_at": now.isoformat(), "exit_code": code, "duration_sec": 1.0}) + "\\n")
sys.exit(code)
'''


def _make_repo(tmp_path):
    entry = tmp_path / "scripts" / "run_cloud_daily_cycle.py"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(STUB, encoding="utf-8")
    (tmp_path / "logs").mkdir(exist_ok=True)
    return tmp_path


def _run_args(root, **extra) -> list[str]:
    """固定「已到点」的判定参数，消除测试的挂钟时间依赖。

    背景（2026-12-22 实测）：``policy.DEFAULT_SCHEDULE_HOUR=1`` + grace 30 ⇒ 本地时间
    00:00–01:30 之间 ``decide()`` 恒返回 ``before_schedule``，于是这 6 个用例在该时间窗
    内**必然红灯**（CI 跑在 UTC，换算 +08 后正好覆盖 16:00–17:30 UTC）。
    这里把计划小时钉在「当前小时」并把余量设 0，deadline = 今天 hh:00:00 ≤ now，
    使「是否到点」与真实时钟无关。
    """
    now_local = datetime.now(TZ)
    args = [
        "--repo", str(root),
        "--now", now_local.isoformat(),
        "--schedule-hour", str(now_local.hour),
        "--grace-minutes", "0",
    ]
    for k, v in extra.items():
        flag = f"--{k.replace('_', '-')}"
        if v is True or v == "":
            args.append(flag)          # store_true 型开关
        else:
            args.extend([flag, str(v)])
    return args


def _history(tmp_path) -> list[dict]:
    path = tmp_path / "logs" / "cloud_daily_cycle_history.jsonl"
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _write_history(tmp_path, records: list[dict]) -> None:
    path = tmp_path / "logs" / "cloud_daily_cycle_history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
    )


def test_first_run_executes(tmp_path, capsys):
    root = _make_repo(tmp_path)
    rc = guard_run.main(_run_args(root))
    assert rc == 0
    assert [r["event"] for r in _history(root)] == ["start", "finish"]


def test_runs_inside_former_before_schedule_window(tmp_path):
    """回归 2026-12-22：本地 00:10（< 默认 deadline 01:30）时也必须执行。

    这是原 6 个用例在 00:00–01:30（+08）窗口内必红的根因：``DEFAULT_SCHEDULE_HOUR=1``
    + ``DEFAULT_GRACE_MINUTES=30`` 让 ``decide()`` 恒答 ``before_schedule``。
    固定 ``--now`` 与 ``--schedule-hour`` 后，判定与真实时钟无关。
    """
    root = _make_repo(tmp_path)
    now_local = datetime.now(TZ).replace(hour=0, minute=10, second=0, microsecond=0)
    args = [
        "--repo", str(root),
        "--now", now_local.isoformat(),
        "--schedule-hour", "0",
        "--grace-minutes", "0",
    ]
    assert guard_run.main(args) == 0
    assert [r["event"] for r in _history(root)] == ["start", "finish"]


def test_second_run_same_day_skips(tmp_path, capsys):
    root = _make_repo(tmp_path)
    assert guard_run.main(_run_args(root)) == 0
    assert guard_run.main(_run_args(root)) == 0
    assert len(_history(root)) == 2  # 没有第二轮

    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["decision"]["run"] is False
    assert out["decision"]["reason"] == "already_started_today"


def test_force_reruns_even_if_started(tmp_path):
    root = _make_repo(tmp_path)
    guard_run.main(_run_args(root))
    assert guard_run.main(_run_args(root, force="")) == 0
    assert len(_history(root)) == 4


def test_cycle_failure_propagates(tmp_path, monkeypatch):
    root = _make_repo(tmp_path)
    monkeypatch.setenv("PL5_STUB_EXIT", "9")
    assert guard_run.main(_run_args(root)) == 1


def test_dry_run_does_not_execute(tmp_path, capsys):
    root = _make_repo(tmp_path)
    assert guard_run.main(_run_args(root, dry_run="")) == 0
    assert _history(root) == []
    out = json.loads(capsys.readouterr().out.strip())
    assert out["decision"]["run"] is True


def test_missed_today_catches_up(tmp_path):
    root = _make_repo(tmp_path)
    yesterday = datetime.now(TZ) - timedelta(days=1)
    _write_history(
        root,
        [
            {"event": "start", "started_at": yesterday.isoformat()},
            {
                "event": "finish",
                "finished_at": (yesterday + timedelta(hours=4)).isoformat(),
                "exit_code": 0,
            },
        ],
    )
    assert guard_run.main(_run_args(root)) == 0
    assert len(_history(root)) == 4  # 补跑追加了一轮


def test_lock_prevents_second_instance(tmp_path):
    lock_path = tmp_path / "logs" / ".pl5_cycle.lock"
    first = guard_run.acquire_lock(lock_path)
    try:
        assert first is not None
        assert guard_run.acquire_lock(lock_path) is None
    finally:
        first.close()


def test_main_skips_when_lock_held(tmp_path, capsys):
    root = _make_repo(tmp_path)
    holder = guard_run.acquire_lock(root / "logs" / ".pl5_cycle.lock")
    try:
        assert guard_run.main(_run_args(root)) == 0
    finally:
        holder.close()
    assert _history(root) == []
    out = json.loads(capsys.readouterr().out.strip())
    assert out["reason"] == "another_instance_running"


def test_missing_entry_returns_env_error(tmp_path):
    (tmp_path / "logs").mkdir(exist_ok=True)
    assert guard_run.main(["--repo", str(tmp_path)]) == 2


def test_bad_now_returns_env_error(tmp_path):
    root = _make_repo(tmp_path)
    assert guard_run.main(["--repo", str(root), "--now", "not-a-time"]) == 2
    assert _history(root) == []


class _FakeMsvcrt:
    """模拟 Windows msvcrt：锁定区域必须已存在，否则抛 OSError。"""

    LK_NBLCK = 2

    def __init__(self):
        self.size_at_lock = None

    def locking(self, fd, mode, nbytes):
        self.size_at_lock = os.fstat(fd).st_size
        if self.size_at_lock < nbytes:
            raise OSError("permission denied")


def test_acquire_lock_nt_writes_byte_before_locking(tmp_path, monkeypatch):
    """回归 a1d610b：空锁文件在 Windows 上必须先写 1 字节，否则永远拿不到锁。

    该修复只在 os.name == "nt" 分支生效，CI/Linux 上跑不到；这里注入 msvcrt 桩，
    复现"空文件 → locking 抛 OSError"的真实条件，防止回归后云主机静默跳过执行。
    """
    fake = _FakeMsvcrt()
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(guard_run.os, "name", "nt")

    fh = guard_run.acquire_lock(tmp_path / "logs" / ".pl5_cycle.lock")
    try:
        assert fh is not None
        assert fake.size_at_lock == 1
    finally:
        fh.close()


def test_acquire_lock_nt_returns_none_when_locking_refused(tmp_path, monkeypatch):
    class _Refusing:
        LK_NBLCK = 2

        def locking(self, fd, mode, nbytes):
            raise OSError("already locked")

    monkeypatch.setitem(sys.modules, "msvcrt", _Refusing())
    monkeypatch.setattr(guard_run.os, "name", "nt")

    assert guard_run.acquire_lock(tmp_path / "logs" / ".pl5_cycle.lock") is None


def test_acquire_lock_returns_none_when_parent_is_unusable(tmp_path):
    """logs 路径被普通文件占用时，锁获取必须降级为 None 而非抛异常中断入口。"""
    blocker = tmp_path / "logs"
    blocker.write_text("not a directory", encoding="utf-8")

    assert guard_run.acquire_lock(blocker / ".pl5_cycle.lock") is None
