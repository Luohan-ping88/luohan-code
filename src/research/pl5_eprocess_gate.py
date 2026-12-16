#!/usr/bin/env python3
"""src/research/pl5_eprocess_gate.py

PL5 创新算法内核（2026-12-16）：**任意时刻有效（anytime-valid）序贯证据门控**。

问题
----
PL5 日循环每天都要问一次「当前位置数字分布是否已偏离均匀 / 偏离池化边际」。
2026-12-15 的 M4 是**固定样本量**的 KL 门控：一次性给定 ``N`` 期计数，用参数化
bootstrap 定零分布。但生产里每天都会重算一次、每天都看一眼结论——这等价于
**连续窥视（peeking）**：名义 ``α=0.05`` 的固定样本检验被每天执行一次，
``P(∃t: 拒绝)`` 会随期数单调涨到 1，实际误报率远超名义水平。
另外固定样本量检验无法「增量累加」：每来一期都要把 bootstrap 重跑一遍。

方法
----
构造非负鞅 ``M_t``（e-process），满足 ``E_{H0}[M_t] = 1``，于是由 Ville 不等式
``P_{H0}(∃t≥1: M_t ≥ 1/α) ≤ α``——**任意时刻停、任意多次看都不破坏水平**，
且 ``M_t`` 可增量更新（O(1) 每期）。

两种构造（都是精确可达的，不需要 bootstrap）：

E1 混合似然比鞅（mixture martingale）
    ``M_t = Σ_k w_k · Π_{s≤t} q_k(d_s)/u(d_s)``，``u ≡ 1/10``，
    ``q_k`` 是**预烧窗**上估出的候选分布（与后验期独立）。
    每个 ``Π_s q_k/u`` 在 ``H0`` 下是鞅（``E[q_k/u] = 1``），非负且凸组合后端仍是鞅。

E2 Dirichlet 混合贝叶斯因子（Bayes-factor e-value，闭式）
    ``BF_t = ∫ Π_d p_d^{n_d} · Dir(p; α) dp / 10^{-t}``
          ``= 10^{t} · [Γ(κ)/Γ(κ+t)] · Π_d [Γ(κ m_d + n_d)/Γ(κ m_d)]``
    它对**固定先验**是鞅（先验在数据前选定），因此同样满足 Ville 不等式，
    且完全闭式（只用 ``lgamma``），无需预烧窗、无需网格。

两条构造的差别（见 ``deliverables/innovation-2026-12-16/theory.md``）：
    * E1 需要独立预烧窗；若用全样本估 ``q`` 会**破坏鞅性**，误报率显著膨胀
      （数值反例见 :func:`peeking_fixed_n_fpr` 与实验脚本的 ``in_sample`` 臂）。
    * E2 不需要预烧窗，但对「先验形状」有依赖：先验太窄/太宽都损失功效，
      增长率由 ``KL(p‖u) − KL(p‖Dir(α))`` 决定。

边界
----
本模块与 :mod:`src.research.pl5_bayes_decoder` 同定位：**纯数学内核**，只依赖
numpy 与标准库，不做 IO、不读配置、不写日志、无隐式随机性（随机只来自显式 seed）。
生产接入方式见 ``docs``/报告中的 P3 建议，本模块自身不改动主链。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

N_DIGITS = 10
POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
EPS = 1e-12
DEFAULT_ALPHA = 0.05
VERDICT_EDGE = "EDGE_DETECTED"
VERDICT_BELOW_GATE = "BELOW_GATE"

__all__ = [
    "EvidencePath",
    "MixtureEProcess",
    "always_valid_p_value",
    "chi2_quantile",
    "detection_delay_bound",
    "dirichlet_log_bf",
    "dirichlet_log_bf_path",
    "first_crossing",
    "fixed_n_gate_fpr",
    "growth_rate",
    "mixture_alternatives_from_counts",
    "mixture_path_e_values",
    "peeking_fixed_n_fpr",
    "simulate_null_fpr",
    "uniform_probs",
    "ville_threshold",
]


# ---------------------------------------------------------------------------
# 0. 基础量
# ---------------------------------------------------------------------------


def uniform_probs(n_positions: int = len(POSITIONS)) -> np.ndarray:
    """零假设下的均匀分布矩阵 ``(P, 10)``，每格 ``1/10``。"""
    if int(n_positions) < 1:
        raise ValueError(f"n_positions 必须 ≥1，实际 {n_positions}")
    return np.full((int(n_positions), N_DIGITS), 1.0 / N_DIGITS)


def ville_threshold(alpha: float = DEFAULT_ALPHA) -> float:
    """Ville 阈值 ``1/α``：``M_t`` 一旦越过即拒绝 ``H0``，误报率 ≤ ``α``。"""
    a = float(alpha)
    if not 0.0 < a < 1.0:
        raise ValueError(f"alpha 必须在 (0,1)，实际 {alpha}")
    return 1.0 / a


def _as_prob_matrix(probs: Any, n_positions: int) -> np.ndarray:
    """把 ``(P,10)`` 概率矩阵规范化（非负、行归一、形状校验）。"""
    arr = np.asarray(probs, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[None, :]
    if arr.ndim != 2 or arr.shape != (int(n_positions), N_DIGITS):
        raise ValueError(f"probs 形状应为 ({n_positions}, {N_DIGITS})，实际 {arr.shape}")
    if not np.all(np.isfinite(arr)) or np.any(arr < 0):
        raise ValueError("probs 含负值或非有限值")
    sums = arr.sum(axis=1, keepdims=True)
    if np.any(sums <= EPS):
        raise ValueError("probs 存在行和为 0 的位置")
    return arr / sums


def _as_draw(draw: Any, n_positions: int) -> np.ndarray:
    """把一期开奖规范为长度 ``P`` 的整数数组（元素 0..9）。"""
    arr = np.asarray(draw, dtype=np.int64).reshape(-1)
    if arr.size != int(n_positions):
        raise ValueError(f"draw 长度应为 {n_positions}，实际 {arr.size}")
    if np.any(arr < 0) or np.any(arr >= N_DIGITS):
        raise ValueError("draw 元素必须在 0..9")
    return arr


def growth_rate(p: Any, q: Any) -> float:
    """单期对数似然比的期望增长率 ``E_p[log(q/u)] = KL(p‖u) − KL(p‖q)``。

    这是 e-process 的**渐近增长率**（``(1/t)·log M_t → max_k rate_k``，见
    ``theory.md`` 命题 4）。它同时给出「q 写错时损失多少功效」的精确量。

    Args:
        p: 真实分布（长度 10，和为 1）。
        q: 候选/备择分布（长度 10，和为 1）。

    Returns:
        增长率（nats/期）；``q ≡ p`` 时恰为 ``KL(p‖u) = log 10 + Σ p log p``。
    """
    a = np.asarray(p, dtype=np.float64).reshape(-1)
    b = np.asarray(q, dtype=np.float64).reshape(-1)
    if a.size != N_DIGITS or b.size != N_DIGITS:
        raise ValueError(f"p/q 长度应为 {N_DIGITS}，实际 {a.size}/{b.size}")
    if np.any(a < 0) or np.any(b < 0):
        raise ValueError("p/q 必须非负")
    mask_a = a > EPS
    if np.any(b[mask_a] <= EPS):
        return float("inf")  # p 有质量而 q 为 0 ⇒ 增长率无界（该候选必然被淘汰）
    mask = (a > EPS) & (b > EPS)
    kl_pu = float(np.sum(a[mask_a] * np.log(a[mask_a] * N_DIGITS)))
    kl_pq = float(np.sum(a[mask] * np.log(a[mask] / b[mask])))
    return float(kl_pu - kl_pq)


def detection_delay_bound(
    rate: float, alpha: float = DEFAULT_ALPHA, n_alternatives: int = 1, weight: float | None = None
) -> float:
    """命题 5：混合鞅的**最坏情形**停时上界 ``(log(1/α) + log(1/w_min)) / rate``。

    因为 ``M_t ≥ w_k·exp(t·rate_k)``，取 ``rate = max_k rate_k`` 与
    ``w_min = min_k w_k`` 即得「至少以该期望速率越过阈值」的时间上界
    （Chernoff–Stein 型的非渐近版本，无需渐近正态）。

    Args:
        rate: 单期增长率（nats/期，必须 > 0）。
        alpha: 名义水平。
        n_alternatives: 混合分量个数（``weight=None`` 时按等权 ``1/K`` 计）。
        weight: 直接给出 ``w_min``（优先于 ``n_alternatives``）。

    Returns:
        期数上界（浮点）；``rate ≤ 0`` 时返回 ``inf``。
    """
    if not rate > 0:
        return float("inf")
    if weight is None:
        k = max(int(n_alternatives), 1)
        w_min = 1.0 / k
    else:
        w_min = float(weight)
    if not 0.0 < w_min <= 1.0:
        raise ValueError(f"weight 必须在 (0,1]，实际 {w_min}")
    return float((math.log(ville_threshold(alpha)) + math.log(1.0 / w_min)) / float(rate))


def first_crossing(e_values: Any, threshold: float) -> int | None:
    """返回首个 ``E_t ≥ threshold`` 的下标（0 起）；从未越过则 ``None``。"""
    arr = np.asarray(e_values, dtype=np.float64).reshape(-1)
    if arr.size == 0:
        return None
    idx = np.flatnonzero(arr >= float(threshold))
    return int(idx[0]) if idx.size else None


def always_valid_p_value(e_values: Any) -> np.ndarray:
    """任意时刻有效 p 值 ``p_t = min(1, 1/max_{s≤t} E_s)``（Ville 的直接推论）。

    与「每期各自算的固定样本 p 值」不同，这一列 ``p_t`` 满足
    ``P_{H0}(∃t: p_t ≤ α) ≤ α``，可以直接贴到日报里而不会被 peeking 抬高误报。
    """
    arr = np.asarray(e_values, dtype=np.float64).reshape(-1)
    if arr.size == 0:
        return np.zeros(0)
    running = np.maximum.accumulate(np.maximum(arr, EPS))
    return np.minimum(1.0, 1.0 / running)


# ---------------------------------------------------------------------------
# E1：混合似然比鞅（增量更新）
# ---------------------------------------------------------------------------


def mixture_alternatives_from_counts(
    counts: Any, alpha: float = 0.5, shrink_grid: Sequence[float] = (1.0, 0.5, 0.25)
) -> np.ndarray:
    """由**预烧窗**计数构造候选备择 ``q_k``（``K = P·len(shrink_grid)``）。

    对每个位置构造「向池化边际收缩」的一组候选：``q = (1−s)·p̂_i + s·m``，
    ``s`` 取 ``shrink_grid`` 中的值。这样即使位置异质性很弱（``p̂_i`` 噪声大），
    池化收缩后的候选也不会把增长率拖到 0。

    Args:
        counts: 预烧窗计数矩阵 ``(P, 10)``（必须与后验期**独立**）。
        alpha: Laplace 平滑强度。
        shrink_grid: 收缩系数网格（``0`` 表示用原始频率，``1`` 表示用池化边际）。

    Returns:
        形状 ``(K, P, 10)`` 的候选分布数组，每个切片行和为 1。
    """
    arr = np.asarray(counts, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != N_DIGITS:
        raise ValueError(f"counts 形状应为 (P, {N_DIGITS})，实际 {arr.shape}")
    if np.any(arr < 0):
        raise ValueError("counts 含负值")
    n_pos = arr.shape[0]
    num = arr + float(alpha)
    per_pos = num / num.sum(axis=1, keepdims=True)
    pooled = (arr.sum(axis=0) + float(alpha))
    pooled = pooled / pooled.sum()

    cands = []
    for s in shrink_grid:
        f = float(s)
        if not 0.0 <= f <= 1.0:
            raise ValueError(f"shrink_grid 元素必须在 [0,1]，实际 {s}")
        q = (1.0 - f) * per_pos + f * pooled[None, :]
        cands.append(q)
    out = np.stack(cands, axis=0)
    if out.shape != (len(shrink_grid), n_pos, N_DIGITS):
        raise ValueError("候选构造失败：形状不一致")
    return out


@dataclass
class MixtureEProcess:
    """E1：混合似然比 e-process（增量、O(K·P) 每期）。

    用法::

        ep = MixtureEProcess.from_counts(burn_in_counts, alpha_level=0.05)
        for draw in stream:
            ep.update(draw)
            if ep.rejected:
                ...

    数学要点（``theory.md`` 命题 1–3）：
        * 每个分量 ``exp(Σ_s log q_k(d_s)/u(d_s))`` 在 ``H0`` 下是期望为 1 的鞅；
        * 等权混合仍是鞅（非负线性组合）；
        * ``q_k`` 取自**独立**预烧窗 ⇒ 对预烧窗取条件后鞅性不变，Ville 仍成立。
          若 ``q_k`` 用了后验期数据（in-sample），鞅性破坏、误报率会膨胀
          （实验脚本的 ``in_sample`` 臂就是这一反例）。
    """

    alternatives: np.ndarray  # (K, P, 10)
    weights: np.ndarray  # (K,)
    alpha_level: float = DEFAULT_ALPHA
    log_components: np.ndarray = field(init=False)
    t: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        alts = np.asarray(self.alternatives, dtype=np.float64)
        if alts.ndim != 3:
            raise ValueError(f"alternatives 应为 (K,P,10)，实际 {alts.shape}")
        n_pos = alts.shape[1]
        norm = np.stack([_as_prob_matrix(a, n_pos) for a in alts], axis=0)
        self.alternatives = norm
        w = np.asarray(self.weights, dtype=np.float64).reshape(-1)
        if w.size != norm.shape[0]:
            raise ValueError(f"weights 长度应为 {norm.shape[0]}，实际 {w.size}")
        if np.any(w < 0) or not np.isfinite(w).all() or w.sum() <= 0:
            raise ValueError("weights 必须非负、有限且和为正")
        self.weights = w / w.sum()
        if not 0.0 < float(self.alpha_level) < 1.0:
            raise ValueError(f"alpha_level 必须在 (0,1)，实际 {self.alpha_level}")
        # log(q_k(d)/u(d)) = log(10·q_k(d))，按「位置×数字」预算成查表，更新时只做 gather
        self.log_components = np.log(np.maximum(norm, EPS) * N_DIGITS)  # (K,P,10)
        self._log_path = np.zeros(norm.shape[0])
        self.t = 0

    # -- 构造 -----------------------------------------------------------------
    @classmethod
    def from_counts(
        cls,
        counts: Any,
        alpha: float = 0.5,
        shrink_grid: Sequence[float] = (1.0, 0.5, 0.25),
        alpha_level: float = DEFAULT_ALPHA,
    ) -> MixtureEProcess:
        """用独立预烧窗计数构造（等权混合）。"""
        alts = mixture_alternatives_from_counts(counts, alpha=alpha, shrink_grid=shrink_grid)
        w = np.full(alts.shape[0], 1.0 / alts.shape[0])
        return cls(alternatives=alts, weights=w, alpha_level=alpha_level)

    # -- 更新与读出 -----------------------------------------------------------
    def update(self, draw: Any) -> float:
        """吞入一期开奖，返回当前 e 值 ``E_t``。"""
        y = _as_draw(draw, self.alternatives.shape[1])
        inc = self.log_components[:, np.arange(y.size), y].sum(axis=1)  # (K,)
        self._log_path = self._log_path + inc
        self.t += 1
        return self.e_value

    @property
    def log_e(self) -> float:
        """加权混合的对数 e 值 ``log Σ_k w_k exp(log M_k)``（log-sum-exp 稳定实现）。"""
        a = self._log_path + np.log(np.maximum(self.weights, EPS))
        m = float(np.max(a))
        return float(m + math.log(float(np.sum(np.exp(a - m)))))

    @property
    def e_value(self) -> float:
        return float(math.exp(self.log_e)) if self.log_e < 700 else float("inf")

    @property
    def threshold(self) -> float:
        return ville_threshold(self.alpha_level)

    @property
    def rejected(self) -> bool:
        return self.e_value >= self.threshold

    @property
    def verdict(self) -> str:
        return VERDICT_EDGE if self.rejected else VERDICT_BELOW_GATE

    def best_component_rate(self) -> dict[str, Any]:
        """当前增长率的经验估计（哪一分量在领跑，便于解释门控结论）。"""
        if self.t == 0:
            return {"t": 0, "best_index": None, "per_period_rate": 0.0}
        idx = int(np.argmax(self._log_path))
        return {
            "t": int(self.t),
            "best_index": idx,
            "per_period_rate": float(self._log_path[idx] / self.t),
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "t": int(self.t),
            "log_e": float(self.log_e),
            "e_value": float(self.e_value),
            "threshold": float(self.threshold),
            "alpha_level": float(self.alpha_level),
            "n_components": int(self.alternatives.shape[0]),
            "verdict": self.verdict,
        }


# ---------------------------------------------------------------------------
# E2：Dirichlet 混合贝叶斯因子（闭式）
# ---------------------------------------------------------------------------


def dirichlet_log_bf(
    counts: Any, prior_mean: Any | None = None, kappa: float = 10.0
) -> float:
    """E2：Dirichlet 混合贝叶斯因子 ``log BF``（闭式，对固定先验是鞅）。

    ``BF = ∫ Π_d p_d^{n_d} Dir(p; κm) dp / (1/10)^{N}``，积分给出

    .. math::
        \\log BF = N\\log 10 + \\log\\Gamma(\\kappa) - \\log\\Gamma(\\kappa+N)
                   + \\sum_d [\\log\\Gamma(\\kappa m_d + n_d) - \\log\\Gamma(\\kappa m_d)]

    其中 ``N = Σ_d n_d``。先验必须在看到数据**之前**固定（``m`` 也不得用本次数据估），
    否则不再满足 ``E_{H0}[BF] = 1``，Ville 不等式失效。

    Args:
        counts: 计数矩阵 ``(P, 10)`` 或单行 ``(10,)``；各位置独立，BF 相乘（对数相加）。
        prior_mean: 先验均值 ``m``（默认均匀）。
        kappa: 先验集中度 ``κ > 0``（``κ`` 越小越接近无信息，``κ`` 越大越收紧）。

    Returns:
        对数贝叶斯因子（各位置求和）。
    """
    arr = np.asarray(counts, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[None, :]
    if arr.ndim != 2 or arr.shape[1] != N_DIGITS:
        raise ValueError(f"counts 形状应为 (P, {N_DIGITS})，实际 {arr.shape}")
    if np.any(arr < 0) or not np.isfinite(arr).all():
        raise ValueError("counts 必须非负有限")
    k = float(kappa)
    if not k > 0:
        raise ValueError(f"kappa 必须为正，实际 {kappa}")
    m = (
        np.full(N_DIGITS, 1.0 / N_DIGITS)
        if prior_mean is None
        else np.asarray(prior_mean, dtype=np.float64).reshape(-1)
    )
    if m.size != N_DIGITS:
        raise ValueError(f"prior_mean 长度应为 {N_DIGITS}，实际 {m.size}")
    if np.any(m < 0) or m.sum() <= 0:
        raise ValueError("prior_mean 必须非负且和为正")
    m = m / m.sum()
    alpha = k * m

    total = 0.0
    for row in arr:
        n_d = float(row.sum())
        total += n_d * math.log(N_DIGITS)
        total += math.lgamma(k) - math.lgamma(k + n_d)
        for d in range(N_DIGITS):
            total += math.lgamma(alpha[d] + float(row[d])) - math.lgamma(alpha[d])
    return float(total)


# ---------------------------------------------------------------------------
# 验证工具（单测与实验脚本共用，避免两份口径）
# ---------------------------------------------------------------------------


def chi2_quantile(df: int, alpha: float = DEFAULT_ALPHA) -> float:
    """卡方分布 ``1−α`` 分位（Wilson–Hilferty 近似，避免引入 scipy）。

    ``χ²_df(q) ≈ df·(1 − 2/(9df) + z_q·sqrt(2/(9df)))³``，``df ≥ 5`` 时误差 < 0.5%。
    仅支持 ``alpha ∈ {0.05, 0.01}``（这两个值是本仓库门控实际使用的口径）。
    """
    z_table = {0.05: 1.6448536269514722, 0.01: 2.3263478740408408}
    key = round(float(alpha), 4)
    if key not in z_table:
        raise ValueError(f"仅支持 alpha ∈ {{0.05, 0.01}}，实际 {alpha}")
    z = z_table[key]
    d = float(max(int(df), 1))
    factor = 1.0 - 2.0 / (9.0 * d) + z * math.sqrt(2.0 / (9.0 * d))
    return float(d * factor**3)


def _fixed_n_gate_reject(counts: np.ndarray, alpha: float = DEFAULT_ALPHA) -> bool:
    """固定样本量 G 检验：``2·Σ_i N_i·KL(p̂_i‖u) > χ²_{9P,1−α}``（``P`` 个位置合并统计）。"""
    n_i = counts.sum(axis=1)
    if np.any(n_i <= 0):
        return False
    mle = counts / n_i[:, None]
    mask = mle > 0
    kl = np.sum(np.where(mask, mle * np.log(np.maximum(mle, EPS) * N_DIGITS), 0.0), axis=1)
    stat = 2.0 * float(np.sum(n_i * kl))
    crit = chi2_quantile(N_DIGITS * counts.shape[0], alpha)
    return bool(stat > crit)


# ---------------------------------------------------------------------------
# 批量（向量化）接口：实验脚本用，语义与增量接口逐位一致
# ---------------------------------------------------------------------------

_LANCZOS_G = 7.5
_LANCZOS_COEF = (
    0.99999999999980993,
    676.5203681218851,
    -1259.1392167224028,
    771.32342877765313,
    -176.61502916214059,
    12.507343278686905,
    -0.13857109526572012,
    9.9843695780195716e-06,
    1.5056327351493116e-07,
)


def lgamma_vec(x: Any) -> np.ndarray:
    """向量化 ``log Γ(x)``（Lanczos g=7.5，纯 numpy，误差 ~1e-12）。

    为什么不直接用 ``np.vectorize(math.lgamma)``：后者是 Python 级循环，
    在 ``(T,P,10)`` 量级的数组上是几十倍到上百倍的慢，会拖垮 walk-forward 实验。
    """
    arr = np.asarray(x, dtype=np.float64)
    if np.any(arr <= 0):
        raise ValueError("lgamma_vec 要求输入全部 > 0")
    small = arr < 0.5
    xc = np.where(small, 1.0 - arr, arr)
    z = xc - 1.0
    acc = np.full_like(z, _LANCZOS_COEF[0])
    for i, coef in enumerate(_LANCZOS_COEF[1:], start=1):
        acc = acc + coef / (z + float(i))
    t = z + _LANCZOS_G
    main = 0.5 * math.log(2.0 * math.pi) + (z + 0.5) * np.log(t) - t + np.log(acc)
    reflect = np.log(math.pi / np.abs(np.sin(math.pi * arr))) - main
    return np.where(small, reflect, main)


def _draws_array(draws: Any, n_positions: int) -> np.ndarray:
    arr = np.asarray(draws, dtype=np.int64)
    if arr.ndim != 2 or arr.shape[1] != int(n_positions):
        raise ValueError(f"draws 形状应为 (T, {n_positions})，实际 {arr.shape}")
    if np.any(arr < 0) or np.any(arr >= N_DIGITS):
        raise ValueError("draws 元素必须在 0..9")
    return arr


def mixture_path_e_values(
    alternatives: Any, draws: Any, weights: Any | None = None
) -> np.ndarray:
    """E1 的批量版：一次算完整条路径的 e 值 ``E_t``（``t=1..T``）。

    与 :meth:`MixtureEProcess.update` 逐期累加**数学等价**（单测逐位对齐），
    但用 ``cumsum`` 实现，便于蒙特卡洛批量验证。
    """
    alts = np.asarray(alternatives, dtype=np.float64)
    if alts.ndim != 3 or alts.shape[2] != N_DIGITS:
        raise ValueError(f"alternatives 应为 (K,P,10)，实际 {alts.shape}")
    n_pos = alts.shape[1]
    arr = _draws_array(draws, n_pos)
    k = alts.shape[0]
    w = np.full(k, 1.0 / k) if weights is None else np.asarray(weights, dtype=np.float64).reshape(-1)
    if w.size != k or np.any(w < 0) or w.sum() <= 0:
        raise ValueError("weights 与 alternatives 不匹配")
    w = w / w.sum()

    log_q = np.log(np.maximum(alts, EPS) * N_DIGITS)  # (K,P,10)
    k_idx = np.arange(k)[:, None, None]
    p_idx = np.arange(n_pos)[None, :, None]
    d_idx = arr.T[None, :, :]  # (1,P,T)
    inc = log_q[k_idx, p_idx, d_idx].sum(axis=1)  # (K,T)
    cum = np.cumsum(inc, axis=1)  # (K,T)
    a = cum + np.log(np.maximum(w, EPS))[:, None]
    m = np.max(a, axis=0, keepdims=True)
    return np.exp(m[0] + np.log(np.sum(np.exp(a - m), axis=0)))


def dirichlet_log_bf_path(
    draws: Any,
    kappa: float = 10.0,
    prior_mean: Any | None = None,
    kappas: Sequence[float] | None = None,
) -> np.ndarray:
    """E2 的批量版：返回 ``t=1..T`` 的对数贝叶斯因子序列。

    ``kappas`` 给定时返回**对 κ 等权混合**后的对数 BF（``log mean_k exp(log BF_k)``）——
    对 κ 的混合仍是鞅（固定网格 + 固定权重），所以 Ville 不等式继续成立；
    这一点与「先用数据估 κ 再代入」有本质差别（后者会破坏鞅性）。
    """
    arr = np.asarray(draws, dtype=np.int64)
    if arr.ndim != 2:
        raise ValueError(f"draws 应为 (T,P)，实际 {arr.shape}")
    n_pos = arr.shape[1]
    grid = [float(kappa)] if kappas is None else [float(x) for x in kappas]
    if not grid or any(k <= 0 for k in grid):
        raise ValueError("kappa(s) 必须为正")

    t_len = arr.shape[0]
    onehot = np.zeros((t_len, n_pos, N_DIGITS), dtype=np.float64)
    onehot[np.arange(t_len)[:, None], np.arange(n_pos)[None, :], arr] = 1.0
    cum = np.cumsum(onehot, axis=0)  # (T,P,10)
    n_i = cum.sum(axis=2)  # (T,P)

    m = (
        np.full(N_DIGITS, 1.0 / N_DIGITS)
        if prior_mean is None
        else np.asarray(prior_mean, dtype=np.float64).reshape(-1)
    )
    if m.size != N_DIGITS or np.any(m < 0) or m.sum() <= 0:
        raise ValueError("prior_mean 非法")
    m = m / m.sum()

    per_k = []
    for k in grid:
        alpha = k * m
        ll = n_i * math.log(N_DIGITS)
        ll = ll + (math.lgamma(k) - lgamma_vec(k + n_i))
        for d in range(N_DIGITS):
            ll = ll + lgamma_vec(alpha[d] + cum[:, :, d]) - math.lgamma(alpha[d])
        per_k.append(ll.sum(axis=1))  # (T,)
    stacked = np.stack(per_k, axis=0)
    mm = np.max(stacked, axis=0, keepdims=True)
    return mm[0] + np.log(np.mean(np.exp(stacked - mm), axis=0))


def fixed_n_gate_fpr(
    n_periods: int = 600,
    alpha: float = DEFAULT_ALPHA,
    trials: int = 2000,
    seed: int = 20261216,
    n_positions: int = len(POSITIONS),
) -> dict[str, Any]:
    """固定样本量 KL 门控在**每期都看一眼**时的实际误报率（peeking 膨胀）。

    返回 ``(1/m)Σ_j 1{∃t ≤ n_periods: 在 t 处拒绝}``。理论上该值随
    ``n_periods`` 单调上升到 1（同一批数据被反复检验），与名义 ``α`` 无关。

    Args:
        n_periods: 每条约路径的期数。
        alpha: 名义水平。
        trials: 蒙特卡洛重复次数。
        seed: 随机种子。
        n_positions: 位置数。

    Returns:
        ``{"fpr": float, "nominal": float, "n_periods": int, "trials": int}``。
    """
    rng = np.random.default_rng(int(seed))
    n_pos = int(n_positions)
    crit = chi2_quantile(N_DIGITS * n_pos, alpha)
    hit = 0
    for _ in range(int(trials)):
        y = rng.integers(0, N_DIGITS, size=(int(n_periods), n_pos))
        cum = np.cumsum(np.eye(N_DIGITS)[y], axis=0)  # (T,P,10) 按时间累积的计数
        n_i = cum.sum(axis=2)  # (T,P)
        mle = cum / np.maximum(n_i[:, :, None], 1.0)
        kl = np.sum(np.where(mle > 0, mle * np.log(np.maximum(mle, EPS) * N_DIGITS), 0.0), axis=2)
        stat = 2.0 * np.sum(n_i * kl, axis=1)  # (T,)
        hit += int(np.any(stat > crit))
    return {
        "fpr": float(hit / max(int(trials), 1)),
        "nominal": float(alpha),
        "n_periods": int(n_periods),
        "trials": int(trials),
        "crit": float(crit),
    }


def peeking_fixed_n_fpr(
    n_periods: int = 600, alpha: float = DEFAULT_ALPHA, trials: int = 500, seed: int = 20261216
) -> dict[str, Any]:
    """同 :func:`fixed_n_gate_fpr` 的别名包装（语义名更贴近报告用词）。"""
    return fixed_n_gate_fpr(n_periods=n_periods, alpha=alpha, trials=trials, seed=seed)


@dataclass
class EvidencePath:
    """一条模拟/真实路径的 e-process 轨迹与判定。"""

    e_values: np.ndarray
    threshold: float
    crossing: int | None
    t: int

    @property
    def rejected(self) -> bool:
        return self.crossing is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "t": int(self.t),
            "threshold": float(self.threshold),
            "crossing": self.crossing,
            "rejected": bool(self.rejected),
            "max_e": float(np.max(self.e_values)) if self.e_values.size else 1.0,
        }


def simulate_null_fpr(
    alpha: float = DEFAULT_ALPHA,
    n_periods: int = 400,
    trials: int = 2000,
    seed: int = 20261216,
    n_positions: int = len(POSITIONS),
    burn_in: int = 1000,
) -> dict[str, Any]:
    """E1/E2 在纯均匀数据上的实际误报率（应 ≤ ``α``，验证 Ville 不等式）。

    每条路径：先用 ``burn_in`` 期均匀数据估候选 ``q_k``（独立预烧窗），
    再用 ``n_periods`` 期均匀数据喂 e-process，统计「是否曾越过 ``1/α``」。

    Returns:
        字典：``e1_fpr`` / ``e2_fpr`` / ``nominal`` / ``trials`` / ``n_periods``。
    """
    rng = np.random.default_rng(int(seed))
    n_pos = int(n_positions)
    thr = ville_threshold(alpha)
    hit1 = 0
    hit2 = 0
    for _ in range(int(trials)):
        burn_draws = rng.integers(0, N_DIGITS, size=(int(burn_in), n_pos))
        burn = np.stack(
            [np.bincount(burn_draws[:, i], minlength=N_DIGITS) for i in range(n_pos)]
        ).astype(np.float64)
        alts = mixture_alternatives_from_counts(burn)
        post = rng.integers(0, N_DIGITS, size=(int(n_periods), n_pos))
        e1 = mixture_path_e_values(alts, post)
        hit1 += int(np.any(e1 >= thr))
        bf = dirichlet_log_bf_path(post, kappas=(1.0, 10.0, 100.0))
        hit2 += int(np.any(bf >= math.log(thr)))
    return {
        "e1_fpr": float(hit1 / max(int(trials), 1)),
        "e2_fpr": float(hit2 / max(int(trials), 1)),
        "nominal": float(alpha),
        "trials": int(trials),
        "n_periods": int(n_periods),
        "burn_in": int(burn_in),
        "kappa_mixture": [1.0, 10.0, 100.0],
    }
