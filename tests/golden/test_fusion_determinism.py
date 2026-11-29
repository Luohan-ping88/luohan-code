"""融合关键纯函数的确定性/契约测试（黄金回放的最小核心）。"""

from __future__ import annotations

import numpy as np
import pytest

from src.core.models.enhanced_predictor import EnhancedPL5Predictor


@pytest.fixture(scope="module")
def predictor() -> EnhancedPL5Predictor:
    return EnhancedPL5Predictor()


def test_contract_weights_alias_and_normalization(predictor: EnhancedPL5Predictor) -> None:
    raw = {"stacking": 0.4, "hmm": 0.15, "copula": 0.25, "bayesian": 0.2}
    weights = predictor._coerce_contract_weights(raw)
    assert tuple(weights) == EnhancedPL5Predictor._CONTRACT_6
    assert sum(weights.values()) == pytest.approx(1.0)
    assert weights["bsts"] > 0.0


def test_top_k_voting_is_deterministic(predictor: EnhancedPL5Predictor) -> None:
    probs = [
        np.array([0.30, 0.20, 0.15, 0.10, 0.08, 0.06, 0.04, 0.03, 0.02, 0.02]),
        np.array([0.28, 0.22, 0.14, 0.11, 0.08, 0.06, 0.04, 0.03, 0.02, 0.02]),
        np.array([0.26, 0.24, 0.13, 0.11, 0.09, 0.06, 0.04, 0.03, 0.02, 0.02]),
        np.array([0.25, 0.25, 0.13, 0.11, 0.09, 0.06, 0.04, 0.03, 0.02, 0.02]),
        np.array([0.24, 0.26, 0.13, 0.11, 0.09, 0.06, 0.04, 0.03, 0.02, 0.02]),
        np.array([0.23, 0.27, 0.13, 0.11, 0.09, 0.06, 0.04, 0.03, 0.02, 0.02]),
    ]
    for p in probs:
        p /= p.sum()
    weights = np.array([0.25, 0.15, 0.15, 0.10, 0.15, 0.20])
    first = predictor._top_k_voting(probs, weights, top_k=10)
    second = predictor._top_k_voting(probs, weights, top_k=10)
    assert np.array_equal(first, second)
    assert np.allclose(first.sum(), 1.0)


def test_temperature_endpoints(predictor: EnhancedPL5Predictor) -> None:
    onehot = np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    uniform = np.full(10, 0.1)
    assert predictor._compute_temperature(onehot) == pytest.approx(0.5)
    assert predictor._compute_temperature(uniform) == pytest.approx(2.0)


def test_untrained_predict_is_deterministic_uniform(predictor: EnhancedPL5Predictor) -> None:
    predictor.is_trained = False
    result = predictor.predict(np.zeros(10), top_k=8)
    assert set(result) == {"wan", "qian", "bai", "shi", "ge"}
    for pos in result:
        assert result[pos]["top_k"] == list(range(8))
        assert result[pos]["fallback"] is True
    assert predictor.contract_failure is True
