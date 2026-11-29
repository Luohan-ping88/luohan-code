# -*- coding: utf-8 -*-
"""Self-Learn Health 日报区块渲染器（T05）。

输入各度量 dict（entropy_stats / coverage_stats / ece_score / uniformity_scan /
overfit_ratio 的返回），输出文本区块（供 daily_check / 邮件报告复用）。

铁律：缺数显式 INFO_INSUFFICIENT 呈现（不补零、不隐藏）；健康判读禁子串匹配。
"""
from __future__ import annotations

from typing import Any


def _fmt(v: Any, nd: int = 4) -> str:
    return ("None" if v is None else f"{v:.{nd}f}") if isinstance(v, float) else str(v)


def render_health_block(entropy: dict, coverage: dict, ece: dict,
                        stationarity: dict, overfit: dict) -> str:
    lines = ["=== Self-Learn Health（过程指标 · 非收益判据）==="]

    # 双熵（核心：H(A|S)/log₂|A| ≈0 即查表；基线 0.182）
    lines.append(
        f"双熵: status={entropy.get('status')} n={entropy.get('n')} "
        f"H(A)/|A|={_fmt(entropy.get('H_A_norm'))} "
        f"H(A|S)/|A|={_fmt(entropy.get('H_AS_norm'))} "
        f"MI={_fmt(entropy.get('MI'))} distinct_states={entropy.get('distinct_states')}"
    )

    # 覆盖率
    lines.append(
        f"状态桶覆盖: status={coverage.get('status')} total={coverage.get('total')} "
        f"distinct={coverage.get('distinct')}"
    )

    # ECE
    lines.append(
        f"校准ECE: status={ece.get('status')} n={ece.get('n')} ece={_fmt(ece.get('ece'))}"
    )

    # 多尺度非平稳
    if stationarity.get("status") == "OK":
        drift_scales = [w for w, v in stationarity.get("scales", {}).items() if v.get("drift")]
        insuf = [w for w, v in stationarity.get("scales", {}).items()
                 if v.get("status") == "INFO_INSUFFICIENT"]
        lines.append(
            f"非平稳扫描: drift_any={stationarity.get('drift_any')} "
            f"漂移尺度={drift_scales or '无'} 缺数尺度={insuf or '无'}"
        )
    else:
        lines.append(f"非平稳扫描: status={stationarity.get('status')}")

    # 过拟合比
    lines.append(
        f"过拟合比: status={overfit.get('status')} ratio={_fmt(overfit.get('ratio'))}"
    )

    lines.append("（全部为过程量；零假设参照下不构成命中率收益承诺）")
    return "\n".join(lines)


__all__ = ["render_health_block"]
