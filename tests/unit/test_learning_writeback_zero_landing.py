"""回归锁：学习产物写回通道的**启用态契约**（客户 2026-10-20 Q2-C 提出通道；
2026-11-07 客户令「打通剩余两条断链」正式启用四重门 + 双门批准位）。

历史（为什么本文件曾叫 zero_landing）：在 SEA 预注册之前通道被结构性归零
（白名单空集）。2026-11-07 客户拍板预注册并启用后，本锁改为冻结**启用语义**：

  c1  白名单 = 全部 4 个候选产物（启用态；禁回退为空集除非客户再令）
  c2  未知产物 ⇒ UNKNOWN_ARTIFACT（fail-closed 不变）
  c3  默认状态（env 未设 + OC_APPLY_ENABLED 默认开）⇒ 候选产物 landable=True
  c4  **双门批准位**：证据未携带 double_gate.passed=True ⇒ 不写回，
      记 DUAL_GATE_PENDING（观测层 convergence_verdict ≠ 双门 EDGE）
  c5  携带 double_gate.passed=True ⇒ 走唯一写回点（台账 written=True）
  c6  熔断开关：OC_LEARNING_WRITEBACK=0 ⇒ ENV_KILLED；
      oc_control.OC_APPLY_ENABLED=False ⇒ OC_APPLY_DISABLED
  c7  status() 反映启用态（enabled_actuators=4、landable_any=True）
  c8  台账只追加（两次 propose ⇒ 两行），并存全量证据（latest_proposal_evidence 可回读）
  c9  提案/写回**永不直接改生产产物**：即便全门通过，也只有台账行

2026-11-08 客户令「一切按照智能决策为主，无需客户拍板」追加契约：

  c10 **实时门自动落盘**：apply_promotion（实时双门）+ promotion_payload.proposed
      + 产物已登记 ⇒ 生产产物自动合并落盘（.ocbak 备份），production_applied=True
  c11 **转述路径不落盘**：propose() 即便证据携带 double_gate.passed=True + proposed，
      也只写晋升台账，models/ 零落盘（生产落盘必须由实时门驱动）
  c12 **熔断压倒一切**：OC_APPLY_ENABLED=False 时即便实时门 EDGE + proposed，零落盘
  c13 **一站式自动评估**：evaluate_and_execute 从提案台账取证据 → 实时门 →
      EDGE 自动落盘；landable=False 时诚实跳过
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.core.observability import oc_control  # noqa: E402
from src.core.observability import oc_learning_writeback as W  # noqa: E402

_DG_PASSED = {"double_gate": {"passed": True, "verdict": "EDGE_DETECTED"}}


def test_c1_whitelist_opened_with_all_candidates():
    assert W.LEARNING_WRITEBACK_ACTUATORS == frozenset(W.CANDIDATE_ARTIFACTS), (
        "启用态契约：白名单必须包含全部候选产物（2026-11-07 客户令）"
    )
    assert len(W.CANDIDATE_ARTIFACTS) == 4


def test_c2_unknown_artifact_still_rejected():
    ok, reason = W.landable("not_an_artifact")
    assert ok is False and "UNKNOWN_ARTIFACT" in reason


def test_c3_default_state_landable(monkeypatch):
    """env 未设（默认开）+ OC_APPLY_ENABLED 默认开 ⇒ 候选产物 landable=True。"""
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    for a in W.CANDIDATE_ARTIFACTS:
        ok, reason = W.landable(a)
        assert ok is True, f"{a} 应可落地(启用态): {reason}"


def test_c4_dual_gate_required_before_writeback(tmp_path, monkeypatch):
    """缺双门证据 ⇒ applied=False 且 dual_gate=DUAL_GATE_PENDING（绝不无门写回）。"""
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    rec = W.propose(
        "strategy_combo_weights",
        {"current": {"a": 1.0}, "proposed": {"a": 0.9}, "convergence_verdict": "STABLE"},
        repo_root=tmp_path,
    )
    assert rec["landable"] is True
    assert rec["applied"] is False
    assert "DUAL_GATE_PENDING" in rec["dual_gate"]
    # 连「已批准晋升」台账都不能写（写回点未被触达）
    assert not (tmp_path / "logs" / "oc_promotion_ledger.jsonl").exists()
    # 但写回提案台账必须有一行（可审计）
    ledger = tmp_path / W.LEDGER_REL
    assert ledger.exists()
    row = json.loads(ledger.read_text(encoding="utf-8").strip())
    assert row["artifact"] == "strategy_combo_weights"
    assert row["schema"] == "oc.learning_writeback/1.0"


def test_c5_dual_gate_passed_writes_promotion_ledger(tmp_path, monkeypatch):
    """携带 double_gate.passed=True ⇒ 走唯一写回点，晋升台账 written=True。

    同时钉死「写回只追加台账，不碰生产产物」：即便全门通过，repo 里也只有
    两个 jsonl（写回台账 + 提案台账），无任何 models/ 落盘。
    """
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    rec = W.propose(
        "best_hyperparams",
        {"current": {"lr": 0.01}, "proposed": {"lr": 0.012},
         "convergence_verdict": "STABLE", **_DG_PASSED},
        repo_root=tmp_path,
    )
    assert rec["landable"] is True
    assert rec["applied"] is True, f"双门通过+全门开应写回: {rec}"
    wb = rec.get("writeback_result") or {}
    assert wb.get("written") is True
    promo = tmp_path / "logs" / "oc_promotion_ledger.jsonl"
    assert promo.exists()
    assert not (tmp_path / "models").exists(), "写回通道严禁触碰生产产物目录"


def test_c6_kill_switches(monkeypatch):
    """D5 熔断：通道开关=0 ⇒ ENV_KILLED；OC_APPLY_ENABLED=False ⇒ OC_APPLY_DISABLED。"""
    monkeypatch.setenv("OC_LEARNING_WRITEBACK", "0")
    ok, reason = W.landable("best_hyperparams")
    assert ok is False and "ENV_KILLED" in reason

    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", False)
    ok2, reason2 = W.landable("best_hyperparams")
    assert ok2 is False and "OC_APPLY_DISABLED" in reason2


def test_c7_status_reflects_opened_channel(monkeypatch):
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    st = W.status()
    assert st["enabled_actuators"] == sorted(W.CANDIDATE_ARTIFACTS)
    assert len(st["sea_registered_candidates"]) == 4, (
        "SEA_REGISTRY 必须已预注册全部 4 个候选（2026-11-07 客户令）"
    )
    assert st["landable_any"] is True
    assert "2026-11-08" in st["note"], "status 注记必须反映 2026-11-08 智能决策自动化客户令"


def test_c8_ledger_is_append_only_and_stores_full_evidence(tmp_path):
    for i in range(2):
        W.propose("best_feature_config", {"x": i, "proposed": {"x": i + 1}}, repo_root=tmp_path)
    ledger = tmp_path / W.LEDGER_REL
    lines = [ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2, "台账必须只追加，不得覆盖"
    # 全量证据入台账（2026-11-08）：实时门经 latest_proposal_evidence 回读 proposed
    last = json.loads(lines[-1])
    assert last["evidence"]["proposed"] == {"x": 2}
    ev = W.latest_proposal_evidence(tmp_path, "best_feature_config")
    assert ev is not None and ev["proposed"] == {"x": 2}, "最近一条提案证据必须可回读"
    assert W.latest_proposal_evidence(tmp_path, "no_such_artifact") is None


# ── 2026-11-08 客户令「智能决策为主，无需客户拍板」追加契约 c10-c13 ─────────────


def _fake_edge(monkeypatch):
    """把实时双门桩为恒 EDGE（阳性对照：证明阻断确实由门/开关造成）。"""
    monkeypatch.setattr(
        oc_control, "_run_double_gate",
        lambda actuator, effect_data, **kw: {
            "passed": True, "verdict": "EDGE_DETECTED",
            "signal_gate": {"verdict": "EDGE"}, "admission_gate": {"verdict": "EDGE"},
            "classification": {"overall": "EDGE"},
        },
        raising=True,
    )


def test_c10_live_gate_auto_writes_production_artifact(tmp_path, monkeypatch):
    """实时门 EDGE + promotion_payload.proposed + 产物已登记 ⇒ 生产产物自动落盘。"""
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    _fake_edge(monkeypatch)
    # 预置既有生产产物（验证 .ocbak 备份语义：存在才备份、备份保原件）
    target = tmp_path / "models" / "best_hyperparams.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"lr": 0.01, "method": "optuna"}), encoding="utf-8")
    res = oc_control.apply_promotion(
        actuator="best_hyperparams",
        effect_data={"pairs": [(1, 0.5, {"wan": 1}), (2, 0.7, {"wan": 0})], "paired_diffs": [0.1, -0.05]},
        repo_root=tmp_path,
        promotion_payload={"current": {"lr": 0.01}, "proposed": {"lr": 0.012}},
    )
    assert res["double_gate_passed"] is True and res["applied"] is True
    assert res["production_applied"] is True, f"实时门 EDGE 必须自动落盘: {res.get('blocked_by')}"
    assert target.exists()
    merged = json.loads(target.read_text(encoding="utf-8"))
    assert merged["lr"] == 0.012, "proposed 值必须合并进生产产物"
    assert merged["method"] == "optuna", "既有键必须保留（浅合并语义）"
    assert merged["oc_promotion"]["actuator"] == "best_hyperparams"
    bak = tmp_path / "models" / "best_hyperparams.json.ocbak"
    assert bak.exists(), ".ocbak 备份必须存在（既有产物被覆盖前）"
    assert json.loads(bak.read_text(encoding="utf-8"))["lr"] == 0.01, "备份必须保原件（D5 可回退）"
    # 晋升台账记录 production_applied
    promo = json.loads((tmp_path / "logs" / "oc_promotion_ledger.jsonl").read_text(
        encoding="utf-8").strip())
    assert promo["production_applied"] is True and promo["payload"]["proposed"] == {"lr": 0.012}


def test_c11_propose_relay_path_never_writes_production(tmp_path, monkeypatch):
    """转述路径（propose 证据携带 gate 结果 + proposed）⇒ 晋升台账有、models/ 零落盘。"""
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    _fake_edge(monkeypatch)  # 即便实时门函数被桩成 EDGE，propose 也不走生产落盘
    rec = W.propose(
        "best_hyperparams",
        {"current": {"lr": 0.01}, "proposed": {"lr": 0.012}, **_DG_PASSED},
        repo_root=tmp_path,
    )
    assert rec["applied"] is True  # 晋升台账写入成功
    assert not (tmp_path / "models").exists(), "转述路径严禁生产落盘（实时门专属）"
    assert rec.get("writeback_result", {}).get("production_applied") is None


def test_c12_kill_switch_blocks_production_write_even_with_edge(tmp_path, monkeypatch):
    """熔断压倒一切：OC_APPLY_ENABLED=False 时 EDGE + proposed ⇒ 零落盘零台账。"""
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", False)
    _fake_edge(monkeypatch)
    res = oc_control.apply_promotion(
        actuator="best_feature_config",
        effect_data={"pairs": [(1, 0.5, {"wan": 1})], "paired_diffs": [0.1]},
        repo_root=tmp_path,
        promotion_payload={"proposed": {"feature_selection_method": "rfe"}},
    )
    assert res["applied"] is False and res["production_applied"] is None
    assert not (tmp_path / "models").exists()
    assert not (tmp_path / "logs" / "oc_promotion_ledger.jsonl").exists()


def test_c13_evaluate_and_execute_end_to_end(tmp_path, monkeypatch):
    """一站式：提案台账证据 → 实时门 → EDGE 自动落盘；landable=False 诚实跳过。"""
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    # 预置一条带 proposed 的提案（走 propose 全量证据落账）
    W.propose("weight_set_recommendation", {"current": {}, "proposed": {"n_records": 3}},
              repo_root=tmp_path)
    _fake_edge(monkeypatch)
    out = W.evaluate_and_execute(
        "weight_set_recommendation", tmp_path, apply_enabled=True,
        effect_data={"pairs": [(1, 0.5, {"wan": 1})], "paired_diffs": [0.2]},
    )
    assert out["evaluated"] is True and out["had_proposal"] is True
    assert out["double_gate_passed"] is True and out["production_applied"] is True
    merged = json.loads((tmp_path / "models" / "weight_set_recommendation.json").read_text(
        encoding="utf-8"))
    assert merged["n_records"] == 3
    # landable=False（熔断）⇒ 诚实跳过
    monkeypatch.setenv("OC_LEARNING_WRITEBACK", "0")
    out2 = W.evaluate_and_execute("weight_set_recommendation", tmp_path, apply_enabled=True)
    assert out2["evaluated"] is False and "ENV_KILLED" in out2["reason"]


def test_c9_sea_registration_matches_candidates():
    from src.core.self_learn_guidance.constants import SEA_REGISTRY

    for a in W.CANDIDATE_ARTIFACTS:
        assert a in SEA_REGISTRY, f"{a} 未在 SEA_REGISTRY 预注册"
        assert SEA_REGISTRY[a] == 0.02, "预注册 SEA 阈必须与既有执行器一致"
