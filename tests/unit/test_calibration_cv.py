"""归档数据集与校准 walk-forward 单测。"""

from __future__ import annotations

import numpy as np
import pytest

from scripts.experiments.run_calibration_cv import walk_forward
from scripts.experiments.run_champion_challenger import _decision
from src.core.evaluation.archive_dataset import (
    extract_archive_records,
    frequency_baseline,
    metrics,
    recency_frequency_baseline,
)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _record(period: int, digits: list[int], probs: list[float]) -> dict:
    return {
        "period": period,
        "reconciled": True,
        "actual": dict(zip(POSITIONS, digits)),
        "predictions": {
            pos: {"fused_probs": probs} for pos in POSITIONS
        },
    }


def test_extract_archive_records_skips_unreconciled() -> None:
    archive = {
        "2026001": _record(2026001, [0, 1, 2, 3, 4], [0.1] * 10),
        "2026002": {
            "period": 2026002,
            "reconciled": False,
            "actual": dict(zip(POSITIONS, [1, 2, 3, 4, 5])),
            "predictions": {pos: {"fused_probs": [0.1] * 10} for pos in POSITIONS},
        },
    }
    periods, P, Y, skipped = extract_archive_records(archive, k=8)
    assert periods == [2026001]
    assert P.shape == (1, 5, 10)
    assert Y.shape == (1, 5)
    assert skipped == 1


def test_frequency_baseline_uses_only_past() -> None:
    periods = [2026003]
    history_periods = np.array([2026001, 2026002, 2026003])
    history_digits = np.array([[0] * 5, [0] * 5, [9] * 5])
    P = frequency_baseline(periods, history_periods, history_digits)
    assert P.shape == (1, 5, 10)
    assert np.allclose(P.sum(axis=-1), 1.0)
    # 目标期 2026003 之前只有两期，且两期都是 0；digit 0 应最高
    assert np.argmax(P[0, 0]) == 0
    assert P[0, 0, 0] > P[0, 0, 9]


def test_recency_frequency_prefers_recent() -> None:
    periods = [2026100]
    history_periods = np.array([2026001, 2026099])
    history_digits = np.array([[0] * 5, [9] * 5])
    P = recency_frequency_baseline(
        periods, history_periods, history_digits, half_life=5.0, max_window=1000
    )
    assert P.shape == (1, 5, 10)
    assert np.allclose(P.sum(axis=-1), 1.0)
    assert P[0, 0, 9] > P[0, 0, 0]


def test_champion_decision_rules() -> None:
    win = {"mean_diff": -0.02, "ci95_low": -0.04, "ci95_high": -0.01, "n": 100, "n_boot": 10}
    lose = {"mean_diff": 0.02, "ci95_low": -0.01, "ci95_high": 0.04, "n": 100, "n_boot": 10}
    no = {"mean_diff": 0.0, "ci95_low": -0.01, "ci95_high": 0.01, "n": 100, "n_boot": 10}
    d = _decision(win, no, top8_freq=0.81, top8_uniform=0.80)
    assert d["promote_frequency"] is True
    assert d["verdict"] == "PROMOTE_FREQUENCY"
    d = _decision(lose, no, top8_freq=0.80, top8_uniform=0.80)
    assert d["promote_frequency"] is False
    assert d["verdict"] == "HOLD"


def test_metrics_on_uniform() -> None:
    P = np.full((2, 5, 10), 0.1)
    Y = np.zeros((2, 5), dtype=int)
    m = metrics(P, Y, k=8)
    assert m["n_observations"] == 10
    assert m["log_loss"] == pytest.approx(np.log(10.0))
    assert m["brier"] == pytest.approx(0.9)
    assert m["top8"] == pytest.approx(1.0)


def test_walk_forward_runs_and_reports_methods() -> None:
    rng = np.random.default_rng(20261113)
    P = rng.dirichlet(np.ones(10), size=(25, 5))
    Y = rng.integers(0, 10, size=(25, 5))
    P_freq = np.full_like(P, 0.1)
    out = walk_forward(P, Y, P_freq, min_train=15)
    assert out["protocol"]["n_test"] == 10
    assert "raw" in out["results"]
    assert "temp_global" in out["results"]
    assert "temp_shrink_position" in out["results"]
    assert "freq_blend_global" in out["results"]
    assert "freq_blend_position" in out["results"]
    assert out["results"]["raw"]["metrics"]["n_observations"] == 50
    assert out["results"]["temp_global"]["paired_vs_raw"] is not None
    assert set(out["per_position"]) == {
        "raw",
        "temp_position",
        "shrink_position",
        "temp_shrink_position",
        "freq_blend_position",
    }
