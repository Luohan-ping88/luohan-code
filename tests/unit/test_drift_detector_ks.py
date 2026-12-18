# -*- coding: utf-8 -*-
"""DriftDetector KS 通道回归锁（2026-12-18）。

背景缺陷：`DriftDetector.detect` 的 KS 分支把当前样本与**自身**做 ks_2samp
（`rq = col`，还残留 `if False` 死分支），KS 恒为 0.0 —— 漂移报告的 KS 通道
永久 no-op；同时 `drift_detection.ks_threshold` 配置键从未被消费。

修复后锁定：
  1. 同分布 KS 处于分箱还原分辨率噪声带内、不报警；
  2. 位移/缩放漂移 KS 显著增大并逐特征报警（有区分力，非恒真）；
  3. 报告消费 ks_threshold 并给出分辨率修正后的判定阈值；
  4. 退化基线不崩（返回 0）。
"""

import numpy as np
import pytest

import src.core.adaptive.drift_detector as dd
from src.core.adaptive.drift_detector import DriftDetector

NAMES = [f"f{i}" for i in range(3)]


@pytest.fixture(autouse=True)
def _isolate_drift_paths(tmp_path, monkeypatch):
    """O-8 零生产写入：基线/历史落盘路径重定向到 tmp（默认 update=True 会写 models/）。"""
    monkeypatch.setattr(dd, "_BASELINE_PATH", tmp_path / "drift_baseline.json")
    monkeypatch.setattr(dd, "_HISTORY_PATH", tmp_path / "drift_history.json")


def _detector(seed: int = 1, n: int = 3000) -> tuple[DriftDetector, np.ndarray]:
    rng = np.random.default_rng(seed)
    ref = rng.normal(0, 1, (n, 3))
    det = DriftDetector()
    det.reference = None
    det.fit_reference(ref, NAMES, update=True)
    return det, ref


def test_same_distribution_not_flagged():
    """同分布：KS 不得越过分辨率修正阈值（阴性对照）。"""
    det, _ = _detector()
    rng = np.random.default_rng(99)
    rep = det.detect(rng.normal(0, 1, (3000, 3)), NAMES)
    assert rep["max_ks"] < det.ks_flag_threshold
    assert rep["ks_flagged_count"] == 0


def test_shift_is_detected():
    """位移 +2σ：KS 必须显著非零（修复前恒 0.0）。"""
    det, _ = _detector()
    rng = np.random.default_rng(7)
    rep = det.detect(rng.normal(2.0, 1.0, (3000, 3)), NAMES)
    assert rep["max_ks"] > 0.3
    assert rep["ks_flagged_count"] == 3


def test_scale_change_is_detected():
    """尺度漂移（×3）：PSI 均值项不敏感，KS 通道必须报警。"""
    det, _ = _detector()
    rng = np.random.default_rng(11)
    rep = det.detect(rng.normal(0.0, 3.0, (3000, 3)), NAMES)
    assert rep["max_ks"] > 0.15
    assert rep["ks_flagged_count"] == 3


def test_report_consumes_ks_threshold():
    """ks_threshold 之前是死配置键；现在必须出现在报告里并派生判定阈值。"""
    det, _ = _detector()
    assert det.ks_threshold == pytest.approx(0.05)
    assert det.ks_flag_threshold == pytest.approx(0.05 + 1.0 / (2 * det.n_bins))
    rng = np.random.default_rng(5)
    rep = det.detect(rng.normal(0, 1, (2000, 3)), NAMES)
    assert rep["ks_threshold"] == pytest.approx(det.ks_threshold)
    assert rep["ks_flag_threshold"] == pytest.approx(round(det.ks_flag_threshold, 5))
    assert "ks_flagged_count" in rep and "max_ks" in rep
    for f in rep["features"]:
        assert "ks" in f and "ks_flagged" in f


def test_degenerate_reference_is_safe():
    """退化基线（无 features / 样本过少 / 尺寸不匹配）不得抛异常。"""
    det = DriftDetector()
    det.reference = {"n_samples": 0, "features": {}, "label": None}
    rep = det.detect(np.zeros((50, 2)), ["a", "b"])
    assert rep["max_ks"] == 0.0
    assert rep["ks_flagged_count"] == 0

    edges = np.array([0.0, 1.0, 2.0])
    hist = np.array([10.0, 10.0])
    assert det._ks_vs_reference(np.array([0.5]), edges, hist) == 0.0
    assert det._ks_vs_reference(np.array([0.1, 0.2]), edges, np.array([10.0])) == 0.0
    # 常量参考列（edges 全等）不得被判成 1.0 假漂移
    assert det._ks_vs_reference(np.array([0.0, 0.0, 0.0]), np.zeros(11), np.full(10, 5.0)) == 0.0


def test_constant_feature_not_flagged():
    """真实数据里大量常量/哑变量列：同值输入不得触发 KS 报警。"""
    det = DriftDetector()
    det.reference = None
    det.fit_reference(np.zeros((500, 2)), ["const_a", "const_b"])
    rep = det.detect(np.zeros((500, 2)), ["const_a", "const_b"])
    assert rep["max_ks"] == 0.0
    assert rep["ks_flagged_count"] == 0
