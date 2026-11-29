"""
策略自适应器 (StrategyAdaptor)  V11.0

能力：
  - 动态策略切换：上下文感知 ε-greedy bandit，依据「漂移等级/位置/时效性」等上下文
    从候选策略中动态选择当前最合适的策略；
  - 组合优化：基于各策略近期表现，用 softmax 归一化得到组合权重，
    对多策略输出做加权融合（blend），并持久化到 models/strategy_combo_weights.json；
  - 闭环：update_performance() 记录反馈，select() 据此持续优化选择。

说明：本模块不依赖具体策略实现，只消费「策略名 → 近期得分序列」。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from src.core.config import ModelConfig, get_model_config
from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

_STATE_PATH = Path(__file__).parent.parent.parent.parent / "models" / "strategy_adaptor_state.json"
_WEIGHTS_PATH = (
    Path(__file__).parent.parent.parent.parent / "models" / "strategy_combo_weights.json"
)


@dataclass
class StrategyContext:
    drift_level: str = "stable"  # stable / mild / severe
    position: str = "all"  # wan/qian/bai/shi/ge/all
    recency: float = 1.0  # 1.0=最新, <1 表示越久
    extra: dict[str, Any] = field(default_factory=dict)


class StrategyAdaptor:
    """上下文感知策略自适应器。"""

    def __init__(self, model_config: ModelConfig | None = None):
        self._mc = model_config or get_model_config()
        cfg = self._mc.get_dict("strategy_adaptation", {})
        self.enabled = bool(cfg.get("enabled", True))
        self.epsilon = float(cfg.get("epsilon", 0.15))
        self.tau = float(cfg.get("temperature", 0.05))
        self.context_key_template = cfg.get("context_key", "{drift_level}:{position}")
        self.performance: dict[str, list[float]] = {}
        self.context_best: dict[str, str] = {}
        self.combo_weights: dict[str, float] = {}
        self.known_strategies: list[str] = list(
            cfg.get("known_strategies", ["rfe", "auto", "ensemble", "thompson", "conservative"])
        )
        self._load()

    # ------------------------------------------------------------------
    def _load(self) -> None:
        try:
            if _STATE_PATH.exists():
                with open(_STATE_PATH, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                self.performance = raw.get("performance", {})
                self.context_best = raw.get("context_best", {})
                self.known_strategies = raw.get("known_strategies", self.known_strategies)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[strategy_adaptor.py:L70] 静默异常已留痕: {e!r}")
        try:
            if _WEIGHTS_PATH.exists():
                with open(_WEIGHTS_PATH, "r", encoding="utf-8") as f:
                    self.combo_weights = json.load(f).get("weights", {})
        except Exception:  # 边界统一捕获全部异常（兜底）
            self.combo_weights = {}

    def _save(self) -> None:
        try:
            from src.core.utils.atomic_io import atomic_write_json

            _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                _STATE_PATH,
                {
                    "performance": {k: v[-200:] for k, v in self.performance.items()},
                    "context_best": self.context_best,
                    "known_strategies": self.known_strategies,
                },
                indent=2,
            )
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[StrategyAdaptor] 状态保存失败(忽略): {exc}")

    # ------------------------------------------------------------------
    def register_strategy(self, name: str) -> None:
        if name not in self.known_strategies:
            self.known_strategies.append(name)
            self._save()

    def update_performance(
        self, strategy_name: str, score: float, context: StrategyContext | None = None
    ) -> None:
        """记录某策略在一次评估中的得分（如 top-k 命中率 / 验证分）。"""
        if not self.enabled:
            return
        self.register_strategy(strategy_name)
        self.performance.setdefault(strategy_name, []).append(float(score))
        if len(self.performance[strategy_name]) > 200:
            self.performance[strategy_name] = self.performance[strategy_name][-200:]

        if context is not None:
            key = self.context_key_template.format(
                drift_level=context.drift_level, position=context.position
            )
            cur = self.context_best.get(key)
            if cur is None or score > self._mean(self.performance.get(cur, [])):
                self.context_best[key] = strategy_name
        self._save()
        self._optimize_combo_weights()

    @staticmethod
    def _mean(xs: list[float]) -> float:
        return float(np.mean(xs)) if xs else 0.0

    # ------------------------------------------------------------------
    def _optimize_combo_weights(self) -> dict[str, float]:
        """组合权重优化：对近期平均得分做 softmax 归一化。"""
        if not self.performance:
            return {}
        names = list(self.performance.keys())
        means = np.array([self._mean(v) for v in self.performance.values()], dtype=float)
        # 平移使最小值为 0，避免负分导致权重异常
        means = means - means.min() + 1e-6
        weights = np.exp(means / max(1e-6, self.tau))
        weights = weights / weights.sum()
        self.combo_weights = {n: round(float(w), 5) for n, w in zip(names, weights)}
        try:
            from src.core.utils.atomic_io import atomic_write_json

            _WEIGHTS_PATH.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                _WEIGHTS_PATH,
                {
                    "weights": self.combo_weights,
                    "updated_at": __import__("datetime").datetime.now().isoformat(),
                },
                indent=2,
            )
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[StrategyAdaptor] 组合权重保存失败(忽略): {exc}")
        return self.combo_weights

    # ------------------------------------------------------------------
    def select(self, context: StrategyContext | None = None) -> dict[str, Any]:
        """根据上下文动态选择策略，并返回当前组合权重。"""
        if not self.known_strategies:
            return {"strategy": None, "weights": {}, "explored": False}
        if not self.enabled:
            return {
                "strategy": None,
                "weights": {
                    name: round(1.0 / len(self.known_strategies), 4)
                    for name in self.known_strategies
                },
                "explored": False,
                "disabled": True,
            }
        context = context or StrategyContext()
        key = self.context_key_template.format(
            drift_level=context.drift_level, position=context.position
        )

        # ε-greedy：以 epsilon 概率探索，否则选该上下文历史最佳（回退全局最佳）
        explored = False
        if self.performance and np.random.rand() < self.epsilon:
            chosen = str(np.random.choice(self.known_strategies))
            explored = True
        else:
            chosen = self.context_best.get(key)
            if chosen is None or chosen not in self.known_strategies:
                # 回退到全局近期最佳
                best_name, best_val = None, -1e9
                for n, v in self.performance.items():
                    m = self._mean(v)
                    if m > best_val:
                        best_val, best_name = m, n
                chosen = best_name or self.known_strategies[0]

        return {
            "strategy": chosen,
            "weights": self.combo_weights
            or {n: round(1.0 / len(self.known_strategies), 4) for n in self.known_strategies},
            "explored": explored,
            "context_key": key,
        }

    def blend(
        self, outputs: dict[str, np.ndarray], context: StrategyContext | None = None
    ) -> np.ndarray | None:
        """对多个策略的输出概率做加权融合。

        outputs: {strategy_name: np.ndarray(shape=(n_classes,) 或 (n_samples, n_classes))}
        """
        if not outputs:
            return None
        weights = self.select(context)["weights"]
        acc: np.ndarray | None = None
        total_w = 0.0
        for name, out in outputs.items():
            w = weights.get(name, 0.0)
            if w <= 0:
                continue
            out = np.asarray(out, dtype=float)
            if acc is None:
                acc = out * w
            else:
                acc = acc + out * w
            total_w += w
        if acc is None or total_w == 0:
            # 无权重时等权
            for out in outputs.values():
                o = np.asarray(out, dtype=float)
                acc = o if acc is None else acc + o
            total_w = len(outputs)
        return acc / total_w
