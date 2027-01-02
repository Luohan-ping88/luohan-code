"""排除映射诊断与修正映射单测（见 docs/REPORT_和尾形态学链_排除口径诊断_20270102.md）。

锁住三件事：
1. **旧映射的行为被显式固化**（同值套多位置，用于复现既有 run，不得悄悄改掉）；
2. **修正映射按位置派生**：不同位置可得到不同排除数字，且只用训练段拟合；
3. **无前视**：改写验证段数字不改变映射表，也不改变该期之前的剔除决策。
"""

from __future__ import annotations

from src.core.hewei.backtest import decide_exclusions
from src.core.hewei.datasource import Period, index_by_issue
from src.core.hewei.engine import run_engine
from src.core.hewei.mapping import PositionExclusionMap, excluded_digits, fit_position_map
from tests.hewei_support import make_params, planted_periods, train_extremes

SIG_ALL5 = {
    "variety": "ALL|same|d1",
    "target_tail": 8,
    "positions": [1, 2, 3, 4, 5],
}


class TestLegacyMapping:
    def test_legacy_duplicates_same_digit_across_positions(self):
        params = make_params()
        excluded = decide_exclusions([SIG_ALL5], params)
        # 旧口径：一个和尾值被复制到全部 5 个位置（这正是被质疑的现象）
        assert excluded == {pos: (8,) for pos in range(1, 6)}

    def test_legacy_is_default_and_capped(self):
        params = make_params(max_exclude_per_position=2)
        signals = [
            {**SIG_ALL5, "target_tail": 8},
            {**SIG_ALL5, "target_tail": 3},
            {**SIG_ALL5, "target_tail": 5},
        ]
        assert decide_exclusions(signals, params)[1] == (3, 5)


class TestPositionDerivedMapping:
    def test_excluded_digits_picks_lowest_smoothed_frequency(self):
        counts = [0] * 10
        counts[3] = 50
        counts[7] = 40
        digits = excluded_digits(counts, 2)
        # 3、7 出现最多 → 最不可能被排除；其余等频 → 取较小数字
        assert 3 not in digits and 7 not in digits
        assert digits == (0, 1)

    def test_ties_are_broken_by_smaller_digit(self):
        assert excluded_digits([0] * 10, 3) == (0, 1, 2)

    def test_map_derives_different_digits_per_position(self):
        mapping = PositionExclusionMap(
            k=1,
            min_events=1,
            excluded={"ALL|same|d1": {1: (4,), 2: (9,)}},
            counts={},
            events={"ALL|same|d1": 30},
        )
        params = make_params()
        excluded = decide_exclusions([SIG_ALL5], params, mapping)
        assert excluded[1] == (4,)
        assert excluded[2] == (9,)
        assert excluded[3] == () and excluded[5] == ()

    def test_insufficient_events_yield_no_exclusion(self):
        params = make_params()
        periods = planted_periods(400)
        split = int(len(periods) * params.train_ratio)
        train = periods[:split]
        extremes = train_extremes(periods, params, split)
        mapping = fit_position_map(train, params, extremes, min_events=10**6)
        assert all(not table for table in mapping.excluded.values())
        excluded = decide_exclusions([SIG_ALL5], params, mapping)
        assert all(v == () for v in excluded.values())

    def test_fit_uses_training_periods_only(self):
        params = make_params()
        periods = planted_periods(400)
        split = int(len(periods) * params.train_ratio)
        train = periods[:split]
        extremes = train_extremes(periods, params, split)
        base = fit_position_map(train, params, extremes)

        tampered = list(train)
        for i in range(len(tampered) - 40, len(tampered)):
            tampered[i] = Period(issue=tampered[i].issue, digits=(2, 2, 2, 2, 2))
        again = fit_position_map(tampered, params, extremes)
        # 只用传入的训练段，验证段数据完全不可能进入拟合（签名应随训练段变化而变化，
        # 但不含任何验证段信息：这里验证"传入什么就拟合什么"的边界语义）
        assert base.signature() != again.signature()

    def test_engine_reports_mapping_kind(self):
        params = make_params()
        periods = planted_periods(400)
        split = int(len(periods) * params.train_ratio)
        extremes = train_extremes(periods, params, split)
        mapping = fit_position_map(periods[:split], params, extremes)

        legacy = run_engine(periods, params)
        derived = run_engine(periods, params, exclusion_mapping=mapping)
        assert legacy["mapping"]["kind"] == "tail_duplicated"
        assert legacy["mapping"]["signature"] is None
        assert derived["mapping"]["kind"] == "position_derived"
        assert len(derived["mapping"]["signature"]) == 64
        # 映射只改排除口径，不改极值/冻结指纹
        assert legacy["frozen_signature"] == derived["frozen_signature"]
        assert legacy["extremes"] == derived["extremes"]

    def test_no_lookahead_under_derived_mapping(self):
        params = make_params()
        data = planted_periods(400)
        split = int(len(data) * params.train_ratio)
        extremes = train_extremes(data, params, split)
        mapping = fit_position_map(data[:split], params, extremes)

        cut = split + 40
        tampered = list(data)
        for i in range(cut, len(tampered)):
            tampered[i] = Period(issue=tampered[i].issue, digits=(2, 2, 2, 2, 2))
        base = run_engine(data, params, exclusion_mapping=mapping)
        other = run_engine(tampered, params, exclusion_mapping=mapping)
        cut_issue = data[cut - 1].issue
        base_before = [r for r in base["backtest"]["records"] if r["issue"] <= cut_issue]
        other_before = [r for r in other["backtest"]["records"] if r["issue"] <= cut_issue]
        assert base_before == other_before
        assert base["mapping"]["signature"] == other["mapping"]["signature"]
        assert base["frozen_signature"] == other["frozen_signature"]


class TestIndexHelperUnchanged:
    def test_index_by_issue(self):
        periods = [Period(1, (1, 2, 3, 4, 5))]
        assert index_by_issue(periods) == {1: (1, 2, 3, 4, 5)}
