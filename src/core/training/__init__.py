"""
训练优化器模块 - 智能训练优化系统

提供学习率调度、早停机制和训练优化功能
"""

from .early_stopping import (
    AdaptiveEarlyStopping,
    EarlyStopping,
    EarlyStoppingConfig,
    EarlyStoppingMode,
    EarlyStoppingState,
    EarlyStoppingStatus,
)
from .lr_scheduler import (
    BaseLRScheduler,
    CosineAnnealingConfig,
    CosineAnnealingScheduler,
    ExponentialLRConfig,
    ExponentialLRScheduler,
    LRSchedulerConfig,
    LRSchedulerType,
    ReduceLROnPlateauConfig,
    ReduceLROnPlateauScheduler,
    StepLRConfig,
    StepLRScheduler,
    create_lr_scheduler,
)
from .optimizer import (
    OptimizerStatus,
    ResourceUsage,
    TrainingMetrics,
    TrainingOptimizer,
    TrainingOptimizerConfig,
)

__all__ = [
    # 学习率调度器
    "LRSchedulerType",
    "LRSchedulerConfig",
    "CosineAnnealingConfig",
    "ReduceLROnPlateauConfig",
    "StepLRConfig",
    "ExponentialLRConfig",
    "BaseLRScheduler",
    "CosineAnnealingScheduler",
    "ReduceLROnPlateauScheduler",
    "StepLRScheduler",
    "ExponentialLRScheduler",
    "create_lr_scheduler",
    # 早停机制
    "EarlyStoppingMode",
    "EarlyStoppingStatus",
    "EarlyStoppingConfig",
    "EarlyStoppingState",
    "EarlyStopping",
    "AdaptiveEarlyStopping",
    # 训练优化器
    "OptimizerStatus",
    "TrainingMetrics",
    "ResourceUsage",
    "TrainingOptimizerConfig",
    "TrainingOptimizer",
]
