"""统一证据新鲜度守卫（EvidenceGuard）。

背景（审计 H6/M3）：
  - 同一学习契约混合了不同 vintage 的输入：signal_gate 可能来自上一周期，
    lr 来自上一轮自进化，structural_break 来自当周期；
  - 旧实现只在“超过 3 天”时告警，跨周期陈旧可长期静默通过；
  - 预测端还会读取停更数十天的 calibration_matrix / applied_strategy_weights。

本模块给出统一契约：
  - 每个证据源声明 max_lag_hours 与 expected_period；
  - 缺少时间戳、周期不匹配、超龄，一律 fresh=False 并给出 reason；
  - 只读，不修改任何状态文件。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.core.utils.logger import get_logger

logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parents[2]
_TZ = timezone(timedelta(hours=8))

# 生产默认最大滞后：日循环 + 1 个周期容差（26h），跨周期即视为陈旧。
DEFAULT_MAX_LAG_HOURS = 26.0

# 哨兵：区分「调用方未传 expected_period」与「调用方显式传 None」。
# - 未传（默认）：沿用构造器上的 self.expected_period（历史语义，保持不变）；
# - 显式 None：本源**不做周期校验**，只做 max_lag_hours 时效校验。
#   用途：结构上根本不带 period 字段的证据源（如 evaluation_feedback /
#   self_evolution_log 是 list），若套用全局 expected_period 会恒判
#   period_missing（恒假谓词，零信息量），应按源显式声明为 None。
_UNSET = object()


@dataclass
class EvidenceCheck:
    source: str
    path: str
    present: bool
    fresh: bool
    reason: str
    period: str | None = None
    expected_period: str | None = None
    updated_at: str | None = None
    age_hours: float | None = None
    timestamp_source: str = "none"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def _parse_ts(raw: Any) -> datetime | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        # 兼容 Z / +08:00 / 无时区
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_TZ)
        return dt
    except ValueError:
        return None


def _extract(payload: Any) -> tuple[str | None, datetime | None, str | None]:
    """从状态 JSON 提取 (period, timestamp, timestamp_key)。"""
    if not isinstance(payload, dict):
        return None, None, None
    period = None
    for key in ("period", "cycle", "latest_period", "next_period", "cycle_id"):
        if payload.get(key) is not None:
            period = str(payload.get(key))
            break
    for key in (
        "updated_at",
        "generated_at",
        "built_at",
        "evaluated_at",
        "timestamp",
        "created_at",
    ):
        dt = _parse_ts(payload.get(key))
        if dt is not None:
            return period, dt, key
    return period, None, None


class EvidenceGuard:
    """按源检查证据是否可用于生产决策。"""

    def __init__(
        self,
        max_lag_hours: float = DEFAULT_MAX_LAG_HOURS,
        expected_period: str | int | None = None,
        now: datetime | None = None,
    ):
        self.max_lag_hours = float(max_lag_hours)
        self.expected_period = None if expected_period is None else str(expected_period)
        self.now = now or datetime.now(_TZ)

    def _resolve_expected(self, expected_period: Any) -> str | None:
        """解析本源的期望周期：未传→构造器默认；显式 None→不做周期校验。"""
        if expected_period is _UNSET:
            return self.expected_period
        if expected_period is None:
            return None
        return str(expected_period)

    def check(
        self,
        source: str,
        path: str | Path,
        max_lag_hours: float | None = None,
        expected_period: Any = _UNSET,
    ) -> EvidenceCheck:
        p = _resolve(path)
        rel = str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)
        _expected = self._resolve_expected(expected_period)
        if not p.exists():
            return EvidenceCheck(
                source=source,
                path=rel,
                present=False,
                fresh=False,
                reason="missing",
                expected_period=_expected,
            )
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            return EvidenceCheck(
                source=source,
                path=rel,
                present=True,
                fresh=False,
                reason=f"unreadable:{type(exc).__name__}",
                expected_period=_expected,
            )

        period, ts, ts_key = _extract(payload)
        ts_source = ts_key or "mtime"
        if ts is None:
            ts = datetime.fromtimestamp(p.stat().st_mtime, tz=_TZ)

        age_hours = max(0.0, (self.now - ts).total_seconds() / 3600.0)
        lag = self.max_lag_hours if max_lag_hours is None else float(max_lag_hours)
        expected = _expected

        fresh = True
        reason = "ok"
        if expected and period and period != expected:
            fresh = False
            reason = f"period_mismatch:{period}!={expected}"
        elif expected and not period:
            fresh = False
            reason = "period_missing"
        elif lag > 0 and age_hours > lag:
            fresh = False
            reason = f"stale:{age_hours:.1f}h>{lag:.1f}h"

        return EvidenceCheck(
            source=source,
            path=rel,
            present=True,
            fresh=fresh,
            reason=reason,
            period=period,
            expected_period=expected,
            updated_at=ts.isoformat(),
            age_hours=round(age_hours, 3),
            timestamp_source=ts_source,
        )

    def check_many(self, specs: list[dict[str, Any]]) -> list[EvidenceCheck]:
        """specs: [{source, path, max_lag_hours?, expected_period?}, ...]

        expected_period 语义：
          - 键缺省  → 沿用构造器 expected_period（历史行为）；
          - 显式 null/None → 该源不做周期校验，仅时效校验。
        """
        return [
            self.check(
                source=str(s.get("source") or s.get("path")),
                path=s["path"],
                max_lag_hours=s.get("max_lag_hours"),
                expected_period=s.get("expected_period", _UNSET),
            )
            for s in specs
        ]

    @staticmethod
    def all_fresh(checks: list[EvidenceCheck]) -> bool:
        return bool(checks) and all(c.fresh for c in checks)

    @staticmethod
    def summary(checks: list[EvidenceCheck]) -> dict[str, Any]:
        return {
            "all_fresh": EvidenceGuard.all_fresh(checks),
            "checked": len(checks),
            "unfresh": [c.source for c in checks if not c.fresh],
            "details": [c.to_dict() for c in checks],
        }


# ── 产物 TTL 策略（第十轮 2026-12-03 P2-2）──────────────────────────────────
# 背景：`calibration_matrix.json` / `applied_strategy_weights.json` 曾以硬编码
# 45 天 / 30 天判定新鲜度，实测校准矩阵已停更 38.8 天仍被消费（日循环系统里
# 这已是"死层产物"，其置信字段继续影响报告与下游判定）。本策略把 TTL 提到
# 配置层并收紧到"日循环可容忍"的量级，且保留回滚开关：
#   artifact_freshness.enabled=false  → 完全退回旧 TTL（45/30 天）。
# 只读、零副作用；配置缺失/损坏时一律回退旧 TTL（fail-safe）。
ARTIFACT_FRESHNESS_SECTION = "artifact_freshness"
_CONFIG_REL = Path("config") / "scheduler_config_v8.json"

_POLICY_CACHE: dict[str, Any] = {"mtime": None, "policy": {}}


def load_artifact_freshness_policy() -> dict[str, Any]:
    """读取 artifact_freshness 配置块（按 config mtime 缓存，损坏回退空 dict）。"""
    path = ROOT / _CONFIG_REL
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _POLICY_CACHE["mtime"] == mtime:
        return _POLICY_CACHE["policy"]
    policy: dict[str, Any] = {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        block = raw.get(ARTIFACT_FRESHNESS_SECTION)
        if isinstance(block, dict):
            policy = block
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        logger.warning(f"[freshness] 读取产物 TTL 配置失败(回退旧 TTL): {exc!r}")
        policy = {}
    _POLICY_CACHE["mtime"] = mtime
    _POLICY_CACHE["policy"] = policy
    return policy


def resolve_max_age_days(source_key: str, legacy_default_days: float) -> float:
    """解析某产物的最大允许年龄（天）。

    优先级：artifact_freshness.enabled=false → 旧默认值；键存在且为正 → 配置值；
    其余（缺键/非法/配置不可读）→ 旧默认值。旧默认值即回滚语义。
    """
    try:
        policy = load_artifact_freshness_policy()
        if not policy or policy.get("enabled", True) is False:
            return float(legacy_default_days)
        val = policy.get(source_key)
        if val is None:
            return float(legacy_default_days)
        days = float(val)
        return days if days > 0 else float(legacy_default_days)
    except (TypeError, ValueError):
        return float(legacy_default_days)


def is_artifact_fresh(path: str | Path, max_age_days: float) -> bool:
    """按 mtime 判断产物是否仍在 TTL 内。

    缺失 → False（不可消费）；stat 失败 → True（fail-open，沿用既有"按可用处理"
    语义，避免权限等瞬时故障误杀生产输入）。
    """
    p = Path(path)
    if not p.exists():
        return False
    try:
        import time as _time

        age_days = (_time.time() - p.stat().st_mtime) / 86400.0
    except OSError:
        return True
    return age_days <= float(max_age_days)


def check_state(
    source: str,
    path: str | Path,
    max_lag_hours: float = DEFAULT_MAX_LAG_HOURS,
    expected_period: str | int | None = None,
    now: float | None = None,
) -> EvidenceCheck:
    """便捷函数：按文件 mtime / 内嵌时间戳检查单个状态。"""
    now_dt = (
        datetime.fromtimestamp(now, tz=_TZ)
        if now is not None
        else datetime.now(_TZ)
    )
    return EvidenceGuard(
        max_lag_hours=max_lag_hours,
        expected_period=expected_period,
        now=now_dt,
    ).check(source, path, max_lag_hours=max_lag_hours, expected_period=expected_period)
