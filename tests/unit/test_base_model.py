"""A 部分：base_model 接口契约层单元测试。

覆盖：FeatureContract（latest.json 自洽性 + 列校验）、TemperatureCalibrator
（NLL 拟合方向性 + apply 归一化）、校准指标、ModelOutput 形状契约。
"""
import json

import numpy as np
import pytest

from src.core.models.base_model import (
    ContractViolationError,
    FeatureContract,
    ModelOutput,
    N_DIGITS,
    N_POSITIONS,
    TemperatureCalibrator,
    brier_full,
    ece_top1,
    normalized_entropy,
    validate_proba_shape,
)


def _rand_proba(n: int, seed: int = 7, temp: float = 1.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    logits = rng.normal(size=(n, N_POSITIONS, N_DIGITS)) / temp
    logits -= logits.max(axis=2, keepdims=True)
    p = np.exp(logits)
    return p / p.sum(axis=2, keepdims=True)


class TestFeatureContract:
    def _write(self, tmp_path, count, cols=None, omit_count=False):
        cols = cols if cols is not None else [f"f{i}" for i in range(count)]
        data = {"version_id": "v_test", "feature_cols": cols}
        if not omit_count:
            data["feature_count"] = count
        path = tmp_path / "latest.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_load_ok(self, tmp_path):
        c = FeatureContract(self._write(tmp_path, 3))
        assert c.feature_count == 3
        assert c.version_id == "v_test"

    def test_count_mismatch_raises(self, tmp_path):
        path = self._write(tmp_path, 3)          # count=3 但只有 2 列
        path.write_text(json.dumps({"version_id": "v", "feature_count": 3,
                                    "feature_cols": ["a", "b"]}), encoding="utf-8")
        with pytest.raises(ContractViolationError):
            FeatureContract(path).feature_count

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(ContractViolationError):
            FeatureContract(tmp_path / "nope.json").feature_cols

    def test_validate_columns_missing_raises(self, tmp_path):
        c = FeatureContract(self._write(tmp_path, 3))
        with pytest.raises(ContractViolationError, match="缺失"):
            c.validate_columns(["f0", "f1"])

    def test_validate_columns_extra_raises(self, tmp_path):
        c = FeatureContract(self._write(tmp_path, 2))
        with pytest.raises(ContractViolationError, match="多出"):
            c.validate_columns(["f0", "f1", "fX"])


class TestTemperatureCalibrator:
    def test_overconfident_gets_T_gt_1(self):
        n = 400
        y = np.random.default_rng(1).integers(0, N_DIGITS, size=(n, N_POSITIONS))
        # 人造过自信：真实均匀，但预测把某位推到 0.5
        p = np.full((n, N_POSITIONS, N_DIGITS), 0.5 / (N_DIGITS - 1))
        p[:, :, 0] = 0.5

        def _nll(pp):
            picked = pp[np.arange(n)[:, None], np.arange(N_POSITIONS)[None, :], y]
            return float(-np.mean(np.log(np.clip(picked, 1e-9, 1))))

        nll_before = _nll(p)
        calib = TemperatureCalibrator().fit(p, y)
        assert np.all(calib.temperatures > 1.0)
        nll_after = _nll(calib.apply(p))
        assert nll_after < nll_before

    def test_apply_preserves_row_sums(self):
        p = _rand_proba(5)
        out = TemperatureCalibrator(temperatures=[1.7] * 5).apply(p)
        assert out.shape == (5, N_POSITIONS, N_DIGITS)
        assert np.allclose(out.sum(axis=2), 1.0, atol=1e-9)

    def test_identity_T1_is_fixed_point(self):
        p = _rand_proba(3, seed=3)
        out = TemperatureCalibrator().apply(p)
        assert np.allclose(out, p, atol=1e-9)

    def test_invalid_temperature_raises(self):
        with pytest.raises(ContractViolationError):
            TemperatureCalibrator(temperatures=[1.0, 0.0, 1.0, 1.0, 1.0])


class TestMetrics:
    def test_uniform_pred_random_y_brier_near_uniform_baseline(self):
        n = 500
        p = np.full((n, N_POSITIONS, N_DIGITS), 0.1)
        y = np.random.default_rng(2).integers(0, N_DIGITS, size=(n, N_POSITIONS))
        # 预测=均匀、真实独立：Brier 期望 = 9*(0.1)^2 + (0.9)^2 = 0.9
        assert abs(brier_full(p, y) - 0.9) < 0.02

    def test_ece_perfect_confidence(self):
        # 永远给命中位 1.0 置信 → ECE=0
        n = 100
        y = np.random.default_rng(3).integers(0, N_DIGITS, size=(n, N_POSITIONS))
        p = np.zeros((n, N_POSITIONS, N_DIGITS))
        for i in range(n):
            for j in range(N_POSITIONS):
                p[i, j, y[i, j]] = 1.0
        assert ece_top1(p, y) < 1e-9

    def test_normalized_entropy_bounds(self):
        assert normalized_entropy(np.full(10, 0.1)) == pytest.approx(1.0, abs=1e-6)
        assert normalized_entropy(np.eye(10)[3]) == pytest.approx(0.0, abs=1e-6)


class TestShapeContract:
    def test_bad_shape_raises(self):
        with pytest.raises(ContractViolationError):
            validate_proba_shape(np.zeros((5, 9)), "x")

    def test_nan_raises(self):
        a = np.full((5, 10), 0.1)
        a[0, 0] = np.nan
        with pytest.raises(ContractViolationError):
            validate_proba_shape(a, "x")

    def test_row_sum_violation_raises(self):
        with pytest.raises(ContractViolationError):
            validate_proba_shape(np.full((5, 10), 0.2), "x")

    def test_modeloutput_post_init_validates(self):
        bad = np.full((5, 10), 0.2)
        with pytest.raises(ContractViolationError):
            ModelOutput(proba=bad, raw_proba=np.full((5, 10), 0.1),
                        epistemic=0.0, aleatoric=0.1)
