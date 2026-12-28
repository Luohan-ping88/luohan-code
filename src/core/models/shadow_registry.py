"""影子 / 晋升 / 回滚（P4）：新模型至少 60 期影子，过门 + 人工确认才可晋升。

设计依据：《深度学习能力加强设计》§3 P4 / §6.2 验收门槛。硬约束：

- 影子预测只写 ``models/shadow/<candidate>/predictions.jsonl``，不进邮件/归档主字段；
- 晋升需同时满足：影子期数 ≥ ``min_shadow_periods``（默认 60）、门控 ``EDGE``、
  显式 ``approved_by``；否则拒绝；
- 晋升前对每个生产产物做整字节 ``.ocbak`` 备份；``rollback`` 原样恢复；
- 所有状态写入 ``models/model_registry.json``，可审计、可回放。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.core.config import MODELS_DIR
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

DEFAULT_MIN_SHADOW_PERIODS = 60
REGISTRY_FILENAME = "model_registry.json"
SHADOW_DIRNAME = "shadow"


def _root(models_dir: Path | str | None = None) -> Path:
    return Path(models_dir or MODELS_DIR)


def _registry_path(models_dir=None) -> Path:
    return _root(models_dir) / REGISTRY_FILENAME


def _shadow_dir(name: str, models_dir=None) -> Path:
    return _root(models_dir) / SHADOW_DIRNAME / name


def _read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return default


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    os.replace(str(tmp), str(path))


def load_registry(models_dir=None) -> dict[str, Any]:
    data = _read_json(_registry_path(models_dir), {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("schema", "pl5.model_registry/1.0")
    data.setdefault("candidates", {})
    return data


def register_candidate(
    name: str,
    meta: Mapping[str, Any] | None = None,
    *,
    models_dir=None,
) -> dict[str, Any]:
    """登记影子候选（状态 shadowing，影子期从 0 起算）。"""
    reg = load_registry(models_dir)
    rec = {
        "name": name,
        "status": "shadowing",
        "registered_at": now_utc8().isoformat(),
        "meta": dict(meta or {}),
        "shadow_periods": 0,
        "promotion": None,
    }
    reg["candidates"][name] = rec
    reg["updated_at"] = now_utc8().isoformat()
    _write_json(_registry_path(models_dir), reg)
    _shadow_dir(name, models_dir).mkdir(parents=True, exist_ok=True)
    return rec


def record_shadow(
    name: str,
    period: Any,
    probs_by_pos: Mapping[str, Sequence[float]],
    *,
    models_dir=None,
) -> dict[str, Any]:
    """写一条影子预测（幂等：同期覆盖；返回唯一期数）。"""
    d = _shadow_dir(name, models_dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / "predictions.jsonl"
    existing: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if "period" in row:
                existing[str(row["period"])] = row
    existing[str(period)] = {
        "period": str(period),
        "probs": {k: [float(v) for v in vals] for k, vals in probs_by_pos.items()},
        "recorded_at": now_utc8().isoformat(),
    }
    rows = [existing[k] for k in sorted(existing, key=lambda s: int(s) if s.isdigit() else -1)]
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )
    os.replace(str(tmp), str(path))

    reg = load_registry(models_dir)
    cand = reg["candidates"].get(name) or register_candidate(name, models_dir=models_dir)
    cand["shadow_periods"] = len(rows)
    cand["last_shadow_period"] = str(period)
    reg["updated_at"] = now_utc8().isoformat()
    _write_json(_registry_path(models_dir), reg)
    return {"periods": len(rows), "period": str(period)}


def shadow_period_count(name: str, *, models_dir=None) -> int:
    reg = load_registry(models_dir)
    return int((reg["candidates"].get(name) or {}).get("shadow_periods") or 0)


def evaluate_promotion(
    name: str,
    *,
    gate_verdict: str,
    min_shadow_periods: int = DEFAULT_MIN_SHADOW_PERIODS,
    models_dir=None,
) -> dict[str, Any]:
    """晋升资格：影子期数达标 + 门控 EDGE + 人工确认（由 promote 检查）。"""
    periods = shadow_period_count(name, models_dir=models_dir)
    reasons: list[str] = []
    if periods < min_shadow_periods:
        reasons.append(f"影子期数 {periods} < {min_shadow_periods}")
    if str(gate_verdict).upper() != "EDGE":
        reasons.append(f"门控 verdict={gate_verdict} ≠ EDGE")
    return {
        "eligible": not reasons,
        "shadow_periods": periods,
        "gate_verdict": gate_verdict,
        "reasons": reasons,
    }


def promote(
    name: str,
    *,
    gate_verdict: str,
    approved_by: str,
    artifacts: Sequence[Path | str] = (),
    min_shadow_periods: int = DEFAULT_MIN_SHADOW_PERIODS,
    models_dir=None,
) -> dict[str, Any]:
    """晋升：资格不足/无人工确认一律拒绝；产物逐字节 ``.ocbak`` 备份。"""
    check = evaluate_promotion(
        name,
        gate_verdict=gate_verdict,
        min_shadow_periods=min_shadow_periods,
        models_dir=models_dir,
    )
    if not str(approved_by or "").strip():
        check["eligible"] = False
        check["reasons"].append("缺少人工确认(approved_by)")
    if not check["eligible"]:
        logger.warning("[影子晋升] 拒绝 %s: %s", name, check["reasons"])
        return {"promoted": False, **check}

    backups: list[str] = []
    for a in artifacts:
        p = Path(a)
        if p.exists():
            bak = p.with_suffix(p.suffix + ".ocbak")
            shutil.copy2(p, bak)
            backups.append(str(bak))

    reg = load_registry(models_dir)
    cand = reg["candidates"].setdefault(name, {"name": name})
    cand.update(
        {
            "status": "promoted",
            "promoted_at": now_utc8().isoformat(),
            "promotion": {
                "gate_verdict": gate_verdict,
                "approved_by": approved_by,
                "shadow_periods": check["shadow_periods"],
                "backups": backups,
            },
        }
    )
    reg["updated_at"] = now_utc8().isoformat()
    _write_json(_registry_path(models_dir), reg)
    return {"promoted": True, "backups": backups, **check}


def rollback(name: str, *, models_dir=None, reason: str = "manual") -> dict[str, Any]:
    """回滚：按晋升时记录的 ``.ocbak`` 备份恢复产物。"""
    reg = load_registry(models_dir)
    cand = reg["candidates"].get(name) or {}
    backups = list(((cand.get("promotion") or {}).get("backups")) or [])
    restored: list[str] = []
    missing: list[str] = []
    for bak in backups:
        bp = Path(bak)
        if not bp.exists():
            missing.append(bak)
            continue
        target = Path(str(bp)[: -len(".ocbak")])
        shutil.copy2(bp, target)
        restored.append(str(target))
    if cand:
        cand["status"] = "rolled_back"
        cand["rollback"] = {
            "at": now_utc8().isoformat(),
            "reason": reason,
            "restored": restored,
            "missing": missing,
        }
        reg["updated_at"] = now_utc8().isoformat()
        _write_json(_registry_path(models_dir), reg)
    return {"rolled_back": bool(restored), "restored": restored, "missing": missing}


__all__ = [
    "DEFAULT_MIN_SHADOW_PERIODS",
    "register_candidate",
    "record_shadow",
    "shadow_period_count",
    "evaluate_promotion",
    "promote",
    "rollback",
    "load_registry",
]
