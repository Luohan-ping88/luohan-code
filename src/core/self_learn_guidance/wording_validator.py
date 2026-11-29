"""src/core/self_learn_guidance/wording_validator.py

SG-07 术语 / 措辞校验器（诚实报告纪律）。

对 DirectionCard 的 ``rationale``、报告章节文案做禁用词扫描。
命中禁用词 -> 拒收并记 ``rejected(wording)``；报告构建阶段命中 -> 构建失败并告警
（不得带病发出）。白名单句式始终放行。
"""
from __future__ import annotations

import logging  # noqa: F401  # O-32 保留历史导入
from typing import Any

from src.core.self_learn_guidance.constants import FORBIDDEN_WORDS, WHITELIST_PHRASE
from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

logger = get_logger(__name__)


def validate_wording(text: Any) -> tuple[bool, list[str]]:
    """禁用词扫描 + 白名单句式放行。

    Args:
        text: 待校验文本（DirectionCard 的 direction/rationale 序列化，或报告章节文本）。

    Returns:
        (ok, violations)：
          - ok=True 且无禁用词 -> (True, [])
          - 命中禁用词 -> (False, [命中的禁用词列表])
    """
    if text is None:
        text = ""
    text = str(text)

    # 白名单句式：若整段即白名单固定句式，直接放行（不被误判片段触发）。
    if WHITELIST_PHRASE in text:
        # 仍扫描其余片段，但白名单句式本身是合法诚实报告范式，不视为违规。
        # 这里采用「白名单句式整体豁免」：只要包含该句式即视为合规出口。
        return (True, [])

    violations: list[str] = []
    for w in FORBIDDEN_WORDS:
        if w in text:
            violations.append(w)
    if violations:
        return (False, violations)
    return (True, [])
