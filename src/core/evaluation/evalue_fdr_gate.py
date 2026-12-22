"""e-值多重检验门（e-BH / 时间一致分配）—— 把「每期 BH」升级为「可累加、可续看」的证据账。

## 为什么要动它（现行口径的漏洞不是口味问题）

``hypothesis_miner`` 每批检验 ~120 个假设（24 类通道 × 5 个位置），且**通道彼此强相关**：
同一位置的通道共用同一串数字，只是取键方式不同（lag-k / 期号模 m / 和值模 m …）。
现行做法是 p 值 + Benjamini–Hochberg，而 BH 的 FDR ≤ α 需要 **PRDS 或独立**，
我们无法证明这些通道满足 PRDS ⇒ 每期那个「α=0.05」是一个未验证的承诺。

更要紧的是**跨期累积**：台账每期挖一批、保留 60 轮。即使每期 FDR ≤ 5%，
60 轮下来「至少出现一个假 survivor」的概率远高于 5%（第 4 节的实验实测到 ~99%）。
也就是说：日循环跑一个季度，几乎必然往「候选通道台账」里塞进至少一条假发现。

## 形式化

**定义 1（e-值）** 对原假设 H，非负统计量 ``E`` 满足 ``E_H[E] ≤ 1`` 即 e-值；
若 ``(E_t)`` 是均值为 1 的非负鞅，则称任意时有效（anytime-valid）。

**定义 2（马尔可夫/ville 拒绝）** 拒绝 ``H`` 当 ``E ≥ 1/α_t``，则
``P_H(E ≥ 1/α_t) ≤ α_t·E_H[E] ≤ α_t``。这是本模块所有门槛的唯一来源。

单个通道：逐样本差 ``d_t = NLL(模型) − NLL(均匀)``（越小越好），令 ``X_t = −d_t``，
``H0: E[X_t|F_{t−1}] ≤ 0``（没有可复现增益）。裁剪 ``|d| ≤ c`` 后：

    log M_n(λ) = Σ_t [λ·X_t − λ²c²/8]

由 Hoeffding 引理（``E[X|F] ≤ 0``、``|X| ≤ c`` 时 ``E[e^{λX − λ²c²/8}|F] ≤ 1``），
``M_n`` 是均值为 1 的非负鞅 ⇒ e-值且任意停时有效。λ 取**可预测**的 plug-in

    λ_t = clip(4·μ̂_{t−1}/c², 0, κ_max/c²)，  μ̂_{t−1} = S_{t−1}/(t−1)

只依赖 ``F_{t−1}``，故逐期条件 Hoeffding 仍成立。网格混合 ``M̄ = mean_λ M(λ)``
仍是 e-值（凸组合保鞅性），用来对冲「λ 猜错」。

**e-BH 过程**（Wang & Ramdas 2022）：``e_(1) ≥ … ≥ e_(m)``，
``k̂ = max{k : e_(k) ≥ m/(α·k)}``，拒绝前 ``k̂`` 个 ⇒ **任意相依下 FDR ≤ α**。

**时间一致分配（本模块新增）**：取 ``α_t = α·6/(π²t²)``（``Σ_t α_t = α``），
第 t 期用门槛 ``1/α_t`` 判定，则对**整条流**（含无穷多期）

    P(∃t, ∃h: 假拒绝) ≤ Σ_t Σ_h P(E_{t,h} ≥ 1/α_t) ≤ Σ_t m_t·α_t ≤ (max_t m_t)·α

即「整条流的 FWER ≤ (max_t m_t)·α」，用 ``α_t = α_t/m_t`` 归一后可做到 FWER ≤ α。
这条是**自证**的（并集界 + 马尔可夫），不依赖任何跨期独立性假设。

## 边界（不粉饰）

* 裁剪 ``|d| ≤ c`` 是前提。``psg.delta_nll`` 在概率被 clamp 到 1e-12 时可达 27.6，
  故本模块把裁剪次数作为一等公民返回（``clip_events``），>0 即代表界不够、可审计。
  默认 ``c = 8.0`` 由平滑概率推出：``NLL_max = log(2(N+5)) ≤ 9.75``（N≤7800），
  ``ΔNLL_max = 9.75 − log10 ≈ 7.45 < 8``。
* e-值对**任意停时**有效 ≠ 对**任意选择**有效：先跑完再挑通道仍会过拟合，
  所以双段复制（发现段 → 复制段）必须保留，e-BH 只替换「段内多重比较」这一层。
* e-BH 比 BH 保守（门槛 ``m/(αk)`` 远大于 p 值的 ``αk/m``），单通道需 ``e ≥ 2400``
  （m=120, α=0.05 时）才可能被拒。这是「免 PRDS 前提」的价格，第 4 节量化给出。
* 时间一致分配的 ``1/α_t`` 极其严格（t=60 时需 ``e ≥ 1.2e4``），设计定位是
  **流级审计指标 / 影子门**，不是每期淘汰通道的主判定。
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

__all__ = [
    "DEFAULT_CLIP",
    "DEFAULT_KAPPA_GRID",
    "StreamGateLedger",
    "betting_log_evalue",
    "bh_rejections",
    "by_rejections",
    "clip_deltas",
    "ebh",
    "fdr_power",
    "fixed_lambda_log_evalue",
    "fixed_mixture_log_evalue_from_stats",
    "log_evalue",
    "run_gate",
]

# ΔNLL 的裁剪界（见模块文档「边界」：平滑概率下 max|ΔNLL| ≈ 7.45）。
DEFAULT_CLIP = 8.0

# λ 网格以 κ = λ·c² 的无量纲形式给出：最优 λ* = 4δ/c²，δ 为真实增益。
# κ ∈ [0.05, 1.6]（公比 2）覆盖 δ ∈ [0.0125, 0.4]，与 c 的大小解耦；
# 网格越大功率损失 log|Λ| 越大，6 个点是「覆盖 vs 惩罚」的折中（见理论文档 §4.3）。
DEFAULT_KAPPA_GRID: tuple[float, ...] = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6)


def clip_deltas(deltas: Iterable[float], c: float = DEFAULT_CLIP) -> tuple[list[float], int]:
    """把逐样本 ΔNLL 裁剪到 ``[−c, c]``，返回 (裁剪后序列, 裁剪次数)。

    非有限值（NaN/inf）直接丢弃（不计裁剪），它们是采样缺口而非极端证据。
    """
    c = float(c)
    out: list[float] = []
    clipped = 0
    if deltas is None:
        return out, clipped
    for raw in deltas:
        try:
            v = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(v):
            continue
        if v > c:
            v = c
            clipped += 1
        elif v < -c:
            v = -c
            clipped += 1
        out.append(v)
    return out, clipped


def fixed_lambda_log_evalue(xs: Sequence[float], c: float, lam: float) -> float:
    """固定 λ 的 Hoeffding 对数 e-值：``Σ(λx − λ²c²/8)``（x = −ΔNLL）。"""
    if not xs or lam <= 0:
        return 0.0
    c = float(c)
    penalty = (lam * lam) * (c * c) / 8.0
    s = 0.0
    for x in xs:
        s += lam * float(x) - penalty
    return s


def betting_log_evalue(xs: Sequence[float], c: float, kappa_max: float = 4.0) -> float:
    """可预测 plug-in 的对数 e-值（O(n) 递推，λ_t 只用 t 之前的信息）。"""
    c2 = float(c) * float(c)
    if c2 <= 0 or not xs:
        return 0.0
    lam_cap = float(kappa_max) / c2
    total = 0.0
    s = 0.0
    for t, x in enumerate(xs, start=1):
        mu = s / (t - 1) if t > 1 else 0.0
        lam = 4.0 * mu / c2
        lam = 0.0 if lam < 0.0 else min(lam, lam_cap)
        total += lam * float(x) - (lam * lam) * c2 / 8.0
        s += float(x)
    return total


def _logmeanexp(values: Sequence[float]) -> float:
    """log(mean(exp(v))) 的数值稳定实现。"""
    if not values:
        return 0.0
    m = max(values)
    if m == -math.inf:
        return -math.inf
    acc = 0.0
    for v in values:
        acc += math.exp(v - m)
    return m + math.log(acc / len(values))


def log_evalue(
    deltas: Iterable[float],
    c: float = DEFAULT_CLIP,
    kappa_grid: Sequence[float] = DEFAULT_KAPPA_GRID,
    kappa_max: float = 4.0,
) -> dict:
    """单通道 e-值：固定 κ 网格 + 可预测 betting 分量，再做等权平均混合。"""
    xs, clipped = clip_deltas(deltas, c)
    if not xs:
        return {"n": 0, "log_e": 0.0, "e": 1.0, "clip_events": clipped}
    # 统一成 X = −ΔNLL（越大越好），下面的构造都以 X 为「证据变量」
    xs = [-d for d in xs]
    c2 = float(c) * float(c)
    parts = [fixed_lambda_log_evalue(xs, c, float(k) / c2) for k in kappa_grid]
    parts.append(betting_log_evalue(xs, c, kappa_max))
    log_e = _logmeanexp(parts)
    e = math.exp(log_e) if log_e < 700.0 else 1e300
    return {"n": len(xs), "log_e": float(log_e), "e": float(e), "clip_events": int(clipped)}


def fixed_mixture_log_evalue_from_stats(
    delta_sum: float,
    n: int,
    c: float = DEFAULT_CLIP,
    kappa_grid: Sequence[float] = DEFAULT_KAPPA_GRID,
) -> dict:
    """只用 ``(ΣΔNLL, n)`` 算固定 κ 混合对数 e-值（无需保留逐样本数组）。

    与 :func:`fixed_lambda_log_evalue` 等价：``Σ(λx − λ²c²/8) = λ·(−Σd) − n·λ²c²/8``，
    代入 ``λ = κ/c²`` 得 ``κ·(−Σd)/c² − n·κ²/(8c²)``。挖掘器/台账只存一阶和时用它。
    """
    n = int(n or 0)
    if n <= 0:
        return {"n": 0, "log_e": 0.0, "e": 1.0}
    c2 = float(c) * float(c)
    s = -float(delta_sum)
    parts = []
    for k in kappa_grid:
        lam = float(k) / c2
        parts.append(lam * s - n * (lam * lam) * c2 / 8.0)
    log_e = _logmeanexp(parts)
    e = math.exp(log_e) if log_e < 700.0 else 1e300
    return {"n": n, "log_e": float(log_e), "e": float(e)}


def ebh(evalues: Sequence[float], alpha: float = 0.05) -> dict:
    """e-BH 过程：``k̂ = max{k : e_(k) ≥ m/(α·k)}``，任意相依下 FDR ≤ α。"""
    vals = [float(e) for e in evalues]
    m = len(vals)
    if m == 0 or alpha <= 0:
        return {"m": 0, "k": 0, "threshold": None, "rejected": []}
    order = sorted(range(m), key=lambda i: (-vals[i], i))
    k_hat = 0
    for rank, idx in enumerate(order, start=1):
        if vals[idx] >= m / (float(alpha) * rank):
            k_hat = rank
    threshold = (m / (float(alpha) * k_hat)) if k_hat else None
    return {
        "m": m,
        "k": int(k_hat),
        "threshold": None if threshold is None else float(threshold),
        "rejected": sorted(int(order[i]) for i in range(k_hat)),
    }


def bh_rejections(pvalues: Sequence[float], alpha: float = 0.05) -> dict:
    """对照用的 BH 拒绝集（自足实现，口径与 ``src.core.stats.bh_qvalues`` 一致）。"""
    pv = [float(p) for p in pvalues]
    m = len(pv)
    if m == 0 or alpha <= 0:
        return {"m": 0, "k": 0, "rejected": []}
    order = sorted(range(m), key=lambda i: (pv[i], i))
    k_hat = 0
    for rank, idx in enumerate(order, start=1):
        if pv[idx] <= float(alpha) * rank / m:
            k_hat = rank
    return {"m": m, "k": int(k_hat), "rejected": sorted(order[:k_hat])}


def by_rejections(pvalues: Sequence[float], alpha: float = 0.05) -> dict:
    """Benjamini–Yekutieli：``p_(k) ≤ α·k/(m·H_m)``，任意相依下 FDR ≤ α。"""
    pv = [float(p) for p in pvalues]
    m = len(pv)
    if m == 0 or alpha <= 0:
        return {"m": 0, "k": 0, "rejected": []}
    h_m = sum(1.0 / i for i in range(1, m + 1))
    order = sorted(range(m), key=lambda i: (pv[i], i))
    k_hat = 0
    for rank, idx in enumerate(order, start=1):
        if pv[idx] <= float(alpha) * rank / (m * h_m):
            k_hat = rank
    return {"m": m, "k": int(k_hat), "rejected": sorted(order[:k_hat])}


class StreamGateLedger:
    """跨期（流级）证据门：``α_t = α·6/(π²t²)/m_t``，整条流 FWER ≤ α。

    设计定位是**影子审计**：它回答「这一轮之后，台账里是否可能已经混入假发现」，
    用极严的门槛换取无条件的流级保证；不替换每期 e-BH/BH 的主判定。
    """

    def __init__(self, alpha: float = 0.05) -> None:
        self.alpha = float(alpha)

    def level(self, t: int, m: int = 1) -> float:
        """第 t 期（从 1 起）在 m 个假设下的分配水平。"""
        t = max(int(t), 1)
        m = max(int(m), 1)
        return self.alpha * (6.0 / (math.pi**2 * t * t)) / m

    def threshold(self, t: int, m: int = 1) -> float:
        """第 t 期的 e-值门槛 1/α_t（>1）。"""
        return 1.0 / self.level(t, m)

    def judge(self, evalues: Sequence[float], t: int) -> dict:
        """按第 t 期门槛判定，返回是否越界与越界通道（下标）。"""
        m = len(evalues)
        if m == 0:
            return {"t": int(t), "m": 0, "level": None, "threshold": None, "rejected": []}
        lvl = self.level(t, m)
        thr = 1.0 / lvl
        rej = [i for i, e in enumerate(evalues) if float(e) >= thr]
        return {
            "t": int(t),
            "m": int(m),
            "level": float(lvl),
            "threshold": float(thr),
            "rejected": rej,
        }


def fdr_power(rejected: Iterable[int], is_null: Sequence[bool]) -> dict:
    """由拒绝集与真值标签算 FDP（FDR 的单次实现）与功效。"""
    rej = list(rejected)
    if not rej:
        return {"n_rej": 0, "n_false": 0, "fdp": 0.0, "power": 0.0}
    false = sum(1 for i in rej if is_null[i])
    nonnull = sum(1 for v in is_null if not v)
    return {
        "n_rej": len(rej),
        "n_false": int(false),
        "fdp": float(false) / len(rej),
        "power": float(len(rej) - false) / nonnull if nonnull else 0.0,
    }


def run_gate(
    channels: Sequence[tuple[str, Sequence[float]]],
    alpha: float = 0.05,
    c: float = DEFAULT_CLIP,
) -> dict:
    """对一批通道跑「e 值 → e-BH」门，返回台账友好的 dict。"""
    names: list[str] = []
    evals: list[float] = []
    detail: list[dict] = []
    for name, deltas in channels:
        info = log_evalue(deltas, c=c)
        names.append(str(name))
        evals.append(float(info["e"]))
        detail.append({"channel": str(name), **info})
    res = ebh(evals, alpha=alpha)
    return {
        "alpha": float(alpha),
        "clip": float(c),
        "m": int(res["m"]),
        "k": int(res["k"]),
        "threshold": res["threshold"],
        "rejected": [names[i] for i in res["rejected"]],
        "channels": detail,
    }
