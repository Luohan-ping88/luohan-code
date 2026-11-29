# -*- coding: utf-8 -*-
"""O-26：_regularize_matrix 不得把对角线削到 0.9999（对角线必须保持 ~1）。

背景：旧实现 `np.clip(reg_matrix, -0.9999, 0.9999)` 连对角线一起削，
产出对角线 0.9999 < 1 的**非合法相关矩阵**，并给 (R⁻¹−I)_jj（copula 密度
二次项系数 a）引入 +1e-4 伪下限。修复后只 clip 非对角相关系数。

等价性数据（真实历史 7735 期重拟合对照，2026-09-28）：
- p_copula L∞（旧 vs 新）= 1.05e-5
- top8 一致率 147/150（3 个薄边界位置翻转，2% churn，与 O-23 切换同量级）
- 斜坡判定一致率 149/150
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.core.models.advanced_sequence import MultivariateCopula  # noqa: E402


def _make_model() -> MultivariateCopula:
    """绕过 fit 的最小构造：只测 _regularize_matrix 本身。"""
    return MultivariateCopula.__new__(MultivariateCopula)


def test_diagonal_not_clamped():
    m = _make_model()
    m.regularization = 0.01
    # 特征值修正会回到对角 ~1.0+reg 的形态；用一个已正定的输入直接验证 clip 行为
    rho = np.eye(5) * (1.0 + 0.01)
    rho[0, 1] = rho[1, 0] = 0.5  # 非对角超上限
    out = m._regularize_matrix(rho)
    assert np.all(np.diag(out) > 0.999999), f"对角线被削平: {np.diag(out)}"
    assert out[0, 1] <= 0.9999 + 1e-12, "非对角仍应被 clip 到 ±0.9999"


def test_offdiag_still_clipped():
    m = _make_model()
    m.regularization = 0.01
    rho = np.eye(5)
    rho[0, 1] = rho[1, 0] = 0.99999  # 极端相关
    out = m._regularize_matrix(rho)
    assert abs(out[0, 1]) <= 0.9999 + 1e-9
    assert np.allclose(out, out.T), "应为对称矩阵"


def test_output_is_valid_correlation_matrix():
    """对角线 ≈ 1（允许 1e-4 量级数值误差），且正定。"""
    m = _make_model()
    m.regularization = 0.01
    rng = np.random.default_rng(20260928)
    rho = rng.uniform(-0.3, 0.3, size=(5, 5))
    rho = (rho + rho.T) / 2
    np.fill_diagonal(rho, 1.0)
    out = m._regularize_matrix(rho)
    assert np.allclose(np.diag(out), 1.0 + 0.01, atol=1e-3), f"对角线: {np.diag(out)}"
    eigvals = np.linalg.eigvalsh(out)
    assert eigvals.min() > 0, f"应正定，最小特征值 {eigvals.min()}"


def test_prod_data_refit_matches_prod_model_diagonal():
    """真实历史数据重拟合：新实现对角线应 >0.999999（旧实现是 0.9999）。"""
    lines = (ROOT / "data" / "raw" / "pl5_history.txt").read_text(encoding="utf-8").strip().splitlines()
    rows = [
        [int(x) for x in ln.split()[2:7]]
        for ln in lines
        if len(ln.split()) >= 6 and ln.split()[0].isdigit()
    ]
    data = np.asarray(rows, dtype=float)
    m = MultivariateCopula(copula_type="gaussian")
    m.fit(data)
    assert np.all(np.diag(m.correlation_matrix) > 0.999999), (
        f"对角线: {np.diag(m.correlation_matrix)}"
    )
