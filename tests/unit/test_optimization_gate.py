"""C 部分：optimization_gate 三道门单元测试。"""
import json

import numpy as np
import pytest

from src.core.evaluation.optimization_gate import (
    ABLedger,
    RolloutState,
    bh_fdr,
    evaluate_candidate,
    evaluate_multi,
    paired_permutation_test,
)


class TestPairedPermutation:
    def test_constant_improvement_tiny_p(self):
        rng = np.random.default_rng(1)
        base = rng.normal(size=50)
        cand = base + 1.0
        r = paired_permutation_test(base, cand, n_perm=2000, seed=1)
        assert r["obs_diff"] == pytest.approx(1.0, abs=1e-9)
        assert r["p_value"] <= 0.001

    def test_identical_scores_p_near_half(self):
        x = [0.3] * 30
        r = paired_permutation_test(x, x, n_perm=1000, seed=2)
        assert 0.2 < r["p_value"] <= 1.0

    def test_worse_candidate_large_p(self):
        rng = np.random.default_rng(3)
        base = rng.normal(size=40)
        r = paired_permutation_test(base, base - 0.5, n_perm=2000, seed=3)
        assert r["p_value"] > 0.9

    def test_length_mismatch_raises(self):
        with pytest.raises(ValueError):
            paired_permutation_test([1.0, 2.0], [1.0])


class TestBHFDR:
    def test_all_strong_signals_rejected(self):
        reject, qvals = bh_fdr([0.005, 0.01, 0.03, 0.04], q=0.05)
        assert reject == [True, True, True, True]

    def test_mixed(self):
        reject, qvals = bh_fdr([0.01, 0.4], q=0.05)
        assert reject == [True, False]
        assert qvals[0] <= 0.05 < qvals[1]

    def test_all_null_no_rejection(self):
        reject, _ = bh_fdr([0.5, 0.6, 0.7], q=0.05)
        assert reject == [False, False, False]


class TestEvaluateCandidate:
    def _baseline(self, n=60):
        return list(np.random.default_rng(7).normal(0.5, 0.1, size=n))

    def test_consistent_winner_passes_all_gates(self):
        base = self._baseline(60)
        rng = np.random.default_rng(8)
        cand = [b + 0.05 + rng.normal(0, 0.02) for b in base]
        d = evaluate_candidate("cand_v2", base, cand)
        assert d.passed, d.reasons
        assert d.permutation["passed"]
        assert d.out_of_sample["obs_diff"] > 0
        assert d.stability["passed"]

    def test_noise_candidate_fails_stability(self):
        base = self._baseline(60)
        rng = np.random.default_rng(9)
        cand = [b + rng.normal(0, 0.1) for b in base]     # 纯噪声
        d = evaluate_candidate("noise", base, cand)
        assert not d.passed
        assert any("置换门" in r or "稳定性门" in r or "样本外门" in r for r in d.reasons)

    def test_short_history_fails_stability(self):
        base = self._baseline(5)
        cand = [b + 0.1 for b in base]
        d = evaluate_candidate("short", base, cand)
        assert not d.stability["passed"]
        assert not d.passed

    def test_reasons_populated_on_failure(self):
        base = self._baseline(30)
        cand = [b - 0.2 for b in base]
        d = evaluate_candidate("bad", base, cand)
        assert d.reasons


class TestEvaluateMulti:
    def test_bh_recheck_flags_weak_candidate(self):
        rng = np.random.default_rng(10)
        base = list(rng.normal(0.5, 0.1, size=60))
        strong = [b + 0.08 + rng.normal(0, 0.02) for b in base]
        weak = [b + rng.normal(0, 0.1) for b in base]
        decisions = evaluate_multi(base, {"strong": strong, "weak": weak})
        assert decisions["strong"].passed
        assert not decisions["weak"].passed
        assert "bh_reject" in decisions["strong"].permutation
        assert "bh_q" in decisions["weak"].permutation


class TestLedgerAndRollout:
    def test_ledger_append_and_tail(self, tmp_path):
        ledger = ABLedger(tmp_path / "ab.jsonl")
        base = [0.5] * 30
        d = evaluate_candidate("x", base, [b + 0.1 for b in base])
        ledger.append(d, meta={"window": 30})
        rows = ledger.tail()
        assert len(rows) == 1
        assert rows[0]["candidate"] == "x"
        assert rows[0]["meta"]["window"] == 30

    def test_rollout_promote_rollback(self, tmp_path):
        rs = RolloutState(tmp_path / "rollout.json")
        rs.promote("V11-cand", note="过三道门")
        assert rs.load()["active_version"] == "V11-cand"
        rs.rollback("V10.0", note="回滚演练")
        d = rs.load()
        assert d["active_version"] == "V10.0"
        assert [h["action"] for h in d["history"]] == ["promote", "rollback"]
        assert not list(tmp_path.glob("*.tmp"))
