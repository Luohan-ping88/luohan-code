"""阶段预算与心跳（P2-1）的单元测试。

O-8 纪律：状态文件路径全部 monkeypatch 到 ``tmp_path``，不写 models/ logs/。
"""

from __future__ import annotations

import json
from pathlib import Path

from src.core.utils import stage_budget as sb


def test_defaults_match_legacy_hardcode():
    """默认值必须等于接入前的硬编码（45 min / 30 期），否则等于偷偷改跑法。"""
    budgets = sb.load_stage_budgets({})
    assert budgets["evaluation"]["target_minutes"] == 45
    assert budgets["evaluation"]["test_window"] == 30
    assert budgets["strategy_optimization"]["target_minutes"] == 30
    assert budgets["feature_experiments"]["max_minutes"] == 180


def test_config_file_values_override_defaults():
    cfg = {"stage_budgets": {"evaluation": {"target_minutes": 20, "test_window": 12}}}
    budgets = sb.load_stage_budgets(cfg)
    assert budgets["evaluation"]["target_minutes"] == 20
    assert budgets["evaluation"]["test_window"] == 12
    # 未覆盖的键保留默认
    assert budgets["evaluation"]["max_minutes"] == 90


def test_stage_budget_elapsed_and_hard_cap(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(sb, "STATE_PATH", tmp_path / "state.json")
    b = sb.StageBudget("evaluation", {"stage_budgets": {"evaluation": {
        "target_minutes": 45, "max_minutes": 90, "heartbeat_every_s": 300}}})
    assert b.target_minutes == 45 and b.max_minutes == 90
    assert b.remaining_minutes > 0
    assert b.over_budget is False and b.should_stop() is False
    # 人为把起点推后 → 触发软/硬上限判定
    b._t0 -= 100 * 60
    assert b.over_budget is True
    assert b.should_stop() is True


def test_heartbeat_throttles_and_persists(tmp_path: Path, monkeypatch):
    state = tmp_path / "state.json"
    monkeypatch.setattr(sb, "STATE_PATH", state)
    b = sb.StageBudget("feature_experiments", {})
    assert b.heartbeat("候选1/8", force=True) is True   # 强制首拍
    assert b.heartbeat("候选2/8") is False              # 未到间隔 → 被节流
    payload = json.loads(state.read_text(encoding="utf-8"))
    assert payload["feature_experiments"]["phase"] == "候选1/8"
    assert payload["feature_experiments"]["target_minutes"] == 120


def test_finish_writes_summary(tmp_path: Path, monkeypatch):
    state = tmp_path / "state.json"
    monkeypatch.setattr(sb, "STATE_PATH", state)
    b = sb.StageBudget("evaluation", {})
    summary = b.finish("done", elapsed_hours=0.5)
    assert summary["status"] == "done" and summary["stage"] == "evaluation"
    assert json.loads(state.read_text(encoding="utf-8"))["evaluation"]["status"] == "done"


def test_state_write_failure_is_swallowed(tmp_path: Path, monkeypatch, caplog):
    """观测失败绝不能中断主链：把状态路径指到不可写目录，finish 仍应返回。"""
    monkeypatch.setattr(sb, "STATE_PATH", tmp_path / "no_such_dir" / "x" / "state.json")
    b = sb.StageBudget("evaluation", {})
    summary = b.finish("done")  # 不抛异常即通过
    assert summary["stage"] == "evaluation"
