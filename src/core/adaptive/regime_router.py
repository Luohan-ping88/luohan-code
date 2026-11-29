"""G2. Regime-Aware 闭环（轻量、非阻断、诚实）。

复用 iid_breakout_monitor 的 6 透镜输出，把"是否偏离 i.i.d."映射为三态 Regime，
并给出该态下的模型选择 / 融合权重建议。设计原则：

1. 非阻断：Regime 仅作为可观测信号持久化 + 注入报告；绝不直接改写预测概率或权重。
2. 诚实：IID 态（默认，>90% 时间）输出"维持当前融合 + 不宣称边缘"，不伪装发现信号。
3. 最小侵入：本模块是 monitor → regime 的纯映射层，不直接读数据、不跑 OOS。

后续若要将 regime 真正路由模型权重，再在 prediction 任务中读取 regime_state.json，
且必须过 FDR + 样本外增益双门（不在此模块范围内）。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from pathlib import Path
from typing import Any

from src.core.constants import FUSION_DEFAULT_WEIGHTS
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent.parent
STATE_PATH = ROOT / "logs" / "regime_state.json"

# 三态定义
REGIME_IID = "IID"               # 维持 无方向性零假设，无持续偏离
REGIME_WEAK_SIGNAL = "WEAK_SIGNAL"  # 有 1 个透镜 FDR 显著，但未达 breakout 阈值
REGIME_BREAKOUT = "BREAKOUT"     # >=2 透镜 FDR 显著 或 OOS 决定性边缘成立


def classify_regime(monitor_result: dict[str, Any]) -> str:
    """把 IIDBreakoutMonitor.monitor() 的返回映射为 Regime 三态。

    monitor_result 关键字段（来自 iid_breakout_monitor.IIDBreakoutMonitor.monitor）：
      - breakout_alert: bool  (OOS 决定性边缘 或 >=2 透镜 FDR 显著)
      - n_significant_fdr: int (FDR 显著的独立透镜数)
      - oos_result: Optional[Dict] (含 edge_detected / overall_top8_hit)
    """
    if not isinstance(monitor_result, dict):
        return REGIME_IID
    if monitor_result.get("breakout_alert"):
        return REGIME_BREAKOUT
    n_sig = monitor_result.get("n_significant_fdr", 0) or 0
    oos = monitor_result.get("oos_result") or {}
    oos_edge = bool(oos.get("edge_detected")) if isinstance(oos, dict) else False
    # WEAK_SIGNAL: 恰好 1 个透镜 FDR 显著，或 OOS 出现非决定性边缘
    if n_sig >= 1 or oos_edge:
        return REGIME_WEAK_SIGNAL
    return REGIME_IID


# 各 Regime 态下的"建议融合权重"(仅供 predictor 在 regime_apply=true 时选用)。
# IID 态 = 融合默认权重，唯一真源 src/core/constants.py::FUSION_DEFAULT_WEIGHTS
# （2026-11-14 前此处是第三份手抄字面量，与 enhanced/online 两份同样会静默漂移）。
# 取副本：本模块 get_regime_weights 返回 dict(_IID_WEIGHTS)，若不复制则下游改动会反噬真源。
# 注：IID 态即使被读取也不会进生产 —— predictor 只在 WEAK_SIGNAL/BREAKOUT 且
# regime_state.apply_custom_weights=true 时应用（见 enhanced_predictor._get_dynamic_weights）。
_IID_WEIGHTS = dict(FUSION_DEFAULT_WEIGHTS)
# WEAK_SIGNAL: 略微提升稳健/低频模型权重，抑制单一高方差模型(仍在安全网内)
_WEAK_WEIGHTS = {
    "stacking": 0.22, "hmm": 0.16, "copula": 0.16,
    "bsts": 0.12, "mamba": 0.16, "itransformer": 0.18,
}
# BREAKOUT: 更偏稳健/低频模型(hmm/copula/bsts)，降低 stacking 主导( probing 信号时更保守)
_BREAKOUT_WEIGHTS = {
    "stacking": 0.18, "hmm": 0.18, "copula": 0.18,
    "bsts": 0.14, "mamba": 0.16, "itransformer": 0.16,
}


def get_regime_config(regime: str) -> dict[str, Any]:
    """返回该 Regime 下的模型选择 / 融合权重策略建议（非阻断、诚实）。

    默认所有态均 apply_custom_weights=False —— 即"建议权重已备好，但预测器默认不替换"。
    真正路由权重的逻辑由 predictor 端在 regime_apply=true 时消费 get_regime_weights()。
    """
    base = {
        "regime": regime,
        "apply_custom_weights": False,   # 默认不改写生产权重（诚实、非阻断）
        "route_to": "current_fusion",    # 维持现有 stacking/融合
        "signal_strength": "none",
        "note": "",
    }
    if regime == REGIME_IID:
        base["signal_strength"] = "none"
        base["note"] = "未显出可拒绝 i.i.d. 的持续证据，维持当前融合；不宣称边缘信号。"
    elif regime == REGIME_WEAK_SIGNAL:
        base["apply_custom_weights"] = True  # 已备建议权重，待 predictor regime_apply 开关决定是否使用
        base["route_to"] = "weak_dampened"
        base["signal_strength"] = "weak"
        base["note"] = "单透镜 FDR 显著或 OOS 弱边缘；备好轻微降方差权重，维持安全网。"
    elif regime == REGIME_BREAKOUT:
        base["apply_custom_weights"] = True  # 已备建议权重，待 predictor regime_apply 开关决定是否使用
        base["route_to"] = "robust_biased"
        base["signal_strength"] = "strong"
        base["note"] = "持续偏离 i.i.d.；备好稳健偏置权重，交由 predictor regime_apply 切换(仍保留当前融合作兜底)。"
    return base


def get_regime_weights(regime: str) -> dict[str, float] | None:
    """返回该 Regime 态的建议融合权重(6 模型键完整)；IID 态返回默认；无效返回 None。"""
    if regime == REGIME_WEAK_SIGNAL:
        return dict(_WEAK_WEIGHTS)
    if regime == REGIME_BREAKOUT:
        return dict(_BREAKOUT_WEIGHTS)
    if regime == REGIME_IID:
        return dict(_IID_WEIGHTS)
    return None


def persist_regime(monitor_result: dict[str, Any], next_period: int | None = None) -> dict[str, Any]:
    """分类 regime、组装状态、持久化到 logs/regime_state.json。返回状态字典。"""
    regime = classify_regime(monitor_result)
    cfg = get_regime_config(regime)
    n_sig = monitor_result.get("n_significant_fdr", 0) if isinstance(monitor_result, dict) else 0
    state = {
        "evaluated_at": now_utc8().isoformat(timespec="seconds"),
        "regime": regime,
        "signal_strength": cfg["signal_strength"],
        "n_significant_fdr": n_sig,
        "breakout_alert": bool(monitor_result.get("breakout_alert")) if isinstance(monitor_result, dict) else False,
        "apply_custom_weights": cfg["apply_custom_weights"],
        "route_to": cfg["route_to"],
        "note": cfg["note"],
        "next_period": next_period,
    }
    try:
        from src.core.utils.atomic_io import atomic_write_json

        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        # 【审计 H10/M4】原子写：predictor 在 23:2x 读取本状态决定是否路由权重。
        atomic_write_json(STATE_PATH, state, indent=2)
    except Exception as e:  # pragma: no cover  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[regime_router] 持久化失败: {e}")
    return state


def load_regime() -> dict[str, Any]:
    try:
        if STATE_PATH.exists():
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[regime_router.py:L141] 静默异常已留痕: {e!r}")
    return {}
