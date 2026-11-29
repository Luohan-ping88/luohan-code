#!/usr/bin/env python3
"""
logic_registry.py — 可插拔「逻辑 / 理论」注册表（科研平台灵活性核心之一）

设计意图（用户 2026-08-05 战略转向）:
- 系统不再是冲命中率的生产预测器，而是研究随机性、验证假设、探索边缘的纯科研平台。
- 任何「逻辑应用」都应保持可插拔、可替换：新理论用 @register_logic 注册即可进入评测流水线，
  无需改动生产调用点。
- 逻辑函数签名: fn(history_slice, feat_slice, k) -> Dict[pos, score_10]
    - history_slice: 训练窗口内的开奖历史 (含 wan/qian/bai/shi/ge 数字列)
    - feat_slice:   与 history_slice 对齐的(可选)特征切片；无特征时为 None
    - k:            取 Top-k
    - 返回: 每个位置一个 10 维分数向量 (越大越"可能出")，不要求归一化
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

logger = logging.getLogger("PL5.src.research.logic_registry")

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

# 逻辑函数签名类型
LogicFn = Callable[[pd.DataFrame, pd.DataFrame | None, int], dict[str, np.ndarray]]


@dataclass
class LogicSpec:
    name: str
    description: str
    fn: LogicFn
    tags: list[str] = field(default_factory=list)


# 全局注册表: name -> LogicSpec
LOGIC_REGISTRY: dict[str, LogicSpec] = {}


def register_logic(name: str, description: str = "", tags: list[str] | None = None):
    """装饰器: 注册一个逻辑/理论函数。"""

    def deco(fn: LogicFn) -> LogicFn:
        if name in LOGIC_REGISTRY:
            logger.warning("logic 重名覆盖: %s", name)
        LOGIC_REGISTRY[name] = LogicSpec(name=name, description=description, fn=fn, tags=tags or [])
        logger.info("registered logic: %s (tags=%s)", name, tags)
        return fn

    return deco


def get_logic(name: str) -> LogicSpec | None:
    return LOGIC_REGISTRY.get(name)


def list_logics(
    tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
) -> list[LogicSpec]:
    """返回已注册逻辑列表。

    tags: 仅返回含任一指定标签的逻辑 (None = 不过滤)。
    exclude_tags: 排除含任一指定标签的逻辑 (None = 不排除)。
    两者可组合: 先按 tags 过滤, 再排除 exclude_tags。
    """
    specs = list(LOGIC_REGISTRY.values())
    if tags:
        specs = [s for s in specs if any(t in s.tags for t in tags)]
    if exclude_tags:
        specs = [s for s in specs if not any(t in s.tags for t in exclude_tags)]
    return specs


# ---------------------------------------------------------------------------
# 内置示例理论（同时作为基线对照，验证骨架本身可用）
# ---------------------------------------------------------------------------
@register_logic(
    "empirical_frequency",
    description="历史经验频率基线 (H0)：各 digit 出现频率直接排序。作为「无结构」对照。",
    tags=["baseline", "frequency"],
)
def empirical_frequency(history_slice, feat_slice, k=8):
    out: dict[str, np.ndarray] = {}
    for pos in POSITIONS:
        counts = history_slice[pos].value_counts().reindex(range(10)).fillna(0).values.astype(float)
        s = counts.sum()
        out[pos] = counts / s if s > 0 else np.full(10, 0.1)
    return out


@register_logic(
    "recency_weighted_frequency",
    description="近因加权频率理论：越近的开奖对频率贡献越大（权重线性递增）。待检验的边缘假设。",
    tags=["theory", "recency"],
)
def recency_weighted_frequency(history_slice, feat_slice, k=8):
    out: dict[str, np.ndarray] = {}
    n = len(history_slice)
    if n == 0:
        return {p: np.full(10, 0.1) for p in POSITIONS}
    w = np.linspace(0.5, 1.5, n)  # 越近权重越大
    arr = history_slice[POSITIONS].values  # (n,5)
    for j, pos in enumerate(POSITIONS):
        score = np.zeros(10, dtype=float)
        col = arr[:, j].astype(int)
        for d in range(10):
            mask = col == d
            score[d] = float(w[mask].sum()) if mask.any() else 0.0
        s = score.sum()
        out[pos] = score / s if s > 0 else np.full(10, 0.1)
    return out


if __name__ == "__main__":
    for spec in list_logics():
        print(f"- {spec.name}: {spec.description}  tags={spec.tags}")
