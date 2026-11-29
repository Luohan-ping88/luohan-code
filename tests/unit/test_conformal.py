"""⑤ Conformal Prediction 测试：得分定义、阈值monotonicity、保覆盖核验与 α 代价曲线。"""
import numpy as np
import pytest

from src.core.evaluation.conformal import (
    aps_score,
    build_and_validate,
    calibrate_aps,
    calibrate_rank,
    empirical_coverage,
    predict_set_aps,
    predict_set_rank,
    rank_score,
    sweep_alpha,
)


def _iid_data(n: int, seed: int = 0):
    rng = np.random.default_rng(seed)
    # 无信息模型：随机 Dirichlet 预测，真值独立均匀
    p = rng.dirichlet(np.ones(10), size=n)
    y = rng.integers(0, 10, size=n)
    return p, y


def _informative_data(n: int, seed: int = 1):
    """强信息模型：真值所在位置概率提升到 0.5，其余平摊。"""
    rng = np.random.default_rng(seed)
    y = rng.integers(0, 10, size=n)
    p = np.full((n, 10), 0.5 / 9)
    p[np.arange(n), y] = 0.5
    return p, y


class TestScores:
    def test_rank_score_definition(self):
        p = np.eye(10)[[3, 0]]        # 第一位预测第3个数，第二位预测第0个数
        y = np.array([3, 0])
        assert rank_score(p, y).tolist() == [1.0, 1.0]

    def test_rank_score_worst_case(self):
        p = np.eye(10)[[3]]
        y = np.array([9])             # 真值排最末位
        assert rank_score(p, y).tolist() == [10.0]

    def test_aps_score_definition(self):
        p = np.full((1, 10), 0.1)
        y = np.array([0])
        assert aps_score(p, y)[0] == pytest.approx(0.1)

    def test_aps_score_confident_is_small(self):
        p = np.eye(10)[[5]]
        assert aps_score(p, np.array([5]))[0] == pytest.approx(1.0, abs=1e-9)


class TestCalibration:
    def test_uninformative_needs_large_set_for_90pct(self):
        p_cal, y_cal = _iid_data(400, seed=2)
        k = calibrate_rank(rank_score(p_cal, y_cal), alpha=0.1)
        # 无信息模型 → 想要 90% 覆盖就必须几乎全包进去（诚实代价）
        assert k >= 9

    def test_informative_model_gets_small_set(self):
        p_cal, y_cal = _informative_data(400, seed=3)
        k = calibrate_rank(rank_score(p_cal, y_cal), alpha=0.1)
        assert k <= 2

    def test_tighter_alpha_never_shrinks_set(self):
        p_cal, y_cal = _iid_data(300, seed=4)
        ks = [calibrate_rank(rank_score(p_cal, y_cal), alpha=a) for a in (0.5, 0.2, 0.05)]
        assert ks[0] <= ks[1] <= ks[2]

    def test_tiny_calibration_set_rejected(self):
        with pytest.raises(ValueError, match="保覆盖结论不成立"):
            calibrate_rank(np.ones(10), alpha=0.1)

    def test_aps_threshold_bounds(self):
        p_cal, y_cal = _iid_data(300, seed=5)
        tau = calibrate_aps(aps_score(p_cal, y_cal), alpha=0.1)
        assert 0 < tau <= 1.0


class TestCoverage:
    def test_uninformative_meets_guarantee(self):
        p_cal, y_cal = _iid_data(600, seed=6)
        p_test, y_test = _iid_data(600, seed=7)
        r = build_and_validate(p_cal, y_cal, p_test, y_test, alpha=0.1)
        assert r.meets_guarantee, (r.test_coverage, r.threshold)
        assert r.mean_set_size >= 9

    def test_aps_meets_guarantee(self):
        p_cal, y_cal = _iid_data(600, seed=8)
        p_test, y_test = _iid_data(600, seed=9)
        r = build_and_validate(p_cal, y_cal, p_test, y_test, alpha=0.1, method="aps")
        assert r.meets_guarantee

    def test_informative_small_set_and_covered(self):
        p_cal, y_cal = _informative_data(500, seed=10)
        p_test, y_test = _informative_data(500, seed=11)
        r = build_and_validate(p_cal, y_cal, p_test, y_test, alpha=0.1)
        assert r.mean_set_size <= 3
        assert r.test_coverage >= 0.85

    def test_sweep_monotone_cost(self):
        p_cal, y_cal = _iid_data(500, seed=12)
        p_test, y_test = _iid_data(500, seed=13)
        rows = sweep_alpha(p_cal, y_cal, p_test, y_test)
        sizes = [r["mean_set_size"] for r in rows]
        assert sizes == sorted(sizes)                    # 覆盖要求越高，集合越大
        covers = [r["target_coverage"] for r in rows]
        assert covers == sorted(covers)

    def test_too_small_set_fails_guarantee(self):
        """守卫：集合过小必须判定不达标，防止 meets_guarantee 恒为 True。"""
        p_cal, y_cal = _iid_data(500, seed=16)
        p_test, y_test = _iid_data(1000, seed=17)
        k = calibrate_rank(rank_score(p_cal, y_cal), alpha=0.9)   # 名义覆盖仅 10%
        res = build_and_validate(p_cal, y_cal, p_test, y_test, alpha=0.1)
        ev = empirical_coverage(p_test, y_test, k=k)
        assert ev["mean_set_size"] < 5
        assert ev["coverage"] < 0.9
        assert res.threshold > k

    def test_bad_method_rejected(self):
        p_cal, y_cal = _iid_data(300, seed=14)
        with pytest.raises(ValueError):
            build_and_validate(p_cal, y_cal, p_cal, y_cal, method="magic")


class TestPredictionSets:
    def test_rank_set_size_and_order(self):
        p = np.zeros(10)
        p[[4, 1, 7]] = [0.5, 0.3, 0.2]
        s = predict_set_rank(p, 2)
        assert len(s) == 2
        assert set(s) == {4, 1}

    def test_aps_set_includes_until_threshold(self):
        p = np.array([0.5, 0.4, 0.1] + [0.0] * 7)
        s = predict_set_aps(p, 0.55)
        assert len(s) == 2                                # 累计到 0.55 需含第2个

    def test_empirical_coverage_requires_one_threshold(self):
        p, y = _iid_data(50, seed=15)
        with pytest.raises(ValueError):
            empirical_coverage(p, y)
