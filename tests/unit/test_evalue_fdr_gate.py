"""e-值 / e-BH / 流级门 的单元测试。

覆盖四类断言：
1. 裁剪与数值边界（NaN/inf、超大 |ΔNLL|、空序列）；
2. **H0 有效性**：零均值序列上 ``P(e ≥ 1/α) ≤ α``（Ville 界，任意停时）；
3. **相依下 FDR**：全部为真的 m 个强相依通道，e-BH 的经验 FDR ≤ α；
4. 过程结构：``ebh`` 的 k̂ 手算一致、``StreamGateLedger`` 的分配与门槛、
   ``run_gate`` 台账形状、``fdr_power`` 口径。

O-8 纪律：纯内存计算，不写 data/ models/ logs/。
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from src.core.evaluation import evalue_fdr_gate as ev


def test_clip_deltas_counts_and_drops_nonfinite():
    xs, clipped = ev.clip_deltas([0.5, -20.0, float("nan"), 20.0, float("inf"), -0.5], c=12.0)
    assert clipped == 2
    assert xs == [0.5, -12.0, 12.0, -0.5]


def test_log_evalue_empty_is_e_one():
    info = ev.log_evalue([])
    assert info["n"] == 0
    assert info["e"] == 1.0
    assert info["clip_events"] == 0


def test_log_evalue_grows_with_uniform_improvement():
    weak = [-0.05] * 400
    strong = [-0.5] * 400
    log_weak = ev.log_evalue(weak)["log_e"]
    log_strong = ev.log_evalue(strong)["log_e"]
    assert log_strong > log_weak
    # 400 期、δ=0.5 已足够把 e 值推过 1（Hoeffding 界保守，量级见理论文档 §4.3）
    assert log_strong > 0 > log_weak


def test_null_ville_bound_holds_on_zero_mean_stream():
    """H0（E[X]=0）下 e 值超阈值的频率必须 ≤ α —— 这是 e-值的全部意义。"""
    rng = np.random.default_rng(20261222)
    alpha = 0.05
    thr = 1.0 / alpha
    hits = 0
    reps = 300
    for _ in range(reps):
        # 对称零均值：均值恰好为 0，最贴近 H0 的边界情形
        xs = rng.normal(0.0, 0.6, size=120)
        if ev.log_evalue(xs)["e"] >= thr:
            hits += 1
    # Ville 界允许 ≤ 5%；有限抽样留一倍余量（二项尾部极紧）
    assert hits / reps <= 0.10, f"Type-I 膨胀: {hits}/{reps}"


def test_fixed_lambda_matches_closed_form():
    xs = [-0.3, -0.2, -0.1]
    lam, c = 0.05, 4.0
    expect = sum(lam * x - lam * lam * c * c / 8.0 for x in xs)
    assert math.isclose(ev.fixed_lambda_log_evalue(xs, c, lam), expect, rel_tol=1e-12)


def test_betting_lambda_is_predictable_and_finite():
    xs = [-0.2] * 50 + [0.3] * 50
    log_e = ev.betting_log_evalue(xs, c=8.0, kappa_max=4.0)
    assert math.isfinite(log_e)
    assert log_e > 0  # 前半段有真信号，e 值应显著为正


def test_stats_form_matches_sequence_form():
    """``(ΣΔNLL, n)`` 闭式必须与逐样本实现逐位一致（挖掘器只存一阶和）。"""
    rng = np.random.default_rng(3)
    xs = ev.clip_deltas(rng.normal(-0.1, 0.3, size=200))[0]
    seq = [ev.fixed_lambda_log_evalue([-d for d in xs], 8.0, float(k) / 64.0)
           for k in ev.DEFAULT_KAPPA_GRID]
    stats = ev.fixed_mixture_log_evalue_from_stats(float(np.sum(xs)), len(xs), c=8.0)
    assert math.isclose(ev._logmeanexp(seq), stats["log_e"], rel_tol=1e-12)


def test_ebh_hand_example():
    # m=4, α=0.05 → 门槛 m/(αk)：k=1→80, k=2→40, k=3→26.7, k=4→20
    res = ev.ebh([100.0, 50.0, 30.0, 5.0], alpha=0.05)
    assert res["k"] == 3
    assert res["rejected"] == [0, 1, 2]
    assert math.isclose(res["threshold"], 4.0 / (0.05 * 3))


def test_ebh_rejects_nothing_when_all_e_uninformative():
    assert ev.ebh([0.2, 0.3, 0.25], alpha=0.05)["rejected"] == []
    assert ev.ebh([], alpha=0.05)["rejected"] == []


def test_ebh_rejects_strong_signal_channel():
    """5000 期、δ=0.5 的真信号通道：e 值必须越过 m=30 时的首门槛 600。"""
    xs = [-0.5] * 5000
    e = ev.log_evalue(xs)["e"]
    assert e >= 30 / 0.05
    assert ev.ebh([e] + [1.0] * 29, alpha=0.05)["k"] >= 1


def test_ebh_fdr_under_arbitrary_dependence():
    """强相依（共享潜因子）+ 全零假设：e-BH 的经验 FDR 必须 ≤ α。

    这正是 BH 的软肋：通道共用同一串数字，PRDS 无法证明。
    全零下任何拒绝都是假发现 ⇒ FDR = P(k̂ > 0)。
    """
    rng = np.random.default_rng(7)
    m, n, reps, alpha = 30, 60, 120, 0.05
    rejected_batches = 0
    for _ in range(reps):
        latent = rng.normal(0.0, 0.4, size=n)          # 共享扰动 → 通道强正相关
        evals: list[float] = []
        for _j in range(m):
            noise = rng.normal(0.0, 0.4, size=n)       # 私有扰动
            xs = -(latent + noise)                     # X = −ΔNLL，H0 下均值为 0
            evals.append(ev.log_evalue(xs)["e"])
        if ev.ebh(evals, alpha=alpha)["k"] > 0:
            rejected_batches += 1
    assert rejected_batches / reps <= 2 * alpha, f"全零下拒绝批次过多: {rejected_batches}/{reps}"


def test_stream_ledger_allocation_sums_to_alpha():
    """Σ_t α_t = α·6/π²·Σ1/t² = α（万期截断的误差 < 1e-3）。"""
    gate = ev.StreamGateLedger(alpha=0.05)
    total = sum(gate.level(t, m=1) for t in range(1, 10001))
    assert math.isclose(total, 0.05, rel_tol=2e-3)


def test_stream_ledger_threshold_grows_and_judges():
    gate = ev.StreamGateLedger(alpha=0.05)
    assert gate.threshold(1, m=1) < gate.threshold(10, m=1) < gate.threshold(60, m=1)
    # t=1, m=1 → α_1 = 0.05·6/π² ≈ 0.0304 → 门槛 ≈ 32.9
    assert math.isclose(gate.threshold(1, m=1), 1.0 / (0.05 * 6 / math.pi**2), rel_tol=1e-12)
    out = gate.judge([100.0, 1.0, 1000.0], t=1)
    assert out["rejected"] == [0, 2]
    assert gate.judge([], t=3)["rejected"] == []


def test_run_gate_shape_and_clip_reporting():
    channels = [
        ("a", [-0.5] * 8000),   # 强增益
        ("b", [0.3] * 100),     # 无增益
        ("c", [20.0] * 100),    # 极端值必须被裁剪并计数
    ]
    out = ev.run_gate(channels, alpha=0.05, c=8.0)
    assert out["m"] == 3 and out["alpha"] == 0.05
    assert len(out["channels"]) == 3
    names = {c["channel"] for c in out["channels"]}
    assert names == {"a", "b", "c"}
    # c 通道的极端值必须被计为裁剪（可审计，不静默）
    clip_c = next(c for c in out["channels"] if c["channel"] == "c")
    assert clip_c["clip_events"] == 100
    e_a = next(c for c in out["channels"] if c["channel"] == "a")["e"]
    e_b = next(c for c in out["channels"] if c["channel"] == "b")["e"]
    assert e_a > e_b


def test_miner_shadow_block_is_additive_only():
    """挖掘器接入影子 e-BH 后：verdict/survivors 口径不变，只多一块台账。"""
    from src.core.evaluation import hypothesis_miner as hm

    rng = np.random.default_rng(11)
    n = 600
    df = pd.DataFrame(
        {
            "period": [f"2026{i:03d}" for i in range(n)],
            "wan": rng.integers(0, 10, n),
            "qian": rng.integers(0, 10, n),
            "bai": rng.integers(0, 10, n),
            "shi": rng.integers(0, 10, n),
            "ge": rng.integers(0, 10, n),
        }
    )
    rep = hm.mine(df, batch=0, batches=1)
    assert rep["verdict"] == "NO_SURVIVOR" and rep["survivors"] == []
    shadow = rep["ebh_shadow"]
    assert shadow["status"] == "OK"
    assert shadow["m"] == rep["n_tests"]
    assert shadow["stream_t"] == 1
    assert "stream_threshold" in shadow


def test_by_is_stricter_than_bh():
    pv = [0.001, 0.01, 0.02, 0.04, 0.5]
    assert ev.bh_rejections(pv, 0.05)["k"] >= ev.by_rejections(pv, 0.05)["k"]


def test_fdr_power_metrics():
    labels = [True, True, False, False]
    out = ev.fdr_power([0, 1, 2], labels)
    assert out["n_rej"] == 3
    assert out["n_false"] == 2
    assert math.isclose(out["fdp"], 2 / 3)
    assert math.isclose(out["power"], 0.5)  # 2 个真非空，命中 1 个
