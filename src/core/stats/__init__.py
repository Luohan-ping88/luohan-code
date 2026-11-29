"""PL5 统一统计原语（审计 M1）。

目标：为新增/重构代码提供唯一实现；历史模块可按“替换前后同输入逐位一致”的
等价性测试逐步迁移，**不做一次性全仓替换**（避免静默改变阈值语义）。

当前提供：
  - bh_qvalues: Benjamini-Hochberg q 值（与 detection/framework 原实现逐位一致）
  - permutation_pvalue: 置换零分布单侧 p 值
  - chi2_uniform_p: 均匀分布卡方 p 值
  - cusum: 双侧 CUSUM 统计量
  - sprt_llr: 简单假设 SPRT 对数似然比
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np


def bh_qvalues(pvals: Sequence[float]) -> list[float]:
    """Benjamini-Hochberg q 值。

    与 `src/core/detection/framework.py` 原实现保持逐位一致：
    降序累积 min，再按原顺序返回。
    """
    m = len(pvals)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: pvals[i])
    q = [1.0] * m
    prev = 1.0
    for rank in range(m, 0, -1):
        idx = order[rank - 1]
        prev = min(prev, float(pvals[idx]) * m / rank)
        q[idx] = prev
    return q


def permutation_pvalue(
    observed: float,
    null_samples: Iterable[float],
    alternative: str = "greater",
) -> float:
    """置换检验 p 值（加一平滑，避免 0）。"""
    null = np.asarray([float(x) for x in null_samples], dtype=float)
    null = null[np.isfinite(null)]
    if null.size == 0:
        return 1.0
    obs = float(observed)
    if alternative == "greater":
        hits = int(np.sum(null >= obs))
    elif alternative == "less":
        hits = int(np.sum(null <= obs))
    else:
        hits = int(np.sum(np.abs(null) >= abs(obs)))
    return float((hits + 1) / (null.size + 1))


def chi2_uniform_p(counts: Sequence[float], expected: float | None = None, df: int | None = None) -> float:
    """单样本卡方（默认期望=均匀）的 p 值。"""
    from scipy.stats import chi2 as _chi2

    arr = np.asarray([float(x) for x in counts], dtype=float)
    if arr.size == 0:
        return 1.0
    exp = float(expected) if expected is not None else float(arr.sum() / arr.size)
    if exp <= 0:
        return 1.0
    stat = float(np.sum((arr - exp) ** 2 / exp))
    return float(_chi2.sf(max(stat, 0.0), df if df is not None else max(arr.size - 1, 1)))


def cusum(
    values: Sequence[float],
    target: float | None = None,
    drift: float = 0.5,
) -> tuple[float, float]:
    """双侧 CUSUM：返回 (正向累计, 负向累计) 的最终值。"""
    arr = np.asarray([float(x) for x in values], dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return 0.0, 0.0
    mu = float(np.mean(arr)) if target is None else float(target)
    s_hi = 0.0
    s_lo = 0.0
    for x in arr:
        s_hi = max(0.0, s_hi + (x - mu) - drift)
        s_lo = min(0.0, s_lo + (x - mu) + drift)
    return float(s_hi), float(s_lo)


def sprt_llr(
    values: Sequence[float],
    mu0: float,
    mu1: float,
    sigma: float = 1.0,
) -> float:
    """简单假设 H0: mu0 vs H1: mu1 的对数似然比。"""
    arr = np.asarray([float(x) for x in values], dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0 or sigma <= 0:
        return 0.0
    return float(np.sum((arr - mu0) ** 2 - (arr - mu1) ** 2) / (2 * sigma * sigma))


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(float(x) / math.sqrt(2.0)))
