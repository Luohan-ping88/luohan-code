"""
多智能体协调模块 - 提供智能体对齐与统一的核心功能
"""

from .alignment import (
    AlignmentGoal,
    GoalEvaluator,
    GoalPriority,
    GoalStatus,
    GoalTracker,
    Milestone,
)
from .memory import (
    LongTermMemory,
    MemoryItem,
    MemoryType,
    SharedMemorySystem,
    ShortTermMemory,
    WorkingMemory,
)
from .protocol import (
    CommunicationProtocol,
    Message,
    MessageHeader,
    MessagePriority,
    MessageQueue,
    MessageType,
)
from .voting import (
    ConflictResolver,
    DecisionAggregator,
    Vote,
    VoteStatus,
    VotingEngine,
    VotingSession,
    VotingStrategy,
)

__all__ = [
    # Protocol
    "MessageType",
    "MessagePriority",
    "MessageHeader",
    "Message",
    "MessageQueue",
    "CommunicationProtocol",
    # Memory
    "MemoryType",
    "MemoryItem",
    "ShortTermMemory",
    "LongTermMemory",
    "WorkingMemory",
    "SharedMemorySystem",
    # Alignment
    "GoalStatus",
    "GoalPriority",
    "Milestone",
    "AlignmentGoal",
    "GoalTracker",
    "GoalEvaluator",
    # Voting
    "VotingStrategy",
    "VoteStatus",
    "Vote",
    "VotingSession",
    "VotingEngine",
    "DecisionAggregator",
    "ConflictResolver",
]
