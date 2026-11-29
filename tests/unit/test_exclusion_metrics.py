"""排除集指标单测。"""

from __future__ import annotations

import numpy as np
import pytest

from src.core.evaluation.exclusion_metrics import (
    exclusion_metrics,
    summarize_by_position,
    summarize_exclusion,
)


def test_uniform_distribution_has_expected_mass_and_margin() -> None:
    probs = np.full((1, 10), 0.1)
    y = np.array([0])
    m = exclusion_metrics(probs, y, k=8)
    assert m["topk_hit"].tolist() == [1]
    assert m["rank"].tolist() == [0]
    assert m["excluded_mass"][0] == pytest.approx(0.2)
    assert m["margin"][0] == pytest.approx(0.0)
    assert m["excluded_actual_prob"][0] == pytest.approx(0.0)


def test_miss_is_captured_by_rank_and_excluded_mass() -> None:
    probs = np.array([[0.01, 0.19, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1]])
    y = np.array([0])
    m = exclusion_metrics(probs, y, k=8)
    assert int(m["topk_hit"][0]) == 0
    assert int(m["rank"][0]) == 9
    # Top-8 排除 digit 9(0.10) 与 digit 0(0.01)
    assert m["excluded_mass"][0] == pytest.approx(0.11)
    assert m["excluded_actual_prob"][0] == pytest.approx(0.01)
    assert m["excluded_set"][0].tolist() == [9, 0]


def test_summarize_exclusion_fields() -> None:
    probs = np.full((2, 10), 0.1)
    y = np.array([0, 1])
    s = summarize_exclusion(probs, y, k=8)
    assert s["n_observations"] == 2
    assert s["topk_hit_rate"] == pytest.approx(1.0)
    assert s["top1_rate"] == pytest.approx(0.5)
    assert s["top3_rate"] == pytest.approx(1.0)
    assert s["mean_excluded_mass"] == pytest.approx(0.2)
    assert s["mean_margin"] == pytest.approx(0.0)
    assert s["mean_actual_rank"] == pytest.approx(0.5)


def test_summarize_by_position() -> None:
    probs = np.full((3, 5, 10), 0.1)
    y = np.zeros((3, 5), dtype=int)
    out = summarize_by_position(probs, y, ["wan", "qian", "bai", "shi", "ge"])
    assert set(out) == {"wan", "qian", "bai", "shi", "ge"}
    assert out["wan"]["n_observations"] == 3


def test_empty_input_is_safe() -> None:
    probs = np.empty((0, 5, 10))
    y = np.empty((0, 5), dtype=int)
    s = summarize_exclusion(probs, y, k=8)
    assert s["n_observations"] == 0
    assert np.isnan(s["topk_hit_rate"])


def test_invalid_shapes_raise() -> None:
    with pytest.raises(ValueError):
        exclusion_metrics(np.full((2, 9), 0.1), np.zeros(2, dtype=int))
    with pytest.raises(ValueError):
        exclusion_metrics(np.full((2, 10), 0.1), np.zeros(3, dtype=int))
    with pytest.raises(ValueError):
        exclusion_metrics(np.full((2, 10), 0.1), np.zeros(2, dtype=int), k=10)
