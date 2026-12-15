"""数学理论 → 训练/预测 消费桥（math_theory_bridge）契约。

锁定「消费端只认同周期、status=ok、白名单、有界」的四道门：
  * 陈旧周期 / 降级 / 坏 schema / 缺文件 ⇒ 一律空 dict（行为零变化）；
  * 训练只认 feature_selection_method ∈ {model, rfe}；
  * 预测 alpha 夹到 [0.05, 0.20]，digit_bias_strength 只降不升；
  * 周期日期口径必须与 orchestrator.DATA_FETCH_TIME（23:01 锚点）一致。
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from src.core.research import math_theory_bridge as bridge


def _write(path, **over) -> None:
    payload = {
        "schema": bridge.SCHEMA_DIRECTIVE,
        "cycle_date": "2026-12-15",
        "generated_at": "2026-12-15T23:30:00",
        "status": "ok",
        "apply_to_training": True,
        "apply_to_prediction": True,
        "knobs": {
            "training": {"feature_selection_method": "rfe"},
            "prediction": {
                "probability_shrinkage_alpha": 0.15,
                "digit_bias_strength": 0.125,
            },
        },
        "evidence_sha256": "deadbeef",
    }
    payload.update(over)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def directive(tmp_path, monkeypatch):
    p = tmp_path / "directive.json"
    _write(p)
    monkeypatch.setattr(bridge, "DIRECTIVE_PATH", p)
    bridge._CACHE["entry"] = None
    return p


NOW = datetime(2026, 12, 15, 23, 40)


class TestLoadGate:
    def test_valid_directive_is_accepted(self, directive):
        d = bridge.load_directive(now=NOW)
        assert d and d["status"] == "ok"

    def test_missing_file_is_empty(self, tmp_path, monkeypatch):
        monkeypatch.setattr(bridge, "DIRECTIVE_PATH", tmp_path / "absent.json")
        bridge._CACHE["entry"] = None
        assert bridge.load_directive(now=NOW) == {}

    def test_stale_cycle_is_rejected(self, directive, monkeypatch):
        _write(directive, cycle_date="2026-12-14")
        bridge._CACHE["entry"] = None
        assert bridge.load_directive(now=NOW) == {}

    def test_degraded_status_is_rejected(self, directive):
        _write(directive, status="degraded")
        bridge._CACHE["entry"] = None
        assert bridge.load_directive(now=NOW) == {}

    def test_timeout_status_is_rejected(self, directive):
        _write(directive, status="timeout")
        bridge._CACHE["entry"] = None
        assert bridge.load_directive(now=NOW) == {}

    def test_bad_schema_is_rejected(self, directive):
        _write(directive, schema="pl5.other/1.0")
        bridge._CACHE["entry"] = None
        assert bridge.load_directive(now=NOW) == {}

    def test_too_old_generated_at_is_rejected(self, directive):
        _write(directive, generated_at="2026-12-10T23:30:00")
        bridge._CACHE["entry"] = None
        assert bridge.load_directive(now=NOW) == {}

    def test_corrupt_json_is_rejected(self, tmp_path, monkeypatch):
        p = tmp_path / "bad.json"
        p.write_text("{not json", encoding="utf-8")
        monkeypatch.setattr(bridge, "DIRECTIVE_PATH", p)
        bridge._CACHE["entry"] = None
        assert bridge.load_directive(now=NOW) == {}


class TestTrainingOverrides:
    def test_whitelisted_method_passes(self, directive):
        assert bridge.training_overrides(now=NOW) == {"feature_selection_method": "rfe"}

    def test_unknown_method_is_dropped(self, directive):
        _write(
            directive,
            knobs={"training": {"feature_selection_method": "garbage"}},
        )
        bridge._CACHE["entry"] = None
        assert bridge.training_overrides(now=NOW) == {}

    def test_apply_flag_off_blocks_override(self, directive):
        _write(directive, apply_to_training=False)
        bridge._CACHE["entry"] = None
        assert bridge.training_overrides(now=NOW) == {}


class TestPredictionOverrides:
    def test_values_are_bounded(self, directive):
        ov = bridge.prediction_overrides(now=NOW)
        assert ov["probability_shrinkage_alpha"] == 0.15
        assert ov["digit_bias_strength"] == 0.125

    def test_alpha_clamped_to_range(self, directive):
        _write(
            directive,
            knobs={"prediction": {"probability_shrinkage_alpha": 0.9}},
        )
        bridge._CACHE["entry"] = None
        assert bridge.prediction_overrides(now=NOW)["probability_shrinkage_alpha"] == 0.20

    def test_digit_strength_never_increases_configured(self, directive):
        _write(directive, knobs={"prediction": {"digit_bias_strength": 0.45}})
        bridge._CACHE["entry"] = None
        ov = bridge.prediction_overrides(configured_strength=0.25, now=NOW)
        assert ov["digit_bias_strength"] == 0.25

    def test_apply_flag_off_blocks_override(self, directive):
        _write(directive, apply_to_prediction=False)
        bridge._CACHE["entry"] = None
        assert bridge.prediction_overrides(now=NOW) == {}

    def test_describe_reports_availability(self, directive):
        info = bridge.describe(now=NOW)
        assert info["available"] is True
        assert info["cycle_date"] == "2026-12-15"


class TestCycleAnchorConsistency:
    def test_matches_orchestrator_anchor(self):
        """桥的周期日期口径必须与 orchestrator.DATA_FETCH_TIME（23:01）一致。"""
        from src.core.workflow.orchestrator import DATA_FETCH_TIME

        assert bridge.CYCLE_ANCHOR == DATA_FETCH_TIME
        assert bridge.current_cycle_date(datetime(2026, 12, 15, 23, 0)) == "2026-12-14"
        assert bridge.current_cycle_date(datetime(2026, 12, 15, 23, 1)) == "2026-12-15"
        assert bridge.current_cycle_date(datetime(2026, 12, 16, 0, 30)) == "2026-12-15"
