"""
多级缓存系统 V1.0
支持内存缓存、磁盘缓存和分布式缓存
优化缓存命中率，减少重复计算
"""

from .feature_cache import FeatureCacheManager
from .multi_level_cache import (
    CacheLevel,
    CacheStrategy,
    MultiLevelCache,
    get_global_cache,
    reset_global_cache,
)

__all__ = [
    "CacheLevel",
    "CacheStrategy",
    "FeatureCacheManager",
    "MultiLevelCache",
    "get_global_cache",
    "reset_global_cache",
]
