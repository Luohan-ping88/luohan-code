"""特征实验运行时开关（无调用点改动接入方案）。

设计要点：
- 各进程（调度器 / analyze_and_send 报告 / 策略评估）都会调用
  ``engineer.extract_all_features``。为避免逐个调用点传参，本模块在
  ``extract_all_features`` 内部按 ``config/scheduler_config_v8.json`` 的
  ``feature_experiments.decorrelate_enabled`` 开关自动决定是否应用去相关。
- 配置只读一次并缓存；若外部改了配置可调用 ``refresh()``。
- 这是“稳定性优化”（去冗余、降条件数），不抬高准确率上限；OOS 增益门
  已认证其对样本外命中对等无损。遵循项目铁律：默认关闭，显式开启才生效。
"""

from __future__ import annotations

import json
from pathlib import Path

_CONFIG_PATH = (
    Path(__file__).resolve().parent.parent.parent.parent / "config" / "scheduler_config_v8.json"
)
_CONFIG_CACHE: dict | None = None


def refresh() -> None:
    """使配置缓存失效（外部改了配置后调用）。"""
    global _CONFIG_CACHE
    _CONFIG_CACHE = None


def _load_cfg() -> dict:
    global _CONFIG_CACHE
    if _CONFIG_CACHE is None:
        try:
            _CONFIG_CACHE = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:  # 边界统一捕获全部异常（兜底）
            _CONFIG_CACHE = {}
    return _CONFIG_CACHE


def is_decorrelate_active() -> bool:
    cfg = _load_cfg().get("feature_experiments", {})
    return bool(cfg.get("decorrelate_enabled", False))


def is_cyclic_active() -> bool:
    """频谱周期候选特征开关（与去相关同机制：默认关，须过 OOS 增益门才开）。

    特征由 ``src.core.features.cyclic_features.add_cyclic_features`` 生成，
    仅依赖开奖期序号 t（预测时已知），无未来泄漏。
    """
    cfg = _load_cfg().get("feature_experiments", {})
    return bool(cfg.get("cyclic_enabled", False))


def is_invalid_feature_active() -> bool:
    """无效特征甄别开关（客户诉求：甑别无效特征）。

    与 deccorrelate 同机制：默认关，显式开启才生效。开启后
    ``extract_all_features`` 会读取 ``logs/invalid_feature_mask.json``
    反向剔除被甄别为无效的特征列。纯剔除、不引入伪信号。
    """
    cfg = _load_cfg().get("feature_auto_learning", {})
    return bool(cfg.get("invalid_feature_detection", False))


def is_auto_feature_discovery_active() -> bool:
    """自动特征发现开关（客户诉求：发现新特征）。

    默认关。开启后 ``run_auto_feature_discovery`` 产出候选 +
    三门(FDR+置换+OOS)检验结果，但候选**默认不进训练**——
    须经 ``auto_apply`` 门控（feature_policy.json）落地才生效。
    """
    cfg = _load_cfg().get("feature_auto_learning", {})
    return bool(cfg.get("auto_feature_discovery", False))


def corr_thresh() -> float:
    cfg = _load_cfg().get("feature_experiments", {})
    return float(cfg.get("corr_thresh", 0.95))


def feature_auto_learning_cfg() -> dict:
    """返回 feature_auto_learning 完整配置块（供 SignificanceGate 读阈值）。"""
    return _load_cfg().get("feature_auto_learning", {})
