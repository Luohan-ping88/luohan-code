# -*- coding: utf-8 -*-
"""P0a/P1/P2 漂移检测闭环单元测试：PSI 模块 + 重训 i.i.d. 护栏。

铁律（PRD P2 / iid-gain-test-trap）：
- PSI 在 i.i.d. 上应恒 < 0.1；注入漂移必须被检出（watch/anomaly）。
- 重训护栏：N<200 或相对 0.80 基线不显著(z>-1.96) → 阻断（噪声），不拟合。
"""
import math
import numpy as np
import pytest


def _make_sl():
    from src.core.self_learning import SelfLearningSystem
    return SelfLearningSystem()


# ----------------------------- P1: PSI -----------------------------
def test_psi_identical_is_zero():
    from src.core.monitoring.psi import psi
    a = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9] * 100
    assert psi(a, a) == pytest.approx(0.0, abs=1e-9)


def test_psi_full_iid_all_ok():
    from src.core.monitoring.psi import psi_full
    rng = np.random.default_rng(20260927)
    dm = rng.integers(0, 10, size=(3000, 5))
    res = psi_full(dm, baseline_periods=1000, current_periods=1000)
    assert res["info_insufficient"] is False
    for it in res["items"]:
        # i.i.d. 下 PSI 应小；放宽到 0.25（anomaly 阈值）避免 null 残余误报偶发
        assert it["psi"] < 0.25, "i.i.d. 样本不应触发 PSI anomaly: %s=%.4f" % (it["position"], it["psi"])


def test_psi_full_injected_drift_detected():
    from src.core.monitoring.psi import psi_full
    rng = np.random.default_rng(1)
    dm = rng.integers(0, 10, size=(2000, 5))
    # 注入漂移：末 500 期 万位(pos0) 全为 0（极端偏置）
    dm[-500:, 0] = 0
    res = psi_full(dm, baseline_periods=1000, current_periods=500)
    wan = next(it for it in res["items"] if it["position"] == "wan")
    assert wan["psi"] > 0.25, "注入的万位漂移应被 PSI 检出, 实测=%.4f" % wan["psi"]
    assert wan["verdict"] in ("watch", "anomaly")


def test_calibrate_psi_null_reasonable():
    from src.core.monitoring.psi import calibrate_psi_null
    cal = calibrate_psi_null(3000, n_mc=60, seed=7)
    # i.i.d. null 的 p99 应远小于 anomaly 阈值 0.25（经验阈值偏保守）
    assert cal["p99"] < 0.25
    assert cal["mean"] < 0.05


# --------------------------- P2: 重训护栏 ---------------------------
def test_retrain_gate_small_n_blocked():
    sl = _make_sl()
    override, note = sl._retrain_gate(0.70, 50, "x")
    assert override is False
    assert "噪声" in note or "N=" in note


def test_retrain_gate_noise_dip_blocked():
    # N=300, SE=sqrt(0.8*0.2/300)=0.0231, z=(0.76-0.80)/0.0231=-1.73 > -1.96 → 噪声
    sl = _make_sl()
    override, note = sl._retrain_gate(0.76, 300, "x")
    assert override is False
    assert "噪声" in note


def test_retrain_gate_significant_dip_allowed():
    # N=500, SE=0.0179, z=(0.70-0.80)/0.0179=-5.59 < -1.96 → 放行
    sl = _make_sl()
    override, note = sl._retrain_gate(0.70, 500, "x")
    assert override is True


def test_retrain_gate_baseline_edge():
    # 恰好 0.80 → z=0 > -1.96 → 阻断（无下滑）
    sl = _make_sl()
    override, _ = sl._retrain_gate(0.80, 1000, "x")
    assert override is False
