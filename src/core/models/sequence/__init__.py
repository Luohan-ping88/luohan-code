"""高级时序模型子包（自 advanced_sequence.py 拆出，对外接口保持不变）。"""
from src.core.models.sequence._sampling import inv_gamma_sample
from src.core.models.sequence.bsts import BayesianStructuralTimeSeries
from src.core.models.sequence.copula import MultivariateCopula
from src.core.models.sequence.hmm import HiddenMarkovModel

__all__ = [
    "BayesianStructuralTimeSeries",
    "HiddenMarkovModel",
    "MultivariateCopula",
    "inv_gamma_sample",
]
