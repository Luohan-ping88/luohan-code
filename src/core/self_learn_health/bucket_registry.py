# -*- coding: utf-8 -*-
"""状态桶注册表 —— 自学习决策层状态空间显式化（T03，批次 R1）。

设计：docs/DESIGN_前视特征修复无关；本模块属「智能自学习升级」T03。
真源：``config/self_learn_state_buckets.json``（21 桶 / 9 源，可 diff 可版本化）。

职责：
1. 加载注册表（predicate_op_vocabulary 校验）；
2. 谓词评估（field 支持点分导航；op 见词汇表，未知 op 一律 False 并留痕）；
3. ``resolve_bucket``：按 priority 降序匹配首个 enabled 且谓词为真的桶；
   源缺失/谓词异常按 False 处理；无命中落 ``default_bucket``（UNCLASSIFIED）；
4. ``coverage_stats``：历史决策的桶命中分布（覆盖率度量）。

铁律：只读；异常 fail-open（解析失败返回 default，绝不抛出到决策主路径）。
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from pathlib import Path
from typing import Any

logger = logging.getLogger("PL5.src.core.self_learn_health.bucket_registry")

_REGISTRY_PATH = Path(__file__).resolve().parents[3] / "config" / "self_learn_state_buckets.json"

_REGISTRY_CACHE: dict | None = None


def load_registry(force: bool = False) -> dict[str, Any]:
    """加载桶注册表（进程内缓存；测试可用 force=True 重载）。"""
    global _REGISTRY_CACHE
    if _REGISTRY_CACHE is not None and not force:
        return _REGISTRY_CACHE
    try:
        with open(_REGISTRY_PATH, "r", encoding="utf-8") as fh:
            reg = json.load(fh)
        if not isinstance(reg, dict) or not isinstance(reg.get("buckets"), list):
            raise ValueError("registry 结构非法")
        _REGISTRY_CACHE = reg
    except Exception as exc:  # fail-open：注册表不可用 → 全部落 default
        logger.warning("[self-learn-health] 桶注册表加载失败(全部落 default): %r", exc)
        _REGISTRY_CACHE = {
            "schema_version": "broken",
            "default_bucket": "UNCLASSIFIED",
            "min_sources_for_ok": 0,
            "buckets": [],
        }
    return _REGISTRY_CACHE


def _navigate(obj: Any, field: str) -> tuple[bool, Any]:
    """点分导航取字段；任一层缺失返回 (False, None)。"""
    cur = obj
    for part in str(field).split("."):
        if isinstance(cur, dict):
            if part in cur:
                cur = cur[part]
            else:
                return False, None
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return False, None
        else:
            return False, None
    return True, cur


def evaluate_predicate(source_obj: Any, predicate: dict[str, Any]) -> bool:
    """评估单个谓词；源缺失/字段缺失/未知 op 一律 False。"""
    if not isinstance(predicate, dict):
        return False
    op = str(predicate.get("op", ""))
    found, value = _navigate(source_obj, str(predicate.get("field", "")))
    if not found:
        return False
    threshold = predicate.get("threshold")
    try:
        if op == "exists":
            return value is not None
        if op == "is_true":
            return bool(value) is True
        if op == "is_false":
            return bool(value) is False
        if op == "len_ge":
            return len(value) >= int(threshold)
        if op == "len_le":
            return len(value) <= int(threshold)
        if op == "len_eq":
            return len(value) == int(threshold)
        if op == "str_contains":
            return str(threshold) in str(value)
        if op == "eq":
            return value == threshold
        if op == "ne":
            return value != threshold
        if op == "ge":
            return float(value) >= float(threshold)
        if op == "gt":
            return float(value) > float(threshold)
        if op == "le":
            return float(value) <= float(threshold)
        if op == "lt":
            return float(value) < float(threshold)
    except (TypeError, ValueError) as exc:
        logger.debug("[self-learn-health] 谓词评估异常(按False): %r", exc)
        return False
    logger.debug("[self-learn-health] 未知谓词 op=%r (按False)", op)
    return False


def resolve_bucket(sources: dict[str, Any] | None) -> dict[str, Any]:
    """按注册表解析状态桶：priority 降序首个 enabled 且谓词为真。

    Returns:
        dict: bucket_id / source / priority / matched / n_evaluated /
        n_sources_present（供覆盖率度量与可审计留痕）。
    """
    reg = load_registry()
    buckets = reg.get("buckets", [])
    sources = sources if isinstance(sources, dict) else {}
    ordered = sorted(
        [b for b in buckets if b.get("enabled")],
        key=lambda b: (-int(b.get("priority", 0)), str(b.get("bucket_id", ""))),
    )
    n_evaluated = 0
    for b in ordered:
        src_obj = sources.get(b.get("source"))
        if src_obj is None:
            continue
        n_evaluated += 1
        if evaluate_predicate(src_obj, b.get("predicate", {})):
            return {
                "bucket_id": str(b.get("bucket_id", "UNCLASSIFIED")),
                "source": str(b.get("source", "")),
                "priority": int(b.get("priority", 0)),
                "matched": True,
                "n_evaluated": n_evaluated,
                "n_sources_present": sum(1 for v in sources.values() if v is not None),
            }
    return {
        "bucket_id": str(reg.get("default_bucket", "UNCLASSIFIED")),
        "source": "",
        "priority": 0,
        "matched": False,
        "n_evaluated": n_evaluated,
        "n_sources_present": sum(1 for v in sources.values() if v is not None),
    }


def coverage_stats(bucket_ids: list[str]) -> dict[str, Any]:
    """桶命中分布（覆盖率度量）：总数 / distinct / 逐桶计数与占比。

    缺数 fail-closed：空输入时 total=0、各占比 None（不补零伪证）。
    """
    total = len(bucket_ids)
    counts = Counter(bucket_ids)
    distinct = len(counts)
    dist = {
        k: {"count": int(v), "ratio": (round(v / total, 4) if total else None)}
        for k, v in sorted(counts.items(), key=lambda x: -x[1])
    }
    return {
        "total": total,
        "distinct": distinct,
        "distribution": dist,
        "status": ("OK" if total and distinct >= int(load_registry().get("min_sources_for_ok", 3) or 3) else "INFO_INSUFFICIENT"),
    }


__all__ = ["load_registry", "evaluate_predicate", "resolve_bucket", "coverage_stats"]
