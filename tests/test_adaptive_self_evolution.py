"""
单元测试：V11.0 自适应学习与持续进化子系统

仅用合成数据 + 轻量组件，验证各模块 API 正确、故障隔离、闭环逻辑健全。
重型模型(EnhancedPL5Predictor)端到端验证在 scripts/smoke_self_evolution.py。
"""

import logging

import numpy as np
import pytest

import src.core.adaptive.drift_detector as _dd
from src.core.adaptive import (
    AdaptiveLRController,
    DriftDetector,
    DriftLevel,
    LRScheduleType,
    ModelInterpreter,
    SelfEvolutionEngine,
    StrategyAdaptor,
    StrategyContext,
)


@pytest.fixture(autouse=True)
def _isolate_drift_paths(tmp_path, monkeypatch):
    """O-8 零生产写入（2026-12-18）：DriftDetector.fit_reference 默认 update=True
    会把合成基线写进 models/drift_baseline.json、把合成历史追加进 drift_history.json。
    实测 23:27 的测试运行污染了日循环将消费的漂移基线（features 变成 f0..f2），
    故在此把落盘路径重定向到 tmp。"""
    monkeypatch.setattr(_dd, "_BASELINE_PATH", tmp_path / "drift_baseline.json")
    monkeypatch.setattr(_dd, "_HISTORY_PATH", tmp_path / "drift_history.json")


# ───────────────────────── AdaptiveLRController ─────────────────────────
def test_lr_make_lr_list_shapes_and_bounds():
    c = AdaptiveLRController()
    for st in LRScheduleType:
        lst = c.make_lr_list(50, base_lr=0.1, schedule_type=st)
        assert len(lst) == 50
        assert all(v >= c.min_lr - 1e-9 for v in lst)
        assert lst[0] > 0


def test_lr_warmup_cosine_starts_low_ends_low():
    c = AdaptiveLRController()
    lst = c.make_lr_list(100, base_lr=0.2, schedule_type=LRScheduleType.WARMUP_COSINE)
    # 预热段首值应低于峰值
    assert lst[0] < 0.2
    # 末尾接近 min_lr
    assert lst[-1] <= lst[len(lst) // 2]


def test_lr_attach_to_clf_real_booster():
    """在真实 LightGBM/XGBoost 上注入自适应 LR 并成功训练（验证回调 API 正确）。"""
    rng = np.random.default_rng(0)
    X = rng.random((200, 8))
    y = rng.integers(0, 10, 200)
    attached = False
    try:
        import lightgbm as lgb

        clf = lgb.LGBMClassifier(n_estimators=30, random_state=0, verbose=-1)
        c = AdaptiveLRController()
        kw = c.attach_to_clf(clf, 30)
        assert isinstance(kw, dict)
        if kw:
            clf.fit(X, y, **kw)
            assert hasattr(clf, "feature_importances_")
            attached = True
    except ImportError:
        logging.getLogger(__name__).warning('[silent-except] tests/test_adaptive_self_evolution.py:L59 in test_lr_attach_to_clf_real_booster: ImportError 异常被静默吞掉，已留痕', exc_info=True)
    try:
        import xgboost as xgb

        clf = xgb.XGBClassifier(n_estimators=30, random_state=0, verbosity=0)
        c = AdaptiveLRController()
        kw = c.attach_to_clf(clf, 30)
        assert isinstance(kw, dict)
        if kw:
            clf.fit(X, y, **kw)
            assert hasattr(clf, "feature_importances_")
            attached = True
    except ImportError:
        logging.getLogger(__name__).warning('[silent-except] tests/test_adaptive_self_evolution.py:L72 in test_lr_attach_to_clf_real_booster: ImportError 异常被静默吞掉，已留痕', exc_info=True)
    # 至少一种 booster 应成功注入；若环境两者皆无，测试视为通过（无可用 booster）
    if not attached:
        pytest.skip("环境无 lightgbm/xgboost，跳过真实注入测试")


def test_lr_closed_loop_recommendation():
    # 确定性主路径：关闭探索
    c = AdaptiveLRController()
    c.exploration_rate = 0.0
    c.record_training_feedback("c1", oof_val_score=0.30, overfit=False, base_lr=0.1)
    c.record_training_feedback("c2", oof_val_score=0.28, overfit=True, base_lr=0.1)
    rec = c.recommend_next()
    assert "base_lr" in rec and "schedule_type" in rec
    assert rec["schedule_type"] in [s.value for s in LRScheduleType]
    # 过拟合后应偏向更低 lr 或 warmup_cosine
    assert rec["base_lr"] <= 0.1 + 1e-9 or rec["schedule_type"] == "warmup_cosine"

    # 探索分支不崩溃且返回合法枚举值（seed 保证可复现）
    np.random.seed(0)
    c2 = AdaptiveLRController()
    c2.exploration_rate = 1.0
    c2.record_training_feedback("c1", oof_val_score=0.30, overfit=False, base_lr=0.1)
    rec2 = c2.recommend_next()
    assert rec2["schedule_type"] in [s.value for s in LRScheduleType]
    assert isinstance(rec2["base_lr"], float)


# ───────────────────────── DriftDetector ─────────────────────────
def test_drift_detect_stable_vs_shifted():
    rng = np.random.default_rng(1)
    ref = rng.normal(0, 1, (500, 6))
    det = DriftDetector()
    det.fit_reference(ref, [f"f{i}" for i in range(6)])
    rep_stable = det.detect(ref, [f"f{i}" for i in range(6)], cycle="stable")
    shifted = ref + rng.normal(2.0, 0.2, ref.shape)  # 明显偏移
    rep_shift = det.detect(shifted, [f"f{i}" for i in range(6)], cycle="shift")
    assert rep_stable["level"] == DriftLevel.STABLE.value
    assert rep_shift["drift_score"] >= rep_stable["drift_score"]
    rec = det.recommend_learning_mode(rep_shift)
    assert rec["mode"] in ("drift_adapted", "incremental", "normal")
    assert "adjustments" in rec


def test_drift_first_run_initializes_baseline():
    rng = np.random.default_rng(2)
    X = rng.random((300, 4))
    det = DriftDetector()
    det.reference = None
    rep = det.detect(X, [f"f{i}" for i in range(4)], cycle="first")
    assert rep.get("baseline_initialized") is True
    assert rep["level"] == DriftLevel.STABLE.value


# ───────────────────────── StrategyAdaptor ─────────────────────────
def test_strategy_update_select_blend():
    sa = StrategyAdaptor()
    sa.update_performance("rfe", 0.5, StrategyContext(drift_level="stable"))
    sa.update_performance("auto", 0.3, StrategyContext(drift_level="stable"))
    sel = sa.select(StrategyContext(drift_level="stable"))
    assert sel["strategy"] in sa.known_strategies
    assert abs(sum(sel["weights"].values()) - 1.0) < 1e-3
    # blend 输出形状一致且权重归一
    outs = {"rfe": np.array([0.1, 0.9]), "auto": np.array([0.8, 0.2])}
    blended = sa.blend(outs, StrategyContext(drift_level="stable"))
    assert blended is not None and blended.shape == (2,)
    assert abs(blended.sum() - 1.0) < 1e-6


def test_strategy_disabled_does_not_select_adaptive_strategy():
    sa = StrategyAdaptor()
    sa.enabled = False
    selected = sa.select(StrategyContext(drift_level="stable"))

    assert selected["strategy"] is None
    assert selected["disabled"] is True
    assert abs(sum(selected["weights"].values()) - 1.0) < 1e-3


# ───────────────────────── ModelInterpreter 静态方法 ─────────────────────────
def test_interpreter_group_and_meta_mapping():
    imp = ModelInterpreter(enable_permutation=False)
    assert imp._group_of("wan_odd_count") == "奇偶"
    assert imp._group_of("qian_sum_3") == "和值"
    assert imp._group_of("ge_lag_1") == "时序"
    assert imp._group_of("x_random") == "其他"
    meaning = imp._meta_feature_meaning(0, 2, ["rf", "lgbm"])
    assert "rf" in meaning and "号码 0" in meaning


def test_interpreter_psi_kl_helpers():
    from src.core.adaptive.drift_detector import DriftDetector

    a = np.array([10, 10, 5, 5, 0, 0], dtype=float)
    b = np.array([8, 8, 6, 6, 2, 0], dtype=float)
    psi = DriftDetector._psi(a, b)
    kl, js = DriftDetector._kl_js(a, b)
    assert psi >= 0 and kl >= 0 and js >= 0


# ───────────────────────── 集成：SelfEvolutionEngine 轻量运行 ─────────────────────────
def test_engine_run_without_model_is_safe():
    """无 predictor 时仅跑轻量模块且不抛异常。"""
    rng = np.random.default_rng(3)
    n = 400
    cols = [f"f{i}" for i in range(10)]
    import pandas as pd

    df = pd.DataFrame(rng.random((n, 10)), columns=cols)
    df["ge"] = rng.integers(0, 10, n)
    df["period"] = range(1000, 1000 + n)
    eng = SelfEvolutionEngine(enable_interpreter=False)
    rep = eng.run(None, df, cols, cycle="t1")
    assert rep["status"] in ("ok", "degraded")
    assert "drift" in rep and "strategy" in rep and "adaptive_lr" in rep
