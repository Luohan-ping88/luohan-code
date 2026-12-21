"""重启混合 e-过程（Restart-Mixture E-detector, RME）—— 任意时有效的变点探测器。

## 它解决的问题

上一轮的 ``draw_process_monitor`` 用单一 e-process ``E_t = ∏_{u≤t} L_u``（KT 混合
似然比）做「开奖分布有没有变」的**任意时有效**检验。它的正确性无懈可击，但有一个
工程上致命的弱点：

    log E_t 在 H0 下是**负漂移**的随机游走（E log L_u = −KL(q̂_u‖p₀) < 0）。
    漂移持续越久，累积赤字越深。若变点发生在第 T 期，之后需要先"补回"约 cT 的
    赤字才开始报警 ⇒ 检出延迟 ≈ (log(1/α) + cT)/D，**随 T 线性恶化**。

真实产线关心的恰恰是"跑了两三年之后，摇奖机某天换了球"——即 T 很大的情形。

## 构造（重启混合）

对每个可能的变点 s ≥ 1，定义「从 s 期重启」的 e-process::

    E^{(s)}_t = 1 (t < s),    E^{(s)}_t = ∏_{u=s}^{t} L_u (t ≥ s)

取先验 ``π_s = 1/(s(s+1))``（= "p∼Uniform(0,1), s∼Geometric(p)" 的边缘先验，
因为 ∫₀¹ p(1−p)^{s−1} dp = 1/(s(s+1))），定义::

    M_t = Σ_{s=1}^{t} π_s · E^{(s)}_t

**命题 R1（O(1) 递推）**  ``M_t = L_t · (M_{t−1} + π_t)``，``M_0 = 0``。
证明：``M_t = Σ_{s≤t−1} π_s L_t E^{(s)}_{t−1} + π_t L_t = L_t(Σ_{s≤t−1} π_s E^{(s)}_{t−1} + π_t)``。

**命题 R2（任意时有效）**  令 ``M̃_t = M_t + Σ_{s>t} π_s = M_t + 1/(t+1)``。
``M̃_t`` 是 ``E_{H0}M̃_t = 1``、``M̃_0 = 1`` 的非负鞅（每个 ``E^{(s)}`` 是鞅，
常数权重凸组合仍是鞅，补上尾部质量后起点归 1）。Ville 不等式给出对一切 α∈(0,1)::

    P_{H0}(∃t: M̃_t ≥ 1/α) ≤ α

而 ``M_t ≤ M̃_t``，故用 ``M_t ≥ 1/α`` 判报警只会更保守（Type-I ≤ α 仍成立）。

**命题 R3（延迟）**  变点后，取 s≈T 的分量以速率 D=KL(p‖p₀) 增长，其先验惩罚为
``log(1/π_s) ≈ 2 log s``。故 RME 延迟 ≈ ``2 log T / D``（**对数**增长），而单 e-process
为 ``(log(1/α) + cT)/D``（**线性**增长）⇒ T 越大 RME 优势越大。

## 边界（不粉饰）

* ``L_u`` 必须是**可预测**的似然比（本仓库用 KT/Dirichlet(1/2) 预测分布 q̂_u），
  否则鞅性不成立，上面的界全部作废。
* 重启重置的是**资本记账**，不是预测器本身：所有分量的 ``L_u`` 共用同一个全局
  q̂_u。这仍然合法（每个分量都是可预测因子的乘积），只是不是"从 s 重新学习"的
  贝叶斯分量；代价是 s 很早的分量在变点后要靠 q̂ 的在线适应（O(log t/t) 后悔）。
* 本模块只提供统计量与报警判定；是否进入生产 verdict 由调用方决定（当前是
  **影子统计**，不改变 ``draw_process_monitor`` 的既有判定口径）。
"""

from __future__ import annotations

import math

__all__ = [
    "RestartMixtureAccumulator",
    "direct_mixture",
    "log_prior",
    "logaddexp",
]


def logaddexp(a: float, b: float) -> float:
    """稳定计算 log(exp(a)+exp(b))；任一为 -inf 时退化到另一个。"""
    if a == float("-inf"):
        return float(b)
    if b == float("-inf"):
        return float(a)
    m = a if a > b else b
    return float(m + math.log(math.exp(a - m) + math.exp(b - m)))


def log_prior(s: int) -> float:
    """变点先验 log π_s，π_s = 1/(s(s+1))（p∼U(0,1) 的几何混合先验）。"""
    if s < 1:
        raise ValueError(f"s 必须 ≥ 1: {s}")
    return -math.log(s) - math.log(s + 1)


class RestartMixtureAccumulator:
    """O(1) 内存/时间的重启混合 e-process 累加器。

    用法::

        acc = RestartMixtureAccumulator()
        for log_lr in log_likelihood_ratios:      # 每期一个可预测 log L_u
            acc.update(log_lr)
        acc.log_m          # log M_t（未补尾部质量）
        acc.log_m_augmented  # log M̃_t = log(M_t + 1/(t+1))，推荐用这个比阈值
        acc.alarm(alpha)   # M̃_t ≥ 1/α ⇔ 任意时有效报警

    注意：本类**不知道**数据分布，只消费 ``log L_u``。把 KT/下注/任意可预测
    似然比喂进来都能保持鞅性；喂进"开奖后才知道的量"会立刻破坏一切保证。
    """

    __slots__ = ("_t", "_log_m")

    def __init__(self, t: int = 0, log_m: float = float("-inf")):
        self._t = int(t)
        self._log_m = float(log_m)

    # ---- 增量 ---------------------------------------------------------

    def update(self, log_lr: float) -> float:
        """吃进一期 log 似然比，返回更新后的 log M_t。"""
        self._t += 1
        lp = log_prior(self._t)
        self._log_m = float(log_lr) + logaddexp(self._log_m, lp)
        return self._log_m

    # ---- 读数 ---------------------------------------------------------

    @property
    def t(self) -> int:
        return self._t

    @property
    def log_m(self) -> float:
        return self._log_m

    @property
    def log_m_augmented(self) -> float:
        """log M̃_t = log(M_t + 1/(t+1))：起点为 1 的鞅，Ville 界直接适用。"""
        if self._t == 0:
            return 0.0
        return logaddexp(self._log_m, -math.log(self._t + 1))

    @property
    def m_value(self) -> float:
        try:
            return float(math.exp(self._log_m))
        except OverflowError:  # 极端偏离下可超浮点上限
            return float("inf")

    def alarm(self, alpha: float) -> bool:
        """任意时有效报警：``M̃_t ≥ 1/α``。"""
        if not 0.0 < alpha < 1.0:
            raise ValueError(f"alpha 必须在 (0,1): {alpha}")
        return self.log_m_augmented >= math.log(1.0 / alpha)

    # ---- 序列化 -------------------------------------------------------

    def to_state(self) -> dict:
        lm = self._log_m
        return {"t": self._t, "log_m": lm if math.isfinite(lm) else None}

    @classmethod
    def from_state(cls, state: dict | None) -> RestartMixtureAccumulator:
        """从落盘状态恢复；字段缺失/损坏 → 冷启动（不抛给主链）。"""
        if not isinstance(state, dict):
            return cls()
        try:
            t = int(state.get("t", 0))
            lm = state.get("log_m")
            log_m = float("-inf") if lm is None else float(lm)
            return cls(t=max(t, 0), log_m=log_m)
        except (TypeError, ValueError):
            return cls()


def direct_mixture(log_lrs: list[float], t_max: int | None = None) -> float:
    """直接按定义算 ``M_{t_max} = Σ_{s≤t_max} π_s ∏_{u=s}^{t_max} L_u``。

    仅供**校验递推**（O(t²)），生产/在线路径一律走 :class:`RestartMixtureAccumulator`。
    """
    n = len(log_lrs) if t_max is None else int(t_max)
    if n <= 0:
        return float("-inf")
    terms = []
    for s in range(1, n + 1):
        acc = 0.0
        for u in range(s - 1, n):
            acc += float(log_lrs[u])
        terms.append(log_prior(s) + acc)
    m = max(terms)
    if m == float("-inf"):
        return float("-inf")
    return float(m + math.log(sum(math.exp(v - m) for v in terms)))
