"""W2 回归锁：门二候选**覆盖度**四态（只读标注，**不参与放行/分类**）。

锁的是一条**诚实性**性质（ADR-01「保守优先」）：不得把「**没法测**」渲染成「已测且无效应」。
故必须在机器可读的字段上区分：
  - ``not_applicable_no_weight_candidate`` —— 结构性不适用（候选非权重向量：regime / orientation_head）；
  - ``not_wired``                          —— **有权重型候选但本路径未接线**（experience_replay）；
  - ``no_data_transient``                  —— 已接线但瞬时缺数据（文件缺失/为空）；
  - ``wired``                              —— 已接线且有真实 6 模型权重候选。

并锁住「四态一律不得升格」：``double_gate_passed=False``、``overall ∉ {EDGE, NO_ACTIONABLE_EDGE}``。
另锁「**不得**为不适用执行器硬造代理」（不得扩 ``_WEIGHT_FILES``、不得伪造权重）。
纯只读；不 import monitor.*。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.observability import FileBackedEffectDataProvider, NullEffectDataProvider  # noqa: E402
from src.core.observability.oc_effect_data import (  # noqa: E402
    _NOT_WIRED_CANDIDATE,
    _NO_WEIGHT_CANDIDATE,
    Gate2Status,
)

_ALL_STATES = (Gate2Status.WIRED, Gate2Status.NOT_WIRED,
               Gate2Status.NOT_APPLICABLE, Gate2Status.NO_DATA_TRANSIENT)


def test_w2_state_enum_is_frozen():
    assert Gate2Status.WIRED == "wired"
    assert Gate2Status.NOT_WIRED == "not_wired"
    assert Gate2Status.NOT_APPLICABLE == "not_applicable_no_weight_candidate"
    assert Gate2Status.NO_DATA_TRANSIENT == "no_data_transient"


def test_w2_weight_files_not_expanded():
    """硬约束：不得为不适用执行器扩 ``_WEIGHT_FILES``（扩面须另立项 + 预注册）。"""
    assert set(FileBackedEffectDataProvider._WEIGHT_FILES) == {"ensemble_weights", "regret"}


def test_w2_regime_and_orientation_head_are_structurally_not_applicable(tmp_path):
    """候选为非权重向量 ⇒ 结构性不适用（且**不得**硬造代理）。"""
    p = FileBackedEffectDataProvider(tmp_path)
    for a in ("regime", "orientation_head"):
        assert p.paired_diffs(a) == []
        assert p.last_gate2_status == Gate2Status.NOT_APPLICABLE
        assert p.last_gate2_reason and a in _NO_WEIGHT_CANDIDATE


def test_w2_experience_replay_is_not_wired_not_no_data(tmp_path):
    """关键区分：有候选但未接线 ⇒ ``not_wired``，**不得**冒充 ``no_data_transient``。"""
    p = FileBackedEffectDataProvider(tmp_path)
    assert p.paired_diffs("experience_replay") == []
    assert p.last_gate2_status == Gate2Status.NOT_WIRED
    assert p.last_gate2_status != Gate2Status.NO_DATA_TRANSIENT
    assert "experience_replay" in _NOT_WIRED_CANDIDATE
    assert p.last_gate2_reason


def test_w2_unregistered_actuator_is_not_applicable(tmp_path):
    p = FileBackedEffectDataProvider(tmp_path)
    assert p.paired_diffs("no_such_actuator") == []
    assert p.last_gate2_status == Gate2Status.NOT_APPLICABLE


def test_w2_registered_without_file_is_transient(tmp_path):
    """已登记但文件缺失 ⇒ 瞬时缺数据（可恢复），与「不适用」区分。"""
    p = FileBackedEffectDataProvider(tmp_path)
    assert p.paired_diffs("regret") == []
    assert p.last_gate2_status == Gate2Status.NO_DATA_TRANSIENT


def test_w2_registered_with_file_is_wired(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "regret_weights.json").write_text(
        json.dumps({"weights": {"stacking": 0.5, "hmm": 0.5}}), encoding="utf-8")
    p = FileBackedEffectDataProvider(tmp_path)
    cand, status, reason = p._cand_weights_with_status("regret")
    assert cand and status == Gate2Status.WIRED and reason


def test_w2_null_provider_status():
    assert NullEffectDataProvider().last_gate2_status == Gate2Status.NO_DATA_TRANSIENT


@pytest.mark.parametrize("state", _ALL_STATES)
def test_w2_status_never_upgrades_release_or_classification(tmp_path, monkeypatch, state):
    """四态一律：不放行、不写回、分类不得升格为 EDGE / NO_ACTIONABLE_EDGE。"""
    from src.core.observability import oc_control as OC

    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    monkeypatch.setattr(
        OC, "_import_gates",
        lambda: (lambda *a, **k: {}, "EDGE_DETECTED", lambda *a, **k: ("NO_DATA", {})),
    )
    res = OC.apply_promotion(actuator="regime", effect_data={}, repo_root=repo,
                             apply_enabled=False, gate2_status=state)
    assert res["double_gate_passed"] is False
    assert res["applied"] is False
    assert res["gate2_status"] == state
    assert res["detail"]["gate2_status"] == state
    cls = res["detail"]["classification"]
    assert cls["overall"] not in ("EDGE", "NO_ACTIONABLE_EDGE")
    assert cls["overall"] == "INCONCLUSIVE_LOW_POWER"
