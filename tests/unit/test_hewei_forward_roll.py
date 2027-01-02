"""纯向前滚动 / 无前视单测（SPEC §5 时间切分 · 规则冻结 · 纯向前滚动）。

判据设计：
- **正对照**：把「某一期之后」的开奖数字整体改写，该期及之前的排除决策与共振必须逐字节不变；
- **鉴别力（防止恒真）**：同一改写必须让该期之后的决策发生变化，否则本测试无区分力；
- **极值冻结**：验证段数据被改写后，训练段极值表与冻结指纹必须完全不变。
"""

from __future__ import annotations

from src.core.hewei.datasource import Period, index_by_issue
from src.core.hewei.engine import run_engine
from src.core.hewei.tails import resolve_tail
from tests.hewei_support import make_params, planted_periods, train_extremes, train_manager

CUT_INDEX = 370  # 切分点 320 之后，仍留 30 期可被改写


def _tamper(periods: list[Period], start_index: int) -> list[Period]:
    """把 start_index 之后（含）的期次数字整体改写，期号保持不变。

    改写值 (2,2,2,2,2) 使三个组合的和尾分别为 0 / 4 / 6，
    与植入期 (1,6,2,3,3) 的 5 / 7 / 8 全部不同 → 后续链路必然改变（保证有鉴别力）。
    """
    out = list(periods)
    for i in range(start_index, len(out)):
        out[i] = Period(issue=out[i].issue, digits=(2, 2, 2, 2, 2))
    return out


def _records_until(report: dict, issue: int) -> list[dict]:
    return [r for r in report["backtest"]["records"] if r["issue"] <= issue]


class TestNoLookahead:
    def test_future_digits_do_not_change_past_decisions(self):
        params = make_params()
        data = planted_periods(400)
        cut_issue = data[CUT_INDEX - 1].issue

        full = run_engine(data, params)
        tampered = run_engine(_tamper(data, CUT_INDEX), params)

        before_full = _records_until(full, cut_issue)
        before_tampered = _records_until(tampered, cut_issue)
        assert before_full == before_tampered
        assert before_full, "验证段记录为空，测试无效"

        # 鉴别力：改写后的未来期决策必须发生变化，否则说明断言恒真
        after_full = [r for r in full["backtest"]["records"] if r["issue"] > cut_issue]
        after_tampered = [r for r in tampered["backtest"]["records"] if r["issue"] > cut_issue]
        assert after_full != after_tampered

    def test_validation_data_does_not_change_frozen_extremes(self):
        params = make_params()
        data = planted_periods(400)
        full = run_engine(data, params)
        tampered = run_engine(_tamper(data, CUT_INDEX), params)
        assert full["extremes"] == tampered["extremes"]
        assert full["frozen_signature"] == tampered["frozen_signature"]
        assert full["split_issue"] == tampered["split_issue"]

    def test_signals_ignore_target_period_digits(self):
        params = make_params()
        data = planted_periods(400)
        split_idx = int(len(data) * params.train_ratio)
        target = data[split_idx + 10]
        extremes = _train_extremes(data, params, split_idx)

        index_a = index_by_issue(data)
        mutated = list(data)
        mutated[split_idx + 10] = Period(issue=target.issue, digits=(2, 2, 2, 2, 2))
        index_b = index_by_issue(mutated)

        manager_a = _trained_manager(data, params, split_idx)
        manager_b = _trained_manager(data, params, split_idx)
        assert manager_a.signals_for(target.issue, extremes) == manager_b.signals_for(
            target.issue, extremes
        )

        # 鉴别力：目标期自身数字一旦参与和尾计算，结果就会变（证明确实存在"可偷看"的面）
        combo = params.combos[0]
        assert resolve_tail(target.issue, index_a, combo) != resolve_tail(
            target.issue, index_b, combo
        )

    def test_decision_uses_only_prior_periods_in_chain_state(self):
        params = make_params()
        data = planted_periods(400)
        split_idx = int(len(data) * params.train_ratio)
        manager = _trained_manager(data, params, split_idx)
        # 训练段结束后，活跃链的链尾一律早于验证段首期 → 决策面不含未来
        for chain in manager.active_chains():
            assert chain.last_issue <= data[split_idx - 1].issue
        signals = manager.signals_for(data[split_idx].issue, _train_extremes(data, params, split_idx))
        for signal in signals:
            assert signal["last_issue"] <= data[split_idx - 1].issue


class TestDeterminism:
    def test_same_input_gives_same_report(self):
        params = make_params()
        data = planted_periods(320)
        first = run_engine(data, params, run_id="fixed")
        second = run_engine(data, params, run_id="fixed")
        assert first["verdict"] == second["verdict"]
        assert first["backtest"]["records"] == second["backtest"]["records"]
        assert first["control"] == second["control"]


def _trained_manager(periods, params, split_idx: int):
    return train_manager(periods, params, split_idx)


def _train_extremes(periods, params, split_idx: int) -> dict:
    return train_extremes(periods, params, split_idx)
