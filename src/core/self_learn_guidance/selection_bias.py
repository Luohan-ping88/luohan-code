"""选择偏差（Type M / winner's curse）量化与门控双报。

来源：2026-09-29 噪声悖论定量分析
（``deliverables/engineering-assurance/analysis-noise-tolerance-paradox-2026-09-29.md``）。

核心事实
--------
从 M 个候选中挑历史最优，选中者的历史成绩期望虚高：

    虚高 ≈ se × E[max of M i.i.d. N(0,1)]

E[max of M] = 0.56(2) / 0.85(3) / 1.03(4) / 1.16(5) / **1.27(6)** / 1.54(10) / 1.87(20)。
PL5 训练窗 n=150 时 se≈3.27pp → M=6 理论虚高 **4.14pp**（实测 3.1–4.1pp）。

三条已被实测支撑的性质：
1. **虚高与信号强弱无关**： SNR 扫描（真增益/se 从 0 到 2.04）表观落差恒定
   3.15–4.07pp；真效应严格 ≡0 的纯噪声合成同样产生 3.9pp 落差。
2. **真效应 ≡0 时样本外与门控严格度无关**：纯噪声下保留 K=1..6 个模型，样本外
   恒 0.802–0.806；门控净效应 Δ 全部不显著（|Δ|≤0.9pp、sd 0.6pp）。
3. **门控收益方向存在相变**：真增益/se ≲1 → 有害（选对率≈随机）；
   ≳2 → 有益（选对率≥74%）。PL5 真增益≈0 → 门控 100% 落在有害区。

本模块**只做量化与报告，绝不改变任何裁决语义**（fail-safe：异常一律返回 None）。
"""

from __future__ import annotations

import math
from typing import Any

__all__ = [
    "E_MAX_NORMAL",
    "e_max_normal",
    "estimate_selection_bias",
    "dual_report",
    "gate_verdict_advice",
]

# E[max of M i.i.d. N(0,1)]，标准统计结果（实测 MC 值，见噪声悖论报告 theory_check）。
# ⚠️ 必须补齐到 20：早期版本对表外 M 直接用 sqrt(2 ln M) 渐近，该式在小 M 下
# **严重高估**（M=7 给 1.973 vs 真值 1.352，误差 +46%），会破坏单调性并放大偏差估计。
E_MAX_NORMAL: dict[int, float] = {
    1: 0.0000, 2: 0.5642, 3: 0.8463, 4: 1.0294, 5: 1.1630,
    6: 1.2672, 7: 1.3522, 8: 1.4236, 9: 1.4850, 10: 1.5388,
    11: 1.5864, 12: 1.6292, 13: 1.6680, 14: 1.7034, 15: 1.7359,
    16: 1.7659, 17: 1.7939, 18: 1.8200, 19: 1.8445, 20: 1.8675,
    30: 2.0428, 50: 2.2491, 100: 2.5076,
}


def e_max_normal(m: int) -> float:
    """M 个 i.i.d. 标准正态样本最大值的期望。

    表内（M ≤ 100 的常见档）直接查表；表外用带一阶修正的渐近式
    ``sqrt(2 ln M) - (ln ln M + ln 4π) / (2 sqrt(2 ln M))``
    （纯 ``sqrt(2 ln M)`` 在小 M 下高估可达 46%，不可用）。
    """
    try:
        m = int(m)
    except (TypeError, ValueError):
        return 0.0
    if m <= 1:
        return 0.0
    if m in E_MAX_NORMAL:
        return E_MAX_NORMAL[m]
    if m < 100:
        # 表内插值（表已覆盖 1..20 与 30/50/100 之外的空缺档）
        lo = max(k for k in E_MAX_NORMAL if k < m)
        hi = min(k for k in E_MAX_NORMAL if k > m)
        wl, wh = E_MAX_NORMAL[lo], E_MAX_NORMAL[hi]
        return wl + (wh - wl) * (m - lo) / (hi - lo)
    t = math.sqrt(2.0 * math.log(m))
    return t - (math.log(math.log(m)) + math.log(4.0 * math.pi)) / (2.0 * t)


def estimate_selection_bias(se: float | None, m: int) -> float | None:
    """估计表观增益中的选择偏差成分（与信号真实存在与否无关）。

    Args:
        se: 命中率（或所测指标）估计的标准误。
        m: 参与挑选的候选数（形态族数 / 模型数 / 旋钮档位数…）。

    Returns:
        虚高的绝对值（与 se 同量纲）；输入非法时返回 ``None``（fail-safe）。
    """
    try:
        se = float(se)
        m = int(m)  # 【C-1 修复】先收敛为 int：非数值 m 抛 TypeError 违反本函数 fail-safe 契约
    except (TypeError, ValueError):
        return None
    if not math.isfinite(se) or se < 0 or m < 1:
        return None
    return se * e_max_normal(m)


def dual_report(
    apparent: dict[str, Any] | None,
    out_of_sample: dict[str, Any] | None,
    m: int = 1,
) -> dict[str, Any]:
    """门控结论双报：表观（训练窗）+ 样本外 + 选择偏差估计。

    统计纪律（2026-09-29 起强制）：任何门控/筛选结论都必须同时给出两个口径，
    **以样本外为准**；只报表观等于在卖 4pp 的账面幻觉。

    Args:
        apparent: 训练窗口径，需含 ``mean_diff``（可选 ``se``/``p_perm``/``n``）。
        out_of_sample: 样本外口径，字段同上。
        m: 候选数，用于选择偏差估计。

    Returns:
        结构化字典，含 ``apparent`` / ``out_of_sample`` / ``gap`` /
        ``selection_bias_est`` / ``sign_flip`` / ``verdict_of_record`` 等键。
        任何异常都不抛出（fail-safe），缺失字段一律为 ``None``。
    """
    out: dict[str, Any] = {
        "apparent": None,
        "out_of_sample": None,
        "gap": None,
        "selection_bias_est": None,
        "sign_flip": None,
        "verdict_of_record": None,
        "note": None,
    }
    try:
        a = _mean_of(apparent)
        o = _mean_of(out_of_sample)
        out["apparent"] = a
        out["out_of_sample"] = o
        if a is not None and o is not None:
            out["gap"] = a - o
            out["sign_flip"] = bool(a * o < 0)
        se = _se_of(out_of_sample)
        if se is None:  # 【C-2 修复】禁用 `or` 回退：se=0.0 为假值会被误判为缺失而退回表观口径
            se = _se_of(apparent)
        out["selection_bias_est"] = estimate_selection_bias(se, m)
        # 记录口径 = 样本外
        # 【A-3 修复】兼容两种键名：库语义 `verdict` 与 pattern_signal_gate.run_gate
        # 输出的 `overall_verdict`。此前只读 `verdict`，run_gate 结果喂入时
        # verdict_of_record 恒为 None，双报「以样本外为准」在结构化层断链。
        if isinstance(out_of_sample, dict):
            out["verdict_of_record"] = (
                out_of_sample.get("verdict")
                if out_of_sample.get("verdict") is not None
                else out_of_sample.get("overall_verdict")
            )
        if out["sign_flip"]:
            out["note"] = (
                "表观与样本外符号相反：表观增益不可信，属极值选择偏差的典型表现。"
            )
        elif out["gap"] is not None and out["selection_bias_est"] is not None:
            if out["gap"] > out["selection_bias_est"]:
                out["note"] = "落差超过选择偏差估计，需排查过拟合或数据泄漏。"
    except Exception:  # 观测性模块：绝不因本函数失败影响调用方
        pass
    return out


def gate_verdict_advice(true_gain: float | None, se: float | None) -> str:
    """按信噪比给出门控取向建议（不替代裁决，仅供决策参考）。"""
    try:
        tg, s = float(true_gain), float(se)
    except (TypeError, ValueError):
        return "unknown"
    if not math.isfinite(tg) or not math.isfinite(s) or s <= 0:
        return "unknown"
    ratio = abs(tg) / s
    if ratio < 1.0:
        return "gate_harmful"      # 有害：改宽容集成，不要硬选择
    if ratio < 2.0:
        return "gate_inconclusive"  # 不确定：保守取宽容
    return "gate_beneficial"        # 有益：可硬选择


def _mean_of(d: dict[str, Any] | None) -> float | None:
    if not isinstance(d, dict):
        return None
    try:
        v = d.get("mean_diff")
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _se_of(d: dict[str, Any] | None) -> float | None:
    if not isinstance(d, dict):
        return None
    try:
        v = d.get("se")
        if v is None:
            return None
        v = float(v)
        return v if math.isfinite(v) and v >= 0 else None
    except (TypeError, ValueError):
        return None
