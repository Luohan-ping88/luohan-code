"""理论主张（THEORY）：证明检查 + 可证伪预言 + 独立复现。

## 为什么理论主张需要自己的判据

"e 过程的误报率 ≤ α"、"重启混合的延迟是 O(log T)"、"定向轮转不制造伪结构"——
这些是**数学陈述**，不是统计假设。用 ΔNLL 门去量它们，等于用体温计测电压。

## 判据（三层，全部可机检）

1. **恒等式/不等式检查**：主张里写出的每条可数值验证的关系（鞅性质 ``E[M]=1``、
   先验归一 ``Σπ_s = 1``、递推等价于定义式、界 ``P ≤ α``）必须与计算值一致。
   * 数值恒等式：绝对误差 ≤ ``1e-9``；
   * 蒙特卡洛验证的界：实测值须满足声明的不等式（如误报率 ≤ α + 3σ_MC）。
2. **可证伪预言**：主张必须附带至少一条**事前登记**的预言（度量 + 方向 + 阈值），
   并给出检验结果。预言被否证且功效足够 ⇒ ``FAIL``；功效不足 ⇒ ``INCONCLUSIVE``。
3. **独立复现**：另一份实现/脚本在声明容差内复现关键数字（相对误差 ≤ ``1e-6``）。

``payload`` 中登记 ``pre_registered=True`` 才承认该预言是"事前"的；没有登记标记的
预言只作为"事后观察"，不计入通过条件（防 p-hacking）。
"""

from __future__ import annotations

from typing import Any

from .. import evalue as ev
from .. import power as pw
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


def _check_identities(items: list[dict], tol: float, stats: dict) -> bool | None:
    if not items:
        return None
    ok_all = True
    rows = []
    for it in items:
        claimed = float(it.get("claimed"))
        computed = float(it.get("computed"))
        rel = it.get("rel_tol")
        abs_diff = abs(claimed - computed)
        if rel is not None:
            denom = max(abs(claimed), abs(computed), 1e-12)
            ok = (abs_diff / denom) <= float(rel)
            rows.append({"name": it.get("name"), "rel_diff": abs_diff / denom, "ok": ok})
        else:
            ok = abs_diff <= float(it.get("tol", tol))
            rows.append({"name": it.get("name"), "abs_diff": abs_diff, "ok": ok})
        ok_all = ok_all and ok
    stats["identities"] = rows
    return ok_all


def evaluate(claim: ClaimSpec, evidence: dict[str, Any], th: Thresholds) -> Decision:
    """裁决一条理论主张。"""
    track = Track(claim.track_value())
    alpha = th.for_track(track)
    checks: dict[str, Any] = {}
    stats: dict[str, Any] = {"alpha": alpha}
    reasons: list[str] = []

    ident = _check_identities(evidence.get("identities") or [], th.theory_abs_tol, stats)
    checks["identities"] = ident
    if ident is True:
        reasons.append(R.IDENTITY_VERIFIED)
    elif ident is False:
        reasons.append(R.IDENTITY_VIOLATED)

    # 独立复现
    rep_items = evidence.get("independent_replication") or []
    rep_ok = None
    if rep_items:
        rep_ok = True
        rows = []
        for it in rep_items:
            reported = float(it.get("reported"))
            reproduced = float(it.get("reproduced"))
            rel_tol = float(it.get("rel_tol", th.theory_rel_tol))
            denom = max(abs(reported), 1e-12)
            diff = abs(reported - reproduced) / denom
            ok = diff <= rel_tol
            rows.append({"name": it.get("name"), "rel_diff": diff, "ok": ok})
            rep_ok = rep_ok and ok
        stats["independent_replication"] = rows
        checks["independent_replication"] = rep_ok
        reasons.append(R.INDEPENDENT_REPLICATION_OK if rep_ok
                       else R.INDEPENDENT_REPLICATION_FAILED)

    # 可证伪预言
    preds = evidence.get("predictions") or []
    confirmed = 0
    refuted_powered = 0
    underpowered = 0
    pred_rows = []
    for p in preds:
        pre = bool(p.get("pre_registered"))
        n = int(p.get("n") or 0)
        ds = p.get("delta_sum")
        mme = float(p.get("mme", claim.mme if claim.mme is not None else th.mme_prediction))
        sigma = float(p.get("sigma") or th.sigma_delta_nll)
        row: dict[str, Any] = {"name": p.get("name"), "pre_registered": pre, "n": n}
        if ds is not None and n > 0:
            log_e = -float(ds)
            crossed = bool(log_e >= ev.log_ville_threshold(alpha) and float(ds) < 0)
            n_req = pw.n_required_eprocess(mme, sigma, alpha, th.target_power)
            row.update(
                {
                    "log_e": round(log_e, 6),
                    "crossed": crossed,
                    "n_required": n_req,
                    "adequately_powered": bool(n >= n_req),
                }
            )
            if crossed:
                row["status"] = "confirmed"
                if pre:
                    confirmed += 1
            elif n >= n_req:
                row["status"] = "refuted"
                refuted_powered += 1
            else:
                row["status"] = "underpowered"
                underpowered += 1
        else:
            row["status"] = "no_data"
            underpowered += 1
        pred_rows.append(row)
    if pred_rows:
        stats["predictions"] = pred_rows
        checks["prediction_confirmed"] = confirmed > 0
        checks["prediction_refuted_with_power"] = refuted_powered > 0

    # 蒙特卡洛验证的界（如"误报率 ≤ α"、"延迟 ≤ 上界"）
    mc_items = evidence.get("mc_bounds") or []
    mc_ok = None
    if mc_items:
        mc_ok = True
        rows = []
        for it in mc_items:
            observed = float(it.get("observed"))
            bound = float(it.get("bound"))
            direction = str(it.get("direction", "<="))
            se = float(it.get("se") or 0.0)
            margin = 3.0 * se
            if direction == "<=":
                ok = observed + margin <= bound
                violated = observed - margin > bound
            else:
                ok = observed - margin >= bound
                violated = observed + margin < bound
            status = "ok" if ok else ("violated" if violated else "inconclusive")
            rows.append({"name": it.get("name"), "observed": observed, "bound": bound,
                         "mc_margin": round(margin, 6), "status": status})
            mc_ok = mc_ok and ok
        stats["mc_bounds"] = rows
        checks["mc_bounds"] = mc_ok
        checks["mc_bounds_inconclusive"] = any(r["status"] == "inconclusive" for r in rows)
        if any(r["status"] == "violated" for r in rows):
            checks["mc_bounds_violated"] = True
        reasons.append(R.IDENTITY_VERIFIED if mc_ok else R.IDENTITY_VIOLATED)

    # —— 判定
    if ident is False or checks.get("mc_bounds_violated"):
        return make_decision(
            claim, Verdict.FAIL, reasons, checks=checks, stats=stats,
            next_action="声明的恒等式/界被数值反例推翻：修正理论或修正实现",
        )
    if rep_ok is False:
        return make_decision(
            claim, Verdict.FAIL, reasons, checks=checks, stats=stats,
            next_action="独立复现失败：先查产物版本/种子/精度，再谈理论成立",
        )
    if refuted_powered > 0:
        return make_decision(
            claim, Verdict.FAIL, reasons + [R.PREDICTION_REFUTED],
            checks=checks, stats=stats,
            next_action="事前登记的可证伪预言在足功效下被否证：理论作废（保留负结果）",
        )

    need_prediction = bool((claim.payload or {}).get("require_prediction", True))
    positive = (ident is not None) or (mc_ok is not None) or (rep_ok is not None) or confirmed > 0
    prediction_ok = bool(confirmed > 0 or not need_prediction)
    if (ident is not False) and (rep_ok is not False) and checks.get("mc_bounds") is not False \
            and prediction_ok and positive:
        return make_decision(
            claim, Verdict.PASS,
            list(dict.fromkeys(reasons + ([R.PREDICTION_CONFIRMED] if confirmed else []))),
            checks=checks, stats=stats,
            next_action="理论主张成立：可合并（探索轨）；影响生产判定时需先落地为专题实验",
        )

    reason_list = [R.EVIDENCE_INSUFFICIENT]
    if ident is None:
        reason_list.append(R.EVIDENCE_INSUFFICIENT)
    if underpowered or checks.get("mc_bounds_inconclusive"):
        reason_list.append(R.UNDERPOWERED)
    if not preds:
        reason_list.append(R.NO_DECLARED_EFFECT)
    if checks.get("mc_bounds") is None and mc_items:
        reason_list.append(R.UNDERPOWERED)
    n_req = None
    if pred_rows:
        n_req = max(int(r.get("n_required") or 0) for r in pred_rows) or None
    return make_decision(
        claim, Verdict.INCONCLUSIVE,
        list(dict.fromkeys(reason_list)), checks=checks, stats=stats,
        required_n=n_req,
        next_action=(
            "补齐事前登记的可证伪预言并跑到足样本；或补独立复现"
            if (ident is not False and rep_ok is not False) else
            "补恒等式检查与可复现产物"
        ),
        note="理论主张不因缺少统计显著性被否定；但也不能只靠断言成立",
    )


__all__ = ["evaluate"]
