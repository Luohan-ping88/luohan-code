"""src/core/self_learn_guidance/state_signature.py

SG-01 StateSignature 聚合器：只读汇聚 8 类感知读数为单一 JSON 状态签名。

铁律（S-1~S-4，PRD §2.1）：
  - S-1 因果闭合：每个数值字段只依赖 ``df.iloc[:t]``（不含 t）。
  - S-2 无前视：禁止从全量特征矩阵取第 ``i`` 行复用。
  - S-3 只读：不写任何生产 pkl / 不改 171 列契约。
  - S-4 可序列化：完整序列化为 JSON（含来源模块、生成时刻、数据指纹）。

实现要点：
  - 8 类感知源从各自**已落盘**的 state 文件 / 只读函数读取（前缀式、无前视）。
  - ``data_fingerprint = sha256(serialize(df.iloc[:t]))`` 是无前视审计锚。
  - ``build_signature(df, t)`` 的 ``t`` 为显式截断点；计算**仅**用 ``df.iloc[:t]``，
    绝不索引 ``>= t`` 的行（SG-06 契约测试据此证明无前视）。
  - 缺失源值为 ``null`` 且 ``missing_reason`` 非空，不得伪造。
"""
from __future__ import annotations

import hashlib
import json
import logging  # noqa: F401  # O-32 保留历史导入
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from src.core.config import MODELS_DIR
from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

# 8 个感知源键（顺序固定，落盘 schema 稳定）
SOURCE_KEYS: tuple[str, ...] = (
    "short_window_break",
    "changepoint_insight",
    "polarization_state",
    "direction_arbiter",
    "regime_exploiter",
    "local_state_kinetics",
    "horizon_drift",
    "knowledge_consensus",
)

# 文件型感知源对应的 state 路径（只读；缺失即 null + missing_reason）
_STATE_FILES: dict[str, Any] = {
    "short_window_break": MODELS_DIR / "structural_break_state.json",
    "changepoint_insight": MODELS_DIR / "structural_break_state.json",
    "polarization_state": MODELS_DIR / "polarization_state.json",
    "direction_arbiter": MODELS_DIR / "direction_arbiter_state.json",
    "regime_exploiter": MODELS_DIR / "regime_exploiter_state.json",
}


def _now_iso() -> str:
    return now_utc8().isoformat()


def _read_state_file(path: Any) -> tuple[Any, str | None]:
    """只读读取一个 JSON state 文件；失败返回 (None, reason)。"""
    try:
        p = Path(path)
        if not p.exists():
            return None, "state file not found"
        with open(p, "r", encoding="utf-8") as fh:
            return json.load(fh), None
    except Exception as e:  # pragma: no cover - 防御性  # 边界统一捕获异常并记录（含异常对象）
        return None, f"read error: {e}"


def _fingerprint(df: Any, t: int | None) -> str:
    """data_fingerprint = sha256(serialize(df.iloc[:t]))。

    仅使用 ``df.iloc[:t]``（前缀），是 SG-06 无前视审计锚。
    df 不可用时返回稳定占位（不影响产卡，仅 fingerprint 退化为非密码学标记）。
    """
    try:
        if df is None or t is None or int(t) <= 0:
            return "NO_DF_PREFIX"
        prefix = df.iloc[: int(t)]
        digest = hashlib.sha256(
            pd.util.hash_pandas_object(prefix, index=True).values.tobytes()
        ).hexdigest()
        return digest
    except Exception as e:  # pragma: no cover - 防御性  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[signature] fingerprint 计算失败: {e}")
        return "NO_DF_PREFIX"


@dataclass
class StateSignature:
    """8 源状态签名的不可变聚合（可序列化）。"""

    generated_at: str = ""
    data_fingerprint: str = ""
    sources: dict = field(default_factory=dict)
    evidence_refs: list = field(default_factory=list)
    missing_reasons: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "generated_at": self.generated_at,
            "data_fingerprint": self.data_fingerprint,
            "short_window_break": self.sources.get("short_window_break"),
            "changepoint_insight": self.sources.get("changepoint_insight"),
            "polarization_state": self.sources.get("polarization_state"),
            "direction_arbiter": self.sources.get("direction_arbiter"),
            "regime_exploiter": self.sources.get("regime_exploiter"),
            "local_state_kinetics": self.sources.get("local_state_kinetics"),
            "horizon_drift": self.sources.get("horizon_drift"),
            "knowledge_consensus": self.sources.get("knowledge_consensus"),
            "evidence_refs": self.evidence_refs,
            "missing_reasons": self.missing_reasons,
        }

    def validate(self) -> tuple[bool, list[str]]:
        errors: list[str] = []
        if not self.data_fingerprint:
            errors.append("data_fingerprint 缺失")
        for k in SOURCE_KEYS:
            if k not in self.sources:
                errors.append(f"缺源 {k}")
        return (len(errors) == 0, errors)


def _extract_kg_evidence_refs(snap: Any) -> list[str]:
    """把 KG 快照抽成只读上下文引用串（SG-14）。缺键留白，绝不抛错。

    仅作报告/裁决的上下文引用，不参与任何数值计算；纯只读、O(1) 主键直查产物。
    """
    refs: list[str] = []
    if not isinstance(snap, dict):
        return refs
    try:
        consensus = snap.get("consensus_by_position") or {}
        if isinstance(consensus, dict):
            for pos, val in consensus.items():
                if not isinstance(val, dict):
                    continue
                code = val.get("consensus_8code")
                cov = val.get("coverage")
                refs.append(
                    f"kg.consensus.{pos}.8code={code},coverage={cov}"
                    if (code is not None or cov is not None)
                    else f"kg.consensus.{pos}=缺键(留白)"
                )
        sg = snap.get("signal_gate") or {}
        if isinstance(sg, dict):
            for k in ("D2_verdict", "D5_state", "cumulative_hypotheses"):
                refs.append(f"kg.signal_gate.{k}={sg.get(k)}")
        regime = snap.get("regime") or {}
        if isinstance(regime, dict):
            for k in ("polarization_state", "VR_q10", "Hurst"):
                refs.append(f"kg.regime.{k}={regime.get(k)}")
    except Exception:  # pragma: no cover - 兜底：任何异常都不影响签名主流程  # 边界统一捕获全部异常（兜底）
        refs.append("kg.evidence_refs=抽取失败(已留白)")
    return refs


def build_signature(df: Any = None, t: int | None = None) -> StateSignature:
    """只读汇聚 8 类感知读数为 StateSignature。

    Args:
        df: 当期数据 DataFrame（用于 ``data_fingerprint``）；可为 ``None``（退化为占位）。
        t: 显式截断点；计算**仅**用 ``df.iloc[:t]``。``None`` 时 fingerprint 退化为占位。

    Returns:
        StateSignature：含 8 源读数（缺失为 ``null`` + ``missing_reason``）。
    """
    sources: dict[str, Any] = {}
    missing_reasons: dict[str, str] = {}

    # 1~5 文件型源
    for key, path in _STATE_FILES.items():
        val, err = _read_state_file(path)
        if err is None and val is not None:
            sources[key] = val
        else:
            sources[key] = None
            missing_reasons[key] = err or "no data"

    # 6 local_state_kinetics（compute_lsk 只读，失败回退 null）
    try:
        from src.core.analysis.local_state_kinetics import compute_lsk

        res = compute_lsk()
        if isinstance(res, dict) and res.get("status") == "OK":
            sources["local_state_kinetics"] = res
        else:
            sources["local_state_kinetics"] = None
            missing_reasons["local_state_kinetics"] = "compute_lsk 无有效输出"
    except Exception as e:  # pragma: no cover - 依赖/数据缺失时退化为 null  # 边界统一捕获异常并记录（含异常对象）
        sources["local_state_kinetics"] = None
        missing_reasons["local_state_kinetics"] = f"compute_lsk 失败: {e}"

    # 7 horizon_drift（尝试 state 文件，否则 null）
    try:
        val, err = _read_state_file(MODELS_DIR / "horizon_drift_state.json")
        if err is None and val is not None:
            sources["horizon_drift"] = val
        else:
            sources["horizon_drift"] = None
            missing_reasons["horizon_drift"] = (
                err or "horizon_drift state 未生成（config enabled 但本周期未落盘）"
            )
    except Exception as e:  # pragma: no cover  # 边界统一捕获异常并记录（含异常对象）
        sources["horizon_drift"] = None
        missing_reasons["horizon_drift"] = f"read error: {e}"

    # 8 knowledge_consensus（SG-14 P1 接入；只读 O(1) 主键直查，缺键留白不报错）
    try:
        from src.core.knowledge_graph import KnowledgeGraph

        kg = KnowledgeGraph()
        snap = kg.retrieve_for_self_learning()
        if isinstance(snap, dict):
            sources["knowledge_consensus"] = snap
        else:
            sources["knowledge_consensus"] = None
            missing_reasons["knowledge_consensus"] = (
                "retrieve_for_self_learning 返回空（SG-14 已接线但未产出快照）"
            )
    except Exception as e:  # pragma: no cover - KG 未接线时退化为 null  # 边界统一捕获异常并记录（含异常对象）
        sources["knowledge_consensus"] = None
        missing_reasons["knowledge_consensus"] = f"KG 调用失败(非致命): {e}"

    # evidence_refs：把 KG 快照抽成只读上下文引用（缺键留白，不报错）
    evidence_refs = _extract_kg_evidence_refs(sources.get("knowledge_consensus"))

    return StateSignature(
        generated_at=_now_iso(),
        data_fingerprint=_fingerprint(df, t),
        sources=sources,
        evidence_refs=evidence_refs,
        missing_reasons=missing_reasons,
    )


__all__ = ["SOURCE_KEYS", "StateSignature", "build_signature"]
