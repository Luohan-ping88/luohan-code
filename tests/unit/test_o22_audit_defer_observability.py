# -*- coding: utf-8 -*-
"""O-22 可观测性：持锁推迟日志补字段 + 超时升级 WARNING（纯日志，不改拉起判定）。

动机（2026-09-26 事件复盘）：block 锁生效后 guard 连续 defer 约 5h45m，日志
只有一句固定 INFO 文案，无法区分「排查慢」与「本轮被禁拉起」。

本测试**不复刻实现**：直接 import 生产 `monitor/pl5_proc_utils.py` 与
`monitor/pl5_guard.py`，用临时锁路径（monkeypatch 覆盖模块级常量）验证行为。
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

import pytest

MONITOR_DIR = Path(__file__).resolve().parents[2] / "monitor"
if str(MONITOR_DIR) not in sys.path:
    sys.path.insert(0, str(MONITOR_DIR))
# monitor 模块 import 时会在顶层执行 logging.basicConfig(FileHandler(...))；
# 先占住 root logger 使其变成 no-op，避免测试写生产日志。
if not logging.getLogger().handlers:
    logging.getLogger().addHandler(logging.NullHandler())

import cycle_sentinel as cs  # noqa: E402
import pl5_guard as guard  # noqa: E402
import pl5_proc_utils as pu  # noqa: E402


@pytest.fixture()
def tmp_lock(tmp_path, monkeypatch):
    """把审计锁路径重定向到 tmp，绝不触碰生产 logs/pre_cycle_audit.lock。"""
    p = tmp_path / "pre_cycle_audit.lock"
    monkeypatch.setattr(pu, "PRE_AUDIT_LOCK_PATH", p)
    monkeypatch.setattr(guard, "read_audit_lock_info", pu.read_audit_lock_info)
    monkeypatch.setattr(cs, "read_audit_lock_info", pu.read_audit_lock_info)
    return p


def test_no_lock_returns_exists_false(tmp_lock):
    info = pu.read_audit_lock_info()
    assert info["exists"] is False
    assert info["blocked"] is None
    assert info["age_sec"] is None


def test_lock_fields_are_read(tmp_lock):
    payload = {
        "pid": 12345,
        "created": "2026-09-28T06:00:00",
        "blocked": True,
        "valid_until": "2026-09-28T23:59:00",
        "reason": "GATE_BLOCK: 生产台账被测试污染，等待人工处置",
    }
    tmp_lock.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    info = pu.read_audit_lock_info()
    assert info["exists"] is True
    assert info["blocked"] is True
    assert info["reason"] == payload["reason"]
    assert info["valid_until"] == payload["valid_until"]
    assert info["pid"] == 12345
    assert isinstance(info["age_sec"], float)
    # 只读诊断：不得删除锁文件（那是 pre_audit_lock_active 的职责）
    assert tmp_lock.exists()


def test_corrupt_lock_is_tolerated(tmp_lock):
    tmp_lock.write_text("{not-json", encoding="utf-8")
    info = pu.read_audit_lock_info()
    assert info["exists"] is True
    assert info["blocked"] is None  # 半截 JSON 不信任，字段留空但不抛异常


def test_defer_log_carries_lock_detail(tmp_lock, caplog):
    payload = {
        "pid": 999,
        "blocked": True,
        "valid_until": "2026-09-28T23:59:00",
        "reason": "GATE_BLOCK",
    }
    tmp_lock.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    guard._reset_audit_defer()

    with caplog.at_level(logging.DEBUG, logger=guard.log.name):
        guard._log_audit_defer()

    msgs = [r.getMessage() for r in caplog.records]
    assert any("blocked=True" in m and "GATE_BLOCK" in m for m in msgs), msgs
    assert any("valid_until=2026-09-28T23:59:00" in m for m in msgs), msgs
    assert any("defer_held=" in m for m in msgs), msgs
    # 未超时 -> INFO，不产生 WARNING
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_defer_escalates_to_warning_after_threshold(tmp_lock, caplog):
    tmp_lock.write_text(json.dumps({"blocked": True, "reason": "GATE_BLOCK"}), encoding="utf-8")
    # 模拟已连续 defer 1 小时（> AUDIT_DEFER_WARN_AFTER_SEC=15min）
    guard._audit_defer_since[0] = time.time() - 3600
    guard._audit_defer_last_warn[0] = 0.0

    with caplog.at_level(logging.DEBUG, logger=guard.log.name):
        guard._log_audit_defer()
        first_warn = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(first_warn) == 1
        assert "still deferring pipeline launch" in first_warn[0].getMessage()

        caplog.clear()
        guard._log_audit_defer()  # 冷却期内 -> 不再刷 WARNING（仅 debug）
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_reset_returns_to_info(tmp_lock, caplog):
    tmp_lock.write_text(json.dumps({"blocked": True, "reason": "GATE_BLOCK"}), encoding="utf-8")
    guard._audit_defer_since[0] = time.time() - 3600
    guard._audit_defer_last_warn[0] = 0.0
    with caplog.at_level(logging.DEBUG, logger=guard.log.name):
        guard._log_audit_defer()
    guard._reset_audit_defer()
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger=guard.log.name):
        guard._log_audit_defer()
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_decision_source_unchanged(tmp_lock):
    """护栏：调用方仍只能通过 pre_audit_lock_active() 判定，禁止内联锁逻辑。"""
    src_guard = (MONITOR_DIR / "pl5_guard.py").read_text(encoding="utf-8")
    src_sentinel = (MONITOR_DIR / "cycle_sentinel.py").read_text(encoding="utf-8")
    assert "pre_audit_lock_active()" in src_guard
    assert "pre_audit_lock_active()" in src_sentinel
    # 不得出现自行解析 valid_until / 自行 unlink 锁的判定副本
    assert "valid_until" not in src_guard.split("AUDIT_DEFER_WARN_AFTER_SEC")[0]
