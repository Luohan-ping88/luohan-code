"""自学习系统的建议值对象与观察类别常量。

自 ``self_learning.py`` 机械迁出（大文件门禁拆分，仅搬运不改逻辑）。
``self_learning`` 继续 re-export 这些名字，对外导入路径保持不变。
"""
from __future__ import annotations

import uuid
from enum import Enum, IntEnum
from typing import Any

from src.core.utils.time_utils import now_utc8

# 【2026-08-16 重标定】Top-8 样本外命中随机基线 0.80。
_TOP8_BASELINE = 0.80

# 方向卡生产只处理这 6 类，是 OBSERVATION_CATEGORIES 的真子集。
_DIRECTION_CARD_OBSERVE_CATEGORIES: frozenset[str] = frozenset(
    {
        "short_window_break",
        "changepoint_insight",
        "polarization_state",
        "direction_arbiter",
        "regime_exploiter",
        "local_state_kinetics",
    }
)


class AlertLevel(Enum):
    NORMAL = "normal"
    WARNING = "warning"
    URGENT = "urgent"


class SuggestionPriority(IntEnum):
    URGENT = 3
    IMPORTANT = 2
    REGULAR = 1

    @property
    def label(self) -> str:
        """优先级中文标签（3=紧急 / 2=重要 / 1=常规）。"""

        return {3: "\u7d27\u6025", 2: "\u91cd\u8981", 1: "\u5e38\u89c4"}[self.value]

    @property
    def color_tag(self) -> str:
        """带 emoji 的优先级标记，用于报告文本行首。"""

        return {
            3: "[\U0001f534\u7d27\u6025]",
            2: "[\U0001f7e1\u91cd\u8981]",
            1: "[\U0001f535\u5e38\u89c4]",
        }[self.value]


class SuggestionStatus(Enum):
    PENDING = "pending"
    APPLIED = "applied"
    REJECTED = "rejected"
    EXPIRED = "expired"


class OptimizationSuggestion:
    __slots__ = (
        "category",
        "confidence_level",
        "current_value",
        "description",
        "estimated_improvement_high",
        "estimated_improvement_low",
        "estimated_improvement_mid",
        "id",
        "parameter_name",
        "priority",
        "reasoning",
        "recommended_value",
        "source_metrics",
        "status",
        "timestamp",
        "title",
        "unit",
        "value_range_max",
        "value_range_min",
    )

    def __init__(
        self,
        category: str,
        priority: SuggestionPriority,
        title: str,
        description: str,
        parameter_name: str | None = None,
        current_value: float | None = None,
        recommended_value: float | None = None,
        value_range_min: float | None = None,
        value_range_max: float | None = None,
        unit: str = "",
        estimated_improvement_low: float = 0.0,
        estimated_improvement_mid: float = 0.0,
        estimated_improvement_high: float = 0.0,
        confidence_level: float = 0.5,
        reasoning: str = "",
        source_metrics: dict[str, Any] | None = None,
    ):
        self.id = f"SUG-{uuid.uuid4().hex[:8].upper()}"
        self.timestamp = now_utc8().isoformat()
        self.category = category
        self.priority = priority
        self.status = SuggestionStatus.PENDING
        self.title = title
        self.description = description
        self.parameter_name = parameter_name
        self.current_value = current_value
        self.recommended_value = recommended_value
        self.value_range_min = value_range_min
        self.value_range_max = value_range_max
        self.unit = unit
        self.estimated_improvement_low = estimated_improvement_low
        self.estimated_improvement_mid = estimated_improvement_mid
        self.estimated_improvement_high = estimated_improvement_high
        self.confidence_level = confidence_level
        self.reasoning = reasoning
        self.source_metrics = source_metrics or {}

    def to_dict(self) -> dict[str, Any]:
        """序列化为报告用 dict；有参数建议时附 parameter 块，效果估计折算为百分比增益。"""

        d = {
            "id": self.id,
            "timestamp": self.timestamp,
            "category": self.category,
            "priority": self.priority.value,
            "priority_label": self.priority.label,
            "status": self.status.value,
            "title": self.title,
            "description": self.description,
            "confidence_level": round(self.confidence_level, 3),
            "reasoning": self.reasoning,
        }
        if self.parameter_name:
            d["parameter"] = {
                "name": self.parameter_name,
                "current_value": self.current_value,
                "recommended_value": self.recommended_value,
                "range": [self.value_range_min, self.value_range_max],
                "unit": self.unit,
            }
        d["effect_estimation"] = {
            "improvement_range": [
                round(self.estimated_improvement_low, 4),
                round(self.estimated_improvement_mid, 4),
                round(self.estimated_improvement_high, 4),
            ],
            "expected_gain_pct": round(self.estimated_improvement_mid * 100, 2),
        }
        if self.source_metrics:
            d["source_metrics"] = {
                k: round(v, 6) if isinstance(v, float) else v
                for k, v in self.source_metrics.items()
            }
        return d

    def to_display_text(self) -> str:
        """渲染为人类可读多行文本（优先级标记/标题/参数现值与建议值/理由），供邮件报告。"""

        lines = []
        lines.append(f"{self.priority.color_tag} {self.title}")
        if self.parameter_name and self.recommended_value is not None:
            range_str = ""
            if self.value_range_min is not None and self.value_range_max is not None:
                range_str = f" (\u5408\u7406\u8303\u56f4: {self.value_range_min}{self.unit} ~ {self.value_range_max}{self.unit})"
            cur_str = (
                f"{self.current_value}{self.unit}"
                if self.current_value is not None
                else "\u672a\u77e5"
            )
            lines.append(
                f"  \u53c2\u6570: {self.parameter_name} | \u5f53\u524d\u503c: {cur_str} -> "
                f"\u63a8\u8350\u503c: {self.recommended_value}{self.unit}{range_str}"
            )
        effect = f"+{self.estimated_improvement_mid*100:.1f}%"
        ci = f"[{self.estimated_improvement_low*100:.1f}%, +{self.estimated_improvement_high*100:.1f}%]"
        conf = f"\u7f6e\u4fe5\u5ea6: {self.confidence_level*100:.0f}%"
        lines.append(f"  \u9884\u4f30\u6548\u679c: {effect} (95%CI: {ci}) | {conf}")
        if self.reasoning:
            lines.append(f"  \u4f9d\u636e: {self.reasoning}")
        return "\n".join(lines)
