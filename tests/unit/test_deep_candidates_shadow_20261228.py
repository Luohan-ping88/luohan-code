"""P2/P3/P4 回归锁：walk-forward 候选、在线学习、影子晋升/回滚。

对应《深度学习能力加强设计》：
- P2 候选必须 walk-forward 且与均匀基线并列比较，过不了门登记 NO_SKILL；
- P3 在线学习冷启动只观测、延迟标签、指数遗忘、单期有界；
- P4 影子 ≥60 期 + 门控 EDGE + 人工确认才可晋升，晋升前 .ocbak、可回滚。
"""

from __future__ import annotations

import json

import numpy as np

from src.core.models import deep_candidates as dc
from src.core.models import online_learner as ol
from src.core.models import shadow_registry as sr


def _learnable(n=500, seed=0):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 4))
    y = np.clip(((X[:, 0] + 2) * 2.4).astype(int), 0, 9)
    return X, y


class TestDeepCandidates:
    def test_logreg_walk_forward_beats_uniform_on_learnable_data(self):
        X, y = _learnable()
        res = dc.walk_forward_eval(
            X, y, dc.CANDIDATE_FACTORIES["logreg"],
            candidate="logreg", position="wan",
            min_train=250, test_block=50, max_folds=4,
        )
        assert res.n_test > 0
        assert res.delta_nll_vs_uniform < -0.05
        assert res.gate != "INSUFFICIENT"

    def test_random_labels_are_no_skill(self):
        rng = np.random.default_rng(7)
        X = rng.normal(size=(500, 4))
        y = rng.integers(0, 10, size=500)
        res = dc.walk_forward_eval(
            X, y, dc.CANDIDATE_FACTORIES["logreg"],
            candidate="logreg", min_train=250, test_block=50, max_folds=4,
        )
        assert dc.gate_candidate(res) == "NO_SKILL"

    def test_insufficient_data(self):
        X, y = _learnable(n=100)
        res = dc.walk_forward_eval(X, y, dc.CANDIDATE_FACTORIES["logreg"], min_train=500)
        assert res.gate == "INSUFFICIENT"
        assert dc.gate_candidate(res) == "INSUFFICIENT"

    def test_factories_build_estimators(self):
        for name, factory in dc.CANDIDATE_FACTORIES.items():
            est = factory(seed=1)
            assert hasattr(est, "fit") and hasattr(est, "predict_proba"), name

    def test_gate_respects_top8_drop(self):
        res = dc.WalkForwardResult(
            candidate="x", position="wan", n_test=100,
            nll=2.20, top8=0.70, brier=0.8, delta_nll_vs_uniform=-0.10,
        )
        assert dc.gate_candidate(res) == "NO_SKILL"


class TestOnlineLearner:
    def test_cold_start_only_observes(self):
        learner = ol.OnlineDigitLearner(cold_start_n=3)
        assert learner.observe([0.1] * 4, period=1) is None
        assert learner.state.n_seen == 1

    def test_activates_after_cold_start_and_predicts_distribution(self):
        learner = ol.OnlineDigitLearner(cold_start_n=2)
        rng = np.random.default_rng(0)
        for _ in range(2):
            learner.observe([0.0] * 4, period=1)
        X = rng.normal(size=(40, 4))
        y = np.clip(((X[:, 0] + 2) * 2.4).astype(int), 0, 9)
        out = learner.update(X, y)
        assert out["updated"] == 40
        proba = learner.predict_proba(X[0])
        assert proba.shape == (10,)
        assert abs(float(proba.sum()) - 1.0) < 1e-9

    def test_decay_weight_is_monotone(self):
        assert ol.decay_weight(0, 100) == 1.0
        assert ol.decay_weight(100, 100) == 0.5
        assert ol.decay_weight(200, 100) < ol.decay_weight(100, 100)

    def test_empty_update_is_safe(self):
        learner = ol.OnlineDigitLearner()
        assert learner.update([], [])["updated"] == 0

    def test_state_serializable(self, tmp_path):
        learner = ol.OnlineDigitLearner(cold_start_n=1)
        learner.observe([0.1] * 4, period=2026348)
        p = learner.save_state(tmp_path / "online_state.json")
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["state"]["last_period"] == 2026348


class TestShadowRegistry:
    def test_requires_60_periods_and_edge(self, tmp_path):
        sr.register_candidate("mlp_v1", {"family": "mlp"}, models_dir=tmp_path)
        for i in range(59):
            sr.record_shadow(
                "mlp_v1", 2026300 + i, {"wan": [0.1] * 10}, models_dir=tmp_path
            )
        check = sr.evaluate_promotion("mlp_v1", gate_verdict="EDGE", models_dir=tmp_path)
        assert check["eligible"] is False
        assert "60" in check["reasons"][0]

        sr.record_shadow("mlp_v1", 2026359, {"wan": [0.1] * 10}, models_dir=tmp_path)
        assert sr.shadow_period_count("mlp_v1", models_dir=tmp_path) == 60
        assert sr.evaluate_promotion(
            "mlp_v1", gate_verdict="EDGE", models_dir=tmp_path
        )["eligible"] is True
        assert sr.evaluate_promotion(
            "mlp_v1", gate_verdict="NO_SKILL", models_dir=tmp_path
        )["eligible"] is False

    def test_promote_requires_human_and_backs_up_then_rolls_back(self, tmp_path):
        models = tmp_path
        sr.register_candidate("mlp_v1", models_dir=models)
        for i in range(60):
            sr.record_shadow("mlp_v1", 2026200 + i, {"wan": [0.1] * 10}, models_dir=models)
        artifact = models / "enhanced_predictor_v10.pkl"
        artifact.write_bytes(b"old-model")

        denied = sr.promote(
            "mlp_v1", gate_verdict="EDGE", approved_by="",
            artifacts=[artifact], models_dir=models,
        )
        assert denied["promoted"] is False
        assert artifact.read_bytes() == b"old-model"

        ok = sr.promote(
            "mlp_v1", gate_verdict="EDGE", approved_by="ops",
            artifacts=[artifact], models_dir=models,
        )
        assert ok["promoted"] is True
        assert (models / "enhanced_predictor_v10.pkl.ocbak").exists()
        reg = sr.load_registry(models)
        assert reg["candidates"]["mlp_v1"]["status"] == "promoted"

        artifact.write_bytes(b"new-model")
        rb = sr.rollback("mlp_v1", models_dir=models)
        assert rb["rolled_back"] is True
        assert artifact.read_bytes() == b"old-model"
        assert sr.load_registry(models)["candidates"]["mlp_v1"]["status"] == "rolled_back"

    def test_shadow_record_is_idempotent(self, tmp_path):
        sr.register_candidate("c", models_dir=tmp_path)
        sr.record_shadow("c", 1, {"wan": [0.1] * 10}, models_dir=tmp_path)
        sr.record_shadow("c", 1, {"wan": [0.2] * 10}, models_dir=tmp_path)
        assert sr.shadow_period_count("c", models_dir=tmp_path) == 1
