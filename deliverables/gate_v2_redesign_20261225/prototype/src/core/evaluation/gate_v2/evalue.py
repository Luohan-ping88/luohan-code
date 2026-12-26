"""e 值原语：任意时有效（anytime-valid）的证据机器，供门控 v2 复用。

## 为什么门控必须换成 e 过程

日循环**每期都看一次** ΔNLL。固定样本 t 检验要求"样本量事先定死、只看一次"，一旦
每晚都看，零假设下的误报率会随查看次数膨胀（校准报告实测：n=300 内逐期查看，名义
α=0.05 的经验误报率约 0.22–0.30）。这是"每晚修一次、明天又回退"的制度性来源之一。

Ville 不等式给出的替代物是 **e 过程**：若非负过程 ``(E_t)`` 满足
``E[E_t | F_{t-1}] ≤ 1`` 且 ``E_0 = 1``，则对任意停时 τ 与任意 α∈(0,1)：

    P_{H0}(∃t: E_t ≥ 1/α) ≤ α

即"随时看都成立"，不需要事先固定 n，也不需要校正查看次数。

## 三种构造（都在本模块内自证/实现）

1. **模型 e 值（精确，无调参）**：若 ``q_t`` 是 ``F_{t-1}``-可测的 10 维分布，
   则 ``e_t = 10·q_t(y_t)`` 满足 ``E_{H0}[e_t|F_{t-1}] = Σ_y (1/10)·10·q_t(y) = 1``，
   于是 ``M_n = ∏ e_t = exp(−Σ ΔNLL_t)`` 是检验鞅。
   **门控只需累加已有的 ΔNLL 和**——这就是与生产 ``proper_scoring_gate`` 的接口。
2. **裁剪 Hoeffding + betting 混合（稳健）**：把 ΔNLL 裁剪到 ``[-c, c]`` 后
   ``log M_n(λ) = −λ·Σd̃ − n·λ²c²/8``，对 λ 网格取平均仍是检验鞅（凸组合）。
   优点是不依赖模型分布形状；代价是 ``log|Λ|`` 的固定损失与 c 的保守性。
3. **重启混合 e 过程（RME）**：``M_t = L_t·(M_{t-1} + π_t)``，``π_t = 1/(t(t+1))``，
   把"从第 s 期重启"的所有 e 过程做几何先验混合，解决变点晚到时单 e 过程赤字
   累积、检出延迟随 T 线性恶化的问题（命题 R1–R3，见既有 RME 理论文档）。

## 多重检验

* ``ebh_reject``：e-BH（Vovk–Wang / Wang–Ramdas），在任意相依下控制 FDR；
* ``stream_alpha``：流级 α 分配 ``α_t = α/m_t · 6/(π²t²)``，对整条流（含无穷多期）
  给出 FWER ≤ α（并集界 + ``Σt^{-2} = π²/6``）。**这是"每天挖一批假设"的正确口径**，
  也是现行 ``hypothesis_miner`` 用 BH 逐期校正所缺的那一层。

纯函数、无 I/O、无全局状态；只依赖 ``math`` 与 ``numpy``。
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np

_EPS = 1e-300


# ──────────────────────────────────────────────────────────────
#  1. 模型 e 值（精确）
# ──────────────────────────────────────────────────────────────
def log_evalue_from_delta_sum(delta_sum: float) -> float:
    """``log M_n = −Σ ΔNLL``；ΔNLL = NLL(模型) − NLL(均匀)。"""
    return -float(delta_sum)


def evalue_from_delta_sum(delta_sum: float) -> float:
    """``M_n = exp(−ΣΔNLL)``；无信息时 ``E[M_n] = 1``，有信息时指数增长。"""
    return float(math.exp(min(-float(delta_sum), 700.0)))


def log_ville_threshold(alpha: float) -> float:
    """Ville 拒绝门槛 ``log(1/α)``。"""
    if not 0.0 < float(alpha) < 1.0:
        raise ValueError(f"alpha 必须 ∈ (0,1): {alpha}")
    return float(math.log(1.0 / float(alpha)))


def ville_crossed(log_e: float, alpha: float) -> bool:
    """``E ≥ 1/α`` 是否成立（对数域比较，避免上溢）。"""
    return float(log_e) >= log_ville_threshold(alpha)


# ──────────────────────────────────────────────────────────────
#  2. 裁剪 Hoeffding + betting 混合
# ──────────────────────────────────────────────────────────────
def clip_delta(value: float, c: float) -> float:
    """把单个 ΔNLL 裁剪到 ``[-c, c]``。"""
    c = abs(float(c))
    return float(min(max(float(value), -c), c))


def clipped_sum(deltas: Iterable[float], c: float) -> tuple[float, int]:
    """裁剪后的一阶和与样本数（供台账只存两标量的形式使用）。"""
    total = 0.0
    n = 0
    for d in deltas:
        if d is None or not math.isfinite(float(d)):
            continue
        total += clip_delta(d, c)
        n += 1
    return float(total), int(n)


def log_evalue_fixed(delta_sum_clipped: float, n: int, lam: float, c: float) -> float:
    """固定 λ 的裁剪 Hoeffding 对数 e 值：``−λΣd̃ − n·λ²c²/8``。"""
    lam = float(lam)
    c = abs(float(c))
    return -lam * float(delta_sum_clipped) - float(n) * lam * lam * c * c / 8.0


def log_evalue_betting_mixture(
    delta_sum_clipped: float,
    n: int,
    c: float,
    grid: Sequence[float] = (0.5, 1.0, 2.0, 4.0),
) -> float:
    """λ 网格上的均匀混合（命题 3）：对数和减 ``log|Λ|``。"""
    lams = [float(x) for x in grid if float(x) > 0.0]
    if not lams or int(n) <= 0:
        return 0.0
    logs = np.array([log_evalue_fixed(delta_sum_clipped, n, lam, c) for lam in lams], dtype=float)
    m = float(logs.max())
    return float(m + math.log(float(np.exp(logs - m).mean())))


# ──────────────────────────────────────────────────────────────
#  3. 重启混合 e 过程（RME）
# ──────────────────────────────────────────────────────────────
def restart_prior_log(t: int) -> float:
    """几何混合先验 ``π_t = 1/(t(t+1))`` 的对数。"""
    t = int(t)
    if t < 1:
        raise ValueError(f"t 必须 ≥ 1: {t}")
    return -math.log(float(t) * float(t + 1))


def log_rme_update(log_m_prev: float, log_l: float, t: int) -> float:
    """命题 R1 的 O(1) 递推：``log M_t = log L_t + logaddexp(log M_{t-1}, log π_t)``。"""
    pi = restart_prior_log(t)
    if log_m_prev is None:
        log_m_prev = -math.inf
    return float(log_l + float(np.logaddexp(float(log_m_prev), pi)))


def log_rme_augmented(log_m: float, t: int) -> float:
    """``M̃_t = M_t + 1/(t+1)``（补尾部质量，起点归 1，命题 R2）。"""
    if log_m is None:
        return -math.inf
    tail = 1.0 / (int(t) + 1.0)
    return float(np.logaddexp(float(log_m), math.log(tail)))


def kt_log_increment(counts: np.ndarray, digit: int) -> float:
    """KT/Dirichlet(1/2) 可预测似然比增量（只用已观测计数，保证可预测性）。

    ``q̂(b) = (N(b)+1/2)/(n+5)``，``L = q̂(digit)/0.1``。
    """
    arr = np.asarray(counts, dtype=float).ravel()
    if arr.size != 10:
        raise ValueError(f"counts 必须是 10 维: {arr.shape}")
    n = float(arr.sum())
    q = (float(arr[int(digit)]) + 0.5) / (n + 5.0)
    return float(math.log(max(q, _EPS) / 0.1))


# ──────────────────────────────────────────────────────────────
#  4. 多重检验与流级 α 分配
# ──────────────────────────────────────────────────────────────
def ebh_reject(evalues: Sequence[float], alpha: float) -> list[bool]:
    """e-BH：降序取 ``k̂ = max{k: e_(k) ≥ m/(αk)}``，拒绝前 k̂ 个。"""
    ev = [float(x) for x in evalues]
    m = len(ev)
    if m == 0:
        return []
    if not 0.0 < float(alpha) < 1.0:
        raise ValueError(f"alpha 必须 ∈ (0,1): {alpha}")
    order = sorted(range(m), key=lambda i: ev[i], reverse=True)
    k_hat = 0
    for rank, idx in enumerate(order, start=1):
        if ev[idx] >= m / (float(alpha) * rank):
            k_hat = rank
    reject = [False] * m
    for idx in order[:k_hat]:
        reject[idx] = True
    return reject


def stream_alpha(t: int, m_t: int, alpha: float) -> float:
    """流级 α 分配：``α_t = α/m_t · 6/(π²t²)``（``Σ_t α_t = α``）。"""
    t = int(t)
    m_t = int(m_t)
    if t < 1 or m_t < 1:
        raise ValueError(f"t 与 m_t 必须 ≥ 1: t={t}, m_t={m_t}")
    return float(alpha) / float(m_t) * 6.0 / (math.pi ** 2 * float(t) ** 2)


def stream_threshold(t: int, m_t: int, alpha: float) -> float:
    """流级门槛 ``log(1/α_t)``（第 t 期、当期检验 m_t 个假设）。"""
    return log_ville_threshold(stream_alpha(t, m_t, alpha))


# ──────────────────────────────────────────────────────────────
#  5. 反向（伤害）证据
# ──────────────────────────────────────────────────────────────
def log_harm_evalue(delta_sum: float) -> float:
    """反向 e 值 ``exp(+ΣΔNLL)``：检验 H1「模型分布劣于均匀」。"""
    return float(min(float(delta_sum), 700.0))


def harm_detected(delta_sum: float, alpha_harm: float) -> bool:
    """是否存在显著的"比均匀更差"证据（可据此判 FAIL）。"""
    return log_harm_evalue(delta_sum) >= log_ville_threshold(alpha_harm)


# ──────────────────────────────────────────────────────────────
#  6. 「效应至少/至多多少」的任意时有效检验（等效性与不合格判定的正确工具）
# ──────────────────────────────────────────────────────────────
def _gap_lambdas(sigma: float, gap_grid: Sequence[float]) -> list[float]:
    """把「效应间隙网格」换算成 betting 系数 ``λ_j = gap_j / σ²``。

    最优 ``λ* = (θ0−μ)/σ²``，所以网格必须铺在**绝对间隙**上（nats/样本），而不是
    固定的无量纲倍数。把网格铺错（例如 ``κ/σ²`` 且 ``κ`` 取 0.25–2）会让 λ 比最优值
    大两个数量级，Hoeffding/亚高斯惩罚项直接吃掉全部漂移——这正是校准报告 §4.3
    记录的"看似更稳、实际零功效"陷阱。
    """
    s2 = float(sigma) ** 2
    return [float(g) / s2 for g in gap_grid if float(g) > 0.0]


def log_evalue_mu_at_least(
    theta0: float,
    delta_sum: float,
    n: int,
    sigma: float,
    gap_grid: Sequence[float] = (0.001, 0.002, 0.005, 0.01, 0.02),
) -> float:
    """检验 ``H0: E[Δ] ≥ θ0`` 的亚高斯混合 e 值（拒绝 ⇒ 效应比 θ0 更好）。

    ``Δ_t − θ0`` 若为 σ-亚高斯（实测 σ≈0.2185，见校准报告的峰度/尾部检查），则对
    ``λ>0`` 有 ``E[exp(−λ(Δ−θ0))] ≤ exp(λ²σ²/2)``，故
    ``log e_n(λ) = −λ(S_n − nθ0) − nλ²σ²/2`` 是检验鞅；对 λ 网格取平均仍有效。

    典型用途：非劣检验（``θ0 = +ni_margin``，跨门槛 ⇒ 候选没有差出容差）。
    """
    n = int(n)
    if n <= 0 or float(sigma) <= 0:
        return 0.0
    s2 = float(sigma) ** 2
    lams = _gap_lambdas(sigma, gap_grid)
    if not lams:
        return 0.0
    logs = [-(lam * (float(delta_sum) - n * float(theta0))) - n * lam * lam * s2 / 2.0
            for lam in lams]
    arr = np.asarray(logs, dtype=float)
    m = float(arr.max())
    return float(m + math.log(float(np.exp(arr - m).mean())))


def log_evalue_mu_at_most(
    theta0: float,
    delta_sum: float,
    n: int,
    sigma: float,
    gap_grid: Sequence[float] = (0.001, 0.002, 0.005, 0.01, 0.02),
) -> float:
    """检验 ``H0: E[Δ] ≤ θ0`` 的亚高斯混合 e 值（拒绝 ⇒ 效应弱于 θ0）。

    取 ``θ0 = −MME`` 时，跨过门槛就是「效应达不到最小有意义效应」的合法证据
    （这才是落地轨 ``FAIL_SIGNAL_ABSENT`` 的依据，而不是"没显著"）。
    """
    n = int(n)
    if n <= 0 or float(sigma) <= 0:
        return 0.0
    s2 = float(sigma) ** 2
    lams = _gap_lambdas(sigma, gap_grid)
    if not lams:
        return 0.0
    logs = [lam * (float(delta_sum) - n * float(theta0)) - n * lam * lam * s2 / 2.0
            for lam in lams]
    arr = np.asarray(logs, dtype=float)
    m = float(arr.max())
    return float(m + math.log(float(np.exp(arr - m).mean())))


def n_required_subgaussian(gap: float, sigma: float, alpha: float,
                           power: float = 0.8, n_grid: int = 5) -> int:
    """亚高斯混合 e 过程在真实间隙 ``gap`` 下达到目标功效的样本量（保守近似）。

    漂移 ``gap²/(2σ²)``，有效门槛 ``log(1/α) + log(n_grid)``（网格混合的固定损失）；
    正态近似下功效 0.8 的解为 ``u = z_p + √(z_p² + 2L')``、``n = σ²u²/gap²``。
    校准脚本会用蒙特卡洛逐点复核（本式是规划口径，不是判定口径）。
    """
    if float(gap) <= 0 or float(sigma) <= 0:
        return 10**12
    from scipy import stats  # type: ignore

    zp = float(stats.norm.ppf(float(power)))
    s2 = float(sigma) ** 2
    big_l = math.log(1.0 / float(alpha)) + math.log(max(int(n_grid), 1))
    u = zp + math.sqrt(zp * zp + 2.0 * big_l)
    return int(math.ceil(s2 * u * u / (float(gap) ** 2)))


__all__ = [
    "clip_delta",
    "clipped_sum",
    "ebh_reject",
    "evalue_from_delta_sum",
    "harm_detected",
    "kt_log_increment",
    "log_evalue_betting_mixture",
    "log_evalue_fixed",
    "log_evalue_from_delta_sum",
    "log_evalue_mu_at_least",
    "log_evalue_mu_at_most",
    "log_harm_evalue",
    "log_rme_augmented",
    "log_rme_update",
    "log_ville_threshold",
    "n_required_subgaussian",
    "restart_prior_log",
    "stream_alpha",
    "stream_threshold",
    "ville_crossed",
]
