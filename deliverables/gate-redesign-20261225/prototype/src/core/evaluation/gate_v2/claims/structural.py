"""结构与机制主张（STRUCTURAL）：某机制导致某现象。

## 为什么不能用 ΔNLL 显著性裁决

"换球之后某位数字偏热"、"某种日历结构造成转移依赖"这类主张，其核心是**因果/机制
陈述**，不是"我的分布更准"。对它做 ΔNLL 检验只会问"能不能预测得更准"，而机制可能
只在特定子样本、特定方向成立（例如只在换球后 200 期内），全样本平均效应接近 0。
用一把全样本 ΔNLL 尺子去量，必然把真实机制与噪声一起判掉。

## 判据（四条，缺一不可；每条都可单独证伪）

1. **样本外复现**：主张必须在**未参与发现**的数据段上独立复现（方向一致且证据跨过
   门槛）。发现段与复现段必须分离，这是防"事后挑选"的最低要求。
2. **特异性 / 不变性**：把机制标签打乱（置换零分布）后，同一统计量不应检出。
   若打乱标签也能检出 ⇒ 该统计量对"机制"不敏感，主张的特异性被证伪。
3. **消融必要性**：去掉机制（消融）后效应应当消失。若去掉机制效应仍在，说明真正
   起作用的不是所声称的机制（可能是混杂、泄漏或管线假象）。
4. **剂量-反应（可选，若主张声明单调）**：机制强度递增时效应应单调递增。

判定与旧口径的差异：**没有一条依赖"全样本 ΔNLL 显著"**；每一条都是可独立复现的
实验设计结论。任何一条因样本不足而无法判定 → ``INCONCLUSIVE``，并给出所需样本量。
"""

from __future__ import annotations

import math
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


def _kendall_tau(xs: list[float], ys: list[float]) -> float:
    """Kendall τ-a（不需要 scipy；n 小，O(n²) 足够）。"""
    n = len(xs)
    if n < 2 or len(ys) != n:
        return 0.0
    conc = disc = 0
    for i in range(n):
        for j in range(i + 1, n):
            s = (xs[i] - xs[j]) * (ys[i] - ys[j])
            if s > 0:
                conc += 1
            elif s < 0:
                disc += 1
    total = n * (n - 1) / 2.0
    return float((conc - disc) / total) if total else 0.0


def _seg(seg: Any) -> tuple[int, float] | None:
    if not isinstance(seg, dict):
        return None
    try:
        n = int(seg.get("n") or 0)
        s = float(seg.get("delta_sum"))
    except (TypeError, ValueError):
        return None
    if n <= 0 or not math.isfinite(s):
        return None
    return n, s


def evaluate(claim: ClaimSpec, evidence: dict[str, Any], th: Thresholds) -> Decision:
    """裁决一条结构与机制主张（四条判据 + 三态）。"""
    track = Track(claim.track_value())
    alpha = th.for_track(track)
    log_thr = ev.log_ville_threshold(alpha)
    stats: dict[str, Any] = {"alpha": alpha}
    checks: dict[str, Any] = {}
    reasons: list[str] = []

    if evidence.get("evidence_artifact") is False or (
        "evidence_artifact" not in evidence and evidence.get("artifact_required") is True
    ):
        return make_decision(
            claim, Verdict.INCONCLUSIVE,
            [R.EVIDENCE_ARTIFACT_MISSING, R.EVIDENCE_INSUFFICIENT],
            stats=stats, next_action="补齐可复现的实验产物（脚本/种子/输出）后重评",
            note="没有可复现的实验产物时，任何「结论」都不构成证据，但也不能据此判失败",
        )

    declared = float(claim.declared_effect if claim.declared_effect is not None
                     else th.mme_prediction)
    sigma = float(evidence.get("sigma") or th.sigma_delta_nll)

    # —— 1. 样本外复现
    rep = _seg(evidence.get("replication"))
    disc = _seg(evidence.get("discovery"))
    replicated = False
    if rep is None:
        reasons.append(R.EVIDENCE_INSUFFICIENT)
        checks["replication"] = None
    else:
        n_rep, s_rep = rep
        log_e = -s_rep
        replicated = bool(log_e >= log_thr and s_rep < 0)
        checks["replication"] = replicated
        stats.update(
            {
                "replication_n": n_rep,
                "replication_delta_nll": round(s_rep / n_rep, 8),
                "replication_log_e": round(log_e, 6),
                "replication_threshold": round(log_thr, 6),
            }
        )
        if disc is not None:
            n_d, s_d = disc
            stats["discovery_delta_nll"] = round(s_d / n_d, 8)
            stats["discovery_replication_sign_match"] = bool(s_d < 0 and s_rep < 0)
            checks["sign_match"] = bool(s_d < 0 and s_rep < 0)
        if not replicated:
            n_req = pw.n_required_eprocess(declared, sigma, alpha, th.target_power)
            stats["n_required_replication"] = n_req
            checks["adequately_designed"] = bool(n_rep >= n_req)
            reasons.append(R.UNDERPOWERED if n_rep < n_req else R.OOS_NOT_REPLICATED)

    # —— 2. 特异性（置换零分布）
    spec = evidence.get("specificity")
    spec_ok = None
    if isinstance(spec, dict):
        null_max = spec.get("null_log_e_max")
        if null_max is None and spec.get("permuted_delta_sums"):
            null_max = max(-float(s) for s in spec["permuted_delta_sums"])
        if null_max is not None:
            spec_ok = bool(float(null_max) < ev.log_ville_threshold(th.alpha_specificity))
            checks["specificity"] = spec_ok
            stats["specificity_null_log_e_max"] = round(float(null_max), 6)
            stats["n_nulls"] = spec.get("n_nulls")
            if not spec_ok:
                reasons.append(R.SPECIFICITY_BROKEN)
    if spec_ok is None:
        checks["specificity"] = None

    # —— 3. 消融必要性
    abl = evidence.get("ablation")
    necessity_ok = None
    if isinstance(abl, dict):
        w = _seg(abl.get("with"))
        w_o = _seg(abl.get("without"))
        min_gap = float(abl.get("min_gap", max(declared * 0.5, 1e-6)))
        if w is not None and w_o is not None:
            eff_w = -w[1] / w[0]
            eff_wo = -w_o[1] / w_o[0]
            gap = eff_w - eff_wo
            necessity_ok = bool(gap >= min_gap)
            checks["necessity"] = necessity_ok
            stats.update(
                {
                    "effect_with_mechanism": round(eff_w, 8),
                    "effect_without_mechanism": round(eff_wo, 8),
                    "ablation_gap": round(gap, 8),
                    "ablation_min_gap": min_gap,
                }
            )
            if not necessity_ok:
                n_req = pw.n_required_eprocess(max(min_gap, declared), sigma, alpha,
                                               th.target_power)
                checks["ablation_adequately_powered"] = bool(
                    min(w[0], w_o[0]) >= n_req / 2
                )
                reasons.append(
                    R.NECESSITY_BROKEN if checks["ablation_adequately_powered"]
                    else R.UNDERPOWERED
                )
    if necessity_ok is None:
        checks["necessity"] = None

    # —— 4. 剂量-反应（仅当主张声明要求）
    dose = evidence.get("dose_response")
    dose_ok = None
    dose_required = bool((claim.payload or {}).get("require_dose_response", False))
    if isinstance(dose, dict):
        levels = [float(x) for x in (dose.get("levels") or [])]
        effects = [float(x) for x in (dose.get("effects") or [])]
        min_tau = float(dose.get("min_kendall", 0.7))
        if len(levels) >= 3 and len(levels) == len(effects):
            tau = _kendall_tau(levels, effects)
            dose_ok = bool(tau >= min_tau)
            checks["dose_response"] = dose_ok
            stats.update({"dose_kendall_tau": round(tau, 4), "dose_min_tau": min_tau})
            if not dose_ok and dose_required:
                reasons.append(R.DOSE_RESPONSE_FLAT)
    if dose_ok is None:
        checks["dose_response"] = None

    checks["reproducible"] = bool(claim.reproducible)
    stats["track"] = track.value

    # —— 判定
    hard_fail = checks.get("specificity") is False or checks.get("necessity") is False
    if hard_fail or (dose_required and checks.get("dose_response") is False):
        return make_decision(
            claim, Verdict.FAIL, reasons or [R.EVIDENCE_INSUFFICIENT],
            checks=checks, stats=stats, power=None,
            next_action=(
                "特异性被证伪：换统计量或重新定义机制标签"
                if checks.get("specificity") is False else
                "机制非必要：检查混杂/泄漏，或把主张改写为「相关」而非「机制」"
                if checks.get("necessity") is False else
                "剂量-反应不单调：主张的机制强度定义可疑"
            ),
        )
    replication_failed_with_power = (
        checks.get("replication") is False and checks.get("adequately_designed") is True
    )
    if replication_failed_with_power:
        return make_decision(
            claim, Verdict.FAIL, reasons, checks=checks, stats=stats,
            next_action="设计已足功效仍未复现：主张不成立（可保留为历史负结果）",
        )
    if replicated and spec_ok is True and necessity_ok is True and (
        not dose_required or dose_ok is True
    ):
        return make_decision(
            claim, Verdict.PASS,
            [R.OOS_REPLICATED, R.SPECIFICITY_OK, R.NECESSITY_OK]
            + ([R.DOSE_RESPONSE_MONOTONE] if dose_ok else []),
            checks=checks, stats=stats,
            next_action="机制主张成立：可进入探索轨合并，落地需独立复现轮次",
        )

    pending = [k for k, v in checks.items() if v is None]
    n_req = pw.n_required_eprocess(declared, sigma, alpha, th.target_power)
    return make_decision(
        claim, Verdict.INCONCLUSIVE,
        list(dict.fromkeys(reasons + [R.EVIDENCE_INSUFFICIENT])),
        checks=checks, stats=stats,
        required_n=n_req,
        next_action=f"补齐判据 {pending}（复现段约需 {n_req} 个位置-期）后重评",
        note="四条判据未全部成立前不下否结论",
    )


__all__ = ["evaluate"]
