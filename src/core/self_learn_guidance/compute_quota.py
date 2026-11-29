"""src/core/self_learn_guidance/compute_quota.py

【LBSC M1 2026-10-17】三桶算力配额（SDD §4.3 / §4.1 ``cost_quota``）
=====================================================================

治什么
------
既有 :class:`guidance_bridge.BudgetGuard` 是**总量式**（单周期 RSSΔ≤80MB、时长Δ≤8min），
超限即**整体降级 L0** —— 算力紧张时「验证」与「供给」被同时牺牲；而验证侧 pytest
实测 >900s 跑不完（O-82，健康分 0/100 连续 9 轮），**正确性边界本身失能**。

三桶设计（SDD §4.3）：
  - ``perception`` 感知（漂移扫描/结构突变/观察族）—— 可压缩（漂移期降采样，须留
    ``INCONCLUSIVE_LOW_POWER`` 功率注记）；
  - ``supply`` 供给（偏置计算/训练侧注入/配额记账）—— 可压缩（漂移期主动下调，
    优先保保守动作）；
  - ``verify`` 验证（契约/门控可达性/零变更回归）—— **不可压缩（硬配额）**。

裁决规则（SDD §4.3 规则 1/3）：
  1. verify 桶独立且回流不占：供给动作不得挤占验证配额；
  2. verify **或** supply 超限 → 本周期供给动作**整体降 L0_OBSERVE**（宁可不出手，
     不可让「跑不完的验证」给未验证的供给背书）；
  3. 漂移等级 → 配额再分配：severe 时 supply 下调、perception 降采样、verify 不变。

M1 边界
------
本模块是**纯函数 + 账本追加**，不做任何进程内测量（无 psutil 采样、无主链接线）；
``used`` 由调用方显式传入（M1 测试注入 / M2 接线后由主链计时器喂入）。账本
``logs/lbsc_quota_ledger.jsonl`` 只追加不覆写，路径常量以 ``_PATH`` 结尾并已在
``tests/conftest.py:ISOLATION_TARGET_MODULES`` 登记（O-8 生产零写入哨兵可反射隔离）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.self_learn_guidance.supply_contract import (
    LBS_DRIFT_LEVELS,
    LBS_REASON_CODES,
)

# ---------------------------------------------------------------------------
# 桶定义与默认配额（真源；config/scheduler_config_v8.json 的 lateral_supply.quota
# 可覆盖，缺失键由 merge_quota_limits 回落默认值）
# ---------------------------------------------------------------------------
LBS_QUOTA_BUCKETS: tuple[str, ...] = ("perception", "supply", "verify")
LBS_VERIFY_BUCKET: str = "verify"  # 不可压缩桶（硬配额）

LBS_DEFAULT_QUOTA: dict[str, dict[str, float]] = {
    "perception": {"mem_mb": 40.0, "duration_s": 300.0},
    "supply": {"mem_mb": 30.0, "duration_s": 180.0},
    "verify": {"mem_mb": 40.0, "duration_s": 600.0},
}

# 桶内允许的计量键（超集即配置错误 -> merge 时丢弃并告警，见 merge_quota_limits）
LBS_QUOTA_METRIC_KEYS: tuple[str, ...] = ("mem_mb", "duration_s")

# ---------------------------------------------------------------------------
# 漂移等级 → 配额再分配（SDD §4.3 规则 2；数值为**乘子**，1.0 = 不变）
# ⛔ verify 桶**任何等级都不缩**：这是「正确性边界」的硬配额语义。
# ---------------------------------------------------------------------------
LBS_SUPPLY_SCALE: dict[str, float] = {"stable": 1.0, "mild": 0.8, "severe": 0.6}
LBS_PERCEPTION_SCALE: dict[str, float] = {"stable": 1.0, "mild": 1.0, "severe": 0.5}
LBS_VERIFY_SCALE: float = 1.0  # 恒定，禁改（守卫测试断言）

# severe 感知降采样的功率注记（对齐 OC/门控既有措辞，禁自由文本变体）
LBS_POWER_NOTE_DOWNSAMPLE: str = "INCONCLUSIVE_LOW_POWER"

# 账本路径（命名以 _PATH 结尾 + conftest ISOLATION_TARGET_MODULES 已登记）
LBS_QUOTA_LEDGER_PATH: Path = (
    Path(__file__).resolve().parents[3] / "logs" / "lbsc_quota_ledger.jsonl"
)


def default_quota() -> dict[str, dict[str, float]]:
    """默认配额的**深拷贝**（避免调用方原地改坏模块级真源）。"""
    return {b: dict(LBS_DEFAULT_QUOTA[b]) for b in LBS_QUOTA_BUCKETS}


def merge_quota_limits(partial: Any) -> dict[str, dict[str, float]]:
    """把配置里的 ``lateral_supply.quota`` 合并到默认值上。

    只接受 ``{bucket: {metric: number}}`` 形态；未知桶 / 未知计量键 / 非数值一律
    丢弃并由调用方告警（返回值里的 ``dropped`` 记录被丢的键，供留痕）。
    """
    out = default_quota()
    dropped: list[str] = []
    if not isinstance(partial, dict):
        return out
    for bucket, metrics in partial.items():
        if bucket not in LBS_QUOTA_BUCKETS:
            dropped.append(str(bucket))
            continue
        if not isinstance(metrics, dict):
            dropped.append(str(bucket))
            continue
        for key, val in metrics.items():
            if key not in LBS_QUOTA_METRIC_KEYS:
                dropped.append("%s.%s" % (bucket, key))
                continue
            try:
                num = float(val)
            except (TypeError, ValueError):
                dropped.append("%s.%s" % (bucket, key))
                continue
            if num <= 0:
                dropped.append("%s.%s" % (bucket, key))
                continue
            out[bucket][key] = num
    out["__dropped__"] = dropped  # type: ignore[assignment]
    return out


def allocate_quota(
    limits: dict[str, dict[str, float]] | None,
    drift_level: str,
) -> dict[str, Any]:
    """按漂移等级再分配三桶配额（纯函数）。

    Args:
        limits: 基线配额（缺省用 :data:`LBS_DEFAULT_QUOTA`）。
        drift_level: 须在 :data:`LBS_DRIFT_LEVELS` 内；未知等级属编程错误 ->
            ``ValueError``（调用方控制器已先行校验并留痕 DRIFT_LEVEL_UNKNOWN）。

    Returns:
        ``{"limits", "reallocation", "perception_downsampled", "power_note"}``。
        ⛔ ``verify`` 桶恒不缩（硬配额）。
    """
    level = str(drift_level)
    if level not in LBS_DRIFT_LEVELS:
        raise ValueError(
            "未知漂移等级 %r（允许: %s）" % (level, LBS_DRIFT_LEVELS)
        )
    base = limits or default_quota()
    s_scale = float(LBS_SUPPLY_SCALE.get(level, 1.0))
    p_scale = float(LBS_PERCEPTION_SCALE.get(level, 1.0))

    out: dict[str, dict[str, float]] = {}
    for bucket in LBS_QUOTA_BUCKETS:
        src = base.get(bucket) or {}
        if bucket == "supply":
            scale = s_scale
        elif bucket == "perception":
            scale = p_scale
        else:
            scale = LBS_VERIFY_SCALE  # 硬配额：恒 1.0
        out[bucket] = {
            key: round(float(src.get(key, 0.0)) * scale, 6)
            for key in LBS_QUOTA_METRIC_KEYS
        }

    downsampled = p_scale < 1.0
    return {
        "limits": out,
        "reallocation": {
            "supply_scale": s_scale,
            "perception_scale": p_scale,
            "verify_scale": LBS_VERIFY_SCALE,
        },
        "perception_downsampled": downsampled,
        "power_note": LBS_POWER_NOTE_DOWNSAMPLE if downsampled else None,
    }


def check_quota(
    used: dict[str, dict[str, float]] | None,
    allocated: dict[str, dict[str, float]],
) -> dict[str, Any]:
    """三桶实耗 vs 配额的越限裁决（纯函数）。

    裁决规则（SDD §4.3 规则 1/3）：
      - ``verify`` 超限 **或** ``supply`` 超限 → ``degrade_supply_to_l0=True``；
      - ``perception`` 超限只留痕（感知超限不惩罚供给，但要在账本可见）。

    ``used`` 缺桶/缺键按 0 处理（未测量 ≠ 超限；M1 影子期通常无实测）。
    """
    verdict: dict[str, Any] = {
        "per_bucket": {},
        "verify_overrun": False,
        "supply_overrun": False,
        "perception_overrun": False,
        "degrade_supply_to_l0": False,
        "reason_codes": [],
    }
    used = used or {}
    for bucket in LBS_QUOTA_BUCKETS:
        lim = allocated.get(bucket) or {}
        us = used.get(bucket) or {}
        over: dict[str, Any] = {}
        for key in LBS_QUOTA_METRIC_KEYS:
            limit_v = float(lim.get(key, 0.0) or 0.0)
            used_v = float(us.get(key, 0.0) or 0.0)
            if limit_v > 0 and used_v > limit_v:
                over[key] = {
                    "limit": limit_v,
                    "used": used_v,
                    "over_by": round(used_v - limit_v, 6),
                }
        verdict["per_bucket"][bucket] = over
        if over and bucket == "verify":
            verdict["verify_overrun"] = True
        elif over and bucket == "supply":
            verdict["supply_overrun"] = True
        elif over and bucket == "perception":
            verdict["perception_overrun"] = True

    if verdict["verify_overrun"] or verdict["supply_overrun"]:
        verdict["degrade_supply_to_l0"] = True
        if verdict["verify_overrun"]:
            verdict["reason_codes"].append("QUOTA_VERIFY_OVERRUN")
        if verdict["supply_overrun"]:
            verdict["reason_codes"].append("QUOTA_SUPPLY_OVERRUN")
        verdict["reason_codes"].append("QUOTA_DEGRADED_TO_L0")
    for code in verdict["reason_codes"]:
        if code not in LBS_REASON_CODES:  # pragma: no cover - 词表守卫（防手滑）
            raise ValueError("配额裁决码不在供给域封闭词表内: %r" % code)
    return verdict


def append_quota_ledger(
    record: dict[str, Any],
    path: Path | str | None = None,
) -> Path:
    """追加一行配额账本（jsonl，只追加不覆写；**不捕获异常** —— 由调用方留痕）。"""
    target = Path(path) if path else LBS_QUOTA_LEDGER_PATH
    payload = dict(record)
    payload.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    return target
