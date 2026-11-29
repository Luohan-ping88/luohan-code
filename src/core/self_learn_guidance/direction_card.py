"""src/core/self_learn_guidance/direction_card.py

SG-02 DirectionCard 产出器 + schema 校验（13 必填字段 / knob∈K1~K5 /
counter_evidence 必填 / thought_tags 受控词表）。

P0 阶段所有卡恒为 ``L0_OBSERVE`` 强度档、``BELOW_GATE`` 闸门（诚实报告），
``applied=False``（未落地）。第 13 类 ``local_state_kinetics`` 强制钉死 L0，
代码拒绝任何升档请求。
"""
from __future__ import annotations

import hashlib
import json
import logging  # noqa: F401  # O-32 保留历史导入
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from src.core.adaptive.signal_gate import VERDICT_BELOW_GATE, normalize_verdict
from src.core.self_learn_guidance.constants import (
    KNOB_WHITELIST,
    STRENGTH_L0,
    STRENGTH_L1,
    STRENGTH_L2,
    THOUGHT_TAGS,
    VALIDITY_HOURS,
)
from src.core.self_learn_guidance.state_signature import StateSignature
from src.core.self_learn_guidance.wording_validator import validate_wording
from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

# 13 必填字段（schema 校验缺一即拒收）
REQUIRED_FIELDS: tuple[str, ...] = (
    "card_id",
    "generated_at",
    "data_fingerprint",
    "state_signature",
    "knob",
    "direction",
    "strength",
    "bound",
    "gate_verdict",
    "evidence",
    "rationale",
    "valid_until",
    "applied",
    "rollback_token",
)

# 5+1 类悬挂感知 -> 旋钮白名单映射（P0 观察卡仅作标签，不据此落地偏置）
_CATEGORY_KNOB: dict[str, str] = {
    "short_window_break": "K1",
    "changepoint_insight": "K1",
    "polarization_state": "K3",
    "direction_arbiter": "K2",
    "regime_exploiter": "K1",
    "local_state_kinetics": "K5",
}

# 类别 -> 受控 thought_tag（必须在 THOUGHT_TAGS 内）
_CATEGORY_THOUGHT_TAG: dict[str, str] = {
    "short_window_break": "short_window_deviation",
    "changepoint_insight": "changepoint_event",
    "polarization_state": "polarization_memory",
    "direction_arbiter": "direction_consensus",
    "regime_exploiter": "regime_persistence",
    "local_state_kinetics": "kinetic_high_band",
}


def _sha8(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def _infer_thought_tags(cat: str) -> list[str]:
    tag = _CATEGORY_THOUGHT_TAG.get(cat)
    return [tag] if tag else ["iid_consistent_no_edge"]


def _infer_counter_evidence(cat: str) -> str:
    # 诚实报告：L0 观察卡仅描述状态，不构成提权依据；反证可为「无」。
    return (
        "无（本卡为 L0 观察，仅描述当前状态签名，不构成提权/落地依据；"
        "是否带来增益须由后续配对回测裁决，允许结论为未达准入门）。"
    )


def _make_card_id(state_signature: Any, cat: str, now: datetime) -> str:
    if isinstance(state_signature, StateSignature):
        sig_str = json.dumps(state_signature.to_dict(), ensure_ascii=False, sort_keys=True)
    else:
        sig_str = str(state_signature)
    h = _sha8(f"{sig_str}|{cat}")
    knob = _CATEGORY_KNOB.get(cat, "K1")
    return f"DC-{now.strftime('%Y%m%d')}-{knob}-{h}"


@dataclass
class DirectionCard:
    """方向卡（可序列化、可校验）。"""

    card_id: str = ""
    generated_at: str = ""
    data_fingerprint: str = ""
    state_signature: Any = None
    knob: str = ""
    direction: dict = field(default_factory=dict)
    strength: str = STRENGTH_L0
    bound: float = 0.0
    gate_verdict: str = VERDICT_BELOW_GATE
    evidence: dict = field(default_factory=dict)
    rationale: dict = field(default_factory=dict)
    valid_until: str = ""
    applied: bool = False
    rollback_token: str = ""

    def to_dict(self) -> dict:
        sig = (
            self.state_signature.to_dict()
            if isinstance(self.state_signature, StateSignature)
            else (self.state_signature or {})
        )
        return {
            "card_id": self.card_id,
            "generated_at": self.generated_at,
            "data_fingerprint": self.data_fingerprint,
            "state_signature": sig,
            "knob": self.knob,
            "direction": self.direction,
            "strength": self.strength,
            "bound": self.bound,
            "gate_verdict": normalize_verdict(self.gate_verdict),
            "evidence": self.evidence,
            "rationale": self.rationale,
            "valid_until": self.valid_until,
            "applied": self.applied,
            "rollback_token": self.rollback_token,
        }

    def _wording_text(self) -> str:
        parts = []
        if self.direction:
            parts.append(json.dumps(self.direction, ensure_ascii=False))
        if self.rationale:
            parts.append(json.dumps(self.rationale, ensure_ascii=False))
        return " ".join(parts)

    def validate(self) -> tuple[bool, list[str]]:
        errors: list[str] = []
        # 必填字段
        for f in REQUIRED_FIELDS:
            v = getattr(self, f, None)
            if v is None or v == "":
                errors.append(f"缺必填字段 {f}")
        # knob 白名单
        if self.knob not in KNOB_WHITELIST:
            errors.append(f"knob 越权(非 K1~K5): {self.knob}")
        # strength 档合法
        if self.strength not in (STRENGTH_L0, STRENGTH_L1, STRENGTH_L2):
            errors.append(f"strength 非法: {self.strength}")
        # gate_verdict 归一
        if normalize_verdict(self.gate_verdict) not in (VERDICT_BELOW_GATE, "EDGE_DETECTED"):
            errors.append(f"gate_verdict 非法: {self.gate_verdict}")
        # evidence 六字段（P0 观察可为 null + note）
        for ef in ("paired_diff", "p_perm", "fdr_q", "n", "n_perm", "seed"):
            if ef not in self.evidence:
                errors.append(f"evidence 缺 {ef}")
        # rationale: thought_tags 受控词表 + counter_evidence 必填
        rt = self.rationale or {}
        for tg in (rt.get("thought_tags", []) or []):
            if tg not in THOUGHT_TAGS:
                errors.append(f"thought_tag 越权: {tg}")
        if not rt.get("counter_evidence"):
            errors.append("rationale.counter_evidence 必填(可为'无')")
        # 措辞校验（SG-07）
        ok, violations = validate_wording(self._wording_text())
        if not ok:
            errors.append(f"措辞违规: {violations}")
        return (len(errors) == 0, errors)


def build_card_from_suggestion(
    sug: Any,
    state_signature: Any,
    cfg: Any = None,
    requested_strength: str | None = None,
) -> DirectionCard:
    """从一条悬挂感知建议（OptimizationSuggestion）产出 L0 观察方向卡。

    Args:
        sug: OptimizationSuggestion 实例（含 category / source_metrics / title）。
        state_signature: StateSignature 实例。
        cfg: GuidanceConfig（当前仅作记录，P0 不据其升档）。
        requested_strength: 调用方请求的强度；第 13 类请求非 L0 将被代码拒绝并钉死 L0。

    Returns:
        DirectionCard：L0 观察卡（BELOW_GATE / applied=False / bound=0）。
    """
    cat = getattr(sug, "category", "unknown")
    knob = _CATEGORY_KNOB.get(cat, "K1")

    # L0 观察：P0 恒 L0；第 13 类强制钉死 L0（代码拒绝升档，铁律 Q3）
    strength = STRENGTH_L0
    if cat == "local_state_kinetics" and requested_strength not in (None, STRENGTH_L0):
        logger.warning("[card] local_state_kinetics 拒绝升档(恒 L0_OBSERVE)，忽略请求: %s", requested_strength)
        strength = STRENGTH_L0

    sm = getattr(sug, "source_metrics", None) or {}
    now = now_utc8()
    valid_until = (now + timedelta(hours=VALIDITY_HOURS)).isoformat()

    # direction：L0 观察的偏置方向描述（不落地偏置，bound=0）
    direction = {
        "category": cat,
        "summary": getattr(sug, "title", ""),
        "readings": {
            k: sm.get(k)
            for k in ("position", "feature", "direction", "deviation_strength", "action")
            if k in sm
        },
    }
    evidence = {
        "paired_diff": None,
        "p_perm": None,
        "fdr_q": None,
        "n": None,
        "n_perm": None,
        "seed": None,
        "note": (
            "L0 observe-only: 准入闸门(walk-forward 配对 + FDR-BH + 置换双门)不在 P0 运行；"
            "默认 BELOW_GATE（诚实报告：未达准入门）"
        ),
    }
    rationale = {
        "thought_tags": _infer_thought_tags(cat),
        "evidence_refs": [f"{cat}:{sm.get('position', 'NA')}"],
        "counter_evidence": _infer_counter_evidence(cat),
    }
    card_id = _make_card_id(state_signature, cat, now)
    rollback_token = f"RB-{card_id}-{_sha8('OBSERVE_NO_OP')}"

    return DirectionCard(
        card_id=card_id,
        generated_at=now.isoformat(),
        data_fingerprint=getattr(state_signature, "data_fingerprint", ""),
        state_signature=state_signature,
        knob=knob,
        direction=direction,
        strength=strength,
        bound=0.0,  # L0 不占用偏置预算
        gate_verdict=VERDICT_BELOW_GATE,  # P0 观察：诚实报告未达准入门
        evidence=evidence,
        rationale=rationale,
        valid_until=valid_until,
        applied=False,  # P0 观察：未落地
        rollback_token=rollback_token,
    )


__all__ = ["REQUIRED_FIELDS", "DirectionCard", "build_card_from_suggestion"]
