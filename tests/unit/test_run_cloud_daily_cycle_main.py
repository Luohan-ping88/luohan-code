"""scripts/run_cloud_daily_cycle.py 主流程与台账契约测试（2026-12-06）。

该脚本由计划任务调用，是云端日循环唯一自动入口（7779b7c 新增）。
此前只覆盖 ``_lingering_children``，``main()`` 的退出码与每轮 start/finish
台账完全没有回归保护。这里锁定对外契约：
- 退出码 0/1/2 = 成功 / 任务失败 / 启动或未捕获异常；
- 每轮必写 start + finish 两条 JSONL，finish 携带状态快照、错误与残留子进程留痕；
- 状态文件缺失或损坏时降级为空快照（判失败），不得静默当成功。
"""

import importlib.util
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "run_cloud_daily_cycle", ROOT / "scripts" / "run_cloud_daily_cycle.py"
)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


STATUS = {
    "last_run": "2026-12-06T00:00:00+08:00",
    "last_successful_run": "2026-12-05T00:00:00+08:00",
    "last_run_success": True,
    "last_run_success_count": 7,
    "last_run_total": 8,
    "last_failed_tasks": ["task_a"],
    "last_timeout_tasks": ["task_b"],
    "unrelated": "ignored",
}

_LINGERING = {"available": True, "count": 0, "processes": []}


def _setup(monkeypatch, tmp_path, status=None):
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "HISTORY_PATH", tmp_path / "logs" / "history.jsonl")
    monkeypatch.setattr(mod, "STATUS_PATH", tmp_path / "logs" / "status.json")
    if status is not None:
        mod.STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
        mod.STATUS_PATH.write_text(json.dumps(status), encoding="utf-8")
    monkeypatch.setattr(mod, "_lingering_children", lambda: dict(_LINGERING))
    monkeypatch.chdir(tmp_path)


def _install_scheduler(monkeypatch, raises=None, returns=True):
    fake = types.ModuleType("src.app.auto_scheduler_v8")

    class AutoSchedulerV8:
        def run_full_pipeline(self):
            if raises is not None:
                raise raises
            return returns

    fake.AutoSchedulerV8 = AutoSchedulerV8
    monkeypatch.setitem(sys.modules, "src.app.auto_scheduler_v8", fake)


def _history():
    lines = mod.HISTORY_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def _status_snapshot(status):
    return {
        "last_run": status.get("last_run"),
        "last_successful_run": status.get("last_successful_run"),
        "last_run_success": status.get("last_run_success"),
        "success_count": status.get("last_run_success_count"),
        "total": status.get("last_run_total"),
        "failed_tasks": status.get("last_failed_tasks", []),
        "timeout_tasks": status.get("last_timeout_tasks", []),
    }


def test_success_exit_zero_and_ledger_records(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, status=STATUS)
    _install_scheduler(monkeypatch)

    code = mod.main()

    assert code == 0
    records = _history()
    assert [r["event"] for r in records] == ["start", "finish"]

    start = records[0]
    assert start["entry"] == "scripts/run_cloud_daily_cycle.py"
    assert start["cwd"] == str(tmp_path)
    assert isinstance(start["pid"], int)

    finish = records[1]
    assert finish["exit_code"] == 0
    assert finish["error"] is None
    assert finish["started_at"] == start["started_at"]
    assert finish["status"] == _status_snapshot(STATUS)
    assert finish["lingering_children"] == _LINGERING
    assert finish["duration_sec"] >= 0


def test_task_failure_exit_one(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, status={**STATUS, "last_run_success": False})
    _install_scheduler(monkeypatch)

    code = mod.main()

    assert code == 1
    finish = _history()[1]
    assert finish["exit_code"] == 1
    assert finish["status"]["last_run_success"] is False


def test_stale_success_status_with_false_return_exits_one(monkeypatch, tmp_path):
    """重叠执行：run_full_pipeline 提前返回 False 且不更新状态文件。

    此时状态文件仍是上一轮的 ``last_run_success=True``，若只看快照会假绿；
    退出码必须同时要求本轮返回值为 True。
    """
    _setup(monkeypatch, tmp_path, status=STATUS)
    _install_scheduler(monkeypatch, returns=False)

    code = mod.main()

    assert code == 1
    finish = _history()[1]
    assert finish["exit_code"] == 1
    assert finish["pipeline_return"] is False
    assert finish["status"]["last_run_success"] is True


def test_missing_status_file_degrades_to_failure(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, status=None)
    _install_scheduler(monkeypatch)

    code = mod.main()

    assert code == 1
    finish = _history()[1]
    assert finish["status"] == _status_snapshot({})
    assert finish["status"]["last_run_success"] is None


def test_uncaught_exception_exit_two(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, status=None)
    _install_scheduler(monkeypatch, raises=RuntimeError("boom"))

    code = mod.main()

    assert code == 2
    finish = _history()[1]
    assert finish["exit_code"] == 2
    assert finish["error"] == "RuntimeError: boom"
    # 异常分支也必须留下状态快照（缺失时为空映射），不得丢字段
    assert finish["status"] == _status_snapshot({})


def test_read_json_corrupt_and_missing_return_empty(tmp_path):
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    assert mod._read_json(corrupt) == {}
    assert mod._read_json(tmp_path / "absent.json") == {}


def test_status_snapshot_maps_only_known_fields(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, status=STATUS)
    assert mod._status_snapshot() == _status_snapshot(STATUS)
    assert "unrelated" not in mod._status_snapshot()


def test_append_creates_parent_and_preserves_unicode(monkeypatch, tmp_path):
    history = tmp_path / "nested" / "history.jsonl"
    monkeypatch.setattr(mod, "HISTORY_PATH", history)

    mod._append({"event": "start", "note": "中文留痕"})
    mod._append({"event": "finish", "exit_code": 0})

    assert history.parent.is_dir()
    lines = history.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [
        {"event": "start", "note": "中文留痕"},
        {"event": "finish", "exit_code": 0},
    ]
