"""src/core/self_learn_guidance/__init__.py

方向指导能力包初始化 + 配置读取与开关守卫（SG-04）。

本模块极轻量（仅标准库），可被任意生产模块安全 import，无副作用。
"""
from __future__ import annotations

import json
import logging  # noqa: F401  # O-32 保留历史导入
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

logger = get_logger(__name__)

# 配置节路径（相对本文件向上 3 级即项目根 / config）
_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "scheduler_config_v8.json"

DIRECTION_GUIDANCE_KEY = "direction_guidance"


@dataclass
class GuidanceConfig:
    """方向指导开关配置（SG-04 / T15）。"""

    observe_enabled: bool = True   # L0 观察全量（默认 ON）
    soft_bias_enabled: bool = False  # L1 软偏置（默认 OFF）
    hard_set_enabled: bool = False  # L2 硬覆盖（代码级恒 false）
    k5_training_enabled: bool = False  # K5 训练侧通道（默认 OFF，O1/O5）
    fallback_cards_enabled: bool = False  # 【O-7/Q-20】全拒兜底卡放行（默认 OFF，铁律优先）
    raw: dict = field(default_factory=dict)


def load_guidance_config(config_path: Any | None = None) -> GuidanceConfig:
    """读取 config/scheduler_config_v8.json 的 ``direction_guidance`` 节并做开关守卫。

    铁律（PR-O1 / §0-2）：
      - ``observe_enabled`` 默认 ``true``（L0 观察全量）。
      - ``soft_bias_enabled`` 默认 ``false``（L1 软偏置默认 OFF）。
      - ``hard_set_enabled`` 代码级恒 ``false``：配置写 ``true`` 即告警并强制回退 ``false``，
        绝不生效。

    Args:
        config_path: 可选的配置文件路径；缺省用项目内 ``scheduler_config_v8.json``。

    Returns:
        GuidanceConfig：解析后的开关配置（读取失败回退默认 L0）。
    """
    path = Path(config_path) if config_path else _CONFIG_PATH
    observe = True
    soft = False
    hard = False
    k5 = False
    fallback_cards = False
    raw: dict[str, Any] = {}
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            raw = data.get(DIRECTION_GUIDANCE_KEY, {}) or {}
            observe = bool(raw.get("observe_enabled", True))
            soft = bool(raw.get("soft_bias_enabled", False))
            hard = bool(raw.get("hard_set_enabled", False))
            k5 = bool(raw.get("k5_training_enabled", False))
            # 【O-7/Q-20】兜底卡放行默认 OFF：铁律"无双门不落地"优先。
            # 兜底卡保留 BELOW_GATE 裁决却被软偏置消费（K1 有界偏置），
            # 属"未过双门即作用生产"的潜在违约路径——需客户显式开启。
            fallback_cards = bool(raw.get("fallback_cards_enabled", False))
    except Exception as exc:  # pragma: no cover - 防御性  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[guidance] 读取 direction_guidance 配置失败(回退默认 L0): {exc}")

    # 铁律：hard_set_enabled 代码级拒绝置 true（L2 硬覆盖本期禁用）
    if hard:
        logger.warning(
            "[guidance] 检测到 hard_set_enabled=true，按铁律(PR-O1)强制回退 false："
            "L2 硬覆盖本期禁用，不允许生效。"
        )
        hard = False

    return GuidanceConfig(
        observe_enabled=observe,
        soft_bias_enabled=soft,
        hard_set_enabled=hard,
        k5_training_enabled=k5,
        fallback_cards_enabled=fallback_cards,
        raw=raw,
    )


__all__ = ["DIRECTION_GUIDANCE_KEY", "GuidanceConfig", "load_guidance_config"]
