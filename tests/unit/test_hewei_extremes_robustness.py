"""极值实证与 4.4 三项稳健性校验单测（SPEC §4.1–§4.5）。

三条必须锁住的语义：
1. 极值只由**单条死链**的生命周期次数决定，跨中断拼接不得抬高极值；
2. 窗口只是取样容器，多窗口剧烈跳动 → 标记「极值不稳定，暂不可用」；
3. 样本过少 → 标记「极值样本不足，判定不可靠」，且 ``reliable=False`` 不参与中断判定。
"""

from __future__ import annotations

import random

from src.core.hewei.chains import Chain
from src.core.hewei.extremes import (
    build_extremes,
    extreme_in_window,
    robustness,
    sample_count_in_window,
)
from tests.hewei_support import make_params

BASE_DEATH = 100


def _dead(peak: int, death_issue: int, *, combo: str = "A", shape: str = "same") -> Chain:
    """构造一条已中断的链：peak 个成员，death_issue 为中断期号。"""
    members = [(death_issue - peak + i, 5) for i in range(peak)]
    chain = Chain(
        chain_id=f"C-{combo}-{death_issue}-{peak}",
        combo_id=combo,
        shape=shape,
        gap=1,
        members=members,
    )
    chain.kill(death_issue, "test")
    return chain


def _robust(dead, *, ref_issue=200, train_start=1, windows=(50, 100, 200), **kwargs):
    defaults = {
        "windows": windows,
        "ref_issue": ref_issue,
        "train_start": train_start,
        "resample_times": 20,
        "resample_z": 2.0,
        "min_sample": 5,
        "spread_tol": 0.25,
    }
    defaults.update(kwargs)
    return robustness(dead, rng=random.Random(20270102), **defaults)


class TestExtremeDefinition:
    def test_extreme_is_max_peak_of_single_chains(self):
        dead = [_dead(2, 100), _dead(5, 101)]
        assert extreme_in_window(dead, 200, 102) == 5

    def test_chains_are_never_concatenated(self):
        # 两条相邻的 3 长链：若跨中断拼接会得到 6，正确极值只能是 3
        dead = [_dead(3, 100), _dead(3, 101)]
        assert extreme_in_window(dead, 200, 102) == 3

    def test_window_only_decides_lookback(self):
        dead = [_dead(9, 10), _dead(2, 190)]
        assert extreme_in_window(dead, 50, 200) == 2
        assert extreme_in_window(dead, 300, 200) == 9

    def test_no_dead_chain_returns_none(self):
        assert extreme_in_window([], 100, 200) is None

    def test_sample_count_uses_window(self):
        dead = [_dead(2, 100), _dead(2, 190)]
        assert sample_count_in_window(dead, 50, 200) == 1
        assert sample_count_in_window(dead, 200, 200) == 2


class TestRobustnessChecks:
    def test_reliable_when_windows_converge_and_sample_enough(self):
        dead = [_dead(4, issue) for issue in range(120, 200, 5)]
        report = _robust(dead)
        assert report["E_by_window"] == {"50": 4, "100": 4, "200": 4}
        assert report["converged"] is True
        assert report["reliable"] is True
        assert report["E"] == 4
        assert report["notes"] == []

    def test_insufficient_sample_is_unreliable(self):
        dead = [_dead(4, 190), _dead(4, 195)]
        report = _robust(dead)
        assert report["sample_n"] == 2
        assert report["reliable"] is False
        assert any("极值样本不足" in note for note in report["notes"])

    def test_jumping_windows_marked_unstable(self):
        # 近 50 期内只有 2 长链，但 200 期内有一条 9 长链 → 多窗口交叉剧烈跳动
        dead = [_dead(9, 60)] + [_dead(2, issue) for issue in range(170, 200, 5)]
        report = _robust(dead)
        assert report["E_by_window"]["50"] == 2
        assert report["E_by_window"]["200"] == 9
        assert report["converged"] is False
        assert report["reliable"] is False
        assert any("极值不稳定" in note for note in report["notes"])

    def test_single_window_without_data_is_unstable(self):
        # 只有 200 期窗口有样本 → 无法交叉验证，按不稳定处理（不做乐观默认）
        dead = [_dead(5, 20)]
        report = _robust(dead, min_sample=1, windows=(50, 100, 200))
        assert report["E_by_window"]["50"] is None
        assert report["converged"] is False
        assert report["reliable"] is False

    def test_robust_upper_never_exceeds_observed_max(self):
        dead = [_dead(4, issue) for issue in range(80, 200, 3)]
        report = _robust(dead)
        assert report["observed_max"] == 4
        assert report["robust_upper"] is not None
        assert 1 <= report["robust_upper"] <= report["observed_max"]

    def test_resample_distribution_reported(self):
        dead = [_dead(4, issue) for issue in range(80, 200, 3)]
        report = _robust(dead)
        resample = report["resample"]
        assert resample["times"] == 20
        assert resample["n_effective"] > 0
        assert resample["mean"] == 4
        assert resample["var"] == 0.0


class TestStratification:
    def test_extremes_are_stratified_per_variety(self):
        dead_by_variety = {
            "A|same|d1": [_dead(4, issue, combo="A") for issue in range(120, 200, 5)],
            "B|same|d1": [_dead(3, 190, combo="B")],
        }
        params = make_params()
        out = build_extremes(
            dead_by_variety,
            varieties=["A|same|d1", "B|same|d1"],
            windows=(50, 100, 200),
            ref_issue=200,
            train_start=1,
            params=params,
            rng=random.Random(1),
        )
        assert out["A|same|d1"]["E"] == 4
        assert out["A|same|d1"]["reliable"] is True
        assert out["B|same|d1"]["E"] == 3
        assert out["B|same|d1"]["reliable"] is False
        assert out["B|same|d1"]["variety"] == "B|same|d1"

    def test_missing_variety_gets_empty_report(self):
        params = make_params()
        out = build_extremes(
            {},
            varieties=["A|same|d1"],
            windows=(50, 100, 200),
            ref_issue=200,
            train_start=1,
            params=params,
            rng=random.Random(1),
        )
        assert out["A|same|d1"]["E"] is None
        assert out["A|same|d1"]["reliable"] is False
