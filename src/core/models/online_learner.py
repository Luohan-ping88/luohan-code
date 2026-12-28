"""P3 在线学习层：SGD 逐期 partial_fit（延迟标签 + 指数遗忘 + 冷启动观测）。

设计依据：《深度学习能力加强设计》§3 P3。约束：

- 标签延迟 1 期：第 t 期只能在上游实际开奖到达后更新；
- 指数遗忘：``sample_weight`` 半衰期可配（默认 300 期）；
- 冷启动：样本 < ``cold_start_n`` 时只记录不参与融合；
- 影子：本模块只产出概率与状态，是否进入生产由门控/影子裁决。

不引入新依赖（sklearn ``SGDClassifier`` 已是生产依赖）。
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from src.core.utils.time_utils import now_utc8

N_DIGITS = 10


@dataclass
class OnlineState:
    n_seen: int = 0
    n_updates: int = 0
    last_period: int | None = None
    cold_start_n: int = 500
    history: list[float] = field(default_factory=list)

    @property
    def active(self) -> bool:
        """样本量达到冷启动门槛后才允许参与融合。"""
        return self.n_seen >= self.cold_start_n

    def as_dict(self) -> dict[str, Any]:
        return {
            "n_seen": self.n_seen,
            "n_updates": self.n_updates,
            "last_period": self.last_period,
            "cold_start_n": self.cold_start_n,
            "active": self.active,
            "history_tail": self.history[-10:],
        }


class OnlineDigitLearner:
    """逐位置在线线性模型（SGD logistic，延迟标签，指数遗忘）。"""

    def __init__(
        self,
        *,
        seed: int = 0,
        half_life: float = 300.0,
        cold_start_n: int = 500,
        learning_rate: float = 0.01,
    ) -> None:
        from sklearn.linear_model import SGDClassifier

        self.model = SGDClassifier(
            loss="log_loss",
            penalty="l2",
            alpha=1e-4,
            learning_rate="constant",
            eta0=learning_rate,
            random_state=seed,
        )
        self.half_life = float(half_life)
        self.state = OnlineState(cold_start_n=int(cold_start_n))
        self._classes = np.arange(N_DIGITS)

    # -- 观测 / 更新 ------------------------------------------------------

    def observe(self, x: Sequence[float], *, period: int | None = None) -> np.ndarray | None:
        """记录一条特征向量（预测用）；冷启动期返回 None（不参与融合）。"""
        self.state.n_seen += 1
        if period is not None:
            self.state.last_period = int(period)
        if not self.state.active:
            return None
        return self.predict_proba(x)

    def update(
        self,
        X: Sequence[Sequence[float]],
        y: Sequence[int],
        *,
        periods: Sequence[int] | None = None,
    ) -> dict[str, Any]:
        """用（延迟到达的）标签更新；指数遗忘权重按最新样本为 1.0。"""
        X = np.asarray(X, dtype=float)
        y = np.asarray(y, dtype=int)
        if X.size == 0 or y.size == 0 or len(X) != len(y):
            return {"updated": 0, "reason": "empty"}
        n = len(y)
        idx = np.arange(n)
        # 最新样本权重 1.0，向前按半衰期衰减
        weights = np.power(0.5, (n - 1 - idx) / max(self.half_life, 1.0))
        try:
            self.model.partial_fit(X, y, classes=self._classes, sample_weight=weights)
        except (ValueError, RuntimeError) as e:
            return {"updated": 0, "reason": f"error:{e}"}
        self.state.n_updates += 1
        if periods:
            self.state.last_period = int(max(periods))
        self.state.history.append(float(np.mean(weights)))
        return {
            "updated": int(n),
            "n_updates": self.state.n_updates,
            "mean_weight": round(float(np.mean(weights)), 6),
        }

    def predict_proba(self, x: Sequence[float]) -> np.ndarray:
        X = np.asarray(x, dtype=float).reshape(1, -1)
        try:
            proba = self.model.predict_proba(X)[0]
            classes = list(self.model.classes_)
        except Exception:  # 未拟合/维度不符：均匀兜底（诚实无信号）
            return np.full(N_DIGITS, 1.0 / N_DIGITS)
        full = np.zeros(N_DIGITS)
        for j, c in enumerate(classes):
            if 0 <= int(c) < N_DIGITS:
                full[int(c)] = proba[j]
        s = full.sum()
        return full / s if s > 0 else np.full(N_DIGITS, 1.0 / N_DIGITS)

    # -- 持久化 ----------------------------------------------------------

    def state_dict(self) -> dict[str, Any]:
        return {
            "schema": "pl5.online_learner/1.0",
            "updated_at": now_utc8().isoformat(),
            "half_life": self.half_life,
            "state": self.state.as_dict(),
        }

    def save_state(self, path: Path | str) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(self.state_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return p


def decay_weight(age: int, half_life: float) -> float:
    """指数遗忘权重（age=0 为最新）。"""
    return math.pow(0.5, max(int(age), 0) / max(float(half_life), 1.0))


__all__ = ["OnlineDigitLearner", "OnlineState", "decay_weight"]
