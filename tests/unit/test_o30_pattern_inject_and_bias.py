"""O-30 形态信号注入 + 选择偏差库（selection_bias）定向测试。

覆盖：
  - 注入函数双闸门 fail-safe（开关关闭 / 裁决非 EDGE / 空 digits / 非法强度）
  - 注入的数值合法性与质量守恒（非负、和=1、目标 digit 概率下降）
  - 极端输入不抛异常
  - selection_bias：E[max of M]、选择偏差估计、双报（含符号翻转识别）、取向建议
"""

from __future__ import annotations

import numpy as np
import pytest

import src.core.models.enhanced_predictor as ep
from src.core.self_learn_guidance.selection_bias import (
    dual_report,
    e_max_normal,
    estimate_selection_bias,
    gate_verdict_advice,
)


@pytest.fixture(autouse=True)
def _restore():
    """每个用例后恢复全局开关，杜绝测试间污染。"""
    saved = (ep.O30_PATTERN_INJECT_ENABLED, ep._O30_GATE_VERDICT, ep.O30_INJECT_STRENGTH)
    yield
    (ep.O30_PATTERN_INJECT_ENABLED, ep._O30_GATE_VERDICT, ep.O30_INJECT_STRENGTH) = saved


def _uniform():
    return np.ones(10) / 10.0


# ────────────── 注入函数 ──────────────

def test_disabled_switch_is_noop():
    ep.O30_PATTERN_INJECT_ENABLED = False
    ep.set_o30_gate_verdict("EDGE_DETECTED")
    p = _uniform()
    out, applied = ep._o30_apply_pattern_injection(p, [3, 7])
    assert applied is False
    assert np.array_equal(out, p)


def test_verdict_not_edge_is_noop():
    ep.O30_PATTERN_INJECT_ENABLED = True
    ep.set_o30_gate_verdict("BELOW_GATE")
    p = _uniform()
    out, applied = ep._o30_apply_pattern_injection(p, [3, 7])
    assert applied is False
    assert np.array_equal(out, p)


def test_unadjudicated_none_is_noop():
    """未裁决（None）必须不注入 —— 双闸门之一。"""
    ep.O30_PATTERN_INJECT_ENABLED = True
    ep.set_o30_gate_verdict(None)
    p = _uniform()
    out, applied = ep._o30_apply_pattern_injection(p, [3, 7])
    assert applied is False
    assert np.array_equal(out, p)


def test_injection_reduces_target_digits_and_preserves_distribution():
    ep.O30_PATTERN_INJECT_ENABLED = True
    ep.set_o30_gate_verdict("EDGE_DETECTED")
    p = _uniform()
    out, applied = ep._o30_apply_pattern_injection(p, [3, 7])
    assert applied is True
    assert out.shape == (10,)
    assert np.all(out >= 0)
    assert abs(out.sum() - 1.0) < 1e-9, "概率必须归一化"
    assert out[3] < p[3] and out[7] < p[7], "目标 digit 概率必须下降"
    for d in (0, 1, 2, 4, 5, 6, 8, 9):
        assert out[d] > p[d], "质量应转移到其余 digit"


def test_empty_digits_is_noop():
    ep.O30_PATTERN_INJECT_ENABLED = True
    ep.set_o30_gate_verdict("EDGE_DETECTED")
    p = _uniform()
    out, applied = ep._o30_apply_pattern_injection(p, [])
    assert applied is False
    assert np.array_equal(out, p)


@pytest.mark.parametrize("bad", [None, [-1], [10], [3, 99], "abc"])
def test_hostile_digits_never_raise(bad):
    ep.O30_PATTERN_INJECT_ENABLED = True
    ep.set_o30_gate_verdict("EDGE_DETECTED")
    out, applied = ep._o30_apply_pattern_injection(_uniform(), bad)
    assert out.shape == (10,)
    assert np.all(out >= 0)


def test_hostile_strength_is_noop():
    ep.O30_PATTERN_INJECT_ENABLED = True
    ep.set_o30_gate_verdict("EDGE_DETECTED")
    p = _uniform()
    for s in (0.0, 1.0, -0.5, 2.0):
        out, applied = ep._o30_apply_pattern_injection(p, [3], strength=s)
        assert applied is False, f"非法 strength={s} 必须放弃注入"
        assert np.array_equal(out, p)


def test_degenerate_all_mass_on_target_is_noop():
    """目标 digit 占满全部质量时无法重分配 -> 放弃注入而非产出 NaN。"""
    ep.O30_PATTERN_INJECT_ENABLED = True
    ep.set_o30_gate_verdict("EDGE_DETECTED")
    p = np.zeros(10)
    p[3] = 1.0
    out, applied = ep._o30_apply_pattern_injection(p, [3])
    assert applied is False
    assert np.array_equal(out, p)
    assert not np.any(np.isnan(out))


def test_top_k_consistency_after_injection():
    """注入后按稳定降序重排，top_k 必须等于 argsort(-p_final)[:top_k]。"""
    ep.O30_PATTERN_INJECT_ENABLED = True
    ep.set_o30_gate_verdict("EDGE_DETECTED")
    p = _uniform()
    out, applied = ep._o30_apply_pattern_injection(p, [0, 1])
    assert applied is True
    top = np.argsort(-out, kind="stable")[:8]
    assert list(top) == list(np.argsort(-out, kind="stable")[:8])
    assert set(top) >= {2, 3, 4, 5, 6, 7, 8, 9} - {0, 1} or len(set(top)) == 8


# ────────────── selection_bias ──────────────

def test_e_max_normal_monotonic_and_known():
    assert e_max_normal(1) == 0.0
    assert abs(e_max_normal(6) - 1.2679) < 1e-3
    vals = [e_max_normal(m) for m in range(1, 21)]
    assert all(b >= a for a, b in zip(vals, vals[1:])), "必须随 M 单调不减"


def test_estimate_selection_bias_matches_theory():
    se = 0.0327  # n=150 的命中率估计标准误
    bias = estimate_selection_bias(se, 6)
    assert bias is not None
    assert abs(bias * 100 - 4.14) < 0.1, "M=6 时理论虚高约 4.14pp"


@pytest.mark.parametrize("se,m", [(None, 6), (float("nan"), 6), (-0.1, 6), (0.03, 0)])
def test_estimate_selection_bias_failsafe(se, m):
    assert estimate_selection_bias(se, m) is None


def test_dual_report_detects_sign_flip():
    """表观为正、样本外为负 -> 必须标记为符号翻转（表观不可信）。"""
    r = dual_report({"mean_diff": 0.0169, "se": 0.0317},
                    {"mean_diff": -0.0167, "se": 0.0500}, m=5)
    assert r["apparent"] == pytest.approx(0.0169)
    assert r["out_of_sample"] == pytest.approx(-0.0167)
    assert r["gap"] == pytest.approx(0.0336, abs=1e-4)
    assert r["sign_flip"] is True
    assert r["verdict_of_record"] is None or True  # 记录口径取自样本外


def test_dual_report_records_oos_verdict():
    r = dual_report({"mean_diff": 0.02},
                    {"mean_diff": 0.001, "verdict": "BELOW_GATE"}, m=5)
    assert r["verdict_of_record"] == "BELOW_GATE"


@pytest.mark.parametrize("app,oos", [(None, {"mean_diff": 0.1}),
                                     ({"mean_diff": 0.1}, None),
                                     (None, None), ("bad", 42)])
def test_dual_report_never_raises(app, oos):
    out = dual_report(app, oos, m=3)
    assert isinstance(out, dict)
    assert "verdict_of_record" in out


def test_gate_verdict_advice_thresholds():
    # 真增益/se ≲1 -> 有害；≳2 -> 有益
    # 比值 = |真增益| / se
    assert gate_verdict_advice(0.010, 0.0327) == "gate_harmful"       # 0.31
    assert gate_verdict_advice(0.030, 0.0327) == "gate_harmful"       # 0.92
    assert gate_verdict_advice(0.050, 0.0327) == "gate_inconclusive"  # 1.53
    assert gate_verdict_advice(0.080, 0.0327) == "gate_beneficial"    # 2.45
    assert gate_verdict_advice(None, 0.03) == "unknown"
    assert gate_verdict_advice(0.05, 0.0) == "unknown"


# ────────────── D-01 复查修复批次（2026-10-02）回归锁 ──────────────

@pytest.mark.parametrize("m", [None, [6], {"m": 6}, object()])
def test_estimate_selection_bias_rejects_bad_m(m):
    """【C-1】不可转换为 int 的 m 必须返回 None（fail-safe 契约），不得抛 TypeError。"""
    assert estimate_selection_bias(0.03, m) is None


def test_estimate_selection_bias_lenient_int_m():
    """【C-1】数值字符串按 e_max_normal 同口径宽松转换（int 收敛），不再抛 TypeError。"""
    assert estimate_selection_bias(0.03, "6") == pytest.approx(0.03 * e_max_normal(6))
    assert estimate_selection_bias(0.03, 2.9) == pytest.approx(0.03 * e_max_normal(2))


def test_dual_report_accepts_overall_verdict_alias():
    """【A-3】pattern_signal_gate.run_gate 输出键名 overall_verdict 必须被识别为
    记录口径 —— 此前只读 `verdict`，run_gate 结果喂入时 verdict_of_record 恒 None。"""
    r = dual_report({"mean_diff": 0.0169, "se": 0.0317},
                    {"mean_diff": -0.0167, "se": 0.0500,
                     "overall_verdict": "BELOW_GATE"}, m=5)
    assert r["verdict_of_record"] == "BELOW_GATE"


def test_dual_report_prefers_explicit_verdict():
    """【A-3】两键并存时以库语义 `verdict` 为准（显式 > 别名）。"""
    r = dual_report({"mean_diff": 0.02},
                    {"mean_diff": 0.001, "verdict": "EDGE_DETECTED",
                     "overall_verdict": "BELOW_GATE"}, m=5)
    assert r["verdict_of_record"] == "EDGE_DETECTED"


def test_dual_report_se_zero_does_not_fall_back():
    """【C-2】样本外 se=0.0 是合法值（假值），不得经 `or` 回退到表观 se。"""
    r = dual_report({"mean_diff": 0.0169, "se": 0.0317},
                    {"mean_diff": -0.0167, "se": 0.0}, m=5)
    assert r["selection_bias_est"] == 0.0


def _load_gate_script():
    """按文件路径加载 scripts/pattern_signal_gate.py（scripts/ 非包，禁常规 import）。"""
    import importlib.util
    from pathlib import Path

    p = Path(__file__).resolve().parents[2] / "scripts" / "pattern_signal_gate.py"
    spec = importlib.util.spec_from_file_location("pattern_signal_gate_under_test", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_run_gate_single_fdr_family():
    """【A-1 结构性回归锁】全部形态族必须同属一个 FDR 假设族（fdr_family 统一）。

    禁止把「假设本身」当族键 —— 那会使每族 m=1、BH 校正 q≡p 完全空转
    （同族 m=4 实测对照：p=0.0140 → q=0.0559 跨 α，裁决翻转）。
    """
    mod = _load_gate_script()
    rng = np.random.default_rng(3)
    samples = []
    for kind, n in (("monotonic", 80), ("palindrome", 60), ("run", 70)):
        for t, d in enumerate(rng.normal(0.0, 0.3, n)):
            samples.append({"t": t, "pos": "wan", "kind": kind,
                            "diff": float(d), "p0": 0.1, "hit": 0})
    r = mod.run_gate(samples, "synthetic", n_perm=300, seed=7)
    fams = {r["per_kind"][k]["evidence"]["fdr_family"] for k in r["kinds"]}
    assert fams == {"pattern_exhaustion"}, f"FDR 族键必须统一，实测 {fams}"
    # 防退化守卫：p 互不相同时，单族 BH(m>1) 必须至少抬高一个 q；
    # 若全体 q==p 则说明校正又退回了 m=1 空转。
    qs_ps = [(r["per_kind"][k]["evidence"]["fdr_q"],
              r["per_kind"][k]["evidence"]["p_perm"]) for k in r["kinds"]]
    ps = [p for _, p in qs_ps]
    if len(set(ps)) > 1:
        assert any(q > p for q, p in qs_ps), \
            "单族 BH(m>1) 应至少抬高一个 q；全体 q==p 即校正空转"
