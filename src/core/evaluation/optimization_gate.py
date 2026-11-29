"""PL5 模型侧优化门控（C）—— 任何「优化」进入生产前的三道门 + A/B 台账。

设计来源：2026-10-18「模型侧四环设计」C 部分。
定位：旁路模块——由 scripts/run_optimization_gate.py 显式调用。promote/rollback
只写 models/rollout_state.json 状态文件并留痕，**不触碰生产权重与调度**；
真正把建议落到 models/evaluation_feedback.json 仍需人工拍板（审核确认员流程）。

三道门（任一失败即拒绝）：
1. 置换门   —— 配对置换检验，候选优于基线的 p 值过 BH-FDR (q<0.05)
2. 样本外门 —— 样本外平均改善 > 0
3. 稳定性门 —— 近 N≥10 期逐期改善方向一致率 ≥90%

统计口径：metric 为「越大越好」的逐期分数（如 -Brier、top-k 命中 0/1）。
与 SignalGate 的关系：signal_gate.py:171 _permutation_gate 管「信号真假」，
本模块管「模型/策略变更能否上岗」，互不替代。
"""
from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from src.core.stats import bh_qvalues

PROJECT_ROOT = Path(__file__).resolve().parents[3]  # .../src/core/evaluation -> F:\PL5
AB_LEDGER_PATH = PROJECT_ROOT / "models" / "ab_test_ledger.jsonl"
ROLLOUT_STATE_PATH = PROJECT_ROOT / "models" / "rollout_state.json"

DEFAULT_Q = 0.05
DEFAULT_N_PERM = 5000
DEFAULT_MIN_STABILITY_PERIODS = 10
DEFAULT_MIN_CONSISTENCY = 0.9
DEFAULT_SEED = 42


# ---------------------------------------------------------------- 统计核


def paired_permutation_test(
    baseline: Sequence[float],
    candidate: Sequence[float],
    n_perm: int = DEFAULT_N_PERM,
    seed: int = DEFAULT_SEED,
) -> dict[str, float]:
    """配对置换检验 H0: 候选与基线无差。返回 {obs_diff, p_value, ...}。

    p = (1 + #{perm_diff >= obs_diff}) / (n_perm + 1)（+1 校正，p∈(0,1]，
    与 signal_gate._permutation_gate 同一口径）。
    """
    b = np.asarray(baseline, dtype=float)
    c = np.asarray(candidate, dtype=float)
    if b.shape != c.shape or b.ndim != 1 or len(b) < 2:
        raise ValueError(f"配对分数长度须一致且 ≥2: {b.shape} vs {c.shape}")
    d = c - b
    obs = float(d.mean())
    rng = np.random.default_rng(seed)
    signs = rng.choice(np.array([-1.0, 1.0]), size=(n_perm, len(d)))
    perm_stats = (signs * d[np.newaxis, :]).mean(axis=1)
    p_value = float((1 + int((perm_stats >= obs).sum())) / (n_perm + 1))
    return {
        "obs_diff": round(obs, 8),
        "p_value": p_value,
        "n_perm": int(n_perm),
        "seed": int(seed),
        "n_pairs": int(len(d)),
    }


def bh_fdr(pvals: Sequence[float], q: float = DEFAULT_Q) -> tuple[list[bool], list[float]]:
    """Benjamini-Hochberg 多重检验校正。返回 (reject 列表, 校正后 q 值列表)。

    【审计 M1 2026-10-25】改为调用 canonical ``src.core.stats.bh_qvalues``；
    与旧实现的降序累积 min / clip 语义逐位一致。
    """
    q_full = bh_qvalues([float(x) for x in pvals])
    # BH 拒绝规则：校正后 q 值 ≤ 名义水平 q（不是原始 p ≤ q_adj）
    reject = [bool(qq <= q) for qq in q_full]
    return reject, q_full


# ---------------------------------------------------------------- 三道门


@dataclass
class GateDecision:
    """一次候选评审的完整结论。passed=False 时 reasons 说明每道门的失败细节。"""

    candidate: str
    passed: bool
    permutation: dict[str, Any] = field(default_factory=dict)
    out_of_sample: dict[str, Any] = field(default_factory=dict)
    stability: dict[str, Any] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    evaluated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_candidate(
    candidate: str,
    baseline: Sequence[float],
    candidate_scores: Sequence[float],
    *,
    q: float = DEFAULT_Q,
    n_perm: int = DEFAULT_N_PERM,
    min_stability_periods: int = DEFAULT_MIN_STABILITY_PERIODS,
    min_consistency: float = DEFAULT_MIN_CONSISTENCY,
    p_value: float | None = None,
    seed: int = DEFAULT_SEED,
) -> GateDecision:
    """三道门评审。多候选时调用方应收集各候选 p_value 后统一 bh_fdr 再复查。"""
    perm = paired_permutation_test(baseline, candidate_scores, n_perm=n_perm, seed=seed)
    d = np.asarray(candidate_scores, dtype=float) - np.asarray(baseline, dtype=float)

    # 门 2：样本外平均改善 > 0
    oos_pass = bool(perm["obs_diff"] > 0)

    # 门 3：稳定性（方向一致率）
    nonzero = d[d != 0]
    n_eff = int(len(nonzero))
    if n_eff >= 1:
        pos_rate = float((nonzero > 0).mean())
        consistency = max(pos_rate, 1.0 - pos_rate)
    else:
        consistency = 0.0
    stab_pass = bool(len(d) >= min_stability_periods and consistency >= min_consistency)

    # 门 1：置换 + FDR（单候选时直接比 q；多候选由调用方二次 BH 复查）
    if p_value is None:
        p_value = perm["p_value"]
    perm_pass = bool(p_value < q)

    reasons: list[str] = []
    if not perm_pass:
        reasons.append(f"置换门未过: p={p_value:.4g} ≥ q={q}")
    if not oos_pass:
        reasons.append(f"样本外门未过: 平均改善 {perm['obs_diff']:.6g} ≤ 0")
    if not stab_pass:
        reasons.append(
            f"稳定性门未过: 期数 {len(d)}<{min_stability_periods} 或方向一致率 "
            f"{consistency:.2f}<{min_consistency}"
        )

    return GateDecision(
        candidate=candidate,
        passed=not reasons,
        permutation={**perm, "passed": perm_pass, "p_value_input": p_value},
        out_of_sample={"obs_diff": perm["obs_diff"], "passed": oos_pass},
        stability={
            "n_periods": int(len(d)),
            "consistency": round(consistency, 4),
            "min_periods": min_stability_periods,
            "min_consistency": min_consistency,
            "passed": stab_pass,
        },
        reasons=reasons,
        evaluated_at=time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
    )


def evaluate_multi(
    baseline: Sequence[float],
    candidates: dict[str, Sequence[float]],
    *,
    q: float = DEFAULT_Q,
    n_perm: int = DEFAULT_N_PERM,
    seed: int = DEFAULT_SEED,
) -> dict[str, GateDecision]:
    """多候选评审：先各自置换，再统一 BH-FDR 复查门 1（防多重比较污染）。"""
    perms = {
        name: paired_permutation_test(baseline, scores, n_perm=n_perm, seed=seed)
        for name, scores in candidates.items()
    }
    names = list(candidates)
    rejects, qvals = bh_fdr([perms[n]["p_value"] for n in names], q=q)
    decisions: dict[str, GateDecision] = {}
    for name, rej, qv in zip(names, rejects, qvals):
        decisions[name] = evaluate_candidate(
            name, baseline, candidates[name], q=q, n_perm=n_perm,
            p_value=perms[name]["p_value"], seed=seed,
        )
        decisions[name].permutation["bh_reject"] = bool(rej)
        decisions[name].permutation["bh_q"] = round(qv, 6)
        if not rej and "置换门未过" not in decisions[name].reasons:
            decisions[name].reasons.insert(0, f"置换门未过: BH-FDR q={qv:.4g} > {q}")
            decisions[name].passed = False
    return decisions


# ---------------------------------------------------------------- A/B 台账与发布状态


class ABLedger:
    """JSONL 台账：每次评审追加一行，可审计、可回看历史结论。"""

    def __init__(self, path: Path = AB_LEDGER_PATH) -> None:
        self.path = Path(path)

    def append(self, decision: GateDecision, **extra: Any) -> None:
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"), **extra,
               **decision.to_dict()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    def tail(self, n: int = 20) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows = [json.loads(line) for line in
                self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return rows[-int(n):]


class RolloutState:
    """发布状态：active_version + 历史。promote/rollback 仅写状态文件留痕，
    生产权重的实际切换由人工按状态文件执行（审核确认员拍板流程）。"""

    def __init__(self, path: Path = ROLLOUT_STATE_PATH) -> None:
        self.path = Path(path)
        self._data: dict[str, Any] = {"active_version": None, "history": []}

    def load(self) -> dict[str, Any]:
        if self.path.exists():
            with self.path.open("r", encoding="utf-8") as fh:
                self._data = json.load(fh)
        return self._data

    def _save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(self._data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def promote(self, version: str, note: str = "") -> dict[str, Any]:
        d = self.load()
        d["history"].append({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
            "action": "promote", "version": version, "note": note,
        })
        d["active_version"] = version
        self._save()
        return d

    def rollback(self, version: str, note: str = "") -> dict[str, Any]:
        d = self.load()
        d["history"].append({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
            "action": "rollback", "version": version, "note": note,
        })
        d["active_version"] = version
        self._save()
        return d


# ---------------------------------------------------------------- CLI


def main() -> int:
    ap = argparse.ArgumentParser(description="PL5 优化门控（旁路）")
    ap.add_argument("--pairs-file", required=True,
                    help="JSON: {candidate, baseline:[...], candidate:[...], meta:{...}}")
    ap.add_argument("--q", type=float, default=DEFAULT_Q)
    ap.add_argument("--n-perm", type=int, default=DEFAULT_N_PERM)
    args = ap.parse_args()

    with open(args.pairs_file, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    decision = evaluate_candidate(
        str(payload.get("candidate", "unknown")),
        payload["baseline"], payload["candidate"],
        q=args.q, n_perm=args.n_perm,
    )
    ledger = ABLedger()
    ledger.append(decision, meta=payload.get("meta", {}))
    print(json.dumps(decision.to_dict(), ensure_ascii=False, indent=2))
    return 0 if decision.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
