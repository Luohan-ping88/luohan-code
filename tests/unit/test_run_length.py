"""[连续值边界] run-length 审计：分段、续接概率、零分布校准。

关键回归点（2026-10-23 实际踩过）：
`continuation()` 若把「0 段」与「1 段」混在一起统计，p0=0.5 时看不出问题，
p0=0.3/0.4 时会恒返回 0.5 —— 必须只统计 value==1 的段。
"""

from __future__ import annotations

import numpy as np
import pytest

from src.core.analysis import run_length as rl


def test_run_lengths_basic():
    bits = np.array([1, 1, 0, 0, 0, 1, 0], dtype=np.int8)
    assert rl.run_lengths(bits) == [2, 3, 1, 1]
    assert rl.run_lengths(np.array([], dtype=np.int8)) == []


def test_run_lengths_all_same():
    assert rl.run_lengths(np.ones(10, dtype=np.int8)) == [10]


@pytest.mark.parametrize("p0", [0.5, 0.4, 0.3])
def test_continuation_matches_p0(p0):
    """续接概率必须回到 p0（无记忆），而不是恒 0.5。"""
    rng = np.random.default_rng(7)
    bits = (rng.random(200_000) < p0).astype(np.int8)
    st = rl.continuation(bits)
    for k in (1, 2, 3):
        succ, opp = st[k]
        assert opp > 500
        assert abs(succ / opp - p0) < 0.02


def test_continuation_ignores_zero_runs():
    """交替序列里 1 段从不续接；若把 0 段混入会得到 ~0.5 的错误值。"""
    bits = np.array([1, 0, 1, 0, 1, 0] * 50, dtype=np.int8)
    st = rl.continuation(bits)
    assert st[1][0] == 0          # 没有任何续接成功
    assert st[1][1] == 150        # 150 个「1 段」各一次机会（0 段不计）


def test_null_max_is_deterministic_and_grows_with_n():
    a = rl.null_max_dist(500, 0.5, sims=500)
    b = rl.null_max_dist(500, 0.5, sims=500)
    assert np.array_equal(a, b)
    q_small = np.quantile(rl.null_max_dist(500, 0.5, sims=500), 0.95)
    q_big = np.quantile(rl.null_max_dist(4000, 0.5, sims=500), 0.95)
    assert q_big > q_small


def test_audit_detects_impossible_streak(monkeypatch):
    """人为植入 40 连号：必须判 exceeds_null=True。"""
    n = 3000
    seq = list(np.random.default_rng(3).integers(0, 10, size=n))
    for i in range(1000, 1040):     # 40 个偶数 -> 40 连 parity_even
        seq[i] = 2
    monkeypatch.setattr(rl, "load_digits", lambda: {p: list(seq) for p in rl.POSITIONS})
    res = rl.audit(shapes=("parity_even",), positions=("wan",))
    item = res["items"]["parity_even:wan"]
    assert item["max_run"] >= 40
    assert item["exceeds_null"] is True


def test_audit_normal_series_not_flagged(monkeypatch):
    n = 3000
    seq = list(np.random.default_rng(5).integers(0, 10, size=n))
    monkeypatch.setattr(rl, "load_digits", lambda: {p: list(seq) for p in rl.POSITIONS})
    res = rl.audit(shapes=("parity_even",), positions=("wan",))
    item = res["items"]["parity_even:wan"]
    assert item["exceeds_null"] is False
    assert item["mean_run"] == pytest.approx(2.0, abs=0.15)


def test_probability_table_monotone():
    rows = rl.probability_table(0.5)
    ps = [r["p_run_ge_k"] for r in rows]
    assert all(ps[i] > ps[i + 1] for i in range(len(ps) - 1))
