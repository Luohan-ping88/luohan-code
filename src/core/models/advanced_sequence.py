"""高级时序模型模块 - 兼容再导出（实现已拆分至 src/core/models/sequence/）。"""
from src.core.models.sequence import (
    BayesianStructuralTimeSeries,
    HiddenMarkovModel,
    MultivariateCopula,
    inv_gamma_sample,
)

__all__ = [
    "BayesianStructuralTimeSeries",
    "HiddenMarkovModel",
    "MultivariateCopula",
    "inv_gamma_sample",
]
