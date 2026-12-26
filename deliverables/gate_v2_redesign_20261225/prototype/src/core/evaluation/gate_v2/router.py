"""门控 v2 路由：按主张类型分派判据，并按轨道给出是否可合并。

## 两条轨道（这是"探索不再被落地门卡死"的机制）

| | 探索轨 EXPLORE | 落地轨 LAND |
|---|---|---|
| 目标 | 允许失败、允许重构 | 影响生产默认行为 |
| 合并条件 | 可复现 + 非劣 + 可回滚（``FAIL`` 除外） | ``PASS`` + 可复现 + 回归通过 + 回滚演练 |
| 显著性 | ``α=0.10`` | ``α=0.01`` |
| 未达功效 | ``INCONCLUSIVE``（可合并，带标记） | ``INCONCLUSIVE``（不可合并） |

关键点：``INCONCLUSIVE`` 在探索轨**不阻塞合并**——这正是任务要求的「不得用未达功效
的检验否定创新」。它只保证三件事：新分支可复现、不比在任者更差、能一键回滚。
落地轨则由 ``PASS`` + 回归 + 回滚三重条件把关，噪声依然进不了生产。
"""

from __future__ import annotations

from typing import Any

from .claims import decision as decision_claim
from .claims import engineering as engineering_claim
from .claims import prediction as prediction_claim
from .claims import structural as structural_claim
from .claims import theory as theory_claim
from .taxonomy import (
    ClaimSpec,
    ClaimType,
    Decision,
    Thresholds,
    Track,
    Verdict,
)
from .taxonomy import (
    ReasonCode as R,
)

_EVALUATORS = {
    ClaimType.PREDICTION.value: prediction_claim.evaluate,
    ClaimType.STRUCTURAL.value: structural_claim.evaluate,
    ClaimType.ENGINEERING.value: engineering_claim.evaluate,
    ClaimType.DECISION.value: decision_claim.evaluate,
    ClaimType.THEORY.value: theory_claim.evaluate,
}


def evaluate(
    claim: ClaimSpec,
    evidence: dict[str, Any],
    thresholds: Thresholds | None = None,
) -> Decision:
    """按主张类型分派判定。未知类型 → ``INCONCLUSIVE``（不猜、也不否）。"""
    th = thresholds or Thresholds()
    fn = _EVALUATORS.get(claim.claim_type_value())
    if fn is None:
        from .taxonomy import make_decision

        return make_decision(
            claim, Verdict.INCONCLUSIVE, [R.EVIDENCE_INSUFFICIENT],
            note=f"未知主张类型 {claim.claim_type_value()!r}：先登记判据再裁决",
        )
    return fn(claim, evidence, th)


def merge_decision(
    claim: ClaimSpec,
    decision: Decision,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按轨道判断"能否合并"。返回 ``{allowed, track, blocked_by, actions}``。

    ``context`` 可含：``reproducible`` / ``non_inferior`` / ``rollback_ready`` /
    ``regression_passed``。缺省值取 ``claim`` 上登记的标志（缺省为 False，宁可拦住）。
    """
    ctx = context or {}
    track = Track(claim.track_value())
    reproducible = bool(ctx.get("reproducible", claim.reproducible))
    rollback_ready = bool(ctx.get("rollback_ready", claim.rollback_ready))
    non_inferior = bool(ctx.get("non_inferior", decision.checks.get("non_inferior", True)))
    regression_passed = bool(ctx.get("regression_passed", False))

    blocked: list[str] = []
    actions: list[str] = []

    if decision.failed:
        blocked.append(decision.verdict)
        actions.append("按判定理由修实现或改主张；FAIL 不得合并")

    if track is Track.EXPLORE:
        if not reproducible:
            blocked.append(R.NOT_REPRODUCIBLE)
            actions.append("补齐脚本/种子/产物摘要，使他人可复现")
        if not non_inferior:
            blocked.append(R.INFERIOR)
            actions.append("先回到非劣（ΔNLL 不超过非劣边界）再合并")
        if not rollback_ready:
            blocked.append(R.ROLLBACK_MISSING)
            actions.append("提供默认关闭开关与回滚步骤")
        allowed = not blocked
        return {
            "allowed": allowed,
            "track": track.value,
            "verdict": decision.verdict,
            "blocked_by": blocked,
            "actions": actions,
            "note": (
                "探索轨：可复现 + 非劣 + 可回滚即可合并；INCONCLUSIVE 不阻塞（但须标记为未决）"
                if allowed else "探索轨合并条件未满足"
            ),
        }

    # LAND
    if not decision.passed:
        blocked.append(decision.verdict)
        actions.append("落地轨要求 PASS；INCONCLUSIVE 一律等待证据")
    if not reproducible:
        blocked.append(R.NOT_REPRODUCIBLE)
        actions.append("落地前必须可复现")
    if not rollback_ready:
        blocked.append(R.ROLLBACK_MISSING)
        actions.append("落地前必须有回滚演练记录")
    if not regression_passed:
        blocked.append("regression_pending")
        actions.append("跑完回归套件（含 O-8 生产写入隔离）")
    return {
        "allowed": not blocked,
        "track": track.value,
        "verdict": decision.verdict,
        "blocked_by": blocked,
        "actions": actions,
        "note": "落地轨：PASS + 可复现 + 回归 + 回滚，四者同时满足才允许改默认行为",
    }


__all__ = ["evaluate", "merge_decision"]
