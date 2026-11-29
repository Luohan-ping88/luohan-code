# -*- coding: utf-8 -*-
"""OC Exploration Engine 测试（A4：大范围探索 + 元层评分黑名单闸门）。

隔离纪律：显式注入 tmp repo_root，不依赖 conftest 反射（双保险）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.core.observability import oc_exploration as oe


class TestGenomeSampling:
    def test_g1_sample_count_and_unique_ids(self):
        gs = oe.sample_genomes(n=10, seed=1)
        assert len(gs) == 10
        assert len({g["genome_id"] for g in gs}) == 10

    def test_g2_deterministic_with_seed(self):
        a = oe.sample_genomes(n=5, seed=42)
        b = oe.sample_genomes(n=5, seed=42)
        assert [g["genome_id"] for g in a] == [g["genome_id"] for g in b]

    def test_g3_wide_space_beyond_production(self):
        """大范围：空间必须超出生产收紧范围（生产 n_estimators≤200、lr∈[0.056,0.08]）。"""
        gs = oe.sample_genomes(n=60, seed=7)
        n_est = {g["params"]["n_estimators"] for g in gs}
        lrs = {g["params"]["learning_rate"] for g in gs}
        assert 300 in n_est, "应含生产上限之外的取值"
        assert any(x > 0.1 for x in lrs), "应含生产邻域之外的 lr"

    def test_g4_three_dimensions_present(self):
        gs = oe.sample_genomes(n=5, seed=3)
        for g in gs:
            assert set(g["params"].keys()) >= {
                "n_estimators",
                "max_depth",
                "learning_rate",
                "reg_alpha",
                "reg_lambda",
            }
            assert g["learning_rate"]["schedule_type"] in ("cosine", "constant", "linear")
            assert "topology_id" in g["logic_topology"]
            assert g["logic_topology"]["router_priority"][0] == "fallback"

    def test_g5_zero_n(self):
        assert oe.sample_genomes(n=0) == []


class TestScoreBlacklistGate:
    """黑名单闸门：预测类指标严禁入 genome 评分（§3.7.6 代码级纪律）。"""

    @pytest.mark.parametrize(
        "bad_key",
        ["top8_accuracy", "hit_rate", "accuracy", "auc", "f1", "win", "命中率", "top8", "top_k_hit"],
    )
    def test_g6_forbidden_keys_raise(self, bad_key: str):
        gs = oe.sample_genomes(n=1, seed=1)
        with pytest.raises(ValueError, match="预测类指标"):
            oe.score_genome(gs[0], {bad_key: 0.5})

    def test_g7_valid_meta_metrics_score(self):
        gs = oe.sample_genomes(n=1, seed=1)
        m = {
            "stall_rate": 0.3,
            "gate_health": 1.0,
            "coord_latency_ms": 120.0,
            "degrade_rate": 0.05,
            "rejected_proposal_score": 0.4,
        }
        scored = oe.score_genome(gs[0], m)
        assert scored["status"] == "scored"
        assert 0.0 <= scored["meta_health"]["score"] <= 1.0
        # 全优指标应显著高于全差指标
        good = oe.score_genome(gs[0], {**m, "stall_rate": 0.0, "degrade_rate": 0.0, "coord_latency_ms": 0.0})
        bad = oe.score_genome(gs[0], {**m, "stall_rate": 5.0, "degrade_rate": 5.0, "coord_latency_ms": 9000.0})
        assert good["meta_health"]["score"] > bad["meta_health"]["score"]


class TestRankAndFlush:
    def test_g8_rank_scored_first(self):
        gs = oe.sample_genomes(n=3, seed=5)
        scored = oe.score_genome(gs[0], {"stall_rate": 0.1, "gate_health": 1.0})
        ranked = oe.rank_genomes([gs[1], scored, gs[2]])
        assert ranked[0]["genome_id"] == scored["genome_id"]

    def test_g9_flush_to_tmp(self, tmp_path: Path):
        gs = oe.sample_genomes(n=4, seed=9)
        p = oe.flush_genome_pool(gs, tmp_path)
        assert p is not None and p.exists()
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["count"] == 4
        # 硬边界：绝不写生产配置
        assert not (tmp_path / "models" / "best_hyperparams.json").exists()
        assert not (tmp_path / "config" / "model_config.yaml").exists()

    def test_g10_no_prediction_metric_in_genome_schema(self):
        """genome schema 本身不含任何预测指标字段。"""
        gs = oe.sample_genomes(n=1, seed=1)
        blob = json.dumps(gs[0], ensure_ascii=False).lower()
        for bad in ("top8", "hit_rate", "accuracy", "auc", "中奖"):
            assert bad not in blob, f"genome schema 不应含 {bad}"
