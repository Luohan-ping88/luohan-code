"""排除集指标（exclusion metrics）——Top-K 任务的纯函数测量层。

背景
----
排列五每位交付 Top-8。在 10 选 8 的零假设下，任意 8 码集合的期望命中率为
``0.80``；真正需要学习的是「哪 2 个数字该被排除」。本模块只做测量，不做模型
选择、不做 IO、不 import 项目内部其它模块（仅 numpy + 标准库）。

指标口径
--------
* ``topk_hit``：实际数字是否落在 Top-K 集合内（1/0）。
* ``rank``：实际数字在降序概率中的 0-based 名次。
* ``excluded_mass``：被排除数字的概率质量 ``1 - sum(top-k probs)``。
  它是 Top-8 命中率的概率版本，比 0/1 命中更平滑，适合小样本比较。
* ``margin``：第 K 名与第 K+1 名的概率差。margin 越小，Top-K 边界越接近噪声。
* ``excluded_actual_prob``：实际数字被排除时它的概率（命中时为 0）。

所有函数都接受任意前导维（如 ``(n, 5, 10)``），最后一维必须是 10。
空输入返回空数组/``nan``，不抛异常。
"""

from __future__ import annotations

from typing import Any

import numpy as np

N_CLASSES = 10
DEFAULT_TOP_K = 8
PROB_SUM_TOL = 1e-3


def _prepare(probs: Any, y: Any) -> tuple[np.ndarray, np.ndarray]:
    """校验并规范化概率矩阵与实际值。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。

    Returns:
        ``(P, Y)``，其中 ``P`` 为 ``float64``，``Y`` 为 ``int64``。

    Raises:
        ValueError: 维度/形状/取值/行和非法。
    """
    P = np.asarray(probs, dtype=np.float64)
    if P.ndim < 2 or P.shape[-1] != N_CLASSES:
        raise ValueError(f"probs 最后一维必须为 {N_CLASSES}，实际形状={P.shape}")
    if not np.all(np.isfinite(P)):
        raise ValueError("probs 含非有限值")
    if np.any(P < 0):
        raise ValueError("probs 含负值")
    row_sums = P.sum(axis=-1)
    if np.any(np.abs(row_sums - 1.0) > PROB_SUM_TOL):
        raise ValueError(
            f"probs 行和偏离 1 超过 {PROB_SUM_TOL}: "
            f"min={float(row_sums.min()):.6f}, max={float(row_sums.max()):.6f}"
        )

    Y = np.asarray(y)
    if Y.shape != P.shape[:-1]:
        raise ValueError(f"y 形状 {Y.shape} 与 probs 前导维 {P.shape[:-1]} 不一致")
    if Y.size:
        if not np.issubdtype(Y.dtype, np.integer):
            if not np.all(np.equal(Y, np.floor(Y))):
                raise ValueError("y 必须为整数")
        Y = Y.astype(np.int64)
        if Y.min() < 0 or Y.max() >= N_CLASSES:
            raise ValueError(f"y 取值必须在 [0,{N_CLASSES - 1}]")
    else:
        Y = Y.astype(np.int64)
    return P, Y


def exclusion_metrics(
    probs: Any,
    y: Any,
    k: int = DEFAULT_TOP_K,
) -> dict[str, np.ndarray]:
    """逐观测计算排除集指标。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。
        k: Top-K 的 K，默认 8；要求 ``1 <= k < 10``。

    Returns:
        字典，所有值形状与 ``y`` 一致（``excluded_set`` 为 ``(..., 10-k)``）：

        - ``topk_hit``: ``int8``，1 表示命中。
        - ``rank``: 0-based 名次。
        - ``excluded_mass``: 被排除数字概率和。
        - ``margin``: 第 k 与第 k+1 名概率差。
        - ``actual_prob``: 实际数字概率。
        - ``excluded_actual_prob``: 实际数字被排除时的概率，否则 0。
        - ``topk``: Top-K 数字下标，形状 ``(..., k)``。
        - ``excluded_set``: 被排除数字下标，形状 ``(..., 10-k)``。
    """
    if not (1 <= int(k) < N_CLASSES):
        raise ValueError(f"k 必须在 [1,{N_CLASSES - 1}]，实际={k}")
    k = int(k)
    P, Y = _prepare(probs, y)

    order = np.argsort(-P, axis=-1, kind="stable")
    rank = np.argmax(order == Y[..., None], axis=-1)
    topk_mask = rank < k

    topk = order[..., :k]
    excluded_set = order[..., k:]
    topk_prob_sum = np.take_along_axis(P, topk, axis=-1).sum(axis=-1)
    excluded_mass = 1.0 - topk_prob_sum

    p_k = np.take_along_axis(P, order[..., k - 1 : k], axis=-1)[..., 0]
    p_k1 = np.take_along_axis(P, order[..., k : k + 1], axis=-1)[..., 0]
    margin = p_k - p_k1

    actual_prob = np.take_along_axis(P, Y[..., None], axis=-1)[..., 0]
    excluded_actual_prob = np.where(topk_mask, 0.0, actual_prob)

    return {
        "topk_hit": topk_mask.astype(np.int8),
        "rank": rank.astype(np.int16),
        "excluded_mass": excluded_mass.astype(np.float64),
        "margin": margin.astype(np.float64),
        "actual_prob": actual_prob.astype(np.float64),
        "excluded_actual_prob": excluded_actual_prob.astype(np.float64),
        "topk": topk.astype(np.int16),
        "excluded_set": excluded_set.astype(np.int16),
    }


def _mean(values: np.ndarray) -> float:
    """空数组返回 ``nan``，否则返回均值。"""
    return float(np.mean(values)) if values.size else float("nan")


def summarize_exclusion(
    probs: Any,
    y: Any,
    k: int = DEFAULT_TOP_K,
) -> dict[str, Any]:
    """把一组观测汇总成可直接落 JSON 的排除集指标字典。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。
        k: Top-K 的 K。

    Returns:
        含 ``n_observations`` / ``topk_hit_rate`` / ``mean_excluded_mass`` /
        ``median_excluded_mass`` / ``mean_margin`` / ``median_margin`` /
        ``mean_actual_rank`` / ``mean_actual_prob`` /
        ``mean_excluded_actual_prob`` / ``excluded_mass_when_hit`` /
        ``excluded_mass_when_miss`` 的字典。
    """
    m = exclusion_metrics(probs, y, k=k)
    hit = m["topk_hit"].reshape(-1).astype(bool)
    mass = m["excluded_mass"].reshape(-1)
    margin = m["margin"].reshape(-1)
    rank = m["rank"].reshape(-1)
    actual_prob = m["actual_prob"].reshape(-1)
    excluded_actual_prob = m["excluded_actual_prob"].reshape(-1)

    return {
        "n_observations": int(hit.size),
        "topk_hit_rate": _mean(hit.astype(np.float64)),
        "top1_rate": _mean((rank == 0).astype(np.float64)),
        "top3_rate": _mean((rank < 3).astype(np.float64)),
        "mean_excluded_mass": _mean(mass),
        "median_excluded_mass": float(np.median(mass)) if mass.size else float("nan"),
        "mean_margin": _mean(margin),
        "median_margin": float(np.median(margin)) if margin.size else float("nan"),
        "mean_actual_rank": _mean(rank.astype(np.float64)),
        "mean_actual_prob": _mean(actual_prob),
        "mean_excluded_actual_prob": _mean(excluded_actual_prob),
        "excluded_mass_when_hit": _mean(mass[hit]),
        "excluded_mass_when_miss": _mean(mass[~hit]),
    }


def summarize_by_position(
    probs: Any,
    y: Any,
    positions: list[str] | tuple[str, ...],
    k: int = DEFAULT_TOP_K,
) -> dict[str, dict[str, Any]]:
    """按位置维度汇总排除集指标。

    Args:
        probs: 概率矩阵，形状 ``(n, n_positions, 10)``。
        y: 实际值，形状 ``(n, n_positions)``。
        positions: 位置名列表，长度必须等于 ``n_positions``。
        k: Top-K 的 K。

    Returns:
        ``{position: summarize_exclusion(...)}``。
    """
    P, Y = _prepare(probs, y)
    if P.ndim != 3:
        raise ValueError(f"按位置汇总要求 probs 形状 (n, n_positions, 10)，实际={P.shape}")
    n_positions = P.shape[1]
    if len(positions) != n_positions:
        raise ValueError(f"positions 长度 {len(positions)} != probs 位置数 {n_positions}")
    return {
        str(name): summarize_exclusion(P[:, idx, :], Y[:, idx], k=k)
        for idx, name in enumerate(positions)
    }
