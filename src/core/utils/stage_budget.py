"""日循环阶段预算与心跳（SDD P2-1：让「日循环时长」从不可控变成可配置 + 可观测）。

## 为什么需要它

2026-12-21 的实跑日志显示：整轮 12,479 s（3.47 h），其中被测阶段的时间黑洞是

* 动态特征验证：8 个候选 × 约 12 min = **96 min**，全程只有每 12 min 一条「验证完成」，
  中间没有任何阶段心跳，外部只能靠日志最后一行判断"是不是卡死了"；
* 策略评估：`target_duration_minutes=45` 是**硬编码字面量**（两处调用点各写一次），
  想调整必须改代码，且「45 分钟」是软约束（只在第二阶段前判断剩余时间）。

本模块把这两件事收口成单一数据源：

1. ``config/scheduler_config_v8.json::stage_budgets`` —— 每个阶段的目标/上限/心跳间隔；
2. :class:`StageBudget` —— 统一的 elapsed/remaining/over_budget/heartbeat 接口，
   心跳节流写 ``models/stage_budget_state.json``（原子写），供守护与报告读取。

**默认值刻意保持现行行为**（evaluation 45 min / test_window 30、特征验证不截断），
所以接入后不会改变今晚的跑法；但任何一个数现在都能在配置里改，超预算会在
状态文件与日志里显式留痕，而不是"静默长跑"。

## 边界

* 预算是**软约束**：``should_stop()`` 只在调用方显式检查时才生效。特征验证用它做
  "截断剩余候选"，这只是少验证几个候选，不影响已有结论（择优仍基于已完成的候选）。
* 心跳失败不得影响主流程：写盘异常只降级为一条 WARNING（主链不因观测失败而中断）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = ROOT / "config" / "scheduler_config_v8.json"
STATE_PATH = ROOT / "models" / "stage_budget_state.json"

# 默认值 = 现行生产行为（接入本模块前后跑法一致），可被配置逐键覆盖。
DEFAULTS: dict[str, dict[str, Any]] = {
    "evaluation": {
        "target_minutes": 45,
        "max_minutes": 90,
        "test_window": 30,
        "heartbeat_every_s": 300,
    },
    "strategy_optimization": {
        "target_minutes": 30,
        "max_minutes": 60,
        "test_window": 30,
        "heartbeat_every_s": 300,
    },
    "feature_experiments": {
        "target_minutes": 120,
        "max_minutes": 180,
        "heartbeat_every_s": 300,
    },
}


def load_stage_budgets(config: dict | None = None) -> dict[str, dict[str, Any]]:
    """合并「内置默认 → 配置文件 → 调用方传入的调度配置」。"""
    merged = {k: dict(v) for k, v in DEFAULTS.items()}
    file_cfg: dict = {}
    if config is None:
        try:
            file_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning(f"[阶段预算] 配置读取失败(用内置默认): {exc}")
            file_cfg = {}
    else:
        file_cfg = config
    section = file_cfg.get("stage_budgets") if isinstance(file_cfg, dict) else None
    if isinstance(section, dict):
        for name, values in section.items():
            if isinstance(values, dict):
                merged.setdefault(name, {}).update(values)
    return merged


class StageBudget:
    """单个阶段的预算与心跳（wall-clock，UTC+8 便于与生产日志对齐）。"""

    def __init__(self, stage: str, cfg: dict[str, Any] | None = None) -> None:
        merged = load_stage_budgets(cfg).get(stage, {})
        self.stage = str(stage)
        self.target_minutes = float(merged.get("target_minutes", 0) or 0)
        self.max_minutes = float(merged.get("max_minutes", 0) or 0)
        self.test_window = merged.get("test_window")
        self.heartbeat_every_s = float(merged.get("heartbeat_every_s", 300) or 300)
        self.started_at = now_utc8()
        self._t0 = time.monotonic()
        self._last_beat = 0.0
        self.beats = 0

    # ── 时间轴 ────────────────────────────────────────────────────────────
    @property
    def elapsed_minutes(self) -> float:
        return (time.monotonic() - self._t0) / 60.0

    @property
    def remaining_minutes(self) -> float:
        return self.target_minutes - self.elapsed_minutes

    @property
    def over_budget(self) -> bool:
        return bool(self.target_minutes) and self.elapsed_minutes > self.target_minutes

    @property
    def over_hard_cap(self) -> bool:
        return bool(self.max_minutes) and self.elapsed_minutes > self.max_minutes

    def should_stop(self) -> bool:
        """硬上限已到 —— 调用方据此截断剩余工作（默认不截断：max 远大于实测）。"""
        return self.over_hard_cap

    # ── 心跳 ──────────────────────────────────────────────────────────────
    def heartbeat(self, phase: str, *, force: bool = False, **extra: Any) -> bool:
        """按 ``heartbeat_every_s`` 节流地打一条 INFO 并落状态文件；返回是否真的写了。"""
        now = time.monotonic()
        if not force and (now - self._last_beat) < self.heartbeat_every_s:
            return False
        self._last_beat = now
        self.beats += 1
        elapsed = self.elapsed_minutes
        pct = (elapsed / self.target_minutes * 100.0) if self.target_minutes else 0.0
        logger.info(
            "[阶段心跳] stage=%s phase=%s elapsed=%.1fmin target=%.1fmin (%.0f%%)%s",
            self.stage,
            phase,
            elapsed,
            self.target_minutes,
            pct,
            " OVER-BUDGET" if self.over_budget else "",
        )
        self._persist(phase, extra)
        return True

    def finish(self, status: str = "done", **extra: Any) -> dict:
        """收尾：落状态并返回汇总（供任务处理器写台账/日志）。"""
        elapsed = self.elapsed_minutes
        summary = {
            "stage": self.stage,
            "status": status,
            "elapsed_minutes": round(elapsed, 2),
            "target_minutes": self.target_minutes,
            "max_minutes": self.max_minutes,
            "over_budget": self.over_budget,
            "beats": self.beats,
            "finished_at": now_utc8().isoformat(),
            **extra,
        }
        logger.info(
            "[阶段预算] stage=%s status=%s elapsed=%.2fmin target=%.1f min over_budget=%s",
            self.stage,
            status,
            elapsed,
            self.target_minutes,
            self.over_budget,
        )
        self._persist(status, extra, extra_state=summary)
        return summary

    # ── 内部 ──────────────────────────────────────────────────────────────
    def _persist(self, phase: str, extra: dict, extra_state: dict | None = None) -> None:
        state = extra_state or {
            "stage": self.stage,
            "phase": phase,
            "elapsed_minutes": round(self.elapsed_minutes, 2),
            "target_minutes": self.target_minutes,
            "over_budget": self.over_budget,
            "started_at": self.started_at.isoformat(),
            "updated_at": now_utc8().isoformat(),
            **extra,
        }
        try:
            prev: dict = {}
            if STATE_PATH.exists():
                raw = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    prev = raw
            prev[self.stage] = state
            atomic_write_json(STATE_PATH, prev)
        except Exception as exc:  # 观测失败不得中断主链
            logger.warning(f"[阶段预算] 状态写盘失败(已降级): {exc}")


def run_evaluation_with_budget(
    stage: str,
    config: dict | None,
    evaluate: Any,
) -> tuple["StageBudget", Any]:
    """按阶段预算调用策略评估器，返回 ``(budget, 评估结果)``。

    收口了原先散在两处调用点的硬编码（``test_window=30, target_duration_minutes=45/30``），
    并在结束时落阶段状态（``models/stage_budget_state.json``）。
    """
    budget = StageBudget(stage, config)
    logger.info(
        "[阶段预算] stage=%s target=%.0fmin max=%.0fmin test_window=%s",
        stage,
        budget.target_minutes,
        budget.max_minutes,
        budget.test_window,
    )
    t0 = time.monotonic()
    try:
        return budget, evaluate(
            test_window=int(budget.test_window or 30),
            target_duration_minutes=int(budget.target_minutes or 30),
        )
    finally:
        budget.finish("done", elapsed_hours=round((time.monotonic() - t0) / 3600.0, 3))


__all__ = ["DEFAULTS", "StageBudget", "load_stage_budgets", "run_evaluation_with_budget"]
