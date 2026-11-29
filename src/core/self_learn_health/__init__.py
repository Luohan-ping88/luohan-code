"""src/core/self_learn_health/__init__.py

【S4 旁路观测面】自学习健康度量包初始化 + 配置开关守卫。

设计定位（DESIGN_智能自学习子模型升级_20260926.md §1.1）：
  **全部新能力默认 OFF**，旁路只读、主链数值路径零写入；任何"依据形态自适应
  调整"的动作通道只铺位置、不供电。

极轻量约定：
  * 仅依赖标准库（外加 ``src.core.config`` 的 ``LOGS_DIR`` 常量，经 :mod:`paths`
    间接引用），可被任意生产模块安全 import，无副作用。
  * 模块级日志器 ``_LOGGER``；日志前缀 ``[self-learn-health]``。
  * 路径常量一律从 :mod:`paths` **再导出**（并登记 ``__all__``），以便
    ``tests/conftest.py::_isolate_selflearn_ledgers`` 的反射循环把
    ``src.core.self_learn_health`` 与 ``src.core.self_learn_health.paths``
    两个命名空间的落盘路径一并重定向到 tmp（测试永不写生产台账）。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 落盘路径再导出：一是供业务模块统一引用，二是让 conftest 的反射隔离
# （``attr.startswith("_") and endswith("_PATH"/"_DIR")``）也能命中包命名空间。
# 名称均已登记在本模块 ``__all__`` 中（再导出约定，非遗漏）。
from src.core.self_learn_health.paths import (
    _BUCKET_HITS_PATH,
    _GATE_REACHABILITY_PATH,
    _HEALTH_LEDGER_DIR,
    _HEALTH_SNAPSHOT_PATH,
    _MERIT_QUALITY_PATH,
    _PATTERN_SHADOW_OBSERVATIONS_PATH,
)

_LOGGER = logging.getLogger("PL5.src.core.self_learn_health")

LOG_PREFIX = "[self-learn-health]"

# 配置节键（config/scheduler_config_v8.json）
SELF_LEARN_HEALTH_KEY = "self_learn_health"

# 配置节路径（相对本文件向上 3 级即项目根 / config）
_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "scheduler_config_v8.json"

# 桶定义真源（可 diff / 可版本化，非硬编码）。
# 注意：刻意**不带**前导下划线——它是「只读配置」而非「落盘台账」，不能被
# tests/conftest.py 的 `_PATH/_DIR` 反射隔离重定向（否则注册表在测试内读不到真源）。
STATE_BUCKETS_PATH = Path(__file__).resolve().parents[3] / "config" / "self_learn_state_buckets.json"


@dataclass
class SelfLearnHealthConfig:
    """自学习健康度量开关配置（默认全 OFF，fail-closed）。

    Attributes:
        enabled: 总开关（默认 False）。
        bucket_registry_enabled: R1 状态桶注册表旁路（默认 False）。
        entropy_enabled: R1 双熵仪表（默认 False）。
        calibration_enabled: T04 ECE（默认 False）。
        stationarity_enabled: T04 多尺度非平稳（默认 False）。
        overfit_ratio_enabled: T04 过拟合比（默认 False）。
        merit_quality_enabled: R3 判别力评估（默认 True——纯只读标注，
            消费端守卫为 fail-closed 常开，不受此开关影响）。
        pattern_shadow_enabled: 离散形态影子观察位（默认 True；i.i.d. 重新定位为长期均衡基线校正基准而非硬约束，2026-09-27 客户指令解除强制关闭闸门）。
        min_periods: 指标最低样本期数（<60 期 → INFO_INSUFFICIENT）。
        entropy_window: 熵滚动窗口（期）。
        raw: 原始配置节（便于审计）。
    """

    enabled: bool = False
    bucket_registry_enabled: bool = False
    entropy_enabled: bool = False
    calibration_enabled: bool = False
    stationarity_enabled: bool = False
    overfit_ratio_enabled: bool = False
    merit_quality_enabled: bool = True
    pattern_shadow_enabled: bool = True
    min_periods: int = 60
    entropy_window: int = 20
    raw: dict = field(default_factory=dict)


def load_config(config_path: Any | None = None) -> SelfLearnHealthConfig:
    """读取 ``config/scheduler_config_v8.json`` 的 ``self_learn_health`` 节并做开关守卫。

    开关约定（2026-09-27 客户指令修订，覆盖旧四重门强制关闭口径）：
      * 读取失败或键缺失 → 回退默认（``pattern_shadow_enabled`` 默认 True，其余能力保持保守默认）。
      * i.i.d. 重新定位为**长期均衡基线校正基准**，非技术升级的硬约束闸门；
        形态影子观察位不再代码级强制关闭，配置即生效（默认开启，供自学习感知/学习）。

    Args:
        config_path: 可选配置文件路径；缺省用项目内 ``scheduler_config_v8.json``。

    Returns:
        SelfLearnHealthConfig：解析后的开关配置。
    """
    path = Path(config_path) if config_path else _CONFIG_PATH
    raw: dict[str, Any] = {}
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            section = data.get(SELF_LEARN_HEALTH_KEY, {}) or {}
            if isinstance(section, dict):
                raw = dict(section)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("%s 读取 %s 配置失败(回退默认全 OFF): %s", LOG_PREFIX, SELF_LEARN_HEALTH_KEY, exc)
        raw = {}

    def _flag(key: str, default: bool) -> bool:
        val = raw.get(key, default)
        return bool(val) if isinstance(val, (bool, int)) else default

    def _int(key: str, default: int) -> int:
        val = raw.get(key, default)
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    # 【2026-09-27 客户指令】解除强制关闭闸门：i.i.d. = 长期均衡基线校正基准（非硬约束），
    # pattern_shadow_enabled 尊重配置、默认开启，供自学习子模型感知/学习。读取失败回退默认 True。
    shadow = _flag("pattern_shadow_enabled", True)

    return SelfLearnHealthConfig(
        enabled=_flag("enabled", False),
        bucket_registry_enabled=_flag("bucket_registry_enabled", False),
        entropy_enabled=_flag("entropy_enabled", False),
        calibration_enabled=_flag("calibration_enabled", False),
        stationarity_enabled=_flag("stationarity_enabled", False),
        overfit_ratio_enabled=_flag("overfit_ratio_enabled", False),
        merit_quality_enabled=_flag("merit_quality_enabled", True),
        pattern_shadow_enabled=shadow,
        min_periods=_int("min_periods", 60),
        entropy_window=_int("entropy_window", 20),
        raw=raw,
    )


def feature_enabled(feature: str, config: SelfLearnHealthConfig | None = None) -> bool:
    """细粒度能力开关查询（总开关关闭时一律 False）。

    Args:
        feature: 能力名（``bucket_registry`` / ``entropy`` / ``calibration`` /
            ``stationarity`` / ``overfit_ratio`` / ``merit_quality`` / ``pattern_shadow``）。
        config: 可选配置；缺省现场读取。

    Returns:
        bool：该能力是否启用。
    """
    cfg = config if config is not None else load_config()
    if not cfg.enabled:
        return False
    table = {
        "bucket_registry": cfg.bucket_registry_enabled,
        "entropy": cfg.entropy_enabled,
        "calibration": cfg.calibration_enabled,
        "stationarity": cfg.stationarity_enabled,
        "overfit_ratio": cfg.overfit_ratio_enabled,
        "merit_quality": cfg.merit_quality_enabled,
        "pattern_shadow": cfg.pattern_shadow_enabled,
    }
    return bool(table.get(feature, False))


__all__ = [
    "LOG_PREFIX",
    "SELF_LEARN_HEALTH_KEY",
    "SelfLearnHealthConfig",
    "_BUCKET_HITS_PATH",
    "_GATE_REACHABILITY_PATH",
    "_HEALTH_LEDGER_DIR",
    "_HEALTH_SNAPSHOT_PATH",
    "_MERIT_QUALITY_PATH",
    "_PATTERN_SHADOW_OBSERVATIONS_PATH",
    "STATE_BUCKETS_PATH",
    "feature_enabled",
    "load_config",
]
