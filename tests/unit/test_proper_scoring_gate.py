"""恰当评分裁决门（proper scoring gate）与「打破死循环」接线的单元测试。

覆盖三件事：
1. ``proper_scoring_gate`` 的纯函数口径（ΔNLL 定义、显著性裁决）；
2. ``StrategyEvaluator._find_best_strategy`` 改为「ΔNLL + 显著性 → ACCEPT / HOLD」；
3. ``SuperLearningCoordinator`` 的 ``proper`` 门与「-ΔNLL 作为学习分数」。

O-8 纪律：全部用 tmp_path，绝不写 data/ models/ logs/。
"""

from __future__ import annotations

import numpy as np

from src.core.adaptive import SuperLearningCoordinator
from src.core.evaluation import proper_scoring_gate as psg

# ───────────────────────────────────────────────────────────────────────────
#  纯函数：ΔNLL 与裁决
# ───────────────────────────────────────────────────────────────────────────


def test_delta_nll_is_zero_for_uniform_distribution():
    # 均匀分布就是基线本身 → 每个样本的 ΔNLL 恒为 0
    assert abs(psg.delta_nll([0.1] * 10, 7)) < 1e-12


def test_delta_nll_negative_when_true_digit_is_favoured():
    p = [0.01] * 10
    p[3] = 0.91
    # NLL(模型) = -ln(0.91) = 0.0943 < ln10 = 2.3026
    assert psg.delta_nll(p, 3) < -2.0


def test_delta_nll_positive_when_true_digit_is_excluded():
    p = [0.0] * 10
    p[0] = 0.5
    p[1] = 0.5
    # 真值概率被压到 0（clamp 到 1e-12）→ 明显劣于均匀
    assert psg.delta_nll(p, 9) > 10.0


def test_delta_nll_rejects_invalid_input():
    assert psg.delta_nll(None, 3) is None
    assert psg.delta_nll([0.1] * 9, 3) is None
    assert psg.delta_nll([0.1] * 10, 10) is None
    assert psg.delta_nll([0.0] * 10, 3) is None


def test_verdict_insufficient_below_min_samples():
    out = psg.decision_from_deltas([-0.5] * 5, min_samples=30)
    assert out["verdict"] == "INSUFFICIENT"
    assert out["n"] == 5


def test_verdict_accept_when_significantly_better_than_uniform():
    deltas = [-0.20] * 300
    out = psg.decision_from_deltas(deltas, min_samples=30)
    assert out["verdict"] == "ACCEPT"
    assert out["delta_nll"] < 0
    assert out["p_value"] <= 0.05


def test_verdict_hold_when_only_noise():
    # 对称噪声（均值 0）：ΔNLL 在 0 附近波动 → 不得被误判为「有技能」
    out = psg.decision_from_deltas([-0.9, 0.9] * 200, min_samples=30)
    assert out["verdict"] == "HOLD"


def test_summarize_matches_decision_from_deltas():
    deltas = [-0.3, 0.1, -0.2, 0.4, -0.1] * 20
    a = psg.decision_from_deltas(deltas)
    b = psg.summarize(len(deltas), float(np.sum(deltas)), float(np.sum(np.square(deltas))))
    assert a["n"] == b["n"]
    assert abs(a["delta_nll"] - b["delta_nll"]) < 1e-6
    assert a["verdict"] == b["verdict"]


# ───────────────────────────────────────────────────────────────────────────
#  策略选择：ACCEPT 才切换，否则 HOLD 保留在任策略
# ───────────────────────────────────────────────────────────────────────────


def _overall(deltas, top8=0.81, top3=0.30):
    block = psg.decision_from_deltas(deltas, min_samples=30)
    return {
        "top8_accuracy": top8,
        "top3_accuracy": top3,
        "delta_nll": block["delta_nll"],
        "proper_scoring": block,
    }


def _evaluator_for_selection(monkeypatch, incumbent="default"):
    from src.core.strategy_evaluator import StrategyEvaluator

    monkeypatch.setattr(
        StrategyEvaluator, "_incumbent_strategy_name", staticmethod(lambda: incumbent)
    )
    # 绕过重型 __init__（不用加载模型/数据），只测纯选择逻辑
    return object.__new__(StrategyEvaluator)


def test_find_best_strategy_accepts_lowest_delta_nll(monkeypatch):
    monkeypatch.setenv("PL5_PROPER_SCORING", "1")
    ev = _evaluator_for_selection(monkeypatch)
    results = {
        "default": {"success": True, "overall": _overall([-0.02, 0.01] * 100, top8=0.83)},
        "rfe": {"success": True, "overall": _overall([-0.30] * 200, top8=0.79)},
    }
    best = ev._find_best_strategy(results)
    assert best["name"] == "rfe"
    assert best["hold"] is False
    assert best["verdict"] == "ACCEPT"
    assert best["selection_basis"] == "proper_scoring_accept"
    # score 字段仍保留 top8（只读展示/历史兼容），但不参与排序
    assert best["score"] == 0.79


def test_find_best_strategy_holds_when_no_significant_edge(monkeypatch):
    monkeypatch.setenv("PL5_PROPER_SCORING", "1")
    ev = _evaluator_for_selection(monkeypatch, incumbent="rfe")
    # 均值恰为 0 的对称噪声：ΔNLL 不进不出 → 只能 HOLD
    noise = [-0.9, 0.9] * 75
    results = {
        "default": {"success": True, "overall": _overall(noise, top8=0.85)},
        "rfe": {"success": True, "overall": _overall(noise, top8=0.81)},
    }
    best = ev._find_best_strategy(results)
    # 全部在噪声带内：不再从噪声里挑'更好'的，保留在任策略
    assert best["hold"] is True
    assert best["name"] == "rfe"
    assert best["verdict"] == "HOLD"
    assert best["selection_basis"] == "hold_no_significant_proper_score_edge"


def test_find_best_strategy_legacy_rollback(monkeypatch):
    monkeypatch.setenv("PL5_PROPER_SCORING", "0")
    ev = _evaluator_for_selection(monkeypatch)
    results = {
        "default": {"success": True, "overall": _overall([-0.20] * 200, top8=0.80)},
        "rfe": {"success": True, "overall": _overall([0.5] * 200, top8=0.85)},
    }
    best = ev._find_best_strategy(results)
    assert best["name"] == "rfe"
    assert best["selection_basis"] == "legacy_top8_accuracy"


# ───────────────────────────────────────────────────────────────────────────
#  学习契约：proper 门与 -ΔNLL 学习分数
# ───────────────────────────────────────────────────────────────────────────


def _proper_records(count=12, delta=-0.02):
    return [{"top8_accuracy": 0.81, "accuracy": 0.81, "delta_nll": delta} for _ in range(count)]


def test_super_learning_blocks_promotion_without_proper_edge(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(
        _proper_records(),
        drift_report={"level": "stable"},
        signal_report={"verdict": "EDGE_DETECTED"},
        strategy_report={"weights": {"rfe": 0.6, "auto": 0.4}},
        proper_report={"verdict": "BELOW_GATE", "delta_nll": 0.0198, "t": 1.99, "n": 480},
        cycle="c1",
    )
    assert result["gates"]["proper"] is False
    assert result["action"] == "monitor_and_validate"
    assert result["auto_apply_allowed"] is False


def test_super_learning_promotes_when_proper_edge_detected(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(
        _proper_records(delta=-0.05),
        drift_report={"level": "stable"},
        signal_report={"verdict": "EDGE_DETECTED"},
        strategy_report={"weights": {"rfe": 0.6, "auto": 0.4}},
        proper_report={"verdict": "EDGE_DETECTED", "delta_nll": -0.05, "t": -3.1, "n": 480},
        cycle="c1",
    )
    assert result["gates"]["proper"] is True
    assert result["action"] == "incremental_retrain"


def test_super_learning_prefers_proper_score_as_learning_target(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(_proper_records(delta=-0.02), cycle="c1")
    ev = result["evidence"]
    assert ev["score_metric"] == "proper_delta_nll"
    assert ev["using_proper_scoring"] is True
    # -ΔNLL = +0.02：0 表示与均匀分布等技能，正值才是真技能
    assert abs(ev["mean_score"] - 0.02) < 1e-9
    # 命中率均值仅作诊断留痕，仍是 0.81
    assert ev["mean_top8_accuracy"] == 0.81


# ───────────────────────────────────────────────────────────────────────────
#  回测链路：逐期累计 ΔNLL（真正的测量入口）
# ───────────────────────────────────────────────────────────────────────────


def _stub_evaluator(probs_by_position):
    import pandas as pd

    from src.core.strategy_evaluator import StrategyEvaluator

    ev = object.__new__(StrategyEvaluator)

    class _Stub:
        def predict(self, **_kwargs):
            return {
                pos: {"top_k": list(range(8)), "fused_probs": list(probs)}
                for pos, probs in probs_by_position.items()
            }

    ev.predictor = _Stub()
    # 训练前缀需 ≥50 行（_backtest_position 的守卫），故造 60 期、取最后 5 期回测
    df = pd.DataFrame(
        {
            "period": [f"2026{i:03d}" for i in range(1, 61)],
            "wan": [3] * 60,
            "qian": [3] * 60,
            "bai": [3] * 60,
            "shi": [3] * 60,
            "ge": [3] * 60,
        }
    )
    row = pd.Series({"x": 0.0})
    ev._get_prefix_feature_row = lambda raw, idx: (row, ["x"])
    return ev, df


def test_backtest_position_accumulates_zero_delta_for_uniform():
    ev, df = _stub_evaluator({p: [0.1] * 10 for p in ("wan", "qian", "bai", "shi", "ge")})
    res = ev._backtest_position("wan", df, 55, 5, ["x"])
    assert res["total_tests"] == 5
    assert res["nll_n"] == 5
    assert abs(res["nll_delta_sum"]) < 1e-9
    # 5 个样本 < min_samples=30 → 不裁决
    assert res["proper_scoring"]["verdict"] == "INSUFFICIENT"


def test_backtest_position_rewards_informative_distribution():
    p = [0.02] * 10
    p[3] = 0.82
    ev, df = _stub_evaluator({pos: p for pos in ("wan", "qian", "bai", "shi", "ge")})
    res = ev._backtest_position("wan", df, 55, 5, ["x"])
    # 真值 3 被赋予高概率 → ΔNLL 明显为负（这才是可学习的信号）
    assert res["nll_n"] == 5
    assert res["nll_delta_sum"] < -2.0 * 5
    assert res["proper_scoring"]["delta_nll"] < -2.0
