"""[O-104] 命中率口径诚实化：有效样本量 / 95%CI / z / 判定。

背景：Top-8 命中率的零假设期望恒为 0.80（8/10 组合恒等）。旧报告只给
「近 10 期均值 0.768（基线 0.80），趋势 declining」，既不给置信区间也不区分
显著性，读者会把 3.2pp 噪声读成真实退化。本测试锁定新增字段的语义。
"""

from __future__ import annotations

import pytest

from src.core.self_learning import SelfLearningSystem


def _make(records):
    o = object.__new__(SelfLearningSystem)
    o.learning_history = records
    o.window = 10
    return o


def _rec(acc: float, per_pos: dict | None = None) -> dict:
    return {
        "top8_accuracy": acc,
        "accuracy": acc,
        "per_position_top8": per_pos
        or {p: acc for p in ("wan", "qian", "bai", "shi", "ge")},
    }


def test_infer_effective_n_from_real_shape():
    """真实记录形状（22/30、24/30…）应反推出单位置 30 期 => n_eff=150。"""
    rec = _rec(0.76, {
        "wan": 0.6666666666666666,
        "qian": 0.8,
        "bai": 0.7333333333333333,
        "shi": 0.7666666666666667,
        "ge": 0.8333333333333334,
    })
    assert SelfLearningSystem._infer_effective_n([rec], 10) == 150


def test_infer_effective_n_falls_back_to_window_count():
    """无 per_position_top8 时退化为 5×窗口数（最保守）。"""
    rec = {"top8_accuracy": 0.76, "accuracy": 0.76}
    assert SelfLearningSystem._infer_effective_n([rec], 8) == 40


def test_verdict_indistinguishable_for_real_gap():
    """0.768 vs 0.80 在 n_eff=150 下 |z|<1.96 => INDISTINGUISHABLE。"""
    rec_factory = lambda: _rec(0.768, {  # noqa: E731
        "wan": 0.6666666666666666,
        "qian": 0.8,
        "bai": 0.7333333333333333,
        "shi": 0.7666666666666667,
        "ge": 0.8333333333333334,
    })
    o = _make([rec_factory() for _ in range(10)])
    perf = o.evaluate_recent_performance(window=10)["recent_performance"]

    assert perf["n_eff"] == 150
    assert perf["baseline"] == 0.8
    assert -1.96 < perf["z"] < 1.96
    assert perf["verdict"] == "INDISTINGUISHABLE"
    assert perf["ci_low"] < 0.8 < perf["ci_high"]
    assert 0.0 <= perf["p_value"] <= 1.0


def test_verdict_below_baseline_when_gap_is_real():
    """0.60 vs 0.80、n_eff=50 => z≈-3.5 => BELOW_BASELINE（真退化必须报出来）。"""
    o = _make([_rec(0.60) for _ in range(10)])
    perf = o.evaluate_recent_performance(window=10)["recent_performance"]

    assert perf["n_eff"] == 50
    assert perf["z"] < -1.96
    assert perf["verdict"] == "BELOW_BASELINE"
    assert perf["ci_high"] < 0.8


def test_flat_series_trend_not_marked_significant():
    """平坦序列的 MK 趋势不得标记为显著（防「declining」误导）。"""
    o = _make([_rec(0.76) for _ in range(10)])
    perf = o.evaluate_recent_performance(window=10)["recent_performance"]

    assert perf["trend_significant"] is False
    assert perf["trend_p"] == pytest.approx(1.0, abs=1e-6) or perf["trend_p"] >= 0.05
