"""AI工具系统核心类型定义

定义系统中使用的基础类型、数据结构和常量。
"""
# ARCHIVE-TAG: parasitic framework layer — 0 production references. DO NOT import from production code (src/app, src/core, src/tools, src/agents, src/research). Kept for archival only.

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, TypeVar

logger = logging.getLogger("PL5.src.ai.ai_types")

T = TypeVar("T")


class ToolCategory(Enum):
    BUILTIN = "builtin"
    PL5 = "pl5"
    API = "api"
    CUSTOM = "custom"


class LLMType(Enum):
    OPENAI = "openai"
    CLAUDE = "claude"
    LOCAL = "local"
    HUGGINGFACE = "huggingface"
    OTHER = "other"


class AgentType(Enum):
    REACT = "react"
    TOOL_CALLING = "tool_calling"
    CONVERSATION = "conversation"
    MULTI_STEP = "multi_step"


class MemoryType(Enum):
    CONVERSATION = "conversation"
    EXECUTION = "execution"
    LONG_TERM = "long_term"
    VECTOR = "vector"


class WorkflowStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    PAUSED = "paused"


@dataclass
class ToolParameter:
    name: str
    type: str
    description: str
    required: bool = True
    default: Any = None
    enum: list[Any] | None = None
    example: Any | None = None


@dataclass
class ToolInfo:
    name: str
    description: str
    parameters: list[ToolParameter]
    category: ToolCategory = ToolCategory.CUSTOM
    tags: list[str] = field(default_factory=list)
    version: str = "1.0.0"


@dataclass
class ToolResult:
    success: bool
    data: Any = None
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class LLMConfig:
    model_type: LLMType
    model_name: str
    api_key: str | None = None
    base_url: str | None = None
    temperature: float = 0.7
    max_tokens: int = 1000
    timeout: int = 30
    streaming: bool = False


@dataclass
class AgentConfig:
    agent_type: AgentType
    llm_config: LLMConfig
    max_steps: int = 10
    max_retries: int = 3
    timeout: int = 300


@dataclass
class MemoryConfig:
    memory_type: MemoryType
    max_size: int = 1000
    ttl: int | None = None
    embedding_dim: int = 1536
    storage_path: str | None = None


@dataclass
class WorkflowStep:
    name: str
    tool_name: str
    parameters: dict[str, Any] = field(default_factory=dict)
    condition: Callable[[dict[str, Any]], bool] | None = None
    condition_expr: str | None = None
    retry_count: int = 0
    retry_delay: float = 1.0
    parallel_group: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "tool_name": self.tool_name,
            "parameters": self.parameters,
            "condition_expr": self.condition_expr,
            "retry_count": self.retry_count,
            "retry_delay": self.retry_delay,
            "parallel_group": self.parallel_group,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkflowStep":
        step = cls(
            name=data["name"],
            tool_name=data["tool_name"],
            parameters=data.get("parameters", {}),
            condition_expr=data.get("condition_expr"),
            retry_count=data.get("retry_count", 0),
            retry_delay=data.get("retry_delay", 1.0),
            parallel_group=data.get("parallel_group"),
        )
        if step.condition_expr:
            step.condition = cls._compile_condition(step.condition_expr)
        return step

    @staticmethod
    def _compile_condition(expr: str) -> Callable[[dict[str, Any]], bool]:
        def condition(variables: dict[str, Any]) -> bool:
            try:
                # 改用 AST 白名单安全求值（eval 传 {} 作 globals 仍会被注入 __builtins__，不安全）
                from src.core.utils.safe_eval import safe_eval

                return bool(safe_eval(expr, variables))
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[ai_types._compile_condition] 条件编译失败(降级返回 False): {_e}")
                return False

        return condition


@dataclass
class ConversationMessage:
    role: str
    content: str
    timestamp: datetime = field(default_factory=datetime.now)
    tool_call_id: str | None = None
    tool_result: ToolResult | None = None


@dataclass
class ExecutionRecord:
    tool_name: str
    parameters: dict[str, Any]
    result: ToolResult
    timestamp: datetime = field(default_factory=datetime.now)
    execution_time: float = 0.0


ToolFunction = Callable[[dict[str, Any]], ToolResult]
ToolDecorator = Callable[[ToolFunction], ToolFunction]
JSON = dict[str, Any]
Vector = list[float]
Embedding = Vector
