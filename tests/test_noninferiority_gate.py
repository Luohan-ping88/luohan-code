"""tests/test_noninferiority_gate.py

SG-12 非劣效准入判据 + 闸门自校准诊断的回归护栏。

覆盖目标：
  1. 真效应 0（i.i.d. 现实）下优效门通过率 ≈ alpha（「锁住」是正确行为，
     但通过者不可与 α 级噪声区分）—— 证明根因而非 BUG。
  2. 真效应 0 下非劣效门**可达**（通过率高）—— 证明治理类决策有合法通路。
  3. 真劣化（-2*margin）下非劣效门**正确拦截**。
  4. margin 单调性、样本不足不放行、路由、禁用键、p 值边界、族内 Bonferroni。

耗时控制：n_perm 用 N_PERM_MIN(200) / 300，n_trials 用 30~40，单测秒级。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.adaptive.signal_gate import VERDICT_BELOW_GATE, VERDICT_EDGE  # noqa: E402
from src.core.self_learn_guidance.constants import FDR_ALPHA, N_PERM_MIN  # noqa: E402
from src.core.self_learn_guidance.noninferiority_gate import (  # noqa: E402
    CLAIM_NON_INFERIORITY,
    DEFAULT_MARGIN,
    VERDICT_NON_INFERIOR,
    adjudicate_claim,
    adjudicate_non_inferiority,
    calibrate_gate_null,
    family_alpha,
    gate_governance_rules,
)

SEED = 20260922
N_PERM_T = 200
N_T = 200
TRIALS_T = 40


def _make_rules() -> list[dict]:
    return [
        {"rule_id": "PR-R1-x", "gate": {"verdict": "BELOW_GATE"}, "applied": False},
        {"rule_id": "PR-R2-y", "gate": {"verdict": "BELOW_GATE"}, "applied": False},
        {"rule_id": "PR-R3-z", "gate": {"verdict": "BELOW_GATE"}, "applied": False},
    ]


# ---------------------------------------------------------------------------
# 1. 零效应：优效门「锁住」是正确行为
# ---------------------------------------------------------------------------
def test_true_effect_zero_superiority_rate_near_alpha():
    res = calibrate_gate_null(
        n_trials=TRIALS_T, n=N_T, sigma=0.05, true_effect=0.0,
        n_perm=N_PERM_T, seed=SEED, margin=DEFAULT_MARGIN,
    )
    # 通过率不得显著超 alpha（否则闸门偏松 = 校准缺陷）
    assert res["edge_rate"] <= res["band_high"] + 0.05
    # 且必然远低于 0.5：真效应 0 时优效假设恒不为真
    assert res["edge_rate"] < 0.5
    assert res["gate_health"] in (
        "calibrated", "conservative", "anti_conservative",
        "structurally_unreachable", "not_applicable_effect_nonzero",
    )
    assert res["metric_meaning"] == "false_positive_rate"


def test_nonzero_effect_rate_is_power_not_false_positive():
    """真效应非 0 时通过率是检验功效，不得被误判为『闸门偏松』（anti_conservative）。"""
    res = calibrate_gate_null(
        n_trials=TRIALS_T, n=N_T, sigma=0.05, true_effect=+0.04,
        n_perm=N_PERM_T, seed=SEED, margin=DEFAULT_MARGIN,
    )
    assert res["gate_health"] == "not_applicable_effect_nonzero"
    assert res["metric_meaning"] == "power"
    assert res["edge_rate"] > 0.5  # 效应远强于噪声 -> 高功效（正确行为）


# ---------------------------------------------------------------------------
# 2. 零效应：非劣效门可达（治理类决策有合法通路）
# ---------------------------------------------------------------------------
def test_true_effect_zero_noninferiority_reachable():
    res = calibrate_gate_null(
        n_trials=TRIALS_T, n=N_T, sigma=0.05, true_effect=0.0,
        n_perm=N_PERM_T, seed=SEED, margin=DEFAULT_MARGIN,
    )
    assert res["ni_pass_rate"] >= 0.8, (
        "真效应 0 时非劣效门应可达（0 > -margin 恒真），实测通过率="
        f"{res['ni_pass_rate']:.3f}"
    )
    # 关键对照：非劣效通过率必须显著高于优效通过率
    assert res["ni_pass_rate"] > res["edge_rate"]


# ---------------------------------------------------------------------------
# 3. 真劣化：非劣效门必须拦截
# ---------------------------------------------------------------------------
def test_true_degradation_rejected():
    res = calibrate_gate_null(
        n_trials=TRIALS_T, n=N_T, sigma=0.05, true_effect=-2 * DEFAULT_MARGIN,
        n_perm=N_PERM_T, seed=SEED, margin=DEFAULT_MARGIN,
    )
    assert res["ni_pass_rate"] <= 0.2, (
        "真劣化超过 margin 时非劣效门应大量拒绝，实测通过率="
        f"{res['ni_pass_rate']:.3f}"
    )


# ---------------------------------------------------------------------------
# 4. margin 单调性：界越宽越易通过（确定性构造，不依赖随机）
# ---------------------------------------------------------------------------
def test_margin_monotonic():
    # 均值 -0.0333 的固定差值：margin=0.02 -> 平移后仍为负（不通过）；
    # margin=0.10 -> 平移后为正且效应远强于噪声（通过）
    paired = [-0.05] * 40 + [0.0] * 20
    bt_small = {"paired_diffs": paired, "n_perm": 300, "seed": SEED, "n": len(paired)}
    v_small, ev_small = adjudicate_non_inferiority(bt_small, margin=0.02)
    v_large, ev_large = adjudicate_non_inferiority(bt_small, margin=0.10)

    assert v_small == VERDICT_BELOW_GATE
    assert v_large == VERDICT_NON_INFERIOR
    assert ev_large["p_non_inferiority"] <= ev_small["p_non_inferiority"]
    assert ev_large["margin"] == pytest.approx(0.10)
    assert ev_small["margin"] == pytest.approx(0.02)


# ---------------------------------------------------------------------------
# 5. 样本不足：不放行，但键齐全
# ---------------------------------------------------------------------------
def test_insufficient_sample_still_below_gate_and_keys_complete():
    bt = {"paired_diffs": [0.01] * 10, "n_perm": N_PERM_MIN, "seed": SEED, "n": 10}
    verdict, ev = adjudicate_non_inferiority(bt, margin=DEFAULT_MARGIN)
    assert verdict == VERDICT_BELOW_GATE
    assert ev["insufficient_sample"] is True
    for key in ("paired_diff", "p_perm", "fdr_q", "n", "n_perm", "seed"):
        assert key in ev
    for key in ("claim_type", "margin", "alpha", "p_non_inferiority",
                "shifted_stat", "superiority_gate_verdict"):
        assert key in ev, f"样本不足时 evidence 仍须含 {key}"
    assert ev["claim_type"] == CLAIM_NON_INFERIORITY


# ---------------------------------------------------------------------------
# 6. 路由
# ---------------------------------------------------------------------------
def test_claim_routing():
    paired = [-0.05] * 40 + [0.0] * 20
    bt_default = {"paired_diffs": paired, "n_perm": 300, "seed": SEED, "n": len(paired)}
    v1, ev1 = adjudicate_claim(bt_default)
    assert v1 in (VERDICT_BELOW_GATE, VERDICT_EDGE)
    assert "p_non_inferiority" not in ev1

    bt_ni = dict(bt_default, claim_type=CLAIM_NON_INFERIORITY, margin=0.10)
    v2, ev2 = adjudicate_claim(bt_ni)
    assert v2 in (VERDICT_NON_INFERIOR, VERDICT_BELOW_GATE)
    assert "p_non_inferiority" in ev2
    assert ev2["claim_type"] == CLAIM_NON_INFERIORITY


# ---------------------------------------------------------------------------
# 7. 禁用键（SG-08）
# ---------------------------------------------------------------------------
def test_evidence_has_no_forbidden_keys():
    paired = [0.001 * (i % 7) for i in range(80)]
    bt = {"paired_diffs": paired, "n_perm": N_PERM_MIN, "seed": SEED, "n": len(paired)}
    _, ev = adjudicate_non_inferiority(bt, margin=DEFAULT_MARGIN)
    for bad in ("is_noise", "falsified"):
        assert bad not in ev


# ---------------------------------------------------------------------------
# 8. p 值边界（+1 平滑保证非零）
# ---------------------------------------------------------------------------
def test_p_value_bounds():
    paired = [-0.05] * 40 + [0.0] * 20
    bt = {"paired_diffs": paired, "n_perm": 300, "seed": SEED, "n": len(paired)}
    for m in (0.02, 0.05, 0.10):
        _, ev = adjudicate_non_inferiority(bt, margin=m)
        p = ev["p_non_inferiority"]
        assert p is not None
        assert 0.0 < p <= 1.0


# ---------------------------------------------------------------------------
# 9. 族内 Bonferroni
# ---------------------------------------------------------------------------
def test_family_alpha():
    assert family_alpha(FDR_ALPHA, 3) == pytest.approx(FDR_ALPHA / 3)
    assert family_alpha(FDR_ALPHA, 1) == pytest.approx(FDR_ALPHA)
    assert family_alpha(FDR_ALPHA, 0) == pytest.approx(FDR_ALPHA)
    assert family_alpha(FDR_ALPHA, -5) == pytest.approx(FDR_ALPHA)


# ---------------------------------------------------------------------------
# 10. 治理卡：无配对数据时诚实不放行 + 入参不被修改
# ---------------------------------------------------------------------------
def test_gate_governance_rules_no_backtest_is_honest():
    rules = _make_rules()
    snapshot = [dict(r) for r in rules]
    out = gate_governance_rules(rules, backtests=None)
    assert len(out) == 3
    for r in out:
        gate = r["gate"]
        assert gate["insufficient_sample"] is True
        assert gate["verdict"] == VERDICT_BELOW_GATE
        assert gate["p_non_inferiority"] is None
        assert r["applied"] is False
        assert gate["applied"] is False
        assert gate["claim_type"] == CLAIM_NON_INFERIORITY
    # 深拷贝：入参未被改动
    for orig, new in zip(snapshot, rules):
        assert orig == new


# ---------------------------------------------------------------------------
# 11. 治理卡：有零效应配对数据时可达 + 族内 alpha 生效
# ---------------------------------------------------------------------------
def test_gate_governance_rules_family_alpha_applied():
    rules = _make_rules()
    bt = {
        "paired_diffs": [0.0] * N_T,  # 真效应恰为 0 的极端情形
        "n_perm": 300,
        "seed": SEED,
        "n": N_T,
    }
    out = gate_governance_rules(rules, backtests={"PR-R1-x": bt})
    assert out[0]["gate"]["alpha_eff"] == pytest.approx(FDR_ALPHA / 3)
    assert out[0]["gate"]["verdict"] == VERDICT_NON_INFERIOR
    assert out[0]["applied"] is False  # 影子纪律：即便通过也不落地
    # 未提供配对数据的其余卡仍为不放行
    assert out[1]["gate"]["verdict"] == VERDICT_BELOW_GATE
    assert out[2]["gate"]["verdict"] == VERDICT_BELOW_GATE
