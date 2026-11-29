"""A2-1 MC-Dropout 期级认知不确定性封装（2026-09-21）。

用 MC-Dropout 的期级认知不确定性（EPU）度量「这期模型是否在陌生分布上做预测」。
A2 与 A1 校准矩阵正交可叠加：A1 管「概率→命中」校正，A2 管「这期该不该信」。

设计要点（对照 Spec）：
- P2 防御式：任意位置采样失败 → 返回 None，绝不抛异常阻断主链。
- P4 确定性不被污染：采样开启 dropout 由 `forward_fn` 内部负责（mamba_predictor
  predict_with_uncertainty 已在 L490-499 显式置/恢复 `_training`）；本模块不再触碰
  模型内部状态，避免重复守卫冲突。
- R2 性能门：单位置全样本前向超 `MC_PERF_BUDGET_S`（默认 1.0s）则标记
  `perf_exceeded=True`，调用方据此降 n=100 并记录（不自动改主行为）。
- P7 禁止用 MC 频率替换 top_k：本模块只度量不确定性，输出与候选数字集合无关。
"""
from __future__ import annotations

import time
from typing import Any, Callable

import numpy as np

MC_N_SAMPLES: int = 200
MC_N_SAMPLES_FALLBACK: int = 100
# 单位置全样本前向预算（秒）；R2 性能门
MC_PERF_BUDGET_S: float = 1.0

_POSITIONS = ("wan", "qian", "bai", "shi", "ge")

# forward_fn 契约：forward_fn(pos: str) -> np.ndarray[10]（概率向量，dropout 已在内部开启）
ForwardFn = Callable[[str], Any]


def _safe_vec(v) -> np.ndarray | None:
    try:
        arr = np.asarray(v, dtype=float)
    except Exception:
        return None
    if arr.ndim != 1 or arr.shape[0] != 10:
        return None
    if not np.all(np.isfinite(arr)):
        return None
    s = float(np.sum(arr))
    if s <= 0:
        return None
    return arr


def mc_epistemic(
    forward_fn: ForwardFn,
    n_samples: int = MC_N_SAMPLES,
    rdgen: np.random.Generator | None = None,
    perf_budget_s: float = MC_PERF_BUDGET_S,
) -> dict[str, float] | None:
    """期级认知不确定性。

    对 5 个位置各采 `n_samples` 次前向（dropout 由 forward_fn 内部开启），逐位置:
        epistemic_pos = Σ_i Var_j(p^(j)_pos,i)
    期级:
        mc_epistemic   = mean over 5 pos of epistemic_pos
        mc_dispersion = max over 5 pos of epistemic_pos
        mc_mean8      = mean over 5 pos of (top-8 概率和，使用各位置采样均值)

    Returns: {"mc_mean8", "mc_epistemic", "mc_dispersion", "samples", "perf_exceeded"}
            或 None（任意位置采样失败 / 非有限）。
    """
    if not callable(forward_fn) or n_samples <= 0:
        return None
    rng = rdgen or np.random.default_rng()  # noqa: F841 — 待修：rng 未接入采样，MC 结果不可复现（勿直接删，删掉会掩盖缺陷）
    per_pos_samples: list[np.ndarray | None] = []
    perf_exceeded = False
    for pos in _POSITIONS:
        t0 = time.perf_counter()
        mats: list[np.ndarray] = []
        try:
            for _ in range(n_samples):
                v = _safe_vec(forward_fn(pos))
                if v is None:
                    return None
                mats.append(v)
        except Exception:
            return None
        dt = time.perf_counter() - t0
        if dt > perf_budget_s:
            perf_exceeded = True
        try:
            per_pos_samples.append(np.array(mats))  # (n_samples, 10)
        except Exception:
            return None
    if any(m is None for m in per_pos_samples) or len(per_pos_samples) != 5:
        return None
    try:
        epistemic_pos_list: list[float] = []
        mean8_list: list[float] = []
        for m in per_pos_samples:
            mean_pos = np.mean(m, axis=0)             # (10,)
            var_pos = np.var(m, axis=0)               # (10,)
            epistemic_pos = float(np.sum(var_pos))     # Σ_i Var_j(p^(j)_pos,i)
            epistemic_pos_list.append(epistemic_pos)
            order = np.sort(mean_pos)[::-1][:8]
            mean8_list.append(float(np.sum(order)))
        result = {
            "mc_mean8": float(np.mean(mean8_list)),
            "mc_epistemic": float(np.mean(epistemic_pos_list)),
            "mc_dispersion": float(np.max(epistemic_pos_list)),
            "samples": int(n_samples),
            "perf_exceeded": perf_exceeded,
        }
        return result
    except Exception:
        return None
