"""Task-04 失败自愈 / 错过恢复回归（SDD IN-04 / Gate 4）。

覆盖：
  - AutoSchedulerV8.execute_with_retry 重试→成功 / 重试耗尽→抛错 / ConfigError 立即返回 None
  - TaskRetryManager 退避与上限
  - TaskHistoryManager 记录截断与字段
  - missed 任务补执行恢复（mark_task_catchup_started 后不再作为候选）

构造实例一律用 __new__ 跳过重型 __init__，仅注入必要属性；历史文件落在 pytest tmp_path，绝不触碰生产状态。
"""

from datetime import datetime, time
from pathlib import Path

import pytest

from src.app.auto_scheduler_v8 import AutoSchedulerV8
from src.app.scheduler.task_retry_mgr import TaskHistoryManager, TaskRetryManager
from src.core.utils.errors import ConfigError
from src.core.workflow.orchestrator import (
    IntelligentWorkflowOrchestrator,
    TaskStatus,
)


def _bare_scheduler_for_retry(tmp_path):
    obj = AutoSchedulerV8.__new__(AutoSchedulerV8)
    obj.retry_manager = TaskRetryManager()
    obj.history_manager = TaskHistoryManager(Path(tmp_path) / "task_history.pkl")
    obj.send_alert = lambda *a, **k: None
    # 取消指数退避睡眠，加速测试（execute_with_retry 调用 retry_manager.get_delay）
    obj.retry_manager.get_delay = lambda task_name: 0
    return obj


class TestExecuteWithRetry:
    def test_success_returns_result_and_resets(self, tmp_path):
        s = _bare_scheduler_for_retry(tmp_path)
        s.retry_manager.retry_counts["t"] = 2  # 预置非零计数
        out = s.execute_with_retry(lambda: 42, "t")
        assert out == 42
        assert s.retry_manager.retry_counts["t"] == 0  # 成功后清零

    def test_retries_then_succeeds(self, tmp_path):
        s = _bare_scheduler_for_retry(tmp_path)
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("transient")
            return "ok"

        out = s.execute_with_retry(flaky, "t")
        assert out == "ok"
        assert calls["n"] == 3  # 2 次失败 + 1 次成功
        assert s.retry_manager.retry_counts["t"] == 0  # 成功清零

    def test_exhausts_retries_then_raises(self, tmp_path):
        s = _bare_scheduler_for_retry(tmp_path)
        alerts = []
        s.send_alert = lambda tn, msg, level="ERROR": alerts.append((tn, msg))

        def always_fail():
            raise RuntimeError("always")

        with pytest.raises(RuntimeError):
            s.execute_with_retry(always_fail, "t")
        # max_retries=3 → 4 次尝试（1 初始 + 3 重试）后抛错
        assert s.retry_manager.retry_counts["t"] == 3
        assert len(alerts) == 1
        recs = s.history_manager.get_task_history("t")
        assert recs and recs[0]["status"] == "FAILED"

    def test_config_error_returns_none_immediately(self, tmp_path):
        s = _bare_scheduler_for_retry(tmp_path)
        calls = {"n": 0}

        def boom_config():
            calls["n"] += 1
            raise ConfigError("bad cfg")

        out = s.execute_with_retry(boom_config, "t")
        assert out is None
        assert calls["n"] == 1  # 不重试
        assert s.retry_manager.retry_counts["t"] == 0  # ConfigError 分支清零


class TestRetryManager:
    def test_should_retry_within_limit(self):
        rm = TaskRetryManager()
        assert rm.should_retry("t") is True
        for _ in range(3):
            rm.increment_retry_count("t")
        assert rm.should_retry("t") is False

    def test_get_delay_exponential_backoff(self):
        rm = TaskRetryManager()
        assert rm.get_delay("t") == 1
        rm.increment_retry_count("t")
        assert rm.get_delay("t") == 2
        rm.increment_retry_count("t")
        assert rm.get_delay("t") == 4
        for _ in range(10):
            rm.increment_retry_count("t")
        assert rm.get_delay("t") == rm.retry_config["max_delay"]  # 上限 60

    def test_record_failure_stores_detail(self):
        rm = TaskRetryManager()
        rm.record_failure("t", ValueError("x"))
        assert rm.failed_tasks["t"]["error_type"] == "ValueError"


class TestHistoryManager:
    def test_add_record_truncates_to_max(self, tmp_path):
        hm = TaskHistoryManager(Path(tmp_path) / "h.pkl")
        now = datetime(2026, 9, 15, 12, 0)
        for i in range(hm.MAX_HISTORY_RECORDS + 50):
            hm.add_task_record(f"task{i}", "COMPLETED", now, now)
        assert len(hm.history) <= hm.MAX_HISTORY_RECORDS
        assert hm.history[-1]["task_name"].startswith("task")

    def test_add_record_fields(self, tmp_path):
        hm = TaskHistoryManager(Path(tmp_path) / "h2.pkl")
        s = datetime(2026, 9, 15, 12, 0)
        e = datetime(2026, 9, 15, 12, 5)
        hm.add_task_record("t1", "COMPLETED", s, e)
        rec = hm.history[0]
        assert rec["task_name"] == "t1"
        assert rec["status"] == "COMPLETED"
        assert rec["duration"] == 300.0


class TestMissedRecovery:
    def _orch(self):
        obj = IntelligentWorkflowOrchestrator.__new__(IntelligentWorkflowOrchestrator)
        obj.task_order = ["data_fetch", "evaluation", "send_report"]
        obj.task_dependencies = {
            "data_fetch": [],
            "evaluation": ["data_fetch"],
            "send_report": ["evaluation"],
        }
        obj._task_scheduled_times = {
            "data_fetch": time(22, 15),
            "evaluation": time(22, 30),
            "send_report": time(20, 15),
        }
        obj._state_lock = __import__("threading").RLock()
        obj.task_completion_callback = None
        obj.state = {
            "workflow_status": "idle",
            "tasks": {},
            "current_task": None,
            "start_time": None,
            "end_time": None,
            "last_scheduled_time": None,
            "missed_tasks": [],
        }
        for t in obj.task_order:
            obj.state["tasks"][t] = {
                "status": TaskStatus.PENDING.value,
                "start_time": None,
                "end_time": None,
                "result": None,
                "error": None,
                "retry_count": 0,
                "last_executed_time": None,
                "is_missed": False,
            }
        obj._save_state = lambda: None
        return obj

    def test_missed_task_recovered_via_catchup_started(self):
        obj = self._orch()
        # 建立基线并标记错过
        obj.detect_missed_tasks(datetime(2026, 9, 8, 22, 0))
        missed = obj.detect_missed_tasks(datetime(2026, 9, 8, 23, 0))
        assert "data_fetch" in missed
        assert obj.state["tasks"]["data_fetch"]["is_missed"] is True
        # 补执行恢复：清除错过标记并写入 last_executed_time，移出 missed_tasks
        assert obj.mark_task_catchup_started("data_fetch") is True
        assert obj.state["tasks"]["data_fetch"]["is_missed"] is False
        assert "data_fetch" not in obj.state["missed_tasks"]
        assert obj.state["tasks"]["data_fetch"]["last_executed_time"] is not None
        # 恢复后 data_fetch 已不再被标记为错过（其余未执行任务仍可被独立检测）
        # 本次仅验证 data_fetch 的标记已清除，不依赖真实墙钟周期
        assert obj.get_missed_tasks() == ["evaluation", "send_report"]
        assert "data_fetch" not in obj.get_missed_tasks()
