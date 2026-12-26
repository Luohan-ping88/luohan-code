"""工程性能主张（ENGINEERING）：延迟、内存、稳定性、可复现。

## 为什么"显著更负的 ΔNLL"在这里是错的口径

工程主张问的是**等价性**：新实现不会比旧实现慢/占更多内存/更不稳定。这本质是一个
**非劣检验**（TOST），而不是"是否显著更好"。用 ΔNLL 门去量工程改动，只会得到一个
与问题无关的答案：工程改动本来就不该改变预测分布。

## 判据（硬约束 + 统计等价性）

| 项 | 类型 | 判据 |
|---|---|---|
| 确定性 | 硬约束 | 同种子 N 次运行输出摘要必须唯一（``unique_outputs == 1``） |
| 稳定性 | 硬约束 | 观测周期内失败次数为 0，且周期数 ≥ 下限 |
| 可复现 | 硬约束 | 产物摘要与声明一致 |
| 延迟 | TOST | 配对对数比值的 90% CI 完全落在 ``±margin`` 内 |
| 内存 | TOST | 同上 |

判定规则：
* 任一硬约束违反 → ``FAIL``（工程问题无需统计推断，直接可观测）；
* TOST 双侧 CI 落在容差内 → ``PASS``；
* CI 越界且方向为退化 → ``FAIL_LATENCY_REGRESSED`` / ``FAIL_MEMORY_REGRESSED``；
* CI 太宽（配对样本不足或方差过大）→ ``INCONCLUSIVE`` + 所需配对数。
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from ..taxonomy import (
    ClaimSpec,
    Decision,
    Thresholds,
    Verdict,
    make_decision,
)
from ..taxonomy import (
    ReasonCode as R,
)


def _t_crit(df: int, alpha_two_sided: float = 0.10) -> float:
    """TOST 用的双侧临界值（默认 90% CI ⇒ 两个单侧各 5%）。"""
    try:
        from scipy import stats  # type: ignore

        return float(stats.t.ppf(1.0 - alpha_two_sided / 2.0, max(int(df), 1)))
    except Exception:  # 边界统一捕获：scipy 缺失 → 正态近似（仅影响保守度）
        return 1.6448536269514722


def tost_log_ratio(
    baseline: Sequence[float],
    candidate: Sequence[float],
    margin: float,
) -> dict[str, Any]:
    """配对对数比值的 TOST：返回 ``{n, mean, se, lo, hi, equivalent, direction}``。"""
    b = [float(x) for x in baseline]
    c = [float(x) for x in candidate]
    if len(b) != len(c) or len(b) < 2:
        raise ValueError(f"配对样本须等长且 ≥2: {len(b)} vs {len(c)}")
    diffs = [math.log(max(ci, 1e-12)) - math.log(max(bi, 1e-12)) for bi, ci in zip(b, c)]
    n = len(diffs)
    mean = sum(diffs) / n
    var = sum((d - mean) ** 2 for d in diffs) / (n - 1)
    se = math.sqrt(var / n)
    half = _t_crit(n - 1) * se
    lo, hi = mean - half, mean + half
    equivalent = bool(hi <= margin and lo >= -margin)
    direction = "regressed" if lo > margin else ("improved" if hi < -margin else "flat")
    # 达到 TOST 结论所需配对数（按当前 se 缩放）
    n_needed = None
    if se > 0 and abs(mean) < margin:
        # 需要 half_width ≈ (margin - |mean|) ⇒ n' = n*(half/half_target)²
        target_half = max(margin - abs(mean), 1e-9)
        n_needed = int(math.ceil(n * (half / target_half) ** 2))
    return {
        "n": n,
        "mean_log_ratio": round(mean, 8),
        "se": round(se, 8),
        "ci90": [round(lo, 6), round(hi, 6)],
        "margin": margin,
        "equivalent": equivalent,
        "direction": direction,
        "n_needed": n_needed,
    }


def evaluate(claim: ClaimSpec, evidence: dict[str, Any], th: Thresholds) -> Decision:
    """裁决一条工程性能主张。"""
    checks: dict[str, Any] = {}
    reasons: list[str] = []
    stats: dict[str, Any] = {"margin_log_ratio": th.eng_log_margin}
    hard_fail = False

    det = evidence.get("determinism") or {}
    if det:
        runs = int(det.get("n_runs") or 0)
        uniq = int(det.get("unique_outputs") or 0)
        ok = bool(runs >= th.eng_n_runs_for_determinism and uniq == 1)
        checks["determinism"] = ok
        stats["determinism"] = {"n_runs": runs, "unique_outputs": uniq}
        if not ok:
            hard_fail = True
            reasons.append(R.NONDETERMINISTIC)

    stab = evidence.get("stability") or {}
    if stab:
        cycles = int(stab.get("cycles") or 0)
        failures = int(stab.get("failures") or 0)
        ok = bool(cycles >= 1 and failures == 0)
        checks["stability"] = ok
        stats["stability"] = {"cycles": cycles, "failures": failures}
        if not ok:
            hard_fail = True
            reasons.append(R.UNSTABLE)

    repro = evidence.get("reproducibility")
    if isinstance(repro, dict):
        ok = bool(repro.get("digest_match"))
        checks["reproducibility"] = ok
        if not ok:
            hard_fail = True
            reasons.append(R.NOT_REPRODUCIBLE)

    for metric, code_ok, code_bad, key in (
        ("latency", R.LATENCY_WITHIN_TOLERANCE, R.LATENCY_REGRESSED, "lat"),
        ("memory", R.MEMORY_WITHIN_TOLERANCE, R.MEMORY_REGRESSED, "mem"),
    ):
        block = evidence.get(metric)
        if not isinstance(block, dict):
            checks[metric] = None
            continue
        base = block.get("baseline")
        cand = block.get("candidate")
        if not base or not cand:
            checks[metric] = None
            continue
        out = tost_log_ratio(base, cand, th.eng_log_margin)
        stats[metric] = out
        checks[metric] = out["equivalent"]
        if out["equivalent"]:
            reasons.append(code_ok)
        elif out["direction"] == "regressed":
            reasons.append(code_bad)
        else:
            reasons.append(R.UNDERPOWERED)
        # 记录配对样本是否达到下限
        checks[f"{metric}_enough_pairs"] = out["n"] >= th.eng_min_pairs

    if hard_fail:
        return make_decision(
            claim, Verdict.FAIL, reasons, checks=checks, stats=stats,
            next_action="先修工程缺陷（确定性/稳定性/可复现），再谈性能对比",
        )

    regressed = any(
        (checks.get(m) is False and (stats.get(m) or {}).get("direction") == "regressed")
        for m in ("latency", "memory")
    )
    if regressed:
        return make_decision(
            claim, Verdict.FAIL, reasons, checks=checks, stats=stats,
            next_action="存在可观测的性能退化：优化或回滚，不得以「预测更准」抵偿",
        )

    measured = [m for m in ("latency", "memory") if checks.get(m) is not None]
    if measured and all(checks[m] is True for m in measured):
        return make_decision(
            claim, Verdict.PASS, reasons or [R.NON_INFERIOR],
            checks=checks, stats=stats,
            next_action="工程等价成立：可进入探索轨合并",
        )

    needed = [
        (stats.get(m) or {}).get("n_needed") for m in measured
        if (stats.get(m) or {}).get("n_needed")
    ]
    return make_decision(
        claim, Verdict.INCONCLUSIVE,
        list(dict.fromkeys(reasons + [R.EVIDENCE_INSUFFICIENT, R.UNDERPOWERED])),
        checks=checks, stats=stats,
        required_n=max(needed) if needed else None,
        next_action=(
            f"补配对基线（当前 {measured} 的 CI 宽于容差；建议 ≥{max(needed) if needed else th.eng_min_pairs} 对）"
            if measured else "提供 latency/memory 的配对基线样本后重评"
        ),
    )


__all__ = ["evaluate", "tost_log_ratio"]
