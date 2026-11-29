#!/usr/bin/env python3
"""
feature_combinator.py — 声明式特征组合（科研平台灵活性核心之二）

设计意图（用户 2026-08-05 战略转向）:
- 「特征组合应当保持灵活性」：不再由单一巨型 extract_all_features 固化，
  而是用声明式 FeatureCombo 描述「选哪些基特征 + 套哪些变换 + 是否跨位」，
  运行时动态生成衍生特征集，供逻辑理论使用。
- 变换算子通过 @register_op 可插拔扩展；内置 diff/rollmean/rollstd/lag/zscore/interact。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

import pandas as pd

logger = logging.getLogger("PL5.src.research.feature_combinator")

OP_REGISTRY: dict[str, Callable] = {}


def register_op(name: str):
    def deco(fn: Callable) -> Callable:
        OP_REGISTRY[name] = fn
        return fn

    return deco


@register_op("diff")
def _op_diff(s: pd.Series, **kw):
    return s.diff(int(kw.get("periods", 1)))


@register_op("rollmean")
def _op_rollmean(s: pd.Series, **kw):
    return s.rolling(int(kw.get("window", 10)), min_periods=3).mean()


@register_op("rollstd")
def _op_rollstd(s: pd.Series, **kw):
    return s.rolling(int(kw.get("window", 10)), min_periods=3).std()


@register_op("lag")
def _op_lag(s: pd.Series, **kw):
    return s.shift(int(kw.get("periods", 1)))


@register_op("zscore")
def _op_zscore(s: pd.Series, **kw):
    w = int(kw.get("window", 30))
    mu = s.rolling(w, min_periods=5).mean()
    sd = s.rolling(w, min_periods=5).std()
    return (s - mu) / (sd + 1e-8)


@register_op("interact")
def _op_interact(s: pd.Series, **kw):
    other = kw.get("other")
    if other is None:
        return s
    return s * other


@dataclass
class FeatureCombo:
    """声明式特征组合规格。

    base_features: 基特征列名列表（来自 FeatureEngineer.extract_all_features 输出）
    ops:           每个基特征要套用的变换列表, 元素 = {"op":..., "on":col(可选,默认该列), **params}
    cross_position: 是否启用跨位交互（预留；当前由 interact 的 other 列手动指定）
    """

    name: str
    base_features: list[str] = field(default_factory=list)
    ops: list[dict] = field(default_factory=list)
    cross_position: bool = False


def build_feature_set(base: pd.DataFrame, combo: FeatureCombo) -> pd.DataFrame:
    """按 combo 规格从 base 生成衍生特征集（与 base 同索引）。"""
    res = pd.DataFrame(index=base.index)
    if not combo.base_features:
        return res  # 空组合 -> 无特征
    for col in combo.base_features:
        if col not in base.columns:
            logger.warning("base feature 缺失, 跳过: %s", col)
            continue
        s = base[col].astype(float)
        for spec in combo.ops:
            op = OP_REGISTRY.get(spec.get("op"))
            if op is None:
                logger.warning("未知 op, 跳过: %s", spec.get("op"))
                continue
            # "on" 指定作用于哪列; 默认作用于当前列
            if spec.get("on") and spec["on"] != col:
                continue
            params = {k: v for k, v in spec.items() if k not in ("op", "on")}
            # interact 需要 other 列
            if spec.get("op") == "interact" and "other" in spec:
                other_col = spec["other"]
                params["other"] = (
                    base[other_col].astype(float) if other_col in base.columns else None
                )
            s = op(s, **params)
        res[f"{combo.name}::{col}"] = s
    return res


if __name__ == "__main__":
    print("available ops:", list(OP_REGISTRY.keys()))
