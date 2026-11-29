# -*- coding: utf-8 -*-
"""【2026-09-27 T04】健康度量回归：ECE fail-closed / 尺度铁律 / Bonferroni / 过拟合比。"""
import numpy as np
import pytest

from src.core.self_learn_health.metrics import (
    ece_drift_ok,
    ece_score,
    overfit_ratio,
    uniformity_scan,
)


def test_ece_insufficient_fails_closed():
    st = ece_score([0.8] * 10, [1] * 10)  # 10 < 60
    assert st["status"] == "INFO_INSUFFICIENT" and st["ece"] is None  # 断言非 0.0
    st2 = ece_score([], [])
    assert st2["status"] == "INFO_INSUFFICIENT"


def test_ece_perfect_and_skew():
    # 完美校准：conf=0.8 恒定、命中 80% → ECE≈0
    n = 1000
    rng = np.random.default_rng(7)
    conf = [0.8] * n
    hits = [1 if rng.random() < 0.8 else 0 for _ in range(n)]
    st = ece_score(conf, hits)
    assert st["status"] == "OK" and st["ece"] < 0.02
    # 极端偏斜：conf=0.9 恒定、命中 10% → ECE 大
    st2 = ece_score([0.9] * 100, [1] * 10 + [0] * 90)
    assert st2["status"] == "OK" and st2["ece"] > 0.5


def test_ece_drift():
    assert ece_drift_ok(None, 0.03)["status"] == "INFO_INSUFFICIENT"
    ok = ece_drift_ok(0.031, 0.030)
    assert ok["status"] == "OK" and ok["drift"] is False
    bad = ece_drift_ok(0.06, 0.03)
    assert bad["drift"] is True and bad["delta"] == 0.03


def test_uniformity_short_window_forbidden_to_declare():
    """尺度铁律：320 期数据上 r500/r1000 尺度 → INFO_INSUFFICIENT 禁报漂移。"""
    rng = np.random.default_rng(1)
    digits = rng.integers(0, 10, 320).tolist()
    st = uniformity_scan(digits)
    assert st["status"] == "OK"
    assert st["scales"]["500"]["status"] == "INFO_INSUFFICIENT" and st["scales"]["500"]["drift"] is None
    assert st["scales"]["1000"]["status"] == "INFO_INSUFFICIENT"
    # 有效小尺度（50/100/200/260 内）也必须 OK 才允许 drift 字段
    for w in ("50", "100", "200"):
        assert st["scales"][w]["status"] == "OK"


def test_uniformity_extreme_bias_declares():
    """极端偏斜（全 0）在有效尺度应报漂移（Bonferroni 校正后的 α/K 下仍触发）。"""
    digits = [0] * 600
    st = uniformity_scan(digits)
    assert st["drift_any"] is True
    assert all(st["scales"][w]["drift"] is True for w in ("50", "100", "200", "500"))


def test_uniformity_random_mostly_clean():
    """纯随机 20 次触发应 ≈α 族率（Bonferroni 后 20 次≈1 次内）；不放大多尺度族系假阳。"""
    rng = np.random.default_rng(3)
    hits = 0
    for _ in range(20):
        digits = rng.integers(0, 10, 600).tolist()
        if uniformity_scan(digits)["drift_any"]:
            hits += 1
    assert hits <= 3  # 族率 α=0.05/K → 20 次期望 ~1，容 3 防随机抖动


def test_overfit_ratio():
    assert overfit_ratio(None, 0.8)["status"] == "INFO_INSUFFICIENT"
    assert overfit_ratio(0.8, 0.0)["status"] == "INFO_INSUFFICIENT"
    st = overfit_ratio(0.82, 0.80)
    assert st["status"] == "OK" and st["ratio"] == 1.025
