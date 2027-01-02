"""链生命周期单测（SPEC §2.4 / §3 / §8.2 / §10）。

锁死四条铁律：
1. 中断即销毁、永不复活（死链后再现属全新链，从 C=1 起算）；
2. 中断判据两条：值不符 / 间隔不符；
3. 固定间隔 d>1 的稀疏链必须可成长（SPEC §11 实例 5）；
4. 死链不拼接、不计入共振。
"""

from __future__ import annotations

from src.core.hewei.chains import (
    DEAD,
    ChainManager,
    VarietyTracker,
    variety_key,
)
from src.core.hewei.tails import advance_ok, next_tail, tail
from tests.hewei_support import make_params


def _tracker(shape: str = "same", gap: int = 1) -> VarietyTracker:
    return VarietyTracker("combo", shape, gap)


class TestTailAndAdvance:
    def test_tail_is_sum_mod_10(self):
        assert tail([3, 7, 5]) == 5
        assert tail([9, 9]) == 8

    def test_same_shape_requires_equal(self):
        assert advance_ok("same", 8, 8) is True
        assert advance_ok("same", 8, 9) is False

    def test_up_shape_plus_one_without_wrap(self):
        assert advance_ok("up", 8, 9) is True
        # 不回绕：9→0 判不符合形态推进（SPEC §2.3）
        assert advance_ok("up", 9, 0) is False
        assert advance_ok("up", 3, 5) is False

    def test_down_shape_minus_one_without_wrap(self):
        assert advance_ok("down", 1, 0) is True
        # 不回绕：0→9 判不符合形态推进
        assert advance_ok("down", 0, 9) is False

    def test_next_tail_returns_none_at_boundary(self):
        assert next_tail("up", 9) is None
        assert next_tail("down", 0) is None
        assert next_tail("same", 4) == 4
        assert next_tail("up", 4) == 5


class TestLifecycle:
    def test_birth_then_growth(self):
        tracker = _tracker()
        events = tracker.on_period(100, 8)
        assert [e["type"] for e in events] == ["birth"]
        assert tracker.active.C == 1 and tracker.active.peak == 1

        tracker.on_period(101, 8)
        assert tracker.active.C == 2
        assert tracker.active.peak == 2
        assert tracker.active.members == [(100, 8), (101, 8)]

    def test_value_mismatch_kills_and_archives(self):
        tracker = _tracker()
        tracker.on_period(100, 8)
        tracker.on_period(101, 8)
        events = tracker.on_period(102, 6)
        types = [e["type"] for e in events]
        assert "death" in types and "birth" in types

        assert len(tracker.dead) == 1
        dead = tracker.dead[0]
        assert dead.state == DEAD
        assert dead.death_issue == 102
        assert dead.peak == 2
        assert "值不符" in dead.death_reason
        # 新链重新计数，与死链无继承
        assert tracker.active.C == 1
        assert tracker.active.birth_issue == 102

    def test_dead_chain_never_revives(self):
        tracker = _tracker()
        tracker.on_period(100, 8)
        tracker.on_period(101, 8)
        tracker.on_period(102, 6)  # 8 链中断
        dead_id = tracker.dead[0].chain_id
        # 同一和尾 8 再度出现 → 全新链，不继承死链
        tracker.on_period(103, 8)
        assert tracker.active.C == 1
        assert tracker.active.chain_id != dead_id
        assert tracker.dead[0].chain_id == dead_id
        assert tracker.dead[0].peak == 2

    def test_gap_shorter_than_d_is_ignored_not_killed(self):
        tracker = _tracker(gap=2)
        tracker.on_period(100, 5)
        tracker.on_period(101, 9)  # 未到期：不属于该链
        assert tracker.active.C == 1
        assert tracker.dead == []
        tracker.on_period(102, 5)  # 到期且值相符 → 成长
        assert tracker.active.C == 2
        assert tracker.active.members == [(100, 5), (102, 5)]

    def test_gap_mismatch_kills(self):
        tracker = _tracker(gap=2)
        tracker.on_period(100, 5)
        events = tracker.on_period(103, 5)  # 到期期缺失 → 期号差 3 ≠ 2
        assert any(e["type"] == "death" for e in events)
        assert "间隔不符" in tracker.dead[0].death_reason
        assert tracker.active.C == 1

    def test_sparse_fixed_gap_chain_from_spec_example_5(self):
        # SPEC §11 实例5：300:9, 303:8, 306:7, 309:6 → 递减 + 固定间隔 3，C=4
        tracker = _tracker(shape="down", gap=3)
        sequence = [
            (300, 9),
            (301, 1),
            (302, 3),
            (303, 8),
            (304, 0),
            (305, 2),
            (306, 7),
            (307, 1),
            (308, 4),
            (309, 6),
        ]
        for issue, value in sequence:
            tracker.on_period(issue, value)
        assert tracker.active.C == 4
        assert tracker.active.peak == 4
        assert [i for i, _ in tracker.active.members] == [300, 303, 306, 309]

    def test_near_extreme_marked_when_threshold_reached(self):
        tracker = _tracker()
        tracker.extreme = 3
        tracker.threshold_fn = lambda e: max(1, e - 1)  # C ≥ E−1 → 2
        tracker.on_period(100, 4)
        events = tracker.on_period(101, 4)
        assert any(e["type"] == "near_extreme" for e in events)
        assert tracker.active.near_extreme_issues == [101]

    def test_without_extreme_no_near_extreme_mark(self):
        tracker = _tracker()  # 未绑定极值 → 不判逼近
        tracker.on_period(100, 4)
        events = tracker.on_period(101, 4)
        assert all(e["type"] != "near_extreme" for e in events)


class TestLogAndResonance:
    def test_lifecycle_log_fields(self):
        tracker = _tracker()
        tracker.on_period(100, 8)
        tracker.on_period(101, 8)
        tracker.on_period(102, 6)
        log = tracker.dead[0].to_log(extreme=5)
        assert set(log) >= {
            "chain_id",
            "shape",
            "birth_issue",
            "members",
            "peak",
            "death_issue",
            "status",
            "note",
        }
        assert log["members"] == ["100:8", "101:8"]
        assert log["birth_issue"] == 100
        assert log["death_issue"] == 102
        assert log["status"] == DEAD
        assert log["shape"] == "same"
        assert "中断销毁" in log["note"]

    def test_active_chain_log_marks_active(self):
        tracker = _tracker()
        tracker.on_period(100, 8)
        log = tracker.active.to_log(extreme=None, reliable=False)
        assert log["death_issue"] == "active"
        assert "极值未通过稳健验证" in log["note"]

    def test_dead_chain_excluded_from_resonance(self):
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
            3: (3, 7, 0, 0, 0),  # A 的和尾 7→3 中断，B 继续
        }
        for issue in sorted(index):
            manager.feed(issue, index, segment="train")
        # 死链（A）成员含 7 但不得计入；仅 B 的活跃链指向 7
        assert manager.resonance()["7"] == 1
        assert manager.resonance()["3"] == 1
        assert variety_key("A", "same", 1) in manager.trackers
        assert len(manager.trackers[variety_key("A", "same", 1)].dead) == 1

    def test_resonance_min_members_filters_short_chains(self):
        params = make_params(
            combos=[{"id": "A", "terms": [{"offset": 0, "positions": [1]}]}],
            shapes=["same"],
        )
        manager = ChainManager(params)
        manager.feed(1, {1: (7, 0, 0, 0, 0)}, segment="train")
        assert manager.resonance(min_members=1)["7"] == 1
        # C=1 < 2 → 不计入长链共振
        assert "7" not in manager.resonance(min_members=2)
