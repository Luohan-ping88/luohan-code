"""概率校准与收缩（纯函数，不含 IO / 不改变生产行为）。

提供两类最常用的后处理：

1. **温度缩放**：``p' ∝ p ** (1/T)``。``T>1`` 平滑、``T<1`` 锐化。
   由于输入是概率而非 logits，这里把 ``log(p)`` 当作 logits 使用。
2. **均匀收缩**：``p' = (1 - lam) * p + lam / 10``。``lam=1`` 即完全均匀，
   用于「无信号时不要假装有信号」。

设计约束
--------
* 只依赖 numpy/scipy，不 import 项目内部模块。
* 输入概率行和允许 ``1e-3`` 容差；内部会重新归一化，避免浮点误差放大。
* 空输入返回空结果/``nan``，不抛异常。
"""

from __future__ import annotations

from typing import Any, Iterable

import numpy as np
from scipy.optimize import minimize_scalar

N_CLASSES = 10
PROB_SUM_TOL = 1e-3
DEFAULT_TEMPERATURE_BOUNDS = (0.05, 20.0)


def _prepare(probs: Any, y: Any | None = None) -> tuple[np.ndarray, np.ndarray | None]:
    """校验并归一化概率矩阵；可选校验实际值。"""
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
    P = P / row_sums[..., None]

    if y is None:
        return P, None
    Y = np.asarray(y)
    if Y.shape != P.shape[:-1]:
        raise ValueError(f"y 形状 {Y.shape} 与 probs 前导维 {P.shape[:-1]} 不一致")
    if Y.size:
        if Y.min() < 0 or Y.max() >= N_CLASSES:
            raise ValueError(f"y 取值必须在 [0,{N_CLASSES - 1}]")
    return P, Y.astype(np.int64, copy=False)


def _nll(probs: np.ndarray, y: np.ndarray) -> float:
    """平均负对数似然（行已归一化）。"""
    flat_p = probs.reshape(-1, N_CLASSES)
    flat_y = y.reshape(-1)
    if flat_y.size == 0:
        return float("nan")
    p_true = flat_p[np.arange(flat_y.size), flat_y]
    with np.errstate(divide="ignore"):
        return float(-np.mean(np.log(np.clip(p_true, 1e-15, None))))


def apply_temperature(probs: Any, temperature: float) -> np.ndarray:
    """对概率施加温度缩放。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        temperature: 温度 ``T>0``；``T>1`` 平滑，``T<1`` 锐化。

    Returns:
        与输入同形状的归一化概率。
    """
    T = float(temperature)
    if not np.isfinite(T) or T <= 0:
        raise ValueError(f"temperature 必须为有限正数，实际={temperature}")
    P, _ = _prepare(probs)
    logits = np.log(np.clip(P, 1e-15, None)) / T
    logits = logits - logits.max(axis=-1, keepdims=True)
    out = np.exp(logits)
    return out / out.sum(axis=-1, keepdims=True)


def fit_temperature(
    probs: Any,
    y: Any,
    bounds: tuple[float, float] = DEFAULT_TEMPERATURE_BOUNDS,
) -> dict[str, Any]:
    """在给定数据上拟合单一温度（最小化 NLL）。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。
        bounds: 温度搜索区间。

    Returns:
        含 ``temperature`` / ``nll`` / ``n_observations`` / ``success`` 的字典。
    """
    P, Y = _prepare(probs, y)
    if Y is None or Y.size == 0:
        return {
            "temperature": 1.0,
            "nll": float("nan"),
            "n_observations": 0,
            "success": False,
        }
    lo, hi = float(bounds[0]), float(bounds[1])
    if not (0 < lo < hi):
        raise ValueError(f"bounds 非法: {bounds}")

    def objective(t: float) -> float:
        return _nll(apply_temperature(P, t), Y)

    result = minimize_scalar(
        objective,
        bounds=(lo, hi),
        method="bounded",
        options={"xatol": 1e-5},
    )
    temperature = float(result.x) if result.success else 1.0
    return {
        "temperature": temperature,
        "nll": float(objective(temperature)),
        "n_observations": int(Y.size),
        "success": bool(result.success),
    }


def fit_temperature_per_position(
    probs: Any,
    y: Any,
    bounds: tuple[float, float] = DEFAULT_TEMPERATURE_BOUNDS,
) -> list[dict[str, Any]]:
    """按位置维度分别拟合温度。

    Args:
        probs: 概率矩阵，形状 ``(n, n_positions, 10)``。
        y: 实际值，形状 ``(n, n_positions)``。
        bounds: 温度搜索区间。

    Returns:
        长度 ``n_positions`` 的列表，每项同 :func:`fit_temperature`。
    """
    P, Y = _prepare(probs, y)
    if P.ndim != 3 or Y is None:
        raise ValueError("按位置拟合要求 probs 形状 (n, n_positions, 10) 且提供 y")
    return [fit_temperature(P[:, i, :], Y[:, i], bounds=bounds) for i in range(P.shape[1])]


def apply_temperature_per_position(probs: Any, temperatures: Iterable[float]) -> np.ndarray:
    """按位置施加温度。"""
    P, _ = _prepare(probs)
    if P.ndim != 3:
        raise ValueError("按位置施加温度要求 probs 形状 (n, n_positions, 10)")
    temps = [float(t) for t in temperatures]
    if len(temps) != P.shape[1]:
        raise ValueError(f"temperatures 长度 {len(temps)} != 位置数 {P.shape[1]}")
    return np.stack(
        [apply_temperature(P[:, i, :], temps[i]) for i in range(P.shape[1])],
        axis=1,
    )


def shrink_to_uniform(probs: Any, lam: float) -> np.ndarray:
    """向均匀分布收缩：``p' = (1-lam)*p + lam/10``。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        lam: 收缩强度，``0`` 保持原分布，``1`` 完全均匀；超出 [0,1] 会被裁剪。

    Returns:
        与输入同形状的归一化概率。
    """
    if not np.isfinite(lam):
        raise ValueError(f"lam 必须为有限值，实际={lam}")
    lam = float(np.clip(lam, 0.0, 1.0))
    P, _ = _prepare(probs)
    out = (1.0 - lam) * P + lam / N_CLASSES
    return out / out.sum(axis=-1, keepdims=True)


def fit_shrinkage(
    probs: Any,
    y: Any,
    grid: Iterable[float] | None = None,
) -> dict[str, Any]:
    """在网格上选择最优均匀收缩强度（最小化 NLL）。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。
        grid: 收缩强度网格；``None`` 时使用 ``0.00..1.00``（步长 0.01）。

    Returns:
        含 ``lam`` / ``nll`` / ``n_observations`` 的字典。
    """
    P, Y = _prepare(probs, y)
    if Y is None or Y.size == 0:
        return {"lam": 0.0, "nll": float("nan"), "n_observations": 0}
    values = np.round(np.arange(0.0, 1.001, 0.01), 4) if grid is None else np.asarray(
        list(grid), dtype=np.float64
    )
    if values.size == 0 or not np.all(np.isfinite(values)):
        raise ValueError("grid 非法")
    if np.any((values < 0) | (values > 1)):
        raise ValueError("grid 必须在 [0,1]")

    nlls = np.array([_nll(shrink_to_uniform(P, float(v)), Y) for v in values])
    idx = int(np.argmin(nlls))
    return {
        "lam": float(values[idx]),
        "nll": float(nlls[idx]),
        "n_observations": int(Y.size),
    }


def fit_shrinkage_per_position(
    probs: Any,
    y: Any,
    grid: Iterable[float] | None = None,
) -> list[dict[str, Any]]:
    """按位置分别拟合均匀收缩强度。"""
    P, Y = _prepare(probs, y)
    if P.ndim != 3 or Y is None:
        raise ValueError("按位置拟合要求 probs 形状 (n, n_positions, 10) 且提供 y")
    return [fit_shrinkage(P[:, i, :], Y[:, i], grid=grid) for i in range(P.shape[1])]


def apply_shrinkage_per_position(probs: Any, lams: Iterable[float]) -> np.ndarray:
    """按位置施加均匀收缩。"""
    P, _ = _prepare(probs)
    if P.ndim != 3:
        raise ValueError("按位置收缩要求 probs 形状 (n, n_positions, 10)")
    values = [float(x) for x in lams]
    if len(values) != P.shape[1]:
        raise ValueError(f"lams 长度 {len(values)} != 位置数 {P.shape[1]}")
    return np.stack(
        [shrink_to_uniform(P[:, i, :], values[i]) for i in range(P.shape[1])],
        axis=1,
    )


def _prepare_reference(reference: Any) -> np.ndarray:
    """参考分布允许 1D（单个 10 维分布），统一成至少 2D 再校验。"""
    R = np.asarray(reference, dtype=np.float64)
    if R.ndim == 1:
        R = R.reshape(1, N_CLASSES)
    return _prepare(R)[0]


def _reference_for_position(Q: np.ndarray, index: int, n_positions: int) -> np.ndarray:
    """从参考分布中取出第 ``index`` 个位置的参考。

    - ``Q`` 为 3D ``(n, n_positions, 10)``：取 ``Q[:, index, :]``；
    - ``Q`` 为 2D ``(n_positions, 10)``：取 ``Q[index]``（单分布）；
    - 其它（如 ``(1,10)`` 或 ``(n,10)``）：原样返回，由广播处理。
    """
    if Q.ndim == 3:
        return Q[:, index, :]
    if Q.ndim == 2 and Q.shape[0] == n_positions:
        return Q[index]
    return Q


def shrink_to_reference(probs: Any, reference: Any, lam: float) -> np.ndarray:
    """向任意参考分布收缩：``p' = (1-lam)*p + lam*q``。

    参考分布可以是 ``(10,)``、``(n_positions,10)`` 或与 ``probs`` 同形状；
    会按最后一维归一化并广播。
    """
    if not np.isfinite(lam):
        raise ValueError(f"lam 必须为有限值，实际={lam}")
    lam = float(np.clip(lam, 0.0, 1.0))
    P, _ = _prepare(probs)
    Q = _prepare_reference(reference)
    try:
        Q = np.broadcast_to(Q, P.shape)
    except ValueError as exc:
        raise ValueError(f"reference 形状 {Q.shape} 无法广播到 probs {P.shape}") from exc
    out = (1.0 - lam) * P + lam * Q
    return out / out.sum(axis=-1, keepdims=True)


def fit_reference_shrinkage(
    probs: Any,
    reference: Any,
    y: Any,
    grid: Iterable[float] | None = None,
) -> dict[str, Any]:
    """在网格上选择向参考分布收缩的最优强度（最小化 NLL）。"""
    P, Y = _prepare(probs, y)
    Q = _prepare_reference(reference)
    if Y is None or Y.size == 0:
        return {"lam": 0.0, "nll": float("nan"), "n_observations": 0}
    values = np.round(np.arange(0.0, 1.001, 0.01), 4) if grid is None else np.asarray(
        list(grid), dtype=np.float64
    )
    if values.size == 0 or not np.all(np.isfinite(values)):
        raise ValueError("grid 非法")
    if np.any((values < 0) | (values > 1)):
        raise ValueError("grid 必须在 [0,1]")
    nlls = np.array([_nll(shrink_to_reference(P, Q, float(v)), Y) for v in values])
    idx = int(np.argmin(nlls))
    return {
        "lam": float(values[idx]),
        "nll": float(nlls[idx]),
        "n_observations": int(Y.size),
    }


def fit_reference_shrinkage_per_position(
    probs: Any,
    reference: Any,
    y: Any,
    grid: Iterable[float] | None = None,
) -> list[dict[str, Any]]:
    """按位置分别拟合向参考分布收缩的强度。"""
    P, Y = _prepare(probs, y)
    Q = _prepare_reference(reference)
    if P.ndim != 3 or Y is None:
        raise ValueError("按位置拟合要求 probs 形状 (n, n_positions, 10) 且提供 y")
    if Q.ndim == 3 and Q.shape[1] != P.shape[1]:
        raise ValueError(f"reference 位置数 {Q.shape[1]} != probs {P.shape[1]}")
    return [
        fit_reference_shrinkage(
            P[:, i, :],
            _reference_for_position(Q, i, P.shape[1]),
            Y[:, i],
            grid=grid,
        )
        for i in range(P.shape[1])
    ]


def apply_reference_shrinkage_per_position(
    probs: Any,
    reference: Any,
    lams: Iterable[float],
) -> np.ndarray:
    """按位置向参考分布收缩。"""
    P, _ = _prepare(probs)
    Q = _prepare_reference(reference)
    if P.ndim != 3:
        raise ValueError("按位置收缩要求 probs 形状 (n, n_positions, 10)")
    values = [float(x) for x in lams]
    if len(values) != P.shape[1]:
        raise ValueError(f"lams 长度 {len(values)} != 位置数 {P.shape[1]}")
    return np.stack(
        [
            shrink_to_reference(
                P[:, i, :],
                _reference_for_position(Q, i, P.shape[1]),
                values[i],
            )
            for i in range(P.shape[1])
        ],
        axis=1,
    )
