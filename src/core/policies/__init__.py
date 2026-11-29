"""
混合策略优化框架模块
策略库管理、评估、选择、融合和演化
"""

from .evaluator import (
    EvaluationResult,
    MetricType,
    ParallelEvaluator,
    PolicyRank,
)
from .evolution import (
    CrossoverMethod,
    EvolutionResult,
    GeneticAlgorithm,
    Individual,
    MutationMethod,
    SelectionMethod,
)
from .fusion import (
    FusionResult,
    FusionStrategy,
    PolicyFuser,
)
from .library import (
    PolicyLibrary,
    PolicyMetadata,
    PolicyStatus,
    get_global_library,
)
from .selector import (
    ContextAwareSelector,
    ContextFeatureExtractor,
    ContextFeatures,
    PolicyMatch,
    SelectionStrategy,
)

__all__ = [
    # library
    "PolicyStatus",
    "PolicyMetadata",
    "PolicyLibrary",
    "get_global_library",
    # evaluator
    "MetricType",
    "EvaluationResult",
    "PolicyRank",
    "ParallelEvaluator",
    # selector
    "SelectionStrategy",
    "ContextFeatures",
    "PolicyMatch",
    "ContextFeatureExtractor",
    "ContextAwareSelector",
    # fusion
    "FusionStrategy",
    "FusionResult",
    "PolicyFuser",
    # evolution
    "SelectionMethod",
    "MutationMethod",
    "CrossoverMethod",
    "Individual",
    "EvolutionResult",
    "GeneticAlgorithm",
]
