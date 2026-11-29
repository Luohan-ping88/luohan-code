"""tests/unit/test_compute_quota.py

【LBSC M1 2026-10-17】三桶算力配额回归锁（SDD §4.3 / §6.2）。

核心裁决语义：
  - verify 桶**任何漂移等级都不缩**（硬配额/正确性边界）；
  - severe：supply ×0.6、perception ×0.5（降采样 + INCONCLUSIVE_LOW_POWER 注记）；
  - verify **或** supply 超限 → 供给整体降 L0_OBSERVE；perception 超限只留痕；
  - 账本只追加、路径可注入（测试绝不写生产 logs/）。

运行: venv/Scripts/python.exe -m pytest tests/unit/test_compute_quota.py -q
"""
from __future__ import annotations

import json

import pytest

from src.core.self_learn_guidance.compute_quota import (
    LBS_DEFAULT_QUOTA,
    LBS_POWER_NOTE_DOWNSAMPLE,
    LBS_QUOTA_BUCKETS,
    LBS_QUOTA_LEDGER_PATH,
    LBS_VERIFY_SCALE,
    allocate_quota,
    append_quota_ledger,
    check_quota,
    default_quota,
    merge_quota_limits,
)


# ---------------------------------------------------------------------------
# 基线与合并
# ---------------------------------------------------------------------------
class TestDefaultsAndMerge:

    def test_three_buckets(self):
        assert set(LBS_QUOTA_BUCKETS) == {"perception", "supply", "verify"}
        assert set(default_quota()) == set(LBS_QUOTA_BUCKETS)

    def test_default_quota_is_deep_copied(self):
        q = default_quota()
        q["supply"]["mem_mb"] = 999.0
        assert LBS_DEFAULT_QUOTA["supply"]["mem_mb"] != 999.0

    def test_merge_override_valid_key(self):
        out = merge_quota_limits({"supply": {"duration_s": 60}})
        assert out["supply"]["duration_s"] == 60.0
        assert out["supply"]["mem_mb"] == LBS_DEFAULT_QUOTA["supply"]["mem_mb"]

    def test_merge_drops_unknown_bucket_and_metric(self):
        out = merge_quota_limits({"gpu": {"mem_mb": 1}, "supply": {"gpu_hours": 2}})
        assert "gpu" not in out                       # 未知桶整体丢弃
        assert "gpu_hours" not in out["supply"]       # 未知计量键丢弃
        assert any("gpu" in d for d in out["__dropped__"])

    def test_merge_drops_non_numeric_and_non_positive(self):
        out = merge_quota_limits({"supply": {"duration_s": "abc", "mem_mb": -5}})
        assert out["supply"]["duration_s"] == LBS_DEFAULT_QUOTA["supply"]["duration_s"]
        assert out["supply"]["mem_mb"] == LBS_DEFAULT_QUOTA["supply"]["mem_mb"]
        assert len(out["__dropped__"]) == 2

    def test_merge_non_dict_input_returns_defaults(self):
        out = merge_quota_limits("garbage")
        assert out["supply"] == LBS_DEFAULT_QUOTA["supply"]


# ---------------------------------------------------------------------------
# 漂移 → 配额再分配
# ---------------------------------------------------------------------------
class TestAllocate:

    def test_stable_unchanged(self):
        base = default_quota()
        out = allocate_quota(base, "stable")
        assert out["limits"] == base
        assert out["perception_downsampled"] is False
        assert out["power_note"] is None

    def test_mild_supply_only(self):
        base = default_quota()
        out = allocate_quota(base, "mild")
        assert out["limits"]["supply"]["duration_s"] == pytest.approx(
            base["supply"]["duration_s"] * 0.8)
        assert out["limits"]["perception"] == base["perception"]

    def test_severe_supply_and_perception_down_with_power_note(self):
        base = default_quota()
        out = allocate_quota(base, "severe")
        assert out["limits"]["supply"]["duration_s"] == pytest.approx(
            base["supply"]["duration_s"] * 0.6)
        assert out["limits"]["perception"]["duration_s"] == pytest.approx(
            base["perception"]["duration_s"] * 0.5)
        assert out["perception_downsampled"] is True
        assert out["power_note"] == LBS_POWER_NOTE_DOWNSAMPLE
        assert out["power_note"] == "INCONCLUSIVE_LOW_POWER"

    @pytest.mark.parametrize("level", ["stable", "mild", "severe"])
    def test_verify_bucket_never_scaled(self, level):
        base = default_quota()
        out = allocate_quota(base, level)
        assert out["limits"]["verify"] == base["verify"]

    def test_verify_scale_constant_guard(self):
        # ⛔ 硬配额语义的常量级守卫：谁改这个值谁就是改「正确性边界」
        assert LBS_VERIFY_SCALE == 1.0

    def test_unknown_level_raises(self):
        with pytest.raises(ValueError):
            allocate_quota(default_quota(), "critical")

    def test_none_limits_falls_back_to_defaults(self):
        out = allocate_quota(None, "stable")
        assert out["limits"] == LBS_DEFAULT_QUOTA


# ---------------------------------------------------------------------------
# 越限裁决
# ---------------------------------------------------------------------------
class TestCheckQuota:

    def test_no_usage_no_overrun(self):
        out = check_quota(None, default_quota())
        assert out["degrade_supply_to_l0"] is False
        assert out["reason_codes"] == []

    def test_missing_keys_treated_as_zero(self):
        out = check_quota({"supply": {}}, default_quota())
        assert out["degrade_supply_to_l0"] is False

    def test_verify_overrun_degrades_supply(self):
        used = {"verify": {"duration_s": 10_000.0}}
        out = check_quota(used, default_quota())
        assert out["verify_overrun"] is True
        assert out["degrade_supply_to_l0"] is True
        assert "QUOTA_VERIFY_OVERRUN" in out["reason_codes"]
        assert "QUOTA_DEGRADED_TO_L0" in out["reason_codes"]

    def test_supply_overrun_degrades(self):
        used = {"supply": {"mem_mb": 5_000.0}}
        out = check_quota(used, default_quota())
        assert out["supply_overrun"] is True
        assert out["degrade_supply_to_l0"] is True

    def test_perception_overrun_no_degrade(self):
        used = {"perception": {"duration_s": 99_999.0}}
        out = check_quota(used, default_quota())
        assert out["perception_overrun"] is True
        assert out["degrade_supply_to_l0"] is False
        assert out["reason_codes"] == []

    def test_under_quota_not_overrun(self):
        used = {"verify": {"duration_s": 1.0}, "supply": {"mem_mb": 1.0}}
        out = check_quota(used, default_quota())
        assert out["degrade_supply_to_l0"] is False

    def test_zero_limit_never_overruns(self):
        alloc = {b: {"mem_mb": 0.0, "duration_s": 0.0} for b in LBS_QUOTA_BUCKETS}
        out = check_quota({"verify": {"duration_s": 10_000.0}}, alloc)
        assert out["verify_overrun"] is False

    def test_reason_codes_in_closed_vocab(self):
        from src.core.self_learn_guidance.supply_contract import LBS_REASON_CODES

        out = check_quota({"verify": {"duration_s": 10_000.0}}, default_quota())
        assert set(out["reason_codes"]) <= set(LBS_REASON_CODES)


# ---------------------------------------------------------------------------
# 账本（路径注入，绝不写生产）
# ---------------------------------------------------------------------------
class TestLedger:

    def test_append_to_tmp_path(self, tmp_path):
        target = tmp_path / "lbsc_quota_ledger.jsonl"
        ret = append_quota_ledger({"kind": "quota_cycle", "cycle": 1}, target)
        assert ret == target
        lines = target.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 1
        rec = json.loads(lines[0])
        assert rec["kind"] == "quota_cycle"
        assert "ts" in rec

    def test_append_appends_not_overwrites(self, tmp_path):
        target = tmp_path / "q.jsonl"
        append_quota_ledger({"n": 1}, target)
        append_quota_ledger({"n": 2}, target)
        lines = target.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 2
        assert json.loads(lines[1])["n"] == 2

    def test_production_ledger_untouched_when_path_injected(self, tmp_path):
        append_quota_ledger({"n": 1}, tmp_path / "q.jsonl")
        assert not LBS_QUOTA_LEDGER_PATH.exists()

    def test_parent_dir_created(self, tmp_path):
        target = tmp_path / "deep" / "nested" / "q.jsonl"
        append_quota_ledger({"n": 1}, target)
        assert target.exists()
