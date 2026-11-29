#!/usr/bin/env python
"""QA 独立验证公共件：合成数据、Wilson CI、KS 检验、worker。

只读：不写 logs/ 或 models/，不 import monitor.* / auto_scheduler_v8。
所有合成数据与种子均由本脚本自持（不复用工程师 validate_max_gate.py 的种子）。
"""

from __future__ import annotations

import math
import os
import sys
from typing import Any

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.core.adaptive import signal_gate as sg  # noqa: E402
from src.core.evaluation.walkforward_evaluator import POSITIONS  # noqa: E402

BASELINE = 0.8
ALPHA = 0.05
N_SIM = 2000
PROD_GRID = [0.55, 0.60, 0.65, 0.70, 0.75]

_SCORES: np.ndarray | None = None


def load_scores() -> np.ndarray:
    """真实历史信号分（生产分布）作为合成 score 池；缺失时退化为参数化分布。"""
    try:
        pairs = sg.build_historical_pairs()
        s = np.asarray([p[1] for p in pairs], dtype=float)
        s = s[np.isfinite(s)]
        if s.size >= 50:
            return s
    except Exception as exc:  # 边界统一捕获：验证不能因数据缺失崩溃
        print(f"[warn] 真实信号分不可用，退化为参数化分布: {exc!r}", file=sys.stderr)
    return np.clip(np.random.default_rng(1).beta(2.0, 12.0, size=4000), 0.005, 0.30)


def get_scores() -> np.ndarray:
    """进程内缓存 score 池（进程池 initializer 用）。"""
    global _SCORES
    if _SCORES is None:
        _SCORES = load_scores()
    return _SCORES


def init_worker() -> None:
    """进程池 initializer：预载 score 池。"""
    get_scores()


def make_pairs(
    scores: np.ndarray,
    n: int,
    rng: np.random.Generator,
    rates: dict[str, float] | None = None,
    positions: tuple[str, ...] = tuple(POSITIONS),
) -> list[tuple[int, float, dict[str, int]]]:
    """合成 pairs：hit ~ Bernoulli(rates[pos])，rates 缺省为 0.8；hit 与 score 完全独立。

    score 从真实分布有放回重采样（保持生产阈值子集结构）。

    Args:
        scores: score 池。
        n: 期数。
        rng: 随机发生器（每集独立）。
        rates: {位置: 真实命中率}；缺省全部 0.8（严格 H0）。
        positions: 数据集包含的位置。

    Returns:
        [(period, s, {pos: 0/1})]。
    """
    rates = rates or {}
    idx = rng.integers(0, scores.size, size=int(n))
    s = scores[idx]
    out = []
    for i in range(int(n)):
        row = {}
        for p in positions:
            row[p] = int(rng.random() < rates.get(p, BASELINE))
        out.append((2026000 + i, float(s[i]), row))
    return out


def eval_both(
    pairs: list[tuple[int, float, dict[str, int]]],
    seed: int,
    n_sim: int = N_SIM,
    grid: list[float] | None = None,
) -> dict[str, Any]:
    """同一数据集上跑 max 与 legacy 两个口径（生产函数，纯计算）。"""
    r_max = sg.evaluate_signal_gate(
        pairs,
        baseline=BASELINE,
        threshold_grid=PROD_GRID if grid is None else grid,
        alpha=ALPHA,
        n_perm=200,
        min_n=50,
        seed=seed,
        gate_mode=sg.GATE_MODE_MAX,
        n_sim=n_sim,
    )
    r_leg = sg.evaluate_signal_gate(
        pairs,
        baseline=BASELINE,
        threshold_grid=PROD_GRID if grid is None else grid,
        alpha=ALPHA,
        n_perm=200,
        min_n=50,
        seed=seed,
        gate_mode=sg.GATE_MODE_LEGACY,
        n_sim=n_sim,
    )
    return {
        "p_max": r_max["p_max"],
        "max_edge": bool(r_max["edge_detected"]),
        "legacy_edge": bool(r_leg["edge_detected"]),
        "n_cells": int(r_max["n_cells"]),
        "max_stat": r_max["max_stat"],
        "mde_pp": r_max["mde_pp"],
        "mde_basis_n": r_max["mde_basis_n"],
        "best_rate": (r_max["best_cell"] or {}).get("rate"),
        "best_n": (r_max["best_cell"] or {}).get("n"),
    }


def task_h0(args: tuple[int, int, float | None, int, int]) -> dict[str, Any]:
    """进程池任务：一个数据集。

    args = (dataset_seed, n_periods, shifted_rate_or_None, boot_seed, n_sim)
    ``shifted_rate`` 仅作用于第一个位置（``POSITIONS[0]`` = wan）。
    """
    ds_seed, n_periods, shifted_rate, boot_seed, n_sim = args
    rng = np.random.default_rng(ds_seed)
    rates = {} if shifted_rate is None else {POSITIONS[0]: float(shifted_rate)}
    pairs = make_pairs(get_scores(), n_periods, rng, rates=rates)
    return eval_both(pairs, boot_seed, n_sim=n_sim)


def task_h0_rates(args: tuple[int, int, tuple, int, int]) -> dict[str, Any]:
    """进程池任务：任意逐位置真实命中率。

    args = (dataset_seed, n_periods, ((pos, rate), ...), boot_seed, n_sim)
    """
    ds_seed, n_periods, rates_t, boot_seed, n_sim = args
    rng = np.random.default_rng(ds_seed)
    pairs = make_pairs(get_scores(), n_periods, rng, rates=dict(rates_t))
    return eval_both(pairs, boot_seed, n_sim=n_sim)


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Wilson 二项比例 95% CI。"""
    if n <= 0:
        return (0.0, 1.0)
    p = k / float(n)
    d = 1.0 + z * z / n
    c = (p + z * z / (2.0 * n)) / d
    h = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def ks_uniform(ps: list[float]) -> dict[str, float | None]:
    """KS 检验 p 值是否服从 U(0,1)（H0 下有效 p 应均匀）。"""
    x = np.sort(np.asarray(ps, dtype=float))
    n = x.size
    if n == 0:
        return {"D": float("nan"), "p_value": None, "n": 0}
    i = np.arange(1, n + 1, dtype=float)
    d = float(np.max(np.maximum(i / n - x, x - (i - 1.0) / n)))
    pv: float | None = None
    try:
        from scipy import stats  # type: ignore

        pv = float(stats.kstest(x, "uniform").pvalue)
    except Exception as exc:  # 边界统一捕获：KS 不可用不能影响主结论
        print(f"[warn] scipy KS 不可用: {exc!r}", file=sys.stderr)
    return {"D": d, "p_value": pv, "n": int(n)}
