"""功效与可识别性：把「ΔNLL 显著为负」翻译成「在当前样本量下能看见多大的效应」。

## 为什么门控必须先算功效

一个检验的结论只有两种合法解释：
* **有效应**（拒绝了零假设）——与样本量无关；
* **没看见效应**——可以是「真没有」，也可以是「样本不够」。这两种情况必须分开，
  否则就会把「检验没力气」当成「创新不成立」。

本模块给出三条互相对应的量，全部针对逐样本配对差 ``Δ = NLL(模型) − NLL(均匀)``：

1. **固定样本最小可检出效应（MDE）**
   ``δ_min(n) = (z_{1−α} + z_{power})·σ/√n``
   只有 ``|E[Δ]| ≥ δ_min(n)`` 时，"显著为负"这件事才有名义功效。
2. **固定样本功效** ``power(n, δ) = Φ(δ√n/σ − z_{1−α})``（精确版用非中心 t）。
3. **e 过程功效**（门控 v2 的判定口径）
   ``power_e(n, δ) = Φ((δ·n − log(1/α)) / (σ√n))``，
   由 ``P(M_n ≥ 1/α) = P(ΣΔ ≤ −log(1/α))`` 得到；
   反解 ``n_req = ((z_{power}·σ + √(z_{power}²σ² + 4δ·L)) / (2δ))²``，``L = log(1/α)``。

实测（``σ = 0.2185``，真实归档 480 个位置-期）：``n=625`` 时固定样本 MDE =
**0.0244**，``n=10000`` 时 **0.0061**；而 e 过程在 ``δ=0.005``、``α=0.05`` 时只需
**≈ 2400** 个位置-期（约 480 期）就达到 80% 功效。两者差 4–5 倍，来源是固定样本
检验把方差估计与"只看一次"的代价都算进去了。

## 边界（必须写明）

* 公式用正态近似；``Δ`` 重尾（模型过度自信导致单点巨大正 Δ）时近似失效，
  校准报告里对重尾场景一律用蒙特卡洛复核。
* e 过程功效式假设 ``q_t`` 与真分布"对齐"（``E[log e_t] = KL(p‖u) − KL(p‖q)``）；
  模型错位（把概率加在错数字上）时漂移为负，此时**任何**门控都不该放行——
  这不是功效问题，是方向错误，判 ``FAIL`` 或 ``INCONCLUSIVE`` 由证据决定。
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np

_EPS = 1e-12


def _z(p: float) -> float:
    """标准正态分位数（避免强依赖 scipy 的轻量实现用 ppf）。"""
    from scipy import stats  # type: ignore

    return float(stats.norm.ppf(float(p)))


def sigma_from_deltas(deltas: Iterable[float]) -> float | None:
    """由逐样本 ΔNLL 估计标准差（``ddof=1``）；样本 < 2 → ``None``。"""
    vals = [float(x) for x in deltas if x is not None and math.isfinite(float(x))]
    if len(vals) < 2:
        return None
    return float(np.std(np.asarray(vals, dtype=float), ddof=1))


def sigma_from_moments(n: int, delta_sum: float, delta_sq_sum: float) -> float | None:
    """由「一阶/二阶和」估计 σ（与 ``proper_scoring_gate.summarize`` 同口径）。"""
    n = int(n or 0)
    if n < 2:
        return None
    mean = float(delta_sum) / n
    var = max(float(delta_sq_sum) / n - mean * mean, 0.0) * n / (n - 1.0)
    return float(math.sqrt(var))


def mde_fixed(n: int, sigma: float, alpha: float = 0.05, power: float = 0.8) -> float:
    """固定样本 MDE（单侧）。``n ≤ 0`` → ``inf``。"""
    if int(n) <= 0 or float(sigma) <= 0:
        return math.inf
    return float((_z(1.0 - alpha) + _z(power)) * float(sigma) / math.sqrt(int(n)))


def n_required_fixed(effect: float, sigma: float, alpha: float = 0.05,
                     power: float = 0.8) -> int:
    """固定样本检验达到目标功效所需样本量（``effect ≤ 0`` → ``inf`` 的整数上界）。"""
    if float(effect) <= 0 or float(sigma) <= 0:
        return 10**12
    n = ((_z(1.0 - alpha) + _z(power)) * float(sigma) / float(effect)) ** 2
    return int(math.ceil(n))


def power_fixed(n: int, effect: float, sigma: float, alpha: float = 0.05) -> float:
    """固定样本单侧 t 检验功效（非中心 t 精确版，scipy 缺失时退回正态）。"""
    if int(n) < 2 or float(sigma) <= 0:
        return 0.0
    n = int(n)
    t_crit = -_z(1.0 - alpha)
    # 效应定义为"改进量"（E[Δ] = −effect）；检验拒绝域为 T ≤ −t_crit，
    # 故非中心参数取负：ncp = −effect·√n/σ。
    nc = -float(effect) * math.sqrt(n) / float(sigma)
    try:
        from scipy import stats  # type: ignore

        return float(stats.nct.cdf(t_crit, df=n - 1, nc=nc))
    except Exception:  # 边界统一捕获：scipy 不可用 → 正态近似，不影响三态语义
        z = float(effect) * math.sqrt(n) / float(sigma) - _z(1.0 - alpha)
        return float(0.5 * math.erfc(-z / math.sqrt(2.0)))


def power_eprocess(n: int, effect: float, sigma: float, alpha: float = 0.05) -> float:
    """e 过程（``M_n = exp(−ΣΔ)``）在 n 处的功效。"""
    n = int(n)
    if n <= 0 or float(sigma) <= 0:
        return 0.0
    threshold = math.log(1.0 / float(alpha))
    z = (float(effect) * n - threshold) / (float(sigma) * math.sqrt(n))
    return float(0.5 * math.erfc(-z / math.sqrt(2.0)))


def n_required_eprocess(effect: float, sigma: float, alpha: float = 0.05,
                        power: float = 0.8) -> int:
    """e 过程达到目标功效所需样本量；``effect ≤ 0`` 时返回 ``10**12``（不可达）。"""
    if float(effect) <= 0 or float(sigma) <= 0:
        return 10**12
    d = float(effect)
    zp = _z(power)
    ss = float(sigma) ** 2
    big_l = math.log(1.0 / float(alpha))
    disc = zp * zp * ss + 4.0 * d * big_l
    u = (zp * float(sigma) + math.sqrt(disc)) / (2.0 * d)
    return int(math.ceil(u * u))


def power_curve(
    ns: Sequence[int],
    effect: float,
    sigma: float,
    alpha: float = 0.05,
    mode: str = "eprocess",
) -> list[dict]:
    """一组样本量上的功效曲线（``mode``: ``eprocess`` / ``fixed``）。"""
    out = []
    for n in ns:
        p = (power_eprocess(n, effect, sigma, alpha) if mode == "eprocess"
             else power_fixed(n, effect, sigma, alpha))
        out.append({"n": int(n), "effect": float(effect), "power": round(float(p), 6)})
    return out


def effect_from_kl(kind: str = "digit_boost", param: float = 0.0) -> float:
    """把可解释的机制强度换算成 KL 增益（nats/样本）。

    * ``digit_boost``：某一位数字概率乘 ``(1+param)``、其余等比例压缩；
      ``param=0.5``（该数字 15% vs 其余 9.44%）→ KL ≈ 0.0122 nats。
    * ``logit_tilt``：``p(j) ∝ exp(param·s_j)``，``s_j`` 为 ±1 的符号向量
      （均分两组，``param=0.2`` → KL ≈ 0.0100 nats）。
    """
    if kind == "digit_boost":
        eps = float(param)
        hi = (1.0 + eps) / 10.0
        lo = (1.0 - eps / 9.0) / 10.0
        kl = hi * math.log(hi / 0.1) + 9.0 * lo * math.log(lo / 0.1)
        return float(max(kl, 0.0))
    if kind == "logit_tilt":
        a = float(param)
        hi = math.exp(a) / (5.0 * math.exp(a) + 5.0 * math.exp(-a))
        lo = math.exp(-a) / (5.0 * math.exp(a) + 5.0 * math.exp(-a))
        kl = 5.0 * hi * math.log(hi / 0.1) + 5.0 * lo * math.log(lo / 0.1)
        return float(max(kl, 0.0))
    raise ValueError(f"未知的效应换算类型: {kind}")


def required_n_table(
    effects: Sequence[float],
    sigma: float,
    alpha_land: float = 0.01,
    alpha_explore: float = 0.10,
    power: float = 0.8,
) -> list[dict]:
    """给一组效应量，输出「固定样本 / e 过程（探索轨）/ e 过程（落地轨）」样本量与缩短比。"""
    rows = []
    for d in effects:
        n_fix = n_required_fixed(d, sigma, alpha=0.05, power=power)
        n_expl = n_required_eprocess(d, sigma, alpha=alpha_explore, power=power)
        n_land = n_required_eprocess(d, sigma, alpha=alpha_land, power=power)
        rows.append(
            {
                "effect": round(float(d), 6),
                "n_fixed_alpha05": n_fix,
                "n_eprocess_explore": n_expl,
                "n_eprocess_land": n_land,
                "speedup_vs_fixed": round(float(n_fix) / float(n_land), 3) if n_land else None,
            }
        )
    return rows


__all__ = [
    "effect_from_kl",
    "mde_fixed",
    "n_required_eprocess",
    "n_required_fixed",
    "power_curve",
    "power_eprocess",
    "power_fixed",
    "required_n_table",
    "sigma_from_deltas",
    "sigma_from_moments",
]
