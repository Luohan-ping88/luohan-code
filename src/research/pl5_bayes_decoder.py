#!/usr/bin/env python3
"""src/research/pl5_bayes_decoder.py

PL5 创新算法内核（2026-12-15）：分层经验贝叶斯收缩 + 共享预算联合解码。

定位
----
本模块是**纯数学内核**：只依赖 numpy 与标准库，不做文件 IO、不读配置、
不写日志、无隐式随机性（随机只来自显式 ``seed`` 的 bootstrap）。
因此它既可被单测直接验证，也可被实验脚本或生产链路按需调用，
而不会把研究代码的依赖带进主链。

四个方法件（推导见 ``deliverables/innovation-2026-12-15/theory.md``）
---------------------------------------------------------------
M1 分层 Dirichlet–多项经验贝叶斯（HD-EB）
    位置 i 的先验 ``α_i = κ · m``，``m`` 为跨位置汇总的数字边际（层级共享），
    ``κ`` 由 Dirichlet–多项**边际似然**极大化估计（网格 + 抛物线细化）。
    ``κ→0`` 退化为逐位置 MLE，``κ→∞`` 退化为「用池化边际覆盖全部位置」，
    后验均值 ``p_i = (n_i + κ m) / (N_i + κ)`` 是二者的凸组合（见 :func:`posterior_probs`）。

M2 共享预算联合解码
    * 命题 1（可分离目标）：若每位置基数 ``k_i`` 事先固定，则「期望命中位数」目标下
      逐位置 Top-k 最优（交换论证）。
    * 定理 1（共享预算下的期望命中数最优）：若只固定**总预算** ``K = Σ k_i``，
      则最优解不是「每位置各 k 个」，而是「取全体 (位置, 数字) 中概率最大的 K 个」，
      等价于一个公共阈值 ``τ``。见 :func:`global_threshold_selection`。
    * 定理 2（至少中 m 位目标）：``J_m`` 只依赖各位置被覆盖概率 ``a_i``，
      对 ``a`` 不是可加的，故最优分配一般**既不等于**逐位置等 k、**也不等于**阈值解。
      三分位、m=2、只多给一个数字时给出闭式判据（见 ``theory.md`` 定理 2），
      由 :func:`optimal_allocation` 做穷举求解与校验。

M3 和值倾斜（sum-tilt）
    ``p_model(s)`` = 各位置后验的卷积；``p̂_emp(s)`` = 训练窗和值经验分布；
    用 ``r(s) = p̂_emp(s)/p_model(s)`` 倾斜联合分布 ``q ∝ Π p_i(d_i) · r(Σd)``。
    标定恒等式 ``E_{p_model}[r(S)] = 1`` 给出自检；
    倾斜后的**位置边际**由 :func:`tilted_marginals` 用卷积精确算出（不需要枚举 10^5 注）。

M4 KL 门控
    统计量 ``T = Σ_i KL(p̂_i ‖ m)`` 的零分布由 M1 拟合的先验做参数化 bootstrap，
    给出 ``p = (1 + #{T_null ≥ T_obs}) / (1 + n_sim)``。语义沿用仓库既有约定：
    ``BELOW_GATE`` 只表示「未达准入门」，**不是**「判为噪声」。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterator, Sequence

import numpy as np

N_DIGITS = 10
POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
DEFAULT_ALPHA = 0.5  # Laplace 平滑（先验均值与 MLE 基线共用，保证可比）
EPS = 1e-12

VERDICT_EDGE = "EDGE_DETECTED"
VERDICT_BELOW_GATE = "BELOW_GATE"

__all__ = [
    "N_DIGITS",
    "POSITIONS",
    "HDirichletFit",
    "KappaFit",
    "ProfileKappaFit",
    "digit_sum_pmf",
    "dm_loglik",
    "empirical_sum_pmf",
    "fit_kappa",
    "fit_kappa_profile",
    "global_threshold_selection",
    "kl_div",
    "kl_gate",
    "laplace_probs",
    "objective_at_least",
    "optimal_allocation",
    "poisson_binomial_pmf",
    "pooled_prior_mean",
    "posterior_probs",
    "prob_at_least",
    "rank_digits",
    "selected_mass",
    "shrink_ratio",
    "tilted_marginals",
    "transfer_candidates",
    "tv_distance",
]


# ---------------------------------------------------------------------------
# 0. 输入校验
# ---------------------------------------------------------------------------


def _as_counts(counts: Any) -> np.ndarray:
    """把输入规范为 ``(n_positions, 10)`` 的非负计数矩阵。

    Args:
        counts: 计数矩阵，形状 ``(P, 10)``。

    Returns:
        ``float64`` 数组（形状 ``(P, 10)``）。

    Raises:
        ValueError: 形状不符、含负值或非有限值。
    """
    arr = np.asarray(counts, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[None, :]
    if arr.ndim != 2 or arr.shape[1] != N_DIGITS:
        raise ValueError(f"counts 形状应为 (P, {N_DIGITS})，实际 {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError("counts 含非有限值")
    if np.any(arr < 0):
        raise ValueError("counts 含负计数")
    return arr


def _as_probs(probs: Any) -> np.ndarray:
    """把输入规范为 ``(P, 10)`` 的概率矩阵（不做归一化，由调用方负责）。"""
    arr = np.asarray(probs, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[None, :]
    if arr.ndim != 2 or arr.shape[1] != N_DIGITS:
        raise ValueError(f"probs 形状应为 (P, {N_DIGITS})，实际 {arr.shape}")
    if not np.all(np.isfinite(arr)) or np.any(arr < 0):
        raise ValueError("probs 含负值或非有限值")
    return arr


# ---------------------------------------------------------------------------
# 1. M1 分层 Dirichlet–多项经验贝叶斯
# ---------------------------------------------------------------------------


def laplace_probs(counts: Any, alpha: float = DEFAULT_ALPHA) -> np.ndarray:
    """逐位置 Laplace（加 alpha）平滑频率 —— 基线用的位置边际 MLE。

    Args:
        counts: 计数矩阵 ``(P, 10)``。
        alpha: 平滑强度（每格加 ``alpha`` 个伪计数）。

    Returns:
        行和为 1 的概率矩阵 ``(P, 10)``。
    """
    arr = _as_counts(counts)
    num = arr + alpha
    return num / num.sum(axis=1, keepdims=True)


def pooled_prior_mean(counts: Any, alpha: float = DEFAULT_ALPHA) -> np.ndarray:
    """跨位置汇总的先验均值 ``m_d = (Σ_i n_id + alpha) / (Σ_i N_i + 10·alpha)``。

    这是层级模型的「共享均值」：位置之间共享数字全局偏好，差异只体现在
    各自的计数上。``m`` 是各位置频率的加权平均，因此 ``m`` 本身也是合法分布。

    Args:
        counts: 计数矩阵 ``(P, 10)``。
        alpha: 平滑强度。

    Returns:
        长度 10、和为 1 的数组。
    """
    arr = _as_counts(counts)
    total = arr.sum(axis=0) + alpha
    return total / total.sum()


def dm_loglik(counts: Any, prior_mean: Any, kappa: float) -> float:
    """Dirichlet–多项边际对数似然（各位置独立，共享 ``(κ, m)``）。

    ``log p(n_i | α = κ m) = log Γ(κ) − log Γ(κ + N_i)
        + Σ_d [log Γ(κ m_d + n_id) − log Γ(κ m_d)]``

    推导见 ``theory.md`` §1.2（对 ``p_i`` 积分掉 Dirichlet 先验即得多项系数之外的核）。

    Args:
        counts: 计数矩阵 ``(P, 10)``。
        prior_mean: 先验均值 ``m``（长度 10，和为 1）。
        kappa: 集中度参数 ``κ > 0``。

    Returns:
        边际对数似然（各位置求和）。
    """
    arr = _as_counts(counts)
    m = np.asarray(prior_mean, dtype=np.float64)
    if m.shape != (N_DIGITS,):
        raise ValueError(f"prior_mean 长度应为 {N_DIGITS}，实际 {m.shape}")
    if not kappa > 0:
        raise ValueError(f"kappa 必须为正，实际 {kappa}")
    m = m / m.sum()
    alpha = kappa * m
    const = math.lgamma(kappa)
    ll = 0.0
    for row in arr:
        n_i = float(row.sum())
        ll += const - math.lgamma(kappa + n_i)
        for d in range(N_DIGITS):
            a_d = float(alpha[d])
            ll += math.lgamma(a_d + float(row[d])) - math.lgamma(a_d)
    return float(ll)


@dataclass(frozen=True)
class KappaFit:
    """``κ`` 的边际似然估计结果。"""

    kappa: float
    loglik: float
    grid: np.ndarray
    logliks: np.ndarray
    refined: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "kappa": float(self.kappa),
            "loglik": float(self.loglik),
            "refined": bool(self.refined),
            "grid_size": int(self.grid.size),
            "grid_log10_min": float(math.log10(self.grid[0])),
            "grid_log10_max": float(math.log10(self.grid[-1])),
        }


def fit_kappa(
    counts: Any,
    prior_mean: Any | None = None,
    lo: float = 1e-3,
    hi: float = 1e5,
    n_grid: int = 161,
    alpha: float = DEFAULT_ALPHA,
) -> KappaFit:
    """用边际似然极大化估计集中度 ``κ``（对数网格 + 三点抛物线细化）。

    为什么用边际似然而不是「调参搜最优 log-loss」：``κ`` 是**先验的**超参，
    边际似然只用训练窗计数即可定出，不需要在预测目标上做交叉验证，
    因此不会把测试期信息漏进 ``κ``（见 ``theory.md`` §1.3）。

    Args:
        counts: 计数矩阵 ``(P, 10)``。
        prior_mean: 先验均值 ``m``；``None`` 时用 :func:`pooled_prior_mean`。
        lo: ``κ`` 搜索下界（必须 > 0）。
        hi: ``κ`` 搜索上界。
        n_grid: 对数网格点数。
        alpha: 计算 ``prior_mean`` 时的平滑强度（仅在 ``prior_mean is None`` 时生效）。

    Returns:
        :class:`KappaFit`；``refined`` 表示抛物线细化是否被采纳。
    """
    arr = _as_counts(counts)
    m = pooled_prior_mean(arr, alpha) if prior_mean is None else np.asarray(prior_mean, float)
    grid = np.logspace(math.log10(lo), math.log10(hi), int(n_grid))
    logliks = np.array([dm_loglik(arr, m, float(k)) for k in grid])
    best = int(np.argmax(logliks))

    kappa = float(grid[best])
    refined = False
    if 0 < best < grid.size - 1:
        x = np.log(grid[best - 1 : best + 2])
        y = logliks[best - 1 : best + 2]
        denom = y[0] - 2.0 * y[1] + y[2]
        if denom < 0:  # 凹（极大）才细化
            step = x[1] - x[0]
            vertex = x[1] + step * (y[0] - y[2]) / (2.0 * denom)
            apex = float(np.exp(vertex))
            if lo < apex < hi and dm_loglik(arr, m, apex) >= logliks[best]:
                kappa = apex
                refined = True
    return KappaFit(
        kappa=kappa,
        loglik=float(dm_loglik(arr, m, kappa)),
        grid=grid,
        logliks=logliks,
        refined=refined,
    )


@dataclass(frozen=True)
class ProfileKappaFit:
    """``κ`` 的**无固定上界**剖面似然估计（2026-12-16 改进）。

    与 :class:`KappaFit` 的差别：不再把 ``1e5`` 当作硬上界，而是
        * 在很宽的 ``log10 κ ∈ [log_lo, log_hi]`` 上求极大；
        * 用**似然比区间**（``loglik ≥ max − 0.5χ²_{1,level}``）给出区间；
        * 若极大落在搜索区间右端，显式标记 ``censored_upper=True``——
          意思是「数据希望 κ 更大（更强收缩）」，而不是「κ 恰为 1e5」。
    """

    kappa: float
    loglik: float
    ci_lo: float
    ci_hi: float
    censored_upper: bool
    censored_lower: bool
    threshold_drop: float
    n_evals: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "kappa": float(self.kappa),
            "loglik": float(self.loglik),
            "ci_lo": float(self.ci_lo),
            "ci_hi": float(self.ci_hi),
            "censored_upper": bool(self.censored_upper),
            "censored_lower": bool(self.censored_lower),
            "threshold_drop": float(self.threshold_drop),
            "n_evals": int(self.n_evals),
        }


def fit_kappa_profile(
    counts: Any,
    prior_mean: Any | None = None,
    alpha: float = DEFAULT_ALPHA,
    log_lo: float = -8.0,
    log_hi: float = 8.0,
    n_grid: int = 81,
    level: float = 0.95,
) -> ProfileKappaFit:
    """``κ`` 的剖面似然估计 + 似然比区间（不设固定上界）。

    为什么必须放弃固定上界：在「位置之间无差异」（i.i.d. 均匀）的数据上，边际似然
    关于 ``κ`` **单调递增**，任何有限上界都会被顶到边界，从而把「越收缩越好」误读成
    「κ 恰为此值」。本函数把这一点**显式化**为 ``censored_upper`` 标记 + 下界很大的
    区间，调用方据此得到正确语义：数据支持「退化为池化边际」。

    Args:
        counts: 计数矩阵 ``(P, 10)``。
        prior_mean: 先验均值 ``m``；``None`` 时用 :func:`pooled_prior_mean`。
        alpha: 计算 ``prior_mean`` 时的平滑强度。
        log_lo: ``log10 κ`` 搜索下界。
        log_hi: ``log10 κ`` 搜索上界。
        n_grid: 对数网格点数。
        level: 似然比区间的置信水平（仅支持 0.95/0.99）。

    Returns:
        :class:`ProfileKappaFit`。
    """
    arr = _as_counts(counts)
    m = pooled_prior_mean(arr, alpha) if prior_mean is None else np.asarray(prior_mean, float)
    m = m / m.sum()
    if not log_lo < log_hi:
        raise ValueError(f"log_lo 必须小于 log_hi，实际 {log_lo} ≥ {log_hi}")
    drop_table = {0.95: 1.920729410347062, 0.99: 3.317340663525814}
    key = round(float(level), 2)
    if key not in drop_table:
        raise ValueError(f"level 仅支持 0.95/0.99，实际 {level}")
    drop = drop_table[key]

    logs = np.linspace(float(log_lo), float(log_hi), int(n_grid))
    logliks = np.array([dm_loglik(arr, m, float(10.0**x)) for x in logs])
    best = int(np.argmax(logliks))

    # 三点抛物线细化（与 fit_kappa 同法，但作用在 log10 κ 上）
    best_log = float(logs[best])
    if 0 < best < logs.size - 1:
        x3 = logs[best - 1 : best + 2]
        y3 = logliks[best - 1 : best + 2]
        denom = y3[0] - 2.0 * y3[1] + y3[2]
        if denom < 0:
            step = x3[1] - x3[0]
            vertex = x3[1] + step * (y3[0] - y3[2]) / (2.0 * denom)
            if logs[best - 1] < vertex < logs[best + 1]:
                cand = float(10.0**vertex)
                if dm_loglik(arr, m, cand) >= logliks[best]:
                    best_log = vertex
    kappa = float(10.0**best_log)
    peak = float(dm_loglik(arr, m, kappa))
    target = peak - drop

    def _cross(direction: int) -> float:
        """从极大点向外找 ``loglik`` 跌破 ``target`` 的位置，再二分细化到 ~1e-12 级。"""
        idx = best
        while 0 <= idx + direction < logs.size:
            nxt = idx + direction
            if logliks[nxt] <= target:
                above, below = float(logs[idx]), float(logs[nxt])
                for _ in range(50):
                    mid = 0.5 * (above + below)
                    if dm_loglik(arr, m, float(10.0**mid)) > target:
                        above = mid
                    else:
                        below = mid
                return float(10.0**above)
            idx = nxt
        return float(10.0 ** logs[0 if direction < 0 else -1])

    ci_lo = _cross(-1)
    ci_hi = _cross(+1)
    # 截断判据：极大点落在边界，**或**边界处的 loglik 仍在区间阈值之内
    # （后者对应「似然已进入平台区」，在纯 float64 下 argmax 会随噪声跳动）
    censored_upper = bool(best == logs.size - 1 or (peak - logliks[-1]) < drop)
    censored_lower = bool(best == 0 or (peak - logliks[0]) < drop)
    return ProfileKappaFit(
        kappa=kappa,
        loglik=peak,
        ci_lo=ci_lo,
        ci_hi=ci_hi,
        censored_upper=censored_upper,
        censored_lower=censored_lower,
        threshold_drop=drop,
        n_evals=int(logs.size),
    )


@dataclass(frozen=True)
class HDirichletFit:
    """分层 Dirichlet 后验（后验均值 / 集中度 / 先验均值 / 观测计数）。"""

    probs: np.ndarray  # (P, 10) 后验均值
    kappa: float
    prior_mean: np.ndarray  # (10,) 共享先验均值
    counts: np.ndarray  # (P, 10) 拟合所用计数
    alpha: float

    @property
    def n_obs(self) -> np.ndarray:
        return self.counts.sum(axis=1)

    def rank_digits(self, k: int = 8) -> np.ndarray:
        return rank_digits(self.probs, k)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kappa": float(self.kappa),
            "alpha": float(self.alpha),
            "n_obs": [float(x) for x in self.n_obs],
            "prior_mean": [float(x) for x in self.prior_mean],
            "probs": [[float(x) for x in row] for row in self.probs],
        }


def posterior_probs(
    counts: Any,
    prior_mean: Any | None = None,
    kappa: float | None = None,
    alpha: float = DEFAULT_ALPHA,
) -> HDirichletFit:
    """分层 Dirichlet 后验均值 ``p_i(d) = (n_id + κ m_d) / (N_i + κ)``。

    极限性质（``theory.md`` 命题 2）：
        * ``κ → 0``：退化为逐位置 Laplace-MLE；
        * ``κ → ∞``：所有位置退化为同一池化边际 ``m``；
        * 对任意 ``κ``，``p_i`` 是「位置自身频率」与 ``m`` 的凸组合，权重 ``N_i/(N_i+κ)``。

    Args:
        counts: 计数矩阵 ``(P, 10)``。
        prior_mean: 共享先验均值；``None`` 时用 :func:`pooled_prior_mean`。
        kappa: 集中度；``None`` 时用 :func:`fit_kappa` 的边际似然估计。
        alpha: 计算 ``prior_mean`` 时的平滑强度。

    Returns:
        :class:`HDirichletFit`。
    """
    arr = _as_counts(counts)
    m = pooled_prior_mean(arr, alpha) if prior_mean is None else np.asarray(prior_mean, float)
    m = m / m.sum()
    k = float(fit_kappa(arr, m, alpha=alpha).kappa if kappa is None else kappa)
    if not k > 0:
        raise ValueError(f"kappa 必须为正，实际 {k}")
    num = arr + k * m[None, :]
    probs = num / num.sum(axis=1, keepdims=True)
    return HDirichletFit(probs=probs, kappa=k, prior_mean=m, counts=arr, alpha=alpha)


# ---------------------------------------------------------------------------
# 2. M2 联合解码：排序、可分离最优、共享预算最优
# ---------------------------------------------------------------------------


def rank_digits(probs: Any, k: int = 8) -> np.ndarray:
    """逐位置取 Top-k 数字，**平局按数字升序**（确定性，便于复现）。

    Args:
        probs: 概率矩阵 ``(P, 10)``。
        k: 每个位置取的个数（``1..10``）。

    Returns:
        形状 ``(P, k)`` 的数字索引数组。
    """
    arr = _as_probs(probs)
    kk = int(k)
    if not 1 <= kk <= N_DIGITS:
        raise ValueError(f"k 必须在 [1, {N_DIGITS}]，实际 {k}")
    digits = np.arange(N_DIGITS)
    out = np.empty((arr.shape[0], kk), dtype=np.int64)
    for i, row in enumerate(arr):
        out[i] = np.lexsort((digits, -row))[:kk]
    return out


def selected_mass(probs: Any, k: int = 8) -> np.ndarray:
    """每位置 Top-k 覆盖的概率质量 ``a_i = Σ_{d∈Top-k(i)} p_i(d)``。"""
    arr = _as_probs(probs)
    order = np.sort(arr, axis=1)[:, ::-1]
    return np.cumsum(order, axis=1)[:, int(k) - 1]


def global_threshold_selection(probs: Any, budget: int) -> tuple[np.ndarray, float, float]:
    """定理 1：固定总预算 ``K`` 时，取全体 (位置, 数字) 中概率最大的 K 个。

    返回的分配 ``k_i`` 与公共阈值 ``τ`` 满足 ``k_i = #{d : p_i(d) ≥ τ}``
    （并列时按 (概率降序, 位置序, 数字序) 稳定截断，故 ``Σ k_i = K`` 恒成立）。

    Args:
        probs: 概率矩阵 ``(P, 10)``。
        budget: 总预算 ``K``（``P ≤ K ≤ P·10``）。

    Returns:
        ``(allocation, threshold, covered_mass_sum)``：
        ``allocation`` 为 ``(P,)`` 整数分配；``threshold`` 为第 ``K`` 大权重的取值；
        ``covered_mass_sum`` 为 ``Σ_i a_i``（即期望命中位数）。

    Raises:
        ValueError: 预算越界。
    """
    arr = _as_probs(probs)
    n_pos = arr.shape[0]
    kk = int(budget)
    if not n_pos <= kk <= n_pos * N_DIGITS:
        raise ValueError(f"budget 必须在 [{n_pos}, {n_pos * N_DIGITS}]，实际 {budget}")

    flat = arr.reshape(-1)
    # 稳定排序：先按 (位置, 数字) 自然序，再按概率降序（lexsort 最后一键为主键）
    idx = np.arange(flat.size)
    order = np.lexsort((idx, -flat))
    chosen = order[:kk]
    pos_idx, _ = np.unravel_index(chosen, arr.shape)
    allocation = np.bincount(pos_idx, minlength=n_pos).astype(np.int64)
    threshold = float(flat[order[kk - 1]])
    mass = float(
        sum(float(np.sort(arr[i])[::-1][: allocation[i]].sum()) for i in range(n_pos))
    )
    return allocation, threshold, mass


def poisson_binomial_pmf(p: Sequence[float]) -> np.ndarray:
    """Poisson–二项分布 ``P(Σ Bernoulli(p_i) = j)``，``j = 0..len(p)``。

    用 O(n²) 动态规划精确计算（n=5，无需近似）。

    Args:
        p: 各独立伯努利的成功概率（``0..1``）。

    Returns:
        长度 ``len(p) + 1`` 的概率数组。
    """
    probs = np.asarray(p, dtype=np.float64).reshape(-1)
    if np.any(probs < 0) or np.any(probs > 1):
        raise ValueError("伯努利概率必须落在 [0, 1]")
    pmf = np.zeros(probs.size + 1)
    pmf[0] = 1.0
    for j, pj in enumerate(probs):
        # 逆序就地更新：P(k 次) ← P(k)·(1-p) + P(k-1)·p
        pmf[1 : j + 2] = pmf[1 : j + 2] * (1.0 - pj) + pmf[0 : j + 1] * pj
        pmf[0] *= 1.0 - pj
    return pmf


def prob_at_least(p: Sequence[float], m: int) -> float:
    """「至少中 m 位」概率 ``P(Σ Bernoulli(p_i) ≥ m)``。"""
    pmf = poisson_binomial_pmf(p)
    n = pmf.size - 1
    if not 1 <= int(m) <= n:
        raise ValueError(f"m 越界: {m}（合法区间 [1, {n}]）")
    return float(pmf[int(m) :].sum())


def _at_least_from_masses(masses: np.ndarray, m: int) -> np.ndarray:
    """向量化 Poisson–二项尾概率：输入 ``(n, P)`` 覆盖率，返回 ``(n,)`` 的 ``P(≥m)``。"""
    n, n_pos = masses.shape
    pmf = np.zeros((n, n_pos + 1))
    pmf[:, 0] = 1.0
    for j in range(n_pos):
        pj = masses[:, j][:, None]
        new = np.zeros_like(pmf)
        # 只更新 1..j+1（新增一次命中的转移），第 0 项单独处理；
        # 两者区间不重叠，避免「先写 1..j+1 再被 0..j 覆盖」的原地更新错误。
        new[:, 1 : j + 2] = pmf[:, 1 : j + 2] * (1.0 - pj) + pmf[:, 0 : j + 1] * pj
        new[:, 0:1] = pmf[:, 0:1] * (1.0 - pj)
        pmf = new
    return pmf[:, int(m) :].sum(axis=1)


def _cum_mass_table(probs: np.ndarray) -> np.ndarray:
    """``table[i, k] = Top-k 覆盖质量``，``k=0..10``（第 0 列为 0）。"""
    order = np.sort(probs, axis=1)[:, ::-1]
    return np.concatenate([np.zeros((order.shape[0], 1)), np.cumsum(order, axis=1)], axis=1)


def objective_at_least(probs: Any, allocation: Sequence[int], m: int) -> float:
    """给定各位置分配 ``k_i``，返回「至少中 m 位」的精确概率。

    Args:
        probs: 概率矩阵 ``(P, 10)``。
        allocation: 各位置取的数字个数 ``k_i``（``1..10``）。
        m: 至少命中的位数。

    Returns:
        ``P(#{i : y_i ∈ Top-k_i(i)} ≥ m)``。
    """
    arr = _as_probs(probs)
    alloc = np.asarray(allocation, dtype=np.int64).reshape(-1)
    if alloc.size != arr.shape[0]:
        raise ValueError(f"allocation 长度应为 {arr.shape[0]}，实际 {alloc.size}")
    if np.any(alloc < 1) or np.any(alloc > N_DIGITS):
        raise ValueError(f"allocation 元素必须在 [1, {N_DIGITS}]")
    table = _cum_mass_table(arr)
    masses = table[np.arange(arr.shape[0]), alloc]
    return float(_at_least_from_masses(masses[None, :], m)[0])


def _iter_allocations(n_positions: int, budget: int, lo: int, hi: int) -> Iterator[tuple[int, ...]]:
    """枚举 ``Σ k_i = budget`` 且 ``lo ≤ k_i ≤ hi`` 的整数分配。"""
    if n_positions == 1:
        if lo <= budget <= hi:
            yield (budget,)
        return
    for k in range(lo, hi + 1):
        rest = budget - k
        if rest < lo * (n_positions - 1) or rest > hi * (n_positions - 1):
            continue
        for tail in _iter_allocations(n_positions - 1, rest, lo, hi):
            yield (k, *tail)


def transfer_candidates(
    probs: Any, budget: int, max_delta: int = 4
) -> tuple[np.ndarray, list[tuple[int, ...]]]:
    """小规模候选族：等分配 + 「从最弱位置向最强位置转移 d 个数字」。

    与 :func:`optimal_allocation` 的穷举解不同，本函数只给出 O(max_delta) 个候选，
    用于在**每期都要解码**的场景里替代穷举（穷举的候选数随预算组合爆炸）。

    Args:
        probs: 概率矩阵 ``(P, 10)``。
        budget: 总预算。
        max_delta: 最大转移量。

    Returns:
        ``(candidates, labels)``：``candidates`` 形状 ``(n_cand, P)``；
        ``labels`` 为对应的人类可读标签列表。
    """
    arr = _as_probs(probs)
    n_pos = arr.shape[0]
    base = budget // n_pos
    if base * n_pos != budget:
        raise ValueError(f"budget={budget} 无法在 {n_pos} 个位置上均分")
    strong = int(np.argmax(arr[:, 0]))  # Top-1 概率最高的位置
    weak = int(np.argmin(arr[:, 0]))  # Top-1 概率最低的位置
    rows: list[tuple[int, ...]] = [tuple([base] * n_pos)]
    labels: list[tuple[int, ...]] = [tuple([base] * n_pos)]
    for d in range(1, int(max_delta) + 1):
        if base - d < 1 or base + d > N_DIGITS or strong == weak:
            break
        row = [base] * n_pos
        row[strong] += d
        row[weak] -= d
        rows.append(tuple(row))
        labels.append(tuple(row))
    return np.asarray(rows, dtype=np.int64), labels


def optimal_allocation(
    probs: Any,
    m: int = 2,
    budget: int | None = None,
    lo: int = 1,
    hi: int = N_DIGITS,
    max_candidates: int = 400_000,
) -> dict[str, Any]:
    """定理 2：穷举求「至少中 m 位」目标下的最优分配。

    ``J_m`` 只依赖覆盖率 ``a_i``，不可加；本函数枚举全部满足
    ``Σ k_i = budget``、``lo ≤ k_i ≤ hi`` 的分配，用向量化 Poisson–二项算精确 ``J_m``。

    Args:
        probs: 概率矩阵 ``(P, 10)``。
        m: 至少命中的位数。
        budget: 总预算；``None`` 时取 ``P * 8``（与生产 Top-8 口径等价的总预算）。
        lo: 单位置最少数字个数。
        hi: 单位置最多数字个数。
        max_candidates: 候选上限，超过则拒绝（避免组合爆炸拖垮调用方）。

    Returns:
        字典：``allocation`` / ``value`` / ``n_candidates`` / ``equal_value`` /
        ``threshold_value`` / ``threshold_allocation`` / ``gain_vs_equal`` /
        ``is_equal_allocation_optimal``。

    Raises:
        ValueError: 参数越界或候选数超过 ``max_candidates``。
    """
    arr = _as_probs(probs)
    n_pos = arr.shape[0]
    total = n_pos * 8 if budget is None else int(budget)
    if not 1 <= int(lo) <= int(hi) <= N_DIGITS:
        raise ValueError(f"lo/hi 必须满足 1 ≤ lo ≤ hi ≤ {N_DIGITS}，实际 lo={lo}, hi={hi}")
    if total < lo * n_pos or total > hi * n_pos:
        raise ValueError(f"budget 与 lo/hi 不相容: budget={total}, lo={lo}, hi={hi}")

    allocs = np.asarray(list(_iter_allocations(n_pos, total, int(lo), int(hi))), dtype=np.int64)
    if allocs.size == 0:
        raise ValueError("无可行分配")
    if allocs.shape[0] > max_candidates:
        raise ValueError(f"候选数 {allocs.shape[0]} 超过上限 {max_candidates}")

    table = _cum_mass_table(arr)
    masses = table[np.arange(n_pos)[None, :], allocs]
    values = _at_least_from_masses(masses, int(m))
    best = int(np.argmax(values))
    best_alloc = tuple(int(x) for x in allocs[best])

    equal_alloc = tuple([total // n_pos] * n_pos) if total % n_pos == 0 else None
    equal_value = (
        objective_at_least(arr, equal_alloc, int(m)) if equal_alloc is not None else float("nan")
    )
    thr_alloc, _thr, _mass = global_threshold_selection(arr, total)
    thr_in_bounds = bool(np.all(thr_alloc >= int(lo)) and np.all(thr_alloc <= int(hi)))
    return {
        "allocation": best_alloc,
        "value": float(values[best]),
        "n_candidates": int(allocs.shape[0]),
        "equal_allocation": equal_alloc,
        "equal_value": float(equal_value),
        "threshold_allocation": tuple(int(x) for x in thr_alloc),
        "threshold_value": objective_at_least(arr, thr_alloc, int(m)) if thr_in_bounds else None,
        "threshold_in_bounds": thr_in_bounds,
        "gain_vs_equal": float(values[best] - equal_value) if equal_alloc is not None else None,
        "is_equal_allocation_optimal": bool(equal_alloc is not None and best_alloc == equal_alloc),
    }


# ---------------------------------------------------------------------------
# 3. M3 和值倾斜
# ---------------------------------------------------------------------------


def digit_sum_pmf(probs: Any) -> np.ndarray:
    """五个位置独立的条件下，和值 ``S = Σ d_i`` 的精确分布（卷积，长度 46）。"""
    arr = _as_probs(probs)
    pmf = np.array([1.0])
    for row in arr:
        pmf = np.convolve(pmf, row)
    return pmf[: arr.shape[0] * (N_DIGITS - 1) + 1]


def empirical_sum_pmf(draws: Any) -> np.ndarray:
    """经验样本的和值分布（长度 46，零填充）。

    Args:
        draws: 开奖矩阵 ``(n, P)``，元素为 0..9 的整数。

    Returns:
        长度 46、和为 1 的数组。
    """
    arr = np.asarray(draws, dtype=np.int64)
    if arr.ndim != 2 or arr.shape[1] != len(POSITIONS):
        raise ValueError(f"draws 形状应为 (n, {len(POSITIONS)})，实际 {arr.shape}")
    sums = arr.sum(axis=1)
    out = np.bincount(sums, minlength=len(POSITIONS) * (N_DIGITS - 1) + 1).astype(np.float64)
    return out / max(out.sum(), 1.0)


def shrink_ratio(emp_sum: Any, model_sum: Any, lam: float = 1.0, floor: float = 1e-6) -> np.ndarray:
    """和值比 ``r_λ(s) = 1 + λ·(p̂_emp(s)/p_model(s) − 1)``，并截断为非负。

    ``λ=0`` ⇒ 恒为 1（不倾斜）；``λ=1`` ⇒ 完整经验比。
    截断会破坏 ``E_{p_model}[r]=1``，故 :func:`tilted_marginals` 会在返回时给出
    实际的归一化常数，供调用方检查偏移量（见 ``theory.md`` §3.2）。

    Args:
        emp_sum: 经验（平滑后）和值分布，长度 46。
        model_sum: 模型和值分布，长度 46。
        lam: 收缩强度 ``λ ∈ [0, 1]``。
        floor: 分母下限，避免除零。

    Returns:
        长度与输入一致的非负比向量。
    """
    emp = np.asarray(emp_sum, dtype=np.float64)
    mod = np.asarray(model_sum, dtype=np.float64)
    if emp.shape != mod.shape:
        raise ValueError(f"形状不一致: {emp.shape} vs {mod.shape}")
    if not 0.0 <= float(lam) <= 1.0:
        raise ValueError(f"lam 必须在 [0, 1]，实际 {lam}")
    ratio = 1.0 + float(lam) * (emp / np.maximum(mod, floor) - 1.0)
    return np.maximum(ratio, 0.0)


def tilted_marginals(
    probs: Any, ratio: Any
) -> tuple[np.ndarray, np.ndarray, float]:
    """计算倾斜联合分布 ``q ∝ Π p_i(d_i)·r(Σd)`` 的**位置边际**（精确，不枚举 10^5 注）。

    对位置 ``i``：``q_i(d) ∝ p_i(d) · Σ_t R_i(t)·r(d+t)``，其中 ``R_i`` 是其余四个位置
    的和值卷积。标定恒等式保证五个位置的归一化常数相同且等于 ``E_{p_model}[r(S)]``；
    本函数把它一并返回，便于调用方做自检（见 ``theory.md`` 命题 3）。

    Args:
        probs: 概率矩阵 ``(P, 10)``。
        ratio: 和值比向量 ``r(s)``，长度 ``P·9 + 1``。

    Returns:
        ``(marginals, per_position_z, z_common)``：
        ``marginals`` 形状 ``(P, 10)`` 且行和为 1；
        ``per_position_z`` 为各位置的未归一化质量；``z_common`` 为其均值。
    """
    arr = _as_probs(probs)
    r = np.asarray(ratio, dtype=np.float64).reshape(-1)
    n_pos = arr.shape[0]
    expected_len = n_pos * (N_DIGITS - 1) + 1
    if r.size != expected_len:
        raise ValueError(f"ratio 长度应为 {expected_len}，实际 {r.size}")

    out = np.zeros_like(arr)
    zs = np.zeros(n_pos)
    for i in range(n_pos):
        others = np.delete(arr, i, axis=0)
        pmf = np.array([1.0])
        for row in others:
            pmf = np.convolve(pmf, row)
        weights = np.array(
            [float(np.dot(pmf, r[d : d + pmf.size])) for d in range(N_DIGITS)]
        )
        out[i] = arr[i] * weights
        zs[i] = out[i].sum()
    total = float(zs.mean())
    if total <= 0:
        raise ValueError("倾斜后总质量非正，检查 ratio 是否全为 0")
    for i in range(n_pos):
        out[i] = out[i] / zs[i] if zs[i] > 0 else arr[i]
    return out, zs, total


def tv_distance(p: Any, q: Any) -> float:
    """全变差距离 ``0.5·Σ|p − q|``。"""
    a = np.asarray(p, dtype=np.float64).reshape(-1)
    b = np.asarray(q, dtype=np.float64).reshape(-1)
    if a.size != b.size:
        raise ValueError(f"长度不一致: {a.size} vs {b.size}")
    return float(0.5 * np.abs(a - b).sum())


# ---------------------------------------------------------------------------
# 4. M4 KL 门控
# ---------------------------------------------------------------------------


def kl_div(p: Any, q: Any) -> float:
    """离散 KL 散度 ``Σ p·log(p/q)``（``p=0`` 的项按 0 计）。"""
    a = np.asarray(p, dtype=np.float64).reshape(-1)
    b = np.asarray(q, dtype=np.float64).reshape(-1)
    if a.size != b.size:
        raise ValueError(f"长度不一致: {a.size} vs {b.size}")
    if np.any(b < 0) or np.any(a < 0):
        raise ValueError("KL 的输入必须非负")
    mask = a > EPS
    if np.any(b[mask] <= EPS):
        return float("inf")
    return float(np.sum(a[mask] * np.log(a[mask] / b[mask])))


def position_kl_statistic(counts: Any, prior_mean: Any) -> float:
    """门控统计量 ``T = Σ_i KL(p̂_i ‖ m)``；``p̂_i`` 为位置经验频率。"""
    arr = _as_counts(counts)
    m = np.asarray(prior_mean, dtype=np.float64)
    m = m / m.sum()
    total = 0.0
    for row in arr:
        n_i = float(row.sum())
        if n_i <= 0:
            continue
        total += kl_div(row / n_i, m)
    return float(total)


def kl_gate(
    counts: Any,
    prior_mean: Any | None = None,
    kappa: float | None = None,
    n_sim: int = 2000,
    seed: int = 20261215,
    alpha_level: float = 0.05,
    alpha: float = DEFAULT_ALPHA,
    null_model: str = "pooled",
) -> dict[str, Any]:
    """KL 门控：检验「位置数字分布是否偏离池化边际 ``m``」。

    统计量 ``T = Σ_i KL(p̂_i ‖ m)``，零分布由参数化 bootstrap 给出，
    ``p = (1 + #{T_null ≥ T_obs}) / (1 + n_sim)``。

    两种零模型（**这一点决定了功效**）：
        * ``"pooled"``（默认）：``n_i ~ Multinomial(N_i, m)``。检验的是
          「各位置是否只是同一分布 ``m`` 的独立抽样」——即**位置异质性**。
          这是预测真正关心的假设，功效最高。
        * ``"hierarchical"``：``p_i ~ Dir(κ m)``、``n_i ~ Multinomial(N_i, p_i)``，
          且 ``κ`` 由同一批数据估计。此时零模型会把位置异质性**吸收进 κ**，
          等价于「拟合后残差是否还大」的 GOF 检验，功效显著更低
          （实测：强位置偏置的合成数据上 ``pooled`` 判 EDGE、``hierarchical`` 判 BELOW_GATE）。
          仅在需要「扣除随机效应后还剩多少结构」时使用。

    语义沿用仓库既有约定：``BELOW_GATE`` 只表示**未达准入门**，不表示「判为噪声」；
    也不得用于回溯否决局部模式（见 ``src/core/adaptive/signal_gate.py`` 的模块注释）。

    Args:
        counts: 计数矩阵 ``(P, 10)``。
        prior_mean: 池化先验均值；``None`` 时由计数估计。
        kappa: 集中度（仅 ``null_model="hierarchical"`` 生效）；``None`` 时由边际似然估计。
        n_sim: bootstrap 次数。
        seed: 随机种子（固定以保证可复现）。
        alpha_level: 名义显著性水平。
        alpha: 估计 ``prior_mean`` 时的平滑强度。
        null_model: ``"pooled"``（默认）或 ``"hierarchical"``。

    Returns:
        字典：``p_value`` / ``observed`` / ``null_mean`` / ``null_q95`` /
        ``edge_detected`` / ``verdict`` / ``null_model`` / ``kappa`` / ``n_sim`` / ``seed``。

    Raises:
        ValueError: ``null_model`` 不受支持。
    """
    if null_model not in ("pooled", "hierarchical"):
        raise ValueError(f"null_model 必须是 pooled/hierarchical，实际 {null_model!r}")
    arr = _as_counts(counts)
    m = pooled_prior_mean(arr, alpha) if prior_mean is None else np.asarray(prior_mean, float)
    m = m / m.sum()
    k = float(fit_kappa(arr, m, alpha=alpha).kappa if kappa is None else kappa)
    if null_model == "hierarchical" and not k > 0:
        raise ValueError(f"kappa 必须为正，实际 {k}")

    observed = position_kl_statistic(arr, m)
    n_obs = arr.sum(axis=1).astype(np.int64)
    rng = np.random.default_rng(int(seed))
    null = np.empty(int(n_sim))
    for b in range(int(n_sim)):
        sim_counts = np.empty_like(arr)
        for i in range(arr.shape[0]):
            p_i = rng.dirichlet(k * m) if null_model == "hierarchical" else m
            sim_counts[i] = rng.multinomial(int(n_obs[i]), p_i)
        null[b] = position_kl_statistic(sim_counts, m)
    ge = int(np.sum(null >= observed))
    p_value = (1.0 + ge) / (1.0 + float(n_sim))
    return {
        "p_value": float(p_value),
        "observed": float(observed),
        "null_mean": float(null.mean()),
        "null_q95": float(np.quantile(null, 0.95)),
        "edge_detected": bool(p_value < float(alpha_level)),
        "verdict": VERDICT_EDGE if p_value < float(alpha_level) else VERDICT_BELOW_GATE,
        "null_model": null_model,
        "kappa": k if null_model == "hierarchical" else None,
        "n_sim": int(n_sim),
        "seed": int(seed),
        "alpha_level": float(alpha_level),
        "n_obs_total": float(n_obs.sum()),
    }
