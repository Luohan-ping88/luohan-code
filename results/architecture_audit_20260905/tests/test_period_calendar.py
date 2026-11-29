# -*- coding: utf-8 -*-
"""src/core/adaptive/period_calendar.py 单元测试。

被测模块是 B+H 新鲜度闸门与期号推算的唯一真源，直接影响：
- 预测目标期号是否正确（跨年边界 2026-12-31 -> 2027001）
- 数据是否新鲜（FRESH/HOLD/ALERT），进而决定预测是否产出

用例全部基于阅读源码后的真实行为，不依赖生产状态文件。
"""

import datetime as dt

import pytest

from src.core.adaptive import period_calendar as pc


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _reset_calendar_cache():
    """每个用例前重置模块级缓存，避免用例间相互污染。"""
    pc._DRAW_CALENDAR = None
    yield
    pc._DRAW_CALENDAR = None


@pytest.fixture
def empty_cal():
    """无休市日历（每天都开奖，最宽松）。"""
    return {"suspensions": []}


@pytest.fixture
def feb_cal():
    """2026-02-01 ~ 2026-02-10 休市。"""
    return {"suspensions": [{"start": "2026-02-01", "end": "2026-02-10"}]}


# ---------------------------------------------------------------------------
# _to_date
# ---------------------------------------------------------------------------
class TestToDate:
    def test_accepts_iso_string(self):
        assert pc._to_date("2026-09-05") == dt.date(2026, 9, 5)

    def test_accepts_date_object(self):
        d = dt.date(2026, 9, 5)
        assert pc._to_date(d) is d

    def test_accepts_datetime_object(self):
        d = dt.datetime(2026, 9, 5, 23, 30)
        assert pc._to_date(d) == dt.date(2026, 9, 5)

    def test_truncates_longer_string(self):
        # 源码取 s[:10] 解析，容忍带时间部分
        assert pc._to_date("2026-09-05 23:30:00") == dt.date(2026, 9, 5)

    def test_invalid_raises(self):
        with pytest.raises(ValueError):
            pc._to_date("not-a-date")


# ---------------------------------------------------------------------------
# 日历与开奖日判定
# ---------------------------------------------------------------------------
class TestDrawDay:
    def test_empty_calendar_all_days_are_draw_days(self, empty_cal):
        for day in range(1, 29):
            assert pc.is_draw_day(dt.date(2026, 2, day), empty_cal) is True

    def test_suspension_inside(self, feb_cal):
        assert pc.is_draw_day(dt.date(2026, 2, 1), feb_cal) is False
        assert pc.is_draw_day(dt.date(2026, 2, 5), feb_cal) is False
        assert pc.is_draw_day(dt.date(2026, 2, 10), feb_cal) is False  # 闭区间

    def test_suspension_boundaries(self, feb_cal):
        assert pc.is_draw_day(dt.date(2026, 1, 31), feb_cal) is True
        assert pc.is_draw_day(dt.date(2026, 2, 11), feb_cal) is True

    def test_next_draw_date_skips_suspension(self, feb_cal):
        assert pc.next_draw_date_after(dt.date(2026, 1, 31), feb_cal) == dt.date(2026, 2, 11)

    def test_next_draw_date_normal(self, empty_cal):
        assert pc.next_draw_date_after(dt.date(2026, 9, 5), empty_cal) == dt.date(2026, 9, 6)

    def test_next_draw_date_cross_year(self, empty_cal):
        assert pc.next_draw_date_after(dt.date(2026, 12, 31), empty_cal) == dt.date(2027, 1, 1)


class TestSeqWithinYear:
    def test_january_first_is_one(self, empty_cal):
        assert pc.seq_within_year(dt.date(2026, 1, 1), empty_cal) == 1

    def test_january_second_is_two(self, empty_cal):
        assert pc.seq_within_year(dt.date(2026, 1, 2), empty_cal) == 2

    def test_counts_skip_suspension(self, feb_cal):
        # 1月全月31天均为开奖日 = 31；2/1-2/10 休市；2/11 为第 32 个
        assert pc.seq_within_year(dt.date(2026, 2, 11), feb_cal) == 32

    def test_year_boundary_resets(self, empty_cal):
        assert pc.seq_within_year(dt.date(2027, 1, 1), empty_cal) == 1


# ---------------------------------------------------------------------------
# compute_next_period —— 跨年正确性是本模块存在的理由
# ---------------------------------------------------------------------------
class TestComputeNextPeriod:
    def test_cross_year_boundary(self, empty_cal):
        """2026-12-31 当晚预测的下一期必须是 2027001，而不是 2026353/2026366。"""
        assert pc.compute_next_period(2026365, "2026-12-31", empty_cal) == "2027001"

    def test_normal_increment(self, empty_cal):
        assert pc.compute_next_period(2026001, "2026-01-01", empty_cal) == "2026002"

    def test_skips_suspension(self, feb_cal):
        # 1/31 之后第一个开奖日是 2/11，其年内序号为 32
        assert pc.compute_next_period(2026031, "2026-01-31", feb_cal) == "2026032"

    def test_fallback_without_date(self):
        """无 latest_date 时回退旧写法，行为与历史一致（非退化）。"""
        assert pc.compute_next_period(2026234) == "2026235"

    def test_fallback_on_invalid_date(self, empty_cal):
        """日期解析异常不得阻断日循环，应回退而非抛错。"""
        assert pc.compute_next_period(2026234, "bad-date", empty_cal) == "2026235"

    def test_accepts_int_and_str_period(self, empty_cal):
        assert pc.compute_next_period("2026001", "2026-01-01", empty_cal) == "2026002"
        assert pc.compute_next_period(2026001, "2026-01-01", empty_cal) == "2026002"


# ---------------------------------------------------------------------------
# reference_date_for_draw —— 21:25 开奖分界
# ---------------------------------------------------------------------------
class TestReferenceDate:
    def test_before_cutoff_uses_yesterday(self):
        now = dt.datetime(2026, 9, 5, 10, 0, 0)
        assert pc.reference_date_for_draw(now) == dt.date(2026, 9, 4)

    def test_at_cutoff_uses_today(self):
        now = dt.datetime(2026, 9, 5, 21, 25, 0)
        assert pc.reference_date_for_draw(now) == dt.date(2026, 9, 5)

    def test_after_cutoff_uses_today(self):
        now = dt.datetime(2026, 9, 5, 23, 59, 0)
        assert pc.reference_date_for_draw(now) == dt.date(2026, 9, 5)

    def test_delayed_cycle_after_midnight_not_false_hold(self):
        """周期延迟到次日 00:30 跑时，参考日必须回到昨天，避免误 HOLD。"""
        now = dt.datetime(2026, 9, 6, 0, 30, 0)
        assert pc.reference_date_for_draw(now) == dt.date(2026, 9, 5)


# ---------------------------------------------------------------------------
# expected_latest_period_date
# ---------------------------------------------------------------------------
class TestExpectedLatestPeriodDate:
    def test_draw_day_is_itself(self, empty_cal):
        d = dt.date(2026, 9, 5)
        assert pc.expected_latest_period_date(d, empty_cal) == d

    def test_suspension_falls_back_to_previous(self, feb_cal):
        # 2/5 处于休市，应回退到休市前最后开奖日 1/31
        assert pc.expected_latest_period_date(dt.date(2026, 2, 5), feb_cal) == dt.date(2026, 1, 31)


# ---------------------------------------------------------------------------
# assess_freshness —— B+H 闸门三种判定
# ---------------------------------------------------------------------------
class TestAssessFreshness:
    def test_fresh_when_equal(self, empty_cal):
        assert pc.assess_freshness("2026-09-05", dt.date(2026, 9, 5), empty_cal) == pc.FRESH

    def test_hold_when_local_behind(self, empty_cal):
        assert pc.assess_freshness("2026-09-04", dt.date(2026, 9, 5), empty_cal) == pc.HOLD

    def test_alert_when_local_ahead(self, empty_cal):
        assert pc.assess_freshness("2026-09-06", dt.date(2026, 9, 5), empty_cal) == pc.ALERT

    def test_hold_across_suspension(self, feb_cal):
        """休市期间本地停在 1/31、run_date 为 2/5（期望 1/31）应判定 FRESH 而非 HOLD。"""
        assert pc.assess_freshness("2026-01-31", dt.date(2026, 2, 5), feb_cal) == pc.FRESH

    def test_accepts_string_run_date(self, empty_cal):
        assert pc.assess_freshness("2026-09-05", "2026-09-05", empty_cal) == pc.FRESH

    def test_constants_distinct(self):
        assert len({pc.FRESH, pc.HOLD, pc.ALERT}) == 3


# ---------------------------------------------------------------------------
# load_draw_calendar
# ---------------------------------------------------------------------------
class TestLoadDrawCalendar:
    def test_missing_file_falls_back_to_empty(self, tmp_path):
        cal = pc.load_draw_calendar(path=str(tmp_path / "nope.json"))
        assert cal == {"suspensions": []}

    def test_corrupt_file_falls_back_to_empty(self, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        cal = pc.load_draw_calendar(path=str(bad))
        assert cal == {"suspensions": []}

    def test_valid_file_loaded(self, tmp_path):
        p = tmp_path / "cal.json"
        p.write_text(
            '{"suspensions": [{"start": "2026-02-01", "end": "2026-02-10"}]}', encoding="utf-8"
        )
        cal = pc.load_draw_calendar(path=str(p))
        assert len(cal["suspensions"]) == 1

    def test_malformed_suspension_entries_are_skipped(self, tmp_path):
        p = tmp_path / "cal.json"
        p.write_text(
            '{"suspensions": [{"start": "x"}, {"start": "2026-03-01", "end": "2026-03-02"}]}',
            encoding="utf-8",
        )
        cal = pc.load_draw_calendar(path=str(p))
        ranges = pc._suspension_ranges(cal)
        assert ranges == [(dt.date(2026, 3, 1), dt.date(2026, 3, 2))]


# ---------------------------------------------------------------------------
# 默认参数分支（cal=None / run_date=None）—— 覆盖真实调用路径
# 说明：先把模块级缓存置为可控日历，再走“不传 cal”的入口，
#       既覆盖默认分支，又避免依赖生产 config/draw_calendar.json 的真实内容。
# ---------------------------------------------------------------------------
class TestDefaultCalendarPaths:
    def test_load_draw_calendar_cache_hit(self, empty_cal):
        """命中模块级缓存后不再读盘（生产上避免每周期重复 IO）。"""
        pc._DRAW_CALENDAR = empty_cal
        assert pc.load_draw_calendar() is empty_cal

    def test_load_draw_calendar_non_dict_falls_back(self, tmp_path):
        p = tmp_path / "c.json"
        p.write_text('["not", "a", "dict"]', encoding="utf-8")
        assert pc.load_draw_calendar(path=str(p)) == {"suspensions": []}

    def test_is_draw_day_default_calendar(self, empty_cal):
        pc._DRAW_CALENDAR = empty_cal
        assert pc.is_draw_day(dt.date(2026, 9, 5)) is True

    def test_next_draw_date_after_default_calendar(self, empty_cal):
        pc._DRAW_CALENDAR = empty_cal
        assert pc.next_draw_date_after(dt.date(2026, 9, 5)) == dt.date(2026, 9, 6)

    def test_seq_within_year_default_calendar(self, empty_cal):
        pc._DRAW_CALENDAR = empty_cal
        assert pc.seq_within_year(dt.date(2026, 1, 1)) == 1

    def test_expected_latest_period_date_default_calendar(self, empty_cal):
        pc._DRAW_CALENDAR = empty_cal
        assert pc.expected_latest_period_date(dt.date(2026, 9, 5)) == dt.date(2026, 9, 5)

    def test_reference_date_defaults_to_now(self):
        """now=None 时取系统当前时刻，断言返回值落在 {今天, 昨天}。"""
        d = pc.reference_date_for_draw()
        today = dt.date.today()
        assert d in (today, today - dt.timedelta(days=1))

    def test_assess_freshness_default_run_date(self, empty_cal):
        """run_date=None 时走 reference_date_for_draw()，不得抛错且返回合法枚举。"""
        pc._DRAW_CALENDAR = empty_cal
        result = pc.assess_freshness(dt.date.today().isoformat())
        assert result in (pc.FRESH, pc.HOLD, pc.ALERT)

    def test_compute_next_period_default_calendar(self, empty_cal):
        """calendar=None 时走 load_draw_calendar() 默认分支。"""
        pc._DRAW_CALENDAR = empty_cal
        assert pc.compute_next_period(2026001, "2026-01-01") == "2026002"
