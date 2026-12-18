"""顺序校准 e-process（Sequential Anytime-valid Calibration E-process, SAVCE）。

【2026-12-18 自主算法构造与数学验证】
现有校准熔断（``calibration_drift_guard.evaluate``）用「滚动窗口 ECE/覆盖 vs 固定阈值」：
每轮评估都在同一个窗口上重复"看"，但固定阈值没有给出**连续监看下的误报保证**——
只要看得足够勤，任何固定阈值最终都会误报（多重检验/optional stopping 问题）。

本模块构造一个新统计量：把每日「模型自报概率 p_t vs 实际 Top-8 命中 y_t∈{0,1}」
看作 Bernoulli 校准序列，定义可预测赌注 λ_t 下的资本过程

    K_t = Π_{s≤t} (1 + λ_s (y_s - p_s)),   λ_s = ±a / max(p_s, 1-p_s),  a∈(0,1)

约束 −1/(1−p) ≤ λ ≤ 1/p 保证每步因子非负；取 s=max(p,1−p) 后
    y=1 ⇒ 因子 = 1 ± a(1−p)/s ≥ 1−a,   y=0 ⇒ 因子 = 1 ∓ a·p/s ≥ 1−a
即 **单步最坏亏损比例恰为 a**（a 可直接读作"每步愿亏比例"），且
H0（E[y_s|F_{s-1}] = p_s）下 E[1+λ_s(y_s-p_s)|F_{s-1}] = 1，故 K_t 是非负鞅，E[K_t]=1。

**定理（Ville 不等式）**：对任意停时 τ，P_{H0}(∃t: K_t ≥ 1/α) ≤ α。
因此「任一日 K_t ≥ 20」即可在 α=0.05 水平上宣告校准漂移，且**允许任意多次查
看、无需 Bonferroni 修正**——这是固定阈值规则不具备的性质。

功效的理论上界：单步可分辨信息量不超过 KL(Bernoulli(p−δ)‖Bernoulli(p))
≈ δ²/(2p(1−p))（δ 为真实偏差）。线性赌注 a 的增长率约为 a·δ/max(p,1−p)，
故 a 越大越快、但单步回撤越深；对未知 δ 用混合（对冲资本）

    K_t^mix = Σ_a w_a K_t^{(a)}

混合鞅仍是鞅（期望 1），Ville 保证不变，换来对未知效应量的稳健功效。
数值上用 log 空间 logsumexp 累加防溢出。

设计边界（重要）：
  * 本模块**只做观测/举证**，不参与任何预测数值、排序、权重与门控；
  * 对外只报告 e-value / log10 e / 累计步数 / 是否曾越过阈值，不改变 halt 判定；
  * 归档回放必须按 period 升序、幂等增量（同一期重复调用不重复计步）。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

#: 赌注网格（"每步最坏亏损比例" a；λ=±a/max(p,1-p)，故 a<1 即保证因子非负）
BET_GRID: tuple[float, ...] = (0.02, 0.05, 0.10, 0.20, 0.35, 0.50, 0.70)
#: 拒绝阈值 1/α，α=0.05（Ville：P(任一时点越过) ≤ 0.05）
DEFAULT_REJECT_E = 20.0
#: p 的数值夹逼（0/1 会让 λ 发散）
_P_EPS = 1e-6


def _clip_p(p: float) -> float:
    return float(min(max(float(p), _P_EPS), 1.0 - _P_EPS))


def _logsumexp(vals: list[float]) -> float:
    m = max(vals)
    if m == -math.inf:
        return -math.inf
    return m + math.log(sum(math.exp(v - m) for v in vals))


class CalibrationEProcess:
    """二维（正/负偏差）对冲赌注的校准 e-process。"""

    def __init__(
        self,
        bet_grid: tuple[float, ...] = BET_GRID,
        reject_threshold: float = DEFAULT_REJECT_E,
    ):
        self.bet_grid = tuple(float(c) for c in bet_grid)
        #: 含符号赌注集合：负（欠自信方向）与正（过度自信方向）
        self.components: tuple[float, ...] = tuple(-c for c in self.bet_grid) + self.bet_grid
        self.reject_threshold = float(reject_threshold)
        #: 每个分量的对数资本（初始 0 ⇒ 资本 1）
        self._log_w: dict[float, float] = {c: 0.0 for c in self.components}
        self._log_prior = -math.log(len(self.components))
        self.n_steps = 0
        self.max_log_e = 0.0

    # ---------------------------------------------------------------- 核心
    def update(self, p: float, y: int) -> dict[str, Any]:
        """喂入一步 (p_t, y_t)，返回该步后的 e-value 诊断。"""
        p = _clip_p(p)
        y = 1 if int(y) else 0
        s = max(p, 1.0 - p)  # ∈[0.5,1]，使 |λ|≤a/s ≤ 2a < 1
        for c in self.components:
            # λ = c/s ⇒ 因子 = 1 + c(y-p)/s；c=±a，故单步最坏亏损比例 = a
            factor = 1.0 + c * (y - p) / s
            # 非负性：|c|≤0.7 且 |y-p|≤s ⇒ factor ≥ 0.3；仍夹逼防数值越界
            self._log_w[c] += math.log(max(factor, 1e-12))
        self.n_steps += 1
        return self._diagnostics()

    def _diagnostics(self) -> dict[str, Any]:
        log_terms = [self._log_w[c] + self._log_prior for c in self.components]
        log_e = _logsumexp(log_terms)
        self.max_log_e = max(self.max_log_e, log_e)
        best = max(self.components, key=lambda c: self._log_w[c])
        return {
            "e_value": float(math.exp(min(log_e, 700.0))),
            "log10_e": float(log_e / math.log(10.0)),
            "max_log10_e": float(self.max_log_e / math.log(10.0)),
            "reject": bool(log_e >= math.log(self.reject_threshold)),
            "rejected_once": bool(self.max_log_e >= math.log(self.reject_threshold)),
            "steps": self.n_steps,
            "best_bet": float(best),
            # 符号语义：λ<0 在 y=0 时获利 ⇒ 真实命中率低于自报 ⇒ 模型过度自信
            "direction": (
                "overconfident" if best < 0 else "underconfident" if best > 0 else "none"
            ),
        }

    @property
    def summary(self) -> dict[str, Any]:
        return self._diagnostics()

    # ---------------------------------------------------------------- 状态
    def to_state(self) -> dict[str, Any]:
        return {
            "version": 1,
            "n_steps": self.n_steps,
            "max_log_e": self.max_log_e,
            "log_w": {repr(c): v for c, v in self._log_w.items()},
        }

    @classmethod
    def from_state(
        cls,
        state: dict[str, Any] | None,
        bet_grid: tuple[float, ...] = BET_GRID,
        reject_threshold: float = DEFAULT_REJECT_E,
    ) -> CalibrationEProcess:
        ep = cls(bet_grid=bet_grid, reject_threshold=reject_threshold)
        if not state:
            return ep
        try:
            raw = state.get("log_w") or {}
            for c in ep.components:
                if repr(c) in raw:
                    ep._log_w[c] = float(raw[repr(c)])
            ep.n_steps = int(state.get("n_steps", 0))
            ep.max_log_e = float(state.get("max_log_e", 0.0))
        except Exception:  # 状态损坏：从零重建（宁可重新积累，不阻断主链）
            return cls(bet_grid=bet_grid, reject_threshold=reject_threshold)
        return ep


# ---------------------------------------------------------------------------
# 归档 → 校准序列
# ---------------------------------------------------------------------------
def top8_probability(pred: dict[str, Any]) -> float | None:
    """从归档单位置预测中取 Top-8 概率质量 p_t（模型自报覆盖率）。"""
    probs = pred.get("probabilities")
    if isinstance(probs, list) and probs:
        try:
            vals = [float(v) for v in probs if v is not None]
        except (TypeError, ValueError):
            vals = []
        if vals:
            p = float(sum(vals))
            if 0.0 < p < 1.0:
                return p
    # 回退：fused_probs 前十取 top8 质量
    fused = pred.get("fused_probs")
    if isinstance(fused, list) and len(fused) == 10:
        try:
            arr = np.asarray(fused, dtype=float)
        except (TypeError, ValueError):
            return None
        p = float(np.sort(arr)[-8:].sum())
        if 0.0 < p < 1.0:
            return p
    return None


def top8_hit(rec: dict[str, Any], pos: str, pred: dict[str, Any]) -> int | None:
    """取该位置 Top-8 是否命中（优先使用对账留痕，其次按实际号码重算）。"""
    hit = (rec.get("hits") or {}).get(pos)
    if isinstance(hit, dict) and "top8" in hit:
        return 1 if int(hit["top8"]) else 0
    actual = (rec.get("actual") or {}).get(pos)
    top_k = pred.get("top_k")
    if isinstance(actual, int) and isinstance(top_k, list) and top_k:
        return 1 if actual in [int(v) for v in top_k[:8]] else 0
    return None


def replay_archive(
    archive: dict[str, Any],
    ep: CalibrationEProcess | None = None,
    positions: list[str] | None = None,
    after_period: int = -1,
) -> tuple[CalibrationEProcess, list[dict[str, Any]]]:
    """按 period 升序回放归档，返回 (e-process, 每期快照列表)。

    仅消费 `reconciled=True` 且 `reconciliation.valid != False` 的记录
    （与 calibration_drift_guard 的有效性口径一致，避免回溯补录污染）。
    """
    ep = ep or CalibrationEProcess()
    positions = positions or POSITIONS
    recs = [
        r
        for r in archive.values()
        if r.get("reconciled")
        and r.get("actual")
        and r.get("predictions")
        and r.get("reconciliation", {}).get("valid", True) is not False
    ]
    recs.sort(key=lambda r: int(r.get("period", 0)))
    snapshots: list[dict[str, Any]] = []
    for rec in recs:
        period = int(rec.get("period", 0))
        if period <= after_period:
            continue
        for pos in positions:
            pred = (rec.get("predictions") or {}).get(pos) or {}
            p = top8_probability(pred)
            y = top8_hit(rec, pos, pred)
            if p is None or y is None:
                continue
            ep.update(p, y)
        snapshots.append({"period": period, **ep.summary})
    return ep, snapshots


def update_from_archive(
    archive_path: Path,
    state_path: Path,
    reject_threshold: float = DEFAULT_REJECT_E,
) -> dict[str, Any]:
    """增量更新持久化 e-process（幂等：仅消费 period > last_period 的记录）。

    返回可直接写入 `calibration_drift_state.json` 的摘要（纯观测字段）。
    """
    archive = json.loads(Path(archive_path).read_text(encoding="utf-8"))
    state_path = Path(state_path)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    except Exception:
        state = {}

    ep = CalibrationEProcess.from_state(state.get("process"), reject_threshold=reject_threshold)
    last_period = int(state.get("last_period", -1))
    ep, snaps = replay_archive(archive, ep=ep, after_period=last_period)
    if snaps:
        last_period = int(snaps[-1]["period"])
        history = list(state.get("history") or [])
        history.extend(
            {
                "period": s["period"],
                "log10_e": round(s["log10_e"], 4),
                "e_value": round(s["e_value"], 4),
                "steps": s["steps"],
                "rejected_once": s["rejected_once"],
            }
            for s in snaps
        )
        state = {
            "version": 1,
            "last_period": last_period,
            "process": ep.to_state(),
            "history": history[-400:],
            "updated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        }
        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_suffix(state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(state_path)

    out = ep.summary
    out.update(
        {
            "alpha": round(1.0 / reject_threshold, 4),
            "last_period": last_period,
            "new_periods": len(snaps),
            "log10_e": round(float(out["log10_e"]), 4),
            "max_log10_e": round(float(out["max_log10_e"]), 4),
            "e_value": round(float(out["e_value"]), 4),
        }
    )
    out["method"] = "SAVCE hedged-capital e-process (1+lambda(y-p))"
    return out
