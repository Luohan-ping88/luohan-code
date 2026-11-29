"""src/core/self_learn_health/schema.py

【S4 旁路观测面】自学习健康度量族的台账 schema 常量 + **向后兼容解析**。

向后兼容契约（设计 §3.1，铁律）：
  * 字段**只加不改**：新字段缺省一律走 ``LEGACY_*`` 语义，**绝不回填**旧记录。
  * 旧 decision 记录缺 ``state_bucket_id`` → :func:`resolve_legacy` 返回
    ``{bucket_id: "LEGACY_UNCLASSIFIED", schema_version: "1.0-legacy",
    counted_in_entropy: false}``——**计入 n 但**不计入 distinct bucket / 条件熵
    （避免用缺失值伪造多样性）。
  * 解析**绝不抛异常**：任何异常一律降级 ``INFO_INSUFFICIENT`` + ``missing_reason``
    非空，值字段为 ``None``（缺数不补零铁律）。
"""
from __future__ import annotations

import logging
from typing import Any

_LOGGER = logging.getLogger("PL5.src.core.self_learn_health.schema")

LOG_PREFIX = "[self-learn-health]"

# ---------------------------------------------------------------------------
# 版本
# ---------------------------------------------------------------------------
SCHEMA_VERSION: str = "1.0"
LEGACY_SCHEMA_VERSION: str = "1.0-legacy"

# ---------------------------------------------------------------------------
# 状态取值（闭式词表，禁止散点自造）
# ---------------------------------------------------------------------------
STATUS_OK: str = "OK"
STATUS_INFO_INSUFFICIENT: str = "INFO_INSUFFICIENT"
STATUS_UNKNOWN_BUCKET: str = "UNKNOWN_BUCKET"
STATUS_LEGACY_UNCLASSIFIED: str = "LEGACY_UNCLASSIFIED"

ALL_STATUSES: tuple[str, ...] = (
    STATUS_OK,
    STATUS_INFO_INSUFFICIENT,
    STATUS_UNKNOWN_BUCKET,
    STATUS_LEGACY_UNCLASSIFIED,
)

# ---------------------------------------------------------------------------
# 桶 id 常量
# ---------------------------------------------------------------------------
DEFAULT_BUCKET_ID: str = "UNCLASSIFIED"
LEGACY_BUCKET_ID: str = "LEGACY_UNCLASSIFIED"
UNKNOWN_BUCKET_ID: str = "UNKNOWN_BUCKET"

# ---------------------------------------------------------------------------
# 决策记录扩展字段（T03 追加，本模块仅声明；只加不改）
# ---------------------------------------------------------------------------
DECISION_EXTENSION_FIELDS: tuple[str, ...] = (
    "schema_version",
    "state_bucket_id",
    "reason_codes",
    "gate_verdicts",
    "input_feature_hash",
    "missing_reasons",
)

# 缺数标记（缺数不补零：0.0 是合法观测值，与缺失不可混同）
MISSING_VALUE: Any = None


def resolve_legacy(record: dict[str, Any] | None = None) -> dict[str, Any]:
    """旧决策记录的兼容解析：缺 ``state_bucket_id`` 一律 ``LEGACY_UNCLASSIFIED``。

    语义（设计 §3.1）：**计入 n 但**不计入 distinct bucket / 条件熵，
    避免把"字段缺失"误读成"新增了一类状态多样性"。

    Args:
        record: 一条 decision 记录（允许 None / 非 dict，绝不抛异常）。

    Returns:
        dict：``{bucket_id, schema_version, counted_in_entropy, status, missing_reasons}``。
    """
    missing_reasons: dict[str, str] = {}
    if not isinstance(record, dict):
        missing_reasons["record"] = "not_a_dict_or_none"
        return {
            "bucket_id": LEGACY_BUCKET_ID,
            "schema_version": LEGACY_SCHEMA_VERSION,
            "counted_in_entropy": False,
            "status": STATUS_LEGACY_UNCLASSIFIED,
            "missing_reasons": missing_reasons,
        }
    raw_bucket = record.get("state_bucket_id")
    if not isinstance(raw_bucket, str) or not raw_bucket.strip():
        missing_reasons["state_bucket_id"] = "field_absent_in_legacy_record"
        return {
            "bucket_id": LEGACY_BUCKET_ID,
            "schema_version": LEGACY_SCHEMA_VERSION,
            "counted_in_entropy": False,
            "status": STATUS_LEGACY_UNCLASSIFIED,
            "missing_reasons": missing_reasons,
        }
    return {
        "bucket_id": raw_bucket.strip(),
        "schema_version": str(record.get("schema_version") or SCHEMA_VERSION),
        "counted_in_entropy": True,
        "status": STATUS_OK if not missing_reasons else STATUS_INFO_INSUFFICIENT,
        "missing_reasons": missing_reasons,
    }


def parse_decision_record(record: Any) -> dict[str, Any]:
    """解析一条 decision 记录的全部扩展字段（**向后兼容、绝不抛异常**）。

    缺键一律返回 ``LEGACY_*`` 语义 + ``missing_reasons`` 说明；
    **值字段缺失为 ``None``**（缺数不补零）。

    Args:
        record: 一条 decision 记录（任意类型，含 None）。

    Returns:
        dict：含 ``schema_version / state_bucket_id / reason_codes / gate_verdicts /
        input_feature_hash / missing_reasons / counted_in_entropy / status``。
    """
    legacy = resolve_legacy(record if isinstance(record, dict) else None)
    out: dict[str, Any] = {
        "schema_version": legacy["schema_version"],
        "state_bucket_id": legacy["bucket_id"],
        "reason_codes": None,
        "gate_verdicts": None,
        "input_feature_hash": None,
        "missing_reasons": dict(legacy["missing_reasons"]),
        "counted_in_entropy": bool(legacy["counted_in_entropy"]),
        "status": legacy["status"],
    }
    if not isinstance(record, dict):
        return out
    try:
        codes = record.get("reason_codes")
        if isinstance(codes, (list, tuple)):
            out["reason_codes"] = [str(c) for c in codes]
        elif codes is None:
            out["missing_reasons"]["reason_codes"] = "field_absent_in_legacy_record"
        else:
            out["missing_reasons"]["reason_codes"] = "unexpected_type"
        verdicts = record.get("gate_verdicts")
        if isinstance(verdicts, dict):
            out["gate_verdicts"] = dict(verdicts)
        elif verdicts is None:
            out["missing_reasons"]["gate_verdicts"] = "field_absent_in_legacy_record"
        else:
            out["missing_reasons"]["gate_verdicts"] = "unexpected_type"
        feat_hash = record.get("input_feature_hash")
        if isinstance(feat_hash, str) and feat_hash.strip():
            out["input_feature_hash"] = feat_hash.strip()
        elif feat_hash is None:
            out["missing_reasons"]["input_feature_hash"] = "field_absent_in_legacy_record"
        else:
            out["missing_reasons"]["input_feature_hash"] = "unexpected_type"
        miss = record.get("missing_reasons")
        if isinstance(miss, dict) and miss:
            out["missing_reasons"].update({str(k): str(v) for k, v in miss.items()})
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("%s decision 记录解析异常(降级 LEGACY，非阻断): %s", LOG_PREFIX, exc)
        out["status"] = STATUS_LEGACY_UNCLASSIFIED
        out["state_bucket_id"] = LEGACY_BUCKET_ID
        out["schema_version"] = LEGACY_SCHEMA_VERSION
        out["counted_in_entropy"] = False
        out["missing_reasons"]["parse_exception"] = str(exc)
    return out


def legacy_value(value: Any, default: Any = None, missing_reason: str = "field_absent_in_legacy_record"):
    """单字段向后兼容取值：缺失/空串/NaN 一律返回 ``default``（默认 ``None``）。

    注意 ``0`` / ``0.0`` / ``False`` / ``[]`` 为**合法观测值**，不视为缺失。

    Args:
        value: 待判定的原始值。
        default: 缺失时的返回值（默认 ``None``，遵守缺数不补零）。
        missing_reason: 预留的缺失原因标记（供调用方记录）。

    Returns:
        原值（合法观测）或 ``default``（缺失）。
    """
    if value is None:
        return default
    if isinstance(value, str) and not value.strip():
        return default
    if isinstance(value, float) and value != value:  # NaN
        return default
    return value


__all__ = [
    "ALL_STATUSES",
    "DECISION_EXTENSION_FIELDS",
    "DEFAULT_BUCKET_ID",
    "LEGACY_BUCKET_ID",
    "LEGACY_SCHEMA_VERSION",
    "LOG_PREFIX",
    "MISSING_VALUE",
    "SCHEMA_VERSION",
    "STATUS_INFO_INSUFFICIENT",
    "STATUS_LEGACY_UNCLASSIFIED",
    "STATUS_OK",
    "STATUS_UNKNOWN_BUCKET",
    "UNKNOWN_BUCKET_ID",
    "legacy_value",
    "parse_decision_record",
    "resolve_legacy",
]
