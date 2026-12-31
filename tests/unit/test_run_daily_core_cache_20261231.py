# -*- coding: utf-8 -*-
"""输入指纹复用的回归锁（2026-12-31）。

背景：``scripts/run_daily_core.py`` 的样本外验证在真实数据上要 727 s（320 期 × 2.27 s），
全量训练约 5–10 min。夜轮反复用同一份数据重跑时这两段是纯重复计算。

本轮加入**输入指纹**（期数 + 最新期号 + 特征列 + holdout + 末 512 期真值）复用：

1. 指纹必须是纯函数：同输入同值、任一维度变化即变（否则会把旧结果贴到新数据上）；
2. 命中时必须**完全跳过**重算（用「一调用就抛异常」的替身证明没算）；
3. 未命中时必须真的重算并落盘；
4. 训练复用必须走 ``load_models()``，失败则回退重训——不得因加载失败而空转。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "scripts" / "run_daily_core.py"
_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _load_script():
    spec = importlib.util.spec_from_file_location("_run_daily_core_cache_probe", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_run_daily_core_cache_probe"] = mod
    spec.loader.exec_module(mod)
    return mod


def _df(last_period: int = 2026348, n: int = 4) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "period": list(range(last_period - n + 1, last_period + 1)),
            **{p: list(range(n)) for p in _POSITIONS},
        }
    )


def test_fingerprint_is_pure_and_input_sensitive():
    mod = _load_script()
    df = _df()
    base = mod.input_fingerprint(df, _POSITIONS, 320)
    assert base == mod.input_fingerprint(df, _POSITIONS, 320)
    assert base != mod.input_fingerprint(df, _POSITIONS, 160), "holdout 变化必须改变指纹"
    assert base != mod.input_fingerprint(df, ["wan"], 320), "特征列变化必须改变指纹"
    assert base != mod.input_fingerprint(_df(2026349), _POSITIONS, 320), "新开奖必须改变指纹"
    changed = df.copy()
    changed.loc[changed.index[-1], "ge"] = 9
    assert base != mod.input_fingerprint(changed, _POSITIONS, 320), "末 512 期真值变化必须改变指纹"


def _wire(monkeypatch, mod, tmp_path, df, predictor_factory):
    import src.core.config as cfg
    import src.core.data.collector as collector_mod

    results, logs = tmp_path / "results", tmp_path / "logs"
    results.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cfg, "LOGS_DIR", logs)
    monkeypatch.setattr(cfg, "RESULTS_DIR", results)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "build_features", lambda d: (d, list(_POSITIONS), {"ridealong_dropped": 0}))
    monkeypatch.setitem(sys.modules, "src.core.models.enhanced_predictor",
                        SimpleNamespace(EnhancedPL5Predictor=predictor_factory))
    monkeypatch.setitem(sys.modules, "src.core.config", cfg)
    monkeypatch.setattr(collector_mod, "PL5DataCollector",
                        lambda *a, **k: SimpleNamespace(update_data=lambda: df))
    return results, logs


class _Predictor:
    def __init__(self, calls, load_ok=True):
        self.calls = calls
        self.load_ok = load_ok

    def fit(self, *_a, **_k):
        self.calls.append("fit")
        return self

    def save_models(self, training_samples=0):
        self.calls.append("save")

    def load_models(self, *_a, **_k):
        self.calls.append("load")
        return self.load_ok

    def predict(self, _row, _recent, top_k=8, period=None):
        return {p: {"top_k": list(range(8)), "probabilities": [0.1] * 8} for p in _POSITIONS}


def test_skip_oos_skips_stage(monkeypatch, tmp_path):
    mod = _load_script()
    calls: list[str] = []
    _wire(monkeypatch, mod, tmp_path, _df(), lambda *a, **k: _Predictor(calls))
    monkeypatch.setattr(sys, "argv", ["run_daily_core.py", "--skip-oos", "--skip-email"])
    assert mod.main() == 0
    manifest = json.loads(next((tmp_path / "results").glob("daily_run_*.json")).read_text(encoding="utf-8"))
    assert "oos_validation" not in manifest["stages"]
    assert manifest["stages"]["train"]["reused"] is False
    assert calls.count("fit") == 1


def test_oos_cache_hit_avoids_recompute(monkeypatch, tmp_path):
    """命中指纹缓存时不得再调用 evaluate_oos（用抛异常替身证明）。"""
    mod = _load_script()
    df = _df()
    results, _ = _wire(monkeypatch, mod, tmp_path, df, lambda *a, **k: _Predictor([]))
    fp = mod.input_fingerprint(df, _POSITIONS, 320)
    cached = {
        "holdout": 320, "n_eval": 2, "train_rows": 2,
        "overall_top8_coverage": 0.8, "uniform_expected": 0.8,
        "z_vs_uniform": 0.0, "verdict": "NO_EDGE",
        "positions": {p: {"top8_coverage": 0.8, "mean_rank": 4.0,
                          "mean_log_score": -2.3, "delta_nll_vs_uniform": 0.0} for p in _POSITIONS},
        "fingerprint": fp,
    }
    (results / f"oos_validation_{fp}.json").write_text(json.dumps(cached), encoding="utf-8")

    def _boom(*_a, **_k):
        raise AssertionError("命中缓存却重算了样本外验证")

    monkeypatch.setattr(mod, "evaluate_oos", _boom)
    monkeypatch.setattr(sys, "argv", ["run_daily_core.py", "--skip-email"])
    assert mod.main() == 0
    manifest = json.loads(next(results.glob("daily_run_*.json")).read_text(encoding="utf-8"))
    assert manifest["stages"]["oos_validation"]["reused"] is True
    assert manifest["stages"]["oos_validation"]["fingerprint"] == fp


def test_oos_cache_miss_recomputes(monkeypatch, tmp_path):
    mod = _load_script()
    df = _df()
    calls: list[str] = []
    results, _ = _wire(monkeypatch, mod, tmp_path, df, lambda *a, **k: _Predictor(calls))
    seen: list[int] = []

    def _fake_oos(_df, _feats, _cols, holdout):
        seen.append(holdout)
        return {"holdout": holdout, "n_eval": 1, "train_rows": 3,
                "overall_top8_coverage": 0.8, "uniform_expected": 0.8,
                "z_vs_uniform": 0.0, "verdict": "NO_EDGE",
                "positions": {p: {"top8_coverage": 0.8, "mean_rank": 4.0,
                                  "mean_log_score": -2.3, "delta_nll_vs_uniform": 0.0} for p in _POSITIONS}}

    monkeypatch.setattr(mod, "evaluate_oos", _fake_oos)
    monkeypatch.setattr(sys, "argv", ["run_daily_core.py", "--skip-email", "--holdout", "2"])
    assert mod.main() == 0
    assert seen == [2]
    files = list(results.glob("oos_validation_*.json"))
    assert len(files) == 1, "未命中时应写出一份带指纹的样本外结果"
    assert json.loads(files[0].read_text(encoding="utf-8"))["fingerprint"]


def test_train_reuse_requires_matching_fingerprint_and_load_success(monkeypatch, tmp_path):
    """指纹一致 + load_models 成功 ⇒ 不得 fit；load 失败 ⇒ 必须回退重训。"""
    mod = _load_script()
    df = _df()
    for load_ok, expect_fit in ((True, 0), (False, 1)):
        calls: list[str] = []
        tmp = tmp_path / f"case_{load_ok}"
        results, logs = _wire(monkeypatch, mod, tmp, df,
                              lambda *a, _c=calls, _ok=load_ok, **k: _Predictor(_c, load_ok=_ok))
        fp = mod.input_fingerprint(df, _POSITIONS)
        (logs / "training_info.json").write_text(
            json.dumps({"data_fingerprint": fp, "training_status": "SUCCESS"}), encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["run_daily_core.py", "--skip-oos", "--skip-email"])
        assert mod.main() == 0
        assert calls.count("fit") == expect_fit
        assert calls.count("load") == 1
        manifest = json.loads(next(results.glob("daily_run_*.json")).read_text(encoding="utf-8"))
        assert manifest["stages"]["train"]["reused"] is load_ok


def test_no_cache_flag_forces_recompute(monkeypatch, tmp_path):
    mod = _load_script()
    df = _df()
    calls: list[str] = []
    results, logs = _wire(monkeypatch, mod, tmp_path, df, lambda *a, **k: _Predictor(calls))
    fp = mod.input_fingerprint(df, _POSITIONS)
    (logs / "training_info.json").write_text(json.dumps({"data_fingerprint": fp}), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["run_daily_core.py", "--skip-oos", "--skip-email", "--no-cache"])
    assert mod.main() == 0
    assert calls.count("fit") == 1
    manifest = json.loads(next(results.glob("daily_run_*.json")).read_text(encoding="utf-8"))
    assert manifest["stages"]["train"]["reused"] is False
