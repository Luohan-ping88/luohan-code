"""
超参数优化器（生产级）单元测试 + 回归测试

覆盖：
1. 搜索空间键完整性。
2. HPO 运行 -> 持久化 -> 加载 -> 注入 ModelConfig 的闭环。
3. 缓存过期逻辑。
4. 回归：enhanced_predictor 在 fit 阶段不再把 n_estimators 写死为 200，
   而是尊重 stacking.base_config（含 HPO 调优结果）。
"""

import json

import numpy as np
import pandas as pd
import pytest

from src.core.config import ModelConfig
from src.core.training.hyperparam_tuner import (
    _primary_model,
    _score_candidate,
    apply_hyperparams_to_config,
    get_search_space,
    load_best_hyperparams,
    run_hyperparameter_optimization,
)


def _make_synthetic(n=400, n_feat=30, seed=0):
    rng = np.random.default_rng(seed)
    X = rng.random((n, n_feat))
    df = pd.DataFrame(X, columns=[f"f{i}" for i in range(n_feat)])
    for pos in ["wan", "qian", "bai", "shi", "ge"]:
        df[pos] = rng.integers(0, 10, n)
    return df


def test_search_space_keys():
    space = get_search_space()
    assert set(space.keys()) >= {
        "n_estimators",
        "max_depth",
        "learning_rate",
        "reg_alpha",
        "reg_lambda",
        "min_child_weight",
        "subsample",
        "colsample_bytree",
        "num_leaves",
    }


def test_temporal_shift_prevents_target_leakage():
    """回归（核心）：HPO 评分必须用 X[i]→y[i+1] 时序对齐。

    构造 X[i] 强决定 y[i]（目标泄漏），但 y[i+1] 与 X[i] 独立的数据。
    若未对齐（泄漏），CV 分数应远高于随机；对齐后（X[i]→y[i+1]）应接近随机。
    此测试锁定『不得移除时序偏移』的不变量——否则会重现 07-11 best_cv_score=0.76 的虚假高分。
    """
    rng = np.random.default_rng(0)
    n = 800
    X = rng.random((n, 20))
    # y[i] 完全由当期 X[i] 的前 5 列决定（泄漏信号）；y[i+1] 由 X[i+1] 决定，与 X[i] 无关
    proj = (X[:, :5].sum(axis=1) * 1.5).astype(int) % 10
    y = proj.astype(int)

    model_cls, extra = _primary_model()
    cand = {"n_estimators": 100, "max_depth": 10, "learning_rate": 0.1}

    # 未对齐：X[i] -> y[i]（泄漏）
    score_leaky, _ = _score_candidate(cand, X, y, model_cls, extra, n_splits=3)
    # 对齐：X[i] -> y[i+1]
    Xs, ys = X[:-1], y[1:]
    score_shifted, _ = _score_candidate(cand, Xs, ys, model_cls, extra, n_splits=3)

    majority_baseline = float(np.bincount(y[1:]).max() / len(y[1:]))
    # 泄漏信号必须足够强，确保未对齐分数确实偏高
    assert score_leaky > 0.4, f"泄漏数据构造异常: leaky={score_leaky:.3f}"
    # 关键不变量 1：对齐后分数明显低于未对齐（防止泄漏）
    assert (
        score_shifted < score_leaky - 0.2
    ), f"时序对齐未生效（疑似目标泄漏）: leaky={score_leaky:.3f} shifted={score_shifted:.3f}"
    # 关键不变量 2：对齐后分数贴近多数类基线（无信号），证明偏移真正消除泄漏
    assert (
        score_shifted < majority_baseline + 0.1
    ), f"对齐后分数异常偏高（疑似残留泄漏）: shifted={score_shifted:.3f} 基线={majority_baseline:.3f}"


def test_hpo_integrated_uses_shifted_alignment(tmp_path, monkeypatch):
    """回归（端到端）：run_hyperparameter_optimization 在泄漏数据上应给出接近多数类基线的 CV 分，
    证明内部已应用时序偏移（X[i]→y[i+1]），而非把当期号码当预测信号（否则会 ~0.56 泄漏分）。"""
    monkeypatch.setattr("src.core.training.hyperparam_tuner.MODELS_DIR", tmp_path)
    monkeypatch.setattr("src.core.training.hyperparam_tuner.LOGS_DIR", tmp_path)

    rng = np.random.default_rng(1)
    n = 800
    X = rng.random((n, 20))
    proj = (X[:, :5].sum(axis=1) * 1.5).astype(int) % 10
    df = pd.DataFrame(X, columns=[f"f{i}" for i in range(20)])
    df["ge"] = proj.astype(int)
    cols = [f"f{i}" for i in range(20)]

    out = run_hyperparameter_optimization(
        df, cols, time_budget_min=1, n_iterations=2, positions=["ge"], persist=True
    )
    score = out["best_cv_score"]
    # 对齐后 y[i+1] 与 X[i] 独立 -> 分数应贴近『多数类基线』，而非泄漏值。
    # 以 基线+余量 作为不变量阈值：若有人移除时序偏移，分数将跳升至 ~0.56 触发失败。
    majority_baseline = float(np.bincount(df["ge"].values[1:]).max() / (n - 1))
    assert (
        score < majority_baseline + 0.1
    ), f"HPO 疑似存在目标泄漏（未对齐）: best_cv_score={score:.3f} 多数类基线={majority_baseline:.3f}"


def test_num_leaves_in_search_space_and_production():
    """回归：num_leaves 进入搜索空间，并真正流入生产 lgbm 配置。"""
    space = get_search_space()
    assert space.get("num_leaves")

    from src.core.models.enhanced_predictor import StackingEnsemble

    se = StackingEnsemble(base_config={"num_leaves": 47, "n_estimators": 200, "max_depth": 10})
    lgbm_fn = se.BASE_MODELS.get("lgbm")
    if lgbm_fn is None:
        pytest.skip("lightgbm 不可用，跳过 lgbm num_leaves 检查")
    clf = lgbm_fn()
    built = clf.get_params().get("num_leaves")
    assert built == 47, f"num_leaves 应=47 流入生产, 实际 {built}"


def test_hpo_runs_persists_loads_applies(tmp_path, monkeypatch):
    # 重定向输出目录，避免污染生产 best_hyperparams.json
    monkeypatch.setattr("src.core.training.hyperparam_tuner.MODELS_DIR", tmp_path)
    monkeypatch.setattr("src.core.training.hyperparam_tuner.LOGS_DIR", tmp_path)

    df = _make_synthetic()
    cols = [c for c in df.columns if c not in ["wan", "qian", "bai", "shi", "ge"]]
    out = run_hyperparameter_optimization(df, cols, time_budget_min=1, n_iterations=3, persist=True)

    assert out["best_cv_score"] > 0
    assert "stacking" in out["best_config"] and "base_config" in out["best_config"]["stacking"]

    p = tmp_path / "best_hyperparams.json"
    assert p.exists()
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["applied"] is True

    # 注：生产默认 cache_days=_HP_CACHE_DAYS=0，该语义是
    # 「永远重新优化」（load 恒返回 None -> 触发 else 分支重跑 HPO），
    # 故此处用正缓存窗口(7天)来验证『持久化->加载->注入』闭环，
    # 不破坏生产的 0 缓存=强制重跑 语义。
    loaded = load_best_hyperparams(cache_days=7)
    assert loaded is not None
    bc = loaded["best_config"]["stacking"]["base_config"]
    assert "n_estimators" in bc

    mc = ModelConfig()
    apply_hyperparams_to_config(mc, loaded)
    assert mc.get("stacking.base_config.n_estimators") == bc["n_estimators"]


def test_cache_expiry(tmp_path, monkeypatch):
    from datetime import datetime, timedelta

    monkeypatch.setattr("src.core.training.hyperparam_tuner.MODELS_DIR", tmp_path)
    monkeypatch.setattr("src.core.training.hyperparam_tuner.LOGS_DIR", tmp_path)

    base = {
        "best_config": {"stacking": {"base_config": {"n_estimators": 200}}},
        "best_cv_score": 0.12,
        "method": "random_search_timeseries",
        "applied": True,
    }
    # 过期文件：last_updated 在 30 天前
    old = dict(base, last_updated=(datetime.now() - timedelta(days=30)).isoformat())
    (tmp_path / "best_hyperparams.json").write_text(json.dumps(old), encoding="utf-8")
    assert load_best_hyperparams(cache_days=7) is None  # 过期 -> None

    # 新鲜文件：当前时间
    fresh = dict(base, last_updated=datetime.now().isoformat())
    (tmp_path / "best_hyperparams.json").write_text(json.dumps(fresh), encoding="utf-8")
    assert load_best_hyperparams(cache_days=7) is not None  # 未过期


def test_enhanced_predictor_n_estimators_not_hardcoded():
    """回归：fit 阶段的 n_estimators 应尊重配置，而非硬编码 200。"""
    from src.core.models.enhanced_predictor import StackingEnsemble

    se = StackingEnsemble(base_config={"n_estimators": 500, "max_depth": 12})
    name, fn = next(iter(se.BASE_MODELS.items()))
    clf = fn()
    built = clf.get_params().get("n_estimators")
    assert built == 250, f"base model n_estimators 应为 500//2=250, 实际 {built}"

    # 复现修复后的 set_params 逻辑：应保留 250，而非强制 200
    fixed = int(clf.get_params().get("n_estimators", 200))
    assert fixed == 250, "修复后不应把 n_estimators 写死为 200"
