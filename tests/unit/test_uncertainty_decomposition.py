# -*- coding: utf-8 -*-
"""T-11 不确定性三分量分解单元测试（第十一轮 P2-3 2026-12-03）。"""
import math

import numpy as np
import pytest

from src.core.models.uncertainty_decomposition import (
    decompose,
    from_record,
    summary_from_record,
    top1_agreement,
)


def _uniform(n=10):
    return [1.0 / n] * n


def _peaked(idx=0, peak=0.9, n=10):
    rest = (1.0 - peak) / (n - 1)
    p = [rest] * n
    p[idx] = peak
    return p


class TestTop1Agreement:
    def test_all_same(self):
        assert top1_agreement([3, 3, 3, 3, 3, 3], 6) == pytest.approx(1.0)

    def test_split(self):
        assert top1_agreement([1, 1, 1, 2, 2, 2], 6) == pytest.approx(0.5)

    def test_empty(self):
        assert top1_agreement([], 6) == 0.0


class TestDecompose:
    def test_uniform_probs_max_aleatoric(self):
        d = decompose(_uniform(), top1s=[0] * 6)
        assert d["aleatoric"] == pytest.approx(1.0, abs=1e-6)
        assert d["epistemic"] == pytest.approx(0.0, abs=1e-6)
        # 均匀分布：top-8 只覆盖 0.8 质量 → 漏选风险 0.2
        assert d["boundary_risk"] == pytest.approx(0.2, abs=1e-6)
        assert d["boundary_margin"] == pytest.approx(0.0, abs=1e-6)
        assert d["model_agreement"] == pytest.approx(1.0)
        assert d["n_models"] == 6
        assert d["top_k"] == 8

    def test_peaked_probs_low_aleatoric_low_boundary_risk(self):
        d = decompose(_peaked(0, 0.9), top1s=[0] * 6)
        assert d["aleatoric"] < 0.5
        # 0.9 + 7×(0.1/9) ≈ 0.978 → 漏选风险 ≈ 0.022
        assert d["boundary_risk"] < 0.05
        assert d["epistemic"] == pytest.approx(0.0, abs=1e-6)

    def test_model_disagreement_raises_epistemic(self):
        d = decompose(_uniform(), top1s=list(range(6)))
        assert d["epistemic"] == pytest.approx(1.0, abs=1e-6)
        assert d["model_agreement"] == pytest.approx(1.0 / 6.0, abs=1e-6)

    def test_boundary_risk_is_outside_mass(self):
        # 前 8 名各 0.12（合计 0.96），第 9/10 名各 0.02 → 漏选风险 0.04
        p = [0.12] * 8 + [0.02] * 2
        d = decompose(p)
        assert d["boundary_risk"] == pytest.approx(0.04, abs=1e-9)
        assert d["boundary_margin"] == pytest.approx(0.10, abs=1e-9)

    def test_combined_is_mean_of_aleatoric_and_boundary(self):
        # epistemic 仅诊断，不并入 combined
        d = decompose(_peaked(0, 0.7), top1s=list(range(6)))
        assert d["epistemic"] is not None and d["epistemic"] > 0.5
        assert d["combined"] == pytest.approx(
            (d["aleatoric"] + d["boundary_risk"]) / 2.0, abs=1e-6
        )

    def test_without_top1s_epistemic_is_none(self):
        d = decompose(_uniform(), top1s=None)
        assert d["epistemic"] is None
        assert d["model_agreement"] is None
        assert d["n_models"] == 0

    def test_unnormalized_input_is_normalized(self):
        p = [2.0] * 5 + [0.0] * 5
        d = decompose(p)
        assert d is not None
        assert d["aleatoric"] == pytest.approx(math.log(5) / math.log(10), abs=1e-6)

    @pytest.mark.parametrize("bad", [None, [], [0, 0, 0], [1.0, float("nan")], ["a", "b"]])
    def test_invalid_input_returns_none(self, bad):
        assert decompose(bad) is None

    def test_aleatoric_equals_legacy_uncertainty(self):
        # 等价性锚点：旧 uncertainty = entropy / ln(10)
        p = np.array([0.21, 0.17, 0.13, 0.12, 0.11, 0.10, 0.08, 0.05, 0.02, 0.01])
        p = p / p.sum()
        legacy = float(-(p * np.log(p)).sum() / np.log(10))
        d = decompose(p.tolist())
        assert d["aleatoric"] == pytest.approx(legacy, abs=1e-5)

    def test_output_values_bounded(self):
        for probs in (_uniform(), _peaked(0, 0.99), [0.5] + [0.5 / 9] * 9):
            d = decompose(probs, top1s=[0, 1, 2, 3, 4, 5])
            for key in ("aleatoric", "epistemic", "boundary_risk", "combined"):
                assert 0.0 <= d[key] <= 1.0, (key, d[key])


class TestRecordHelpers:
    def _record(self):
        return {
            "fused_probs": _uniform(),
            "model_top_k": {m: [i % 10] for i, m in enumerate(
                ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
            )},
        }

    def test_from_record_uses_fused_and_top1s(self):
        d = from_record(self._record())
        assert d is not None
        assert d["n_models"] == 6
        assert d["model_agreement"] == pytest.approx(1.0 / 6.0, abs=1e-6)

    def test_from_record_missing_fused_returns_none(self):
        assert from_record({"model_top_k": {}}) is None
        assert from_record(None) is None

    def test_summary_respects_disabled(self):
        rec = self._record()
        assert summary_from_record({"uncertainty_decomposition": {"enabled": False}}, rec) is None

    def test_summary_enabled_returns_dict(self):
        rec = self._record()
        out = summary_from_record({"uncertainty_decomposition": {"enabled": True, "top_k": 8}}, rec)
        assert out is not None and out["top_k"] == 8

    def test_summary_tolerates_bad_cfg(self):
        rec = self._record()
        assert summary_from_record(None, rec) is not None  # 默认开启
        assert summary_from_record({"uncertainty_decomposition": "oops"}, rec) is not None
