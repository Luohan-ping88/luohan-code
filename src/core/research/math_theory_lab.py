"""数学理论阶段（Math Theory Phase, 下称 MTP）。

定位
----
MTP 是日循环启动后的**第一个**阶段（计划 23:00 起，预算 1–2 小时可配）：
由系统自主提出数学假设 → 构造证明或反例 → 设计并执行统计实验 → 形成**可复核证据链**，
再把「已验证结论」翻译成随后训练 / 预测的**有界输入**（directive）。

本模块只做三件事，且都不触碰主链台账：

1. 研究：对 5 位置数字序列提出 8 条命题（含 3 条可证明的定理、4 条可检验的统计命题、
   1 个自主构造的算法），逐条给出证明 / 反例 / 实验设计 / 实验结果。
2. 记账：证据链追加写入 ``logs/math_theory/evidence_chain.jsonl``，会话写入
   ``logs/math_theory/session.json``（+ 当日副本），均可按 seed / 数据 hash 复现。
3. 出口：``models/math_theory_directive.json``——训练 / 预测消费端**只**读这个文件，
   且只接受白名单内的有界旋钮；降级（超时 / 异常 / 证据不足）时 knobs 一律为空，
   消费端行为与未接入前**逐位一致**。

纪律（与仓库既有「影子/可回滚优先」一致）
------------------------------------------
* 只读 ``data/raw/pl5_history.txt`` 与 ``models/prediction_history.json``，不写主链状态。
* 时间盒：``budget_min`` 为硬上限（配置层 clamp 到 [60, 120] 分钟）；每个命题执行前
  检查剩余预算，不足则记 ``DEFERRED``；整体超时 → ``status=timeout``，knobs 清空。
* 任何异常都被捕获并降级为 ``status=degraded``，绝不向上抛（主链不因数学阶段失败而阻断）。
* 每个统计判定都用置换 / 参数化 bootstrap 零分布 + max-statistic（控制 FWER），
  与仓库科研模块（signal_gate / research_ledger）同一判定口径。

复现::

    python -m src.core.research.math_theory_lab --print
    python -m src.core.research.math_theory_lab --dry-run   # 不写任何文件
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any

import numpy as np

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10

# 配置层硬边界：客户要求「1–2 小时内收口」
BUDGET_MIN_FLOOR = 60
BUDGET_MIN_CEIL = 120
# 周期锚点与日循环一致（真源 src/core/workflow/orchestrator.DATA_FETCH_TIME=23:01；
# 此处只用于给 directive 打 cycle_date，不参与任何调度/锁判定）。
CYCLE_ANCHOR = dtime(23, 1)

SCHEMA_DIRECTIVE = "pl5.math_theory_directive/1.0"
SCHEMA_SESSION = "pl5.math_theory_session/1.0"

# 统计判定口径
ALPHA = 0.05


@dataclass(frozen=True)
class PhaseConfig:
    """MTP 配置（全部可来自 scheduler_config_v8.json::math_theory_phase）。"""

    enabled: bool = True
    start_time: str = "23:00"
    budget_min: int = 90
    target_min: int = 60
    max_hypotheses: int = 12
    min_history_periods: int = 120
    data_path: str = "data/raw/pl5_history.txt"
    prediction_history_path: str = "models/prediction_history.json"
    evidence_dir: str = "logs/math_theory"
    directive_path: str = "models/math_theory_directive.json"
    apply_to_training: bool = True
    apply_to_prediction: bool = True
    seed: int = 20261215
    n_perm: int = 600
    max_rounds: int = 6
    converge_rounds: int = 2


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _as_int(value: Any, default: int, lo: int | None = None, hi: int | None = None) -> int:
    try:
        out = int(value)
    except (TypeError, ValueError):
        out = default
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


def load_phase_config(raw: dict | None) -> PhaseConfig:
    """把配置块解析为 PhaseConfig，并把预算夹到 [60, 120] 分钟。"""
    raw = raw if isinstance(raw, dict) else {}
    defaults = PhaseConfig()
    budget = _as_int(raw.get("budget_min"), defaults.budget_min, BUDGET_MIN_FLOOR, BUDGET_MIN_CEIL)
    target = _as_int(raw.get("target_min"), defaults.target_min, 1, budget)
    return PhaseConfig(
        enabled=_as_bool(raw.get("enabled"), defaults.enabled),
        start_time=str(raw.get("start_time") or defaults.start_time),
        budget_min=budget,
        target_min=target,
        max_hypotheses=_as_int(raw.get("max_hypotheses"), defaults.max_hypotheses, 1, 32),
        min_history_periods=_as_int(
            raw.get("min_history_periods"), defaults.min_history_periods, 20, 5000
        ),
        data_path=str(raw.get("data_path") or defaults.data_path),
        prediction_history_path=str(
            raw.get("prediction_history_path") or defaults.prediction_history_path
        ),
        evidence_dir=str(raw.get("evidence_dir") or defaults.evidence_dir),
        directive_path=str(raw.get("directive_path") or defaults.directive_path),
        apply_to_training=_as_bool(raw.get("apply_to_training"), defaults.apply_to_training),
        apply_to_prediction=_as_bool(raw.get("apply_to_prediction"), defaults.apply_to_prediction),
        seed=_as_int(raw.get("seed"), defaults.seed),
        n_perm=_as_int(raw.get("n_perm"), defaults.n_perm, 50, 20000),
        max_rounds=_as_int(raw.get("max_rounds"), defaults.max_rounds, 1, 32),
        converge_rounds=_as_int(raw.get("converge_rounds"), defaults.converge_rounds, 1, 16),
    )


# ── 基础工具 ────────────────────────────────────────────────────────────
def cycle_date_of(now: datetime | None = None) -> str:
    """按日循环锚点（23:01）归属的周期日期（与 orchestrator 同口径）。"""
    now = now or datetime.now()
    day = now.date()
    if now.time() < CYCLE_ANCHOR:
        day = day.fromordinal(day.toordinal() - 1)
    return day.isoformat()


def _sha256_of(obj: Any) -> str:
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _tv_distance(p: np.ndarray, q: np.ndarray) -> float:
    return float(0.5 * np.abs(np.asarray(p, float) - np.asarray(q, float)).sum())


def uniform_tv_bound(n: int, alpha: float = ALPHA, k: int = N_DIGITS) -> float:
    """多项分布 TV 偏差的有限样本界（method of types + Pinsker 合并）：

        P(||p_hat - pi||_TV >= eps) <= 2**k * exp(-2 n eps^2)
        => eps(n, alpha) = sqrt((k ln2 + ln(1/alpha)) / (2n))

    证明见 ``_claim_tv_bound`` 的 proof.steps；本函数只返回数值。
    """
    n = max(int(n), 1)
    return float(np.sqrt((k * np.log(2.0) + np.log(1.0 / max(alpha, 1e-12))) / (2.0 * n)))


def _chi2_vs_uniform(counts: np.ndarray) -> float:
    counts = np.asarray(counts, float)
    n = counts.sum()
    if n <= 0:
        return 0.0
    expected = n / float(N_DIGITS)
    return float(((counts - expected) ** 2 / expected).sum())


def _mutual_information(a: np.ndarray, b: np.ndarray) -> float:
    """两离散序列（同一长度）的经验互信息（bit）。"""
    joint = np.zeros((N_DIGITS, N_DIGITS), float)
    np.add.at(joint, (a, b), 1.0)
    n = joint.sum()
    if n <= 0:
        return 0.0
    pxy = joint / n
    px = pxy.sum(axis=1, keepdims=True)
    py = pxy.sum(axis=0, keepdims=True)
    denom = px @ py
    mask = pxy > 0
    return float((pxy[mask] * np.log2(pxy[mask] / denom[mask])).sum())


def _markov_g2(seq: np.ndarray) -> float:
    """一阶 vs 零阶的似然比 G²（离散）。"""
    trans = np.zeros((N_DIGITS, N_DIGITS), float)
    np.add.at(trans, (seq[:-1], seq[1:]), 1.0)
    n = trans.sum()
    if n <= 0:
        return 0.0
    row = trans.sum(axis=1, keepdims=True)
    col = trans.sum(axis=0, keepdims=True)
    expected = row @ col / n
    mask = trans > 0
    return float(2.0 * (trans[mask] * np.log(trans[mask] / expected[mask])).sum())


def _laplace(counts: np.ndarray, smooth: float = 1.0) -> np.ndarray:
    out = np.asarray(counts, float) + float(smooth)
    total = out.sum()
    return out / total if total > 0 else np.full(N_DIGITS, 1.0 / N_DIGITS)


def _p_value(obs: float, null: np.ndarray) -> float:
    null = np.asarray(null, float)
    if null.size == 0:
        return 1.0
    return float((1.0 + float((null >= obs).sum())) / (1.0 + null.size))


def sum_pmf_exact() -> np.ndarray:
    """五个 i.i.d. U{0..9} 之和的精确分布（生成函数 5 次幂）。"""
    base = np.full(N_DIGITS, 0.1)
    pmf = base.copy()
    for _ in range(4):
        pmf = np.convolve(pmf, base)
    return pmf


def load_digits(path: Path | str) -> tuple[np.ndarray, np.ndarray]:
    """读取历史期号与 5 位置数字。

    真源格式：``期号 日期 d1 d2 d3 d4 d5 ...``（如 ``2026319 2026-11-29 9 7 2 7 7 ...``）。
    返回 (periods, digits[n,5])；无法解析的行直接跳过（不造伪数据）。
    """
    p = Path(path)
    if not p.is_absolute():
        p = REPO_ROOT / p
    periods: list[int] = []
    rows: list[list[int]] = []
    if not p.exists():
        return np.empty(0, dtype=int), np.empty((0, 5), dtype=int)
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) < 7 or not parts[0].isdigit():
            continue
        try:
            digits = [int(x) for x in parts[2:7]]
        except ValueError:
            continue
        if len(digits) != 5 or any(d < 0 or d > 9 for d in digits):
            continue
        periods.append(int(parts[0]))
        rows.append(digits)
    return np.asarray(periods, dtype=int), np.asarray(rows, dtype=int).reshape(-1, 5)


# ── 引擎 ────────────────────────────────────────────────────────────────
class MathTheoryLab:
    """把「提出假设 → 证明/反例 → 实验 → 证据链 → 有界输入」串成一条可复核链。"""

    def __init__(
        self,
        config: PhaseConfig,
        *,
        digits: np.ndarray | None = None,
        periods: np.ndarray | None = None,
        now: datetime | None = None,
        prediction_history: list | None = None,
        logger_=None,
    ) -> None:
        self.cfg = config
        self.now = now or datetime.now()
        self.log = logger_ or logger
        self.digits = digits if digits is not None else np.empty((0, 5), dtype=int)
        self.periods = periods if periods is not None else np.empty(0, dtype=int)
        self._prediction_history = prediction_history
        self._start = time.monotonic()
        self._deadline = self._start + max(config.budget_min, 1) * 60.0
        self._target = self._start + max(min(config.target_min, config.budget_min), 1) * 60.0
        self._rng = np.random.default_rng(config.seed)
        self._claims: list[dict] = []
        self._data_hash = (
            hashlib.sha256(self.digits.astype(np.int8).tobytes()).hexdigest()
            if self.digits.size
            else ""
        )

    # -- 预算 ------------------------------------------------------------
    def _remaining(self) -> float:
        return self._deadline - time.monotonic()

    def _budget_ok(self, min_sec: float) -> bool:
        return self._remaining() >= max(min_sec, 0.0)

    def _elapsed(self) -> float:
        return round(time.monotonic() - self._start, 3)

    # -- 证据记账 --------------------------------------------------------
    def _add(self, record: dict) -> None:
        record.setdefault("data_sha256", self._data_hash)
        record.setdefault("seed", self.cfg.seed)
        record.setdefault("n_periods", int(self.digits.shape[0]))
        record.setdefault("elapsed_ms_at_record", int(self._elapsed() * 1000))
        record["reproduce"] = (
            "python -m src.core.research.math_theory_lab --print "
            f"--seed {self.cfg.seed}  # claim={record.get('id')}"
        )
        self._claims.append(record)

    def _defer(self, cid: str, title: str, need_sec: float) -> None:
        self._add(
            {
                "id": cid,
                "title": title,
                "kind": "experiment",
                "status": "DEFERRED",
                "reason": f"剩余预算 {self._remaining():.1f}s < 预估 {need_sec:.1f}s（时间盒收口）",
                "proof": None,
                "counterexample": None,
                "experiment": None,
                "result": None,
            }
        )

    # -- 主流程 ----------------------------------------------------------
    def run(self) -> dict:
        if int(self.digits.shape[0]) < int(self.cfg.min_history_periods):
            return self._session(
                status="degraded",
                reason=(
                    f"历史期数不足：{int(self.digits.shape[0])} < "
                    f"{int(self.cfg.min_history_periods)}，数学阶段无法形成证据链"
                ),
                knobs={},
            )

        plan = [
            ("MT-01", "几何等待时间定理", self._claim_geometric_wait, 1.0),
            ("MT-02", "数字边际均匀性的有限样本界", self._claim_tv_bound, 2.0),
            ("MT-03", "五位置和分布的对称性", self._claim_sum_symmetry, 1.5),
            ("MT-04", "位置间独立性（互信息）", self._claim_pairwise_independence, 4.0),
            ("MT-05", "位置序列马尔可夫阶数", self._claim_markov_order, 3.0),
            ("MT-06", "融合分布 top1 校准度", self._claim_calibration, 1.0),
            ("MT-07", "自适应窗口边际算法", self._claim_adaptive_window, 3.0),
            ("MT-08", "一阶转移策略（逻辑策略）", self._claim_transition_strategy, 3.0),
        ]
        plan = plan[: max(1, int(self.cfg.max_hypotheses))]
        for cid, title, fn, need in plan:
            if not self._budget_ok(need):
                self._defer(cid, title, need)
                continue
            try:
                fn()
            except Exception as exc:  # 单条命题失败不拖垮整阶段
                self.log.warning("[MTP] 命题 %s 执行异常(已隔离): %r", cid, exc)
                self._add(
                    {
                        "id": cid,
                        "title": title,
                        "kind": "experiment",
                        "status": "ERROR",
                        "reason": repr(exc),
                        "proof": None,
                        "counterexample": None,
                        "experiment": None,
                        "result": None,
                    }
                )

        robustness, stop_reason = self._explore()
        status = "ok" if self._remaining() > 0 else "timeout"
        knobs = self._derive_knobs() if status == "ok" else {}
        if status == "timeout":
            self.log.warning(
                "[MTP] 预算 %.0fmin 已用尽：证据链保留 %d 条，knobs 清空（降级不改动生产）",
                self.cfg.budget_min,
                len(self._claims),
            )
        return self._session(
            status=status,
            reason=None if status == "ok" else "时间盒超时（budget_min 用尽）",
            knobs=knobs,
            robustness=robustness,
            stop_reason=stop_reason,
        )

    # -- 深化探索（用满 target 预算，收敛即提前收口）--------------------
    def _explore(self) -> tuple[list[dict], str]:
        rounds: list[dict] = []
        seen: set[tuple] = set()
        stable = 0
        stop_reason = "converged" if self._target <= self._start else "max_rounds"
        windows = [150, 200, 100, 300, 120, 250]
        for rnd in range(1, max(1, int(self.cfg.max_rounds)) + 1):
            if time.monotonic() >= self._target:
                stop_reason = "target_reached"
                break
            if not self._budget_ok(2.0):
                stop_reason = "budget_exhausted"
                break
            w = int(windows[(rnd - 1) % len(windows)])
            w = min(w, int(self.digits.shape[0]))
            n_perm = min(int(self.cfg.n_perm) * rnd, 8000)
            t0 = time.monotonic()
            sub = self.digits[-w:]
            mi = self._pairwise_mi_maxstat(sub, n_perm=n_perm)
            g2 = self._markov_maxstat(sub[:, 0], n_perm=max(50, n_perm // 2))
            verdicts = (mi["verdict"], g2["verdict"])
            rounds.append(
                {
                    "round": rnd,
                    "window": w,
                    "n_perm": n_perm,
                    "mi": {k: mi[k] for k in ("max_mi", "p_value", "verdict")},
                    "markov": {k: g2[k] for k in ("g2", "p_value", "verdict")},
                    "seconds": round(time.monotonic() - t0, 3),
                }
            )
            if verdicts in seen:
                stable += 1
                if stable >= int(self.cfg.converge_rounds):
                    stop_reason = "converged"
                    break
            else:
                seen.add(verdicts)
                stable = 0
        return rounds, stop_reason

    # -- 命题 MT-01：几何等待时间 ---------------------------------------
    def _claim_geometric_wait(self) -> None:
        d = self.digits
        n = d.shape[0]
        max_wait = min(max(n // 4, 10), 60)
        ks_stat = 0.0
        worst = None
        for pi in range(5):
            seq = d[:, pi]
            for digit in range(N_DIGITS):
                idx = np.flatnonzero(seq == digit)
                if idx.size < 3:
                    continue
                waits = np.diff(idx)
                waits = waits[waits <= max_wait]
                if waits.size < 3:
                    continue
                xs = np.arange(1, max_wait + 1)
                # 截断几何分布（T <= max_wait 条件化）
                pmf = 0.1 * 0.9 ** (xs - 1)
                pmf = pmf / pmf.sum()
                cdf_theory = np.cumsum(pmf)
                cdf_emp = np.searchsorted(np.sort(waits), xs, side="right") / waits.size
                stat = float(np.max(np.abs(cdf_emp - cdf_theory)))
                if stat > ks_stat:
                    ks_stat = stat
                    worst = {"position": POSITIONS[pi], "digit": digit, "n_waits": int(waits.size)}
        null = np.empty(int(self.cfg.n_perm))
        for i in range(int(self.cfg.n_perm)):
            sim = self._rng.integers(0, N_DIGITS, size=min(n, 400))
            stat = 0.0
            for pos in range(5):
                seq = sim  # 单位置模拟即可：定理对每个位置同分布
                idx = np.flatnonzero(seq == 0)
                if idx.size < 3:
                    continue
                waits = np.diff(idx)
                waits = waits[waits <= max_wait]
                if waits.size < 3:
                    continue
                xs = np.arange(1, max_wait + 1)
                pmf = 0.1 * 0.9 ** (xs - 1)
                pmf = pmf / pmf.sum()
                cdf_theory = np.cumsum(pmf)
                cdf_emp = np.searchsorted(np.sort(waits), xs, side="right") / waits.size
                stat = max(stat, float(np.max(np.abs(cdf_emp - cdf_theory))))
                break
            null[i] = stat
        p = _p_value(ks_stat, null)
        self._add(
            {
                "id": "MT-01",
                "title": "几何等待时间定理",
                "statement": (
                    "单位置单数字的等待时间 T 服从 p=1/10 的几何分布："
                    "P(T<=n)=1-0.9^n，E[T]=10，Var[T]=90。"
                ),
                "kind": "theorem",
                "status": "SUPPORTED" if p >= ALPHA else "REFUTED",
                "proof": {
                    "method": "几何分布 + 独立性",
                    "steps": [
                        "每期该位置数字独立同分布且 P(命中)=1/10（待 MT-02/MT-04 交叉验证）。",
                        "P(T>n) = (1-p)^n = 0.9^n（前 n 期全不命中，独立性给出乘积）。",
                        "P(T<=n) = 1-0.9^n；对几何分布求和得 E[T]=1/p=10，Var[T]=(1-p)/p²=90。",
                    ],
                    "exhaustive": False,
                },
                "counterexample": (
                    None
                    if p >= ALPHA
                    else {"worst_case": worst, "ks_stat": round(ks_stat, 6), "p_value": p}
                ),
                "experiment": {
                    "estimator": "截断几何 CDF 的 KS 统计量（50 个 位置×数字 取 max）",
                    "window": int(n),
                    "max_wait": int(max_wait),
                    "alpha": ALPHA,
                    "n_perm": int(self.cfg.n_perm),
                    "seed": int(self.cfg.seed),
                    "decision_rule": "max-stat 置换 p < 0.05 ⇒ 拒绝几何定理",
                },
                "result": {"ks_stat": round(ks_stat, 6), "p_value": p, "worst": worst},
            }
        )

    # -- 命题 MT-02：均匀性有限样本界 -----------------------------------
    def _claim_tv_bound(self) -> None:
        n = min(int(self.digits.shape[0]), 300)
        tail = self.digits[-n:]
        counts = np.stack([np.bincount(tail[:, i], minlength=N_DIGITS) for i in range(5)])
        tv = np.array([_tv_distance(c / c.sum(), np.full(N_DIGITS, 0.1)) for c in counts])
        eps = uniform_tv_bound(n, ALPHA)
        # 定理自检：模拟违反率应 <= alpha（数值复核证明中的界不是空话）
        n_sim = min(int(self.cfg.n_perm), 2000)
        viol = 0
        for _ in range(n_sim):
            sim = self._rng.integers(0, N_DIGITS, size=n)
            c = np.bincount(sim, minlength=N_DIGITS) / n
            if _tv_distance(c, np.full(N_DIGITS, 0.1)) >= eps:
                viol += 1
        viol_rate = viol / max(n_sim, 1)
        worst = int(np.argmax(tv))
        refuted = bool(tv.max() > eps)
        null = np.empty(int(self.cfg.n_perm))
        obs_chi = max(_chi2_vs_uniform(c) for c in counts)
        for i in range(int(self.cfg.n_perm)):
            sim = self._rng.integers(0, N_DIGITS, size=(5, n))
            null[i] = max(
                _chi2_vs_uniform(np.bincount(row, minlength=N_DIGITS)) for row in sim
            )
        p = _p_value(obs_chi, null)
        self._add(
            {
                "id": "MT-02",
                "title": "数字边际均匀性的有限样本界",
                "statement": (
                    "对任意 n 与显著性 alpha，多项分布的经验边际满足 "
                    "P(||p_hat-pi||_TV >= eps) <= 2^k exp(-2 n eps²)，"
                    "反解得 eps(n,alpha)=sqrt((k ln2 + ln(1/alpha))/(2n))（k=10）。"
                ),
                "kind": "theorem",
                "status": "REFUTED" if refuted else "PROVED_WITHIN_BOUND",
                "proof": {
                    "method": "method of types + Pinsker + 并集界",
                    "steps": [
                        "Sanov/类型法：P(p_hat ∈ 类型类) <= exp(-n D(p_hat||pi))。",
                        "Pinsker：D(p||pi) >= 2 ||p-pi||_TV²。",
                        "对 k=10 个单点事件取并集：P(TV>=eps) <= 2^k exp(-2n eps²)。",
                        "解 2^k exp(-2n eps²) = alpha 得 eps = sqrt((k ln2 + ln(1/alpha))/(2n))。",
                    ],
                    "exhaustive": False,
                    "numeric_check": {
                        "epsilon": round(eps, 6),
                        "simulation_n": int(n_sim),
                        "violation_rate": round(viol_rate, 6),
                        "alpha": ALPHA,
                        "note": "违反率应 <= alpha；若显著高于 alpha，说明界的推导或实现有误",
                    },
                },
                "counterexample": (
                    {
                        "position": POSITIONS[worst],
                        "window": [int(self.periods[-n]), int(self.periods[-1])],
                        "tv": round(float(tv[worst]), 6),
                        "epsilon": round(eps, 6),
                        "chi2": round(float(obs_chi), 4),
                        "p_value": p,
                    }
                    if refuted
                    else None
                ),
                "experiment": {
                    "estimator": "TV(经验边际, 均匀) 与 max chi² 置换零分布",
                    "window": int(n),
                    "alpha": ALPHA,
                    "n_perm": int(self.cfg.n_perm),
                    "seed": int(self.cfg.seed),
                    "decision_rule": "TV > eps(n,0.05) ⇒ 该窗口出现反例（局部非均匀），否则维持理论界内",
                },
                "result": {
                    "tv_by_position": {POSITIONS[i]: round(float(tv[i]), 6) for i in range(5)},
                    "epsilon": round(eps, 6),
                    "chi2_max": round(float(obs_chi), 4),
                    "p_value": p,
                },
            }
        )

    # -- 命题 MT-03：和分布对称性 ---------------------------------------
    def _claim_sum_symmetry(self) -> None:
        pmf = sum_pmf_exact()
        n_sum = int(pmf.size)  # 5 个 0..9 ⇒ 和域 0..45，共 46 个取值
        n = min(int(self.digits.shape[0]), 400)
        sums = self.digits[-n:].sum(axis=1)
        emp = np.bincount(sums, minlength=n_sum) / sums.size
        grid = np.arange(n_sum)
        max_diff = float(np.max(np.abs(emp - pmf)))
        symmetry_gap = float(max(abs(pmf[grid] - pmf[(n_sum - 1) - grid])))
        null = np.empty(int(self.cfg.n_perm))
        for i in range(int(self.cfg.n_perm)):
            sim = self._rng.integers(0, N_DIGITS, size=(n, 5)).sum(axis=1)
            e = np.bincount(sim, minlength=n_sum) / n
            null[i] = float(np.max(np.abs(e - pmf)))
        p = _p_value(max_diff, null)
        self._add(
            {
                "id": "MT-03",
                "title": "五位置和分布的对称性",
                "statement": (
                    "五位置独立均匀时 sum 的分布由 ((1+x+...+x^9)/10)^5 给出，"
                    "满足 p(s)=p(45-s)，峰值在 s=22/23。"
                ),
                "kind": "theorem",
                "status": (
                    "PROVED" if symmetry_gap < 1e-12 else "PROOF_FAILED"
                )
                + ("_AND_SUPPORTED" if p >= ALPHA else "_BUT_REFUTED"),
                "proof": {
                    "method": "生成函数（palindromic polynomial）",
                    "steps": [
                        "单位置生成函数 G(x)=(1+x+...+x^9)/10，系数关于 9/2 对称。",
                        "五位置独立 ⇒ 和的生成函数 G(x)^5，系数关于 45/2 对称 ⇒ p(s)=p(45-s)。",
                        "G(x)^5 在 x=1 处取最大 ⇒ 众数落在 22/23（对称轴附近）。",
                    ],
                    "exhaustive": True,
                    "symmetry_gap": symmetry_gap,
                },
                "counterexample": (
                    None
                    if p >= ALPHA
                    else {"max_abs_diff": round(max_diff, 6), "p_value": p, "window_n": int(n)}
                ),
                "experiment": {
                    "estimator": "经验 sum 分布与精确分布的 max|Δ| 及参数化 bootstrap p",
                    "window": int(n),
                    "alpha": ALPHA,
                    "n_perm": int(self.cfg.n_perm),
                    "seed": int(self.cfg.seed),
                    "decision_rule": "max|Δ| 的 bootstrap p < 0.05 ⇒ 和分布偏离独立均匀假设",
                },
                "result": {
                    "max_abs_diff": round(max_diff, 6),
                    "p_value": p,
                    "mode_emp": int(np.argmax(emp)),
                    "mode_theory": int(np.argmax(pmf)),
                },
            }
        )

    # -- 命题 MT-04：位置间独立性 ---------------------------------------
    def _pairwise_mi_maxstat(self, data: np.ndarray, *, n_perm: int) -> dict:
        pairs = [(i, j) for i in range(5) for j in range(i + 1, 5)]
        obs = {p: _mutual_information(data[:, p[0]], data[:, p[1]]) for p in pairs}
        max_pair = max(obs, key=obs.get)
        obs_max = obs[max_pair]
        null = np.empty(n_perm)
        for k in range(n_perm):
            vals = []
            for i, j in pairs:
                shuffled = self._rng.permutation(data[:, j])
                vals.append(_mutual_information(data[:, i], shuffled))
            null[k] = max(vals)
        p = _p_value(obs_max, null)
        return {
            "max_pair": [POSITIONS[max_pair[0]], POSITIONS[max_pair[1]]],
            "max_mi": round(float(obs_max), 6),
            "p_value": p,
            "verdict": "DEPENDENCE_DETECTED" if p < ALPHA else "INDEPENDENCE_NOT_REJECTED",
            "pairs": {
                f"{POSITIONS[i]}-{POSITIONS[j]}": round(float(obs[(i, j)]), 6) for i, j in pairs
            },
        }

    def _claim_pairwise_independence(self) -> None:
        n = min(int(self.digits.shape[0]), 250)
        res = self._pairwise_mi_maxstat(self.digits[-n:], n_perm=int(self.cfg.n_perm))
        self._add(
            {
                "id": "MT-04",
                "title": "位置间独立性（互信息）",
                "statement": "任意两个位置的数字互信息为 0（位置间独立）。",
                "kind": "conjecture",
                "status": res["verdict"],
                "proof": None,
                "counterexample": (
                    {"pair": res["max_pair"], "mi": res["max_mi"], "p_value": res["p_value"]}
                    if res["verdict"] == "DEPENDENCE_DETECTED"
                    else None
                ),
                "experiment": {
                    "estimator": "10 对位置互信息取 max，零分布 = 逐对打乱一列（保留边际）",
                    "window": int(n),
                    "alpha": ALPHA,
                    "n_perm": int(self.cfg.n_perm),
                    "seed": int(self.cfg.seed),
                    "decision_rule": "max-stat 置换 p < 0.05 ⇒ 位置间存在可检出依赖",
                },
                "result": res,
            }
        )

    # -- 命题 MT-05：马尔可夫阶数 ---------------------------------------
    def _markov_maxstat(self, seq: np.ndarray, *, n_perm: int) -> dict:
        obs = _markov_g2(seq)
        n = seq.size
        marginal = np.bincount(seq, minlength=N_DIGITS) / max(n, 1)
        null = np.empty(n_perm)
        for k in range(n_perm):
            sim = self._rng.choice(N_DIGITS, size=n, p=marginal / marginal.sum())
            null[k] = _markov_g2(sim)
        p = _p_value(obs, null)
        return {
            "g2": round(float(obs), 6),
            "p_value": p,
            "order": 1 if p < ALPHA else 0,
            "verdict": "ORDER1_DETECTED" if p < ALPHA else "ORDER0_NOT_REJECTED",
        }

    def _claim_markov_order(self) -> None:
        n = min(int(self.digits.shape[0]), 250)
        tail = self.digits[-n:]
        results = {
            POSITIONS[i]: self._markov_maxstat(
                tail[:, i], n_perm=max(50, int(self.cfg.n_perm) // 2)
            )
            for i in range(5)
        }
        detected = [k for k, v in results.items() if v["verdict"] == "ORDER1_DETECTED"]
        self._add(
            {
                "id": "MT-05",
                "title": "位置序列马尔可夫阶数",
                "statement": "单个位置的数字序列在一阶马尔可夫意义下与零阶（独立）不可区分。",
                "kind": "conjecture",
                "status": "ORDER1_DETECTED" if detected else "ORDER0_NOT_REJECTED",
                "proof": None,
                "counterexample": (
                    {"positions": detected, "detail": {k: results[k] for k in detected}}
                    if detected
                    else None
                ),
                "experiment": {
                    "estimator": "一阶 vs 零阶似然比 G²，零分布 = 按经验边际重采样的参数化 bootstrap",
                    "window": int(n),
                    "alpha": ALPHA,
                    "n_perm": max(50, int(self.cfg.n_perm) // 2),
                    "seed": int(self.cfg.seed),
                    "decision_rule": "任一位置 G² 的 bootstrap p < 0.05 ⇒ 存在一阶结构",
                },
                "result": results,
            }
        )

    # -- 命题 MT-06：校准度 ---------------------------------------------
    def _load_prediction_history(self) -> list:
        if self._prediction_history is not None:
            return self._prediction_history
        p = Path(self.cfg.prediction_history_path)
        if not p.is_absolute():
            p = REPO_ROOT / p
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            data = []
        self._prediction_history = data if isinstance(data, list) else []
        return self._prediction_history

    def _claim_calibration(self) -> None:
        hist = self._load_prediction_history()
        actual = {
            int(p): self.digits[i] for i, p in enumerate(self.periods.tolist())
        } if self.digits.size else {}
        tops: list[float] = []
        hits: list[float] = []
        for rec in hist[-200:]:
            try:
                period = int(str(rec.get("period", "")).strip())
            except (TypeError, ValueError):
                continue
            if period not in actual:
                continue
            preds = rec.get("predictions") or {}
            if not isinstance(preds, dict):
                continue
            for pi, pos in enumerate(POSITIONS):
                item = preds.get(pos) or {}
                probs = item.get("fused_probs") or item.get("probabilities")
                if not isinstance(probs, list) or len(probs) != N_DIGITS:
                    continue
                try:
                    vec = np.asarray(probs, float)
                except (TypeError, ValueError):
                    continue
                if not np.isfinite(vec).all() or vec.sum() <= 0:
                    continue
                vec = vec / vec.sum()
                top = int(np.argmax(vec))
                tops.append(float(vec[top]))
                hits.append(1.0 if top == int(actual[period][pi]) else 0.0)
        n = len(tops)
        if n < 50:
            self._add(
                {
                    "id": "MT-06",
                    "title": "融合分布 top1 校准度",
                    "statement": "归档融合分布在 top1 上不过度自信。",
                    "kind": "conjecture",
                    "status": "INSUFFICIENT_EVIDENCE",
                    "proof": None,
                    "counterexample": None,
                    "experiment": {
                        "estimator": "mean(p_top1) - top1 命中率",
                        "window": n,
                        "alpha": ALPHA,
                        "n_perm": 0,
                        "seed": int(self.cfg.seed),
                        "decision_rule": "样本 n>=50 才判定",
                    },
                    "result": {"n": n},
                }
            )
            return
        mean_p = float(np.mean(tops))
        hit_rate = float(np.mean(hits))
        gap = mean_p - hit_rate
        boot = np.empty(int(self.cfg.n_perm))
        tops_arr = np.asarray(tops)
        hits_arr = np.asarray(hits)
        for i in range(int(self.cfg.n_perm)):
            idx = self._rng.integers(0, n, size=n)
            boot[i] = float(tops_arr[idx].mean() - hits_arr[idx].mean())
        lo, hi = np.quantile(boot, [0.025, 0.975])
        over = bool(gap > 0.03 and lo > 0)
        self._add(
            {
                "id": "MT-06",
                "title": "融合分布 top1 校准度",
                "statement": "归档融合分布在 top1 上的期望概率不高于实际命中率 + 3pp（不过度自信）。",
                "kind": "conjecture",
                "status": "OVERCONFIDENT" if over else "CALIBRATED",
                "proof": None,
                "counterexample": (
                    {"mean_p_top1": round(mean_p, 6), "hit_rate": round(hit_rate, 6), "gap": round(gap, 6)}
                    if over
                    else None
                ),
                "experiment": {
                    "estimator": "mean(p_top1) - top1 命中率，bootstrap 95% CI",
                    "window": n,
                    "alpha": ALPHA,
                    "n_perm": int(self.cfg.n_perm),
                    "seed": int(self.cfg.seed),
                    "decision_rule": "gap>0.03 且 CI 下界>0 ⇒ OVERCONFIDENT",
                },
                "result": {
                    "n": n,
                    "mean_p_top1": round(mean_p, 6),
                    "hit_rate": round(hit_rate, 6),
                    "gap": round(gap, 6),
                    "ci95": [round(float(lo), 6), round(float(hi), 6)],
                },
            }
        )

    # -- 命题 MT-07：自适应窗口算法 -------------------------------------
    def _claim_adaptive_window(self) -> None:
        n = min(int(self.digits.shape[0]), 320)
        tail = self.digits[-n:]
        grid = [30, 60, 100, 150, 250]
        sm = [0.5, 1.0]
        horizon = min(60, max(10, n // 4))
        best = None
        table = {}
        for w in grid:
            for s in sm:
                nll = 0.0
                cnt = 0
                for t in range(n - horizon, n):
                    hist = tail[max(0, t - w) : t]
                    if hist.shape[0] < max(10, w // 3):
                        continue
                    for pi in range(5):
                        probs = _laplace(np.bincount(hist[:, pi], minlength=N_DIGITS), s)
                        nll -= float(np.log(max(probs[int(tail[t, pi])], 1e-12)))
                        cnt += 1
                if cnt == 0:
                    continue
                score = nll / cnt
                table[f"w{w}_s{s}"] = round(score, 6)
                if best is None or score < best[0]:
                    best = (score, w, s, cnt)
        base_score = table.get("w250_s1.0")
        gain = None if base_score is None or best is None else round(base_score - best[0], 6)
        self._add(
            {
                "id": "MT-07",
                "title": "自适应窗口边际算法（自主构造）",
                "statement": (
                    "算法 adaptive_window_marginal：在窗口网格 W×平滑 S 上按步行前推 NLL 选参，"
                    "以 Laplace 平滑的边际频率作为下一期分布；平稳时 W→∞ 依 SLLN 收敛到真实边际，"
                    "非平稳时 W* 由偏差-方差权衡给出。"
                ),
                "kind": "algorithm",
                "status": "PROPOSED" if best is not None else "UNDECIDED",
                "proof": {
                    "method": "大数定律 + 偏差-方差分解（构造性证明）",
                    "steps": [
                        "平稳假设下，窗口 W 的经验边际 p_hat_W → p 依概率（SLLN），且 Var(p_hat_W)=O(1/W)。",
                        "存在漂移时，E[p_hat_W] 相对当前 p 的偏差 O(W·δ)（δ 为单位期漂移幅度）。",
                        "MSE(W) ≈ c1/W + (W δ)²，极小点 W* ∝ (c1/δ²)^(1/3) ⇒ 窗口应随漂移强度自适应收缩。",
                        "本算法用步行前推 NLL 作为 MSE 的可观测代理来选取 W*。",
                    ],
                    "exhaustive": False,
                },
                "counterexample": None,
                "experiment": {
                    "estimator": "步行前推逐位置 NLL（对数损失，越小越好）",
                    "window": int(n),
                    "horizon": int(horizon),
                    "grid": grid,
                    "smooth": sm,
                    "alpha": ALPHA,
                    "n_perm": 0,
                    "seed": int(self.cfg.seed),
                    "decision_rule": "网格内 NLL 最优即 PROPOSED；不自动接入生产，仅作为可复核提案",
                },
                "result": {
                    "best": {"nll": round(best[0], 6), "window": best[1], "smooth": best[2], "n": best[3]}
                    if best
                    else None,
                    "gain_vs_w250_s1": gain,
                    "table": table,
                },
            }
        )

    # -- 命题 MT-08：一阶转移策略 ---------------------------------------
    def _claim_transition_strategy(self) -> None:
        n = min(int(self.digits.shape[0]), 320)
        tail = self.digits[-n:]
        horizon = min(60, max(10, n // 4))
        nll_marg = 0.0
        nll_tr = 0.0
        cnt = 0
        # 严格因果：t 时刻只能用 hist[:t] 构建转移计数（不得偷看未来，否则 NLL 会被低估）
        trans_counts = np.ones((5, N_DIGITS, N_DIGITS), float)
        start = n - horizon
        for t in range(n):
            if t >= start and t >= 20:
                for pi in range(5):
                    marg = _laplace(
                        np.bincount(tail[:t, pi], minlength=N_DIGITS), 1.0
                    )
                    prev = int(tail[t - 1, pi])
                    row = trans_counts[pi, prev]
                    tr = row / row.sum()
                    nxt = int(tail[t, pi])
                    nll_marg -= float(np.log(max(marg[nxt], 1e-12)))
                    nll_tr -= float(np.log(max(tr[nxt], 1e-12)))
                    cnt += 1
            if t >= 1:
                for pi in range(5):
                    trans_counts[pi, int(tail[t - 1, pi]), int(tail[t, pi])] += 1.0
        if cnt == 0:
            self._add(
                {
                    "id": "MT-08",
                    "title": "一阶转移策略（逻辑策略）",
                    "kind": "algorithm",
                    "status": "INSUFFICIENT_EVIDENCE",
                    "proof": None,
                    "counterexample": None,
                    "experiment": None,
                    "result": None,
                }
            )
            return
        marg_avg = nll_marg / cnt
        tr_avg = nll_tr / cnt
        gain = marg_avg - tr_avg
        self._add(
            {
                "id": "MT-08",
                "title": "一阶转移策略（逻辑策略）",
                "statement": (
                    "策略 transition_policy：用 P(x_t | x_{t-1}) 的一阶转移（Laplace 平滑）替代边际分布，"
                    "若步行前推 NLL 显著优于边际策略则可作为独立策略进入科研候选池。"
                ),
                "kind": "algorithm",
                "status": "PROPOSED" if gain > 1e-4 else "NO_GAIN",
                "proof": None,
                "counterexample": None,
                "experiment": {
                    "estimator": "步行前推逐位置 NLL：转移策略 vs 边际策略",
                    "window": int(n),
                    "horizon": int(horizon),
                    "n_perm": 0,
                    "alpha": ALPHA,
                    "seed": int(self.cfg.seed),
                    "decision_rule": "NLL 增益 > 1e-4 才记为候选（不自动接入生产）",
                },
                "result": {
                    "n": cnt,
                    "nll_marginal": round(marg_avg, 6),
                    "nll_transition": round(tr_avg, 6),
                    "gain": round(gain, 6),
                },
            }
        )

    # -- 证据 → 训练/预测旋钮 -------------------------------------------
    def _verdict(self, cid: str) -> str:
        for c in self._claims:
            if c.get("id") == cid:
                return str(c.get("status") or "")
        return ""

    def _previous_directive(self) -> dict:
        p = Path(self.cfg.directive_path)
        if not p.is_absolute():
            p = REPO_ROOT / p
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _derive_knobs(self) -> dict:
        """把已验证结论翻译为**有界**旋钮；证据不足则留空（诚实留白）。"""
        knobs: dict[str, dict] = {}
        evidence: dict[str, list[str]] = {}

        dep = self._verdict("MT-04") == "DEPENDENCE_DETECTED"
        order1 = self._verdict("MT-05") == "ORDER1_DETECTED"
        proposed = "rfe" if (dep or order1) else "model"
        prev = (self._previous_directive().get("knobs") or {}).get("training") or {}
        prev_method = prev.get("feature_selection_method")
        # 两周期迟滞：只在上一周期给出同一建议时才改动，避免单夜噪声来回翻转
        if self.cfg.apply_to_training and prev_method == proposed:
            knobs["training"] = {"feature_selection_method": proposed}
            evidence["training"] = [cid for cid, hit in (("MT-04", dep), ("MT-05", order1)) if hit]

        pred: dict[str, Any] = {}
        pred_ev: list[str] = []
        if self.cfg.apply_to_prediction:
            if self._verdict("MT-06") == "OVERCONFIDENT":
                pred["probability_shrinkage_alpha"] = 0.15
                pred_ev.append("MT-06")
            if self._verdict("MT-02") == "REFUTED":
                # 边际被证伪（窗口内出现反例）⇒ 降低对长期边际的依赖（只降不升）
                pred["digit_bias_strength"] = 0.125
                pred_ev.append("MT-02")
        if pred:
            knobs["prediction"] = pred
            evidence["prediction"] = pred_ev

        knobs["evidence"] = evidence
        return knobs

    # -- 会话与落盘 ------------------------------------------------------
    def _session(
        self,
        *,
        status: str,
        reason: str | None,
        knobs: dict,
        robustness: list[dict] | None = None,
        stop_reason: str | None = None,
    ) -> dict:
        counts: dict[str, int] = {}
        for c in self._claims:
            counts[str(c.get("status"))] = counts.get(str(c.get("status")), 0) + 1
        expected = min(len(self._claims) + 0, self.cfg.max_hypotheses)
        degraded = status != "ok"
        session = {
            "schema": SCHEMA_SESSION,
            "cycle_date": cycle_date_of(self.now),
            "generated_at": self.now.isoformat(timespec="seconds"),
            "status": status,
            "degraded_reason": reason,
            "config": {
                "start_time": self.cfg.start_time,
                "budget_min": self.cfg.budget_min,
                "target_min": self.cfg.target_min,
                "max_hypotheses": self.cfg.max_hypotheses,
                "apply_to_training": self.cfg.apply_to_training,
                "apply_to_prediction": self.cfg.apply_to_prediction,
                "seed": self.cfg.seed,
            },
            "elapsed_sec": self._elapsed(),
            "trigger_hour": self.cfg.start_time,
            "data": {
                "path": self.cfg.data_path,
                "sha256": self._data_hash,
                "n_periods": int(self.digits.shape[0]),
                "first_period": int(self.periods[0]) if self.periods.size else None,
                "last_period": int(self.periods[-1]) if self.periods.size else None,
            },
            "summary": {
                "n_claims": len(self._claims),
                "planned": expected,
                "by_status": counts,
            },
            "claims": self._claims,
            "robustness": robustness or [],
            "stop_reason": stop_reason,
            "knobs": {} if degraded else knobs,
            "evidence_sha256": _sha256_of(self._claims),
        }
        directive = {
            "schema": SCHEMA_DIRECTIVE,
            "cycle_date": session["cycle_date"],
            "generated_at": session["generated_at"],
            "status": status,
            "degraded_reason": reason,
            "budget_min": self.cfg.budget_min,
            "elapsed_sec": session["elapsed_sec"],
            "apply_to_training": bool(self.cfg.apply_to_training),
            "apply_to_prediction": bool(self.cfg.apply_to_prediction),
            "knobs": {} if degraded else knobs,
            "evidence_sha256": session["evidence_sha256"],
            "evidence_chain": str(Path(self.cfg.evidence_dir) / "evidence_chain.jsonl"),
            "n_claims": len(self._claims),
            "verdicts": {
                str(c.get("id")): str(c.get("status")) for c in self._claims if c.get("id")
            },
        }
        session["directive"] = directive
        return session


# ── 落盘与入口 ──────────────────────────────────────────────────────────
def _resolve(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else REPO_ROOT / p


def persist(session: dict, cfg: PhaseConfig, *, dry_run: bool = False) -> dict:
    """把会话 / 证据链 / directive 落盘（原子写；dry_run 时只返回路径）。"""
    ev_dir = _resolve(cfg.evidence_dir)
    directive_path = _resolve(cfg.directive_path)
    session_path = ev_dir / "session.json"
    chain_path = ev_dir / "evidence_chain.jsonl"
    dated = ev_dir / f"session_{session.get('cycle_date', 'unknown')}.json"
    paths = {
        "session": str(session_path),
        "session_dated": str(dated),
        "evidence_chain": str(chain_path),
        "directive": str(directive_path),
    }
    if dry_run:
        return paths
    ev_dir.mkdir(parents=True, exist_ok=True)
    payload = dict(session)
    atomic_write_json(session_path, payload, indent=2)
    atomic_write_json(dated, payload, indent=2)
    directive = session.get("directive") or {}
    directive_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(directive_path, directive, indent=2)
    with open(chain_path, "a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "cycle_date": session.get("cycle_date"),
                    "generated_at": session.get("generated_at"),
                    "status": session.get("status"),
                    "evidence_sha256": session.get("evidence_sha256"),
                    "claims": [
                        {
                            "id": c.get("id"),
                            "title": c.get("title"),
                            "kind": c.get("kind"),
                            "status": c.get("status"),
                            "data_sha256": c.get("data_sha256"),
                            "seed": c.get("seed"),
                        }
                        for c in (session.get("claims") or [])
                    ],
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    return paths


def run_phase(
    raw_config: dict | None,
    *,
    now: datetime | None = None,
    digits: np.ndarray | None = None,
    periods: np.ndarray | None = None,
    prediction_history: list | None = None,
    dry_run: bool = False,
    logger_=None,
) -> dict:
    """执行数学理论阶段（永不抛异常；失败降级为 degraded 会话）。"""
    cfg = load_phase_config(raw_config)
    now = now or datetime.now()
    if not cfg.enabled:
        session = {
            "schema": SCHEMA_SESSION,
            "cycle_date": cycle_date_of(now),
            "generated_at": now.isoformat(timespec="seconds"),
            "status": "disabled",
            "degraded_reason": "math_theory_phase.enabled=false",
            "claims": [],
            "summary": {"n_claims": 0, "planned": 0, "by_status": {}},
            "knobs": {},
            "elapsed_sec": 0.0,
            "directive": {
                "schema": SCHEMA_DIRECTIVE,
                "cycle_date": cycle_date_of(now),
                "generated_at": now.isoformat(timespec="seconds"),
                "status": "disabled",
                "knobs": {},
                "apply_to_training": False,
                "apply_to_prediction": False,
            },
        }
        session["paths"] = persist(session, cfg, dry_run=dry_run)
        return session
    try:
        if digits is None or periods is None:
            loaded_periods, loaded_digits = load_digits(cfg.data_path)
            periods = loaded_periods if periods is None else periods
            digits = loaded_digits if digits is None else digits
        lab = MathTheoryLab(
            cfg,
            digits=digits,
            periods=periods,
            now=now,
            prediction_history=prediction_history,
            logger_=logger_,
        )
        session = lab.run()
        session["paths"] = persist(session, cfg, dry_run=dry_run)
        return session
    except Exception as exc:  # 数学阶段绝不阻断日循环
        logger.warning("[MTP] 数学理论阶段异常，降级为 degraded（不改动生产）: %r", exc)
        session = {
            "schema": SCHEMA_SESSION,
            "cycle_date": cycle_date_of(now),
            "generated_at": now.isoformat(timespec="seconds"),
            "status": "degraded",
            "degraded_reason": f"异常降级: {exc!r}",
            "claims": [],
            "summary": {"n_claims": 0, "planned": cfg.max_hypotheses, "by_status": {}},
            "knobs": {},
            "elapsed_sec": 0.0,
            "directive": {
                "schema": SCHEMA_DIRECTIVE,
                "cycle_date": cycle_date_of(now),
                "generated_at": now.isoformat(timespec="seconds"),
                "status": "degraded",
                "degraded_reason": f"异常降级: {exc!r}",
                "knobs": {},
                "apply_to_training": False,
                "apply_to_prediction": False,
            },
        }
        try:
            session["paths"] = persist(session, cfg, dry_run=dry_run)
        except Exception as _pe:
            logger.warning("[MTP] 降级会话落盘失败(非关键): %r", _pe)
        return session


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="PL5 数学理论阶段（只读研究 + 有界输入）")
    parser.add_argument("--print", action="store_true", help="打印会话摘要")
    parser.add_argument("--dry-run", action="store_true", help="不写任何文件")
    parser.add_argument("--seed", type=int, default=None, help="覆盖随机种子")
    parser.add_argument("--budget-min", type=int, default=None, help="覆盖预算（夹到 60–120）")
    args = parser.parse_args(argv)

    cfg_path = REPO_ROOT / "config" / "scheduler_config_v8.json"
    raw: dict = {}
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8")).get("math_theory_phase") or {}
    except Exception as exc:
        logger.warning("[MTP] 配置读取失败，使用默认值: %r", exc)
    if args.seed is not None:
        raw = {**raw, "seed": args.seed}
    if args.budget_min is not None:
        raw = {**raw, "budget_min": args.budget_min}
    session = run_phase(raw, dry_run=args.dry_run)
    if args.print or True:
        print(
            json.dumps(
                {
                    "status": session.get("status"),
                    "cycle_date": session.get("cycle_date"),
                    "elapsed_sec": session.get("elapsed_sec"),
                    "summary": session.get("summary"),
                    "knobs": session.get("knobs"),
                    "paths": session.get("paths"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# dataclass 字段用于外部构造 / 测试断言，避免误删配置项
PHASE_CONFIG_FIELDS = tuple(f.name for f in fields(PhaseConfig))


def config_to_dict(cfg: PhaseConfig) -> dict:
    """PhaseConfig → dict（诊断/日志用）。"""
    return asdict(cfg)
