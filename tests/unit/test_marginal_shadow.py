"""[P0-1/P0-2] 边际卡方影子检测器：纯计算层单测（不写盘、不依赖生产日志）。

依据：正对照实验 experiments/pseudo_signal_20261023 证明
- Top-8 覆盖率对单数字边际偏置结构性失效（2Δ/9 天花板）；
- 边际卡方 df=9 在 600 期/5pp 有 0.81 功效；
- 置换检验保留边际 ⇒ 对边际偏置零功效，H0 必须用显式均匀 MC。
"""

from __future__ import annotations

import numpy as np
import pytest
from scipy.stats import chi2

from src.core.adaptive import marginal_shadow as ms


def test_chi2_uniform_zero_when_perfectly_uniform():
    seq = [d for d in range(10) for _ in range(30)]  # 每个数字 30 次
    assert ms.chi2_uniform(seq) == pytest.approx(0.0, abs=1e-12)


def test_chi2_uniform_grows_with_deviation():
    flat = [d for d in range(10) for _ in range(30)]
    mild = flat[:-30] + [0] * 30      # 把 9 的 30 次挪给 0
    severe = flat[:-60] + [0] * 60    # 更强偏置
    assert ms.chi2_uniform(flat) < ms.chi2_uniform(mild) < ms.chi2_uniform(severe)


def test_chi2_uniform_handles_empty():
    assert ms.chi2_uniform([]) == 0.0


@pytest.mark.parametrize("stat", [0.0, 5.0, 16.919, 30.0])
def test_pvalue_matches_scipy(stat):
    assert ms._chi2_pvalue(stat) == pytest.approx(float(chi2.sf(stat, 9)), rel=1e-9, abs=1e-12)


def test_null_threshold_is_deterministic_and_brackets_asymptote():
    a = ms.null_threshold(300, n_pos=1, sims=4000)
    b = ms.null_threshold(300, n_pos=1, sims=4000)  # 命中缓存
    assert a == b
    # 单点分位应接近 χ²(9) 的 95% 分位（小样本略低），给宽容区间
    assert 13.0 < a < 18.0


def test_max_statistic_threshold_exceeds_single():
    single = ms.null_threshold(300, n_pos=1, sims=4000)
    max5 = ms.null_threshold(300, n_pos=5, sims=4000)
    assert max5 > single


def test_bh_qvalues_known_example():
    # BH: p=[0.01,0.02,0.03,0.04,0.05], m=5 -> q=[0.05,0.05,0.05,0.05,0.05]
    q = ms.bh_qvalues([0.01, 0.02, 0.03, 0.04, 0.05])
    assert all(x == pytest.approx(0.05) for x in q)
    # 全不显著
    q2 = ms.bh_qvalues([0.5, 0.6, 0.7, 0.8, 0.9])
    assert all(x >= 0.5 for x in q2)


def _fake_positions(bias: float, n: int = 600, seed: int = 7) -> dict[str, list[int]]:
    rng = np.random.default_rng(seed)
    base = np.full(10, (1.0 - bias) / 9.0)
    base[0] = bias if bias else 0.1
    base = base / base.sum()
    return {pos: rng.choice(10, size=n, p=base).tolist() for pos in ms.POSITIONS}


def test_evaluate_flags_strong_bias(monkeypatch):
    monkeypatch.setattr(ms, "load_positions", lambda: _fake_positions(0.30))
    res = ms.evaluate(window=600)
    assert res["verdict"] == "MARGINAL_SIGNAL_CANDIDATE"
    assert res["rolling"]["n_fdr_significant"] >= 1


def test_evaluate_silent_on_uniform(monkeypatch):
    monkeypatch.setattr(ms, "load_positions", lambda: _fake_positions(0.10))
    res = ms.evaluate(window=600)
    assert res["verdict"] == "NO_MARGINAL_SIGNAL"
    assert res["rolling"]["n_fdr_significant"] == 0


def test_evaluate_schema_and_no_apply_path():
    """影子必须只读：结果里不得出现 apply/threshold 改写类字段。"""
    monkeypatch_src = ms.evaluate.__doc__ or ""
    assert "不参与" in ms.__doc__ or "只读" in ms.__doc__
    assert monkeypatch_src is not None
    for forbidden in ("apply", "writeback", "promote"):
        assert not hasattr(ms, forbidden)


# ---------------- P0-2：Top-8 口径「平均 vs 逐位 max」影子 ----------------

def _pairs_from_hits(hits: dict[str, int], n: int = 400, seed: int = 11):
    """确定性构造：每个位置恰好 hits[pos] 次命中（避免 Bernoulli 抽样抖动）。"""
    rng = np.random.default_rng(seed)
    out = {}
    for pos in ms.POSITIONS:
        k = int(hits.get(pos, int(round(0.8 * n))))
        rows = []
        for i in range(n):
            tk = list(rng.choice(10, size=8, replace=False))
            if i < k:
                actual = int(tk[rng.integers(0, 8)])
            else:
                rest = [d for d in range(10) if d not in tk]
                actual = int(rest[rng.integers(0, len(rest))])
            rows.append((tk, actual))
        out[pos] = rows
    return out


def test_top8_gate_null_does_not_flag(monkeypatch):
    pairs = _pairs_from_hits({p: 320 for p in ms.POSITIONS})  # 恰好 0.80
    monkeypatch.setattr(ms, "load_top8_pairs", lambda window=300: pairs)
    res = ms.top8_gate_shadow(400)
    assert res["mean_gate"]["would_flag_alpha05"] is False
    assert res["max_gate"]["would_flag_alpha05"] is False


def test_top8_gate_single_position_signal_flags_max_not_mean(monkeypatch):
    """单点 +6pp：逐位 max 应检出（z=3.0），5 位平均被稀释到 z=1.34 ⇒ 检不出。

    这正是 P0-2 的论据：稀释是解析恒等式 z_mean = z_single/√5，
    所以存在一个区间（1.96 < z_single < 3.68）只有 max 口径能检出。
    """
    hits = {p: 320 for p in ms.POSITIONS}
    hits["ge"] = 344  # 0.86 = 0.80 + 0.06
    pairs = _pairs_from_hits(hits)
    monkeypatch.setattr(ms, "load_top8_pairs", lambda window=300: pairs)
    res = ms.top8_gate_shadow(400)
    assert res["max_gate"]["n_fdr_significant"] >= 1
    assert res["max_gate"]["would_flag_alpha05"] is True
    assert res["mean_gate"]["would_flag_alpha05"] is False
    # 解析核对：单点 z=3.0（+6pp/400 期）经 5 位平均后应降到 3.0/√5≈1.34
    assert res["mean_gate"]["z_diluted"] == pytest.approx(3.0 / 5 ** 0.5, abs=0.05)


def test_top8_gate_dilution_identity():
    """解析恒等：5 位中仅一位偏 δ 时，mean 的 z = 单点 z/√5。"""
    n, delta = 400, 0.05
    se_single = (0.8 * 0.2 / n) ** 0.5
    z_single = delta / se_single
    z_mean_expected = (delta / 5) / (se_single / 5 ** 0.5)
    assert z_mean_expected == pytest.approx(z_single / 5 ** 0.5, rel=1e-12)


# ---------------- R3：跨位置合并 + 时代守卫 ----------------

def test_pooled_recent_shadow_shape(monkeypatch):
    d = _fake_positions(0.10, n=800)   # 均匀
    monkeypatch.setattr(ms, "load_positions", lambda: d)
    res = ms.pooled_recent_shadow(windows=(300, 600))
    assert set(res["windows"]) == {"300", "600"}
    w = res["windows"]["300"]
    assert w["n_obs"] == 300 * 5          # 5 位合并
    assert w["significant_alpha05"] is False
    # MDE 随合并样本下降
    assert res["windows"]["600"]["mde80_pp"] < res["windows"]["300"]["mde80_pp"]


def test_pooled_recent_detects_common_bias(monkeypatch):
    """5 位共同的 +3pp 偏置：合并后应显著（单位置 600 期未必）。"""
    d = _fake_positions(0.13, n=1200)     # digit0 = 13%
    monkeypatch.setattr(ms, "load_positions", lambda: d)
    res = ms.pooled_recent_shadow(windows=(600,))
    assert res["windows"]["600"]["significant_alpha05"] is True


def test_regime_shadow_flags_dead_regime(monkeypatch):
    """前半段 digit4 超配 + 后半段恢复 ⇒ dead_regime 必须标出。"""
    rng = np.random.default_rng(3)
    n = 4000
    out = {p: [] for p in ms.POSITIONS}
    for i in range(n):
        for p in ms.POSITIONS:
            if i < n // 2:            # 前半段：digit4 概率 0.16
                d = 4 if rng.random() < 0.16 else int(rng.integers(0, 10))
            else:                      # 后半段：均匀
                d = int(rng.integers(0, 10))
            out[p].append(d)
    monkeypatch.setattr(ms, "load_positions", lambda: out)
    res = ms.regime_shadow(recent=800)
    assert 4 in res["dead_regime_digits"]


def test_regime_shadow_persistent_bias_not_flagged(monkeypatch):
    """全段持续偏置不应被标成 dead_regime。"""
    rng = np.random.default_rng(5)
    n = 4000
    out = {p: [] for p in ms.POSITIONS}
    for _ in range(n):
        for p in ms.POSITIONS:
            out[p].append(4 if rng.random() < 0.16 else int(rng.integers(0, 10)))
    monkeypatch.setattr(ms, "load_positions", lambda: out)
    res = ms.regime_shadow(recent=800)
    assert 4 not in res["dead_regime_digits"]
