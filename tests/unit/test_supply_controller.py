"""tests/unit/test_supply_controller.py

【LBSC M1 2026-10-17】影子供给裁决点回归锁（SDD §4.2 / §4.3 / §6.2）。

核心裁决语义：
  - 默认 OFF → ``evaluate_cycle`` **零副作用**（零变更铁律）；
  - M1 生效模式恒 shadow → 每张契约 ``landable=False`` + ``landing=deferred``；
  - 双触发源解耦：源 B（漂移收缩）**不要求 EDGE**，方向恒为收缩；
  - 白名单收窄：regularization_multiplier / enable_incremental 只进延迟项；
  - 幂等（dedupe_key）；账本双写且路径可注入；账本写失败必须留痕不静默。

⛔ 本文件全程 tmp_path 注入账本路径，绝不写生产 logs/。
运行: venv/Scripts/python.exe -m pytest tests/unit/test_supply_controller.py -q
"""
from __future__ import annotations

import json

import pytest

from src.core.self_learn_guidance.compute_quota import default_quota
from src.core.self_learn_guidance.supply_contract import LBS_DRIFT_LEVELS
from src.core.self_learn_guidance.supply_controller import (
    LBS_DRIFT_KNOB_TARGETS,
    LBS_SUPPLY_LEDGER_PATH,
    SupplyConfig,
    SupplyController,
)


def make_controller(tmp_path, **cfg_overrides) -> SupplyController:
    """开启态控制器（账本注入 tmp）；默认 shadow + 双源开启，便于逐场景关闭。"""
    cfg = SupplyConfig(
        enabled=True,
        mode="shadow",
        effective_mode="shadow",
        edge_supply_enabled=cfg_overrides.pop("edge_supply_enabled", True),
        drift_supply_enabled=cfg_overrides.pop("drift_supply_enabled", True),
        quota=cfg_overrides.pop("quota", default_quota()),
    )
    return SupplyController(
        cfg,
        ledger_path=tmp_path / "lbsc_supply_ledger.jsonl",
        quota_ledger_path=tmp_path / "lbsc_quota_ledger.jsonl",
    )


# ---------------------------------------------------------------------------
# 铁律：默认 OFF -> 零副作用
# ---------------------------------------------------------------------------
class TestDisabledByDefault:

    def test_disabled_zero_side_effect(self, tmp_path):
        c = SupplyController(  # 不传 config -> load_supply_config 默认全 OFF
            None,
            ledger_path=tmp_path / "s.jsonl",
            quota_ledger_path=tmp_path / "q.jsonl",
        )
        out = c.evaluate_cycle({"cycle": 1, "drift_level": "severe"})
        assert out["ran"] is False
        assert out["reason_codes"] == ["SUPPLY_DISABLED"]
        assert out["contracts"] == []
        assert out["supply_ledger_written"] is False
        assert out["quota_ledger_written"] is False
        assert not (tmp_path / "s.jsonl").exists()
        assert not (tmp_path / "q.jsonl").exists()

    def test_production_ledger_never_created(self, tmp_path):
        make_controller(tmp_path).evaluate_cycle({"cycle": 1, "drift_level": "severe"})
        assert not LBS_SUPPLY_LEDGER_PATH.exists()


# ---------------------------------------------------------------------------
# 双触发源
# ---------------------------------------------------------------------------
class TestDriftSource:

    def test_mild_yields_two_whitelisted_knob_contracts(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle(
            {"cycle": 2026276, "drift_level": "mild",
             "evidence_ref": "models/horizon_drift_state.json"})
        acts = [c["actuator"] for c in out["contracts"]]
        assert acts == ["replay_weight", "training_guidance"]
        assert "DRIFT_MILD_CONTRACTION" in out["reason_codes"]

    def test_contracts_are_contraction_direction(self, tmp_path):
        # ⛔ SDD §4.2 反例约束：源 B 只允许收缩（乘子<1 / 窗口<0），绝不反向押注
        out = make_controller(tmp_path).evaluate_cycle({"cycle": 1, "drift_level": "severe"})
        mag = {c["magnitude"]["metric"]: c["magnitude"]["requested"]
               for c in out["contracts"]}
        assert mag["sample_weight_multiplier"] < 1.0
        assert mag["train_window_adjust_pct"] < 0.0

    def test_severe_clamped_with_raw_preserved(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle({"cycle": 1, "drift_level": "severe"})
        m = {c["magnitude"]["metric"]: c["magnitude"] for c in out["contracts"]}
        sw = m["sample_weight_multiplier"]
        tw = m["train_window_adjust_pct"]
        assert sw["requested_raw"] == pytest.approx(0.5)   # PR-R2 默认（越界）
        assert sw["requested"] == pytest.approx(0.80)      # 裁到白名单下界
        assert tw["requested_raw"] == pytest.approx(-0.40)  # scale 0.6 -> -0.40
        assert tw["requested"] == pytest.approx(-0.15)      # 裁到 ±15% 上限
        for one in (sw, tw):
            assert one["applied"] is None
            assert one["bound_ref"].startswith("LBS_KNOB_BOUNDS:")
        assert any("BOUND_CLAMPED" in c["reason_codes"] for c in out["contracts"])

    def test_recommendation_overrides_window_target(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle(
            {"cycle": 1, "drift_level": "severe",
             "drift_recommendation": {"adjustments": {"train_window_scale": 0.7}}})
        tw = [c for c in out["contracts"]
              if c["magnitude"]["metric"] == "train_window_adjust_pct"][0]
        assert tw["magnitude"]["requested_raw"] == pytest.approx(-0.30)

    def test_non_whitelist_recommendations_only_deferred(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle(
            {"cycle": 1, "drift_level": "severe",
             "drift_recommendation": {"adjustments": {
                 "regularization_multiplier": 1.5,
                 "enable_incremental": True,
                 "train_window_scale": 0.6}}})
        items = {d["item"] for d in out["unlandable_recommendations"]}
        assert {"regularization_multiplier", "enable_incremental"} <= items
        for d in out["unlandable_recommendations"]:
            assert d["reason"] == "KNOB_WHITELIST_OUT_OF_SCOPE"
        # 延迟项绝不进契约流
        metrics = {c["magnitude"]["metric"] for c in out["contracts"]}
        assert "regularization_multiplier" not in metrics

    def test_stable_is_explicit_no_action(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle({"cycle": 1, "drift_level": "stable"})
        assert out["contracts"] == []
        assert "DRIFT_STABLE_NO_ACTION" in out["reason_codes"]

    def test_unknown_level_rejected_but_observable(self, tmp_path):
        # ⛔ SDD §2.6 口径盲区收口：critical 在活枚举外 -> 拒绝并留痕，绝不猜
        out = make_controller(tmp_path).evaluate_cycle({"cycle": 1, "drift_level": "critical"})
        assert out["contracts"] == []
        assert "DRIFT_LEVEL_UNKNOWN" in out["reason_codes"]
        # 零契约也写周期摘要（「感知被消费且可观测」，fail-closed 而非静默）
        assert out["supply_ledger_written"] is True

    def test_drift_source_disabled(self, tmp_path):
        c = make_controller(tmp_path, drift_supply_enabled=False)
        out = c.evaluate_cycle({"cycle": 1, "drift_level": "severe"})
        assert out["contracts"] == []

    def test_no_drift_level_treated_stable(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle({"cycle": 1})
        assert out["contracts"] == []
        assert "DRIFT_STABLE_NO_ACTION" in out["reason_codes"]


class TestEdgeSource:

    def test_edge_with_magnitude_builds_soft_bias_contract(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle(
            {"cycle": 1, "gate_verdict": "EDGE_DETECTED", "edge_bias_requested": 0.02})
        edge = [c for c in out["contracts"] if c["trigger_kind"] == "edge"]
        assert len(edge) == 1
        assert edge[0]["actuator"] == "soft_bias"
        assert edge[0]["magnitude"]["requested"] == pytest.approx(0.02)
        assert edge[0]["magnitude"]["epsilon_ref"] == "EPS_CARD"
        assert "EDGE_POSITIVE_BIAS" in edge[0]["reason_codes"]

    def test_edge_without_magnitude_deferred_not_fabricated(self, tmp_path):
        # 影子期不虚构量级：需既有 soft_bias 通道提供 ‖Δ‖₁，缺失只记延迟项
        out = make_controller(tmp_path).evaluate_cycle(
            {"cycle": 1, "gate_verdict": "EDGE_DETECTED"})
        assert [c for c in out["contracts"] if c["trigger_kind"] == "edge"] == []
        assert any(d["item"] == "edge_positive_bias"
                   for d in out["unlandable_recommendations"])

    def test_edge_source_disabled(self, tmp_path):
        c = make_controller(tmp_path, edge_supply_enabled=False)
        out = c.evaluate_cycle({"cycle": 1, "gate_verdict": "EDGE_DETECTED",
                                "edge_bias_requested": 0.02})
        assert [c for c in out["contracts"] if c["trigger_kind"] == "edge"] == []


# ---------------------------------------------------------------------------
# M1 结构性零落地 + 口径
# ---------------------------------------------------------------------------
class TestM1NoLanding:

    def test_every_contract_landable_false_and_deferred(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle(
            {"cycle": 1, "drift_level": "severe", "gate_verdict": "EDGE_DETECTED",
             "edge_bias_requested": 0.02})
        assert out["contracts"], "须有契约才可断言"
        for rec in out["contracts"]:
            assert rec["landable"] is False
            assert rec["landing"]["status"] == "deferred"
            assert rec["landing"]["reason"] == "MODE_SHADOW_NO_LANDING"
            assert rec["magnitude"]["applied"] is None
            # ADR-D 预注册后：执行器已注册 SEA（sea_registered=True），
            # SEA_UNREGISTERED 不再出现在 reason_codes（防该分支误触发）
            assert rec["sea_registered"] is True
            assert "SEA_UNREGISTERED" not in rec["reason_codes"]

    def test_no_blind_spot_map_covers_every_level(self):
        # ⛔ SDD §2.6：三档都必须有**显式**动作映射（stable = 显式无动作）
        assert set(LBS_DRIFT_KNOB_TARGETS) == set(LBS_DRIFT_LEVELS)

    def test_targets_are_all_contraction(self):
        for level, knobs in LBS_DRIFT_KNOB_TARGETS.items():
            if level == "stable":
                assert knobs == {}
                continue
            assert knobs["sample_weight_multiplier"] < 1.0
            assert knobs["train_window_scale"] < 1.0


# ---------------------------------------------------------------------------
# 配额越限 → 供给降 L0
# ---------------------------------------------------------------------------
class TestQuotaDegrade:

    def test_verify_overrun_degrades_all_contracts_to_l0(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle(
            {"cycle": 1, "drift_level": "mild",
             "quota_usage": {"verify": {"duration_s": 10_000.0}}})
        assert out["quota"]["verdict"]["verify_overrun"] is True
        assert out["quota"]["verdict"]["degrade_supply_to_l0"] is True
        assert out["contracts"], "须有契约"
        for rec in out["contracts"]:
            assert rec["strength"] == "L0_OBSERVE"
            assert "L0_OBSERVE_ONLY" in rec["reason_codes"]
        assert "QUOTA_VERIFY_OVERRUN" in out["reason_codes"]
        assert "QUOTA_DEGRADED_TO_L0" in out["reason_codes"]

    def test_severe_autodownsamples_with_power_note(self, tmp_path):
        out = make_controller(tmp_path).evaluate_cycle({"cycle": 1, "drift_level": "severe"})
        assert out["quota"]["reallocation"]["supply_scale"] == pytest.approx(0.6)
        assert out["quota"]["reallocation"]["verify_scale"] == pytest.approx(1.0)
        assert out["quota"]["power_note"] == "INCONCLUSIVE_LOW_POWER"
        assert "PERCEPTION_DOWNSAMPLED" in out["reason_codes"]


# ---------------------------------------------------------------------------
# 幂等 / 账本 / 失败留痕
# ---------------------------------------------------------------------------
class TestIdempotencyAndLedger:

    def test_same_cycle_deduped(self, tmp_path):
        c = make_controller(tmp_path)
        first = c.evaluate_cycle({"cycle": 2026276, "drift_level": "severe"})
        second = c.evaluate_cycle({"cycle": 2026276, "drift_level": "severe"})
        assert len(first["contracts"]) == 2
        assert second["contracts"] == []
        assert second["skipped_duplicates"] == 2

    def test_different_cycle_not_deduped(self, tmp_path):
        c = make_controller(tmp_path)
        c.evaluate_cycle({"cycle": 1, "drift_level": "severe"})
        second = c.evaluate_cycle({"cycle": 2, "drift_level": "severe"})
        assert len(second["contracts"]) == 2

    def test_ledgers_written_and_shapes(self, tmp_path):
        s_path = tmp_path / "lbsc_supply_ledger.jsonl"
        q_path = tmp_path / "lbsc_quota_ledger.jsonl"
        c = SupplyController(
            SupplyConfig(enabled=True, mode="shadow", effective_mode="shadow",
                         drift_supply_enabled=True, quota=default_quota()),
            ledger_path=s_path, quota_ledger_path=q_path)
        c.evaluate_cycle({"cycle": 7, "drift_level": "mild"})
        s_lines = s_path.read_text(encoding="utf-8").strip().splitlines()
        q_lines = q_path.read_text(encoding="utf-8").strip().splitlines()
        # 1 条周期摘要 + 2 条契约
        assert len(s_lines) == 3
        assert len(q_lines) == 1
        head = json.loads(s_lines[0])
        assert head["kind"] == "cycle_summary"
        for line in s_lines[1:]:
            rec = json.loads(line)
            for key in ("contract_id", "actuator", "magnitude", "mode",
                        "reason_codes", "landable", "landing"):
                assert key in rec, key
        qrec = json.loads(q_lines[0])
        assert qrec["kind"] == "quota_cycle"
        assert "power_note" in qrec and "verdict" in qrec

    def test_zero_contract_still_writes_cycle_summary(self, tmp_path):
        s_path = tmp_path / "s.jsonl"
        c = SupplyController(
            SupplyConfig(enabled=True, mode="shadow", effective_mode="shadow"),
            ledger_path=s_path, quota_ledger_path=tmp_path / "q.jsonl")
        out = c.evaluate_cycle({"cycle": 1, "drift_level": "stable"})
        assert out["contracts"] == []
        assert out["supply_ledger_written"] is True
        assert len(s_path.read_text(encoding="utf-8").strip().splitlines()) == 1

    def test_ledger_write_failure_is_loud_not_silent(self, tmp_path):
        # 把账本路径指到一个**目录** -> open 必失败 -> 必须 LEDGER_WRITE_FAILED 留痕
        bad_dir = tmp_path / "not_a_file"
        bad_dir.mkdir()
        c = SupplyController(
            SupplyConfig(enabled=True, mode="shadow", effective_mode="shadow",
                         drift_supply_enabled=True, quota=default_quota()),
            ledger_path=bad_dir, quota_ledger_path=tmp_path / "q.jsonl")
        out = c.evaluate_cycle({"cycle": 1, "drift_level": "severe"})
        assert "LEDGER_WRITE_FAILED" in out["reason_codes"]
        assert out["supply_ledger_written"] is False
        # 配额账本不受供给账本失败影响（独立留痕）
        assert out["quota_ledger_written"] is True

    def test_summary_reason_codes_always_in_closed_vocab(self, tmp_path):
        from src.core.self_learn_guidance.supply_contract import LBS_REASON_CODES

        out = make_controller(tmp_path).evaluate_cycle(
            {"cycle": 1, "drift_level": "severe", "gate_verdict": "EDGE_DETECTED",
             "quota_usage": {"verify": {"duration_s": 99_999.0}}})
        assert set(out["reason_codes"]) <= set(LBS_REASON_CODES)
