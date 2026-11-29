"""
自适应学习与持续进化子系统 (Adaptive Self-Evolution Suite)  V11.0

包含四个相互独立、可单独使用、且全部带故障隔离的模块：
  - AdaptiveLRController : 反馈驱动的学习率动态调度（预热+余弦+反馈降速 + 闭环元选择）
  - DriftDetector        : 数据分布漂移检测（PSI / KS / KL / JS）+ 自主学习模式切换
  - StrategyAdaptor      : 上下文本地-bandit 策略动态切换 + 组合权重优化
  - ModelInterpreter     : 模型解释器（特征归因 + 决策路径追踪 + 多维分析 + HTML 报告）

以及一个编排门面：
  - SelfEvolutionEngine  : 将上述能力串成闭环，并把每轮反馈写入 telemetry 日志

设计原则（生产安全）：
  1. 每个模块都可在无副作用下单独 import / 单独测试；
  2. 所有外部调用均 try/except 包裹，任何异常都不会向上冒泡阻断日循环；
  3. 热路径（_fit_position_models）仅在 config 开关开启且 API 可用时注入，失败即回退标量 LR；
  4. 重型逻辑（解释/漂移）走小样本 + 严格边界，绝不无限耗时。
"""

from .adaptive_lr import AdaptiveLRController, LRScheduleType
from .drift_detector import DriftDetector, DriftLevel
from .engine import SelfEvolutionEngine
from .interpreter import ModelInterpreter
from .strategy_adaptor import StrategyAdaptor, StrategyContext
from .super_learning import SuperLearningCoordinator

__all__ = [
    "AdaptiveLRController",
    "DriftDetector",
    "DriftLevel",
    "LRScheduleType",
    "ModelInterpreter",
    "SelfEvolutionEngine",
    "StrategyAdaptor",
    "StrategyContext",
    "SuperLearningCoordinator",
]

__version__ = "V12.0"
