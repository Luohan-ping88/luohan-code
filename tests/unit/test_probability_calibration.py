"""概率校准/收缩单测。"""

from __future__ import annotations

import numpy as np
import pytest

from src.core.models.probability_calibration import (
    apply_reference_shrinkage_per_position,
    apply_shrinkage_per_position,
    apply_temperature,
    apply_temperature_per_position,
    fit_reference_shrinkage,
    fit_reference_shrinkage_per_position,
    fit_shrinkage,
    fit_shrinkage_per_position,
    fit_temperature,
    fit_temperature_per_position,
    shrink_to_reference,
    shrink_to_uniform,
)


def _entropy(probs: np.ndarray) -> float:
    p = np.clip(probs, 1e-15, None)
    return float(-np.sum(p * np.log(p)))


def test_temperature_direction() -> None:
    probs = np.array([[0.7, 0.1, 0.05, 0.05, 0.02, 0.02, 0.02, 0.02, 0.01, 0.01]])
    hot = apply_temperature(probs, 0.5)
    smooth = apply_temperature(probs, 2.0)
    assert _entropy(hot) < _entropy(probs) < _entropy(smooth)
    assert np.allclose(hot.sum(axis=-1), 1.0)
    assert np.allclose(smooth.sum(axis=-1), 1.0)


def test_shrink_to_uniform() -> None:
    probs = np.array([[0.7, 0.1, 0.05, 0.05, 0.02, 0.02, 0.02, 0.02, 0.01, 0.01]])
    out = shrink_to_uniform(probs, 1.0)
    assert np.allclose(out, 0.1)
    same = shrink_to_uniform(probs, 0.0)
    assert np.allclose(same, probs)


def test_fit_temperature_on_overconfident_data() -> None:
    rng = np.random.default_rng(20261113)
    n = 500
    y = rng.integers(0, 10, size=n)
    probs = np.full((n, 10), 0.02)
    probs[np.arange(n), np.arange(n) % 10] = 0.82
    probs = probs / probs.sum(axis=1, keepdims=True)
    fitted = fit_temperature(probs, y)
    assert fitted["success"] is True
    assert fitted["temperature"] > 1.0
    assert fitted["n_observations"] == n


def test_fit_shrinkage_prefers_nonzero_for_overconfident_data() -> None:
    rng = np.random.default_rng(7)
    n = 300
    y = rng.integers(0, 10, size=n)
    probs = np.full((n, 10), 0.02)
    probs[np.arange(n), np.arange(n) % 10] = 0.82
    probs = probs / probs.sum(axis=1, keepdims=True)
    fitted = fit_shrinkage(probs, y)
    assert 0.0 < fitted["lam"] <= 1.0


def test_per_position_temperature_shapes() -> None:
    rng = np.random.default_rng(11)
    probs = rng.dirichlet(np.ones(10), size=(20, 5))
    y = rng.integers(0, 10, size=(20, 5))
    fits = fit_temperature_per_position(probs, y)
    assert len(fits) == 5
    temperatures = [f["temperature"] for f in fits]
    out = apply_temperature_per_position(probs, temperatures)
    assert out.shape == probs.shape
    assert np.allclose(out.sum(axis=-1), 1.0)


def test_per_position_shrinkage_shapes() -> None:
    rng = np.random.default_rng(13)
    probs = rng.dirichlet(np.ones(10), size=(20, 5))
    y = rng.integers(0, 10, size=(20, 5))
    fits = fit_shrinkage_per_position(probs, y)
    assert len(fits) == 5
    lams = [f["lam"] for f in fits]
    out = apply_shrinkage_per_position(probs, lams)
    assert out.shape == probs.shape
    assert np.allclose(out.sum(axis=-1), 1.0)


def test_reference_shrinkage_to_frequency() -> None:
    probs = np.full((3, 5, 10), 0.1)
    reference = np.full((3, 5, 10), 0.1)
    reference[..., 0] = 0.19
    reference[..., 1:] = 0.09
    reference = reference / reference.sum(axis=-1, keepdims=True)
    out = shrink_to_reference(probs, reference, 1.0)
    assert np.allclose(out, reference)
    assert np.allclose(out.sum(axis=-1), 1.0)

    y = np.zeros((3, 5), dtype=int)
    fit = fit_reference_shrinkage(probs, reference, y)
    assert 0.0 <= fit["lam"] <= 1.0

    per_pos = fit_reference_shrinkage_per_position(probs, reference, y)
    assert len(per_pos) == 5
    out_pos = apply_reference_shrinkage_per_position(
        probs, reference, [f["lam"] for f in per_pos]
    )
    assert out_pos.shape == probs.shape
    assert np.allclose(out_pos.sum(axis=-1), 1.0)

    # 2D reference（n_positions,10）也应按位置生效
    ref_2d = reference[0]
    per_pos_2d = fit_reference_shrinkage_per_position(probs, ref_2d, y)
    assert len(per_pos_2d) == 5
    out_2d = apply_reference_shrinkage_per_position(
        probs, ref_2d, [f["lam"] for f in per_pos_2d]
    )
    assert out_2d.shape == probs.shape


def test_invalid_inputs_raise() -> None:
    with pytest.raises(ValueError):
        apply_temperature(np.full((2, 9), 0.1), 1.0)
    with pytest.raises(ValueError):
        apply_temperature(np.full((2, 10), 0.1), 0.0)
    with pytest.raises(ValueError):
        shrink_to_uniform(np.full((2, 10), 0.1), float("nan"))
