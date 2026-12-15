"""数学理论阶段 → 训练 / 预测 的**只读消费桥**。

为什么单独一层
--------------
数学理论阶段（``math_theory_lab``）产出 ``models/math_theory_directive.json``，
但消费端（训练 / 预测）不能直接信任该文件：
  * 可能是上一周期的陈旧产物；
  * 可能是降级会话（timeout / degraded）留下的空壳；
  * 字段可能被人工误改（例如把 alpha 写成 0.9、把 strength 写成 5）。

因此所有消费端统一走本模块：
  * **时效**：``cycle_date`` 必须等于当前周期（23:01 锚定），且生成时间在 26h 内；
  * **状态**：仅 ``status=ok`` 才放行；``timeout`` / ``degraded`` / ``disabled`` 一律空 dict；
  * **白名单**：训练只认 ``feature_selection_method``（{"model","rfe"}），
    预测只认 ``probability_shrinkage_alpha`` ∈ [0.05, 0.20] 与
    ``digit_bias_strength``（只降不升：不超过当前配置值）；
  * **fail-open**：任何异常 / 文件缺失 → 空 dict（消费端行为与未接入前逐位一致）。

读取按 ``mtime_ns`` 缓存，未变更时只付一次 ``stat``。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
DIRECTIVE_PATH = REPO_ROOT / "models" / "math_theory_directive.json"

SCHEMA_DIRECTIVE = "pl5.math_theory_directive/1.0"
CYCLE_ANCHOR = dtime(23, 1)
MAX_AGE = timedelta(hours=26)

_TRAINING_METHODS = frozenset({"model", "rfe"})
ALPHA_MIN, ALPHA_MAX = 0.05, 0.20
STRENGTH_MIN, STRENGTH_MAX = 0.0, 0.50

_CACHE: dict[str, tuple[tuple[str, int], dict] | None] = {"entry": None}


def current_cycle_date(now: datetime | None = None) -> str:
    """当前周期日期（23:01 锚定；与 orchestrator.DATA_FETCH_TIME 同口径）。"""
    now = now or datetime.now()
    day = now.date()
    if now.time() < CYCLE_ANCHOR:
        day = day.fromordinal(day.toordinal() - 1)
    return day.isoformat()


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def load_directive(
    path: Path | str | None = None,
    *,
    now: datetime | None = None,
) -> dict:
    """读取并通过时效/状态校验的 directive；不满足条件返回空 dict。"""
    p = Path(path) if path is not None else DIRECTIVE_PATH
    if not p.is_absolute():
        p = REPO_ROOT / p
    try:
        mtime = p.stat().st_mtime_ns
    except OSError:
        return {}

    key = (str(p), mtime)
    cached = _CACHE.get("entry")
    if cached is not None and cached[0] == key:
        raw = cached[1]
    else:
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:  # fail-open：坏文件等于「没有数学输入」
            logger.warning("[math_theory_bridge] directive 解析失败(忽略): %r", exc)
            return {}
        if not isinstance(raw, dict):
            return {}
        _CACHE["entry"] = (key, raw)

    if raw.get("schema") != SCHEMA_DIRECTIVE:
        return {}
    if str(raw.get("status") or "") != "ok":
        return {}
    if str(raw.get("cycle_date") or "") != current_cycle_date(now):
        return {}

    gen = _parse_ts(raw.get("generated_at"))
    if gen is not None:
        ref = now or datetime.now()
        if gen.tzinfo is None and ref.tzinfo is not None:
            gen = gen.replace(tzinfo=ref.tzinfo)
        if abs(ref - gen) > MAX_AGE:
            return {}
    return raw


def _clamp(value: Any, lo: float, hi: float) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:  # NaN
        return None
    return max(lo, min(hi, out))


def training_overrides(*, now: datetime | None = None) -> dict:
    """训练可消费的白名单旋钮（空 dict = 保持既有行为）。"""
    d = load_directive(now=now)
    if not d or not bool(d.get("apply_to_training", False)):
        return {}
    knobs = ((d.get("knobs") or {}).get("training") or {})
    method = knobs.get("feature_selection_method")
    if isinstance(method, str) and method in _TRAINING_METHODS:
        return {"feature_selection_method": method}
    return {}


def prediction_overrides(
    *,
    configured_strength: float | None = None,
    now: datetime | None = None,
) -> dict:
    """预测可消费的白名单旋钮（空 dict = 保持既有行为）。

    ``digit_bias_strength`` 采用**只降不升**：返回 min(建议值, 当前配置值)。
    没有当前配置值时按建议值处理，但仍受 STRENGTH_MAX 约束。
    """
    d = load_directive(now=now)
    if not d or not bool(d.get("apply_to_prediction", False)):
        return {}
    knobs = ((d.get("knobs") or {}).get("prediction") or {})
    out: dict[str, float] = {}

    alpha = _clamp(knobs.get("probability_shrinkage_alpha"), ALPHA_MIN, ALPHA_MAX)
    if alpha is not None:
        out["probability_shrinkage_alpha"] = alpha

    strength = _clamp(knobs.get("digit_bias_strength"), STRENGTH_MIN, STRENGTH_MAX)
    if strength is not None:
        if configured_strength is not None:
            try:
                base = float(configured_strength)
            except (TypeError, ValueError):
                base = None
            if base is not None and base >= 0:
                strength = min(strength, base)
        out["digit_bias_strength"] = strength
    return out


def describe(*, now: datetime | None = None) -> dict:
    """诊断用：返回 directive 是否可用及被采纳的旋钮（不写任何文件）。"""
    d = load_directive(now=now)
    return {
        "available": bool(d),
        "status": d.get("status"),
        "cycle_date": d.get("cycle_date"),
        "evidence_sha256": d.get("evidence_sha256"),
        "training": training_overrides(now=now),
        "prediction": prediction_overrides(now=now),
    }
