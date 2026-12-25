"""决策场景主张（DECISION）：预算-覆盖、风险-成本下的期望效用。

## 为什么这类主张必须脱离"猜中率显著性"

"给定预算，最大化至少命中 m 位的概率"是**组合设计问题**：在无信息条件下每位独立
均匀，命中概率只由"该位给几个号"决定，可以**精确枚举**（``6^5 = 7776`` 种分配），
根本不需要统计检验。用 ΔNLL 门去量它，答案永远是"没有预测增益"——但它在运营上
确实创造了价值（同样的钱买到更高的中奖覆盖），只是价值不体现在"猜得更准"。

## 判据（精确性优先，统计性其次）

1. **精确验证**：主张里的每个概率/组合数必须与精确计算一致（容差 ``1e-9``）。
   这是硬约束：算错就是错，没有"显著"的余地。
2. **预算可行**：``used ≤ limit``。硬约束。
3. **期望效用**：配对（同期）效用差的单侧下界。
   * 落地轨：下界 > 0（在声明成本模型下确实更优）；
   * 探索轨：下界 ≥ −margin（不劣即可）。
4. **风险约束**：CVaR（α=5% 尾部条件期望）不破声明底线。
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from ..taxonomy import (
    ClaimSpec,
    Decision,
    Thresholds,
    Track,
    Verdict,
    make_decision,
)
from ..taxonomy import (
    ReasonCode as R,
)


def cvar(values: Sequence[float], alpha: float = 0.05) -> float | None:
    """经验 CVaR（最差 ``alpha`` 分位条件均值，越小越危险）。"""
    vals = sorted(float(x) for x in values)
    if not vals:
        return None
    k = max(int(math.ceil(float(alpha) * len(vals))), 1)
    return float(sum(vals[:k]) / k)


def paired_utility_stats(
    baseline: Sequence[float], candidate: Sequence[float]
) -> dict[str, Any]:
    """配对效用差的均值、se 与单侧 95% 下界（``-inf`` 表示样本不足）。"""
    b = [float(x) for x in baseline]
    c = [float(x) for x in candidate]
    if len(b) != len(c) or len(b) < 2:
        return {"n": min(len(b), len(c)), "mean": None, "se": None, "lower": None}
    diffs = [ci - bi for bi, ci in zip(b, c)]
    n = len(diffs)
    mean = sum(diffs) / n
    var = sum((d - mean) ** 2 for d in diffs) / (n - 1)
    se = math.sqrt(var / n)
    try:
        from scipy import stats  # type: ignore

        z = float(stats.t.ppf(0.95, n - 1))
    except ImportError:  # scipy 缺失 → 退回正态分位（更保守）
        z = 1.6448536269514722
    return {
        "n": n,
        "mean": round(mean, 10),
        "se": round(se, 10),
        "lower": round(mean - z * se, 10),
        "upper": round(mean + z * se, 10),
    }


def evaluate(claim: ClaimSpec, evidence: dict[str, Any], th: Thresholds) -> Decision:
    """裁决一条决策场景主张。"""
    track = Track(claim.track_value())
    checks: dict[str, Any] = {}
    stats: dict[str, Any] = {}
    reasons: list[str] = []

    # —— 1. 精确验证（硬约束）
    exact = evidence.get("exact") or []
    exact_ok = True
    if exact:
        for item in exact:
            tol = float(item.get("tol", th.theory_abs_tol))
            diff = abs(float(item.get("claimed")) - float(item.get("computed")))
            ok = diff <= tol
            stats.setdefault("exact", []).append(
                {"name": item.get("name"), "claimed": item.get("claimed"),
                 "computed": item.get("computed"), "abs_diff": diff, "ok": ok}
            )
            exact_ok = exact_ok and ok
        checks["exact_verification"] = exact_ok
        reasons.append(R.EXACT_VERIFICATION_OK if exact_ok else R.EXACT_VERIFICATION_FAILED)

    # —— 2. 预算可行性（硬约束）
    budget = evidence.get("budget")
    if isinstance(budget, dict):
        limit = float(budget.get("limit") or 0)
        used = float(budget.get("used") or 0)
        ok = bool(limit > 0 and used <= limit)
        checks["budget"] = ok
        stats["budget"] = {"limit": limit, "used": used}
        reasons.append(R.BUDGET_RESPECTED if ok else R.BUDGET_VIOLATED)

    # —— 3. 期望效用
    util = evidence.get("utility") or {}
    utility_ok = None
    n_util = int(util.get("n") or 0)
    if util.get("baseline") and util.get("candidate"):
        st = paired_utility_stats(util["baseline"], util["candidate"])
        stats["utility"] = st
        n_util = int(st.get("n") or 0)
        lower = st.get("lower")
        if lower is not None:
            if track is Track.LAND:
                utility_ok = bool(lower > float(th.decision_utility_margin))
                reasons.append(R.UTILITY_POSITIVE if utility_ok else R.UTILITY_NEGATIVE)
            else:
                utility_ok = bool(lower >= -abs(float(th.decision_utility_margin)))
                reasons.append(
                    R.UTILITY_POSITIVE if (st.get("mean") or 0) > 0 else R.UTILITY_NON_INFERIOR
                )
            checks["utility"] = utility_ok
    elif util.get("mean") is not None and util.get("se") is not None:
        mean = float(util["mean"])
        se = float(util["se"])
        try:
            from scipy import stats as _s  # type: ignore

            z = float(_s.t.ppf(0.95, max(int(util.get("n", 2)) - 1, 1)))
        except ImportError:  # scipy 缺失 → 退回正态分位（更保守）
            z = 1.6448536269514722
        lower = mean - z * se
        stats["utility"] = {"mean": mean, "se": se, "lower": round(lower, 10),
                            "n": int(util.get("n") or 0)}
        n_util = int(util.get("n") or 0)
        utility_ok = bool(lower > 0) if track is Track.LAND else bool(lower >= -abs(
            float(th.decision_utility_margin)))
        checks["utility"] = utility_ok
        reasons.append(R.UTILITY_POSITIVE if utility_ok else R.UTILITY_NEGATIVE)

    # —— 4. 风险约束（CVaR）
    risk = evidence.get("risk")
    if isinstance(risk, dict) and risk.get("values"):
        cv = cvar(risk["values"], float(risk.get("alpha", th.decision_cvar_alpha)))
        floor = float(risk.get("floor", -math.inf))
        ok = bool(cv is not None and cv >= floor)
        checks["cvar"] = ok
        stats["cvar"] = {"value": round(cv, 10) if cv is not None else None, "floor": floor}
        if not ok:
            reasons.append(R.CVAR_BREACH)

    # —— 判定
    if checks.get("exact_verification") is False:
        return make_decision(
            claim, Verdict.FAIL, reasons, checks=checks, stats=stats,
            next_action="精确计算不一致：修实现或改主张，不接受近似含糊",
        )
    if checks.get("budget") is False:
        return make_decision(
            claim, Verdict.FAIL, reasons, checks=checks, stats=stats,
            next_action="超预算：该分配不可执行",
        )
    if checks.get("cvar") is False:
        return make_decision(
            claim, Verdict.FAIL, reasons, checks=checks, stats=stats,
            next_action="尾部风险破界：降低注数或改分配",
        )
    if checks.get("utility") is False and (stats.get("utility") or {}).get("lower") is not None \
            and (stats["utility"]["upper"] < 0):
        return make_decision(
            claim, Verdict.FAIL, reasons, checks=checks, stats=stats,
            next_action="效用显著为负：换回基线策略",
        )

    exact_required = bool(exact)
    if (not exact_required or checks.get("exact_verification") is True) \
            and checks.get("budget", True) is True and checks.get("utility") is True \
            and checks.get("cvar", True) is True:
        return make_decision(
            claim, Verdict.PASS,
            list(dict.fromkeys(reasons + [R.UTILITY_NON_INFERIOR])),
            checks=checks, stats=stats,
            next_action="决策主张成立：可按该分配上线（仍需回滚开关）",
        )

    needed = None
    if n_util and (stats.get("utility") or {}).get("se"):
        se = float(stats["utility"]["se"])
        sd = se * math.sqrt(n_util)
        target = abs(float(th.decision_utility_margin)) or 1e-6
        needed = int(math.ceil((1.645514 * sd / target) ** 2)) if sd > 0 else None
    return make_decision(
        claim, Verdict.INCONCLUSIVE,
        list(dict.fromkeys(reasons + [R.EVIDENCE_INSUFFICIENT])),
        checks=checks, stats=stats, required_n=needed,
        next_action=(
            "精确性/预算已成立，但效用证据不足：继续累积同期配对结果"
            if checks.get("utility") is None or checks.get("utility") is False else
            "补齐精确验证与预算约束后重评"
        ),
    )


__all__ = ["cvar", "evaluate", "paired_utility_stats"]
