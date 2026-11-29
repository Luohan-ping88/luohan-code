# -*- coding: utf-8 -*-
"""PSI（群体稳定性指数）漂移检测（P1）。

对齐客户方案「先加 PSI 特征分布监控 + 逐特征定位」：逐位置比较「健康基线期」与
「近期滚动窗」的 10 桶数字分布占比，

    PSI = Σ_i (cur_i − base_i) · ln(cur_i / base_i)

阈值（业界经验值，已用合成 i.i.d. null 标定复核，见 calibrate_psi_null）：
  PSI < 0.1   稳定（正常）
  0.1 ≤ PSI < 0.25  中度漂移（watch，开始收集数据）
  PSI ≥ 0.25  严重漂移（anomaly，红色告警，触发数据质量复核）

在零假设参照校准的口径下，PSI 应恒 < 0.1；一旦 ≥ 0.25，**优先查数据管道完整性**
（缺口/重复/越界/脏数据），而非「概念漂移」——彩票无概念可漂（i.i.d. 增益陷阱）。

纯函数、零副作用、仅依赖 numpy；与 process_monitor 的卡方扫描数学等价（同分箱下
单调相关），但 PSI 提供「基线 vs 当前」的可读对比，更贴合客户报告的术语与定位诉求。
"""
from __future__ import annotations

from typing import Any, Dict, List, Sequence

import numpy as np

N_BINS = 10
EPS = 1e-6
PSI_WATCH = 0.1
PSI_ANOMALY = 0.25
POSITION_KEYS = ("wan", "qian", "bai", "shi", "ge")


def _bin_counts(seq: Sequence[int], n_bins: int = N_BINS) -> np.ndarray:
    arr = np.asarray(list(seq), dtype=int)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError("seq 应为非空一维数字序列")
    if int(arr.min()) < 0 or int(arr.max()) >= n_bins:
        raise ValueError("数字越界(须 0..%d)" % (n_bins - 1))
    return np.bincount(arr, minlength=n_bins).astype(float)


def psi(base_seq: Sequence[int], cur_seq: Sequence[int], n_bins: int = N_BINS) -> float:
    """两序列的 PSI（n_bins 桶分箱）。base=健康基线，cur=近期窗。"""
    base = _bin_counts(base_seq, n_bins)
    cur = _bin_counts(cur_seq, n_bins)
    bp = np.clip(base / base.sum(), EPS, None)
    cp = np.clip(cur / cur.sum(), EPS, None)
    return float(((cp - bp) * np.log(cp / bp)).sum())


def psi_full(digits_matrix: np.ndarray,
             baseline_periods: int = 5000,
             current_periods: int = 1000) -> Dict[str, Any]:
    """逐位置 PSI：基线=前 baseline_periods 期，当前=末 current_periods 期。

    样本不足（baseline+current > n）时退化为前半/后半切分并标注 info_insufficient。
    """
    dm = np.asarray(digits_matrix, dtype=int)
    if dm.ndim != 2 or dm.shape[1] != 5:
        raise ValueError("digits_matrix 应为 shape (n,5)")
    n = dm.shape[0]
    info_insufficient = False
    if baseline_periods + current_periods > n:
        half = n // 2
        baseline_periods, current_periods = half, n - half
        info_insufficient = True
    base_idx = slice(0, baseline_periods)
    cur_idx = slice(n - current_periods, n)
    items: List[Dict[str, Any]] = []
    any_flag = False
    for j, key in enumerate(POSITION_KEYS):
        p = psi(list(dm[base_idx, j]), list(dm[cur_idx, j]))
        if p >= PSI_ANOMALY:
            verdict = "anomaly"
        elif p >= PSI_WATCH:
            verdict = "watch"
        else:
            verdict = "ok"
        if verdict != "ok":
            any_flag = True
        items.append({
            "position": key, "psi": round(p, 4),
            "baseline_n": baseline_periods, "current_n": current_periods,
            "verdict": verdict,
        })
    return {
        "items": items,
        "psi_watch": PSI_WATCH,
        "psi_anomaly": PSI_ANOMALY,
        "any_flag": any_flag,
        "info_insufficient": info_insufficient,
        "note": "i.i.d. 长期均衡为基线校正基准：PSI<0.1 为常态；>=0.1 标记短期偏振定位点，>=0.25 优先查数据管道完整性。定位与时机供策略校正参考，非噪声拒绝。",
    }


def calibrate_psi_null(n: int, baseline_periods: int = 5000,
                       current_periods: int = 1000, n_mc: int = 300,
                       seed: int = 20260927) -> Dict[str, float]:
    """合成 i.i.d. 标定 PSI 的 null 分布（池化 5 位置），返回 p95/p99。

    用于反向校准经验阈值 0.1/0.25 在 PL5 样本量下的合理性：若 null p99 远小于 0.25，
    则经验阈值偏保守（漏报少、误报由 Bonferroni/观测族控制）；若 null 分散度大，
    则需下调阈值或加 MC 标定分位判定。
    """
    rng = np.random.default_rng(seed)
    pooled: List[float] = []
    for _ in range(n_mc):
        syn = rng.integers(0, N_BINS, size=(n, 5))
        base = syn[:baseline_periods]
        cur = syn[n - current_periods:]
        for j in range(5):
            pooled.append(psi(list(base[:, j]), list(cur[:, j])))
    arr = np.asarray(pooled, dtype=float)
    return {
        "p95": float(np.percentile(arr, 95)),
        "p99": float(np.percentile(arr, 99)),
        "mean": float(arr.mean()),
        "max": float(arr.max()),
        "n_mc": int(n_mc),
    }


__all__ = ["psi", "psi_full", "calibrate_psi_null",
           "PSI_WATCH", "PSI_ANOMALY", "POSITION_KEYS", "N_BINS"]
