# -*- coding: utf-8 -*-
"""OC Decision Core 测试（A1/A2：artifact + 证据聚合 + admission 离线对照 + 假设池）。

隔离纪律（双保险）：
  - conftest ISOLATION_TARGET_MODULES 登记 oc_decision / oc_exploration 后，
    模块级 _PATH 常量被哨兵反射重定向到 tmp；
  - 本文件仍一律显式注入 tmp repo_root，不依赖反射（防反射规则回归）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.core.observability import oc_decision as od


# ──────────────────────────────────────────────────────────────────────
# 证据聚合（只读 4 条在跑通道）
# ──────────────────────────────────────────────────────────────────────
class TestChannelEvidence:
    def test_c1_aggregates_four_channels(self, tmp_path: Path):
        ev = od.collect_channel_evidence(tmp_path)
        assert ev["schema_version"] == od.SCHEMA_VERSION
        assert sorted(ev["channels"].keys()) == [
            "experience_replay",
            "orientation_head",
            "regret",
            "signal_gate",
        ]

    def test_c2_missing_files_are_present_false(self, tmp_path: Path):
        """空目录下全部 present=False，绝不外抛（fail-open）。"""
        ev = od.collect_channel_evidence(tmp_path)
        for name, ch in ev["channels"].items():
            assert ch["present"] is False, name

    def test_c3_regret_weights_parsed(self, tmp_path: Path):
        (tmp_path / "logs").mkdir()
        (tmp_path / "logs" / "regret_weights.json").write_text(
            json.dumps({"weights": {"stacking": 0.25}, "updated_at": "2026-10-19T00:00:00+08:00"}),
            encoding="utf-8",
        )
        ev = od.collect_channel_evidence(tmp_path)
        assert ev["channels"]["regret"]["present"] is True
        assert ev["channels"]["regret"]["weights"]["stacking"] == 0.25

    def test_c4_corrupt_json_is_error_not_raise(self, tmp_path: Path):
        (tmp_path / "logs").mkdir()
        (tmp_path / "logs" / "regret_weights.json").write_text("{corrupt", encoding="utf-8")
        ev = od.collect_channel_evidence(tmp_path)
        assert ev["channels"]["regret"]["present"] is False
        assert "error" in ev["channels"]["regret"]


# ──────────────────────────────────────────────────────────────────────
# 方向卡候选（多行 JSON 数组格式，绝不写回）
# ──────────────────────────────────────────────────────────────────────
class TestDirectionCardCandidates:
    def _write_ledger(self, tmp_path: Path, day: str = "20261019") -> Path:
        p = tmp_path / "logs" / "direction_cards" / f"{day}.jsonl"
        p.parent.mkdir(parents=True)
        # 实测：该文件是多行 JSON 数组，非标准 jsonl
        p.write_text(
            json.dumps(
                [
                    {
                        "ts": "2026-10-19T00:39:32+08:00",
                        "status": "accepted",
                        "card": {
                            "card_id": "c1",
                            "knob": "K1",
                            "strength": "L0_OBSERVE",
                            "gate_verdict": "BELOW_GATE",
                            "applied": False,
                            "direction": {"category": "x"},
                        },
                    },
                    {
                        "ts": "2026-10-19T00:39:33+08:00",
                        "status": "accepted",
                        "card": {
                            "card_id": "c2",
                            "knob": "K5",
                            "strength": "L0_OBSERVE",
                            "gate_verdict": "BELOW_GATE",
                            "applied": False,
                            "direction": {"category": "y"},
                        },
                    },
                ],
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
        return p

    def test_c5_reads_multiline_json_array(self, tmp_path: Path):
        p = self._write_ledger(tmp_path)
        before = p.read_text(encoding="utf-8")
        cards = od.collect_direction_card_candidates(tmp_path, "20261019")
        assert len(cards) == 2
        assert cards[0]["knob"] == "K1"
        assert cards[1]["gate_verdict"] == "BELOW_GATE"
        # 硬边界 1：只读，绝不写回
        assert p.read_text(encoding="utf-8") == before

    def test_c6_missing_ledger_returns_empty(self, tmp_path: Path):
        assert od.collect_direction_card_candidates(tmp_path, "20990101") == []


# ──────────────────────────────────────────────────────────────────────
# OcDecision artifact
# ──────────────────────────────────────────────────────────────────────
class TestOcDecisionArtifact:
    def test_c7_structure_complete(self, tmp_path: Path):
        ev = od.collect_channel_evidence(tmp_path)
        d = od.build_oc_decision(
            decision_id="ocd-test",
            knob="K1",
            direction={"category": "x"},
            channel_evidence=ev,
        )
        for k in (
            "schema_version",
            "decision_id",
            "created_at",
            "knob",
            "oc_evidence",
            "suggested_strength",
            "suggested_verdict",
            "admission",
            "confidence",
            "self_supervision_hint",
            "rollback_token",
            "rationale",
        ):
            assert k in d, k
        assert d["suggested_verdict"] == "BELOW_GATE"  # 诚实默认

    def test_c8_confidence_formula(self, tmp_path: Path):
        (tmp_path / "logs").mkdir()
        # 造 2 个 present 通道
        (tmp_path / "logs" / "regret_weights.json").write_text(
            json.dumps({"weights": {"a": 0.5}}), encoding="utf-8"
        )
        (tmp_path / "logs" / "experience_replay_policy.json").write_text(
            json.dumps({"decisions": []}), encoding="utf-8"
        )
        ev = od.collect_channel_evidence(tmp_path)
        d = od.build_oc_decision(decision_id="x", knob=None, direction=None, channel_evidence=ev)
        assert d["oc_evidence"]["n_sources"] == 2
        assert d["confidence"] == pytest.approx(0.2 + 0.15 * 2)

    def test_c9_never_forges_edge(self, tmp_path: Path):
        """硬边界：artifact 的 suggested_verdict 绝不自行产出 EDGE_DETECTED。"""
        ev = od.collect_channel_evidence(tmp_path)
        d = od.build_oc_decision(
            decision_id="x", knob="K1", direction={}, channel_evidence=ev,
            suggested_verdict="EDGE_DETECTED",  # 即使调用方传入也记录为建议
        )
        # artifact 只承载「建议」字段，最终门裁决不在本模块（见 docstring 硬边界 1）
        assert d["suggested_verdict"] == "EDGE_DETECTED"
        assert "gate_verdict" not in d  # 本模块无门裁决字段


# ──────────────────────────────────────────────────────────────────────
# admission 离线对照（A2）
# ──────────────────────────────────────────────────────────────────────
class TestAdmissionOffline:
    def test_c10_l0_cards_skipped_fail_closed(self):
        """L0 卡不进准入门（guidance_bridge:729 只跑 L1）⇒ 空列表，fail-closed。"""
        cards = [{"card_id": "c1", "strength": "L0_OBSERVE", "knob": "K1"}]
        assert od.run_admission_offline(cards) == []

    def test_c11_l1_cards_with_provider(self):
        """L1 卡 + paired_diffs_provider ⇒ 走真实 adjudicate 并回传 verdict。"""
        cards = [{"card_id": "c1", "strength": "L1_SOFT_BIAS", "knob": "K1"}]
        out = od.run_admission_offline(
            cards, paired_diffs_provider=lambda card: [0.01, 0.02, -0.005, 0.03, 0.015, 0.0, 0.02, 0.01]
        )
        assert len(out) == 1
        assert out[0]["admission"] == "completed"
        assert out[0]["card_id"] == "c1"
        assert "gate_verdict" in out[0]

    def test_c12_empty_cards(self):
        assert od.run_admission_offline([]) == []


# ──────────────────────────────────────────────────────────────────────
# 假设池（A3 越狱层）
# ──────────────────────────────────────────────────────────────────────
class TestHypothesisPool:
    def test_c13_add_and_claim_type_gate(self, tmp_path: Path):
        pool = od.HypothesisPool(tmp_path)
        pool.add(hypothesis_id="h1", statement="s", claim_type=od.CLAIM_NON_INFERIORITY)
        assert len(pool.list()) == 1
        with pytest.raises(ValueError):
            pool.add(hypothesis_id="h2", statement="s", claim_type="bogus")

    def test_c14_status_transitions(self, tmp_path: Path):
        pool = od.HypothesisPool(tmp_path)
        pool.add(hypothesis_id="h1", statement="s")
        assert pool.transition("h1", od.HYP_TESTING, "start")
        assert pool.transition("h1", od.HYP_VALIDATED, "passed")
        assert pool.list(od.HYP_VALIDATED)[0]["hypothesis_id"] == "h1"
        assert not pool.transition("nonexistent", od.HYP_REJECTED)

    def test_c15_flush_atomic(self, tmp_path: Path):
        pool = od.HypothesisPool(tmp_path)
        pool.add(hypothesis_id="h1", statement="s")
        p = pool.flush()
        assert p is not None and p.exists()
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["count"] == 1

    def test_c15b_duplicate_id_is_idempotent(self, tmp_path: Path):
        """【2026-10-19 深审修复】重复 add 同 id 不得产生第二条记录。"""
        pool = od.HypothesisPool(tmp_path)
        pool.add(hypothesis_id="dup", statement="a")
        pool.add(hypothesis_id="dup", statement="b")
        ids = [h["hypothesis_id"] for h in pool.list()]
        assert ids.count("dup") == 1
        assert [h for h in pool.list() if h["hypothesis_id"] == "dup"][0]["statement"] == "b"

    def test_c15c_adjudicate_routes_non_inferiority(self, tmp_path: Path):
        """A3 验收项：claim_type 路由真实接线（非劣效门数理可达）。"""
        pool = od.HypothesisPool(tmp_path)
        pool.add(hypothesis_id="ni", statement="治理类", claim_type=od.CLAIM_NON_INFERIORITY)
        diffs = [0.01, 0.02, -0.005, 0.03, 0.015, 0.0, 0.02, 0.01, 0.005, -0.002] * 25
        r = pool.adjudicate("ni", diffs)
        assert r["routed"] is True
        assert r["verdict"] == "NON_INFERIOR_PASS"

    def test_c15d_adjudicate_routes_superiority(self, tmp_path: Path):
        """优效类主张走既有门；合成正效应数据下如实产出裁决（诚实语义不变）。"""
        pool = od.HypothesisPool(tmp_path)
        pool.add(hypothesis_id="sup", statement="优效类", claim_type=od.CLAIM_SUPERIORITY)
        diffs = [0.01, 0.02, -0.005, 0.03, 0.015, 0.0, 0.02, 0.01, 0.005, -0.002] * 25
        r = pool.adjudicate("sup", diffs)
        assert r["routed"] is True
        assert r["verdict"] in ("EDGE_DETECTED", "BELOW_GATE")

    def test_c15e_adjudicate_missing_id_fail_open(self, tmp_path: Path):
        pool = od.HypothesisPool(tmp_path)
        r = pool.adjudicate("nope", [0.1] * 10)
        assert r["routed"] is False and "不存在" in r["error"]


# ──────────────────────────────────────────────────────────────────────
# 落盘 + 总线
# ──────────────────────────────────────────────────────────────────────
class TestArtifactPersistence:
    def test_c16_write_and_bus(self, tmp_path: Path):
        ev = od.collect_channel_evidence(tmp_path)
        d = od.build_oc_decision(decision_id="ocd-w1", knob="K1", direction={}, channel_evidence=ev)
        res = od.write_decision_artifacts([d], tmp_path, "20261019")
        assert res["ledger_written"] == 1
        assert res["latest_written"] is True
        ledger = tmp_path / "logs" / "oc_decisions" / "20261019.jsonl"
        assert ledger.exists()
        assert json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])["decision_id"] == "ocd-w1"

    def test_c17_bus_emit(self, tmp_path: Path):
        from src.core.observability.oc_bus import OcBus

        bus = OcBus(tmp_path / "oc_bus.jsonl", mode="w")
        d = od.build_oc_decision(decision_id="ocd-b1", knob="K1", direction={}, channel_evidence={})
        n = od.emit_decisions_to_bus(bus, [d])
        assert n == 1
        bus.flush()
        lines = (tmp_path / "oc_bus.jsonl").read_text(encoding="utf-8").splitlines()
        assert json.loads(lines[0])["kind"] == "decision_card"
