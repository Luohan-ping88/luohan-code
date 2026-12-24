"""预测技能可识别性边界（Skill Identifiability Bound, SIB）——纯函数、零副作用。

## 为什么需要

排列五每期每位独立均匀抽 10 个数字（``P(单个数字)=0.1``）。任何"提高命中率"的
宣称，本质上都是「真实命中率 p1 是否显著高于基线 p0」的二项假设检验。问题是：
**在现有样本量 n 下，多小的提升才可能被看见？** 低于这个量级的差异，无论方向
如何，都是不可识别的——它不是"证据弱"，而是**根本不可能被证据支持**。

历史教训：自学习/影子门反复出现「本轮 Top-1 比上轮高 1.2pp，判定策略有效」这类
结论。以 340 期的 Top-1 为例，其最小可检出效应（MDE）约 4~5pp：1.2pp 的波动
连零假设的噪声都不如，把它当证据等于把随机数当因果。本模块把这条边界写成
可调用、可复核的函数，供评测脚本与门控直接引用，而不是每处各写一遍近似公式。

## 三条口径（互为交叉验证）

1. **正态近似（设计口径）**：经典样本量公式
   ``n ≥ (z_{1-α'}·√(p0(1-p0)) + z_{1-β}·√(p1(1-p1)))² / δ²``。
   与 ``monthly_scorecard.mde_pp`` 的冻结式 ``Z_SUM·√(p0(1-p0)/n)`` 相比，
   本式多保留 ``p1`` 项（对方把 ``p1`` 近似成 ``p0``），单侧/双侧可切换。
2. **精确二项（判定口径）**：给定 n 与 p1，用真实二项分布算拒绝域与功效，
   对 δ 二分反解 MDE。小样本（n < 200）下与正态近似偏差可达 30%+，
   因此**判定一律用精确口径**，正态式只用于快速估算与设计。
3. **大偏差（下界口径，Stein 引理）**：对简单对简单检验，
   ``lim_{n→∞} (1/n)·ln β_n = -D(p1‖p0)``（D 为 KL 散度）
   ⇒ 任何检验要把第二类错误压到 β，样本量至少是 ``ln(1/β)/D(p1‖p0)`` 的量级。
   本模块取 ``n_stein = (ln(1/α') + ln(1/β)) / D(p1‖p0)`` 作为**保守设计下界**，
   并用蒙特卡洛证明它在该点确实达到目标功效（见 tests/unit/test_skill_identifiability.py）。

## 序贯口径（SPRT）

固定 n 的检验要等到样本凑齐才能下结论。Wald 序贯概率比检验把「继续观察 vs 收工」
写成对数似然比的两条边界 ``A=ln((1-β)/α)``、``B=ln(β/(1-α))``，
期望样本量 ``E[N|H1] ≈ [(1-β)A + βB] / D(p1‖p0)``。
对 n≈7000 的 Top-1 技能检验，序贯口径在真实有效时应比固定 n 省 30%~50% 的样本，
这是「每晚都看一次命中率」这类日常监控唯一在统计上站得住的做法。

## 多重检验税

5 个位置 × 6 个模型 = 30 个假设同批比较。Bonferroni 把单测 α 压到 α/m，
样本量需求按 ``(z_{1-α/m}+z_{1-β})²/(z_{1-α}+z_{1-β})²`` 膨胀——
实测 m=30 时为 **2.31 倍**（m=5 为 1.62 倍），即"同时看 30 个模型"要多付一倍
以上的样本。这部分成本必须显式记账，否则「总有一个模型看起来更准」必然出现
（选择效应）。

## 边界

纯函数、不读文件、不写文件、不 import 模型或训练模块；只依赖 ``math``/``numpy``/
``scipy.stats``。所有随机性出现在调用方（脚本/测试），本模块自身确定性。
"""

from __future__ import annotations

import math

import numpy as np
from scipy import stats

__all__ = [
    "classify_claim",
    "identifiability_table",
    "kl_bernoulli",
    "mde_exact",
    "mde_normal",
    "multiple_testing_tax",
    "n_required_normal",
    "n_required_stein",
    "sprt_bounds",
    "sprt_expected_n",
]

_EPS = 1e-12


# ──────────────────────────────────────────────────────────────
#  基础量
# ──────────────────────────────────────────────────────────────
def kl_bernoulli(p: float, q: float) -> float:
    """两个伯努利分布的 KL 散度 ``D(p‖q)``（nat）。

    约定：``0·ln(0/q) = 0``，``1·ln(1/1) = 0``；p 或 q 越界抛 ValueError。
    """
    if not (0.0 <= p <= 1.0) or not (0.0 <= q <= 1.0):
        raise ValueError(f"概率越界: p={p}, q={q}")
    out = 0.0
    if p > 0.0:
        out += p * math.log(p / max(q, _EPS))
    if p < 1.0:
        out += (1.0 - p) * math.log((1.0 - p) / max(1.0 - q, _EPS))
    return out


def _alpha_eff(alpha: float, two_sided: bool) -> float:
    return alpha / 2.0 if two_sided else alpha


def mde_normal(n: int, p0: float, alpha: float = 0.05, power: float = 0.8,
               two_sided: bool = True) -> float:
    """正态近似最小可检出效应（绝对命中率差，0~1）。

    与 ``monthly_scorecard.mde_pp`` 的区别：保留 ``p1`` 方差项，且可双侧。
    ``two_sided=True`` 时把 α 劈成两半（与双侧检验的真实拒绝域一致）。
    """
    if n <= 0:
        return float("nan")
    a = _alpha_eff(alpha, two_sided)
    z_a = stats.norm.ppf(1.0 - a)
    z_b = stats.norm.ppf(power)
    # 先解 n = (z_a√(p0q0) + z_b√(p1q1))²/δ²，p1 = p0+δ；对 δ 做不动点迭代
    delta = max(p0 * (1 - p0), _EPS)  # 初始猜测（保守偏大），随后收缩
    for _ in range(100):
        p1 = min(max(p0 + delta, _EPS), 1.0 - _EPS)
        num = z_a * math.sqrt(max(p0 * (1 - p0), _EPS)) + z_b * math.sqrt(
            max(p1 * (1 - p1), _EPS)
        )
        new = num / math.sqrt(n)
        if abs(new - delta) < 1e-10:
            delta = new
            break
        delta = 0.5 * (delta + new)
    return float(delta)


def n_required_normal(delta: float, p0: float, alpha: float = 0.05, power: float = 0.8,
                      two_sided: bool = True) -> float:
    """达到目标功效所需样本量（正态近似，向上取整）。"""
    if not 0.0 < delta < 1.0 - p0:
        raise ValueError(f"效应量越界: delta={delta}, p0={p0}")
    a = _alpha_eff(alpha, two_sided)
    z_a = stats.norm.ppf(1.0 - a)
    z_b = stats.norm.ppf(power)
    p1 = p0 + delta
    num = z_a * math.sqrt(max(p0 * (1 - p0), _EPS)) + z_b * math.sqrt(
        max(p1 * (1 - p1), _EPS)
    )
    return float(math.ceil((num / delta) ** 2))


def n_required_stein(delta: float, p0: float, alpha: float = 0.05,
                     power: float = 0.8, two_sided: bool = True) -> float:
    """Stein 引理给出的样本量下界（保守设计值）。

    ``n ≥ (ln(1/α') + ln(1/β)) / D(p1‖p0)``，其中 α' 为单/双侧折算后的单侧水平。
    该式来自「第二类错误按 ``exp(-nD)`` 衰减」这一大偏差速率，因此**任何**检验
    都不能显著优于它；把它当作设计下界是安全的（实测在该 n 处精确功效 ≥ 目标）。
    """
    if not 0.0 < delta < 1.0 - p0:
        raise ValueError(f"效应量越界: delta={delta}, p0={p0}")
    a = _alpha_eff(alpha, two_sided)
    d = kl_bernoulli(p0 + delta, p0)
    if d <= _EPS:
        return float("inf")
    return float(math.ceil((math.log(1.0 / a) + math.log(1.0 / (1.0 - power))) / d))


def _binom_power(n: int, p0: float, p1: float, alpha: float, two_sided: bool) -> float:
    """精确二项检验（正态近似拒绝域 k）在真值 p1 下的功效。

    拒绝域用二项分布自身反解：单侧 ``k = min{k: P(X≥k|p0) ≤ α}``；
    双侧用尾部各 α/2 的两侧拒绝域并集（保守实现，与常见 binomtest 一致）。
    """
    if n <= 0:
        return 0.0
    a = _alpha_eff(alpha, two_sided)
    lo = 0
    hi = n
    # 单侧：最小的 k 使 SF(k-1) <= a
    while lo < hi:
        mid = (lo + hi) // 2
        if stats.binom.sf(mid - 1, n, p0) <= a:
            hi = mid
        else:
            lo = mid + 1
    k_up = lo
    p_upper = float(stats.binom.sf(k_up - 1, n, p1)) if k_up <= n else 0.0
    if not two_sided:
        return p_upper
    # 下侧：最大的 k 使 CDF(k) <= a
    lo, hi = -1, n - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if stats.binom.cdf(mid, n, p0) <= a:
            lo = mid
        else:
            hi = mid - 1
    k_low = lo
    p_lower = float(stats.binom.cdf(k_low, n, p1)) if k_low >= 0 else 0.0
    return p_upper + p_lower


def mde_exact(n: int, p0: float, alpha: float = 0.05, power: float = 0.8,
              two_sided: bool = False, tol: float = 1e-6) -> float:
    """精确二项口径的 MDE：对 δ 二分，直到精确功效达到目标。

    小样本下与 :func:`mde_normal` 可能相差 30% 以上；**判定一律用本函数**。
    返回 ``nan`` 表示即使 δ 取到 ``1-p0`` 也达不到目标功效（样本量根本不够）。
    """
    if n <= 0:
        return float("nan")
    lo, hi = 0.0, 1.0 - p0 - _EPS
    if _binom_power(n, p0, p0 + hi, alpha, two_sided) < power:
        return float("nan")
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _binom_power(n, p0, p0 + mid, alpha, two_sided) >= power:
            hi = mid
        else:
            lo = mid
        if hi - lo < tol:
            break
    return float(hi)


# ──────────────────────────────────────────────────────────────
#  序贯检验（SPRT）
# ──────────────────────────────────────────────────────────────
def sprt_bounds(alpha: float = 0.05, power: float = 0.8) -> dict:
    """Wald SPRT 的对数似然比边界（命中记 ``ln(p1/p0)``，未中记 ``ln((1-p1)/(1-p0))``）。"""
    beta = 1.0 - power
    return {
        "log_A": math.log((1.0 - beta) / alpha),   # 达到即接受 H1
        "log_B": math.log(beta / (1.0 - alpha)),   # 达到即接受 H0
        "alpha": alpha,
        "power": power,
    }


def sprt_expected_n(p0: float, p1: float, alpha: float = 0.05, power: float = 0.8) -> dict:
    """Wald 近似期望样本量（ASN）。H1 为真时看 ``e_n_h1``，H0 为真时看 ``e_n_h0``。

    公式：``E[N|H1] = [(1-β)A + βB] / D(p1‖p0)``、``E[N|H0] = [(1-α)A + αB] / D(p0‖p1)``。
    与固定 n 检验的 n 之比即序贯检验的样本节省（<1 即更省）。
    """
    if not (0.0 < p0 < 1.0 and 0.0 < p1 < 1.0):
        raise ValueError("p0/p1 必须在 (0,1) 内")
    b = sprt_bounds(alpha, power)
    beta = 1.0 - power
    a_log, b_log = b["log_A"], b["log_B"]
    d1 = kl_bernoulli(p1, p0)
    d0 = kl_bernoulli(p0, p1)
    e1 = ((1.0 - beta) * a_log + beta * b_log) / max(d1, _EPS)
    e0 = ((1.0 - alpha) * a_log + alpha * b_log) / max(d0, _EPS)
    return {
        "e_n_h1": float(e1),
        "e_n_h0": float(e0),
        "kl_h1_vs_h0": d1,
        "kl_h0_vs_h1": d0,
        **b,
    }


# ──────────────────────────────────────────────────────────────
#  多重检验税
# ──────────────────────────────────────────────────────────────
def multiple_testing_tax(m: int, alpha: float = 0.05) -> float:
    """同批比较 m 个假设（Bonferroni）导致的样本量膨胀倍数。

    ``(z_{1-α/m} + z_{power})² / (z_{1-α} + z_{power})²``（单侧口径）。
    实测：m=5 → 1.62 倍；m=30（5 位置 × 6 模型）→ **2.31 倍**。
    即「同时看 30 个模型」要多付一倍以上的样本，这部分成本必须显式记账。
    """
    if m < 1:
        raise ValueError("m 必须 ≥ 1")
    z0 = stats.norm.ppf(1.0 - alpha)
    z1 = stats.norm.ppf(1.0 - alpha / m)
    z_p = stats.norm.ppf(0.8)
    return float(((z1 + z_p) / (z0 + z_p)) ** 2)


# ──────────────────────────────────────────────────────────────
#  判定与报告
# ──────────────────────────────────────────────────────────────
def classify_claim(
    hits: int,
    n: int,
    p0: float,
    alpha: float = 0.05,
    power: float = 0.8,
    two_sided: bool = False,
) -> dict:
    """给一条「命中率优于基线」的宣称下三态判定。

    * ``SIGNIFICANT_UP``   —— 精确二项检验拒绝 H0 且方向向上（可作证据）；
    * ``SIGNIFICANT_DOWN`` —— 显著低于基线（退化，必须告警）；
    * ``UNDERPOWERED``     —— 观测效应低于本样本量 MDE（**不可识别**，不得当证据）；
    * ``INDISTINGUISHABLE``—— 效应够大但未达显著（继续观察，不是失败）。
    """
    if n <= 0:
        raise ValueError("n 必须 > 0")
    p_hat = hits / float(n)
    pval = float(stats.binomtest(hits, n, p0, alternative="two-sided" if two_sided else "greater").pvalue)
    mde = mde_exact(n, p0, alpha=alpha, power=power, two_sided=two_sided)
    observed = p_hat - p0
    if pval < alpha and observed > 0:
        verdict = "SIGNIFICANT_UP"
    else:
        # 退化方向（向下）单独判：用单侧 opposite 检验，避免被 greater 掩掉
        pval_down = float(stats.binomtest(hits, n, p0, alternative="less").pvalue)
        if pval_down < alpha:
            verdict = "SIGNIFICANT_DOWN"
        elif math.isnan(mde) or abs(observed) < mde:
            verdict = "UNDERPOWERED"
        else:
            verdict = "INDISTINGUISHABLE"
    return {
        "n": int(n),
        "hits": int(hits),
        "p0": float(p0),
        "p_hat": float(p_hat),
        "observed_delta": float(observed),
        "p_value": pval,
        "mde_exact": None if math.isnan(mde) else float(mde),
        "mde_normal": float(mde_normal(n, p0, alpha=alpha, power=power, two_sided=two_sided)),
        "verdict": verdict,
    }


def identifiability_table(
    n: int,
    p0_list=(0.1, 0.3, 0.8),
    alpha: float = 0.05,
    power: float = 0.8,
    cycles_per_year: int = 365,
) -> list[dict]:
    """给定样本量，逐基线输出「当前可识别的最小效应」与「各目标效应所需样本」。

    ``p0=0.1`` = Top-1 命中、``0.3`` = Top-3 命中、``0.8`` = 逐位命中（5 位齐中）。
    """
    out = []
    for p0 in p0_list:
        row = {
            "p0": float(p0),
            "n": int(n),
            "mde_exact": mde_exact(n, p0, alpha=alpha, power=power, two_sided=False),
            "mde_normal_onesided": mde_normal(n, p0, alpha=alpha, power=power, two_sided=False),
            "mde_normal_twosided": mde_normal(n, p0, alpha=alpha, power=power, two_sided=True),
        }
        need = {}
        for delta in (0.005, 0.01, 0.02, 0.05):
            if delta < 1.0 - p0:
                n_req = n_required_normal(delta, p0, alpha=alpha, power=power, two_sided=False)
                need[f"delta_{delta:g}"] = {
                    "n_normal": n_req,
                    "years_at_current_rate": float(n_req / max(cycles_per_year, 1)),
                }
        row["required_n"] = need
        row["multiple_testing_tax_m30"] = multiple_testing_tax(30, alpha=alpha)
        out.append(row)
    return out


def _sprt_sim(p0: float, p1: float, alpha: float, power: float, max_n: int,
              reps: int, rng: np.random.Generator) -> dict:
    """SPRT 蒙特卡洛（供脚本/测试复核序贯口径的 OC 与 ASN）。"""
    b = sprt_bounds(alpha, power)
    a_log, b_log = b["log_A"], b["log_B"]
    inc_hit = math.log(p1 / p0)
    inc_miss = math.log((1 - p1) / (1 - p0))
    out = {}
    for tag, true_p in (("h0", p0), ("h1", p1)):
        rejects = 0
        lengths = np.empty(reps, dtype=np.int64)
        for i in range(reps):
            llr = 0.0
            k = 0
            while k < max_n:
                k += 1
                llr += inc_hit if rng.random() < true_p else inc_miss
                if llr >= a_log:
                    rejects += 1
                    break
                if llr <= b_log:
                    break
            lengths[i] = k
        out[tag] = {
            "p_reject": rejects / float(reps),
            "asn": float(lengths.mean()),
        }
    return out
