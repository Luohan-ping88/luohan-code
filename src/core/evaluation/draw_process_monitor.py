"""开奖过程在线监测：任意时有效（anytime-valid）的序贯检验 + 变点检测。

## 为什么需要「监测开奖过程」而不是「继续拟合历史数字」

`information_channel_audit`（35 条通道）与 `hypothesis_miner`（120 条假设）在公开
信息集内全部不通过，`no_signal_gate` 因此把 8 码集合的使用权从噪声排序上收回。
但「当前窗口未检出边缘」不等于「以后也不会出现」：摇奖机老化、换球、程序版本
变更都可能**在某一期之后**改变数字分布。真正科学的做法不是断言"永远不可预测"，
而是**装一台校准好的探测器**：若分布真的变了，必须尽快报警；若没变，必须不报警。

本模块只做这一件事，并且用可证明的方式做：

* 边际偏离（某位某数字偏多/偏少）→ **下注混合 e-process**
  ``E_t = Σ_j Σ_λ w_jλ ∏_s (1 + λ(1{d_s = j} − 1/10))``；
* 序列相依（上期影响本期）→ **KT/Dirichlet(1/2) 混合似然比**（可预测得分 e-process）；
* 已知幅度变点 → **CUSUM**（阈值 h 时误报概率 ≤ e^{−h}，见命题 3）。

## 形式化（详见 docs/audit/draw_process_monitor_theory_20261220.md）

设 ``X_t ∈ {0,…,9}``，零假设 ``H0: X_t iid Uniform(10)``。

**命题 1（得分鞅）** 若 ``q_t(·)`` 是 ``F_{t−1}``-可测的概率向量，则
``M_t = ∏_{s≤t} 10·q_s(X_s)`` 是非负鞅，``E_{H0}M_t = 1``；等价地
``M_t = exp(−Σ_s ΔNLL_s)``（``ΔNLL`` 即 `proper_scoring_gate` 的配对差）。
由 Ville 不等式，任意 α∈(0,1)：``P_{H0}(∃t: M_t ≥ 1/α) ≤ α``——**任何时刻看都成立**，
这正是「每期都检查」的正确校准方式（固定窗口 t 检验不具备该性质）。

**命题 2（增长与延迟）** 若真分布为 p，则 ``E_p log M_t`` 的每期增速为
``KL(p‖u) − KL(p‖q)``；取 ``q→p`` 得最优增速 ``D = KL(p‖u)``，检出延迟约为
``log(1/α)/D``。用 KT 混合估计 q 时增速只损失 ``O(log t / t)`` 的后悔项。

**命题 3（CUSUM 误报界）** 增量 ``Z_t = log(p₁(X_t)/u(X_t))`` 满足
``E_{H0}e^{Z} = 1``；CUSUM ``S_t = max(0, S_{t−1}+Z_t)`` 在阈值 h 处
``P_{H0}(τ ≤ n) ≤ e^{−h}``（对一切 n），即 ``ARL0 ≥ e^h``。

**命题 4（无技能恒等式）** 对任何（可用全部历史的）策略，
``E_{H0}[1{top1 命中}] = 1/10``，``E_{H0}[8 码覆盖] = 0.8``（组合恒等式）。
故命中率的涨落本身是鞅，**不能**当作技能证据；技能证据只能是命题 1 的 e 值。

## 用法

在线：``run_and_persist(df)`` 每期调用一次，增量推进并落盘台账
``models/draw_process_monitor.json``（含逐位 e 值 / CUSUM / 最近若干期轨迹）。
离线复现：``scripts/analysis/draw_process_monitor_experiment.py``。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10
UNIFORM = 1.0 / N_DIGITS
LEDGER_PATH = Path(__file__).resolve().parents[3] / "models" / "draw_process_monitor.json"
CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "scheduler_config_v8.json"

DEFAULT_BETS: tuple[float, ...] = (0.1, 0.2, 0.5, 1.0, 2.0)
# 下注比例与「最优可检测偏移」的关系：增速 ≈ 0.9δλ − 0.045λ² ⇒ 最优点 λ* ≈ 10δ。
# 故网格必须覆盖小 λ（δ≈0.01–0.02 时 λ≈0.1–0.2），否则 2% 级别的机制性漂移会漏检。
DEFAULT_CUSUM_SHIFT = 0.02   # 已知变点幅度：某数字概率 +2 个百分点
DEFAULT_CUSUM_H = 10.0       # ARL0 下界 ≥ e^10 ≈ 22026 期（单数字口径）
DEFAULT_ALPHA = 0.01
DEFAULT_WARMUP = 200         # 冷启动时先「静默」处理的期数（只累积资本，不报警）
DEFAULT_KEEP = 120           # 台账保留最近多少期轨迹
DISTINCT_WINDOW = 60         # 覆盖塌缩窗口：最近 N 期里"出过几个不同数字"


# ──────────────────────────────────────────────────────────────
#  数值工具
# ──────────────────────────────────────────────────────────────


def logsumexp(x: np.ndarray) -> float:
    """稳定 log(Σ exp(x))；空/全 -inf → -inf。"""
    arr = np.asarray(x, dtype=float).ravel()
    if arr.size == 0:
        return float("-inf")
    m = float(arr.max())
    if not math.isfinite(m):
        return m
    return m + float(np.log(np.sum(np.exp(arr - m))))


@dataclass
class MonitorConfig:
    """监测器配置（可被 config/scheduler_config_v8.json 覆盖）。"""

    enabled: bool = True
    alpha: float = DEFAULT_ALPHA
    bets: tuple[float, ...] = DEFAULT_BETS
    cusum_shift: float = DEFAULT_CUSUM_SHIFT
    cusum_h: float = DEFAULT_CUSUM_H
    warmup: int = DEFAULT_WARMUP

    def __post_init__(self) -> None:
        self.alpha = float(min(max(self.alpha, 1e-6), 0.5))
        self.bets = tuple(float(b) for b in self.bets if 0.0 < float(b) < N_DIGITS)
        if not self.bets:
            self.bets = DEFAULT_BETS
        self.cusum_shift = float(min(max(self.cusum_shift, 0.0), 0.09))
        self.cusum_h = float(max(self.cusum_h, 1.0))
        self.warmup = int(max(self.warmup, 0))

    @property
    def log_threshold(self) -> float:
        """Ville 阈值 log(1/α)：log e 值越过它即报警，误报率 ≤ α。"""
        return math.log(1.0 / self.alpha)

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "alpha": self.alpha,
            "bets": list(self.bets),
            "cusum_shift": self.cusum_shift,
            "cusum_h": self.cusum_h,
            "warmup": self.warmup,
        }


# ──────────────────────────────────────────────────────────────
#  单位置监测器
# ──────────────────────────────────────────────────────────────


class PositionMonitor:
    """单个数位的三类探测器：边际下注 e-process / KT 边际 / KT 转移 + 逐数字 CUSUM。

    状态全部是「可序列化的 numpy 数组」，因此可以跨进程按天增量续跑。
    """

    def __init__(self, name: str, cfg: MonitorConfig | None = None):
        self.name = name
        self.cfg = cfg or MonitorConfig()
        k = len(self.cfg.bets)
        bets = np.asarray(self.cfg.bets, dtype=float)
        # 每个 (数字, 下注比例) 一路资本，初值 0（对数口径）
        self._log_caps = np.zeros((N_DIGITS, k), dtype=float)
        self._hit = np.log1p(bets * (1.0 - UNIFORM))   # 命中该数字的乘子 log(1+0.9λ)
        self._miss = np.log1p(-bets * UNIFORM)         # 未命中的乘子 log(1−0.1λ)
        self._log_e = 0.0                              # 混合 e 值（对数）
        self._log_kt_marg = 0.0
        self._log_kt_trans = 0.0
        self._counts = np.zeros(N_DIGITS, dtype=float)      # 边际计数 n_b
        self._trans = np.zeros((N_DIGITS, N_DIGITS), dtype=float)  # 转移计数 n_ab
        self._last: int | None = None
        # CUSUM：逐数字一条，检测「该数字概率 +shift」
        self._cusum = np.zeros(N_DIGITS, dtype=float)
        self._cusum_alarm = np.zeros(N_DIGITS, dtype=bool)
        self._n = 0

    # ---- 增量更新 -------------------------------------------------------

    def update(self, digit: int) -> dict:
        """吃进一期开奖数字，推进全部探测器，返回本期增量画像。"""
        d = int(digit)
        if not 0 <= d < N_DIGITS:
            raise ValueError(f"digit 必须 0–9: {digit}")
        # 1) 边际下注混合 e-process
        #    命中行只能乘「命中乘子」，其余行乘「未命中乘子」——不能先全乘 miss
        #    再给命中行叠加（那会得到 (1−0.1λ)(1+0.9λ)，t=1 时 e 值恒 ≠1，鞅性被破坏）。
        #    数值稳定性交给 logsumexp 内部的 max 平移：整体平移会改变 e 值本身，禁止。
        self._log_caps[d, :] += self._hit - self._miss
        self._log_caps += self._miss[None, :]
        self._log_e = logsumexp(self._log_caps) - math.log(N_DIGITS * len(self.cfg.bets))

        # 2) KT 边际：q_b = (n_b + 1/2) / (n + 5)
        n = float(self._counts.sum())
        q_marg = (self._counts[d] + 0.5) / (n + 0.5 * N_DIGITS)
        self._log_kt_marg += math.log(q_marg / UNIFORM)

        # 3) KT 转移：q(b|a) = (n_ab + 1/2) / (n_a + 5)；无前值时该增量恒 0
        if self._last is not None:
            a = int(self._last)
            q_trans = (self._trans[a, d] + 0.5) / (self._trans[a].sum() + 0.5 * N_DIGITS)
            self._log_kt_trans += math.log(q_trans / UNIFORM)
            self._trans[a, d] += 1.0

        # 4) 逐数字 CUSUM（已知变点 δ）
        delta = self.cfg.cusum_shift
        if delta > 0:
            p_hit = UNIFORM + delta
            p_miss = (1.0 - p_hit) / (N_DIGITS - 1)
            inc = np.where(np.arange(N_DIGITS) == d, math.log(p_hit / UNIFORM),
                           math.log(p_miss / UNIFORM))
            self._cusum = np.maximum(0.0, self._cusum + inc)
            self._cusum_alarm = self._cusum >= self.cfg.cusum_h

        self._counts[d] += 1.0
        self._last = d
        self._n += 1
        return {
            "digit": d,
            "log_e": round(self._log_e, 6),
            "log_kt_marg": round(self._log_kt_marg, 6),
            "log_kt_trans": round(self._log_kt_trans, 6),
            "cusum_max": round(float(self._cusum.max()), 4),
        }

    # ---- 读数 -----------------------------------------------------------

    @property
    def n_processed(self) -> int:
        return self._n

    @property
    def log_e(self) -> float:
        return float(self._log_e)

    @property
    def e_value(self) -> float:
        try:
            return float(math.exp(self._log_e))
        except OverflowError:  # 极端偏离下 e 值可超浮点上限，按 +inf 处理
            return float("inf")

    @property
    def alarm(self) -> bool:
        """Ville 报警：log e ≥ log(1/α) ⇒ 误报率 ≤ α（任意时刻看都成立）。"""
        return self._log_e >= self.cfg.log_threshold

    @property
    def cusum_alarm(self) -> bool:
        return bool(self._cusum_alarm.any())

    @property
    def cusum_vector(self) -> np.ndarray:
        """逐数字 CUSUM 统计量（只读副本；实验/单测用）。"""
        return self._cusum.copy()

    def snapshot(self) -> dict:
        # 领先分量：资本最大的 (数字, 下注比例) —— 报警时据此定位「哪一位的哪个数字」
        idx = np.unravel_index(int(np.argmax(self._log_caps)), self._log_caps.shape)
        return {
            "position": self.name,
            "n": int(self._n),
            "log_e": round(float(self._log_e), 6),
            "e_value": round(self.e_value, 6) if math.isfinite(self.e_value) else "inf",
            "log_kt_marg": round(float(self._log_kt_marg), 6),
            "log_kt_trans": round(float(self._log_kt_trans), 6),
            "alarm": bool(self.alarm),
            "suspect_digit": int(idx[0]),
            "suspect_bet": float(self.cfg.bets[idx[1]]),
            "cusum_max": round(float(self._cusum.max()), 4),
            "cusum_digit": int(np.argmax(self._cusum)) if self._cusum.size else None,
            "cusum_alarm": bool(self.cusum_alarm),
            "threshold_log_e": round(self.cfg.log_threshold, 6),
            "cusum_h": self.cfg.cusum_h,
        }

    # ---- 序列化 ---------------------------------------------------------

    def to_state(self) -> dict:
        return {
            "name": self.name,
            "log_caps": self._log_caps.tolist(),
            "log_e": self._log_e,
            "log_kt_marg": self._log_kt_marg,
            "log_kt_trans": self._log_kt_trans,
            "counts": self._counts.tolist(),
            "trans": self._trans.tolist(),
            "last": self._last,
            "cusum": self._cusum.tolist(),
            "n": self._n,
        }

    @classmethod
    def from_state(cls, state: dict, cfg: MonitorConfig | None = None) -> PositionMonitor:
        """从落盘状态恢复（字段缺失/形状不符 → 退回空状态，绝不抛给主链）。"""
        mon = cls(str(state.get("name") or "?"), cfg)
        try:
            caps = np.asarray(state["log_caps"], dtype=float)
            if caps.shape == mon._log_caps.shape:
                mon._log_caps = caps
            counts = np.asarray(state["counts"], dtype=float)
            if counts.shape == (N_DIGITS,):
                mon._counts = counts
            trans = np.asarray(state["trans"], dtype=float)
            if trans.shape == (N_DIGITS, N_DIGITS):
                mon._trans = trans
            cus = np.asarray(state["cusum"], dtype=float)
            if cus.shape == (N_DIGITS,):
                mon._cusum = cus
                mon._cusum_alarm = cus >= mon.cfg.cusum_h
            mon._log_e = float(state.get("log_e", 0.0))
            mon._log_kt_marg = float(state.get("log_kt_marg", 0.0))
            mon._log_kt_trans = float(state.get("log_kt_trans", 0.0))
            last = state.get("last")
            mon._last = None if last is None else int(last)
            mon._n = int(state.get("n", 0))
        except (KeyError, TypeError, ValueError) as exc:  # 状态损坏 = 冷启动
            logger.warning("[开奖监测] 状态恢复失败，按冷启动处理: %s", exc)
        return mon


# ──────────────────────────────────────────────────────────────
#  五位置聚合监测器
# ──────────────────────────────────────────────────────────────


class DrawProcessMonitor:
    """五个数位的聚合监测器（每期一次 update，O(位置数) 成本）。

    α 语义（本轮修正）：``cfg.alpha`` 是**族级**误报率，不是逐位置误报率。
    每个位置实际使用 ``cfg.alpha / 位置数``（并集界），因此
    ``snapshot()["any_alarm"]`` 的 H0 误报率 ≤ ``cfg.alpha``；修正前 5 个位置各自
    用 α 而没有校正，族级误报率上界是 5α（α=0.05 时 0.25）。
    """

    def __init__(self, positions: Sequence[str] = POSITIONS, cfg: MonitorConfig | None = None):
        self.cfg = cfg or MonitorConfig()
        self.positions = tuple(positions)
        n = max(len(self.positions), 1)
        self._pos_cfg = replace(self.cfg, alpha=self.cfg.alpha / n)
        self.monitors = {p: PositionMonitor(p, self._pos_cfg) for p in self.positions}
        self.n_periods = 0
        self.alarms: list[dict] = []

    @property
    def alpha_per_position(self) -> float:
        return self._pos_cfg.alpha

    @property
    def log_threshold_per_position(self) -> float:
        """逐位置 Ville 阈值 log(1/(α/位置数))（未取整，供门控/证据核对）。"""
        return math.log(1.0 / self._pos_cfg.alpha)

    def update(self, draw: dict[str, int]) -> dict:
        """喂入一期五位置数字；返回本期快照（含是否触发报警）。"""
        per_pos = {}
        for p in self.positions:
            if p not in draw:
                continue
            per_pos[p] = self.monitors[p].update(int(draw[p]))
        self.n_periods += 1
        fired = [p for p, m in self.monitors.items()
                 if m.alarm or (m.cusum_alarm and m.n_processed > self.cfg.warmup)]
        if fired:
            self.alarms.append({"n_periods": self.n_periods, "positions": fired})
        return {"n_periods": self.n_periods, "positions": per_pos, "fired": fired}

    def snapshot(self) -> dict:
        return {
            "n_periods": self.n_periods,
            "alpha": self.cfg.alpha,
            "alpha_per_position": round(self._pos_cfg.alpha, 8),
            "threshold_log_e": round(self.cfg.log_threshold, 6),
            "threshold_log_e_per_position": round(self._pos_cfg.log_threshold, 6),
            "positions": {p: m.snapshot() for p, m in self.monitors.items()},
            "any_alarm": any(m.alarm for m in self.monitors.values()),
            "cusum_any": any(m.cusum_alarm for m in self.monitors.values()),
        }


    def to_state(self) -> dict:
        return {
            "cfg": self.cfg.to_dict(),
            "n_periods": self.n_periods,
            "monitors": {p: m.to_state() for p, m in self.monitors.items()},
            "alarms": self.alarms[-20:],
        }

    @classmethod
    def from_state(cls, state: dict, cfg: MonitorConfig | None = None) -> DrawProcessMonitor:
        use = cfg or MonitorConfig()
        mon = cls(cfg=use)
        try:
            if cfg is None and isinstance(state.get("cfg"), dict):
                raw = state["cfg"]
                mon.cfg = MonitorConfig(
                    enabled=bool(raw.get("enabled", True)),
                    alpha=float(raw.get("alpha", DEFAULT_ALPHA)),
                    bets=tuple(raw.get("bets") or DEFAULT_BETS),
                    cusum_shift=float(raw.get("cusum_shift", DEFAULT_CUSUM_SHIFT)),
                    cusum_h=float(raw.get("cusum_h", DEFAULT_CUSUM_H)),
                    warmup=int(raw.get("warmup", DEFAULT_WARMUP)),
                )
                mon._pos_cfg = replace(mon.cfg, alpha=mon.cfg.alpha / max(len(mon.positions), 1))
                mon.monitors = {p: PositionMonitor(p, mon._pos_cfg) for p in mon.positions}
            for p, st in (state.get("monitors") or {}).items():
                if p in mon.monitors:
                    mon.monitors[p] = PositionMonitor.from_state(st, mon._pos_cfg)
            mon.n_periods = int(state.get("n_periods", 0))
            mon.alarms = list(state.get("alarms") or [])
        except (TypeError, ValueError) as exc:
            logger.warning("[开奖监测] 聚合状态恢复失败，按冷启动处理: %s", exc)
        return mon


# ──────────────────────────────────────────────────────────────
#  离线评估（供实验脚本 / 单测复用）
# ──────────────────────────────────────────────────────────────


def monitor_sequence(
    digits: Iterable[int],
    cfg: MonitorConfig | None = None,
) -> dict:
    """跑一条数字序列，返回阈值穿越时刻、最大 log e、CUSUM 首次报警时刻。

    ``crossing`` = 首个 ``log e ≥ log(1/α)`` 的期序（1 起）；未穿越为 ``None``。
    """
    mon = PositionMonitor("seq", cfg)
    max_log_e = float("-inf")
    crossing: int | None = None
    cusum_crossing: int | None = None
    for i, d in enumerate(digits, start=1):
        rec = mon.update(int(d))
        if rec["log_e"] > max_log_e:
            max_log_e = rec["log_e"]
        if crossing is None and mon.alarm:
            crossing = i
        if cusum_crossing is None and mon.cusum_alarm:
            cusum_crossing = i
    return {
        "n": mon.n_processed,
        "log_e": mon.log_e,
        "max_log_e": max_log_e,
        "crossing": crossing,
        "cusum_crossing": cusum_crossing,
        "cusum_max": float(mon.cusum_vector.max()) if mon.cusum_vector.size else 0.0,
    }


def simulate_false_alarm(
    cfg: MonitorConfig | None = None,
    n_periods: int = 300,
    n_sims: int = 1000,
    seed: int = 20261220,
) -> dict:
    """H0（iid 均匀）下的误报率标定：经验 FPR 应 ≤ α（命题 1 的直接检验）。"""
    rng = np.random.default_rng(seed)
    alarms = 0
    crossings: list[int] = []
    for _ in range(int(n_sims)):
        res = monitor_sequence(rng.integers(0, N_DIGITS, size=int(n_periods)), cfg)
        if res["crossing"] is not None:
            alarms += 1
            crossings.append(int(res["crossing"]))
    alpha = (cfg or MonitorConfig()).alpha
    return {
        "n_sims": int(n_sims),
        "n_periods": int(n_periods),
        "alpha": alpha,
        "false_alarms": alarms,
        "empirical_fpr": round(alarms / max(int(n_sims), 1), 5),
        "fpr_ok": bool(alarms / max(int(n_sims), 1) <= alpha),
        "median_crossing": (float(np.median(crossings)) if crossings else None),
    }


def growth_rate(bet: float, delta: float) -> float:
    """命题 2 的每期对数增速：真分布 p_d = 0.1 + δ 时 E_p log(下注乘子)。"""
    p = UNIFORM + float(delta)
    if not 0.0 < p < 1.0:
        return float("nan")
    return float(p * math.log1p(bet * (1.0 - UNIFORM)) + (1.0 - p) * math.log1p(-bet * UNIFORM))


def theoretical_delay(
    delta: float,
    alpha: float,
    bet: float = 1.0,
    n_components: int = 1,
) -> dict:
    """理论检出延迟（命题 2 + 混合先验的代价项 ``log(分量数)``）。

    混合 e-process 的起始资本被摊到 ``N·K`` 个分量上，其中一个分量的资本要涨到
    1/α 才越过阈值，故延迟近似 ``(log(1/α) + log(N·K)) / 增速``；``n_components=1``
    即「已知答案的 oracle」口径，给出下界参照。
    """
    gr = growth_rate(bet, delta)
    p = UNIFORM + float(delta)
    kl = float(p * math.log(p / UNIFORM))
    rest = 1.0 - p
    if rest > 0:
        kl += float(rest * math.log(rest / (1.0 - UNIFORM)))
    log_thr = math.log(1.0 / float(alpha))
    prior_cost = math.log(max(int(n_components), 1))
    return {
        "delta": float(delta),
        "bet": float(bet),
        "n_components": int(n_components),
        "growth_per_period": round(gr, 8),
        "kl_divergence": round(kl, 8),
        "delay_via_growth": (round((log_thr + prior_cost) / gr, 1) if gr > 0 else None),
        "delay_via_kl_lower_bound": (round(log_thr / kl, 1) if kl > 0 else None),
    }


# ──────────────────────────────────────────────────────────────
#  在线入口：每期推进 + 台账落盘
# ──────────────────────────────────────────────────────────────


def load_cfg() -> MonitorConfig:
    """读取 ``prediction_enhancements.draw_process_monitor``；任何异常 → 默认配置。"""
    cfg = MonitorConfig()
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        sec = (raw.get("prediction_enhancements") or {}).get("draw_process_monitor") or {}
        if isinstance(sec, dict):
            cfg = MonitorConfig(
                enabled=bool(sec.get("enabled", cfg.enabled)),
                alpha=float(sec.get("alpha", cfg.alpha)),
                bets=tuple(sec.get("bets") or cfg.bets),
                cusum_shift=float(sec.get("cusum_shift", cfg.cusum_shift)),
                cusum_h=float(sec.get("cusum_h", cfg.cusum_h)),
                warmup=int(sec.get("warmup", cfg.warmup)),
            )
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        logger.debug("[开奖监测] 配置读取失败，用默认值: %s", exc)
    return cfg


def load_ledger(path: Path | None = None) -> dict:
    p = Path(path) if path else LEDGER_PATH
    try:
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
    except Exception as exc:  # 台账不可读 = 冷启动
        logger.warning("[开奖监测] 台账读取失败，按冷启动处理: %s", exc)
    return {}


def _digits_from_df(df) -> tuple[list[str], list[dict]]:
    """把行情 DataFrame 转成按期序排列的 draw 列表（缺列/坏值跳过该期该位）。"""
    cols = [p for p in POSITIONS if p in df.columns]
    if not cols or "period" not in df.columns:
        return cols, []
    frame = df.sort_values("period")
    rows: list[dict] = []
    for rec in frame[["period", *cols]].to_dict("records"):
        draw = {}
        for p in cols:
            try:
                v = int(rec[p])
            except (TypeError, ValueError):
                continue
            if 0 <= v < N_DIGITS:
                draw[p] = v
        draw["period"] = str(rec["period"])
        rows.append(draw)
    return cols, rows


def _p_distinct_le(d: int, n: int) -> float:
    """P(不同数字数 ≤ d)：均匀独立假设下，n 期某位出现过的不同数字数的下尾概率。

    含容斥的精确式：P(exactly j) = C(10,j)·Σ_i (-1)^i C(j,i)·((j-i)/10)^n。
    用途：把「最近 n 期只出了 d 个数字」变成一个可比较的 p 值，避免用经验阈值。
    """
    from math import comb

    if n <= 0:
        return 1.0
    d = max(0, min(int(d), N_DIGITS))
    total = 0.0
    for j in range(d + 1):
        inner = 0.0
        for i in range(j + 1):
            inner += ((-1) ** i) * comb(j, i) * ((j - i) / N_DIGITS) ** n
        total += comb(N_DIGITS, j) * inner
    return float(min(max(total, 0.0), 1.0))


def distinct_coverage(
    rows: Sequence[dict],
    positions: Sequence[str] = POSITIONS,
    window: int = DISTINCT_WINDOW,
) -> dict:
    """覆盖塌缩监测：最近 window 期各位置出现过的不同数字数。

    为什么单列一档：球组磨损/换球/机器异常的第一征兆往往不是频率偏移，而是
    **某些数字长期不出现**（覆盖被"咬掉"一块）。这类偏离用边际频率检验不敏感，
    但用「不同数字数」的下尾概率很敏感，且与 e-process/CUSUM 通道互补。

    纯函数，不写盘；status = CRIT(p≤0.001) / WARN(p≤0.01) / OK。
    """
    tail = list(rows)[-int(window):]
    n = len(tail)
    out: dict[str, dict] = {}
    for p in positions:
        seen = {int(r[p]) for r in tail if p in r}
        d = len(seen)
        p_low = _p_distinct_le(d, n)
        status = "CRIT" if p_low <= 0.001 else ("WARN" if p_low <= 0.01 else "OK")
        out[p] = {"distinct": d, "n": n, "p_low": round(p_low, 6), "status": status}
    return {
        "window": n,
        "positions": out,
        "any_alarm": any(v["status"] != "OK" for v in out.values()),
        "missing_digits": {p: sorted(set(range(N_DIGITS)) - {int(r[p]) for r in tail if p in r}) for p in positions},
    }


def run_and_persist(
    df=None,
    path: Path | None = None,
    cfg: MonitorConfig | None = None,
    keep: int = DEFAULT_KEEP,
) -> dict:
    """每期执行一次：增量推进监测器 → 追加台账 → 返回本期快照。

    续跑语义：台账里记着 ``last_period``，只喂「比它新」的期；首次运行或台账损坏
    则从头冷启动（约几千期，成本 O(期数×位置)，实测 < 1s）。
    """
    use_cfg = cfg or load_cfg()
    if not use_cfg.enabled:
        return {"enabled": False, "verdict": "DISABLED"}

    if df is None:
        from src.core.data.collector import PL5DataCollector

        df = PL5DataCollector().load_processed_data()
    if df is None or len(df) == 0:
        return {"enabled": True, "verdict": "NO_DATA"}

    p = Path(path) if path else LEDGER_PATH
    ledger = load_ledger(p)
    state = ledger.get("state") or {}
    mon = DrawProcessMonitor.from_state(state, use_cfg) if state else DrawProcessMonitor(cfg=use_cfg)
    last_period = str(ledger.get("last_period") or "")

    cols, rows = _digits_from_df(df)
    if not rows:
        return {"enabled": True, "verdict": "NO_DATA", "ledger": str(p)}

    new_rows = [r for r in rows if str(r.get("period")) > last_period]
    for r in new_rows:
        mon.update({k: v for k, v in r.items() if k != "period"})

    snap = mon.snapshot()
    cov = distinct_coverage(new_rows or rows, cols)
    if cov["any_alarm"]:
        logger.warning(
            "[开奖监测] 覆盖塌缩告警: %s",
            {p: v for p, v in cov["positions"].items() if v["status"] != "OK"},
        )
    latest = new_rows[-1]["period"] if new_rows else last_period or rows[-1].get("period")
    verdict = "ALARM" if snap["any_alarm"] else (
        "CUSUM_ALARM" if snap["cusum_any"] else "NO_DEVIATION"
    )
    if not new_rows:
        # 台账已是最新：不追加重复记录（否则历史轨迹会被同一期刷屏）
        logger.info("[开奖监测] verdict=%s 无新期（最新 %s）", verdict, latest)
        return {
            "generated_at": now_utc8().isoformat(),
            "latest_period": latest,
            "advanced_periods": 0,
            "verdict": verdict,
            "positions_seen": cols,
            "distinct_coverage": cov,
            **snap,
        }

    record = {
        "generated_at": now_utc8().isoformat(),
        "latest_period": latest,
        "advanced_periods": len(new_rows),
        "distinct_coverage": cov,
        **snap,
    }
    history = list(ledger.get("history") or [])
    history.append(record)
    out = {
        "schema": 1,
        "updated_at": now_utc8().isoformat(),
        "last_period": latest,
        "theory_ref": "docs/audit/draw_process_monitor_theory_20261220.md",
        "state": mon.to_state(),
        "history": history[-int(keep):],
    }
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(p, out)
    except Exception as exc:  # 台账写失败不阻断主链，但必须留痕
        logger.warning("[开奖监测] 台账写入失败(结果仍返回): %s", exc)

    result = {**record, "verdict": verdict, "positions_seen": cols}
    logger.info(
        "[开奖监测] verdict=%s 新增%d期 max_log_e=%.2f(阈值%.2f) cusum=%s",
        verdict,
        len(new_rows),
        max((v["log_e"] for v in snap["positions"].values()), default=float("-inf")),
        snap["threshold_log_e"],
        {k: v["cusum_max"] for k, v in snap["positions"].items()},
    )
    return result


__all__ = [
    "DISTINCT_WINDOW",
    "distinct_coverage",
    "DEFAULT_BETS",
    "DEFAULT_CUSUM_H",
    "DEFAULT_CUSUM_SHIFT",
    "DrawProcessMonitor",
    "LEDGER_PATH",
    "MonitorConfig",
    "POSITIONS",
    "PositionMonitor",
    "growth_rate",
    "load_cfg",
    "load_ledger",
    "logsumexp",
    "monitor_sequence",
    "run_and_persist",
    "simulate_false_alarm",
    "theoretical_delay",
]
