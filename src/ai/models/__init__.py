"""模型层包初始化"""
# ARCHIVE-TAG: parasitic framework layer — 0 production references. DO NOT import from production code (src/app, src/core, src/tools, src/agents, src/research). Kept for archival only.

from .base import BaseLLM, LLMFactory
from .hf import HuggingFaceLLM
from .local import LocalLLM
from .model_manager import ModelManager, get_model_manager, reset_model_manager
from .openai import OpenAILLM

__all__ = [
    "BaseLLM",
    "HuggingFaceLLM",
    "LLMFactory",
    "LocalLLM",
    "ModelManager",
    "OpenAILLM",
    "get_model_manager",
    "reset_model_manager",
]
