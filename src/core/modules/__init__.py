"""
模块化解耦系统
包含模块注册中心、动态加载器、组合生成器和A/B测试框架
"""

from .ab_test import (
    ABTestFramework,
    Experiment,
    ExperimentResult,
    ExperimentStatus,
    MetricValue,
    Variant,
    get_global_ab_framework,
)
from .composer import (
    Dependency,
    DependencyType,
    ModuleCombination,
    ModuleComposer,
    get_global_composer,
)
from .loader import LoadedModule, ModuleLoader, get_global_loader
from .registry import ModuleMetadata, ModuleRegistry, ModuleStatus, get_global_registry

__all__ = [
    "ABTestFramework",
    "Dependency",
    "DependencyType",
    "Experiment",
    "ExperimentResult",
    "ExperimentStatus",
    "LoadedModule",
    "MetricValue",
    "ModuleCombination",
    "ModuleComposer",
    "ModuleLoader",
    "ModuleMetadata",
    "ModuleRegistry",
    "ModuleStatus",
    "Variant",
    "get_global_ab_framework",
    "get_global_composer",
    "get_global_loader",
    "get_global_registry",
]

__version__ = "1.0.0"
