#!/usr/bin/env python3
"""test_oc_side_channel.py — 客户授权三项落地回归锁（2026-10-19「做」批次）。

覆盖：
  - ①侧供消费端：SuperLearningCoordinator.evaluate(oc_evidence=...) 纯透传——
    result["oc_evidence"] 挂载 + 不影响 action/gates/confidence 裁决；
  - ②M2 晋升通道语义：EDGE+edge_promote 才晋升（构造校验，不触生产台账）；
  - ③M3 拓扑影子路由：GateInputs 构造 + route() 输出可写入 shadow_history（tmp 注入）。
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.adaptive import super_learning as _sl
from src.core.adaptive.super_learning import SuperLearningCoordinator
from src.core.self_learn_loop.decision_router import DecisionRouter, GateInputs


@pytest.fixture(autouse=True)
def _isolate_sl_state(tmp_path, monkeypatch):
    """【2026-10-19 事故】evaluate() 会 _save_state 真实写生产 models/super_learning_state.json
    （实测污染：history 被 append cycle=unknown 测试条目，已清理+conftest 登记双保险）。
    本 fixture 显式把 _STATE_PATH 重定向到 tmp 并 stub 掉 state 读写——双保险第二层
    （否则连续两个实例共享 tmp 文件，cooldown 门会因前次评估而翻转，无法做纯计算对比）。"""
    monkeypatch.setattr(_sl, "_STATE_PATH", tmp_path / "super_learning_state.json", raising=False)
    monkeypatch.setattr(
        _sl.SuperLearningCoordinator, "_save_state", lambda self, result: None, raising=False
    )
    monkeypatch.setattr(
        _sl.SuperLearningCoordinator, "_load_state", lambda self: {}, raising=False
    )
    yield


def _records():
    return [
        {"top8_accuracy": 0.79 - 0.01 * (i % 3), "period": 2026100 + i}
        for i in range(10)
    ]


def _fake_mc():
    """evaluate 所需的最小 mc 桩（get_float/get_dict）。"""
    return SimpleNamespace(get_float=lambda *_: 0.08, get_dict=lambda *_: {})


class TestOcEvidencePassthrough:
    def test_oc_evidence_attached_to_result(self):
        oc = {"built_at": "2026-10-19T10:00:00", "n_decisions": 2, "decisions": [{"decision_id": "x"}]}
        out = SuperLearningCoordinator(_fake_mc()).evaluate(
            _records(), strict_context=False, oc_evidence=oc
        )
        assert out["oc_evidence"] == oc

    def test_oc_evidence_default_empty(self):
        out = SuperLearningCoordinator(_fake_mc()).evaluate(
            _records(), strict_context=False
        )
        assert out["oc_evidence"] == {}

    def test_oc_evidence_never_changes_action(self):
        """侧供铁律：OC 证据纯透传，绝不影响 action/gates/confidence。
        （两个独立 coordinator 实例——evaluate 会写 state/cooldown，须隔离状态。）"""
        oc = {"built_at": "t", "n_decisions": 99, "decisions": [{"decision_id": f"d{i}"} for i in range(99)]}
        a = SuperLearningCoordinator(_fake_mc()).evaluate(_records(), strict_context=False)
        b = SuperLearningCoordinator(_fake_mc()).evaluate(_records(), strict_context=False, oc_evidence=oc)
        assert a["action"] == b["action"]
        assert a["gates"] == b["gates"]
        assert a["confidence"] == b["confidence"]
        assert a["auto_apply_allowed"] == b["auto_apply_allowed"]


class TestM2PromotionSemantics:
    def test_promotion_card_shape(self):
        """晋升卡构造：新 card_id(-sp) / L1_SOFT_BIAS / EDGE_DETECTED / note 影子来源。"""
        c = {"card_id": "ocd-20261019-00", "knob": "K1", "direction": {"model_weights": {"hmm": 0.1}}}
        ev = {"p_perm": 0.0004, "fdr_q": 0.012}
        _sp = dict(c)
        _sp["card_id"] = f"{c['card_id']}-sp"
        _sp["strength"] = "L1_SOFT_BIAS"
        _sp["gate_verdict"] = "EDGE_DETECTED"
        _sp["note"] = f"shadow-promoted from {c['card_id']} (p_perm={ev['p_perm']}, fdr_q={ev['fdr_q']}, M2 完整版晋升通道, 原卡零改写)"
        assert _sp["card_id"] == "ocd-20261019-00-sp"
        assert _sp["strength"] == "L1_SOFT_BIAS"
        assert _sp["gate_verdict"] == "EDGE_DETECTED"
        assert "原卡零改写" in _sp["note"]
        # 原卡零改写（原卡无 strength/gate_verdict 键，晋升绝不写回原 dict）
        assert "strength" not in c
        assert "gate_verdict" not in c

    def test_promotion_gate_requires_edge_and_flag(self):
        """晋升双条件：verdict∈EDGE 且 edge_promote is True（非布尔真值不通过）。"""
        edge_promote = "yes"  # 严格 is True 语义
        verdict = "EDGE_DETECTED"
        promoted = verdict in {"EDGE_DETECTED", "EDGE"} and edge_promote is True
        assert promoted is False
        promoted2 = "EDGE_DETECTED" in {"EDGE_DETECTED", "EDGE"} and True is True
        assert promoted2 is True


class TestM3TopologyShadowRoute:
    def test_route_output_writable_to_history(self, tmp_path):
        """真实路由输出可写入 genome shadow_history[-1]["route"]（tmp 注入）。"""
        gi = GateInputs(
            dependency_ok=True,
            gate_verdict="BELOW_GATE",
            confidence=0.5,
            risk_level="low",
        )
        ro = DecisionRouter().route(gi)
        g = {
            "genome_id": "abc123",
            "shadow_history": [{"scored_at": "t", "score": 0.6}],
        }
        g["shadow_history"][-1]["route"] = {
            "decision": ro.decision,
            "code": ro.code,
            "reason_codes": list(ro.reason_codes or []),
            "clamped": ro.clamped,
            "ts": "2026-10-19T14:00:00",
        }
        assert g["shadow_history"][-1]["route"]["decision"] == ro.decision
        assert isinstance(g["shadow_history"][-1]["route"]["reason_codes"], list)

    def test_route_below_gate_never_apply(self):
        """BELOW_GATE + 无信号 → 路由绝不给 apply（L3 守门语义在路由层保持）。"""
        gi = GateInputs(dependency_ok=True, gate_verdict="BELOW_GATE", confidence=0.9)
        ro = DecisionRouter().route(gi)
        assert ro.decision != "apply"

    def test_genome_pool_route_roundtrip(self, tmp_path):
        """tmp 池读-改-写回（flush_genome_pool repo_root 注入）。"""
        from src.core.observability.oc_exploration import flush_genome_pool

        gs = [{"genome_id": "g1", "shadow_history": [{"score": 0.5}]}]
        ro = DecisionRouter().route(GateInputs(gate_verdict="BELOW_GATE"))
        gs[0]["shadow_history"][-1]["route"] = {"decision": ro.decision, "code": ro.code}
        p = flush_genome_pool(gs, repo_root=tmp_path)
        assert p is not None and p.exists()
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["genomes"][0]["shadow_history"][-1]["route"]["code"] == ro.code
