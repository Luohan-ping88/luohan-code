"""R6 期号连续性断言单测（对照验证报告 2026-10-05 整改项 R6）。

排列五逐日开奖、期号严格递增 ⇒ parse 后相邻期号差应恒为 1；
断档 = 抓取缺失/源缺行（休市只产生日期空洞，不产生期号空洞），须告警留痕。
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.data.collector import find_period_gaps  # noqa: E402


class TestFindPeriodGaps:
    def test_consecutive_ok(self):
        assert find_period_gaps([2026001, 2026002, 2026003]) == []

    def test_single_gap_detected(self):
        gaps = find_period_gaps([2026001, 2026002, 2026005])
        assert gaps == [
            {"after": 2026002, "next": 2026005, "missing": 2, "kind": "intra_year_gap"}
        ]

    def test_year_rollover_exempt(self):
        """跨年重置（2025358→2026001）是正常 rollover，不得误报。"""
        assert find_period_gaps([2025357, 2025358, 2026001, 2026002]) == []

    def test_bad_rollover_year_skip(self):
        gaps = find_period_gaps([2025358, 2027001])
        assert len(gaps) == 1 and gaps[0]["kind"] == "bad_rollover"

    def test_bad_rollover_seq_not_1(self):
        gaps = find_period_gaps([2025358, 2026003])
        assert len(gaps) == 1 and gaps[0]["kind"] == "bad_rollover"

    def test_multiple_gaps_ordered(self):
        gaps = find_period_gaps([2026001, 2026004, 2026005, 2026010])
        assert [g["after"] for g in gaps] == [2026001, 2026005]
        assert [g["missing"] for g in gaps] == [2, 4]
        assert all(g["kind"] == "intra_year_gap" for g in gaps)

    def test_unsorted_and_duplicates(self):
        # 排序+去重后仍须检出（parse 主流程在排序去重之后调用，此处保证独立稳健）
        gaps = find_period_gaps([2026005, 2026001, 2026002, 2026002])
        assert gaps == [
            {"after": 2026002, "next": 2026005, "missing": 2, "kind": "intra_year_gap"}
        ]

    def test_non_numeric_skipped(self):
        assert find_period_gaps(["2026001", "abc", None, 2026002]) == []

    def test_empty_and_single(self):
        assert find_period_gaps([]) == []
        assert find_period_gaps([2026001]) == []

    def test_real_production_data_no_gap(self):
        """生产数据快照：7738 期（2004001→2026263）仅含正常跨年 rollover，年内断档应为 0。"""
        import pandas as pd

        p = Path(__file__).resolve().parents[2] / "data" / "processed" / "pl5_processed.csv"
        if not p.exists():
            pytest.skip("processed csv 不存在，跳过生产快照用例")
        df = pd.read_csv(p, usecols=["period"])
        assert find_period_gaps(df["period"]) == []


class TestParseIntegration:
    def test_parse_warns_on_gap(self, caplog):
        """parse_raw_data 对含断档的原始文本应打 R6 告警（非阻断，正常返回 df）。"""
        import logging

        from src.core.data.collector import PL5DataCollectorV8

        raw = (
            "2026001 2026-01-01 1 2 3 4 5 x\n"
            "2026002 2026-01-02 6 7 8 9 0 x\n"
            "2026005 2026-01-05 1 1 2 2 3 x\n"  # 与前一期断档 2 期
        )
        col = PL5DataCollectorV8()
        with caplog.at_level(logging.WARNING, logger="PL5.src.core.data.collector"):
            df = col.parse_raw_data(raw)
        assert len(df) == 3, "断档不应阻断解析"
        assert any("期号断档" in r.message for r in caplog.records), "应留下 R6 断档告警"

    def test_parse_no_warning_when_consecutive(self, caplog):
        import logging

        from src.core.data.collector import PL5DataCollectorV8

        raw = (
            "2026001 2026-01-01 1 2 3 4 5 x\n"
            "2026002 2026-01-02 6 7 8 9 0 x\n"
            "2026003 2026-01-03 1 1 2 2 3 x\n"
        )
        col = PL5DataCollectorV8()
        with caplog.at_level(logging.WARNING, logger="PL5.src.core.data.collector"):
            col.parse_raw_data(raw)
        assert not any("期号断档" in r.message for r in caplog.records)
