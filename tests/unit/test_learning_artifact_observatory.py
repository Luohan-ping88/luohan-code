"""回归锁：学习产物观测（供 OC 消费）。

冻结六件事：
  c1  5 个 A 类产物快照：存在性 / JSON 合法性 / sha / 关键字段摘要
  c2  缺文件进 sources_missing，且不抛异常（OC 构建不能被观测失败打断）
  c3  全部缺失/损坏 ⇒ exit 3（无法观测，不得伪造"稳定"）
  c4  快照数 <3 ⇒ INSUFFICIENT_SERIES（**不得**在序列不足时给 STABLE/DRIFTING）
  c5  权重位移按 simplex L1 计算（满量程 2.0），并区分单期超限与连续超限
  c6  键集合增删 ⇒ STRUCTURAL_CHANGE 信号；Σp² 连续上升 ⇒ SHARPEN_DRIFT
  c7  collector 在数据缺失时 emit source_missing 并把 present=False 登记进 state
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _load(name, rel):
    path = os.path.join(ROOT, rel)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LAO = _load("lao_lock", os.path.join("scripts", "learning_artifact_observatory.py"))

FAKE = {
    "models/strategy_combo_weights.json": {
        "weights": {"default": 0.6, "other": 0.4},
        "updated_at": "t1",
    },
    "models/best_hyperparams.json": {"best_cv_score": 0.1, "method": "m"},
    "models/best_feature_config.json": {
        "config": {"select_top": 171, "feature_selection_method": "rfe"}
    },
    "models/weight_set_recommendation.json": {"generated_at": "t", "n_records": 335, "periods": 63},
    "models/data_version.json": {
        "record_count": 7753,
        "latest_period": "2026278",
        "data_hash": "ab12",
    },
}


def _root(tmp_path, drop=()):
    for rel, obj in FAKE.items():
        if rel in drop:
            continue
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj), encoding="utf-8")
    (tmp_path / "logs").mkdir(exist_ok=True)
    return tmp_path


def test_c1_snapshot_all_five(tmp_path, monkeypatch):
    monkeypatch.setattr(LAO, "ROOT", str(_root(tmp_path)))
    arts, _inv, missing = LAO.snapshot_artifacts()
    # 模型层（pkl/model_version_log）在替身里不存在，属预期；只断言 A 类不缺
    assert [m for m in missing if m in FAKE] == []
    assert len(arts) == 5
    w = arts["strategy_combo_weights"]
    assert w["valid_json"] is True and w["sha16"]
    assert w["fields"]["updated_at"] == "t1"
    assert w["fields"]["weights"]["n_keys"] == 2
    dv = arts["data_version"]["fields"]
    assert dv["latest_period"] == "2026278" and dv["record_count"] == 7753


def test_c2_missing_goes_to_sources_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        LAO, "ROOT", str(_root(tmp_path, drop=("models/best_hyperparams.json",)))
    )
    arts, _inv, missing = LAO.snapshot_artifacts()
    assert "models/best_hyperparams.json" in missing
    assert arts["best_hyperparams"]["valid_json"] is False
    assert arts["best_hyperparams"]["error"] == "missing"


def test_c2b_corrupt_json_is_invalid_not_fatal(tmp_path, monkeypatch):
    root = _root(tmp_path)
    (root / "models/data_version.json").write_text("{bad", encoding="utf-8")
    monkeypatch.setattr(LAO, "ROOT", str(root))
    arts, _inv, missing = LAO.snapshot_artifacts()
    assert arts["data_version"]["valid_json"] is False
    assert "models/data_version.json" in missing


def test_c3_all_missing_exits_3(tmp_path, monkeypatch):
    monkeypatch.setattr(LAO, "ROOT", str(tmp_path))
    (tmp_path / "logs").mkdir(exist_ok=True)
    monkeypatch.setattr(LAO, "OUT_PATH", str(tmp_path / "logs" / "o.json"))
    monkeypatch.setattr(LAO, "HISTORY_PATH", str(tmp_path / "logs" / "h.jsonl"))
    rc = LAO.main(["--json-out", str(tmp_path / "logs" / "o.json"), "--no-append", "--quiet"])
    assert rc == 3


def test_c4_insufficient_series_never_verdicts(tmp_path, monkeypatch):
    """序列不足时必须 INSUFFICIENT_SERIES，不得给 STABLE/DRIFTING。"""
    hist = [{"weights": {"a": 1.0}, "sum_p2": 0.10}]
    conv = LAO.convergence(hist, {"a": 1.0}, 0.10)
    assert conv["verdict"] == "INSUFFICIENT_SERIES"
    assert conv["n_series"] == 2


def test_c5_l1_delta_and_streak(tmp_path, monkeypatch):
    hist = [
        {"weights": {"a": 0.5, "b": 0.5}, "sum_p2": 0.10},
        {"weights": {"a": 0.2, "b": 0.8}, "sum_p2": 0.10},
        {"weights": {"a": 0.1, "b": 0.9}, "sum_p2": 0.10},
    ]
    conv = LAO.convergence(hist, {"a": 0.05, "b": 0.95}, 0.10)
    # 三次位移各 0.6 / 0.2 / 0.1 ⇒ 末次 0.1 ≤ cap_streak(0.15)
    assert conv["indicators"]["w_l1_delta_last"] == 0.1
    assert conv["indicators"]["w_l1_streak_over_cap"] == 0
    assert conv["verdict"] in ("STABLE", "OBSERVING")


def test_c5b_single_exceed_triggers_signal():
    hist = [
        {"weights": {"a": 0.5, "b": 0.5}, "sum_p2": 0.10},
        {"weights": {"a": 0.5, "b": 0.5}, "sum_p2": 0.10},
        {"weights": {"a": 0.5, "b": 0.5}, "sum_p2": 0.10},
    ]
    conv = LAO.convergence(hist, {"a": 0.05, "b": 0.95}, 0.10)  # 位移 0.9 > 0.25
    assert conv["indicators"]["w_l1_delta_last"] == 0.9
    assert any("W_L1_SINGLE_EXCEEDED" in s for s in conv["signals"])
    assert conv["verdict"] == "DRIFTING"


def test_c6_structural_change_and_sharpen_drift():
    hist = [
        {"weights": {"a": 0.6, "b": 0.4}, "sum_p2": 0.100},
        {"weights": {"a": 0.6, "b": 0.4}, "sum_p2": 0.101},
        {"weights": {"a": 0.6, "b": 0.4}, "sum_p2": 0.102},
        {"weights": {"a": 0.6, "b": 0.4}, "sum_p2": 0.103},
        {"weights": {"a": 0.6, "b": 0.4}, "sum_p2": 0.104},
    ]
    conv = LAO.convergence(hist, {"a": 0.6, "b": 0.3, "c": 0.1}, 0.105)
    assert "c" in conv["indicators"]["keys_churn_last"]
    assert any("STRUCTURAL_CHANGE" in s for s in conv["signals"])
    assert any("SHARPEN_DRIFT" in s for s in conv["signals"])
    assert conv["verdict"] == "DRIFTING"


def test_c7_collector_missing_emits_and_marks_state(tmp_path):
    from src.core.observability.oc_bus import OcBus
    from src.core.observability.oc_collectors import collect_learning_artifacts
    from src.core.observability.oc_state import OcStateBuilder

    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    info = collect_learning_artifacts(bus, builder, tmp_path / "nope.json", repo_root=tmp_path)
    assert info["present"] is False
    state = builder.build()
    assert state["learning_artifacts"]["present"] is False
    assert any("nope.json" in s for s in state["sources_missing"]), (
        "缺失的观测源必须进 sources_missing（否则等于静默漏采）"
    )
    bus.flush()


def test_c7b_collector_present_maps_fields(tmp_path):
    from src.core.observability.oc_bus import OcBus
    from src.core.observability.oc_collectors import collect_learning_artifacts
    from src.core.observability.oc_state import OcStateBuilder

    payload = {
        "schema": "oc.learning_artifacts/1.0",
        "period": "2026279",
        "n_valid": 5,
        "n_artifacts": 5,
        "convergence": {"verdict": "STABLE", "signals": [], "w_l1_delta_last": 0.02},
        "quality_snapshot": {"available": True, "calibration_verdict": "INSUFFICIENT_PERIODS"},
        "sources_missing": [],
    }
    p = tmp_path / "la.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    info = collect_learning_artifacts(bus, builder, p, repo_root=tmp_path)
    assert info["present"] is True
    assert info["convergence_verdict"] == "STABLE"
    assert info["w_l1_delta_last"] == 0.02
    assert builder.build()["learning_artifacts"]["calibration_verdict"] == (
        "INSUFFICIENT_PERIODS"
    )
    bus.flush()


def test_c7c_collector_wires_writeback_proposals(tmp_path, monkeypatch):
    """【2026-11-07 打通学习写回·客户令】观测到有效 A 类产物 ⇒ 逐产物提案入台账。

    锁三件事：
    1. 每个有效候选产物各有一行提案台账（repo_root=tmp，绝不写生产 logs/）；
    2. 提案 evidence 无双门结果 ⇒ applied=False 且 dual_gate=DUAL_GATE_PENDING；
    3. info["writeback_proposals"] 与 info["writeback"]（status）都进入采集状态。
    """
    from src.core.observability.oc_bus import OcBus
    from src.core.observability.oc_collectors import collect_learning_artifacts
    from src.core.observability.oc_state import OcStateBuilder
    from src.core.observability import oc_learning_writeback as W

    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    arts = {
        name: {"valid_json": True, "fields": {"k": 1.0}}
        for name in W.CANDIDATE_ARTIFACTS
    }
    payload = {
        "schema": "oc.learning_artifacts/1.0",
        "period": "2026297",
        "n_valid": len(arts),
        "n_artifacts": len(arts),
        "artifacts": arts,
        "convergence": {"verdict": "STABLE", "signals": []},
        "quality_snapshot": {"available": False},
        "sources_missing": [],
    }
    p = tmp_path / "la.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    info = collect_learning_artifacts(bus, builder, p, repo_root=tmp_path)

    props = info["writeback_proposals"]
    assert set(props.keys()) == set(W.CANDIDATE_ARTIFACTS)
    for _a, _p in props.items():
        assert _p["landable"] is True
        assert "DUAL_GATE_PENDING" in _p["dual_gate"]
        assert _p["applied"] is False
    # 提案台账 4 行（只追加、在 tmp 根）
    ledger = tmp_path / W.LEDGER_REL
    lines = [ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 4
    # 写回（已批准晋升）台账不存在——无双门证据绝不触达写回点
    assert not (tmp_path / "logs" / "oc_promotion_ledger.jsonl").exists()
    # 通道状态进入采集信息
    assert info["writeback"]["landable_any"] is True
    bus.flush()
