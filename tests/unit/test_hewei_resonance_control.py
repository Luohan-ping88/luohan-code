"""随机对照组与多链共振单测（SPEC §5 随机对照 · §8.5 共振 · §9.2 三条件裁决）。"""

from __future__ import annotations

from src.core.hewei.backtest import (
    decide_exclusions,
    random_controls,
    roll_forward,
    summarize_records,
    verdict,
)
from src.core.hewei.chains import ChainManager
from src.core.hewei.datasource import index_by_issue
from tests.hewei_support import make_params, planted_periods, train_extremes, train_manager


# 便于直接构造裁决输入的最小实现
def _metrics(power_all: float, power_active: float, rate, active: int = 10, n: int = 50):
    excluded = 0 if rate is None else int(rate * 100) + 100
    return {
        "n_periods": n,
        "n_positions": 5,
        "n_active_periods": active,
        "excluded_total": excluded,
        "hit_total": 0,
        "mean_excluded_per_position": power_all,
        "mean_excluded_per_position_active": power_active,
        "wrong_exclusion_rate": rate,
        "per_position": {},
    }


def _control(mean: float, sd: float) -> dict:
    return {"trials": 200, "rate_mean": mean, "rate_sd": sd}


class TestDecideExclusions:
    def test_position_attribution_follows_combo(self):
        params = make_params()
        signals = [
            {
                "target_tail": 5,
                "positions": [1, 2],
                "combo_id": "P1P2",
                "variety": "P1P2|same|d1",
            }
        ]
        excluded = decide_exclusions(signals, params)
        assert excluded[1] == (5,)
        assert excluded[2] == (5,)
        assert excluded[3] == () and excluded[4] == () and excluded[5] == ()

    def test_duplicate_values_deduped_and_capped(self):
        params = make_params(max_exclude_per_position=2)
        signals = [
            {"target_tail": 5, "positions": [1]},
            {"target_tail": 5, "positions": [1]},
            {"target_tail": 7, "positions": [1]},
            {"target_tail": 9, "positions": [1]},
        ]
        assert decide_exclusions(signals, params)[1] == (5, 7)

    def test_no_signal_means_no_exclusion(self):
        params = make_params()
        assert all(v == () for v in decide_exclusions([], params).values())


class TestRandomControl:
    def _records(self, params):
        data = planted_periods(400)
        split_idx = int(len(data) * params.train_ratio)
        manager = train_manager(data, params, split_idx)
        extremes = train_extremes(data, params, split_idx)
        manager.bind_extremes(extremes)
        roll = roll_forward(
            manager, data, index_by_issue(data), extremes, params, start=split_idx
        )
        return roll, extremes

    def test_control_excludes_the_same_number_of_digits(self):
        params = make_params()
        roll, _extremes = self._records(params)
        metrics = summarize_records(roll["records"], params.n_positions)
        control = random_controls(roll["records"], params)
        assert control["excluded_total_per_trial"] == metrics["excluded_total"]
        assert metrics["excluded_total"] > 0

    def test_control_repeats_requested_trials(self):
        params = make_params(control_trials=30)
        roll, _ = self._records(params)
        control = random_controls(roll["records"], params)
        assert control["trials"] == 30
        assert len(control["rates"]) == 30

    def test_control_is_seeded_and_reproducible(self):
        params = make_params(control_trials=20)
        roll, _ = self._records(params)
        first = random_controls(roll["records"], params)
        second = random_controls(roll["records"], params)
        assert first["rates"] == second["rates"]
        third = random_controls(roll["records"], params, seed=params.control_seed + 1)
        assert third["rates"] != first["rates"]

    def test_control_rate_centered_on_uniform_baseline(self):
        params = make_params(control_trials=200)
        roll, _ = self._records(params)
        control = random_controls(roll["records"], params)
        # 每位置随机排除 k 个数字，命中真实号码的期望 = k/10 → 剔错率 ≈ 0.1
        assert abs(control["rate_mean"] - 0.1) < 0.03


class TestVerdict:
    def test_all_three_conditions_pass(self):
        params = make_params()
        extremes = {"A|same|d1": {"reliable": True, "E": 4}}
        decision = verdict(
            _metrics(0.8, 2.0, 0.02),
            _control(0.1, 0.01),
            extremes,
            ["A|same|d1"],
            params,
        )
        assert decision["conclusion"] == "有效规律"
        assert decision["all_passed"] is True
        assert decision["reasons"] == []

    def test_power_below_two_fails_condition_one(self):
        params = make_params()
        extremes = {"A|same|d1": {"reliable": True, "E": 4}}
        decision = verdict(
            _metrics(0.1, 1.0, 0.01),
            _control(0.1, 0.01),
            extremes,
            ["A|same|d1"],
            params,
        )
        assert decision["conclusion"] == "未检出显著规律"
        assert decision["conditions"][0]["passed"] is False
        assert any("条件1" in reason for reason in decision["reasons"])

    def test_power_basis_all_periods_is_honoured(self):
        params = make_params(exclude_power_basis="all_periods")
        extremes = {"A|same|d1": {"reliable": True, "E": 4}}
        decision = verdict(
            _metrics(0.8, 2.0, 0.01),
            _control(0.1, 0.01),
            extremes,
            ["A|same|d1"],
            params,
        )
        assert decision["conditions"][0]["value"] == 0.8
        assert decision["conditions"][0]["passed"] is False

    def test_not_significant_fails_condition_two(self):
        params = make_params()
        extremes = {"A|same|d1": {"reliable": True, "E": 4}}
        decision = verdict(
            _metrics(2.0, 2.0, 0.12),
            _control(0.1, 0.01),
            extremes,
            ["A|same|d1"],
            params,
        )
        assert decision["conditions"][1]["passed"] is False
        assert decision["conditions"][1]["z"] > 0
        assert decision["conclusion"] == "未检出显著规律"

    def test_p_value_is_lower_tail_on_z(self):
        # 单侧下尾：z 越负 p 越小；z=0 时 p=0.5；显著优势必须给出 p < alpha
        params = make_params()
        extremes = {"A|same|d1": {"reliable": True, "E": 4}}
        better = verdict(
            _metrics(2.0, 2.0, 0.02), _control(0.1, 0.01), extremes, ["A|same|d1"], params
        )
        worse = verdict(
            _metrics(2.0, 2.0, 0.20), _control(0.1, 0.01), extremes, ["A|same|d1"], params
        )
        neutral = verdict(
            _metrics(2.0, 2.0, 0.10), _control(0.1, 0.01), extremes, ["A|same|d1"], params
        )
        p_better = better["conditions"][1]["p_one_sided"]
        p_worse = worse["conditions"][1]["p_one_sided"]
        p_neutral = neutral["conditions"][1]["p_one_sided"]
        assert p_better < params.alpha
        assert p_better < p_neutral == 0.5 < p_worse
        assert abs(p_better - 0.0) < 1e-12

    def test_unreliable_extreme_fails_condition_three(self):
        params = make_params()
        extremes = {"A|same|d1": {"reliable": False, "E": 4}}
        decision = verdict(
            _metrics(2.0, 2.0, 0.01),
            _control(0.1, 0.01),
            extremes,
            ["A|same|d1"],
            params,
        )
        assert decision["conditions"][2]["passed"] is False
        assert decision["conclusion"] == "未检出显著规律"

    def test_no_signal_period_fails_everything(self):
        params = make_params()
        decision = verdict(
            _metrics(0.0, 0.0, None, active=0),
            _control(0.0, 0.0),
            {},
            [],
            params,
        )
        assert decision["conclusion"] == "未检出显著规律"
        assert [c["passed"] for c in decision["conditions"]] == [False, False, False]


class TestResonanceTable:
    def test_resonance_counts_distinct_chains_not_members(self):
        params = make_params(
            combos=[
                {"id": "A", "terms": [{"offset": 0, "positions": [1]}]},
                {"id": "B", "terms": [{"offset": 0, "positions": [2]}]},
            ],
            shapes=["same"],
        )
        manager = ChainManager(params)
        index = {
            1: (7, 7, 0, 0, 0),
            2: (7, 7, 0, 0, 0),
            3: (7, 7, 0, 0, 0),
        }
        for issue in sorted(index):
            manager.feed(issue, index, segment="train")
        # 两条活跃链（各 3 个成员都是 7）→ 共振强度 2，而非成员数 6
        assert manager.resonance() == {"7": 2}
