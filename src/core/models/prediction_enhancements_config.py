"""预测增强配置读取（A 保形 / C 在线regret权重 / E 校准漂移熔断）。

统一从 config/scheduler_config_v8.json 的 `prediction_enhancements` 块读取开关与参数，
并提供安全默认值。任意缺失/损坏均回退默认，绝不抛异常影响调用方。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from pathlib import Path
from typing import Any

from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

# src/core/models -> F:/PL5
ROOT = Path(__file__).resolve().parent.parent.parent.parent
CONFIG_PATH = ROOT / "config" / "scheduler_config_v8.json"

# ── 安全默认（全部关闭/保守，确保无配置时零行为、零风险）──
DEFAULTS: dict[str, Any] = {
    # A. 保形预测接入生产
    "conformal_enabled": False,
    "conformal_target_coverage": 0.85,  # 1 - alpha
    "conformal_cal_window": 150,  # 用于拟合校准集的近期已对账期数
    # C. 在线 regret 最小化集成权重
    "regret_enabled": False,
    "regret_window": 60,  # 滚动窗口(期)
    "regret_eta": 0.10,  # 学习率(乘性更新步长)
    "regret_floor": 0.05,  # 单模型权重地板(防清零震荡)
    "regret_forgetting": 0.95,  # 指数遗忘因子(越旧样本权重越低) —— 【P2-10 2026-12-03 审计】当前 update_from_archive 未引用该参数(no-op/预留), 配置值暂无实际效果
    "regret_min_periods": 10,  # 至少多少期已对账才启用动态权重
    # E. 校准漂移熔断
    "drift_enabled": False,
    "drift_window": 60,
    "drift_expected_coverage": 0.80,  # 健康参考覆盖(随机基线)
    "drift_coverage_tolerance": 0.10,  # 实测覆盖低于 参考-容差 即熔断
    "drift_ece_threshold": 0.05,  # 期望校准误差(ECE)超阈值即熔断
    "drift_min_periods": 15,  # 至少多少期才评估/熔断
    # F. 周级自动特征发现（低频，默认关闭；第九轮 2026-12-03 接入主链）
    "feature_discovery_enabled": False,
    "feature_discovery_week_interval_days": 7,  # 两次发现的最小间隔(天)
    "feature_discovery_max_candidates": 200,  # 候选上限，控制计算预算
    "feature_discovery_min_history": 800,  # 至少多少期历史才跑
}

# 各开关/参数的类型，用于读取时强制转换
_TYPES = {
    "conformal_enabled": bool,
    "conformal_target_coverage": float,
    "conformal_cal_window": int,
    "regret_enabled": bool,
    "regret_window": int,
    "regret_eta": float,
    "regret_floor": float,
    "regret_forgetting": float,
    "regret_min_periods": int,
    "drift_enabled": bool,
    "drift_window": int,
    "drift_expected_coverage": float,
    "drift_coverage_tolerance": float,
    "drift_ece_threshold": float,
    "drift_min_periods": int,
    "feature_discovery_enabled": bool,
    "feature_discovery_week_interval_days": int,
    "feature_discovery_max_candidates": int,
    "feature_discovery_min_history": int,
}


def load_cfg() -> dict[str, Any]:
    """读取 prediction_enhancements 配置块，缺失键回退默认，类型不安全时回退默认。"""
    cfg = dict(DEFAULTS)
    try:
        if CONFIG_PATH.exists():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            block = raw.get("prediction_enhancements", {}) or {}
            for k, t in _TYPES.items():
                if k in block:
                    try:
                        val = block[k]
                        cfg[k] = t(val)
                    except (TypeError, ValueError):
                        logger.warning(f"[enh_cfg] 参数 {k} 类型非法, 用默认 {DEFAULTS[k]}")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[enh_cfg] 读取配置失败, 用全部默认: {e}")
    # 数值合理性夹取
    cfg["conformal_target_coverage"] = min(0.99, max(0.50, cfg["conformal_target_coverage"]))
    cfg["regret_floor"] = min(0.5, max(0.0, cfg["regret_floor"]))
    cfg["regret_eta"] = min(1.0, max(0.001, cfg["regret_eta"]))
    return cfg


def is_any_enabled() -> bool:
    c = load_cfg()
    return bool(c["conformal_enabled"] or c["regret_enabled"] or c["drift_enabled"])
