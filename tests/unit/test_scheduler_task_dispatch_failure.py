"""调度器任务分派与发送失败留痕契约单测。

``_get_task_handler`` 是 ``run_full_pipeline`` 按任务名路由处理器的唯一入口
（auto_scheduler_v8.py:4591），返回 None 即静默跳过该任务——若 task_map
结构被重排成 dict/三元组，全部调度任务会在无告警的情况下停摆。
``_record_send_failure`` 则是邮件发送失败的唯一落账点，一旦字段错位，
失败既进不了历史记录也进不了结构化失败日志，复盘时无迹可寻。

两条路径此前均无任何测试，本文件锁定其数据契约。
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from src.app import _scheduler_task_handlers as handlers
from src.core.utils.errors import PL5BaseError, StructuredLogger
from src.core.utils.time_utils import now_utc8


class _History:
    def __init__(self):
        self.records: list[tuple] = []

    def add_task_record(self, task, status, start, end, error):
        self.records.append((task, status, start, end, error))


class _Structured:
    def __init__(self):
        self.failures: list[tuple] = []

    def log_operation_failure(self, operation, error, elapsed_ms):
        self.failures.append((operation, error, elapsed_ms))


class _Stub:
    dispatch = handlers.TaskHandlersMixin._get_task_handler
    record_send_failure = handlers.TaskHandlersMixin._record_send_failure

    def __init__(self):
        self.statuses: list[tuple] = []
        self.history_manager = _History()

    def log_status(self, phase, status, progress):
        self.statuses.append((phase, status, progress))


@pytest.fixture
def stub():
    return _Stub()


def test_dispatch_returns_registered_handler(stub):
    sentinel = object()
    stub.task_map = {"send_report": ("发送报告", sentinel)}

    assert stub.dispatch("send_report") is sentinel


def test_dispatch_unknown_task_returns_none(stub):
    stub.task_map = {"send_report": ("发送报告", object())}

    assert stub.dispatch("no_such_task") is None


def test_dispatch_without_task_map_returns_none(stub):
    # 冷启动/裁剪实例不应因缺 task_map 抛 AttributeError
    assert stub.dispatch("send_report") is None


def test_send_failure_writes_history_and_status(stub, monkeypatch):
    fixed_now = now_utc8()
    start = fixed_now - timedelta(seconds=1.5)
    monkeypatch.setattr(handlers, "now_utc8", lambda: fixed_now)
    fake_structured = _Structured()
    monkeypatch.setattr(handlers, "structured_logger", fake_structured)

    stub.record_send_failure(start, "SMTP 认证失败", "535 auth rejected")

    assert stub.statuses == [("发送报告", "失败: 535 auth rejected", 0)]
    assert len(stub.history_manager.records) == 1
    task, status, rec_start, rec_end, error = stub.history_manager.records[0]
    assert (task, status, error) == ("send_report", "FAILED", "SMTP 认证失败")
    assert (rec_start, rec_end) == (start, fixed_now)


def test_send_failure_emits_structured_failure(stub, monkeypatch):
    fixed_now = now_utc8()
    start = fixed_now - timedelta(seconds=1.5)
    monkeypatch.setattr(handlers, "now_utc8", lambda: fixed_now)
    fake_structured = _Structured()
    monkeypatch.setattr(handlers, "structured_logger", fake_structured)

    stub.record_send_failure(start, "SMTP 认证失败", "535 auth rejected")

    assert len(fake_structured.failures) == 1
    operation, error, elapsed_ms = fake_structured.failures[0]
    assert operation == StructuredLogger.OPERATION_EMAIL_SEND
    assert isinstance(error, PL5BaseError)
    assert "SMTP 认证失败" in str(error)
    assert elapsed_ms == 1500.0
