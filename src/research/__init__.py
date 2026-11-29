#!/usr/bin/env python3
"""src.research — PL5 纯科研平台骨架（可插拔逻辑 / 特征组合 / 实验评测 / 台账）。

详见 results/research_platform_architecture_20260805.md。
"""

# 触发生产基线/诊断逻辑注册（@register_logic 在 import 时执行）。
# 注意: production_logics 内部对重型模型(predictor_v9)采用惰性导入, 包导入保持轻量。
from src.research import production_logics
from src.research.experiment_runner import ResearchRecord, run_experiment
from src.research.feature_combinator import FeatureCombo, build_feature_set, register_op
from src.research.logic_registry import (
    LOGIC_REGISTRY,
    POSITIONS,
    LogicSpec,
    get_logic,
    list_logics,
    register_logic,
)
from src.research.research_ledger import append_record, load_ledger, summary

__all__ = [
    "LOGIC_REGISTRY",
    "POSITIONS",
    "FeatureCombo",
    "LogicSpec",
    "ResearchRecord",
    "append_record",
    "build_feature_set",
    "get_logic",
    "list_logics",
    "load_ledger",
    "production_logics",
    "register_logic",
    "register_op",
    "run_experiment",
    "summary",
]
