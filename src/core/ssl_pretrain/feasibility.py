"""等价性检验的样本量可行性判定（三值口径）。

## 为什么需要这个模块

2026-11-07 实测（`deliverables/engineering-assurance/pl5-short-term-tv-layer-report-2026-11-07.md`）：

- `±0.5pp` 严格档 TOST，单格 `p≈0.10`、`α=0.05`、`power=0.80` ⇒ 需 **22,258 期**；
- PL5 实际只有 **7,771 期** ⇒ 缺口 2.86 倍；
- `n=7771` 时单格 95% CI 半宽 **0.667pp > 0.5pp**。

⇒ **无论数据是什么样**，该档位都不可能通过。因此历史上所有「`±0.5pp` 未确立等价」的
结论，**在逻辑上不携带任何关于数据的信息**——它们只是样本量的函数。

这类「永远不可能通过」的闸门不是闸门，是一堵墙；其实际后果是被绕过或被忽略。
本模块把两值结论（通过 / 未通过）改为三值，把「数据不支持等价」与
「样本量不足以判定」彻底分开。

## 三值口径

| verdict | 含义 | 允许的表述 |
|---|---|---|
| `EQUIVALENT` | margin 可及，且 TOST 通过 | 「在 ±X pp 界内等价」 |
| `NOT_EQUIVALENT` | margin 可及，TOST 未通过 | 「拒绝等价，观测到偏移」 |
| `UNDECIDABLE_AT_THIS_N` | margin **不可及**（所需 n > 实际 n） | 「该样本量下**不可判定**」 |

⛔ 禁止把 `UNDECIDABLE_AT_THIS_N` 写成「未确立等价」「未通过等价检验」——
那会被读成对数据作出了否定判断，而实际只反映样本量。

纯函数、无 I/O、无 logger、无第三方依赖（仅 stdlib math）。
"""

from __future__ import annotations

import math

__all__ = [
    "VERDICT_EQUIVALENT",
    "VERDICT_NOT_EQUIVALENT",
    "VERDICT_UNDECIDABLE",
    "ci_halfwidth_pp",
    "n_required",
    "feasibility",
    "classify",
    "explain",
]

VERDICT_EQUIVALENT = "EQUIVALENT"
VERDICT_NOT_EQUIVALENT = "NOT_EQUIVALENT"
VERDICT_UNDECIDABLE = "UNDECIDABLE_AT_THIS_N"

# 标准正态分位（避免引入 scipy）
_Z = {
    0.90: 1.2815515655446004,
    0.95: 1.6448536269514722,
    0.975: 1.9599639845400545,
    0.99: 2.3263478740408408,
    0.80: 0.8416212335729143,
}


def _z(p: float) -> float:
    """标准正态分位；未预置的点用 Acklam 有理逼近。"""
    key = round(float(p), 4)
    if key in _Z:
        return _Z[key]
    # Acklam 近似（相对误差 < 1.15e-9）
    a = (-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02,
         1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00)
    b = (-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02,
         6.680131188771972e01, -1.328068155288572e01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00,
         -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00,
         3.754408661907416e00)
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > phigh:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
        ((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def ci_halfwidth_pp(p: float = 0.10, n: int = 1, alpha: float = 0.05) -> float:
    """单格比例的 95% CI 半宽（百分点）。"""
    if n <= 0:
        return float("inf")
    return 100.0 * _z(1 - alpha / 2) * math.sqrt(max(p * (1 - p), 0.0) / n)


def n_required(margin_pp: float, p: float = 0.10, alpha: float = 0.05,
               power: float = 0.80) -> int:
    """TOST（单样本比例 vs 固定参照）所需样本量，单位：期/格。

    公式：``n = (z_{1-α} + z_{power})² · p(1-p) / δ²``，δ = margin/100。
    """
    if margin_pp <= 0:
        return 2 ** 62
    delta = margin_pp / 100.0
    return int(math.ceil((_z(1 - alpha) + _z(power)) ** 2 * p * (1 - p) / (delta * delta)))


def feasibility(margin_pp: float, n: int, p: float = 0.10, alpha: float = 0.05,
                power: float = 0.80) -> dict:
    """判定给定 margin 在该样本量下是否**可及**。

    ``feasible=False`` 意味着：即使真实差异为 0，该档位也无法通过检验
    （CI 半宽已超过 margin），因此任何「未通过」都不构成对数据的判断。
    """
    req = n_required(margin_pp, p, alpha, power)
    hw = ci_halfwidth_pp(p, n, alpha)
    return {
        "margin_pp": float(margin_pp),
        "n_available": int(n),
        "n_required": int(req),
        "ci_halfwidth_pp": round(hw, 4),
        "feasible": bool(n >= req),
        "shortfall_ratio": round(req / n, 4) if n > 0 else None,
        "p": float(p),
        "alpha": float(alpha),
        "power": float(power),
    }


def classify(margin_pp: float, n: int, tost_passed: bool, p: float = 0.10,
             alpha: float = 0.05, power: float = 0.80) -> dict:
    """三值判定。

    ⛔ 当 ``n`` 不足以支撑 ``margin_pp`` 时，无论 ``tost_passed`` 取值，
    一律返回 ``UNDECIDABLE_AT_THIS_N`` —— 因为该档位的两种结果都不携带数据信息。
    """
    feas = feasibility(margin_pp, n, p, alpha, power)
    if not feas["feasible"]:
        verdict = VERDICT_UNDECIDABLE
    elif tost_passed:
        verdict = VERDICT_EQUIVALENT
    else:
        verdict = VERDICT_NOT_EQUIVALENT
    feas["tost_passed_raw"] = bool(tost_passed)
    feas["verdict"] = verdict
    return feas


def explain(res: dict) -> str:
    """生成一句可直接写进报告的中文说明（避免各调用点各自表述）。"""
    v = res["verdict"]
    if v == VERDICT_EQUIVALENT:
        return f"在 ±{res['margin_pp']}pp 界内等价（n={res['n_available']}，CI 半宽 {res['ci_halfwidth_pp']}pp）"
    if v == VERDICT_NOT_EQUIVALENT:
        return f"拒绝 ±{res['margin_pp']}pp 等价（n={res['n_available']} 已足够判定，观测到超界偏移）"
    return (
        f"该样本量下不可判定：±{res['margin_pp']}pp 需 {res['n_required']} 期/格，"
        f"实际 {res['n_available']} 期（缺 {res['shortfall_ratio']} 倍），"
        f"CI 半宽 {res['ci_halfwidth_pp']}pp 已超界；"
        "⛔ 此结果的两种取值都不携带关于数据的信息"
    )
