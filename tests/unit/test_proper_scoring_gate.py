"""恰当评分裁决门（proper scoring gate）与「打破死循环」接线的单元测试。

覆盖三件事：
1. ``proper_scoring_gate`` 的纯函数口径（ΔNLL 定义、显著性裁决）；
2. ``StrategyEvaluator._find_best_strategy`` 改为「ΔNLL + 显著性 → ACCEPT / HOLD」；
3. ``SuperLearningCoordinator`` 的 ``proper`` 门与「-ΔNLL 作为学习分数」。

O-8 纪律：全部用 tmp_path，绝不写 data/ models/ logs/。
"""

from __future__ import annotations

import json

import numpy as np

from src.core.adaptive import SuperLearningCoordinator
from src.core.evaluation import coverage_optimizer as _cov
from src.core.evaluation import hypothesis_miner as _hm
from src.core.evaluation import information_channel_audit as _audit
from src.core.evaluation import proper_scoring_gate as psg
from src.core.evaluation import regime_policy as _regime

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
    # 在任者处于灰带(HOLD)，挑战者自身 ACCEPT 且领先超过 switch_margin → 允许切换
    assert best["selection_basis"] == "regime_hold_switch"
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
    assert best["selection_basis"] == "regime_hold_hold"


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
#  拟合/切换政策：FIT / HOLD / SHED / COLLECT 与切换边际
# ───────────────────────────────────────────────────────────────────────────


def _ev(delta, p_better=0.001, p_worse=0.999, n=480, brk=False):
    return {
        "delta_nll": delta,
        "p_value": p_better,
        "p_worse": p_worse,
        "n": n,
        "structural_break": brk,
    }


def _ov(delta, verdict, n=150):
    return {"proper_scoring": {"delta_nll": delta, "n": n, "verdict": verdict}}


def test_regime_hold_distinguishes_information_gap_from_mechanism():
    """HOLD 不是"被噪声挡住"：统计类信息要提示换信息源，机制类才是继续积累。"""
    stat = _regime.decide(_ev(-0.002, p_better=0.30), evidence_class="statistical")
    assert stat["state"] == _regime.HOLD
    assert stat["evidence_class"] == "statistical"
    assert "信息源" in stat["reason"]

    mech = _regime.decide(_ev(-0.002, p_better=0.30), evidence_class="mechanism")
    assert mech["state"] == _regime.HOLD
    assert mech["evidence_class"] == "mechanism"
    assert "继续积累" in mech["reason"]


def test_regime_collect_when_evidence_insufficient():
    out = _regime.decide(_ev(-0.05, n=120))
    assert out["state"] == _regime.COLLECT
    assert out["lambda_fit"] == 0.0


def test_regime_fit_requires_both_improvement_and_significance():
    fit = _regime.decide(_ev(-0.02, p_better=0.001))
    assert fit["state"] == _regime.FIT
    assert fit["lambda_fit"] > 0

    # 改进够大但不显著 → 不能拟合
    assert _regime.decide(_ev(-0.02, p_better=0.20))["state"] == _regime.HOLD
    # 显著但改进太小（< 0.01 nats/样本）→ 也不能拟合
    assert _regime.decide(_ev(-0.005, p_better=0.001))["state"] == _regime.HOLD


def test_regime_shed_on_significant_degradation():
    out = _regime.decide(_ev(0.02, p_better=0.5, p_worse=0.01))
    assert out["state"] == _regime.SHED
    assert out["lambda_fit"] == 0.0


def test_regime_shed_after_consecutive_no_gain():
    # 已在 FIT，连续两轮 ΔNLL ≥ 0 且未显著变差 → 拟合到期
    first = _regime.decide(_ev(0.001, p_better=0.45, p_worse=0.55), prev_state=_regime.FIT, prev_streak=0)
    assert first["state"] == _regime.HOLD and first["streak_no_gain"] == 1
    second = _regime.decide(_ev(0.001, p_better=0.45, p_worse=0.55), prev_state=_regime.FIT, prev_streak=1)
    assert second["state"] == _regime.SHED


def test_regime_structural_break_resets_to_collect():
    out = _regime.decide(_ev(-0.05, p_better=0.001, brk=True))
    assert out["state"] == _regime.COLLECT
    assert "断点" in out["reason"]


def test_switch_requires_margin_over_incumbent():
    overalls = {
        "default": _ov(-0.020, "ACCEPT"),
        "rfe": _ov(-0.022, "ACCEPT"),   # 只领先 0.002 < margin 0.005
        "stacking": _ov(-0.040, "ACCEPT"),
    }
    # 在任者 FIT：微弱领先不换
    weak = _regime.switch_target({"default": overalls["default"], "rfe": overalls["rfe"]}, "default", _regime.FIT)
    assert weak["switch"] is False
    # 明显领先（0.02 > margin）才换
    strong = _regime.switch_target(overalls, "default", _regime.FIT)
    assert strong["switch"] is True and strong["target"] == "stacking"


def test_switch_in_shed_allows_hold_candidate_but_not_in_hold():
    overalls = {"default": _ov(0.03, "HOLD"), "rfe": _ov(0.005, "HOLD")}
    # SHED：在任者已失效，未失效且更优的候选可以接手
    assert _regime.switch_target(overalls, "default", _regime.SHED)["switch"] is True
    # HOLD：挑战者必须自己 ACCEPT 才换
    assert _regime.switch_target(overalls, "default", _regime.HOLD)["switch"] is False


def test_switch_blocked_when_collecting():
    overalls = {"default": _ov(-0.02, "ACCEPT"), "rfe": _ov(-0.05, "ACCEPT")}
    out = _regime.switch_target(overalls, "default", _regime.COLLECT)
    assert out["switch"] is False and out["target"] is None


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


# ───────────────────────────────────────────────────────────────────────────
#  信息通道自证：每期盘点「拿得到的信息」，逐条检验是否含信息
# ───────────────────────────────────────────────────────────────────────────


def _audit_df(n=1200, informative=True):
    import pandas as pd

    rng = np.random.default_rng(20261220)
    dates = pd.date_range("2020-01-01", periods=n, freq="D")
    df = pd.DataFrame({"period": [f"2020{i:04d}" for i in range(n)], "date": dates})
    for pos in ("wan", "qian", "bai", "shi", "ge"):
        df[pos] = rng.integers(0, 10, n)
    if informative:
        # 构造一条真实信息通道（星期决定 wan）：用来验证检验能发现真信息
        df["wan"] = [d.weekday() % 10 for d in dates]
    return df


def test_channel_audit_detects_real_information():
    rep = _audit.audit_channels(_audit_df(informative=True), window=600, min_samples=300)
    assert rep["verdict"] == "CHANNEL_FOUND"
    assert "weekday" in rep["accepted_channels"]


def test_channel_audit_null_data_reports_no_usable_channel():
    rep = _audit.audit_channels(_audit_df(informative=False), window=600, min_samples=300)
    assert rep["verdict"] == "NO_USABLE_CHANNEL"
    assert rep["accepted_channels"] == []


def test_channel_audit_insufficient_rows():
    import pandas as pd

    df = pd.DataFrame(
        {
            **{c: [1, 2] for c in ("wan", "qian", "bai", "shi", "ge")},
            "period": ["1", "2"],
        }
    )
    assert _audit.audit_channels(df)["verdict"] == "INSUFFICIENT"


def test_channel_audit_persist_appends_and_trims(tmp_path):
    p = tmp_path / "channels.json"
    seq = {"n": 0}

    def fake(_df=None):
        seq["n"] += 1
        return {"verdict": "NO_USABLE_CHANNEL", "seq": seq["n"]}

    for _ in range(3):
        _audit.run_and_persist(df=None, path=p, keep=2, auditor=fake)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert len(data) == 2 and data[-1]["seq"] == 3


def test_load_last_audit_handles_missing_and_corrupt(tmp_path):
    p = tmp_path / "missing.json"
    assert _audit.load_last_audit(p) == {}
    p.write_text("{not json", encoding="utf-8")
    assert _audit.load_last_audit(p) == {}


# ───────────────────────────────────────────────────────────────────────────
#  假设挖掘：机械枚举 + 双段复制（发现段显著不算数，复制段复现才算）
# ───────────────────────────────────────────────────────────────────────────


def _miner_df(n=1000, informative=True):
    import pandas as pd

    rng = np.random.default_rng(7)
    wan = rng.integers(0, 10, n).tolist()
    if informative:
        for t in range(1, n):
            wan[t] = (wan[t - 1] + 1) % 10
    df = pd.DataFrame(
        {
            "period": [f"2020{i:04d}" for i in range(n)],
            "date": pd.date_range("2020-01-01", periods=n, freq="D"),
            "wan": wan,
        }
    )
    for pos in ("qian", "bai", "shi", "ge"):
        df[pos] = rng.integers(0, 10, n)
    return df


def test_miner_discovers_real_lag_rule():
    rep = _hm.mine(_miner_df(informative=True), batch=0, batches=1)
    assert rep["verdict"] == "SURVIVOR_FOUND"
    assert any(s["channel"] == "lag1" and s["position"] == "wan" for s in rep["survivors"])


def test_miner_random_data_has_no_survivor():
    rep = _hm.mine(_miner_df(informative=False), batch=0, batches=1)
    assert rep["survivors"] == []
    assert rep["verdict"] == "NO_SURVIVOR"


def test_miner_cycle_rotates_batches_and_trims(tmp_path):
    p = tmp_path / "mining.json"
    seen = []

    def fake(_df=None, batch=0):
        seen.append(batch)
        return {"verdict": "NO_SURVIVOR", "survivors": [], "n_tests": 0}

    for _ in range(3):
        _hm.run_cycle(df=None, path=p, keep=2, miner=fake)
    assert seen == [0, 1, 2]
    data = json.loads(p.read_text(encoding="utf-8"))
    assert len(data) == 2 and data[-1]["batch"] == 2


# ───────────────────────────────────────────────────────────────────────────
#  换目标：当"预测"无信息可依，优化"覆盖"
# ───────────────────────────────────────────────────────────────────────────


def test_hit_distribution_matches_closed_form():
    dist = _cov.hit_distribution([8] * 5)
    assert abs(dist.sum() - 1.0) < 1e-12
    assert abs(_cov.coverage_at_least([8] * 5, 5) - 0.32768) < 1e-9
    assert abs(_cov.coverage_at_least([8] * 5, 4) - 0.73728) < 1e-9


def test_optimizer_beats_uniform_allocation_under_same_budget():
    r = _cov.optimize(50000, primary_m=4)
    o = r["optimal"]
    assert o is not None and o["combos"] <= 50000
    # 同预算下，集中覆盖 4 位 + 1 位半覆盖 可以做到"至少中 4 位"必然发生
    assert o["p_ge4"] == 1.0
    assert _cov.coverage_at_least([8] * 5, 4) < 0.8


def test_optimizer_returns_none_below_minimum_budget():
    assert _cov.optimize(100)["optimal"] is None


def test_frontier_is_monotone_in_budget():
    els = _cov.frontier((32768, 50000, 100000))
    assert len(els) == 3
    ps = [e["optimal"]["p_all5"] for e in els]
    assert ps == sorted(ps)
