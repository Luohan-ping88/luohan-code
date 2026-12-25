"""预测边际主张（PREDICTION）：唯一允许用「ΔNLL 显著为负」裁决的主张类型。

## 判据（按轨道分开，全部任意时有效）

记 ``Δ_t = NLL(模型) − NLL(均匀)``，``S_n = Σ_t Δ_t``，``X_t = −Δ_t``。

| 判据 | 统计量 | 通过条件 |
|---|---|---|
| 主证据 | 模型 e 值 ``exp(−S_n) = ∏ 10·q_t(y_t)`` | ``log ≥ log(1/α_track)`` |
| 伤害（硬失败） | 反向 e 值 ``exp(+S_n)`` | 未跨过 ``log(1/α_harm)`` 才可继续 |
| 达到 MME（落地 PASS） | 检验 ``H0: E[Δ] ≥ −MME`` 的 e 值 | **跨过**门槛 ⇒ 有证据效应强于 MME |
| 弱于 MME（落地 FAIL） | 检验 ``H0: E[Δ] ≤ −MME`` 的 e 值 | **跨过**门槛 ⇒ 有证据效应弱于 MME |
| 非劣（探索） | 检验 ``H0: E[Δ] ≥ +ni_margin`` 的 e 值 | 跨过门槛 ⇒ 未比基线差出容差 |
| 窗口一致（落地） | 各窗口 ``S^{(w)} < 0`` | 全部为负 |

## 与旧口径的三处实质差异

1. **不再用固定样本 t 检验**。日循环每期都看，固定样本口径的误报率会膨胀；e 过程
   的 Ville 界对"随时看"成立，不需要事先定 n，也不需要校正查看次数。
2. **把"没显著"拆成三件事**：证据还不够（``INCONCLUSIVE`` + 所需样本量）、证据显示
   效应达不到 MME（``FAIL_SIGNAL_ABSENT``，带 α 控制）、证据显示比基线更差
   （``FAIL_SIGNIFICANT_HARM``）。旧口径把前两者都写成 ``HOLD``。
3. **不可判定性显式化**：若达到 80% 功效所需样本量超过可达预算
   （``FEASIBLE_SAMPLES``），判 ``INCONCLUSIVE`` 并置
   ``UNRESOLVABLE_AT_FEASIBLE_N``——**停止在没有希望的假设上反复花算力**，
   而不是每期重跑同一个欠功效检验。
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

#: 可达样本上限：仓库现有全部历史 7794 期 × 5 位 ≈ 38,970 个位置-期。
#: 超过它的功效需求视为"在可达数据规模内不可判定"，不再鼓励重复试验。
FEASIBLE_SAMPLES = 39_000


def _sigma_of(evidence: dict, th: Thresholds) -> float:
    """优先用证据自带 σ，其次用一阶/二阶矩，最后回落到校准常数。"""
    for key in ("sigma", "sigma_delta_nll"):
        val = evidence.get(key)
        try:
            if val is not None and float(val) > 0:
                return float(val)
        except (TypeError, ValueError):
            pass
    if evidence.get("delta_sq_sum") is not None and evidence.get("n"):
        s = pw.sigma_from_moments(int(evidence["n"]), float(evidence.get("delta_sum", 0.0)),
                                  float(evidence["delta_sq_sum"]))
        if s:
            return s
    if evidence.get("deltas"):
        s = pw.sigma_from_deltas(evidence["deltas"])
        if s:
            return s
    return float(th.sigma_delta_nll)


def evaluate(claim: ClaimSpec, evidence: dict[str, Any], th: Thresholds) -> Decision:
    """裁决一条预测边际主张。``evidence`` 必填 ``n`` 与 ``delta_sum``。"""
    track = Track(claim.track_value())
    alpha = th.for_track(track)
    n = int(evidence.get("n") or 0)
    delta_sum = float(evidence.get("delta_sum") or 0.0)
    stats: dict[str, Any] = {"n": n, "delta_sum": round(delta_sum, 8), "alpha": alpha}

    if n <= 0:
        return make_decision(
            claim, Verdict.INCONCLUSIVE,
            [R.EVIDENCE_INSUFFICIENT, R.UNDERPOWERED],
            stats=stats, next_action="积累逐样本 ΔNLL 后重评",
            note="没有可用样本：不裁决（不等于否）",
        )

    mme = float(claim.mme if claim.mme is not None else th.mme_prediction)
    sigma = _sigma_of(evidence, th)
    mean = delta_sum / n
    log_e_main = ev.log_evalue_from_delta_sum(delta_sum)
    log_e_harm = ev.log_harm_evalue(delta_sum)
    log_e_land = ev.log_ville_threshold(th.alpha_land)
    log_e_track = ev.log_ville_threshold(alpha)
    # 落地边界 θ* = −MME：一条主张要么被证明"效应强于 MME"（PASS），要么被证明
    # "弱于 MME"（FAIL），中间是 INCONCLUSIVE。两个方向都用同一 ε 门槛，互为镜像。
    log_e_at_least_mme = ev.log_evalue_mu_at_least(-mme, delta_sum, n, sigma)
    log_e_below_mme = ev.log_evalue_mu_at_most(-mme, delta_sum, n, sigma)
    log_e_ni = ev.log_evalue_mu_at_least(th.ni_margin, delta_sum, n, sigma)
    log_e_harm_thr = ev.log_ville_threshold(th.alpha_harm)

    if evidence.get("deltas"):
        clipped, _ = ev.clipped_sum(evidence["deltas"], th.clip_c)
        stats["log_e_betting"] = round(ev.log_evalue_betting_mixture(
            clipped, n, th.clip_c, th.bet_grid), 6)

    required_n = pw.n_required_eprocess(mme, sigma, alpha, th.target_power)
    required_n_decision = int(math.ceil(
        th.design_factor * ev.n_required_subgaussian(mme, sigma, th.alpha_land, th.target_power)
    ))
    power_now = pw.power_eprocess(n, mme, sigma, alpha)
    stats.update(
        {
            "delta_nll_mean": round(mean, 8),
            "sigma": round(sigma, 6),
            "mme": mme,
            "log_e_main": round(log_e_main, 6),
            "log_e_threshold": round(log_e_track, 6),
            "log_e_harm": round(log_e_harm, 6),
            "log_e_at_least_mme": round(log_e_at_least_mme, 6),
            "log_e_below_mme": round(log_e_below_mme, 6),
            "log_e_non_inferior": round(log_e_ni, 6),
            "mde_fixed_at_n": round(pw.mde_fixed(n, sigma), 6),
            "n_required_pass": required_n,
            "n_required_decision": required_n_decision,
            "required_periods": int(math.ceil(required_n / 5.0)),
            "feasible": bool(required_n <= FEASIBLE_SAMPLES),
            "decision_feasible": bool(required_n_decision <= FEASIBLE_SAMPLES),
            "power_at_current_n": round(float(power_now), 4),
        }
    )

    windows = evidence.get("windows") or []
    win_ok = bool(windows) and all(float(w.get("delta_sum", 0.0)) < 0.0 for w in windows)
    checks = {
        "evidence_crossed": bool(log_e_main >= log_e_track),
        "harm_significant": bool(log_e_harm >= log_e_harm_thr),
        "proven_effect_at_least_mme": bool(log_e_at_least_mme >= log_e_land),
        "proven_effect_below_mme": bool(log_e_below_mme >= log_e_land),
        "non_inferior": bool(log_e_ni >= log_e_track),
        "windows_consistent": win_ok,
        "reproducible": bool(claim.reproducible),
    }

    # 1) 伤害是硬失败：比均匀更差的证据一旦成立，任何轨道都不放行
    if checks["harm_significant"]:
        return make_decision(
            claim, Verdict.FAIL,
            [R.SIGNIFICANT_HARM, R.INFERIOR],
            checks=checks, stats=stats, power=power_now,
            next_action="收回影响力并回到均匀/确定性轮转；先查实现缺陷再谈创新",
        )

    if track is Track.LAND:
        window_req = max(int(th.min_windows_land), 1)
        has_windows = len(windows) >= window_req
        if (checks["evidence_crossed"] and checks["proven_effect_at_least_mme"]
                and (checks["windows_consistent"] or not has_windows)):
            return make_decision(
                claim, Verdict.PASS,
                [R.EVIDENCE_SUFFICIENT, R.EVIDENCE_ANYTIME_VALID]
                + ([R.OOS_REPLICATED] if win_ok else []),
                checks=checks, stats=stats, power=power_now,
                next_action="可进入落地评审（仍需回归与回滚演练）",
            )
        if checks["proven_effect_below_mme"]:
            return make_decision(
                claim, Verdict.FAIL,
                [R.SIGNAL_ABSENT],
                checks=checks, stats=stats, power=power_now,
                next_action="证据显示效应弱于声明 MME：不做生产投放；若要救活须换机制/换信息源",
                note=f"已达 α={th.alpha_land} 证据显示效应弱于 MME={mme}",
            )
    else:  # 探索轨：只要正证据 + 非劣即可；不因"没信号"判 FAIL
        if checks["evidence_crossed"] and mean < 0.0:
            return make_decision(
                claim, Verdict.PASS,
                [R.EVIDENCE_SUFFICIENT, R.EVIDENCE_ANYTIME_VALID],
                checks=checks, stats=stats, power=power_now,
                next_action="允许以开关默认关闭的形式合并（探索轨）；准备落地轨复验",
            )

    reasons = [R.EVIDENCE_INSUFFICIENT, R.UNDERPOWERED]
    if not stats["decision_feasible"]:
        reasons.append(R.UNRESOLVABLE_AT_FEASIBLE_N)
    return make_decision(
        claim, Verdict.INCONCLUSIVE, reasons, checks=checks, stats=stats,
        required_n=required_n if stats["feasible"] else None, power=power_now,
        next_action=(
            f"再积累 ~{max(required_n - n, 0)} 个位置-期（约 "
            f"{math.ceil(max(required_n - n, 0) / 5.0)} 期）后复评正证据；"
            f"要判定是否达到 MME={mme} 另需 {stats['n_required_decision']} 个位置-期"
            if stats["feasible"] else
            "该效应在可达数据规模内不可判定：改为降低方差/换更强设计，停止重复同一检验"
        ),
        note=(
            "未达功效 ⇒ INCONCLUSIVE（不得读作否）；"
            f"MME={mme}，当前 MDE={stats['mde_fixed_at_n']}"
        ),
    )


__all__ = ["FEASIBLE_SAMPLES", "evaluate"]
