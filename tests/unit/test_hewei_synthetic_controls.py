"""合成数据正/负对照自检（SPEC §9.2 · §12 禁区「压不过随机对照就如实输出」）。

- **正对照**：人工植入「每 5 期一条 4 长同值链 + 1 期打断」的结构，
  三个组合同时指向不同和尾 → 应被检出，且三条件全部成立；
- **负对照**：纯随机数字 → 必须判「未检出显著规律」，不得美化；
- **参数未冻结**：只允许产出训练段极值证据，严禁进入冻结验证段（SPEC §7 步骤0）。
"""

from __future__ import annotations

from src.core.hewei.engine import (
    CONCLUSION_NOT_RUN,
    STATUS_OK,
    STATUS_PARAMS_NOT_CONFIRMED,
    run_engine,
)
from tests.hewei_support import make_params, planted_periods, random_periods


class TestPositiveControl:
    def test_planted_chain_is_detected_in_lifecycle_log(self):
        report = run_engine(planted_periods(400), make_params())
        assert report["status"] == STATUS_OK
        assert report["chain_summary"]["max_peak_train"] == 4

        peaks = [c["peak"] for c in report["chains_log"] if c["combo_id"] == "ALL"]
        assert max(peaks) == 4
        long_chains = [c for c in report["chains_log"] if c["combo_id"] == "ALL" and c["peak"] == 4]
        assert len(long_chains) >= 5
        sample = long_chains[0]
        issues = [int(m.split(":")[0]) for m in sample["members"]]
        assert issues == list(range(issues[0], issues[0] + 4))  # 连续 4 期，间隔 d=1
        assert sample["status"] == "dead"
        assert "中断销毁" in sample["note"]

    def test_planted_chain_passes_all_three_conditions(self):
        report = run_engine(planted_periods(400), make_params())
        decision = report["verdict"]
        assert decision["conclusion"] == "有效规律"
        assert [c["passed"] for c in decision["conditions"]] == [True, True, True]

        metrics = report["backtest"]["metrics"]
        # 每位置稳定排除 2 个数字（ALL + 子组合各指一个和尾）
        assert metrics["mean_excluded_per_position_active"] == 2.0
        # 植入结构保证被排除的和尾从未开出 → 剔错率为 0
        assert metrics["wrong_exclusion_rate"] == 0.0
        assert report["control"]["rate_mean"] > 0.05

    def test_artifact_sections_present(self):
        report = run_engine(planted_periods(400), make_params())
        assert report["extremes"], "缺极值验证报告"
        assert report["chains_log"], "缺链生命周期日志"
        assert report["backtest"]["records"], "缺验证段回测明细"
        assert report["control"]["rates"], "缺随机对照组结果"
        assert report["resonance_summary"]["top"], "缺多链共振强度表"
        assert report["verdict"]["conclusion"], "缺最终裁决"
        assert len(report["frozen_signature"]) == 64


class TestNegativeControl:
    def test_random_data_is_not_detected(self):
        report = run_engine(random_periods(400, seed=7), make_params())
        assert report["status"] == STATUS_OK
        decision = report["verdict"]
        assert decision["conclusion"] == "未检出显著规律"
        assert decision["all_passed"] is False
        assert decision["reasons"], "未检出时必须给出依据，不得静默"

    def test_random_data_other_seeds_also_not_detected(self):
        for seed in (11, 23, 42):
            report = run_engine(random_periods(400, seed=seed), make_params())
            assert report["verdict"]["conclusion"] == "未检出显著规律", f"seed={seed} 误判为有效规律"


class TestParamsNotConfirmed:
    def test_validation_segment_is_blocked(self):
        params = make_params(params_frozen=False)
        report = run_engine(planted_periods(400), params)
        assert report["status"] == STATUS_PARAMS_NOT_CONFIRMED
        assert report["verdict"]["conclusion"] == CONCLUSION_NOT_RUN
        # 只产出训练段证据：没有任何验证段回测明细
        assert report["backtest"] == {}
        assert report["control"] == {}
        assert report["extremes"], "训练段极值仍应照算并留痕"

    def test_disabled_engine_still_refuses_validation(self):
        params = make_params(params_frozen=False, enabled=False)
        report = run_engine(planted_periods(400), params)
        assert report["status"] == STATUS_PARAMS_NOT_CONFIRMED
        assert report["enabled"] is False
