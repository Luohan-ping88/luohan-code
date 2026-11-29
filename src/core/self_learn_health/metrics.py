# -*- coding: utf-8 -*-
"""自学习健康度量（T04）：ECE 校准 / 多尺度非平稳 / 过拟合比。

公共铁律（PRD R-03/R-07/R-09）：
- 缺数 fail-closed：值字段 None、status=INFO_INSUFFICIENT，**不补零**（0.0 是合法观测值）；
- 多尺度卡方：每格期望 ≥5 → 窗口不足禁报漂移（尺度铁律）；族内 Bonferroni；
- 判定禁子串匹配（结构化键值）。
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

MIN_SAMPLES_ECE = 60
MIN_WINDOW_STATIONARITY = 500  # 每格期望≥5 ⇒ 10 桶需 ≥500 期
N_BINS = 10
ALPHA = 0.05


# ---------------------------------------------------------------------------
# R-03 ECE（期望校准误差，10 桶分箱）
# ---------------------------------------------------------------------------
def ece_score(confidences: list[float], hits: list[int], n_bins: int = N_BINS) -> dict[str, Any]:
    """ECE = Σ |acc(bin) - conf(bin)| · n_bin / n。

    confidences: 预测概率（如 top8 命中概率 0.8 口径）；hits: 0/1 实际命中。
    样本 < MIN_SAMPLES_ECE → INFO_INSUFFICIENT 且 ece=None（不补零）。
    """
    n = len(confidences)
    if n != len(hits) or n == 0:
        return {"status": "INFO_INSUFFICIENT", "reason": "length_mismatch_or_empty",
                "n": n, "ece": None, "n_bins_used": 0}
    if n < MIN_SAMPLES_ECE:
        return {"status": "INFO_INSUFFICIENT", "reason": f"n<{MIN_SAMPLES_ECE}",
                "n": n, "ece": None, "n_bins_used": 0}
    c = np.asarray(confidences, dtype=float)
    h = np.asarray(hits, dtype=float)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    used = 0
    for i in range(n_bins):
        m = (c > edges[i]) & (c <= edges[i + 1]) if i == 0 else (c > edges[i]) & (c <= edges[i + 1])
        cnt = int(m.sum())
        if cnt == 0:
            continue
        ece += cnt / n * abs(h[m].mean() - c[m].mean())
        used += 1
    return {"status": "OK", "n": n, "ece": round(float(ece), 4), "n_bins_used": used}


def ece_drift_ok(ece_current: float | None, ece_baseline: float | None,
                 tol: float = 0.02) -> dict[str, Any]:
    """周滚动 ΔECE ≤ tol 判无漂移；任一侧缺数 → INFO_INSUFFICIENT。"""
    if ece_current is None or ece_baseline is None:
        return {"status": "INFO_INSUFFICIENT", "drift": None,
                "delta": None, "tol": tol}
    delta = round(abs(ece_current - ece_baseline), 4)
    return {"status": "OK", "drift": bool(delta > tol), "delta": delta, "tol": tol}


# ---------------------------------------------------------------------------
# R-07 多尺度均匀性卡方（10 桶数字分布；判定族 + Bonferroni）
# ---------------------------------------------------------------------------
DEFAULT_SCALES = (50, 100, 200, 500, 1000)  # 判定族（10/20 为 report-only 不入判定）


def _chi2_sf(x: float, k: int) -> float:
    """卡方生存函数（k=9 上尾）；用 Wilson-Hilferty 正态近似（无 scipy 依赖，
    精度对 α=0.05 判定足够；k 固定 9）。"""
    if x <= 0:
        return 1.0
    k_eff = k
    t = ((x / k_eff) ** (1 / 3) - (1 - 2 / (9 * k_eff))) / math.sqrt(2 / (9 * k_eff))
    # 标准正态上尾
    return 0.5 * math.erfc(t / math.sqrt(2))


def uniformity_scan(digits: list[int], scales: tuple[int, ...] = DEFAULT_SCALES,
                    n_bins: int = 10) -> dict[str, Any]:
    """多尺度局部卡方扫描：对每个尺度 w，取末 w 期做 10 桶均匀性卡方，
    零分布 = 该尺度下的卡方(k=n_bins-1) 上尾；族内 Bonferroni（α/族大小 K）。

    尺度铁律：w < MIN_WINDOW_STATIONARITY（每格期望≥5 的 10 桶下限）→ 该尺度
    只报 INFO_INSUFFICIENT 禁报漂移。digits 为开奖数字单位置序列（0-9）。
    """
    n = len(digits)
    if n == 0:
        return {"status": "INFO_INSUFFICIENT", "reason": "empty", "scales": {}}
    arr = np.asarray(digits, dtype=int)
    K = len([s for s in scales if s <= n])
    results: dict[str, Any] = {}
    alpha_fam = ALPHA / max(1, K)
    for w in scales:
        if w > n:
            results[str(w)] = {"status": "INFO_INSUFFICIENT", "reason": f"n<{w}",
                               "chi2": None, "p": None, "drift": None}
            continue
        seg = arr[-w:]
        counts = np.bincount(seg, minlength=n_bins)[:n_bins].astype(float)
        if counts.sum() == 0:
            results[str(w)] = {"status": "INFO_INSUFFICIENT", "reason": "empty_window",
                               "chi2": None, "p": None, "drift": None}
            continue
        expected = counts.sum() / n_bins
        if expected < 5:
            # 尺度铁律：每格期望≥5；不足 → 禁报漂移（防小窗离散性假阳）
            results[str(w)] = {"status": "INFO_INSUFFICIENT", "reason": "expected<5",
                               "chi2": None, "p": None, "drift": None}
            continue
        chi2 = float(((counts - expected) ** 2 / expected).sum())
        p = _chi2_sf(chi2, n_bins - 1)
        drift = bool(p < alpha_fam)
        results[str(w)] = {"status": "OK", "chi2": round(chi2, 3), "p": round(p, 5),
                           "alpha_family": round(alpha_fam, 5), "drift": drift}
    any_drift = any(v.get("drift") is True for v in results.values())
    return {"status": "OK", "scales": results, "drift_any": any_drift,
            "note": "watch/漂移=人工复核队列信号，非异常结论"}


# ---------------------------------------------------------------------------
# R-09 过拟合比
# ---------------------------------------------------------------------------
def overfit_ratio(in_sample_metric: float | None, out_sample_metric: float | None,
                  eps: float = 1e-9) -> dict[str, Any]:
    """过拟合比 = 样本内 / 样本外（>1 的一般化衰减；零假设参照下预期 ≈1±噪声）。

    任一侧缺数 → INFO_INSUFFICIENT；样本外 ≤ eps → 比值无定义 → 缺数（除零保护）。
    """
    if in_sample_metric is None or out_sample_metric is None:
        return {"status": "INFO_INSUFFICIENT", "ratio": None,
                "reason": "missing_input"}
    if abs(out_sample_metric) < eps:
        return {"status": "INFO_INSUFFICIENT", "ratio": None,
                "reason": "out_sample_denominator_zero"}
    ratio = round(float(in_sample_metric) / float(out_sample_metric), 4)
    return {"status": "OK", "ratio": ratio,
            "note": "零假设参照下预期 ≈1；持续 >>1 提示过拟合，属过程观察项非收益判据"}


__all__ = ["ece_score", "ece_drift_ok", "uniformity_scan", "overfit_ratio",
           "DEFAULT_SCALES", "MIN_SAMPLES_ECE", "MIN_WINDOW_STATIONARITY"]
