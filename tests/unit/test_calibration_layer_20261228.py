"""校准层（P1）回归锁：均匀收缩/温度/无技能回退/在线慢更新/回滚。

对应 2026-12-28 观测审计与《深度学习能力加强设计》P1：当前模型 NLL 差于均匀、
Top-8 低于基线 ⇒ 必须先做「校准 / 无信号回退」，且无技能时生产输出收缩分布。
"""

from __future__ import annotations

import json

import numpy as np

from src.core.models import calibration_layer as cl


def _uniform_data(n=80, seed=0):
    rng = np.random.default_rng(seed)
    proba = np.full((n, 5, 10), 0.1)
    y = rng.integers(0, 10, size=(n, 5))
    return proba, y


def _signal_data(n=80, seed=1):
    rng = np.random.default_rng(seed)
    y = rng.integers(0, 10, size=(n, 5))
    proba = np.full((n, 5, 10), 0.02)
    for i in range(n):
        for j in range(5):
            proba[i, j, y[i, j]] = 0.82
    proba = proba / proba.sum(axis=-1, keepdims=True)
    return proba, y


def _cfg(**over):
    base = {
        "enabled": True,
        "apply_in_production": True,
        "min_periods": 60,
        "lambda_grid_step": 0.05,
        "lambda_floor_no_skill": 0.5,
        "delta_nll_edge_threshold": -0.005,
        "temperature_bounds": [0.2, 5.0],
        "online": {"enabled": True, "half_life": 150, "max_step": 0.1},
    }
    base.update(over)
    return base


class TestFitGate:
    def test_uniform_data_registers_no_skill(self):
        proba, y = _uniform_data()
        payload = cl.fit_calibration(proba, y, config=_cfg())
        assert payload["skill"] == cl.SKILL_NO_SKILL
        assert min(payload["lambda"]) >= 0.5, "无技能必须强制 λ 下限"
        m = payload["metrics"]
        assert m["nll_calibrated"] <= m["nll_uniform"] + 1e-9
        assert m["top8_calibrated"] >= m["top8_model"]

    def test_strong_signal_is_edge_and_not_floored(self):
        proba, y = _signal_data()
        payload = cl.fit_calibration(proba, y, config=_cfg())
        assert payload["skill"] == cl.SKILL_EDGE
        assert payload["lambda"] == payload["lambda_fit"]
        assert payload["metrics"]["nll_calibrated"] < payload["metrics"]["nll_uniform"]

    def test_insufficient_data(self):
        proba, y = _uniform_data(n=10)
        payload = cl.fit_calibration(proba, y, config=_cfg(min_periods=60))
        assert payload["skill"] == cl.SKILL_INSUFFICIENT
        assert payload["n_observations"] == 10


class TestPersistence:
    def test_save_load_and_backup(self, tmp_path):
        proba, y = _uniform_data()
        payload = cl.fit_calibration(proba, y, config=_cfg())
        cl.save_active(payload, models_dir=tmp_path)
        assert (tmp_path / "calibration" / "active.json").exists()
        loaded = cl.load_active(tmp_path)
        assert loaded["skill"] == cl.SKILL_NO_SKILL
        # 二次保存产生 .ocbak
        cl.save_active({**payload, "generated_at": "x"}, models_dir=tmp_path)
        assert (tmp_path / "calibration" / "active.json.ocbak").exists()

    def test_no_skill_registry_written(self, tmp_path):
        proba, y = _uniform_data()
        payload = cl.fit_calibration(proba, y, config=_cfg())
        cl.save_active(payload, models_dir=tmp_path)
        reg = json.loads(
            (tmp_path / "calibration" / "no_skill_registry.json").read_text(encoding="utf-8")
        )
        assert reg["verdict"] == cl.SKILL_NO_SKILL
        assert reg["metrics"]["nll_model"] >= reg["metrics"]["nll_uniform"] - 1e-9


class TestApply:
    def _prediction(self):
        probs = [0.35, 0.2, 0.1, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05]
        return {
            pos: {
                "top_k": [0, 1, 2, 3, 4, 5, 6, 7],
                "probabilities": [round(p, 4) for p in probs[:8]],
                "fused_probs": probs,
            }
            for pos in cl.POSITIONS
        }

    def test_apply_caps_lambda_and_derives_topk(self, tmp_path):
        # 【2026350】旧版 active 可能仍带 λ=1.0：生效值必须封顶 0.95，
        # 不得输出精确均匀（否则 argsort 并列 → 数字升序 01234567）。
        params = {
            "skill": cl.SKILL_NO_SKILL,
            "lambda": [1.0] * 5,
            "temperature": [1.0] * 5,
            "generated_at": "t",
        }
        cl.save_active(params, models_dir=tmp_path)
        pred, meta = cl.apply_to_prediction(self._prediction(), models_dir=tmp_path, config=_cfg())
        assert meta["applied"] is True
        assert meta["no_skill"] is True
        assert meta["lambda_effective"] == [0.95] * 5
        fused = pred["wan"]["fused_probs"]
        assert max(fused) > 0.1, "λ_effective=0.95 必须保留模型偏离，不得精确均匀"
        assert pred["wan"]["top_k"] == [0, 1, 2, 3, 4, 5, 6, 7]
        assert len(pred["wan"]["probabilities"]) == 8
        assert pred["wan"]["calibration"]["lambda_fit"] == 1.0
        assert pred["wan"]["calibration"]["lambda_effective"] == 0.95
        assert pred["wan"]["calibration"]["label"] == cl.NO_SKILL_LABEL

    def test_missing_params_is_noop(self, tmp_path):
        pred = self._prediction()
        out, meta = cl.apply_to_prediction(pred, models_dir=tmp_path, config=_cfg())
        assert meta["applied"] is False
        assert out is not pred or out == pred
        assert out["wan"]["top_k"] == [0, 1, 2, 3, 4, 5, 6, 7]

    def test_disabled_config_is_noop(self, tmp_path):
        cl.save_active({"skill": "NO_SKILL", "lambda": [1] * 5, "temperature": [1] * 5}, models_dir=tmp_path)
        pred = self._prediction()
        out, meta = cl.apply_to_prediction(
            pred, models_dir=tmp_path, config=_cfg(enabled=False)
        )
        assert meta["applied"] is False
        assert out["wan"]["top_k"] == pred["wan"]["top_k"]

    def test_missing_fused_is_noop(self, tmp_path):
        cl.save_active({"skill": "NO_SKILL", "lambda": [1] * 5, "temperature": [1] * 5}, models_dir=tmp_path)
        pred = {pos: {"top_k": [0, 1, 2, 3, 4, 5, 6, 7]} for pos in cl.POSITIONS}
        out, meta = cl.apply_to_prediction(pred, models_dir=tmp_path, config=_cfg())
        assert meta["applied"] is False
        assert out["ge"]["top_k"] == [0, 1, 2, 3, 4, 5, 6, 7]


class TestOnline:
    def test_update_is_bounded(self):
        base = {"lambda": [0.5] * 5, "temperature": [1.0] * 5}
        proba, y = _signal_data(n=100)
        out = cl.online_update(base, proba, y, config=_cfg())
        for a, b in zip(base["lambda"], out["lambda"]):
            assert abs(b - a) <= 0.1 + 1e-9
        for a, b in zip(base["temperature"], out["temperature"]):
            assert abs((b - a) / a) <= 0.1 + 1e-9
        assert out["online_updates"] == 1

    def test_disabled_returns_same(self):
        base = {"lambda": [0.5] * 5, "temperature": [1.0] * 5}
        proba, y = _signal_data(n=100)
        cfg = _cfg(online={"enabled": False})
        assert cl.online_update(base, proba, y, config=cfg) == base


class TestVectorScalingAndConformal:
    def test_vector_scaling_flattens_overconfident_noise(self):
        rng = np.random.default_rng(3)
        n = 1200
        y = rng.integers(0, 10, size=(n, 5))
        proba = np.full((n, 5, 10), 0.01)
        for i in range(n):
            for j in range(5):
                # 随机挑一个数字给 0.91，与实际标签无关（过度自信 + 无信息）
                proba[i, j, rng.integers(0, 10)] = 0.91
        proba = proba / proba.sum(axis=-1, keepdims=True)
        vs = cl.fit_vector_scaling(proba, y, min_obs=1000)
        assert vs is not None
        assert len(vs["positions"]) == 5
        applied = cl.apply_vector_scaling(proba, vs)
        base_nll = -np.mean(np.log(np.clip(proba[np.arange(n)[:, None], np.arange(5)[None, :], y], 1e-12, None)))
        new_nll = -np.mean(np.log(np.clip(applied[np.arange(n)[:, None], np.arange(5)[None, :], y], 1e-12, None)))
        assert new_nll < base_nll, "向量缩放应把过度自信的无信息分布压平"
        assert np.allclose(applied.sum(axis=-1), 1.0, atol=1e-9)

    def test_vector_scaling_requires_min_obs(self):
        proba, y = _uniform_data(n=80)
        assert cl.fit_vector_scaling(proba, y, min_obs=1000) is None

    def test_conformal_report_coverage_near_target(self):
        rng = np.random.default_rng(5)
        proba = np.full((100, 5, 10), 0.1)
        y = rng.integers(0, 10, size=(100, 5))
        rep = cl.conformal_report(proba, y, levels=(0.85, 0.90))
        assert rep["0.85"]["mean_set_size"] == 9
        assert 0.80 <= rep["0.85"]["empirical_coverage"] <= 0.95
        assert rep["0.90"]["mean_set_size"] == 10


class TestArchivePairs:
    def test_pairs_from_archive_skips_incomplete(self):
        archive = {
            "1": {
                "actual": {"wan": 1, "qian": 2, "bai": 3, "shi": 4, "ge": 5},
                "predictions": {
                    pos: {"fused_probs": [0.1] * 10} for pos in cl.POSITIONS
                },
            },
            "2": {
                "actual": {"wan": 1},
                "predictions": {pos: {"fused_probs": [0.1] * 10} for pos in cl.POSITIONS},
            },
            "3": {
                "actual": {"wan": 1, "qian": 2, "bai": 3, "shi": 4, "ge": 5},
                "predictions": {"wan": {"fused_probs": [0.1] * 10}},
            },
        }
        proba, y, periods = cl.pairs_from_archive(archive)
        assert proba.shape == (1, 5, 10)
        assert periods == ["1"]
        assert list(y[0]) == [1, 2, 3, 4, 5]


class TestFitFromArchiveEntry:
    """``fit_from_archive`` / ``fit_and_save_from_archive`` 这两个脚本/训练入口。

    它们是「归档 → 校准参数」的唯一落盘通道，此前只测了底层的
    ``fit_calibration``/``save_active``。这里锁定：
    1. 期号区间如实回填（报表/门控依赖它核对数据新鲜度）；
    2. 样本不足时**绝不写** active（避免用 10 期噪声覆盖生产校准）；
    3. 样本充足时落盘且可回读；在线路径累加更新计数并沿用无技能 λ 封顶。
    """

    def _archive(self, n=80, signal=True):
        rng = np.random.default_rng(7)
        y = rng.integers(0, 10, size=(n, 5))
        archive = {}
        for i in range(n):
            rec = {"actual": {}, "predictions": {}}
            for j, pos in enumerate(cl.POSITIONS):
                digit = int(y[i, j])
                rec["actual"][pos] = digit
                p = np.full(10, 0.02) if signal else np.full(10, 0.1)
                if signal:
                    p[digit] = 0.82
                rec["predictions"][pos] = {"fused_probs": (p / p.sum()).tolist()}
            archive[str(2026300 + i)] = rec
        return archive

    def test_fit_from_archive_reports_period_range(self):
        payload = cl.fit_from_archive(self._archive(n=80), config=_cfg())
        assert payload["period_range"] == ["2026300", "2026379"]
        assert payload["skill"] in {cl.SKILL_EDGE, cl.SKILL_NO_SKILL}

    def test_insufficient_samples_does_not_write_active(self, tmp_path):
        payload = cl.fit_and_save_from_archive(
            self._archive(n=10), models_dir=tmp_path, config=_cfg(min_periods=60)
        )
        assert payload["skill"] == cl.SKILL_INSUFFICIENT
        assert not (tmp_path / "calibration" / "active.json").exists(), (
            "样本不足不得覆盖生产校准参数"
        )

    def test_sufficient_samples_writes_and_roundtrips(self, tmp_path):
        payload = cl.fit_and_save_from_archive(self._archive(n=80), models_dir=tmp_path, config=_cfg())
        active = tmp_path / "calibration" / "active.json"
        assert active.exists()
        loaded = cl.load_active(tmp_path)
        assert loaded["skill"] == payload["skill"]
        assert loaded["period_range"] == ["2026300", "2026379"]

    def test_online_path_increments_and_caps_no_skill_lambda(self, tmp_path):
        archive = self._archive(n=80, signal=False)  # 均匀 ⇒ NO_SKILL
        cl.fit_and_save_from_archive(archive, models_dir=tmp_path, config=_cfg())
        payload = cl.fit_and_save_from_archive(
            archive, models_dir=tmp_path, config=_cfg(), online=True
        )
        assert payload["online_updates"] == 1
        assert payload["last_online_n"] == 80
        assert max(payload["lambda"]) <= cl.DEFAULT_LAMBDA_CAP_NO_SKILL + 1e-9
