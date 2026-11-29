"""
自适应学习率控制器 (AdaptiveLRController)  V11.0

两大能力：
  A) 反馈驱动（feedback-driven）的 per-round 学习率调度
     - 预热(warmup) + 余弦衰减(cosine) + 余弦重启(cosine_restarts)
       + 下降周期(one_cycle) 等多种调度；
     - 通过 XGBoost / LightGBM 原生回调按 boosting round 实时注入；
     - 支持根据验证指标反馈的「平台期降速」(plateau reduction)。
  B) 闭环元控制器（closed-loop meta controller）
     - 每轮训练结束后记录反馈(oof 验证分 / 训练-验证 gap / 是否过拟合)；
     - 基于历史反馈自动挑选下一轮的 base_lr 与 schedule_type；
     - 反馈历史持久化到 models/adaptive_lr_state.json，跨周期持续进化。

全部方法均做故障隔离：即便底层库不可用或反馈数据异常，也不会抛出。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import math
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import numpy as np

from src.core.config import ModelConfig, get_model_config
from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

_STATE_PATH = Path(__file__).parent.parent.parent.parent / "models" / "adaptive_lr_state.json"


class LRScheduleType(str, Enum):
    COSINE = "cosine"
    WARMUP_COSINE = "warmup_cosine"
    COSINE_RESTARTS = "cosine_restarts"
    ONE_CYCLE = "one_cycle"
    STEP_DECAY = "step_decay"


@dataclass
class LRFeedbackRecord:
    cycle: str
    base_lr: float
    schedule_type: str
    oof_val_score: float
    train_val_gap: float
    overfit: bool
    n_estimators: int
    timestamp: str


def _is_transient_win_lock(exc: OSError) -> bool:
    """判定是否为 Windows 瞬态文件锁/共享冲突（可安全退避重试，非数据损坏信号）。

    覆盖三种实测出现过的 errno：
      - 2  ERROR_FILE_NOT_FOUND：并发双保存时先完成方已 os.replace 走 .tmp（O-53）
      - 5  ERROR_ACCESS_DENIED (errno=13)：防病毒 / Windows 索引服务瞬时持锁（O-57）
      - 32 ERROR_SHARING_VIOLATION：另一进程正占用该文件（2026-08-27 加固）

    这三者均属「重试即可成功」的瞬态冲突；若按静默异常告警口径上报，会以固定 ~4 条/轮
    的噪声稀释 system.log 的告警信噪比。非瞬态 OSError 仍走原告警路径，静默加固语义不变。
    """
    return getattr(exc, "winerror", None) in (2, 5, 32) or getattr(exc, "errno", None) == 13


class AdaptiveLRController:
    """反馈驱动的自适应学习率控制器。"""

    # 候选搜索空间（元控制器在其中根据反馈挑选）
    CANDIDATE_BASE_LRS = [0.05, 0.08, 0.1, 0.15, 0.2, 0.3]  # 类级可变默认按既有语义保留，待专项重构审查
    CANDIDATE_SCHEDULES = [  # 类级可变默认按既有语义保留，待专项重构审查
        LRScheduleType.WARMUP_COSINE,
        LRScheduleType.COSINE,
        LRScheduleType.COSINE_RESTARTS,
        LRScheduleType.ONE_CYCLE,
    ]

    def __init__(self, model_config: ModelConfig | None = None):
        self._mc = model_config or get_model_config()
        cfg = self._mc.get_dict("adaptive_learning", {})
        self.enabled = bool(cfg.get("enabled", True))
        self.per_round_enabled = bool(cfg.get("per_round_enabled", True))
        self.auto_apply = bool(cfg.get("auto_apply", False))
        self.default_base_lr = float(
            cfg.get("base_lr", self._mc.get_float("stacking.base_config.learning_rate", 0.1))
        )
        self.default_schedule = LRScheduleType(cfg.get("schedule_type", "warmup_cosine"))
        self.min_lr = float(cfg.get("min_lr", 1e-4))
        self.warmup_ratio = float(cfg.get("warmup_ratio", 0.15))
        self.restart_count = int(cfg.get("restart_count", 1))
        self.exploration_rate = float(cfg.get("exploration_rate", 0.2))
        self.history: list[dict] = []
        self._best = None
        self._load_state()

    # ------------------------------------------------------------------
    #  持久化
    # ------------------------------------------------------------------
    def _load_state(self) -> None:
        try:
            if _STATE_PATH.exists():
                with open(_STATE_PATH, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                self.history = raw.get("feedback_history", [])
                self._best = raw.get("best", None)
                logger.info(f"[AdaptiveLR] 载入 {len(self.history)} 条学习率反馈记录")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[AdaptiveLR] 状态载入失败(忽略): {exc}")
            self.history = []
            self._best = None

    def _save_state(self) -> None:
        try:
            _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps(
                {"feedback_history": self.history[-200:], "best": self._best},
                ensure_ascii=False,
                indent=2,
            )
            # 【2026-08-22 修复】原子写：tmp + os.replace，避免崩溃/断电半截文件
            # 【2026-08-27 加固】先清理可能残留的 .tmp（上次崩溃/并发写入留下的半截文件），
            # 并对 Windows 共享冲突 WinError 32 做有限次退避重试，避免"[状态保存失败]"噪声。
            # 【2026-10-09 修复 O-53】并发双保存时，先完成 os.replace 的一方会让 .tmp 消失，
            # 后到的一方 os.replace 抛 WinError 2（文件不存在）——旧判据只认 32，导致该次
            # 保存被直接放弃（fail-open 静默丢一次状态更新）。WinError 2 时重试会重新
            # open(.tmp,"w") 再 replace，语义安全，故一并纳入退避重试。
            # 【2026-10-10 修复 O-57】10-09 周期实测再现 WinError 5（ERROR_ACCESS_DENIED，
            # errno=13）→ 旧判据 (2,32) 未覆盖，同样走「状态保存失败(忽略)」直接放弃，
            # 静默丢一次学习率反馈增量。WinError 5 在 Windows 上由防病毒/索引服务瞬时
            # 持锁引起，与 32 同为瞬态共享冲突，重试语义等价安全，故纳入同一退避集合。
            _tmp = str(_STATE_PATH) + ".tmp"
            try:
                if os.path.exists(_tmp):
                    os.remove(_tmp)
            except OSError as e:
                if not _is_transient_win_lock(e):
                    logger.warning(f"[adaptive_lr.py:L120] 静默异常已留痕: {e!r}")
            for _attempt in range(3):
                try:
                    with open(_tmp, "w", encoding="utf-8") as f:
                        f.write(data)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(_tmp, _STATE_PATH)
                    break
                except OSError as _e:
                    # 32=另一程序正在使用此文件；2=并发方已 replace 掉 .tmp（O-53）；
                    # 5=ERROR_ACCESS_DENIED（防病毒/索引瞬时持锁，O-57）
                    if _is_transient_win_lock(_e):
                        try:
                            if os.path.exists(_tmp):
                                os.remove(_tmp)
                        except OSError as e:
                            if not _is_transient_win_lock(e):
                                logger.warning(f"[adaptive_lr.py:L135] 静默异常已留痕: {e!r}")
                        import time as _t

                        _t.sleep(0.3 * (_attempt + 1))
                        continue
                    logger.warning(f"[AdaptiveLR] 状态保存失败(忽略): {_e}")
                    break
            else:
                logger.warning(
                    "[AdaptiveLR] 状态保存失败(忽略): WinError 32/2 重试后仍失败"
                )
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[AdaptiveLR] 状态保存失败(忽略): {exc}")

    # ------------------------------------------------------------------
    #  per-round 调度生成
    # ------------------------------------------------------------------
    def make_lr_list(
        self,
        n_rounds: int,
        base_lr: float | None = None,
        schedule_type: LRScheduleType | None = None,
    ) -> list[float]:
        """生成长度为 n_rounds 的 per-round 学习率列表。"""
        if n_rounds <= 0:
            return []
        base_lr = base_lr or self.default_base_lr
        st = schedule_type or self.default_schedule
        warmup = max(1, int(n_rounds * self.warmup_ratio))
        out: list[float] = []

        if st == LRScheduleType.WARMUP_COSINE:
            for i in range(n_rounds):
                if i < warmup:
                    lr = base_lr * (0.1 + 0.9 * (i + 1) / max(1, warmup))
                else:
                    prog = (i - warmup) / max(1, (n_rounds - warmup - 1))
                    lr = self.min_lr + 0.5 * (base_lr - self.min_lr) * (
                        1 + math.cos(math.pi * prog)
                    )
                out.append(max(self.min_lr, lr))
        elif st == LRScheduleType.COSINE:
            for i in range(n_rounds):
                prog = i / max(1, n_rounds - 1)
                lr = self.min_lr + 0.5 * (base_lr - self.min_lr) * (1 + math.cos(math.pi * prog))
                out.append(max(self.min_lr, lr))
        elif st == LRScheduleType.COSINE_RESTARTS:
            n = max(1, self.restart_count)
            for i in range(n_rounds):
                prog = (i % (n_rounds // n)) / max(1, (n_rounds // n) - 1)
                lr = self.min_lr + 0.5 * (base_lr - self.min_lr) * (1 + math.cos(math.pi * prog))
                out.append(max(self.min_lr, lr))
        elif st == LRScheduleType.ONE_CYCLE:
            peak = base_lr * 1.0
            for i in range(n_rounds):
                prog = i / max(1, n_rounds - 1)
                if prog < 0.5:
                    lr = base_lr + (peak - base_lr) * (prog / 0.5)
                else:
                    lr = peak + (self.min_lr - peak) * ((prog - 0.5) / 0.5)
                out.append(max(self.min_lr, lr))
        else:  # STEP_DECAY
            for i in range(n_rounds):
                drop = i // max(1, (n_rounds // 4)) if n_rounds >= 4 else 0
                out.append(max(self.min_lr, base_lr * (0.5**drop)))
        return out

    def _lr_callable(self, n_rounds: int, base_lr: float, schedule_type: LRScheduleType):
        """返回一个可被 XGBoost/LightGBM 回调按 round 调用的函数（含平台期反馈降速）。"""
        lr_list = self.make_lr_list(n_rounds, base_lr, schedule_type)
        cooldown = {"counter": 0, "best": -1.0, "patience": max(3, n_rounds // 20), "factor": 0.6}

        def fn(boosting_round: int, eval_metric: float | None = None) -> float:
            idx = min(boosting_round, len(lr_list) - 1)
            lr = lr_list[idx]
            # 平台期反馈降速：若验证指标在 patience 轮内无改善，则乘性衰减
            if eval_metric is not None:
                if eval_metric > cooldown["best"]:
                    cooldown["best"] = eval_metric
                    cooldown["counter"] = 0
                else:
                    cooldown["counter"] += 1
                    if cooldown["counter"] > cooldown["patience"]:
                        lr = max(self.min_lr, lr * cooldown["factor"])
                        cooldown["counter"] = 0
            return float(lr)

        return fn

    def attach_to_clf(self, clf: Any, n_rounds: int | None = None) -> dict[str, Any]:
        """为给定 booster 生成训练 fit 关键字参数（注入自适应 LR）。

        返回 {} 表示不支持/禁用 → 调用方应回退到标量 learning_rate。
        """
        if not (self.enabled and self.per_round_enabled):
            return {}
        try:
            clf_name = type(clf).__name__.lower()
            if "xgb" in clf_name:
                import xgboost as xgb  # type: ignore

                n = int(getattr(clf, "n_estimators", n_rounds or 100))
                base_lr = float(getattr(clf, "learning_rate", self.default_base_lr))
                fn = self._lr_callable(n, base_lr, self.default_schedule)
                try:
                    cb = xgb.callback.LearningRateScheduler(fn)
                    return {"callbacks": [cb]}
                except Exception:  # 边界统一捕获全部异常（兜底）
                    # 回退：预计算列表
                    return {"learning_rates": [fn(i) for i in range(n)]}
            elif "lightgbm" in clf_name or "lgbm" in clf_name:
                import lightgbm as lgb  # type: ignore

                n = int(getattr(clf, "n_estimators", n_rounds or 100))
                base_lr = float(getattr(clf, "learning_rate", self.default_base_lr))
                fn = self._lr_callable(n, base_lr, self.default_schedule)
                return {"callbacks": [lgb.reset_parameter(learning_rate=fn)]}
            else:
                return {}
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[AdaptiveLR] attach_to_clf 失败，回退标量 LR: {exc}")
            return {}

    # ------------------------------------------------------------------
    #  闭环元控制器
    # ------------------------------------------------------------------
    def record_training_feedback(
        self,
        cycle: str,
        oof_val_score: float,
        train_val_gap: float = 0.0,
        overfit: bool = False,
        n_estimators: int = 0,
        base_lr: float | None = None,
        schedule_type: str | None = None,
    ) -> None:
        """记录一轮训练反馈（由 _fit_position_models 在每个位置训练后调用）。"""
        if not self.enabled:
            return
        rec = {
            "cycle": cycle,
            "base_lr": base_lr or self.default_base_lr,
            "schedule_type": (schedule_type or self.default_schedule.value),
            "oof_val_score": float(round(oof_val_score, 6)),
            "train_val_gap": float(round(train_val_gap, 6)),
            "overfit": bool(overfit),
            "n_estimators": int(n_estimators),
            "timestamp": __import__("datetime").datetime.now().isoformat(),
        }
        self.history.append(rec)
        if self._best is None or oof_val_score > self._best.get("oof_val_score", -1.0):
            self._best = rec
        self._save_state()
        logger.info(
            f"[AdaptiveLR] 记录反馈 cycle={cycle} oof={oof_val_score:.4f} "
            f"gap={train_val_gap:.4f} overfit={overfit}"
        )

    def recommend_next(self) -> dict[str, Any]:
        """基于历史反馈推荐下一轮的 (base_lr, schedule_type)。

        逻辑（奖励+探索的贪心 bandit）：
          - 过拟合加剧 → 降 base_lr、偏向 warmup_cosine；
          - oof 验证分停滞/下降 → 切换 schedule_type（重启/one_cycle）并适度降 lr；
          - 表现良好 → 微调保持，并按 exploration_rate 随机探索候选。
        """
        if not self.history:
            return {
                "base_lr": self.default_base_lr,
                "schedule_type": self.default_schedule.value,
                "rationale": "无历史反馈，使用默认配置",
                "explored": False,
            }

        recent = self.history[-min(5, len(self.history)) :]
        last = recent[-1]
        prev = recent[-2] if len(recent) >= 2 else last

        base_lr = float(last["base_lr"])
        sched = LRScheduleType(last["schedule_type"])

        score_trend = last["oof_val_score"] - prev["oof_val_score"]
        gap_trend = last["train_val_gap"] - prev["train_val_gap"]

        rationale_parts: list[str] = []

        if gap_trend > 0.02 or last["overfit"]:
            base_lr = max(self.CANDIDATE_BASE_LRS[0], base_lr * 0.8)
            sched = LRScheduleType.WARMUP_COSINE
            rationale_parts.append(f"过拟合/训练-验证gap上升({gap_trend:+.4f})→降lr并改用预热余弦")
        if score_trend < -0.005:
            # 表现下降：切换 schedule 并探索
            idx = self.CANDIDATE_SCHEDULES.index(sched) if sched in self.CANDIDATE_SCHEDULES else 0
            sched = self.CANDIDATE_SCHEDULES[(idx + 1) % len(self.CANDIDATE_SCHEDULES)]
            base_lr = max(self.CANDIDATE_BASE_LRS[0], base_lr * 0.9)
            rationale_parts.append(f"oof验证分下降({score_trend:+.4f})→切换调度策略")
        elif score_trend > 0.005:
            rationale_parts.append(f"oof验证分提升({score_trend:+.4f})→保持当前策略")

        # 夹到候选集合（取最近）
        base_lr = min(self.CANDIDATE_BASE_LRS, key=lambda v: abs(v - base_lr))

        # 探索：以一定概率随机选一个候选组合
        explored = False
        if np.random.rand() < self.exploration_rate:
            base_lr = float(
                self.CANDIDATE_BASE_LRS[int(np.random.randint(0, len(self.CANDIDATE_BASE_LRS)))]
            )
            sched = self.CANDIDATE_SCHEDULES[
                int(np.random.randint(0, len(self.CANDIDATE_SCHEDULES)))
            ]
            explored = True
            rationale_parts.append("探索性随机采样候选")

        if not rationale_parts:
            rationale_parts.append("指标平稳，维持当前策略")

        return {
            "base_lr": float(base_lr),
            "schedule_type": sched.value,
            "rationale": "; ".join(rationale_parts),
            "explored": explored,
            "recent_oof": round(last["oof_val_score"], 4),
        }

    def apply_recommendation(
        self, recommendation: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """将推荐写入 ModelConfig（持久化），供下一轮训练读取。仅在 auto_apply 时调用。"""
        if not (self.enabled and self.auto_apply):
            return {"applied": False, "reason": "auto_apply 关闭"}
        rec = recommendation or self.recommend_next()
        try:
            new_lr = float(rec["base_lr"])
            self._mc.set("stacking.base_config.learning_rate", new_lr)
            self._mc.set("adaptive_learning.schedule_type", rec["schedule_type"])
            self._mc.save()
            logger.info(f"[AdaptiveLR] 已应用推荐: lr={new_lr}, schedule={rec['schedule_type']}")
            return {"applied": True, "base_lr": new_lr, "schedule_type": rec["schedule_type"]}
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[AdaptiveLR] 应用推荐失败(忽略): {exc}")
            return {"applied": False, "reason": str(exc)}
