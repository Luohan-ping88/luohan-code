"""位置级共振（v3）单测：枚举完备性、位置级唯一解、共振门槛、无前视、统计工具。"""

from __future__ import annotations

import numpy as np
import pytest

from src.core.hewei.params import params_from_mapping
from src.core.hewei.positional import (
    ComboSpec,
    bh_adjust,
    build_model,
    enumerate_combos,
    history_sum,
    metrics_by_position,
    random_controls_positional,
    roll_forward_positional,
    run_lengths,
    segment_peaks,
    tail_series,
    timeshift_control_positional,
    wilson_ci,
)
from tests.hewei_support import BASE_CONFIG, planted_periods


def _params(**overrides):
    cfg = {**BASE_CONFIG, **overrides}
    return params_from_mapping(cfg)


def _arrays(periods):
    digits = np.array([p.digits for p in periods], dtype=np.int16)
    issues = np.array([p.issue for p in periods], dtype=np.int64)
    return digits, issues


class TestEnumeration:
    def test_pool_is_exhaustive_per_target_position(self):
        combos = enumerate_combos(5)
        assert len(combos) == 1200
        per_pos = {p: [c for c in combos if c.target_position == p] for p in range(1, 6)}
        assert all(len(v) == 240 for v in per_pos.values())
        assert len({c.combo_id for c in combos}) == 1200

    def test_every_combo_has_exactly_one_unknown_term(self):
        for combo in enumerate_combos(5):
            assert combo.terms, "组合必须至少含一个历史项"
            assert all(offset >= 1 for offset, _pos in combo.terms), "历史项必须 offset≥1（已开奖）"
            assert 1 <= combo.target_position <= 5
            # 目标位只通过 target_position 进入，历史项不含 offset=0
            assert all(offset != 0 for offset, _p in combo.terms)

    def test_k1_and_k2_counts(self):
        combos = enumerate_combos(5)
        k1 = [c for c in combos if len(c.terms) == 1]
        k2 = [c for c in combos if len(c.terms) == 2]
        assert len(k1) == 5 * 15
        assert len(k2) == 5 * 225


class TestSeriesMath:
    def test_history_sum_and_tail_series(self):
        digits = np.array([[1, 2, 3, 4, 5], [6, 7, 8, 9, 0], [2, 2, 2, 2, 2]], dtype=np.int16)
        combo = ComboSpec("t", 2, ((1, 1),))  # 上期 P1
        hist = history_sum(digits, combo)
        assert hist[0] == -1  # 第 0 期缺历史
        assert hist[1] == 1   # 上期 P1=1
        assert hist[2] == 6   # 上上期 P1=6
        vals = tail_series(digits, combo)
        assert vals[1] == (1 + 7) % 10   # 本期 P2=7 + 历史 1
        assert vals[2] == (6 + 2) % 10
        assert vals[0] == -1

    def test_run_lengths_same(self):
        vals = np.array([3, 3, 3, 5, 3], dtype=np.int16)
        assert run_lengths(vals, "same").tolist() == [1, 2, 3, 1, 1]

    def test_run_lengths_up_down_no_wrap(self):
        up = np.array([7, 8, 9, 0, 1], dtype=np.int16)
        # 9→0 不回绕 ⇒ 第 3 期重新计数
        assert run_lengths(up, "up").tolist() == [1, 2, 3, 1, 2]
        down = np.array([2, 1, 0, 9], dtype=np.int16)
        assert run_lengths(down, "down").tolist() == [1, 2, 3, 1]

    def test_missing_history_breaks_chain(self):
        vals = np.array([4, 4, -1, 4, 4], dtype=np.int16)
        assert run_lengths(vals, "same").tolist() == [1, 2, 0, 1, 2]

    def test_segment_peaks_never_concatenate(self):
        vals = np.array([1, 1, 1, 2, 2, 3], dtype=np.int16)
        cut, peaks, active = segment_peaks(vals, "same")
        assert cut.tolist() == [3, 5]
        assert peaks.tolist() == [3, 2]
        assert active == 1


@pytest.fixture(scope="module")
def small_model():
    periods = planted_periods(320)
    digits, issues = _arrays(periods)
    params = _params()
    split = int(len(periods) * params.train_ratio)
    model = build_model(digits, issues, split, params)
    return model, digits, issues, params, split


class TestRollForward:
    def test_high_resonance_bar_yields_no_signal(self, small_model):
        model, digits, issues, params, _split = small_model
        roll = roll_forward_positional(model, digits, issues, params, resonance_min=10**6)
        assert roll["records"]
        assert all(r["exclude_count"] == 0 for r in roll["records"])

    def test_resonance_three_yields_one_digit_per_active_position(self, small_model):
        model, digits, issues, params, _split = small_model
        roll = roll_forward_positional(model, digits, issues, params, resonance_min=3)
        trig = [r for r in roll["records"] if r["exclude_count"]]
        assert trig, "R≥3 必须能产生信号"
        for rec in trig:
            for pos_key, vals in rec["excluded"].items():
                assert len(vals) <= 1, f"{pos_key} 每期最多 1 个数字（客户口径）"
            for sig in rec["signals"]:
                assert sig["resonance"] >= 3
                assert len({v.split("|")[0] for v in sig["varieties"]}) == sig["resonance"]

    def test_no_lookahead(self, small_model):
        model, digits, issues, params, split = small_model
        cut = split + 20
        base = roll_forward_positional(model, digits, issues, params, resonance_min=3)
        mutated = digits.copy()
        mutated[cut:] = 2  # 改写 cut 及之后全部数字
        other = roll_forward_positional(model, mutated, issues, params, resonance_min=3)
        keep = issues[cut - 1]
        a = [r for r in base["records"] if r["issue"] <= keep]
        b = [r for r in other["records"] if r["issue"] <= keep]
        assert a == b
        assert base["records"] != other["records"], "改写后应有差异（否则测试无鉴别力）"

    def test_metrics_and_controls_shapes(self, small_model):
        model, digits, issues, params, _split = small_model
        roll = roll_forward_positional(model, digits, issues, params, resonance_min=3)
        recs = roll["records"]
        m = metrics_by_position(recs, params.n_positions)
        assert m["excluded_total"] == sum(r["exclude_count"] for r in recs)
        assert m["hit_total"] == sum(r["hit_count"] for r in recs)
        ctrl = random_controls_positional(recs, params, seed=1)
        assert len(ctrl["rates"]) == params.control_trials
        shift = timeshift_control_positional(recs, params, seed=1)
        assert len(shift["rates"]) == params.control_trials
        # 结构保持对照保留同样的剔除数（分子分母不变）
        assert all(0.0 <= x <= 1.0 for x in shift["rates"])


class TestStats:
    def test_wilson_ci_contains_point(self):
        lo, hi = wilson_ci(7, 121)
        assert lo < 7 / 121 < hi
        assert wilson_ci(0, 0) == (0.0, 1.0)

    def test_bh_adjust_monotone_and_bounded(self):
        adj = bh_adjust([0.01, 0.04, 0.03, 0.002])
        assert all(0 <= x <= 1 for x in adj)
        assert adj[3] <= adj[0] <= adj[2] <= adj[1]
        assert bh_adjust([]) == []
