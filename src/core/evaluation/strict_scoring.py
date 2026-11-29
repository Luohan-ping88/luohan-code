"""严格评分（strict scoring）纯函数库 —— PL5 自学习闭环的纯测量层。

本模块只把「概率分布 + 实际开奖值」映射为可复现的标量/向量指标，
**不含任何模型逻辑、不含任何 IO 副作用、不 import 项目内部其它模块**（零生产依赖，
仅依赖 numpy 与标准库）。全部落盘行为集中在 CLI 入口 :func:`main`。

设计约定
--------
* 概率矩阵 ``probs`` 形状为 ``(..., 10)``：最后一维是号码 ``0..9`` 的概率；
  ``y`` 形状为 ``probs.shape[:-1]``，取值 ``0..9``。
* 行和容差 :data:`PROB_SUM_TOL` (``1e-3``)：生产 ``fused_probs`` 由多模型浮点加权
  累加而来，实测最大行和偏差约 ``2e-5``，故本模块**不做归一化**（归一化会改写
  评分口径、破坏历史可比性），仅在超出容差时抛 :class:`ValueError`。
* Brier 分解采用 Murphy 分解，个体为「每观测的 ``K`` 个二分类事件」，按预测
  概率等宽分箱统计后整体乘 ``K`` 还原成「多分类求和」口径。任意分箱下精确
  成立的是四分量恒等式::

      brier == reliability - resolution + uncertainty + residual

  其中 ``residual`` 是箱内项（分箱抹平的锐度项，箱内预测同质时为 0）。三分量恒等式
  ``brier == reliability - resolution + uncertainty`` 仅在箱内预测同质时成立
  （离散/量化预测，此时 ``residual == 0``）——这是 Murphy 分解的数学性质，
  不是实现取舍，详见 :func:`brier_decomposition` 的推导。

* 空输入（``n == 0``）一律不抛异常：返回空数组／``nan``／全零计数，便于上层
  在无样本周期上仍可安全调用。
* **期号去重**：生产 ``prediction_history.json`` 存在同期重复追加（实测 86 条
  记录仅覆盖 62 个期号，重复内容逐位相同）。若不去重，同一期预测被计为多个
  独立观测（伪重复），会系统性放大显著性：旧口径 86 条给出的秩卡方
  ``69.02 / p=2.4e-11`` 在 62 期去重后仅为 ``15.16 / p=0.087``——结论完全不同。
  故 :func:`score_history` 默认 ``dedup="first"``；``dedup="none"`` 仅作对照，
  报告会标注 ``inference_valid=False`` 与 ``PSEUDO_REPLICATION``。
* 期级差分（``period_delta``）＝「每期 5 个位置的平均 log score − ln10」的
  单样本 t 检验 + bootstrap 百分位置信区间（固定种子，可逐位复现）。
* **锐化偏置与收缩指数**：:func:`power_shrink` 用 ``p' ∝ p^alpha`` 做严格单调的
  压平/锐化（任意 ``alpha > 0`` 保持 top-k 排序，故不破坏产品展示的 top-8）；
  :func:`shrink_diagnostic` 给出 Jensen 锐化偏置 ``B``、实测超额 ``O``、条件增益
  ``G = B - O``（Jensen 保证 ``B >= 0``），以及网格最优收缩指数 ``alpha_star``；
  :func:`evaluate_fixed_alpha` / :func:`shrink_bootstrap_ci` 提供样本外评估与 CI。

典型用法
--------
>>> import numpy as np
>>> from src.core.evaluation.strict_scoring import log_score
>>> probs = np.full((3, 10), 0.1)
>>> float(np.mean(log_score(probs, np.array([0, 5, 9])))) == np.log(10.0)
True
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

__all__ = [
    "BOOTSTRAP_ITERATIONS",
    "BOOTSTRAP_SEED",
    "BrierDecomposition",
    "DEFAULT_DEDUP",
    "DEDUP_MODES",
    "LOG10_REFERENCE",
    "N_CLASSES",
    "OUT_DIR_ENV",
    "POSITIONS",
    "PROB_SUM_TOL",
    "brier_decomposition",
    "brier_score",
    "build_report",
    "SHRINK_BOOTSTRAP_ITERATIONS",
    "chi2_uniform_test",
    "chi2_upper_tail",
    "ece",
    "evaluate_fixed_alpha",
    "load_draws",
    "load_history",
    "log_score",
    "main",
    "pit_values",
    "power_shrink",
    "rank_histogram",
    "resolve_out_path",
    "rps",
    "score_history",
    "shrink_bootstrap_ci",
    "shrink_diagnostic",
    "student_t_two_sided_p",
    "summarize",
]

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

#: 号码类别数（排列五单号位为 0..9）。
N_CLASSES: int = 10

#: 位置顺序（贯穿全项目，禁止改动顺序）。
POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")

#: 概率行和容差；超出即视为调用方传错数据。
PROB_SUM_TOL: float = 1e-3

#: 输出目录覆盖用环境变量名（测试靠它做沙箱隔离）。
OUT_DIR_ENV: str = "PL5_SCORING_OUT_DIR"

#: 默认输出目录（相对仓库根）。
DEFAULT_OUT_DIR: str = "logs"

#: 默认历史与开奖数据路径（相对仓库根）。
DEFAULT_HISTORY: str = os.path.join("models", "prediction_history.json")
DEFAULT_DRAWS: str = os.path.join("data", "processed", "pl5_processed.csv")

#: 「排名靠前」判定阈值：rank <= N_CLASSES - 2（即 10 类下的 8）。
RANK_LE_THRESHOLD: int = N_CLASSES - 2

#: 均匀参考基准 ``ln 10``（十类均匀预测的期望 log score）。
LOG10_REFERENCE: float = math.log(10.0)

#: 期号去重模式：``first`` 取该期首条、``last`` 取末条、``none`` 全保留（伪重复）。
DEDUP_MODES: tuple[str, ...] = ("first", "last", "none")

#: 默认去重模式。生产 ``prediction_history.json`` 存在同期重复追加，
#: 默认必须去重，否则同一期预测被计为多个独立观测（伪重复，会放大显著性）。
DEFAULT_DEDUP: str = "first"

#: 期级差分的 bootstrap 参数（固定种子保证报告可复现）。
BOOTSTRAP_ITERATIONS: int = 4000
BOOTSTRAP_SEED: int = 20261028

#: 期级差分置信水平。
CI_LEVEL: float = 0.95

#: 收缩指数 bootstrap 的重抽样次数（与期级差分 bootstrap 分开，默认 1000）。
SHRINK_BOOTSTRAP_ITERATIONS: int = 1000

#: 判定「零方差/退化」的容差：浮点求均值会留下 ~1e-16 噪声，故按绝对阈值判定。
DEGENERATE_SD_TOL: float = 1e-12


class BrierDecomposition:
    """Murphy 分解结果。

    数学事实（决定了本类的字段设计）：**只要同一分箱内存在不同的预测概率，
    三分量恒等式就不封闭**，必须补一个箱内项 ``residual``，才与实际 Brier
    精确相等::

        brier == reliability - resolution + uncertainty + residual

    当预测取值在箱内完全一致（离散/量化预测，例如把概率网格化为 ``n_bins``
    个档位）时 ``residual == 0``，上式退化为教科书的 Murphy 三分量恒等式::

        brier == reliability - resolution + uncertainty

    Attributes:
        reliability: 可靠性项（越小越好；越接近 0 表示标定越好）。
        resolution: 分辨率项（越大越好，代表预测与基准的区分能力）。
        uncertainty: 基准不确定度（只取决于实际值的分布，与预测无关）。
        residual: 箱内项（分箱抹平的锐度项；箱内预测同质时为 ``0``）。
    """

    __slots__ = ("reliability", "resolution", "uncertainty", "residual")

    def __init__(
        self,
        reliability: float,
        resolution: float,
        uncertainty: float,
        residual: float = 0.0,
    ) -> None:
        """初始化分解结果。

        Args:
            reliability: 可靠性项。
            resolution: 分辨率项。
            uncertainty: 不确定度项。
            residual: 箱内项。
        """
        self.reliability = float(reliability)
        self.resolution = float(resolution)
        self.uncertainty = float(uncertainty)
        self.residual = float(residual)

    def binned_brier(self) -> float:
        """仅由三分量还原的 Brier（「标定曲线」口径）。

        Returns:
            ``reliability - resolution + uncertainty``。
        """
        return self.reliability - self.resolution + self.uncertainty

    def total_brier(self) -> float:
        """由全部分量还原的 Brier（与实际 ``brier_score`` 精确相等）。

        Returns:
            ``reliability - resolution + uncertainty + residual``。
        """
        return self.binned_brier() + self.residual

    def as_dict(self) -> dict[str, float]:
        """导出为可 JSON 序列化的字典。

        Returns:
            含四个分量的字典。
        """
        return {
            "reliability": self.reliability,
            "resolution": self.resolution,
            "uncertainty": self.uncertainty,
            "residual": self.residual,
        }

    def __repr__(self) -> str:
        """返回调试用字符串表示。"""
        return (
            "BrierDecomposition(reliability={r!r}, resolution={s!r}, "
            "uncertainty={u!r}, residual={w!r})".format(
                r=self.reliability,
                s=self.resolution,
                u=self.uncertainty,
                w=self.residual,
            )
        )


# ---------------------------------------------------------------------------
# 输入校验与内部工具
# ---------------------------------------------------------------------------


def _validate_probs(probs: Any, tol: float = PROB_SUM_TOL) -> np.ndarray:
    """校验概率矩阵（不涉及 ``y``），返回 ``float64`` 数组。

    Args:
        probs: 概率数组，形状 ``(..., K)``，``K >= 2``。
        tol: 行和容差。

    Returns:
        与输入同形状的 ``float64`` 数组。

    Raises:
        ValueError: 维度/类别数不足、含非有限值或负值、行和超差。
    """
    P = np.asarray(probs, dtype=np.float64)
    if P.ndim < 1:
        raise ValueError(f"probs 至少需要 1 维，实际 ndim={P.ndim}")
    k = int(P.shape[-1])
    if k < 2:
        raise ValueError(f"probs 最后一维（类别数）必须 >= 2，实际 {k}")
    if not np.all(np.isfinite(P)):
        raise ValueError("probs 含非有限值（nan/inf）")
    if np.any(P < 0.0):
        raise ValueError("probs 含负概率")
    if P.size:
        row_sums = P.sum(axis=-1)
        deviation = np.abs(row_sums - 1.0)
        worst = float(deviation.max())
        if worst > tol:
            raise ValueError(
                f"probs 行和偏离 1 超差: max|sum-1|={worst:.6g} > tol={tol:.6g}"
                f"（共 {int(np.count_nonzero(deviation > tol))} 行）"
            )
    return P


def _prepare(probs: Any, y: Any, tol: float = PROB_SUM_TOL) -> tuple[np.ndarray, np.ndarray]:
    """校验并规范化 ``probs`` / ``y``，返回 ``(P, Y)``（``P`` 保持原形状）。

    Args:
        probs: 概率数组，形状 ``(..., K)``，``K >= 2``。
        y: 实际类别索引，形状 ``probs.shape[:-1]``，取值 ``[0, K)``。
        tol: 行和容差。

    Returns:
        ``(P, Y)``：``P`` 为 ``float64`` 数组（形状同输入），``Y`` 为 ``int64`` 数组。

    Raises:
        ValueError: 形状不匹配、含非有限值/负值、行和超差、``y`` 越界等。
    """
    P = _validate_probs(probs, tol)
    k = int(P.shape[-1])

    Y_raw = np.asarray(y)
    if Y_raw.shape != P.shape[:-1]:
        raise ValueError(f"y 形状 {Y_raw.shape} 与 probs.shape[:-1] {P.shape[:-1]} 不匹配")

    if Y_raw.size:
        if Y_raw.dtype.kind == "f":
            if not np.all(np.isfinite(Y_raw)):
                raise ValueError("y 含非有限值")
            if np.any(Y_raw != np.floor(Y_raw)):
                raise ValueError("y 含非整数取值")
            Y = Y_raw.astype(np.int64)
        elif Y_raw.dtype.kind in ("i", "u", "b"):
            Y = Y_raw.astype(np.int64)
        else:
            raise ValueError(f"y 类型不受支持: {Y_raw.dtype}")
    else:
        Y = Y_raw.astype(np.int64)

    if Y.size:
        y_min = int(Y.min())
        y_max = int(Y.max())
        if y_min < 0 or y_max >= k:
            raise ValueError(f"y 越界: 取值区间 [{y_min}, {y_max}]，合法区间 [0, {k - 1}]")
    return P, Y


def _flatten(P: np.ndarray, Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """把任意前导维压平为 ``(n, k)`` / ``(n,)``。

    Args:
        P: 概率矩阵，形状 ``(..., K)``。
        Y: 实际值，形状 ``P.shape[:-1]``。

    Returns:
        ``(flat_p, flat_y)``：形状 ``(n, K)`` 与 ``(n,)``。
    """
    k = int(P.shape[-1])
    return P.reshape(-1, k), Y.reshape(-1)


def _onehot(flat_y: np.ndarray, k: int) -> np.ndarray:
    """生成 one-hot 矩阵。

    Args:
        flat_y: 一维类别索引数组。
        k: 类别数。

    Returns:
        形状 ``(len(flat_y), k)`` 的 ``float64`` 矩阵。
    """
    out = np.zeros((flat_y.size, k), dtype=np.float64)
    if flat_y.size:
        out[np.arange(flat_y.size), flat_y] = 1.0
    return out


def _empty_float() -> float:
    """返回 ``nan``（语义化别名，便于阅读）。"""
    return float("nan")


def _uniform_bin_index(values: np.ndarray, n_bins: int) -> np.ndarray:
    """把 ``[0, 1]`` 内的取值等宽分箱为 ``[0, n_bins)`` 的索引。

    Args:
        values: 取值范围 ``[0, 1]`` 的数组。
        n_bins: 分箱数（``>= 1``）。

    Returns:
        整数索引数组，形状同 ``values``。
    """
    if n_bins < 1:
        raise ValueError(f"n_bins 必须 >= 1，实际 {n_bins}")
    if values.size == 0:
        return np.zeros(values.shape, dtype=np.int64)
    idx = np.floor(values * n_bins).astype(np.int64)
    return np.clip(idx, 0, n_bins - 1)


# ---------------------------------------------------------------------------
# 1. 对数评分
# ---------------------------------------------------------------------------


def log_score(probs: Any, y: Any) -> np.ndarray:
    """每观测的负对数似然 ``-log p_true``（越小越好）。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。

    Returns:
        与 ``y`` 同形状的 ``float64`` 数组；``p_true == 0`` 时为 ``inf``。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    if flat_y.size == 0:
        return np.zeros(Y.shape, dtype=np.float64)
    p_true = flat_p[np.arange(flat_y.size), flat_y]
    with np.errstate(divide="ignore"):
        scores = -np.log(p_true)
    return np.asarray(scores, dtype=np.float64).reshape(Y.shape)


# ---------------------------------------------------------------------------
# 2. Brier 评分
# ---------------------------------------------------------------------------


def brier_score(probs: Any, y: Any) -> np.ndarray:
    """每观测的多分类 Brier 评分 ``sum_k (p_k - onehot_k)^2``（越小越好）。

    均匀分布基准值为 ``0.9``（``(10 - 1) / 10``）。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。

    Returns:
        与 ``y`` 同形状的 ``float64`` 数组。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    if flat_y.size == 0:
        return np.zeros(Y.shape, dtype=np.float64)
    oh = _onehot(flat_y, int(flat_p.shape[1]))
    scores = np.sum((flat_p - oh) ** 2, axis=1)
    return np.asarray(scores, dtype=np.float64).reshape(Y.shape)


# ---------------------------------------------------------------------------
# 3. Brier 三分量分解（Murphy）
# ---------------------------------------------------------------------------


def brier_decomposition(probs: Any, y: Any, n_bins: int = 10) -> BrierDecomposition:
    """Murphy 分解，精确满足 ``brier = reliability - resolution + uncertainty + residual``。

    分解以「每观测的 ``K`` 个二分类事件」为个体（``p_k`` 对 ``1{y == k}``），
    按预测概率等宽分箱，最后整体乘 ``K`` 还原成多分类求和口径。

    推导（``f̄_b`` 为箱内平均预测、``ō_b`` 为箱内实际频率、``ō`` 为全局基准率，
    ``a_i = p_i - f̄_b``、``e_i = o_i - ō_b``，两者在箱内求和均为 0）::

        (1/N)Σ(p-o)² = Σ_b (n_b/N)(f̄_b-ō_b)² - Σ_b (n_b/N)(ō_b-ō)² + ō(1-ō)
                       + Σ_b (n_b/N)[ (1/n_b)Σa_i² - 2(1/n_b)Σa_i·e_i ]

    末项即 ``residual``（箱内项）：箱内预测同质时 ``a_i ≡ 0`` ⇒ ``residual = 0``，
    得到教科书三分量恒等式；箱内存在不同预测值时它抵消「分箱抹平的锐度」，
    使四分量恒等式精确成立（理论上可为负）。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。
        n_bins: 预测概率分箱数（``>= 1``）。

    Returns:
        :class:`BrierDecomposition`；空输入时四个分量均为 ``0.0``。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    k = int(flat_p.shape[1])
    n_obs = int(flat_y.size)
    if n_obs == 0:
        return BrierDecomposition(0.0, 0.0, 0.0, 0.0)

    forecast = flat_p.reshape(-1)
    outcome = _onehot(flat_y, k).reshape(-1)
    n_events = int(forecast.size)
    bins = _uniform_bin_index(forecast, n_bins)

    base_rate = float(outcome.mean())
    reliability = 0.0
    resolution = 0.0
    residual = 0.0
    for b in range(int(n_bins)):
        mask = bins == b
        count = int(np.count_nonzero(mask))
        if count == 0:
            continue
        weight = count / n_events
        mean_forecast = float(forecast[mask].mean())
        mean_outcome = float(outcome[mask].mean())
        reliability += weight * (mean_forecast - mean_outcome) ** 2
        resolution += weight * (mean_outcome - base_rate) ** 2
        a = forecast[mask] - mean_forecast
        e = outcome[mask] - mean_outcome
        residual += weight * (float(np.mean(a * a)) - 2.0 * float(np.mean(a * e)))
    uncertainty = base_rate * (1.0 - base_rate)

    scale = float(k)
    return BrierDecomposition(
        reliability * scale,
        resolution * scale,
        uncertainty * scale,
        residual * scale,
    )


# ---------------------------------------------------------------------------
# 4. RPS（Ranked Probability Score）
# ---------------------------------------------------------------------------


def rps(probs: Any, y: Any) -> np.ndarray:
    """Ranked Probability Score（有序类别，按 0..9 累计分布，越小越好）。

    ``RPS = 1/(K-1) * sum_{k=0}^{K-2} (CDF_pred(k) - CDF_obs(k))^2``

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。

    Returns:
        与 ``y`` 同形状的 ``float64`` 数组。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    if flat_y.size == 0:
        return np.zeros(Y.shape, dtype=np.float64)
    k = int(flat_p.shape[1])
    cdf_pred = np.cumsum(flat_p, axis=1)
    cdf_obs = np.cumsum(_onehot(flat_y, k), axis=1)
    diff = cdf_pred[:, :-1] - cdf_obs[:, :-1]
    scores = np.sum(diff**2, axis=1) / float(k - 1)
    return np.asarray(scores, dtype=np.float64).reshape(Y.shape)


# ---------------------------------------------------------------------------
# 5. Rank histogram（名次直方图）
# ---------------------------------------------------------------------------


def rank_histogram(probs: Any, y: Any) -> np.ndarray:
    """真实号码在预测分布中的名次直方图。

    名次定义：按概率**降序**排名，``1`` 为最高概率；评分相同的号码取
    **平均名次**（如两名并列第一 → 各 1.5）。平均名次按「四舍五入（half-up）」
    落到整数桶，桶区间为 ``1..K``。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。

    Returns:
        长度 ``K`` 的 ``int64`` 计数数组（下标 ``0`` 对应名次 1）；均匀标定的
        预测应得到接近 ``n / K`` 的平坦直方图。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    k = int(flat_p.shape[1])
    histogram = np.zeros(k, dtype=np.int64)
    if flat_y.size == 0:
        return histogram

    p_true = flat_p[np.arange(flat_y.size), flat_y][:, None]
    greater = np.count_nonzero(flat_p > p_true, axis=1)
    equal = np.count_nonzero(flat_p == p_true, axis=1)
    average_rank = greater.astype(np.float64) + (equal.astype(np.float64) + 1.0) / 2.0
    bucket = np.floor(average_rank + 0.5).astype(np.int64) - 1
    bucket = np.clip(bucket, 0, k - 1)
    np.add.at(histogram, bucket, 1)
    return histogram


# ---------------------------------------------------------------------------
# 6. PIT（概率积分变换，离散用中值法）
# ---------------------------------------------------------------------------


def pit_values(probs: Any, y: Any) -> np.ndarray:
    """PIT 值，离散类别采用累计分布中值法：``PIT = F(y-1) + 0.5 * p(y)``。

    均匀标定的预测应给出 ``U(0, 1)`` 的 PIT。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。

    Returns:
        与 ``y`` 同形状、取值 ``[0, 1]`` 的 ``float64`` 数组。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    if flat_y.size == 0:
        return np.zeros(Y.shape, dtype=np.float64)
    p_true = flat_p[np.arange(flat_y.size), flat_y]
    cdf_inclusive = np.cumsum(flat_p, axis=1)[np.arange(flat_y.size), flat_y]
    cdf_exclusive = cdf_inclusive - p_true
    values = np.clip(cdf_exclusive + 0.5 * p_true, 0.0, 1.0)
    return np.asarray(values, dtype=np.float64).reshape(Y.shape)


# ---------------------------------------------------------------------------
# 7. ECE（Expected Calibration Error）
# ---------------------------------------------------------------------------


def ece(probs: Any, y: Any, n_bins: int = 10) -> float:
    """Expected Calibration Error（按最大预测概率分箱，越小越好）。

    ``ECE = sum_b (n_b / n) * |acc_b - conf_b|``，其中 ``acc_b`` 为箱内命中率
    （``argmax == y``），``conf_b`` 为箱内平均置信度（``max p``）。

    Args:
        probs: 概率矩阵，形状 ``(..., 10)``。
        y: 实际值，形状 ``probs.shape[:-1]``。
        n_bins: 置信度分箱数（``>= 1``）。

    Returns:
        ECE 标量；空输入返回 ``nan``。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    if flat_y.size == 0:
        return _empty_float()
    confidence = flat_p.max(axis=1)
    predicted = flat_p.argmax(axis=1)
    correct = (predicted == flat_y).astype(np.float64)
    bins = _uniform_bin_index(confidence, n_bins)
    total = float(flat_y.size)
    value = 0.0
    for b in range(int(n_bins)):
        mask = bins == b
        count = int(np.count_nonzero(mask))
        if count == 0:
            continue
        value += (count / total) * abs(float(correct[mask].mean()) - float(confidence[mask].mean()))
    return float(value)


# ---------------------------------------------------------------------------
# 8. 幂收缩（power shrinkage）与锐化偏置分解
#
# 记号（十类均匀 ⇒ 每类概率 0.1，``ln 10`` 为均匀基准）：
#   B  Sharpening bias（锐化偏置） = mean_{所有单元}(-log p) - ln10
#   O  Observed excess（实测超额） = mean_{真实号码}(-log p_y) - ln10
#   G  Conditional gain（条件增益）= B - O
# Jensen 不等式保证 ``B >= 0``（对所有单元取均值时 mean(p) = 1/10）：
# 模型把概率质量搬离均匀、却换不回等量的条件准确度时，B 全部是纯损失。
# ---------------------------------------------------------------------------


def _alpha_grid(alphas: Iterable[float] | None) -> np.ndarray:
    """规范化收缩指数网格。

    Args:
        alphas: 自定义网格；``None`` 时用默认 ``0.00..1.50``（步长 0.01，四位小数）。

    Returns:
        一维 ``float64`` 网格数组。

    Raises:
        ValueError: 网格为空、含负值或非有限值。
    """
    if alphas is None:
        return np.round(np.arange(0.0, 1.501, 0.01), 4)
    grid = np.asarray(list(alphas), dtype=np.float64).reshape(-1)
    if grid.size == 0:
        raise ValueError("alphas 不能为空")
    if not np.all(np.isfinite(grid)):
        raise ValueError("alphas 含非有限值")
    if np.any(grid < 0.0):
        raise ValueError(f"alphas 含负值: {grid.min()}")
    return grid


def power_shrink(probs: Any, alpha: float) -> np.ndarray:
    """幂收缩 ``p' ∝ clip(p, 1e-12) ** alpha``（沿最后一维归一化）。

    语义：
    * ``alpha = 0`` ⇒ 均匀分布（每类 ``1/K``）；
    * ``alpha = 1`` ⇒ **逐位恒等**（直接返回入参副本，不做归一化，因此对行和
      不完全等于 1 的生产 ``fused_probs`` 也保持逐位相同）；
    * ``0 < alpha < 1`` ⇒ 向均匀收缩（压平）；``alpha > 1`` ⇒ 锐化。

    **严格单调性**：对固定行，``log p' = alpha * log clip(p) - const``，
    ``alpha > 0`` 时 ``p'`` 与 ``p`` 严格同序 ⇒ **任意 ``alpha > 0`` 保持 top-k
    排序不变**。这是幂收缩相对「边际去偏」（per-class 偏置校正，会重排名次）
    的决定性优势：可以压平概率而不改变产品展示的 top-8 号码与顺序。

    Args:
        probs: 概率矩阵，形状 ``(..., K)``。
        alpha: 收缩指数（``>= 0`` 且有限）。

    Returns:
        与 ``probs`` 同形状的收缩后概率矩阵（新数组，不修改入参）。

    Raises:
        ValueError: ``alpha`` 为负/非有限，或 ``probs`` 非法（含 NaN/负值/行和超差）。
    """
    P = _validate_probs(probs)
    if not isinstance(alpha, (int, float, np.integer, np.floating)) or isinstance(alpha, bool):
        raise ValueError(f"alpha 必须是数值，实际 {type(alpha).__name__}")
    exponent = float(alpha)
    if not math.isfinite(exponent):
        raise ValueError(f"alpha 必须有限，实际 {exponent}")
    if exponent < 0.0:
        raise ValueError(f"alpha 必须 >= 0，实际 {exponent}")
    if exponent == 1.0:
        return np.array(P, dtype=np.float64, copy=True)

    powered = np.clip(P, 1e-12, None) ** exponent
    totals = powered.sum(axis=-1, keepdims=True)
    return powered / totals


def _mean_log_score_true(flat_p: np.ndarray, flat_y: np.ndarray) -> float:
    """真实号码上的平均 log score（内部工具，调用方已完成校验）。

    Args:
        flat_p: 形状 ``(n, K)`` 的概率矩阵。
        flat_y: 形状 ``(n,)`` 的真实号码。

    Returns:
        平均 ``-log p_y``；``n == 0`` 或命中 0 概率时为 ``nan`` / ``inf``。
    """
    if flat_y.size == 0:
        return _empty_float()
    p_true = flat_p[np.arange(flat_y.size), flat_y]
    with np.errstate(divide="ignore"):
        return float(np.mean(-np.log(p_true)))


def _alpha_curve(
    flat_p: np.ndarray,
    flat_y: np.ndarray,
    grid: np.ndarray,
) -> list[float]:
    """给定网格，返回每个 ``alpha`` 的真实号码平均 log score。

    Args:
        flat_p: 形状 ``(n, K)`` 的概率矩阵。
        flat_y: 形状 ``(n,)`` 的真实号码。
        grid: ``alpha`` 网格。

    Returns:
        与 ``grid`` 等长的列表。
    """
    return [_mean_log_score_true(power_shrink(flat_p, float(a)), flat_y) for a in grid]


def shrink_diagnostic(
    probs: Any,
    y: Any,
    alphas: Iterable[float] | None = None,
) -> dict[str, Any]:
    """锐化偏置分解 + 收缩指数诊断（一维标量结论）。

    三个量的定义（``ln10 = log(10)``，十类均匀基准）：

    * ``jensen_bias`` ``B = mean_{所有单元}(-log p) - ln10``：
      **对所有 (观测, 类别) 单元求均值**，不是只对真实号码。Jensen 不等式保证
      ``B >= 0``（因为所有单元的均值恒为 ``1/10``）：这是「模型把概率质量搬离
      均匀」付出的**纯代价**，与是否猜对无关。
    * ``observed_excess`` ``O = mean_{真实号码}(-log p_y) - ln10``：真正的实测超额，
      等于 :func:`score_history` 报告里的 ``period_delta.mean``（正 = 劣于均匀）。
    * ``conditional_gain`` ``G = B - O``：花掉 ``B`` 换回多少条件准确度。
      ``gain_ratio = G / B`` 是「换回率」。

    网格最优 ``alpha_star`` = 使真实号码平均 log score 最小的 ``alpha``；
    解析近似 ``G / (2B)`` 来自 ``alpha`` 小时的二阶展开。

    Args:
        probs: 概率矩阵，形状 ``(..., K)``。
        y: 真实号码，形状 ``probs.shape[:-1]``。
        alphas: ``alpha`` 网格；``None`` 时取 ``round(arange(0, 1.501, 0.01), 4)``。

    Returns:
        含 ``jensen_bias`` / ``observed_excess`` / ``conditional_gain`` /
        ``gain_ratio`` / ``alpha_star`` / ``alpha_star_analytic`` / ``grid`` /
        ``curve`` / ``base_ln10`` / ``n_observations`` 的字典；空输入时标量为 ``nan``。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    grid = _alpha_grid(alphas)
    payload: dict[str, Any] = {
        "base_ln10": float(LOG10_REFERENCE),
        "n_observations": int(flat_y.size),
        "jensen_bias": _empty_float(),
        "observed_excess": _empty_float(),
        "conditional_gain": _empty_float(),
        "gain_ratio": _empty_float(),
        "alpha_star": _empty_float(),
        "alpha_star_analytic": _empty_float(),
        "grid": [float(a) for a in grid],
        "curve": [],
    }
    if flat_y.size == 0:
        return payload

    with np.errstate(divide="ignore"):
        mean_all_cells = float(np.mean(-np.log(flat_p)))
    observed_excess = _mean_log_score_true(flat_p, flat_y) - LOG10_REFERENCE
    jensen_bias = mean_all_cells - LOG10_REFERENCE
    conditional_gain = jensen_bias - observed_excess

    curve = _alpha_curve(flat_p, flat_y, grid)
    best_index = int(np.argmin(curve))

    payload.update(
        {
            "jensen_bias": float(jensen_bias),
            "observed_excess": float(observed_excess),
            "conditional_gain": float(conditional_gain),
            "gain_ratio": float(conditional_gain / jensen_bias)
            if jensen_bias > 0.0
            else _empty_float(),
            "alpha_star": float(grid[best_index]),
            "alpha_star_analytic": (
                float(conditional_gain / (2.0 * jensen_bias))
                if jensen_bias > 0.0
                else _empty_float()
            ),
            "curve": [float(v) for v in curve],
        }
    )
    return payload


def _period_blocks(n_observations: int, n_positions_per_period: int) -> list[np.ndarray]:
    """把观测按「每期 N 个位置」切块（数据须按期优先、位置次序排列）。

    Args:
        n_observations: 观测总数。
        n_positions_per_period: 每期位置数（``>= 1``）。

    Returns:
        每个期块的下标数组列表。

    Raises:
        ValueError: 每期位置数非法，或观测数不能被其整除。
    """
    if n_positions_per_period < 1:
        raise ValueError(f"n_positions_per_period 必须 >= 1，实际 {n_positions_per_period}")
    if n_observations % n_positions_per_period != 0:
        raise ValueError(
            f"观测数 {n_observations} 不能被 n_positions_per_period="
            f"{n_positions_per_period} 整除；请按「期优先、位置次序」传入数据"
        )
    return [
        np.arange(start, start + n_positions_per_period)
        for start in range(0, n_observations, n_positions_per_period)
    ]


def _block_alpha_matrix(
    flat_p: np.ndarray,
    flat_y: np.ndarray,
    grid: np.ndarray,
    blocks: Sequence[np.ndarray],
) -> np.ndarray:
    """每期块 × 每个 ``alpha`` 的平均 log score 矩阵（bootstrap 的充分统计量）。

    因为同一期块内的观测在重抽样时总是一起进出，把「每期块各 ``alpha`` 的平均
    log score」预先算成矩阵 ``C``（形状 ``(n_periods, len(grid))``）后，任意一次
    重抽样只需 ``counts @ C / n_periods``（``counts`` 为该期被抽中的次数），
    与直接重算整条曲线在数学上完全等价，但把 ``iterations × len(grid)`` 次矩阵
    运算降为 ``iterations`` 次向量乘法。

    实现上用稳定写法避免溢出::

        -log q_y = -alpha * log p_y + logsumexp(alpha * log p)

    Args:
        flat_p: 形状 ``(n, K)`` 的概率矩阵。
        flat_y: 形状 ``(n,)`` 的真实号码。
        grid: ``alpha`` 网格。
        blocks: 每期块的下标数组列表（长度相同）。

    Returns:
        形状 ``(len(blocks), len(grid))`` 的矩阵；无观测时形状 ``(0, len(grid))``。
    """
    logs = np.log(np.clip(flat_p, 1e-12, None))
    matrix = np.empty((len(blocks), int(grid.size)), dtype=np.float64)
    for row, block in enumerate(blocks):
        block_logs = logs[block]
        block_true = block_logs[np.arange(block.size), flat_y[block]]
        for column, alpha in enumerate(grid):
            if alpha == 1.0:
                # alpha=1 与 power_shrink 的「逐位恒等」语义保持一致：不归一化。
                # 否则 logsumexp 会隐式重归一化，与 power_shrink(1.0) 差 ~1e-7。
                matrix[row, column] = float(np.mean(-block_true))
                continue
            scaled = alpha * block_logs
            shift = scaled.max(axis=1, keepdims=True)
            log_norm = shift.ravel() + np.log(np.exp(scaled - shift).sum(axis=1))
            matrix[row, column] = float(np.mean(log_norm - alpha * block_true))
    return matrix


def evaluate_fixed_alpha(
    probs: Any,
    y: Any,
    alphas: Sequence[float] = (0.0, 0.25, 0.5, 0.75, 1.0),
    n_positions_per_period: int = 5,
) -> dict[str, Any]:
    """逐期配对评估一组**固定常数** ``alpha``（常数不参与拟合 ⇒ 无信息泄漏）。

    基准为 ``alpha = 1``（现状）。对每个 ``alpha`` 给出真实号码平均 log score、
    相对基准的期级配对差、以及配对 t 检验。

    退化约定：当该 ``alpha`` 的**逐期得分本身零方差**（例如 ``alpha = 0``，每期都
    恰好是 ``ln10``）或**配对差零方差**（``alpha = 1`` 自身）时，``t`` / ``p_value``
    返回 ``None``（不是 ``nan``、不是 ``0``），并用 ``degenerate_reason`` 说明原因。
    注意 ``alpha = 0`` 的配对差序列并非零方差（基准逐期有波动），因此若按纯配对
    公式硬算会得到 ``t = -period_delta.t``（本数据集为 -1.4825）；本函数按「该 arm
    无变异 ⇒ 无可检验的配对差」口径返回 ``None``，该数值仍可从 ``sd_delta`` /
    ``se_delta`` 自行还原。

    Args:
        probs: 概率矩阵，形状 ``(n, K)``（按期优先、位置次序排列）。
        y: 真实号码，形状 ``(n,)``。
        alphas: 待评估的固定常数序列（默认 ``(0, 0.25, 0.5, 0.75, 1)``）。
        n_positions_per_period: 每期位置数（默认 5，对应 wan/qian/bai/shi/ge）。

    Returns:
        含 ``baseline_alpha`` / ``n_periods`` / ``n_observations`` /
        ``n_positions_per_period`` / ``alphas`` / ``results`` 的字典；
        ``results[str(alpha)]`` 内含 ``alpha`` / ``mean_log_score`` /
        ``delta_vs_alpha1`` / ``t`` / ``p_value`` / ``sd_delta`` / ``se_delta`` /
        ``degenerate_reason`` / ``per_period_delta``。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    alpha_list = [float(a) for a in alphas]
    if not alpha_list:
        raise ValueError("alphas 不能为空")
    for value in alpha_list:
        if not math.isfinite(value) or value < 0.0:
            raise ValueError(f"非法 alpha: {value}")
    blocks = _period_blocks(int(flat_y.size), int(n_positions_per_period))

    def _per_period(alpha: float) -> tuple[float, np.ndarray]:
        shrunk = power_shrink(flat_p, alpha)
        if flat_y.size == 0:
            return _empty_float(), np.zeros(0, dtype=np.float64)
        with np.errstate(divide="ignore"):
            scores = -np.log(shrunk[np.arange(flat_y.size), flat_y])
        per_period = np.asarray(
            [float(np.mean(scores[block])) for block in blocks], dtype=np.float64
        )
        return float(np.mean(scores)), per_period

    _, baseline_per_period = _per_period(1.0)

    results: dict[str, Any] = {}
    for alpha in alpha_list:
        mean_log_score, per_period = _per_period(alpha)
        if per_period.size == 0:
            results[str(alpha)] = {
                "alpha": alpha,
                "mean_log_score": _empty_float(),
                "delta_vs_alpha1": _empty_float(),
                "t": None,
                "p_value": None,
                "sd_delta": _empty_float(),
                "se_delta": _empty_float(),
                "degenerate_reason": "no_observations",
                "per_period_delta": [],
            }
            continue
        deltas = per_period - baseline_per_period
        delta_mean = float(np.mean(deltas))
        sd_delta = float(np.std(deltas, ddof=1)) if deltas.size > 1 else 0.0
        sd_arm = float(np.std(per_period, ddof=1)) if per_period.size > 1 else 0.0
        se_delta = sd_delta / math.sqrt(float(deltas.size))
        t_value: float | None = None
        p_value: float | None = None
        reason: str | None = None
        if sd_arm <= DEGENERATE_SD_TOL:
            reason = "arm_period_scores_constant"
        elif sd_delta <= DEGENERATE_SD_TOL:
            reason = "paired_delta_constant"
        elif se_delta <= DEGENERATE_SD_TOL:
            reason = "zero_standard_error"
        else:
            t_value = delta_mean / se_delta
            p_value = student_t_two_sided_p(t_value, int(deltas.size - 1))
        results[str(alpha)] = {
            "alpha": alpha,
            "mean_log_score": float(mean_log_score),
            "delta_vs_alpha1": delta_mean,
            "t": t_value,
            "p_value": p_value,
            "sd_delta": sd_delta,
            "se_delta": se_delta,
            "degenerate_reason": reason,
            "per_period_delta": [float(v) for v in deltas],
        }

    return {
        "baseline_alpha": 1.0,
        "n_periods": len(blocks),
        "n_observations": int(flat_y.size),
        "n_positions_per_period": int(n_positions_per_period),
        "alphas": alpha_list,
        "results": results,
    }


def shrink_bootstrap_ci(
    probs: Any,
    y: Any,
    iterations: int = SHRINK_BOOTSTRAP_ITERATIONS,
    seed: int = BOOTSTRAP_SEED,
    alphas: Iterable[float] | None = None,
    n_positions_per_period: int = 5,
    level: float = CI_LEVEL,
) -> dict[str, Any]:
    """``alpha_star`` 的 bootstrap 置信区间（按**期**重抽样）。

    重抽样单位是「期」（一期 5 个位置整体抽），因为同期的 5 个位置共享模型状态、
    并不独立；按单元重抽样会低估方差。

    Args:
        probs: 概率矩阵，形状 ``(n, K)``（按期优先、位置次序排列）。
        y: 真实号码，形状 ``(n,)``。
        iterations: 重抽样次数（``>= 1``）。
        seed: 随机种子（固定后结果可逐位复现）。
        alphas: ``alpha`` 网格；``None`` 时用默认网格。
        n_positions_per_period: 每期位置数。
        level: 置信水平（默认 0.95）。

    Returns:
        含 ``iterations`` / ``seed`` / ``resample_unit`` / ``n_periods`` /
        ``alpha_star``（点估计）/ ``median`` / ``mean`` / ``ci_low`` / ``ci_high`` /
        ``level`` / ``counts``（每个 ``alpha`` 被选中的次数）的字典。
    """
    if iterations < 1:
        raise ValueError(f"iterations 必须 >= 1，实际 {iterations}")
    if not (0.0 < level < 1.0):
        raise ValueError(f"level 必须落在 (0, 1)，实际 {level}")
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    grid = _alpha_grid(alphas)
    blocks = _period_blocks(int(flat_y.size), int(n_positions_per_period))

    payload: dict[str, Any] = {
        "iterations": int(iterations),
        "seed": int(seed),
        "resample_unit": "period",
        "n_periods": len(blocks),
        "n_observations": int(flat_y.size),
        "level": float(level),
        "alpha_star": _empty_float(),
        "median": _empty_float(),
        "mean": _empty_float(),
        "ci_low": _empty_float(),
        "ci_high": _empty_float(),
        "counts": {},
    }
    if not blocks:
        return payload

    # 期块 × alpha 的平均得分矩阵：重抽样只需 counts @ matrix / n_periods。
    matrix = _block_alpha_matrix(flat_p, flat_y, grid, blocks)
    point_curve = matrix.mean(axis=0)
    payload["alpha_star"] = float(grid[int(np.argmin(point_curve))])

    rng = np.random.default_rng(int(seed))
    n_periods = len(blocks)
    stars = np.empty(int(iterations), dtype=np.float64)
    for i in range(int(iterations)):
        picked = rng.integers(0, n_periods, n_periods)
        weights = np.bincount(picked, minlength=n_periods).astype(np.float64)
        stars[i] = grid[int(np.argmin(weights @ matrix))]

    low_pct = (1.0 - level) * 50.0
    low, high = np.percentile(stars, [low_pct, 100.0 - low_pct])
    counts: dict[str, int] = {}
    for value in stars:
        key = str(float(value))
        counts[key] = counts.get(key, 0) + 1
    payload.update(
        {
            "median": float(np.median(stars)),
            "mean": float(np.mean(stars)),
            "ci_low": float(low),
            "ci_high": float(high),
            "counts": dict(sorted(counts.items(), key=lambda item: float(item[0]))),
        }
    )
    return payload


# ---------------------------------------------------------------------------
# 卡方检验（均匀性）
# ---------------------------------------------------------------------------


def _gamma_series(a: float, x: float) -> float:
    """正则化下不完全 Gamma 的级数展开 ``P(a, x)``（``x < a + 1`` 时收敛快）。

    Args:
        a: Gamma 参数（``> 0``）。
        x: 自变量（``>= 0``）。

    Returns:
        ``P(a, x)``。
    """
    ap = a
    total = 1.0 / a
    delta = total
    for _ in range(1000):
        ap += 1.0
        delta *= x / ap
        total += delta
        if abs(delta) < abs(total) * 1e-16:
            break
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gamma_continued_fraction(a: float, x: float) -> float:
    """正则化上不完全 Gamma 的连分式展开 ``Q(a, x)``（``x >= a + 1`` 时收敛快）。

    Args:
        a: Gamma 参数（``> 0``）。
        x: 自变量（``> 0``）。

    Returns:
        ``Q(a, x)``。
    """
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-16:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def chi2_upper_tail(statistic: float, df: int) -> float:
    """卡方分布上尾概率 ``P(X >= statistic)``，纯标准库实现（无需 scipy）。

    Args:
        statistic: 卡方统计量（``>= 0``）。
        df: 自由度（``>= 1``）。

    Returns:
        上尾概率；``statistic <= 0`` 时返回 ``1.0``。
    """
    if not math.isfinite(statistic):
        return 0.0 if statistic == math.inf else _empty_float()
    if df < 1:
        raise ValueError(f"df 必须 >= 1，实际 {df}")
    if statistic <= 0.0:
        return 1.0
    a = df / 2.0
    x = statistic / 2.0
    if x < a + 1.0:
        return max(0.0, min(1.0, 1.0 - _gamma_series(a, x)))
    return max(0.0, min(1.0, _gamma_continued_fraction(a, x)))


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 的连分式（Lentz 算法，Numerical Recipes ``betacf``）。

    Args:
        a: Beta 参数（``> 0``）。
        b: Beta 参数（``> 0``）。
        x: 自变量（``0 < x < 1``）。

    Returns:
        连分式值（配合 :func:`beta_regularized` 使用）。
    """
    tiny = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def beta_regularized(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 函数 ``I_x(a, b)``（纯标准库实现）。

    Args:
        a: Beta 参数（``> 0``）。
        b: Beta 参数（``> 0``）。
        x: 自变量（``[0, 1]``）。

    Returns:
        ``I_x(a, b)``；``x <= 0`` 返回 ``0``，``x >= 1`` 返回 ``1``。
    """
    if a <= 0.0 or b <= 0.0:
        raise ValueError(f"Beta 参数必须 > 0，实际 a={a}, b={b}")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_beta = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    front = math.exp(log_beta)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_continued_fraction(a, b, x) / a
    return 1.0 - front * _beta_continued_fraction(b, a, 1.0 - x) / b


def student_t_two_sided_p(statistic: float, df: int) -> float:
    """Student-t 双尾 p 值 ``2 * P(T >= |t|)``（纯标准库实现）。

    使用恒等式 ``2P(T>=|t|) = I_{ν/(ν+t²)}(ν/2, 1/2)``。

    Args:
        statistic: t 统计量。
        df: 自由度（``>= 1``）。

    Returns:
        双尾 p 值；``|t| = inf`` 返回 ``0``，``t = 0`` 返回 ``1``。
    """
    if df < 1:
        raise ValueError(f"df 必须 >= 1，实际 {df}")
    if math.isnan(statistic):
        return _empty_float()
    if math.isinf(statistic):
        return 0.0
    if statistic == 0.0:
        return 1.0
    x = df / (df + statistic * statistic)
    return max(0.0, min(1.0, beta_regularized(df / 2.0, 0.5, x)))


def chi2_uniform_test(
    histogram: Sequence[int] | np.ndarray,
    expected: float | None = None,
) -> tuple[float, int, float]:
    """对计数直方图做「均匀分布」卡方拟合检验。

    Args:
        histogram: 计数数组（长度 ``K``，元素非负）。
        expected: 每箱期望计数；``None`` 时取 ``total / K``（均匀）。

    Returns:
        ``(statistic, df, p_value)``；当总计数为 0 或期望计数为 0 时三者分别为
        ``nan`` / ``K-1`` / ``nan``。
    """
    counts = np.asarray(histogram, dtype=np.float64)
    if counts.ndim != 1:
        raise ValueError(f"histogram 必须为 1 维，实际 ndim={counts.ndim}")
    if counts.size == 0:
        raise ValueError("histogram 长度必须 >= 1")
    if np.any(counts < 0):
        raise ValueError("histogram 含负计数")
    df = int(counts.size - 1)
    total = float(counts.sum())
    if total <= 0.0:
        return _empty_float(), df, _empty_float()
    expected_count = total / float(counts.size) if expected is None else float(expected)
    if expected_count <= 0.0:
        return _empty_float(), df, _empty_float()
    statistic = float(np.sum((counts - expected_count) ** 2 / expected_count))
    return statistic, df, chi2_upper_tail(statistic, df)


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------


def _pit_histogram(values: np.ndarray, n_bins: int) -> list[int]:
    """PIT 值等宽直方图（期望为 Uniform ⇒ 各箱计数接近 ``n / n_bins``）。

    Args:
        values: ``[0, 1]`` 内的 PIT 数组。
        n_bins: 分箱数。

    Returns:
        长度 ``n_bins`` 的计数列表。
    """
    counts = np.zeros(int(n_bins), dtype=np.int64)
    if values.size == 0:
        return [int(v) for v in counts]
    bins = _uniform_bin_index(values, n_bins)
    np.add.at(counts, bins, 1)
    return [int(v) for v in counts]


def summarize(probs: Any, y: Any, n_bins: int = 10) -> dict[str, Any]:
    """把一组观测汇总成可直接落 JSON 的指标字典。

    Args:
        probs: 概率矩阵，形状 ``(n, 10)``（也接受任意前导维）。
        y: 实际值，形状 ``probs.shape[:-1]``。
        n_bins: Brier 分解 / ECE / PIT 直方图的分箱数。

    Returns:
        含 ``n_observations`` / ``mean_log_score`` / ``mean_brier`` /
        ``brier_decomposition`` / ``brier_binned`` / ``brier_identity_residual`` /
        ``rank_histogram`` / ``chi2`` / ``chi2_df`` /
        ``p_value`` / ``rank_le_8_ratio`` / ``mean_rps`` / ``ece`` /
        ``mean_pit`` / ``pit_histogram`` 的字典。空输入时标量均为 ``nan``。
    """
    P, Y = _prepare(probs, y)
    flat_p, flat_y = _flatten(P, Y)
    k = int(flat_p.shape[1])
    n_obs = int(flat_y.size)

    if n_obs == 0:
        return {
            "n_observations": 0,
            "mean_log_score": _empty_float(),
            "median_log_score": _empty_float(),
            "std_log_score": _empty_float(),
            "total_log_score": 0.0,
            "mean_brier": _empty_float(),
            "brier_decomposition": {
                "reliability": 0.0,
                "resolution": 0.0,
                "uncertainty": 0.0,
                "residual": 0.0,
            },
            "brier_binned": 0.0,
            "brier_identity_residual": 0.0,
            "rank_histogram": [0] * k,
            "rank_le_threshold": int(min(RANK_LE_THRESHOLD, k)),
            "rank_le_8_ratio": _empty_float(),
            "rank1_ratio": _empty_float(),
            "chi2": _empty_float(),
            "chi2_df": int(k - 1),
            "p_value": _empty_float(),
            "mean_rps": _empty_float(),
            "ece": _empty_float(),
            "mean_pit": _empty_float(),
            "pit_histogram": [0] * int(n_bins),
        }

    ls = log_score(P, Y).reshape(-1)
    br = brier_score(P, Y).reshape(-1)
    decomposition = brier_decomposition(P, Y, n_bins=n_bins)
    hist = rank_histogram(P, Y)
    statistic, df, p_value = chi2_uniform_test(hist)
    pit = pit_values(P, Y).reshape(-1)
    threshold = int(min(RANK_LE_THRESHOLD, k))

    return {
        "n_observations": n_obs,
        "mean_log_score": float(np.mean(ls)),
        "median_log_score": float(np.median(ls)),
        "std_log_score": float(np.std(ls)),
        "total_log_score": float(np.sum(ls)),
        "mean_brier": float(np.mean(br)),
        "brier_decomposition": decomposition.as_dict(),
        "brier_binned": decomposition.binned_brier(),
        "brier_identity_residual": float(np.mean(br) - decomposition.total_brier()),
        "rank_histogram": [int(v) for v in hist],
        "rank_le_threshold": threshold,
        "rank_le_8_ratio": float(hist[:threshold].sum() / float(n_obs)),
        "rank1_ratio": float(hist[0] / float(n_obs)),
        "chi2": statistic,
        "chi2_df": df,
        "p_value": p_value,
        "mean_rps": float(np.mean(rps(P, Y))),
        "ece": ece(P, Y, n_bins=n_bins),
        "mean_pit": float(np.mean(pit)),
        "pit_histogram": _pit_histogram(pit, n_bins),
    }


# ---------------------------------------------------------------------------
# 历史评测（纯函数：输入已在内存中的数据，不触碰文件系统）
# ---------------------------------------------------------------------------


def _period_to_int(value: Any) -> int:
    """把期号（``"2026222"`` / ``2026222``）规范化为 ``int``。

    Args:
        value: 期号原始值。

    Returns:
        期号整数值。

    Raises:
        ValueError: 无法解析为整数期号。
        TypeError: 值为 ``None`` 或布尔。
    """
    if isinstance(value, bool) or value is None:
        raise TypeError(f"非法期号: {value!r}")
    if isinstance(value, (int, np.integer)):
        return int(value)
    text = str(value).strip()
    if not text:
        raise ValueError("期号为空字符串")
    if text.endswith(".0"):
        text = text[:-2]
    return int(text)


def _draw_digits(row: Mapping[str, Any] | Sequence[Any]) -> tuple[int, ...]:
    """从开奖行中按 :data:`POSITIONS` 顺序取 5 个号码。

    Args:
        row: 期号行（``dict`` 或按位置顺序排列的序列）。

    Returns:
        长度 5 的号码元组。

    Raises:
        ValueError: 号码缺失或越界。
    """
    if isinstance(row, Mapping):
        digits = []
        for position in POSITIONS:
            if position not in row:
                raise ValueError(f"开奖行缺少位置列: {position}")
            digits.append(int(row[position]))
    else:
        digits = [int(v) for v in row]
        if len(digits) != len(POSITIONS):
            raise ValueError(f"开奖行长度应为 {len(POSITIONS)}，实际 {len(digits)}")
    for position, digit in zip(POSITIONS, digits):
        if digit < 0 or digit >= N_CLASSES:
            raise ValueError(f"开奖号码越界: {position}={digit}，合法区间 [0, {N_CLASSES - 1}]")
    return tuple(digits)


def _draw_date(row: Any) -> str | None:
    """从开奖行中取开奖日期字符串（``YYYY-MM-DD``）。

    Args:
        row: 开奖行（映射或序列）。

    Returns:
        日期字符串；不可用时返回 ``None``。
    """
    if not isinstance(row, Mapping):
        return None
    raw = row.get("date")
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    return text[:10]


def _timestamp_date(timestamp: Any) -> str | None:
    """取时间戳的日期部分（``YYYY-MM-DD``），兼容带时区偏移的写法。

    Args:
        timestamp: ISO 8601 时间戳。

    Returns:
        日期字符串；不可解析时返回 ``None``。
    """
    if timestamp is None:
        return None
    text = str(timestamp).strip()
    if len(text) < 10:
        return None
    for candidate in (text, text[:10]):
        try:
            return datetime.fromisoformat(candidate).date().isoformat()
        except ValueError:
            continue
    return None


def _fingerprint(probs_by_position: Mapping[str, np.ndarray]) -> tuple[bytes, ...]:
    """生成一条预测记录的逐位指纹（用于判定同期重复记录内容是否一致）。

    Args:
        probs_by_position: ``{位置: 概率数组}``。

    Returns:
        按 :data:`POSITIONS` 顺序排列的字节串元组。
    """
    return tuple(
        np.ascontiguousarray(probs_by_position[position], dtype=np.float64).tobytes()
        for position in POSITIONS
    )


def _dedup_records(
    records: list[dict[str, Any]],
    dedup: str,
) -> tuple[list[dict[str, Any]], dict[str, int], bool, list[str]]:
    """按期号去重并审计重复性质。

    Args:
        records: 已通过校验的记录（每条含 ``period`` / ``index`` / ``fingerprint``）。
        dedup: ``first`` / ``last`` / ``none``。

    Returns:
        ``(selected, duplicate_periods, bit_identical_duplicates, warnings)``。
        ``duplicate_periods`` 为 ``{期号字符串: 条数}``，仅含重复期。
    """
    if dedup not in DEDUP_MODES:
        raise ValueError(f"dedup 只接受 {DEDUP_MODES}，实际 {dedup!r}")

    grouped: dict[int, list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault(int(record["period"]), []).append(record)

    duplicate_periods = {
        str(period): len(items) for period, items in sorted(grouped.items()) if len(items) > 1
    }
    warnings: list[str] = []

    non_identical = sorted(
        period
        for period, items in grouped.items()
        if len(items) > 1
        and any(item["fingerprint"] != items[0]["fingerprint"] for item in items[1:])
    )
    bit_identical_duplicates = not non_identical
    if non_identical:
        warnings.append(
            "NON_IDENTICAL_DUPLICATE: 期 {periods} 的同期多条记录内容不一致"
            "（意味着预测被重算过，属另一种事故，须核查写入链路）".format(
                periods=", ".join(str(p) for p in non_identical)
            )
        )

    if dedup == "none":
        selected = list(records)
        if duplicate_periods:
            warnings.append(
                "PSEUDO_REPLICATION: --dedup none 下同期重复记录被计为独立观测，"
                "显著性被放大，该口径不可用于统计推断（仅供对照）"
            )
    else:
        selected = [items[-1] if dedup == "last" else items[0] for items in grouped.values()]

    selected.sort(key=lambda item: (int(item["period"]), int(item["index"])))
    return selected, duplicate_periods, bit_identical_duplicates, warnings


def _period_delta_stats(
    per_period_log_score: Mapping[int, float],
    reference: float = LOG10_REFERENCE,
    bootstrap_iterations: int = BOOTSTRAP_ITERATIONS,
    bootstrap_seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """期级差分统计：``每期 mean log score - ln10`` 的 t 检验与 bootstrap 置信区间。

    差分按期号升序排列（保证 bootstrap 结果可复现）。

    Args:
        per_period_log_score: ``{期号: 该期 5 个位置的平均 log score}``。
        reference: 参考基准（默认 ``ln 10``，均匀预测的期望 log score）。
        bootstrap_iterations: bootstrap 重抽样次数。
        bootstrap_seed: bootstrap 随机种子。

    Returns:
        含 ``mean`` / ``sd`` / ``se`` / ``t`` / ``p_value`` / ``df`` /
        ``ci95_low`` / ``ci95_high`` / ``bootstrap`` / ``per_period`` 的字典；
        样本 < 2 期时统计量为 ``nan``。
    """
    if bootstrap_iterations < 0:
        raise ValueError(f"bootstrap_iterations 必须 >= 0，实际 {bootstrap_iterations}")
    periods = sorted(per_period_log_score)
    deltas = np.asarray([per_period_log_score[p] - reference for p in periods], dtype=np.float64)
    payload: dict[str, Any] = {
        "reference": "ln10",
        "reference_value": float(reference),
        "n_periods": int(deltas.size),
        "mean": _empty_float(),
        "sd": _empty_float(),
        "se": _empty_float(),
        "t": _empty_float(),
        "p_value": _empty_float(),
        "df": int(max(deltas.size - 1, 0)),
        "ci95_low": _empty_float(),
        "ci95_high": _empty_float(),
        "bootstrap": {
            "iterations": int(bootstrap_iterations),
            "seed": int(bootstrap_seed),
            "method": "percentile",
            "index_sampler": "rng.integers(0, n, n)",
        },
        "per_period": {str(p): float(per_period_log_score[p] - reference) for p in periods},
    }
    if deltas.size == 0:
        return payload

    mean = float(np.mean(deltas))
    payload["mean"] = mean
    if deltas.size < 2:
        return payload

    sd = float(np.std(deltas, ddof=1))
    se = sd / math.sqrt(deltas.size)
    payload["sd"] = sd
    payload["se"] = se
    if se > 0.0:
        statistic = mean / se
        payload["t"] = statistic
        payload["p_value"] = student_t_two_sided_p(statistic, int(deltas.size - 1))

    if bootstrap_iterations > 0:
        rng = np.random.default_rng(int(bootstrap_seed))
        n = int(deltas.size)
        resampled = np.empty(int(bootstrap_iterations), dtype=np.float64)
        for i in range(int(bootstrap_iterations)):
            resampled[i] = float(deltas[rng.integers(0, n, n)].mean())
        low_pct = (1.0 - CI_LEVEL) * 50.0
        low, high = np.percentile(resampled, [low_pct, 100.0 - low_pct])
        payload["ci95_low"] = float(low)
        payload["ci95_high"] = float(high)
    return payload


def _post_draw_audit(
    records: list[dict[str, Any]],
    draws: Mapping[int, Any],
) -> dict[str, Any]:
    """审计「记录时间戳晚于该期开奖日」的记录（只报告，不改数据、不改实现）。

    Args:
        records: 全部通过校验的记录（去重前）。
        draws: ``{期号: 开奖行}``，用于读取开奖日。

    Returns:
        含 ``available`` / ``rule`` / ``n`` / ``n_in_duplicate_clusters`` /
        ``by_period`` / ``records`` 的字典。
    """
    groups: dict[int, list[dict[str, Any]]] = {}
    for record in records:
        groups.setdefault(int(record["period"]), []).append(record)

    available = bool(records) and any(
        _draw_date(draws[int(record["period"])]) is not None for record in records
    )
    entries: list[dict[str, Any]] = []
    if available:
        for record in records:
            period = int(record["period"])
            draw_date = _draw_date(draws[period])
            record_date = _timestamp_date(record.get("timestamp"))
            if draw_date is None or record_date is None:
                continue
            if record_date <= draw_date:
                continue
            first = groups[period][0]
            delta_days = (
                datetime.fromisoformat(record_date) - datetime.fromisoformat(draw_date)
            ).days
            entries.append(
                {
                    "period": period,
                    "draw_date": draw_date,
                    "timestamp": str(record.get("timestamp")),
                    "record_date": record_date,
                    "days_after_draw": int(delta_days),
                    "is_first_record": bool(record is first),
                    "identical_to_first": bool(record["fingerprint"] == first["fingerprint"]),
                }
            )
    entries.sort(key=lambda item: (item["period"], item["timestamp"]))

    by_period: dict[str, int] = {}
    for item in entries:
        key = str(item["period"])
        by_period[key] = by_period.get(key, 0) + 1

    return {
        "available": bool(available),
        "rule": "record.timestamp.date() > draw_date（严格晚于开奖日；同日记录不计）",
        "n": len(entries),
        "n_in_duplicate_clusters": sum(1 for item in entries if not item["is_first_record"]),
        "by_period": dict(sorted(by_period.items())),
        "records": entries,
    }


def _period_major_arrays(
    selected: Sequence[Mapping[str, Any]],
) -> tuple[np.ndarray, np.ndarray]:
    """把去重后的记录摊平成「期优先、位置次序」的 ``(probs, y)``。

    ``score_history`` 内部为了逐位置统计，池化数组是**位置优先**（每个位置的
    ``(n_periods, 10)`` 块依次拼接）。而 :func:`evaluate_fixed_alpha` /
    :func:`shrink_bootstrap_ci` 需要**期优先**顺序才能切出正确的「每期 5 行」块，
    因此两者不能混用，这里显式重建期优先版本。

    Args:
        selected: 去重并按 ``(period, index)`` 排序后的记录列表。

    Returns:
        ``(probs, y)``，形状分别为 ``(n_periods * 5, 10)`` 与 ``(n_periods * 5,)``。
    """
    if not selected:
        return np.zeros((0, N_CLASSES), dtype=np.float64), np.zeros(0, dtype=np.int64)
    probs_parts: list[np.ndarray] = []
    actual_parts: list[int] = []
    for record in selected:
        for position_index, position in enumerate(POSITIONS):
            probs_parts.append(np.asarray(record["probs"][position], dtype=np.float64))
            actual_parts.append(int(record["digits"][position_index]))
    return np.vstack(probs_parts), np.asarray(actual_parts, dtype=np.int64)


def _shrink_block(selected: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """构造报告的 ``shrink`` 扩展块（幂律收缩 + 偏置分解 + 固点评估 + 区间）。

    该块是**可选**的：默认不写入报告，只有 ``--shrink`` 时才附加，以保证默认
    报告的字节内容与既有口径一致。块内所有数值都是纯测量结果，不含任何拟合
    自由度（``alpha`` 是报告出来的诊断量，不是下游必须采用的值）。

    Args:
        selected: 去重并按 ``(period, index)`` 排序后的记录列表。

    Returns:
        含 ``n_periods`` / ``n_observations`` / ``alpha_grid`` / ``pooled`` /
        ``per_position`` / ``fixed_alpha`` / ``bootstrap`` / ``notes`` 的字典。
    """
    pooled_probs, pooled_actual = _period_major_arrays(selected)
    grid = _alpha_grid(None)
    has_data = int(pooled_actual.size) > 0

    pooled_diagnostic = shrink_diagnostic(pooled_probs, pooled_actual)
    # curve 有 151 个点，逐位置再各存一份会让报告膨胀 6 倍，故只在 pooled 保留。
    pooled_block = {key: value for key, value in pooled_diagnostic.items() if key != "curve"}
    pooled_block["curve"] = [float(v) for v in pooled_diagnostic["curve"]]

    per_position: dict[str, dict[str, Any]] = {}
    for position_index, position in enumerate(POSITIONS):
        if has_data:
            probs = np.vstack(
                [np.asarray(record["probs"][position], dtype=np.float64) for record in selected]
            )
            actual = np.asarray(
                [int(record["digits"][position_index]) for record in selected], dtype=np.int64
            )
        else:
            probs = np.zeros((0, N_CLASSES), dtype=np.float64)
            actual = np.zeros(0, dtype=np.int64)
        diagnostic = shrink_diagnostic(probs, actual)
        per_position[position] = {
            key: value for key, value in diagnostic.items() if key not in ("curve", "grid")
        }

    if has_data:
        fixed_alpha = evaluate_fixed_alpha(pooled_probs, pooled_actual)
        bootstrap = shrink_bootstrap_ci(pooled_probs, pooled_actual)
    else:
        fixed_alpha = evaluate_fixed_alpha(pooled_probs, pooled_actual)
        bootstrap = None

    return {
        "n_periods": int(pooled_actual.size // len(POSITIONS)),
        "n_observations": int(pooled_actual.size),
        "alpha_grid": {
            "start": float(grid[0]),
            "stop": float(grid[-1]),
            "step": 0.01,
            "size": int(grid.size),
        },
        "pooled": pooled_block,
        "per_position": per_position,
        "fixed_alpha": fixed_alpha,
        "bootstrap": bootstrap,
        "notes": [
            "alpha 是诊断量而非需采用的参数：alpha_star 由样本内网格给出，"
            "其 bootstrap 区间跨 0 时不应据此单独调参。",
            "jensen_bias 在**全部 K 个格点**上取均值，observed_excess 只在真实号码上"
            "取均值，两者之差即 conditional_gain。",
            "严格单调收缩保持任意 alpha>0 的前 k 名次序不变，故 rank<=8 类指标对 alpha 不敏感；"
            "边际去偏（逐格点乘性修正）会重排次序，这是幂律收缩的决定性优势。",
        ],
    }


def score_history(
    history: Iterable[Mapping[str, Any]],
    draws: Mapping[int, Any],
    n_bins: int = 10,
    cycle: str | None = None,
    dedup: str = DEFAULT_DEDUP,
    bootstrap_iterations: int = BOOTSTRAP_ITERATIONS,
    bootstrap_seed: int = BOOTSTRAP_SEED,
    with_shrink: bool = False,
) -> dict[str, Any]:
    """对预测历史与开奖数据做严格评分，返回完整报告字典（纯函数，无 IO）。

    只统计「history 与 draws 都存在」的期。**默认按期号去重**（``dedup="first"``）：
    生产 ``prediction_history.json`` 存在同期重复追加（实测 86 条仅覆盖 62 期，
    重复内容逐位相同），若不去重则同一期预测被计为多个独立观测（伪重复），
    会系统性放大显著性、把「无异常」推成「强异常」。

    Args:
        history: 预测历史列表，元素含 ``period`` 与
            ``predictions[position]["fused_probs"]``（长度 10）。
        draws: ``{期号(int): 开奖行}``，开奖行可为含 ``wan/qian/bai/shi/ge``
            键的映射（可另带 ``date`` 用于 post-draw 审计）或按位置顺序的序列。
        n_bins: Brier 分解 / ECE / PIT 直方图分箱数。
        cycle: 报告周期标签；``None`` 时由匹配到的期号区间自动生成。
        dedup: 期号去重模式，见 :data:`DEDUP_MODES`。
        bootstrap_iterations: 期级差分 bootstrap 次数。
        bootstrap_seed: bootstrap 随机种子。
        with_shrink: 是否附加 ``shrink`` 扩展块（幂律收缩诊断，见
            :func:`shrink_diagnostic`）。默认 ``False``，此时报告结构与本轮之前
            完全一致。

    Returns:
        含 ``generated_at`` / ``cycle`` / ``dedup`` / ``n_records_raw`` /
        ``n_periods_unique`` / ``n_periods`` / ``n_observations`` /
        ``duplicate_periods`` / ``bit_identical_duplicates`` / ``inference_valid`` /
        ``period_delta`` / ``post_draw_records`` / ``pooled`` / ``per_position`` /
        ``skipped`` / ``warnings`` 的报告字典；``with_shrink=True`` 时另含
        ``shrink``。
    """
    raw_records: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    warnings: list[str] = []

    for index, entry in enumerate(history):
        if not isinstance(entry, Mapping):
            skipped.append({"index": index, "reason": "entry_not_mapping"})
            continue
        try:
            period = _period_to_int(entry.get("period"))
        except (TypeError, ValueError) as exc:
            skipped.append({"index": index, "reason": f"bad_period:{exc}"})
            continue
        if period not in draws:
            skipped.append({"period": period, "reason": "missing_draw"})
            continue

        try:
            digits = _draw_digits(draws[period])
        except (TypeError, ValueError) as exc:
            skipped.append({"period": period, "reason": f"bad_draw:{exc}"})
            continue

        predictions = entry.get("predictions")
        if not isinstance(predictions, Mapping):
            skipped.append({"period": period, "reason": "missing_predictions"})
            continue

        pending: dict[str, np.ndarray] = {}
        malformed = ""
        for position in POSITIONS:
            item = predictions.get(position)
            if not isinstance(item, Mapping) or "fused_probs" not in item:
                malformed = f"missing_fused_probs:{position}"
                break
            try:
                probs = np.asarray(item["fused_probs"], dtype=np.float64)
            except (TypeError, ValueError) as exc:
                malformed = f"bad_fused_probs:{position}:{exc}"
                break
            if probs.shape != (N_CLASSES,):
                malformed = f"bad_fused_shape:{position}:{probs.shape}"
                break
            try:
                _prepare(probs.reshape(1, N_CLASSES), np.array([digits[POSITIONS.index(position)]]))
            except ValueError as exc:
                malformed = f"invalid_fused_probs:{position}:{exc}"
                break
            pending[position] = probs
        if malformed:
            skipped.append({"period": period, "reason": malformed})
            continue

        raw_records.append(
            {
                "period": period,
                "index": index,
                "timestamp": entry.get("timestamp"),
                "digits": digits,
                "probs": pending,
                "fingerprint": _fingerprint(pending),
            }
        )

    selected, duplicate_periods, bit_identical_duplicates, dedup_warnings = _dedup_records(
        raw_records, dedup
    )
    warnings.extend(dedup_warnings)

    per_position: dict[str, dict[str, Any]] = {}
    pooled_probs_parts: list[np.ndarray] = []
    pooled_actual_parts: list[np.ndarray] = []
    per_period_log_score: dict[int, float] = {}

    for position_index, position in enumerate(POSITIONS):
        if selected:
            probs_arr = np.vstack([record["probs"][position] for record in selected])
            actual_arr = np.asarray(
                [record["digits"][position_index] for record in selected], dtype=np.int64
            )
        else:
            probs_arr = np.zeros((0, N_CLASSES), dtype=np.float64)
            actual_arr = np.zeros(0, dtype=np.int64)
        per_position[position] = summarize(probs_arr, actual_arr, n_bins=n_bins)
        pooled_probs_parts.append(probs_arr)
        pooled_actual_parts.append(actual_arr)

    for record in selected:
        scores: list[float] = []
        for position_index, position in enumerate(POSITIONS):
            p_true = float(record["probs"][position][record["digits"][position_index]])
            scores.append(-math.log(p_true) if p_true > 0.0 else math.inf)
        per_period_log_score[int(record["period"])] = float(np.mean(scores))

    pooled_probs = np.vstack(pooled_probs_parts) if pooled_probs_parts else np.zeros((0, N_CLASSES))
    pooled_actual = (
        np.concatenate(pooled_actual_parts) if pooled_actual_parts else np.zeros(0, dtype=np.int64)
    )

    used_periods = sorted({int(record["period"]) for record in selected})
    auto_cycle = f"{used_periods[0]}-{used_periods[-1]}" if used_periods else "empty"

    inference_valid = (dedup != "none") or not duplicate_periods
    pooled = summarize(pooled_probs, pooled_actual, n_bins=n_bins)
    pooled["inference_valid"] = bool(inference_valid)
    pooled["inference_note"] = (
        None
        if inference_valid
        else "PSEUDO_REPLICATION: 同期重复记录被计为独立观测，本口径仅作对照，不可用于统计推断"
    )

    post_draw = _post_draw_audit(raw_records, draws)
    if post_draw["available"] and post_draw["n"] > 0:
        warnings.append(
            "POST_DRAW_RECORDS: {total} 条记录的时间戳晚于该期开奖日"
            "（其中 {dup} 条属同期重复追加）".format(
                total=post_draw["n"], dup=post_draw["n_in_duplicate_clusters"]
            )
        )

    report: dict[str, Any] = {
        "module": __name__,
        "schema_version": "2.0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "cycle": cycle if cycle else auto_cycle,
        "dedup": dedup,
        "inference_valid": bool(inference_valid),
        "n_records_raw": len(raw_records),
        "n_periods_unique": len({int(record["period"]) for record in raw_records}),
        "n_records_used": len(selected),
        "n_periods": len(selected),
        "n_observations": int(pooled_actual.size),
        "positions": list(POSITIONS),
        "n_classes": N_CLASSES,
        "n_bins": int(n_bins),
        "duplicate_periods": duplicate_periods,
        "bit_identical_duplicates": bool(bit_identical_duplicates),
        "period_delta": _period_delta_stats(
            per_period_log_score,
            bootstrap_iterations=bootstrap_iterations,
            bootstrap_seed=bootstrap_seed,
        ),
        "post_draw_records": post_draw,
        "pooled": pooled,
        "per_position": per_position,
        "sources": {"history": None, "draws": None},
        "skipped": skipped,
        "warnings": warnings,
    }
    if with_shrink:
        # 仅在显式请求时附加，保证默认报告的字节内容与既有口径逐位一致。
        report["shrink"] = _shrink_block(selected)
    return report


# ---------------------------------------------------------------------------
# IO（只读加载 + CLI 落盘；纯函数区以外）
# ---------------------------------------------------------------------------


def load_history(path: str | Path) -> list[dict[str, Any]]:
    """从 JSON 文件加载预测历史。

    Args:
        path: ``prediction_history.json`` 路径。

    Returns:
        预测记录列表。

    Raises:
        ValueError: 顶层不是 list。
    """
    with open(Path(path), "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, list):
        raise ValueError(f"预测历史顶层应为 list，实际 {type(payload).__name__}")
    return [item for item in payload if isinstance(item, dict)]


def load_draws(path: str | Path) -> dict[int, dict[str, Any]]:
    """从 ``pl5_processed.csv`` 加载开奖数据。

    Args:
        path: 处理后数据 CSV 路径（需含 ``period`` 与 5 个位置列）。

    Returns:
        ``{期号(int): {"wan": d, ..., "ge": d, "date": "YYYY-MM-DD"}}``；
        CSV 无 ``date`` 列时不带 ``date`` 键（post-draw 审计将不可用）。

    Raises:
        ValueError: 缺少必需列或期号非法。
    """
    required = ("period", *POSITIONS)
    draws: dict[int, dict[str, Any]] = {}
    with open(Path(path), "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        missing = [name for name in required if name not in header]
        if missing:
            raise ValueError(f"CSV 缺少必需列: {missing}")
        for row in reader:
            raw_period = row.get("period")
            if raw_period is None or not str(raw_period).strip():
                continue
            try:
                period = _period_to_int(raw_period)
            except (TypeError, ValueError):
                continue
            digits: dict[str, int] = {}
            valid = True
            for position in POSITIONS:
                try:
                    digits[position] = int(str(row[position]).strip())
                except (TypeError, ValueError):
                    valid = False
                    break
            if not valid:
                continue
            draws[period] = digits | (
                {"date": str(row["date"]).strip()} if "date" in header else {}
            )
    return draws


def resolve_out_path(
    explicit: str | Path | None,
    cycle: str,
    out_dir: str | Path | None = None,
) -> Path:
    """解析输出文件路径（显式 ``--out`` > 环境变量目录 > 默认 ``logs/``）。

    Args:
        explicit: ``--out`` 传入的路径；非空时原样返回。
        cycle: 周期标签，用于默认文件名 ``scoring_<cycle>.json``。
        out_dir: 输出目录；``None`` 时依次读环境变量 :data:`OUT_DIR_ENV`、默认值。

    Returns:
        输出文件路径。
    """
    if explicit is not None and str(explicit).strip():
        return Path(str(explicit))
    if out_dir is not None and str(out_dir).strip():
        base = Path(str(out_dir))
    else:
        env_dir = os.environ.get(OUT_DIR_ENV, "").strip()
        base = Path(env_dir) if env_dir else Path(DEFAULT_OUT_DIR)
    return base / f"scoring_{cycle}.json"


def build_report(
    history_path: str | Path = DEFAULT_HISTORY,
    draws_path: str | Path = DEFAULT_DRAWS,
    n_bins: int = 10,
    cycle: str | None = None,
    dedup: str = DEFAULT_DEDUP,
    bootstrap_iterations: int = BOOTSTRAP_ITERATIONS,
    bootstrap_seed: int = BOOTSTRAP_SEED,
    with_shrink: bool = False,
) -> dict[str, Any]:
    """端到端构建评分报告（读取文件 → ``score_history``）。

    Args:
        history_path: 预测历史 JSON 路径。
        draws_path: 开奖数据 CSV 路径。
        n_bins: 分箱数。
        cycle: 周期标签（``None`` 时自动）。
        dedup: 期号去重模式（默认 ``first``）。
        bootstrap_iterations: 期级差分 bootstrap 次数。
        bootstrap_seed: bootstrap 随机种子。
        with_shrink: 是否附加 ``shrink`` 扩展块。

    Returns:
        评分报告字典。
    """
    history = load_history(history_path)
    draws = load_draws(draws_path)
    report = score_history(
        history,
        draws,
        n_bins=n_bins,
        cycle=cycle,
        dedup=dedup,
        bootstrap_iterations=bootstrap_iterations,
        bootstrap_seed=bootstrap_seed,
        with_shrink=with_shrink,
    )
    report["sources"] = {"history": str(history_path), "draws": str(draws_path)}
    return report


def _build_arg_parser() -> argparse.ArgumentParser:
    """构建 CLI 参数解析器。

    Returns:
        :class:`argparse.ArgumentParser` 实例。
    """
    parser = argparse.ArgumentParser(
        prog="python -m src.core.evaluation.strict_scoring",
        description="PL5 严格评分：对预测历史与开奖数据计算 log score / Brier / RPS / rank 直方图等指标。",
    )
    parser.add_argument("--history", default=DEFAULT_HISTORY, help="预测历史 JSON 路径")
    parser.add_argument("--draws", default=DEFAULT_DRAWS, help="处理后开奖数据 CSV 路径")
    parser.add_argument(
        "--out",
        default=None,
        help=f"输出 JSON 路径（默认 <{OUT_DIR_ENV} 或 logs>/scoring_<cycle>.json）",
    )
    parser.add_argument("--n-bins", type=int, default=10, help="Brier 分解 / ECE / PIT 分箱数")
    parser.add_argument("--cycle", default=None, help="周期标签（默认由期号区间自动生成）")
    parser.add_argument(
        "--dedup",
        choices=list(DEDUP_MODES),
        default=DEFAULT_DEDUP,
        help="期号去重模式：first 取首条（默认）/ last 取末条 / none 去重关闭（伪重复，仅供对照）",
    )
    parser.add_argument(
        "--bootstrap-iterations",
        type=int,
        default=BOOTSTRAP_ITERATIONS,
        help="期级差分 bootstrap 次数",
    )
    parser.add_argument(
        "--bootstrap-seed",
        type=int,
        default=BOOTSTRAP_SEED,
        help="期级差分 bootstrap 随机种子",
    )
    parser.add_argument("--quiet", action="store_true", help="不打印摘要")
    parser.add_argument(
        "--shrink",
        action="store_true",
        help="附加 shrink 扩展块（幂律收缩诊断：jensen_bias / conditional_gain / alpha_star）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：读取数据 → 计算 → 落盘 JSON，返回进程退出码。

    Args:
        argv: 参数列表；``None`` 时使用 ``sys.argv[1:]``。

    Returns:
        ``0`` 表示成功；``2`` 表示输入数据不存在或格式非法。
    """
    args = _build_arg_parser().parse_args(None if argv is None else list(argv))
    history_path = Path(args.history)
    draws_path = Path(args.draws)
    if not history_path.is_file():
        print(f"[strict_scoring] 找不到预测历史: {history_path}", file=sys.stderr, flush=True)
        return 2
    if not draws_path.is_file():
        print(f"[strict_scoring] 找不到开奖数据: {draws_path}", file=sys.stderr, flush=True)
        return 2

    try:
        report = build_report(
            history_path,
            draws_path,
            n_bins=args.n_bins,
            cycle=args.cycle,
            dedup=args.dedup,
            bootstrap_iterations=args.bootstrap_iterations,
            bootstrap_seed=args.bootstrap_seed,
            with_shrink=bool(args.shrink),
        )
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"[strict_scoring] 评分失败: {exc}", file=sys.stderr, flush=True)
        return 2

    out_path = resolve_out_path(args.out, str(report["cycle"]))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")

    if not args.quiet:
        pooled = report["pooled"]
        delta = report["period_delta"]
        template = (
            "[strict_scoring] dedup={dedup} records={raw}->{used} periods={periods} n_obs={obs}\n"
            "  mean_log_score={ls:.6f} (ln10={ref:.6f}, period delta={dmean:+.6f}"
            " t={dt:.4f} p={dp:.4g})\n"
            "  mean_brier={br:.6f} rank<=8={rk:.4f} rank1={r1:.4f}"
            " chi2={chi2:.3f} df={df} p={p:.4g}\n"
            "  dup_periods={dupg} dup_records={dupr} (extra {dupe})"
            " bit_identical={ident} post_draw={pd} inference_valid={valid}"
        )
        print(
            template.format(
                dedup=report["dedup"],
                raw=report["n_records_raw"],
                used=report["n_records_used"],
                periods=report["n_periods"],
                obs=report["n_observations"],
                ls=pooled["mean_log_score"],
                ref=delta["reference_value"],
                dmean=delta["mean"],
                dt=delta["t"],
                dp=delta["p_value"],
                br=pooled["mean_brier"],
                rk=pooled["rank_le_8_ratio"],
                r1=pooled["rank1_ratio"],
                chi2=pooled["chi2"],
                df=pooled["chi2_df"],
                p=pooled["p_value"],
                dupg=len(report["duplicate_periods"]),
                dupr=sum(report["duplicate_periods"].values()),
                dupe=sum(report["duplicate_periods"].values()) - len(report["duplicate_periods"]),
                ident=report["bit_identical_duplicates"],
                pd=report["post_draw_records"]["n"],
                valid=report["inference_valid"],
            ),
            flush=True,
        )
        for warning in report["warnings"]:
            print(f"  [warn] {warning}", flush=True)
        shrink = report.get("shrink")
        if shrink:
            block = shrink["pooled"]
            boot = shrink.get("bootstrap") or {}
            print(
                "  shrink[B={b:+.6f} O={o:+.6f} G={g:+.6f} gain_ratio={r:+.4f}"
                " alpha*={a:.2f} analytic={an:+.4f}"
                " CI=[{lo:+.4f},{hi:+.4f}]]".format(
                    b=block["jensen_bias"],
                    o=block["observed_excess"],
                    g=block["conditional_gain"],
                    r=block["gain_ratio"],
                    a=block["alpha_star"],
                    an=block["alpha_star_analytic"],
                    lo=boot.get("ci_low", float("nan")),
                    hi=boot.get("ci_high", float("nan")),
                ),
                flush=True,
            )
        print(f"[strict_scoring] 已写出: {out_path}", flush=True)
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
