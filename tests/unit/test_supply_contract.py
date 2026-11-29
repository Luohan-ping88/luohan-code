"""tests/unit/test_supply_contract.py

【LBSC M1 2026-10-17】供给契约回归锁（SDD §4.1 / §6.2）。

覆盖：
  - 校验器：字段完备 / 有界（epsilon 与旋钮两种口径）/ 可回滚 / 受控词表 / 枚举
  - 生命周期：TTL 过期不参与落地
  - 有界裁剪：clamp_knob / train_window_scale -> train_window_adjust_pct 映射
  - **同步守卫**：LBS_KNOB_WHITELIST ≡ guidance_bridge.K5_FIELD_WHITELIST（防镜像漂移）
    LBS_DRIFT_LEVELS ≡ drift_detector.DriftLevel 活枚举（防口径盲区回流）
  - 落地裁决：M1 生效模式恒 shadow -> 恒 MODE_SHADOW_NO_LANDING

本文件不写任何生产路径；不依赖真实 logs/。
运行: venv/Scripts/python.exe -m pytest tests/unit/test_supply_contract.py -q
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest

from src.core.self_learn_guidance.supply_contract import (
    EPS_REF_BOUNDS,
    LBS_ACTUATORS,
    LBS_DRIFT_LEVELS,
    LBS_KNOB_BOUNDS,
    LBS_KNOB_WHITELIST,
    LBS_REASON_CODES,
    LBS_SUPPLY_MODES,
    clamp_knob,
    is_expired,
    landing_allowed,
    make_contract,
    set_dedupe_key,
    to_ledger_record,
    train_window_scale_to_adjust_pct,
    validate_contract,
)


def make_valid_contract(**overrides):
    """一张合法契约（软偏置口径：epsilon_ref 预算 + 可回滚 + 有证据）。"""
    base = dict(
        actuator="soft_bias",
        trigger_kind="edge",
        trigger_level="EDGE_DETECTED",
        evidence_ref="results/direction_cards/latest.json",
        cycle=2026276,
        magnitude={
            "metric": "l1_distance_to_default",
            "requested": 0.01,
            "applied": None,
            "epsilon_ref": "EPS_CARD",
        },
        rollback_ref="restore_default:model_weights",
        reason_codes=["EDGE_POSITIVE_BIAS"],
    )
    base.update(overrides)
    return make_contract(**base)


# ---------------------------------------------------------------------------
# 校验器
# ---------------------------------------------------------------------------
class TestValidateContract:

    def test_valid_contract_passes(self):
        assert validate_contract(make_valid_contract()) == []

    def test_missing_rollback_ref_rejected(self):
        c = make_valid_contract(rollback_ref="")
        assert "rollback_ref_missing" in validate_contract(c)

    def test_missing_evidence_ref_rejected(self):
        c = make_valid_contract(evidence_ref="")
        assert "evidence_ref_missing" in validate_contract(c)

    @pytest.mark.parametrize("field", ["actuator", "mode", "trigger_kind"])
    def test_enum_fields_rejected_when_out_of_vocab(self, field):
        c = make_valid_contract(**{field: "__not_in_enum__"})
        assert any(v.startswith(field) for v in validate_contract(c))

    def test_magnitude_exceeding_epsilon_rejected(self):
        c = make_valid_contract(
            magnitude={"metric": "l1_distance_to_default", "requested": 0.5,
                       "applied": None, "epsilon_ref": "EPS_CARD"})
        assert "magnitude_exceeds_epsilon:EPS_CARD" in validate_contract(c)

    def test_unknown_epsilon_ref_rejected(self):
        c = make_valid_contract(
            magnitude={"metric": "x", "requested": 0.01, "applied": None,
                       "epsilon_ref": "EPS_HUGE"})
        assert "unknown_epsilon_ref:EPS_HUGE" in validate_contract(c)

    def test_unbounded_magnitude_rejected(self):
        c = make_valid_contract(
            magnitude={"metric": "x", "requested": 0.01, "applied": None})
        assert "magnitude_unbounded" in validate_contract(c)

    def test_non_numeric_requested_rejected(self):
        c = make_valid_contract(
            magnitude={"metric": "x", "requested": "0.01", "applied": None,
                       "epsilon_ref": "EPS_CARD"})
        assert "magnitude_requested_not_numeric" in validate_contract(c)

    def test_missing_metric_rejected(self):
        c = make_valid_contract(
            magnitude={"requested": 0.01, "applied": None, "epsilon_ref": "EPS_CARD"})
        assert "magnitude_metric_missing" in validate_contract(c)

    def test_free_text_reason_code_rejected(self):
        c = make_valid_contract(reason_codes=["我觉得可以放大一点"])
        assert any(v.startswith("unknown_reason_code") for v in validate_contract(c))

    def test_ttl_non_positive_rejected(self):
        c = make_valid_contract(ttl_hours=0)
        assert "ttl_hours_non_positive" in validate_contract(c)

    def test_knob_bound_contract_valid_in_range(self):
        c = make_valid_contract(
            actuator="training_guidance",
            trigger_kind="drift",
            magnitude={"metric": "train_window_adjust_pct", "requested": -0.15,
                       "applied": None, "epsilon_ref": None,
                       "bound_ref": "LBS_KNOB_BOUNDS:train_window_adjust_pct"})
        assert validate_contract(c) == []

    def test_knob_out_of_bounds_rejected(self):
        c = make_valid_contract(
            magnitude={"metric": "sample_weight_multiplier", "requested": 0.5,
                       "applied": None, "epsilon_ref": None,
                       "bound_ref": "LBS_KNOB_BOUNDS:sample_weight_multiplier"})
        assert any(v.startswith("magnitude_out_of_knob_bounds") for v in validate_contract(c))

    def test_unknown_cost_quota_key_rejected(self):
        c = make_valid_contract(cost_quota={"gpu_hours": 1})
        assert "unknown_cost_quota_key:gpu_hours" in validate_contract(c)


# ---------------------------------------------------------------------------
# 生命周期：TTL
# ---------------------------------------------------------------------------
class TestTtl:

    def test_fresh_not_expired(self):
        c = make_valid_contract()
        assert is_expired(c) is False

    def test_expired_after_ttl(self):
        c = make_valid_contract(ttl_hours=1)
        later = datetime.now() + timedelta(hours=2)
        assert is_expired(c, now=later) is True

    def test_missing_created_at_treated_expired(self):
        c = make_valid_contract()
        c.created_at = ""
        assert is_expired(c) is True

    def test_landing_denied_when_expired(self):
        c = make_valid_contract(ttl_hours=1)
        c.created_at = (datetime.now() - timedelta(hours=3)).isoformat(timespec="seconds")
        c.sea_ref = 0.02  # 假定 SEA 已注册（M2 前置满足），专测 TTL 分支
        ok, why = landing_allowed(c, mode="enforce")
        assert ok is False
        assert why == "TTL_EXPIRED"


# ---------------------------------------------------------------------------
# 有界裁剪助手
# ---------------------------------------------------------------------------
class TestClamp:

    def test_within_bounds_untouched(self):
        v, clamped = clamp_knob("sample_weight_multiplier", 1.0)
        assert (v, clamped) == (1.0, False)

    def test_below_floor_clamped(self):
        v, clamped = clamp_knob("sample_weight_multiplier", 0.5)
        assert v == pytest.approx(0.80)
        assert clamped is True

    def test_above_ceiling_clamped(self):
        v, clamped = clamp_knob("sample_weight_multiplier", 1.5)
        assert v == pytest.approx(1.25)
        assert clamped is True

    def test_window_pct_symmetric_bounds(self):
        lo, hi = LBS_KNOB_BOUNDS["train_window_adjust_pct"]
        assert lo == pytest.approx(-0.15) and hi == pytest.approx(0.15)
        v, clamped = clamp_knob("train_window_adjust_pct", -0.40)
        assert v == pytest.approx(-0.15) and clamped is True

    def test_non_whitelist_knob_raises(self):
        with pytest.raises(ValueError):
            clamp_knob("regularization_multiplier", 1.5)

    def test_scale_to_pct_mapping(self):
        assert train_window_scale_to_adjust_pct(1.0) == pytest.approx(0.0)
        assert train_window_scale_to_adjust_pct(0.85) == pytest.approx(-0.15)
        assert train_window_scale_to_adjust_pct(0.60) == pytest.approx(-0.40)


# ---------------------------------------------------------------------------
# 同步守卫（防镜像漂移 / 防口径盲区回流）
# ---------------------------------------------------------------------------
class TestVocabSyncGuards:

    def test_knob_whitelist_matches_guidance_bridge(self):
        # 真源 = guidance_bridge.K5_FIELD_WHITELIST（SDD §2.5 误写 constants.py，
        # 实测在 guidance_bridge.py:79-82）。镜像必须逐值相等。
        from src.core.self_learn_guidance.guidance_bridge import K5_FIELD_WHITELIST

        assert LBS_KNOB_WHITELIST == K5_FIELD_WHITELIST
        assert set(LBS_KNOB_BOUNDS) == set(K5_FIELD_WHITELIST)

    def test_drift_levels_cover_live_enum(self):
        # 真源 = src/core/adaptive/drift_detector.DriftLevel（stable/mild/severe）。
        # ⛔ SDD §2.6：super_learning 的 {"severe","critical"} 判定里 critical 永不
        # 出现 -> 供给层**不引入** critical，且必须覆盖全部活枚举（禁盲区）。
        from src.core.adaptive.drift_detector import DriftLevel

        live = {m.value for m in DriftLevel}
        assert live == set(LBS_DRIFT_LEVELS)
        assert "critical" not in LBS_DRIFT_LEVELS

    def test_reason_codes_closed_and_normalized(self):
        assert len(LBS_REASON_CODES) == len(set(LBS_REASON_CODES))
        for code in LBS_REASON_CODES:
            assert re.fullmatch(r"[A-Z0-9_]+", code), code

    def test_eps_bounds_match_constants(self):
        from src.core.self_learn_guidance.constants import EPS_CARD, EPS_CYCLE

        assert EPS_REF_BOUNDS == {"EPS_CARD": EPS_CARD, "EPS_CYCLE": EPS_CYCLE}

    def test_actuator_enum_matches_sdd(self):
        assert LBS_ACTUATORS == (
            "soft_bias", "training_guidance", "replay_weight",
            "lr_schedule", "freeze_auto_apply",
        )
        assert LBS_SUPPLY_MODES == ("shadow", "gray", "enforce")


# ---------------------------------------------------------------------------
# SEA 结构闸（【ADR-D 2026-10-17】客户授权预注册后的守卫）
# ---------------------------------------------------------------------------
class TestSeaGate:

    def test_sdd_actuators_registered_at_authorized_sea(self):
        # 【ADR-D 2026-10-17】客户全权授权预注册后：5 个供给执行器全部入表 @0.02。
        # 【ADR-05 修订 2026-11-07】客户令「打通剩余两条断链」追加授权 4 个 OC
        # 学习写回候选产物（=oc_learning_writeback.CANDIDATE_ARTIFACTS）。
        # 注册≠解锁：落地还须双门证据 + 通道/apply 开关；supply 落地仍被
        # mode∈{gray,enforce}（现被守卫恒回退 shadow）+ landing_enabled 双钥匙拦住。
        from src.core.observability.oc_learning_writeback import CANDIDATE_ARTIFACTS
        from src.core.self_learn_guidance.constants import SEA_REGISTRY, get_sea

        for act in LBS_ACTUATORS:
            assert get_sea(act) == 0.02
            assert act in SEA_REGISTRY
        for act in CANDIDATE_ARTIFACTS:
            assert get_sea(act) == 0.02
        # 防散点漂移：注册表 10+4=14 键且值统一 0.02
        assert len(SEA_REGISTRY) == 14
        assert set(SEA_REGISTRY.values()) == {0.02}
        assert set(CANDIDATE_ARTIFACTS) <= set(SEA_REGISTRY)

    def test_make_contract_carries_authorized_sea_and_landable_false(self):
        c = make_valid_contract()
        assert c.sea_ref == 0.02
        assert c.landable is False

    def test_landing_shadow_first_reason(self):
        ok, why = landing_allowed(make_valid_contract(), mode="shadow")
        assert ok is False and why == "MODE_SHADOW_NO_LANDING"

    def test_landing_gray_passes_sea_hits_m2_gate(self):
        # SEA 预注册后 soft_bias 的 sea_ref=0.02 -> gray 档穿过 SEA 闸，撞到 M2 门
        ok, why = landing_allowed(make_valid_contract(), mode="gray")
        assert ok is False and why == "MODE_GRAY_NOT_ENABLED_M2"

    def test_unregistered_actuator_still_hits_sea_gate(self):
        # SEA 负向锁（防 SEA_UNREGISTERED 分支变死代码）：未注册执行器不在
        # LBS_ACTUATORS 也没关系——make_contract 不查枚举，validate 才查；
        # sea_ref 应为 None -> gray 档撞 SEA_UNREGISTERED。
        c = make_valid_contract(actuator="__synthetic_unregistered__")
        assert c.sea_ref is None
        ok, why = landing_allowed(c, mode="gray")
        assert ok is False and why == "SEA_UNREGISTERED"


# ---------------------------------------------------------------------------
# 台账记录
# ---------------------------------------------------------------------------
class TestLedgerRecord:

    def test_required_keys_present(self):
        c = make_valid_contract()
        set_dedupe_key(c, "sample_weight_multiplier")
        rec = to_ledger_record(c)
        for key in ("contract_id", "actuator", "mode", "reason_codes",
                    "magnitude", "landable", "landing", "dedupe_key",
                    "sea_registered"):
            assert key in rec, key
        assert rec["magnitude"]["requested"] == 0.01
        assert rec["magnitude"]["applied"] is None
        assert rec["sea_registered"] is True  # ADR-D 预注册后 soft_bias 已入表

    def test_dedupe_key_format(self):
        c = make_valid_contract(cycle=2026276, trigger_kind="drift")
        key = set_dedupe_key(c, "sample_weight_multiplier")
        assert key == "2026276|soft_bias|drift|sample_weight_multiplier"

    def test_contract_id_prefix(self):
        c = make_valid_contract(cycle=2026276)
        assert c.contract_id.startswith("LBSC-2026276-soft_bias-edge-")
