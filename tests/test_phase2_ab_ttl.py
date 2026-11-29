"""P-6 验收：phase2 A/B 实验生命周期 TTL（超龄自动 paused）。

根因回顾：phase2_ab_gate 仅 CLI 触发、scheduler 只 register 从不 evaluate，
且实验无 TTL → 实验自 2026-08-24 起永久卡 running（~20 天）。
修复：TTL_DAYS=21；evaluate() 发现 now - updated_at > TTL_DAYS 时经既有
_write_exp_status 自动转 paused 并记 "auto_paused: TTL exceeded"。

本文件全部用 tmp 状态文件（monkeypatch EXP_STATE_FILE / METRIC_LOG），
不触碰生产 logs/phase2_ab_experiment.json，无生产副作用。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scripts.phase2_ab_gate as gate


def _patch_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """把实验状态文件与指标日志重定向到 tmp，隔离生产文件。"""
    exp_file = tmp_path / "phase2_ab_experiment.json"
    monkeypatch.setattr(gate, "EXP_STATE_FILE", exp_file)
    monkeypatch.setattr(gate, "METRIC_LOG", tmp_path / "phase2_ab_metrics.jsonl")
    return exp_file


def _write_exp(exp_file: Path, status: str, updated_at: datetime) -> None:
    exp_file.write_text(
        json.dumps(
            {"experiment_id": gate.EXP_ID, "status": status, "updated_at": updated_at.isoformat()},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def test_ttl_exceeded_auto_pauses(tmp_path, monkeypatch) -> None:
    """超龄实验（age > TTL_DAYS）在 evaluate() 时自动转 paused。"""
    exp_file = _patch_paths(monkeypatch, tmp_path)
    stale = datetime.now() - timedelta(days=gate.TTL_DAYS + 5)
    _write_exp(exp_file, "running", stale)

    out = gate.evaluate()

    assert out["verdict"] == "auto_paused_ttl"
    assert out["promote"] is False
    assert out["ttl_days"] == gate.TTL_DAYS
    assert out["age_days"] > gate.TTL_DAYS
    assert "auto_paused: TTL exceeded" in out["reason"]
    # 磁盘状态必须已落盘为 paused（经既有 _write_exp_status 路径）
    assert gate._read_exp_status() == "paused"
    on_disk = json.loads(exp_file.read_text(encoding="utf-8"))
    assert on_disk["status"] == "paused"
    assert on_disk["experiment_id"] == gate.EXP_ID


def test_fresh_experiment_stays_running(tmp_path, monkeypatch) -> None:
    """新鲜实验（age ≈ 0）不触发 TTL，状态保持 running。"""
    exp_file = _patch_paths(monkeypatch, tmp_path)
    _write_exp(exp_file, "running", datetime.now())

    out = gate.evaluate()

    assert out["verdict"] != "auto_paused_ttl"
    assert gate._read_exp_status() == "running"
    on_disk = json.loads(exp_file.read_text(encoding="utf-8"))
    assert on_disk["status"] == "running"


def test_ttl_boundary_just_under_stays_running(tmp_path, monkeypatch) -> None:
    """边界：age = TTL_DAYS - 1 天（严格小于）不触发自动暂停。"""
    exp_file = _patch_paths(monkeypatch, tmp_path)
    _write_exp(exp_file, "running", datetime.now() - timedelta(days=gate.TTL_DAYS - 1))

    out = gate.evaluate()

    assert out["verdict"] != "auto_paused_ttl"
    assert gate._read_exp_status() == "running"


def test_not_running_early_exit_unchanged(tmp_path, monkeypatch) -> None:
    """既有非 running 早退路径保持不变（不写状态、不做 TTL 判定）。"""
    exp_file = _patch_paths(monkeypatch, tmp_path)
    stale = datetime.now() - timedelta(days=gate.TTL_DAYS + 30)
    _write_exp(exp_file, "paused", stale)
    before = exp_file.read_text(encoding="utf-8")

    out = gate.evaluate()

    assert out["verdict"] == "experiment_not_running"
    assert exp_file.read_text(encoding="utf-8") == before  # 未被改写


def test_ttl_constants_unchanged() -> None:
    """护栏常量不得被顺手改动：MIN_DAYS_PER_ARM=10 / MIN_LIFT_PP=0.5 / PROMOTE_P=0.05。"""
    assert gate.TTL_DAYS == 21
    assert gate.MIN_DAYS_PER_ARM == 10
    assert gate.MIN_LIFT_PP == 0.5
    assert gate.PROMOTE_P == 0.05


# ---------------------------------------------------------------------------
# 【P-6b 2026-09-17】register 不得复活 paused/completed（防 TTL 被每日注册架空）
# 根因：日循环 auto_scheduler_v8 ~:4083 每日无条件 register()；TTL 到期 paused 后
# 若 register 复活实验（旧实现），21 天暂停只维持一晚，TTL 形同虚设。
# 修复：register 仅覆盖 not_registered；人工恢复唯一入口 = resume()（重新起算 TTL）。
# ---------------------------------------------------------------------------


def test_register_does_not_resurrect_paused(tmp_path, monkeypatch) -> None:
    """【P-6b】TTL 自动暂停后，每日自动 register 不得复活实验。"""
    exp_file = _patch_paths(monkeypatch, tmp_path)
    stale = datetime.now() - timedelta(days=gate.TTL_DAYS + 5)
    _write_exp(exp_file, "paused", stale)
    before = exp_file.read_text(encoding="utf-8")

    def _fail_fw():
        raise AssertionError("register 在 paused 态不得触碰内存框架")

    monkeypatch.setattr(gate, "_fw", _fail_fw)

    assert gate.register() is False
    # 磁盘状态未被改写（未复活为 running，时间锚未重置）
    assert exp_file.read_text(encoding="utf-8") == before


def test_register_does_not_resurrect_completed(tmp_path, monkeypatch) -> None:
    """【P-6b】completed（promote 晋级全量）同样不得被每日 register 撤销。"""
    exp_file = _patch_paths(monkeypatch, tmp_path)
    _write_exp(exp_file, "completed", datetime.now())
    before = exp_file.read_text(encoding="utf-8")

    def _fail_fw():
        raise AssertionError("register 在 completed 态不得触碰内存框架")

    monkeypatch.setattr(gate, "_fw", _fail_fw)

    assert gate.register() is False
    assert exp_file.read_text(encoding="utf-8") == before


def test_register_not_registered_still_starts(tmp_path, monkeypatch) -> None:
    """【P-6b】not_registered 路径保持既有注册行为。"""
    _patch_paths(monkeypatch, tmp_path)
    called = {"n": 0}

    def _fake_start():
        called["n"] += 1
        return True

    monkeypatch.setattr(gate, "_register_and_start", _fake_start)
    assert gate.register() is True
    assert called["n"] == 1


def test_resume_restarts_paused_experiment(tmp_path, monkeypatch) -> None:
    """【P-6b】人工 resume 是 paused/completed 的唯一恢复入口（委托注册启动）。"""
    exp_file = _patch_paths(monkeypatch, tmp_path)
    _write_exp(exp_file, "paused", datetime.now() - timedelta(days=30))
    called = {"n": 0}

    def _fake_start():
        called["n"] += 1
        return True

    monkeypatch.setattr(gate, "_register_and_start", _fake_start)
    assert gate.resume() is True
    assert called["n"] == 1
