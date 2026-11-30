"""① 均匀参考模型测试：红线锚 + 幂等校准 + 红线判定函数。"""
import numpy as np
import pytest

from src.core.models.uniform_reference import (
    UNIFORM_BRIER,
    UNIFORM_NLL,
    UniformReferenceModel,
    beats_uniform,
)


class TestUniformReferenceModel:
    def test_proba_is_uniform_and_shape(self):
        m = UniformReferenceModel()
        out = m.predict_proba({"x": 1})
        assert out.proba.shape == (5, 10)
        assert np.allclose(out.proba, 0.1)
        assert np.allclose(out.proba.sum(axis=1), 1.0, atol=1e-12)

    def test_entropy_saturated(self):
        out = UniformReferenceModel().predict_proba(None)
        assert out.aleatoric == pytest.approx(1.0, abs=1e-9)
        assert out.epistemic == 0.0

    def test_calibrate_is_idempotent(self):
        """均匀是温度变换不动点：任何 T 都产出同一分布 → 实现上显式保持 T=1。"""
        m = UniformReferenceModel()
        n, y = 200, np.random.default_rng(0).integers(0, 10, size=(200, 5))
        p = np.full((n, 5, 10), 0.1)
        m.calibrate(p, y)
        assert np.allclose(m.calibrator.temperatures, 1.0, atol=1e-12)
        assert np.allclose(m.predict_proba(None).proba, 0.1)

    def test_temperature_scaling_cannot_move_uniform(self):
        """(0.1)^(1/T) 归一化后仍是均匀 —— 幂等性的数学依据。"""
        from src.core.models.base_model import TemperatureCalibrator
        p = np.full((3, 5, 10), 0.1)
        for t in (0.3, 1.0, 4.0):
            out = TemperatureCalibrator(temperatures=[t] * 5).apply(p)
            assert np.allclose(out, 0.1, atol=1e-9)

    def test_contract_validation_still_applies(self, tmp_path):
        import json
        path = tmp_path / "latest.json"
        path.write_text(json.dumps({"version_id": "v1", "feature_count": 2,
                                    "feature_cols": ["a", "b"]}), encoding="utf-8")
        from src.core.models.base_model import ContractViolationError, FeatureContract
        m = UniformReferenceModel(contract=FeatureContract(path))
        with pytest.raises(ContractViolationError):
            m.predict_proba(None, feature_cols=["a"])

    def test_describe_marks_reference(self, tmp_path):
        """describe() 的特征合约来自显式注入，干净克隆无需生产 latest.json。"""
        import json

        path = tmp_path / "latest.json"
        path.write_text(
            json.dumps({"version_id": "v1", "feature_count": 2,
                        "feature_cols": ["a", "b"]}),
            encoding="utf-8",
        )
        from src.core.models.base_model import FeatureContract

        d = UniformReferenceModel(contract=FeatureContract(path)).describe()
        assert d["kind"] == "reference_baseline"


class TestRedline:
    def test_uniform_exactly_at_redline_is_not_win(self):
        r = beats_uniform(brier=UNIFORM_BRIER, nll=UNIFORM_NLL)
        assert r["beats_uniform"] is False

    def test_measured_ensemble_fails_redline(self):
        """2026-10-19 实测 ensemble(fused): Brier 0.9101 / NLL 2.3454 → 未越线。"""
        r = beats_uniform(brier=0.9101, nll=2.3454)
        assert r["beats_uniform"] is False
        assert r["checks"]["brier"]["better"] is False

    def test_slightly_better_counts_as_win(self):
        r = beats_uniform(brier=0.895, nll=2.29)
        assert r["beats_uniform"] is True

    def test_mixed_verdict_is_false(self):
        assert beats_uniform(brier=0.89, nll=2.35)["beats_uniform"] is False

    def test_requires_one_metric(self):
        with pytest.raises(ValueError):
            beats_uniform()
