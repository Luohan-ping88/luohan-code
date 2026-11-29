"""【R3/O-4 全降保护】_apply_replay_weight_decisions 纯函数行为契约测试。

背景（可达性深查报告 §10 判定4）：纯降权（全降）场景下，加法调整后 L1 归一化
会把降权量被动分配给未被调整的模型（0.25→0.2614 反向抬升），与"降权弱模型"
语义相悖。修复：全降时跳过本次应用（维持原权重）。
"""

import pytest

from src.core.models.enhanced_predictor import _apply_replay_weight_decisions


BASE_W = {
    "stacking": 0.25,
    "hmm": 0.15,
    "copula": 0.15,
    "bsts": 0.10,
    "mamba": 0.15,
    "itransformer": 0.20,
}  # sum = 1.00


def test_all_degrade_returns_none_and_keeps_weights():
    """纯降权（所有 credible 模型均劣于基线）→ 全降保护触发 → None。"""
    decs = [
        {"name": "stacking", "action": "degrade", "weight_adjust": -0.02},
        {"name": "hmm", "action": "degrade", "weight_adjust": -0.03},
        {"name": "mamba", "action": "degrade", "weight_adjust": -0.02},
    ]
    out = _apply_replay_weight_decisions(BASE_W, decs)
    assert out is None


def test_mixed_boost_and_degrade_applies_and_normalizes():
    """混合调整（含 boost）→ 正常应用并归一化（原语义保留）。"""
    decs = [
        {"name": "stacking", "action": "boost", "weight_adjust": 0.05},
        {"name": "hmm", "action": "degrade", "weight_adjust": -0.02},
    ]
    out = _apply_replay_weight_decisions(BASE_W, decs)
    assert out is not None
    assert out["stacking"] == pytest.approx(0.30 / 1.03)
    assert out["hmm"] == pytest.approx(0.13 / 1.03)
    assert sum(out.values()) == pytest.approx(1.0)
    # 未调整模型相对占比被归一化抬升属加法调整固有属性（非全降场景不触发保护）
    assert out["itransformer"] == pytest.approx(0.20 / 1.03)


def test_pure_boost_applies():
    """纯提权 → 正常应用。"""
    decs = [{"name": "itransformer", "action": "boost", "weight_adjust": 0.03}]
    out = _apply_replay_weight_decisions(BASE_W, decs)
    assert out is not None
    assert out["itransformer"] == pytest.approx(0.23 / 1.03)


def test_unknown_or_zero_adjust_skipped():
    """未知模型键 / weight_adjust=0 → 无有效调整 → None。"""
    decs = [
        {"name": "unknown_model", "weight_adjust": -0.05},
        {"name": "hmm", "weight_adjust": 0.0},
    ]
    assert _apply_replay_weight_decisions(BASE_W, decs) is None
    assert _apply_replay_weight_decisions(BASE_W, []) is None
    assert _apply_replay_weight_decisions(BASE_W, None) is None


def test_bounds_clamped_and_normalization_stable():
    """有界钳制 [0.03, 0.60] + 归一化数值稳定。"""
    w = {"stacking": 0.05, "hmm": 0.95}
    decs = [{"name": "stacking", "weight_adjust": -0.5}]
    out = _apply_replay_weight_decisions(w, decs)
    assert out is not None
    assert out["stacking"] == pytest.approx(0.03 / 0.98)
    assert sum(out.values()) == pytest.approx(1.0)


def test_single_degrade_keeps_legacy_behavior():
    """单模型降权（无 boost）→ 保留原行为（应用）。

    理由：单降时该模型占比确实下降（降权意图达成），且需保留 P-3 修复的
    degrade 通道可达性；报告口径点名的"反抬"只发生在多模型同时降权场景。
    """
    decs = [{"name": "hmm", "action": "degrade", "weight_adjust": -0.02}]
    out = _apply_replay_weight_decisions(BASE_W, decs)
    assert out is not None
    assert out["hmm"] == pytest.approx(0.13 / 0.98)
    assert out["hmm"] < BASE_W["hmm"] / 1.0  # 占比确实下降


def test_report_scenario_multi_degrade_guarded():
    """报告实测场景复现：4 模型降权 + 1 模型未调整 → 保护触发（不再反抬 0.25→0.2614）。"""
    decs = [
        {"name": "stacking", "action": "degrade", "weight_adjust": -0.02},
        {"name": "hmm", "action": "degrade", "weight_adjust": -0.02},
        {"name": "copula", "action": "degrade", "weight_adjust": -0.02},
        {"name": "mamba", "action": "degrade", "weight_adjust": -0.03},
    ]
    out = _apply_replay_weight_decisions(BASE_W, decs)
    assert out is None  # 未调整的 itransformer 不再被动抬升
