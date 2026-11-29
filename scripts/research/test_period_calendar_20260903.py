"""period_calendar 验收单测（4 项，对应 results/suspension_calendar_audit_20260903.md §5）。

直接吃 config/draw_calendar.json（真实日历），验证：
  ① 跨年：Dec 31 22:00 → 2027001
  ② 断网落后 → HOLD
  ③ 休市日 → 不误杀（FRESH）
  ④ 2020 式长休市 → 日历含该区间不误判
"""
import sys
import unittest
from datetime import date, timedelta

sys.path.insert(0, "src")
from core.adaptive.period_calendar import (
    FRESH,
    HOLD,
    assess_freshness,
    compute_next_period,
    reference_date_for_draw,
)


def _oneday():
    return timedelta(days=1)


def _n_days(n):
    return timedelta(days=n)


class TestPeriodCalendar(unittest.TestCase):
    # ① 跨年：2026-12-31 当晚 → 目标 2027-01-01 开奖 = 2027001
    def test_year_rollover_dec31(self):
        self.assertEqual(
            compute_next_period("2026351", "2026-12-31"), "2027001"
        )

    def test_year_rollover_normal_no_rollover(self):
        # 普通日：latest 2026235@2026-09-02 → 下一期 2026236（与旧行为一致）
        self.assertEqual(
            compute_next_period("2026235", "2026-09-02"), "2026236"
        )

    def test_year_rollover_skips_suspension(self):
        # 春节前最后一天 2026-02-13 → 下一开奖日 2026-02-24（跳过 10 天休市）
        nxt = compute_next_period("2026020", "2026-02-13")
        self.assertEqual(nxt[:4], "2026")
        # 下一开奖日应为 02-24
        from core.adaptive.period_calendar import (
            _to_date,
            next_draw_date_after,
        )
        nd = next_draw_date_after(_to_date("2026-02-13"))
        self.assertEqual(nd.isoformat(), "2026-02-24")

    # ② 断网落后 → HOLD
    def test_stale_network_hold(self):
        # 今天 2026-09-03 22:00（已过 21:25），本地仍停在 09-02（断网回退）
        self.assertEqual(
            assess_freshness("2026-09-02", run_date=date(2026, 9, 3)), HOLD
        )

    def test_fresh_normal(self):
        # 本地与今天应开期号一致 → FRESH
        self.assertEqual(
            assess_freshness("2026-09-03", run_date=date(2026, 9, 3)), FRESH
        )

    # ③ 休市日 → 不误杀（FRESH）
    def test_suspension_day_not_mis_killed(self):
        # 春节期中 2026-02-20 运行，本地最新为节前最后开奖日 2026-02-13
        self.assertEqual(
            assess_freshness("2026-02-13", run_date=date(2026, 2, 20)), FRESH
        )

    # ④ 2020 式长休市 → 日历含该区间不误判（边界从日历派生，避免硬编码偏差）
    def test_long_2020_suspension_not_mis_killed(self):
        from core.adaptive.period_calendar import (
            load_draw_calendar,
            next_draw_date_after,
        )

        cal = load_draw_calendar()
        spr = next(
            s for s in cal["suspensions"]
            if s["start"].startswith("2020-") and s["kind"] == "spring"
        )
        s0 = date.fromisoformat(spr["start"])
        e0 = date.fromisoformat(spr["end"])
        last_before = s0 - _oneday()
        mid = s0 + _n_days(10)
        # 节中运行，本地最新为节前最后开奖日 → 不应被误判陈旧
        self.assertEqual(assess_freshness(last_before.isoformat(), run_date=mid), FRESH)
        # 节前最后一天下一开奖日应为节后首日 (end+1)
        nd = next_draw_date_after(last_before)
        self.assertEqual(nd, e0 + _oneday())

    # ⑤ 回归：2026 国庆补登后不应误 HOLD（修复 CSV 未含国庆的漏洞）
    def test_2026_national_day_not_mis_hold(self):
        # 国庆期中 2026-10-02 运行，本地最新为节前 2026-09-30
        self.assertEqual(
            assess_freshness("2026-09-30", run_date=date(2026, 10, 2)), FRESH
        )

    def test_reference_date_midnight_no_false_hold(self):
        # 周期延迟到次日 00:30 才跑：参考日应回退到昨天，避免把正常"昨天开奖"误判陈旧
        from datetime import datetime

        ref = reference_date_for_draw(datetime(2026, 9, 4, 0, 30))
        self.assertEqual(ref, date(2026, 9, 3))


if __name__ == "__main__":
    unittest.main(verbosity=2)
