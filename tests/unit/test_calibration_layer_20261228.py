"""校准层（P1）回归锁：均匀收缩/温度/无技能回退/在线慢更新/回滚。

对应 2026-12-28 观测审计与《深度学习能力加强设计》P1：当前模型 NLL 差于均匀、
Top-8 低于基线 ⇒ 必须先做「校准 / 无信号回退」，且无技能时生产输出收缩分布。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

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

    def test_apply_flattens_and_derives_topk(self, tmp_path):
        params = {
            "skill": cl.SKILL_NO_SKILL,
            "lambda": [1.0] * 5,
            "temperature": [1.0] * 5,
            "generated_at": "t",
        }
        cl.save_active(params, models_dir=tmp_path)
        pred, meta = cl.apply_to_prediction(self._prediction(), models_dir=tmp_path, config=_cfg())
        assert meta["applied"] is True
        fused = pred["wan"]["fused_probs"]
        assert max(fused) == pytest.approx(0.1, abs=1e-6), "λ=1 应退化为均匀"
        assert pred["wan"]["top_k"] == list(range(8))
        assert len(pred["wan"]["probabilities"]) == 8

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


class TestProductionWiring:
    """校准层必须同时接在 final 与 pre_sale 两个预测出口（2026-12-28 漏接回归锁）。

    缺陷：校准只接在 ``src/app/tasks/prediction.py``（final_prediction），而
    ``send_report`` 优先复用 ``pre_sale_prediction.json`` 作为邮件与归档预测
    ⇒ 校准在客户出口空转，且 final/pre_sale 两份产物口径分叉会让 C5 确定性
    自检（O-42 同型事故）每晚误报。

    说明：该链路依赖调度器/数据/模型真推理，单测以**源码结构锁**覆盖接线，
    与 O-42 的「结构性推导」范式一致；截取售前任务体避免 final 调用造成假阳性。
    """

    @staticmethod
    def _repo_root() -> Path:
        return Path(__file__).resolve().parents[2]

    def test_final_prediction_applies_calibration(self):
        src = (self._repo_root() / "src" / "app" / "tasks" / "prediction.py").read_text(
            encoding="utf-8"
        )
        assert "apply_to_prediction(" in src

    def test_pre_sale_prediction_applies_calibration_before_write(self):
        src = (self._repo_root() / "src" / "app" / "auto_scheduler_v8.py").read_text(
            encoding="utf-8"
        )
        start = src.index("def task_pre_sale_prediction")
        end = src.index("def _determinism_shadow_check", start)
        body = src[start:end]
        assert "apply_to_prediction(" in body, "售前预测出口必须应用校准层"
        assert body.index("apply_to_prediction(") < body.index(
            "pre_sale_path"
        ), "校准必须在写入 pre_sale_prediction.json 之前应用"
        assert '"calibration": _ps_calib_meta' in body, "校准元数据须随产物留痕"
