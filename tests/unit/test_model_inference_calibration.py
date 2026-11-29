# -*- coding: utf-8 -*-
"""逐模型推理策略校准层单测（O-105）。

覆盖四类不变量：
  1. 各策略算子语义（幂等 / 收敛到均匀 / 保序）
  2. fail-open：未知策略、配置缺失/损坏、环境变量关闭
  3. 生效签名只报非 as_is 且未被单模型 enabled=False 挡掉的项
  4. 生产默认语义：config enabled=false ⇒ 完全等价 as_is（宁可不改，不可改错）
"""
import json
import math

import numpy as np
import pytest

from src.core.models import model_inference_calibration as calib


def _p(**kw):
    a = np.array(kw.get("raw", [0.30, 0.20, 0.12, 0.10, 0.08, 0.06, 0.05, 0.04, 0.03, 0.02]),
                 dtype=float)
    return a / a.sum()


# ---------------------------------------------------------------- 算子语义


def test_as_is_is_idempotent():
    p = _p()
    assert np.allclose(calib.apply_strategy(p, "as_is"), p / p.sum(), atol=1e-12)


def test_shrink_endpoints():
    p = _p()
    assert np.allclose(calib.apply_strategy(p, "shrink", 0.0), p / p.sum(), atol=1e-12)
    q = calib.apply_strategy(p, "shrink", 1.0)
    assert np.allclose(q, np.full(10, 0.1), atol=1e-12)


def test_shrink_is_monotone_in_lambda():
    """λ 越大，max p 越小（单调趋向均匀）—— 防止符号写反。"""
    p = _p()
    mx = [calib.apply_strategy(p, "shrink", lam).max() for lam in (0.0, 0.25, 0.5, 0.75, 1.0)]
    assert all(a >= b - 1e-12 for a, b in zip(mx, mx[1:])), mx


def test_temperature_preserves_order_and_flattens():
    p = _p()
    q = calib.apply_strategy(p, "temperature", 2.0)
    assert list(np.argsort(-q)) == list(np.argsort(-p))
    assert q.max() < p.max()
    assert abs(q.sum() - 1.0) < 1e-9


def test_rank_unif_preserves_order_and_has_fixed_shape():
    p = _p()
    q = calib.apply_strategy(p, "rank_unif")
    assert list(np.argsort(-q)) == list(np.argsort(-p))
    assert abs(q.sum() - 1.0) < 1e-9
    assert abs(q.max() - 10.0 / 55.0) < 1e-9


def test_unknown_strategy_fails_open():
    p = _p()
    assert np.allclose(calib.apply_strategy(p, "not_a_strategy"), p / p.sum(), atol=1e-12)


# ---------------------------------------------------------------- 表与开关


def _table(enabled=True, models=None):
    base = {m: {"strategy": "as_is", "param": None} for m in
            ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")}
    if models:
        base.update(models)
    return {"schema": "model_inference_strategy.v1", "enabled": enabled, "models": base}


def test_active_signature_empty_when_disabled():
    t = _table(enabled=False, models={"itransformer": {"strategy": "shrink", "param": 0.95}})
    assert calib.active_signature(t) == {}


def test_active_signature_only_reports_non_as_is():
    t = _table(models={"itransformer": {"strategy": "shrink", "param": 0.95}})
    sig = calib.active_signature(t)
    assert list(sig) == ["itransformer"]
    assert sig["itransformer"] == {"strategy": "shrink", "param": 0.95}


def test_per_model_enabled_false_blocks_entry():
    t = _table(models={"itransformer": {"enabled": False, "strategy": "shrink", "param": 0.95}})
    assert calib.active_signature(t) == {}


def test_calibrate_set_disabled_is_identity():
    probas = {m: _p(raw=np.roll(_p(), i)) for i, m in enumerate(
        ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer"))}
    out, sig = calib.calibrate_set(probas, _table(enabled=False))
    assert sig == {}
    for m in probas:
        assert np.allclose(out[m], probas[m])


def test_calibrate_set_only_touches_enabled_model():
    probas = {m: _p(raw=np.roll(_p(), i)) for i, m in enumerate(
        ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer"))}
    t = _table(models={"itransformer": {"strategy": "shrink", "param": 1.0}})
    out, sig = calib.calibrate_set(probas, t)
    assert list(sig) == ["itransformer"]
    assert np.allclose(out["itransformer"], np.full(10, 0.1), atol=1e-12)
    for m in ("stacking", "hmm", "copula", "bsts", "mamba"):
        assert np.allclose(out[m], probas[m])


def test_calibrate_set_skips_missing_model_without_raising():
    t = _table(models={"itransformer": {"strategy": "shrink", "param": 0.95}})
    out, sig = calib.calibrate_set({"bsts": _p()}, t)
    assert sig == {}
    assert np.allclose(out["bsts"], _p() / _p().sum())


# ---------------------------------------------------------------- 配置 I/O


def test_load_table_missing_file_falls_back_disabled(tmp_path):
    t = calib.load_table(tmp_path / "nope.json")
    assert t["enabled"] is False
    assert all(v["strategy"] == "as_is" for v in t["models"].values())


def test_load_table_corrupt_file_falls_back_disabled(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{not json", encoding="utf-8")
    t = calib.load_table(p)
    assert t["enabled"] is False


def test_env_var_forces_off(monkeypatch, tmp_path):
    # 表里放一条真策略：若 env 没被尊重，active_signature 会非空 ⇒ 本测试能真的失败
    tbl = _table(enabled=True, models={"itransformer": {"strategy": "shrink", "param": 0.95}})
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(tbl), encoding="utf-8")
    monkeypatch.setattr(calib, "CONFIG_PATH", p)
    monkeypatch.setattr(calib, "_TABLE_CACHE", None, raising=False)
    assert calib.is_enabled() is True
    assert calib.active_signature(tbl) == {"itransformer": {"strategy": "shrink", "param": 0.95}}
    for v in ("0", "off", "false", "no"):
        monkeypatch.setenv("PL5_MODEL_CALIB", v)
        assert calib.is_enabled() is False
        # ⛔ 开关与"生效签名"必须同步：否则审计侧会误判校准已生效（env 只关推理不关签名）
        assert calib.active_signature(tbl) == {}


# ---------------------------------------------------------------- 数值护栏


def test_always_returns_valid_simplex():
    rng = np.random.default_rng(7)
    for _ in range(50):
        p = rng.random(10)
        for s in ("as_is", "temperature", "shrink", "rank_unif", "blend_half"):
            q = calib.apply_strategy(p, s, 0.7)
            assert q.shape == (10,)
            assert np.all(np.isfinite(q))
            assert abs(q.sum() - 1.0) < 1e-9
            assert q.min() >= 0


def test_nll_of_matches_manual():
    p = _p()
    assert abs(calib.nll_of(p, 0) - (-math.log(p[0] / p.sum()))) < 1e-12
