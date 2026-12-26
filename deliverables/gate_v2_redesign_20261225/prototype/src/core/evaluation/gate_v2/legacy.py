"""兼容层：把旧门控的裁决读成新三态，**不改变任何生产行为**。

## 原则

* 本模块**只读**环境变量与旧判定字典，不写任何文件、不 import 生产链路；
* 默认关闭（``PL5_GATE_V2`` 未设置或为 0 时 ``enabled()`` 返回 False），
  因此合并补丁后主链行为与合并前逐位一致；
* 映射是**信息保真**的：旧 ``HOLD`` 在新口径下通常是 ``INCONCLUSIVE``（可能是因为
  欠功效），而不是 ``FAIL``——这正是"不让欠功效检验否定创新"的最小落地方式。
"""

from __future__ import annotations

import math
import os
from typing import Any

from . import evalue as ev
from . import power as pw
from .taxonomy import ReasonCode as R
from .taxonomy import Thresholds

_ENV_KEYS = ("PL5_GATE_V2", "PL5_GATE_V2_ENABLED")


def enabled(env: dict[str, str] | None = None) -> bool:
    """门控 v2 是否启用（默认 False）。"""
    source = os.environ if env is None else env
    for key in _ENV_KEYS:
        val = str(source.get(key, "")).strip().lower()
        if val in {"1", "true", "yes", "on"}:
            return True
        if val in {"0", "false", "no", "off"}:
            return False
    return False


def adapt_proper_scoring(
    block: dict[str, Any] | None,
    thresholds: Thresholds | None = None,
) -> dict[str, Any]:
    """把 ``proper_scoring_gate.summarize`` 的结论翻成新三态 + 解释。

    输入是旧 block（含 ``verdict`` / ``delta_nll`` / ``n`` / ``p_value``）。
    输出：``{verdict, reasons, e_value, mde, required_n, underpowered, note}``。
    """
    th = thresholds or Thresholds()
    blk = block if isinstance(block, dict) else {}
    old = str(blk.get("verdict") or "INSUFFICIENT").upper()
    n = int(blk.get("n") or 0)
    delta = blk.get("delta_nll")
    try:
        delta = float(delta) if delta is not None else None
    except (TypeError, ValueError):
        delta = None

    out: dict[str, Any] = {"legacy_verdict": old, "n": n, "delta_nll": delta}
    if delta is None or n <= 0:
        out.update({"verdict": "INCONCLUSIVE", "reasons": [R.EVIDENCE_INSUFFICIENT],
                    "required_n": None, "underpowered": True,
                    "note": "旧口径 INSUFFICIENT：新口径同样是「证据不足」，不是失败"})
        return out

    delta_sum = delta * n
    log_e = ev.log_evalue_from_delta_sum(delta_sum)
    mde = pw.mde_fixed(n, th.sigma_delta_nll)
    required_n = pw.n_required_eprocess(th.mme_prediction, th.sigma_delta_nll,
                                        th.alpha_land, th.target_power)
    underpowered = bool(n < required_n)
    out.update(
        {
            "e_value": round(math.exp(min(log_e, 700.0)), 6),
            "log_e": round(log_e, 6),
            "mde_fixed": round(mde, 6),
            "required_n": required_n if underpowered else 0,
            "underpowered": underpowered,
        }
    )
    if old == "ACCEPT":
        out.update({"verdict": "PASS", "reasons": [R.EVIDENCE_SUFFICIENT],
                    "note": "旧 ACCEPT 已包含正证据：新口径同样 PASS"})
    elif ev.harm_detected(delta_sum, th.alpha_harm):
        out.update({"verdict": "FAIL", "reasons": [R.SIGNIFICANT_HARM],
                    "note": "旧 HOLD 但存在显著劣于均匀的证据：新口径升为 FAIL"})
    else:
        out.update(
            {
                "verdict": "INCONCLUSIVE",
                "reasons": [R.UNDERPOWERED if underpowered else R.EVIDENCE_INSUFFICIENT],
                "note": (
                    f"旧 HOLD 的真实含义是「证据不足」：当前 MDE≈{mde:.4f} nats/样本，"
                    f"要判别 MME={th.mme_prediction} 约需 {required_n} 个位置-期"
                    if underpowered else "旧 HOLD：已达功效但仍无正证据，可视为弱负结果（非 FAIL）"
                ),
            }
        )
    return out


def adapt_regime(state: str) -> str:
    """把 ``regime_policy`` 的四态读成新三态（保持信息，不改变任何调用点）。"""
    s = str(state).upper()
    return {
        "FIT": "PASS",
        "SHED": "FAIL",
        "HOLD": "INCONCLUSIVE",
        "COLLECT": "INCONCLUSIVE",
    }.get(s, "INCONCLUSIVE")


__all__ = ["adapt_proper_scoring", "adapt_regime", "enabled"]
