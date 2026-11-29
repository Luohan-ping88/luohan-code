"""Agent层包初始化"""
# ARCHIVE-TAG: parasitic framework layer — 0 production references. DO NOT import from production code (src/app, src/core, src/tools, src/agents, src/research). Kept for archival only.

from .agent_orchestrator import AgentOrchestrator
from .base import AgentFactory, BaseAgent
from .conversation_agent import ConversationAgent
from .react import ReactAgent
from .tool_calling import ToolCallingAgent

__all__ = [
    "AgentFactory",
    "AgentOrchestrator",
    "BaseAgent",
    "ConversationAgent",
    "ReactAgent",
    "ToolCallingAgent",
]
