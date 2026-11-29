#!/usr/bin/env python3
"""
课程学习自适应机制模块
实现难度评估、进度追踪、自适应调整和能力测试
"""

from .adapter import (
    AdjustmentAction,
    AdjustmentRecommendation,
    CurriculumAdapter,
    LearningPath,
)
from .difficulty import (
    DifficultyEvaluator,
    DifficultyLevel,
    SampleDifficulty,
    TaskDifficulty,
)
from .progress import (
    LearningRecord,
    LearningSession,
    ProgressTracker,
    SkillMastery,
)
from .testing import (
    Certification,
    CertificationLevel,
    Test,
    TestingManager,
    TestQuestion,
    TestResult,
    TestStatus,
)

__all__ = [
    "AdjustmentAction",
    "AdjustmentRecommendation",
    "Certification",
    "CertificationLevel",
    "CurriculumAdapter",
    "DifficultyEvaluator",
    "DifficultyLevel",
    "LearningPath",
    "LearningRecord",
    "LearningSession",
    "ProgressTracker",
    "SampleDifficulty",
    "SkillMastery",
    "TaskDifficulty",
    "Test",
    "TestQuestion",
    "TestResult",
    "TestStatus",
    "TestingManager",
]
