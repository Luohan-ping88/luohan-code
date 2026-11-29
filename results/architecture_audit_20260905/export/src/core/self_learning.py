"""
自学习系统 V10.0 - 高质量优化建议引擎

V9.0 -> V10.0 upgrade:
1. Specific actionable parameter suggestion values (with recommended values and reasonable ranges)
2. Optimization suggestion priority classification (urgent/important/regular)
3. Optimization effect estimation (confidence interval based on historical data)
4. Optimization suggestion history tracking (record/adoption tracking/effect feedback loop)
5. Structured suggestion objects replace pure text output

Retained V9.0 features:
- Dynamic retraining threshold (adaptive adjustment based on historical volatility)
- Multi-metric comprehensive judgment (accuracy + hit rate + confidence)
- Mann-Kendall trend test
- Performance alert mechanism (warning/urgent two-level)
"""

from __future__ import annotations

import json
import logging
import math
import os
import uuid
from datetime import datetime
from enum import Enum, IntEnum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from src.core.config import ModelConfig, get_model_config

logger = logging.getLogger(__name__)

_HISTORY_PATH = Path(__file__).parent.parent.parent / "models" / "learning_history.json"
_SUGGESTION_HISTORY_PATH = (
    Path(__file__).parent.parent.parent / "models" / "suggestion_history.json"
)
_DECISION_HISTORY_PATH = (
    Path(__file__).parent.parent.parent / "models" / "learning_decision_history.json"
)

_DEFAULT_RETRAIN_THRESHOLD = 0.02
_DEFAULT_WINDOW_SIZE = 10
_DEFAULT_MIN_HISTORY = 3
_DEFAULT_VOLATILITY_FACTOR = 3.0
_DEFAULT_WARNING_ACCURACY = 0.77  # Top-8 口径: 低于随机基线 0.80 约 3pp -> 警示
_DEFAULT_URGENT_ACCURACY = 0.74  # Top-8 口径口径: 低于基线约 6pp -> 紧急(疑似管线故障)

# === V10.8 摘帽改造: Top-8 命中线 (从 10 个数字选 8 个的随机基线) ===
# 旧阈值 0.08/0.12 是针对"5 位全中比例"(基线 ~0.33) 的错配指标; 新口径改用 Top-8。
_TOP8_BASELINE = 0.80  # 随机基线: 选 8/10 命中概率
_TOP8_WARN_BELOW = 0.77  # 低于基线 >3pp -> 警示
_TOP8_ALERT_BELOW = 0.74  # 低于基线 >6pp -> 紧急(疑似特征/数据管线故障)
# 【2026-08-30 修复 S2】Top-8 口径下每期 accuracy=5 位命中率的均值, 单期噪声
# std≈sqrt(0.8*0.2/5)≈0.18。旧硬编码 0.06 按旧口径(5位全中~0.33)标定, 在 Top-8
# 口径下恒被触发 → 每轮都产生"高波动/加强正则"噪声建议。改口径感知:
#   - Top-8: 仅当波动 > 0.25(显著高于单期噪声地板) 才判高波动
#   - 旧口径: 维持 0.06
_TOP8_STD_HIGH = 0.25
_OLD_STD_HIGH = 0.06
_TOP3_BASELINE = 0.30  # 模型归因使用 Top-3，随机基线为 3/10
_TOP3_WARN_BELOW = 0.27
_TOP3_ALERT_BELOW = 0.24

# === 问题B修复 (2026-09-03): severe_model_position_failure 多重比较伪信号 ===
# 原判据 any(top3_rate < _TOP3_ALERT_BELOW) 在 30 组合(i.i.d. 零假设, 基线 _TOP3_BASELINE)
# 下每周期必然触发: 单组合 P(rate<0.24)=P(Binom(n,0.30)<=⌊0.24n⌋)≈0.528220(n=5),
# 家族至少1个被标记≈1.0 -> 驱动 ~25min 全量重训, 与模型质量无关。
# 改为 FDR(BH 逐组合 q 值) + 置换/MC 族wise 双重门控:
#   1) 逐组合精确二项单侧 p + BH 校正 -> 标注 fdr_significant(透明, 不单独触发)
#   2) 对"低于阈值组合数量 m"做零假设 MC(各组合 p_below 由样本量决定),
#      仅当 m 超过 (1-α) 分位才判 severe -> 族wise FPR 控制在 α, 仅广泛系统性失效触发
_SEVERE_ALPHA = 0.05
_SEVERE_MC_DRAWS = 20000
_SEVERE_MC_SEED = 20260903


def _binom_cdf_le(k, n, p):
    """P(Binomial(n, p) <= k) -- 精确直接求和(小 n, 无外部依赖)。"""
    k = int(min(max(k, 0), n))
    n = int(n)
    q = 1.0 - p
    total = 0.0
    for j in range(k + 1):
        total += math.comb(n, j) * (p ** j) * (q ** (n - j))
    return total


def _benjamini_hochberg(pvals):
    """BH FDR 校正, 返回与 pvals 等长且从后往前单调不增的 q 值。"""
    pvals = np.asarray(pvals, dtype=float)
    m = len(pvals)
    if m == 0:
        return np.asarray([], dtype=float)
    order = np.argsort(pvals)
    ranked = pvals[order]
    q = ranked * m / np.arange(1, m + 1)
    q = np.minimum.accumulate(q[::-1])[::-1]
    out = np.empty(m, dtype=float)
    out[order] = np.clip(q, 0.0, 1.0)
    return out


def _eval_severe_failure(diagnosis, eligible_mp):
    """FDR(BH) + 置换/MC 族wise 双重门控, 替代原 any(top3_rate<_TOP3_ALERT_BELOW)。

    见 _SEVERE_ALPHA 注释。eligible_mp: 所有样本充足的 (model,position,rate,n)。
    """
    combos = diagnosis.get("weak_model_positions", [])
    if not eligible_mp:
        diagnosis["severe_count"] = 0
        diagnosis["severe_threshold"] = 0
        diagnosis["severe_familywise_p"] = 1.0
        return
    # 1) 逐组合精确二项单侧 p + BH q (全家族)
    pvals = []
    obs_rates = []
    ns = []
    for (_, _, rate, n) in eligible_mp:
        k_obs = int(math.floor(rate * n + 1e-9))
        pvals.append(_binom_cdf_le(k_obs, n, _TOP3_BASELINE))
        obs_rates.append(rate)
        ns.append(n)
    qvals = _benjamini_hochberg(pvals)
    pv_by_key = {}
    qv_by_key = {}
    for (model, position, _, _), p, q in zip(eligible_mp, pvals, qvals):
        pv_by_key[(model, position)] = p
        qv_by_key[(model, position)] = q
    for item in combos:
        key = (item["model"], item["position"])
        item["p_value"] = round(float(pv_by_key.get(key, 1.0)), 6)
        item["q_value"] = round(float(qv_by_key.get(key, 1.0)), 6)
        item["fdr_significant"] = bool(qv_by_key.get(key, 1.0) < _SEVERE_ALPHA)
    # 2) 置换/MC 族wise 闸门: "低于阈值组合数量 m" 的零假设分布
    below_mask = [rate < _TOP3_ALERT_BELOW for rate in obs_rates]
    m = int(sum(1 for b in below_mask if b))
    p_below = np.array(
        [
            _binom_cdf_le(int(math.floor(_TOP3_ALERT_BELOW * n - 1e-9)), n, _TOP3_BASELINE)
            for n in ns
        ],
        dtype=float,
    )
    rng = np.random.default_rng(_SEVERE_MC_SEED)
    u = rng.random((_SEVERE_MC_DRAWS, len(ns)))
    m_sim = (u < p_below).sum(axis=1)
    thr = int(math.ceil(float(np.quantile(m_sim, 1.0 - _SEVERE_ALPHA))))
    familywise_p = float(np.mean(m_sim >= m)) if m > 0 else 1.0
    diagnosis["severe_count"] = m
    diagnosis["severe_threshold"] = thr
    diagnosis["severe_familywise_p"] = round(familywise_p, 6)
    diagnosis["severe_p_below_mean"] = round(float(np.mean(p_below)), 4)
    if m >= 1 and m >= thr:
        diagnosis["logic_signals"].append("severe_model_position_failure")
        logger.warning(
            f"[severe_model_position_failure] FDR+MC 双重门控触发: "
            f"m={m} >= 阈值{thr} (α={_SEVERE_ALPHA}, 族wise_p={familywise_p:.4f})"
        )
    else:
        logger.info(
            f"[severe_model_position_failure] 未触发(属噪声): "
            f"m={m} < 阈值{thr} (α={_SEVERE_ALPHA}, 族wise_p={familywise_p:.4f})"
        )

# === S8 护栏：全局配置直写保护 (2026-08-30) ===
# 审计 S8：apply_suggestion 用 config.set()+config.save() 直接改写全局
# config/model_config.yaml —— 一经落盘即影响后续【全部】训练，且无 A/B/灰度校验。
# 本轮不改动写入目标(改走覆写层需动训练消费端，属高风险，先设计)，改为补三道护栏：
#   1) 绝对边界 _PARAM_BOUNDS            —— 拦截失控取值
#   2) 单步限幅 _MAX_STEP_CHANGE_RATIO   —— 防止单步跳变与逐轮漂移累积
#   3) 累计漂移熔断 _MAX_CUM_DRIFT_RATIO —— 相对基线漂移过大即停止自动调优, 交人工复核
# 并落盘「未经自学习改动」的基线快照 + 只增变更台账，保证可回滚、可审计、不失控。
_PARAM_BASELINE_PATH = (
    Path(__file__).parent.parent.parent / "models" / "self_learning_param_baseline.json"
)
_PARAM_CHANGE_LOG_PATH = (
    Path(__file__).parent.parent.parent / "logs" / "self_learning_param_changes.jsonl"
)
_PARAM_BOUNDS = {
    "stacking.base_config.n_estimators": (20.0, 2000.0),
    "stacking.base_config.max_depth": (2.0, 16.0),
    "stacking.base_config.learning_rate": (0.001, 0.5),
    "stacking.base_config.reg_alpha": (0.0, 100.0),
    "stacking.base_config.reg_lambda": (0.0, 100.0),
    "stacking.meta_config.C": (1e-4, 1e4),
}
# 单次最大相对变化（与 super_learning.max_parameter_change=0.2 对齐，避免两套尺度打架）
_MAX_STEP_CHANGE_RATIO = 0.20
# 相对基线的累计漂移上限；超过说明自动调优已把参数带离基线较远，需人工确认
_MAX_CUM_DRIFT_RATIO = 0.60


class AlertLevel(Enum):
    NORMAL = "normal"
    WARNING = "warning"
    URGENT = "urgent"


class SuggestionPriority(IntEnum):
    URGENT = 3
    IMPORTANT = 2
    REGULAR = 1

    @property
    def label(self) -> str:
        """优先级中文标签（3=紧急 / 2=重要 / 1=常规）。"""

        return {3: "\u7d27\u6025", 2: "\u91cd\u8981", 1: "\u5e38\u89c4"}[self.value]

    @property
    def color_tag(self) -> str:
        """带 emoji 的优先级标记，用于报告文本行首。"""

        return {
            3: "[\U0001f534\u7d27\u6025]",
            2: "[\U0001f7e1\u91cd\u8981]",
            1: "[\U0001f535\u5e38\u89c4]",
        }[self.value]


class SuggestionStatus(Enum):
    PENDING = "pending"
    APPLIED = "applied"
    REJECTED = "rejected"
    EXPIRED = "expired"


class OptimizationSuggestion:
    __slots__ = (
        "id",
        "timestamp",
        "category",
        "priority",
        "status",
        "title",
        "description",
        "parameter_name",
        "current_value",
        "recommended_value",
        "value_range_min",
        "value_range_max",
        "unit",
        "estimated_improvement_low",
        "estimated_improvement_mid",
        "estimated_improvement_high",
        "confidence_level",
        "reasoning",
        "source_metrics",
    )

    def __init__(
        self,
        category: str,
        priority: SuggestionPriority,
        title: str,
        description: str,
        parameter_name: Optional[str] = None,
        current_value: Optional[float] = None,
        recommended_value: Optional[float] = None,
        value_range_min: Optional[float] = None,
        value_range_max: Optional[float] = None,
        unit: str = "",
        estimated_improvement_low: float = 0.0,
        estimated_improvement_mid: float = 0.0,
        estimated_improvement_high: float = 0.0,
        confidence_level: float = 0.5,
        reasoning: str = "",
        source_metrics: Optional[Dict[str, Any]] = None,
    ):
        self.id = f"SUG-{uuid.uuid4().hex[:8].upper()}"
        self.timestamp = datetime.now().isoformat()
        self.category = category
        self.priority = priority
        self.status = SuggestionStatus.PENDING
        self.title = title
        self.description = description
        self.parameter_name = parameter_name
        self.current_value = current_value
        self.recommended_value = recommended_value
        self.value_range_min = value_range_min
        self.value_range_max = value_range_max
        self.unit = unit
        self.estimated_improvement_low = estimated_improvement_low
        self.estimated_improvement_mid = estimated_improvement_mid
        self.estimated_improvement_high = estimated_improvement_high
        self.confidence_level = confidence_level
        self.reasoning = reasoning
        self.source_metrics = source_metrics or {}

    def to_dict(self) -> Dict[str, Any]:
        """序列化为报告用 dict；有参数建议时附 parameter 块，效果估计折算为百分比增益。"""

        d = {
            "id": self.id,
            "timestamp": self.timestamp,
            "category": self.category,
            "priority": self.priority.value,
            "priority_label": self.priority.label,
            "status": self.status.value,
            "title": self.title,
            "description": self.description,
            "confidence_level": round(self.confidence_level, 3),
            "reasoning": self.reasoning,
        }
        if self.parameter_name:
            d["parameter"] = {
                "name": self.parameter_name,
                "current_value": self.current_value,
                "recommended_value": self.recommended_value,
                "range": [self.value_range_min, self.value_range_max],
                "unit": self.unit,
            }
        d["effect_estimation"] = {
            "improvement_range": [
                round(self.estimated_improvement_low, 4),
                round(self.estimated_improvement_mid, 4),
                round(self.estimated_improvement_high, 4),
            ],
            "expected_gain_pct": round(self.estimated_improvement_mid * 100, 2),
        }
        if self.source_metrics:
            d["source_metrics"] = {
                k: round(v, 6) if isinstance(v, float) else v
                for k, v in self.source_metrics.items()
            }
        return d

    def to_display_text(self) -> str:
        """渲染为人类可读多行文本（优先级标记/标题/参数现值与建议值/理由），供邮件报告。"""

        lines = []
        lines.append(f"{self.priority.color_tag} {self.title}")
        if self.parameter_name and self.recommended_value is not None:
            range_str = ""
            if self.value_range_min is not None and self.value_range_max is not None:
                range_str = f" (\u5408\u7406\u8303\u56f4: {self.value_range_min}{self.unit} ~ {self.value_range_max}{self.unit})"
            cur_str = (
                f"{self.current_value}{self.unit}"
                if self.current_value is not None
                else "\u672a\u77e5"
            )
            lines.append(
                f"  \u53c2\u6570: {self.parameter_name} | \u5f53\u524d\u503c: {cur_str} -> "
                f"\u63a8\u8350\u503c: {self.recommended_value}{self.unit}{range_str}"
            )
        effect = f"+{self.estimated_improvement_mid*100:.1f}%"
        ci = f"[{self.estimated_improvement_low*100:.1f}%, +{self.estimated_improvement_high*100:.1f}%]"
        conf = f"\u7f6e\u4fe5\u5ea6: {self.confidence_level*100:.0f}%"
        lines.append(f"  \u9884\u4f30\u6548\u679c: {effect} (95%CI: {ci}) | {conf}")
        if self.reasoning:
            lines.append(f"  \u4f9d\u636e: {self.reasoning}")
        return "\n".join(lines)


# 【2026-08-16 重标定】阈值口径由"5位全中~0.33"迁至"Top-8 样本外命中~0.80"。
# 稳态(acc≈0.80)下所有规则均不触发 -> 闭环静默(不拟合噪声);
# 仅当真实退化(acc<0.77 警示 / acc<0.74 紧急)时规则才点火, 给出稳定性恢复型调参。
_PARAMETER_KNOWLEDGE_BASE = {
    "n_estimators": {
        "default": 100,
        "min": 50,
        "max": 500,
        "step": 50,
        "rules": [
            {
                "condition": "accuracy < 0.74",
                "action": "increase",
                "factor": 2.0,
                "reason": "Top-8 显著低于基线(<0.74)->大幅增加树数以稳定集成, 对抗疑似管线故障",
            },
            {
                "condition": "accuracy < 0.77",
                "action": "increase",
                "factor": 1.3,
                "reason": "Top-8 轻度低于基线(<0.77)->适度增加树数提升稳定性",
            },
        ],
    },
    "max_depth": {
        "default": 12,
        "min": 4,
        "max": 20,
        "step": 2,
        "rules": [
            {
                "condition": "accuracy < 0.74",
                "action": "decrease",
                "factor": 0.85,
                "reason": "Top-8 严重退化(<0.74)->正则化降深度, 抑制对故障数据的过拟合",
            },
        ],
    },
    "learning_rate": {
        "default": 0.1,
        "min": 0.01,
        "max": 0.3,
        "step": 0.02,
        "rules": [
            {
                "condition": "accuracy < 0.74",
                "action": "decrease",
                "factor": 0.5,
                "reason": "Top-8 严重退化(<0.74)->大幅降学习率稳定训练",
            },
            {
                "condition": "accuracy < 0.77 and trend == 'declining'",
                "action": "decrease",
                "factor": 0.7,
                "reason": "Top-8 轻度退化(<0.77)+下降趋->降学习率",
            },
        ],
    },
}


class SelfLearningSystem:

    def __init__(
        self,
        window: int = _DEFAULT_WINDOW_SIZE,
        retrain_threshold: float = _DEFAULT_RETRAIN_THRESHOLD,
        min_history: int = _DEFAULT_MIN_HISTORY,
        volatility_factor: float = _DEFAULT_VOLATILITY_FACTOR,
        warning_accuracy: float = _DEFAULT_WARNING_ACCURACY,
        urgent_accuracy: float = _DEFAULT_URGENT_ACCURACY,
        model_config: Optional[ModelConfig] = None,
        predictor: Optional[Any] = None,
    ):
        # 【2026-08-24·阶段2】注入 predictor 引用，使 ensemble_weights 策略建议能落地到预测融合
        self.predictor = predictor
        _mc = model_config or get_model_config()
        sl_cfg = _mc.self_learning_config()

        self.window = (
            window if window != _DEFAULT_WINDOW_SIZE else sl_cfg.get("window", _DEFAULT_WINDOW_SIZE)
        )
        self.retrain_threshold = (
            retrain_threshold
            if retrain_threshold != _DEFAULT_RETRAIN_THRESHOLD
            else sl_cfg.get("retrain_threshold", _DEFAULT_RETRAIN_THRESHOLD)
        )
        self.min_history = (
            min_history
            if min_history != _DEFAULT_MIN_HISTORY
            else sl_cfg.get("min_history", _DEFAULT_MIN_HISTORY)
        )
        self.volatility_factor = (
            volatility_factor
            if volatility_factor != _DEFAULT_VOLATILITY_FACTOR
            else sl_cfg.get("volatility_factor", _DEFAULT_VOLATILITY_FACTOR)
        )
        self.warning_accuracy = (
            warning_accuracy
            if warning_accuracy != _DEFAULT_WARNING_ACCURACY
            else sl_cfg.get("warning_accuracy", _DEFAULT_WARNING_ACCURACY)
        )
        self.urgent_accuracy = (
            urgent_accuracy
            if urgent_accuracy != _DEFAULT_URGENT_ACCURACY
            else sl_cfg.get("urgent_accuracy", _DEFAULT_URGENT_ACCURACY)
        )
        self.learning_history: List[Dict[str, Any]] = []
        self.suggestion_history: List[Dict[str, Any]] = []
        self._load_history()
        self._load_suggestion_history()

    def _load_history(self) -> None:
        """读取评估历史；兼容 dict(evaluations) 与 list 两种格式，失败置空。"""

        try:
            if _HISTORY_PATH.exists():
                with open(_HISTORY_PATH, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    self.learning_history = raw.get("evaluations", [])
                elif isinstance(raw, list):
                    self.learning_history = raw
                else:
                    self.learning_history = []
                logger.info(
                    f"[SelfLearning V10] Loaded {len(self.learning_history)} evaluation records"
                )
        except Exception as exc:
            logger.warning(f"[SelfLearning V10] Failed to load history: {exc}")
            self.learning_history = []

    def _save_history(self) -> None:
        """原子写入评估历史（tmp+fsync+os.replace）；失败仅告警不抛出。"""

        try:
            from src.core.utils.atomic_io import atomic_write_text

            _HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps(self.learning_history, ensure_ascii=False, indent=2)
            # 【2026-08-29 加固】统一走 atomic_io：tmp+fsync+os.replace 自带 WinError 32 退避重试
            atomic_write_text(_HISTORY_PATH, data)
        except Exception as exc:
            logger.warning(f"[SelfLearning V10] Failed to save history: {exc}")

    def _load_suggestion_history(self) -> None:
        """读取建议历史；兼容 list 与 dict(suggestions) 两种格式，失败置空。"""

        try:
            if _SUGGESTION_HISTORY_PATH.exists():
                with open(_SUGGESTION_HISTORY_PATH, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, list):
                    self.suggestion_history = raw
                elif isinstance(raw, dict):
                    self.suggestion_history = raw.get("suggestions", [])
                else:
                    self.suggestion_history = []
                logger.info(
                    f"[SelfLearning V10] Loaded {len(self.suggestion_history)} suggestion records"
                )
        except Exception as exc:
            logger.warning(f"[SelfLearning V10] Failed to load suggestion history: {exc}")
            self.suggestion_history = []

    def _save_suggestion_history(self) -> None:
        """原子写入建议历史；失败仅告警不抛出。"""

        try:
            from src.core.utils.atomic_io import atomic_write_text

            _SUGGESTION_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps(self.suggestion_history, ensure_ascii=False, indent=2)
            # 【2026-08-29 加固】统一走 atomic_io：tmp+fsync+os.replace 自带 WinError 32 退避重试
            atomic_write_text(_SUGGESTION_HISTORY_PATH, data)
        except Exception as exc:
            logger.warning(f"[SelfLearning V10] Failed to save suggestion history: {exc}")

    def record_evaluation(
        self,
        accuracy: float,
        extra: Optional[Dict[str, Any]] = None,
        top8_accuracy: Optional[float] = None,
    ) -> None:
        """记录一次评估产物。

        【2026-08-30 修复 S4】原实现不写 ``top8_accuracy``，而口径判定
        (check_performance_alert / should_trigger_retrain /
        _generate_data_and_model_suggestions) 依赖
        ``any("top8_accuracy" in r)`` 脆弱探测：一旦近期窗口全由本方法写入，
        口径即被误判为旧口径(std 阈值 0.06 / acc 阈值 0.15 生效) → 告警与建议错配。
        调用方若传入的 accuracy 本身就是 Top-8 命中率(如 core_tools 的逐位
        Top-K 命中率)，应显式传 ``top8_accuracy`` 以稳定口径判定。
        """
        entry: Dict[str, Any] = {
            "timestamp": datetime.now().isoformat(),
            "accuracy": float(accuracy),
        }
        if top8_accuracy is not None:
            entry["top8_accuracy"] = float(top8_accuracy)
        entry.update(extra or {})
        self.learning_history.append(entry)
        if len(self.learning_history) > 200:
            self.learning_history = self.learning_history[-200:]
        self._save_history()

    def record_prediction_accuracy(
        self,
        per_position_topk: Dict[str, float],
        edge: Optional[Dict[str, Any]] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        """【V10.8 摘帽改造】记录逐位样本外 Top-k 命中率 + walk-forward 边缘判定。

        这是自学习环真正应消费的信号(替代旧的"5 位全中比例"~0.33 错配指标)。
        per_position_topk: {pos: top8_accuracy}。edge: walkforward edge_verdict dict。
        """
        overall = float(np.mean(list(per_position_topk.values()))) if per_position_topk else 0.0
        edge_detected = bool(edge.get("edge_detected", False)) if edge else False
        entry = {
            "timestamp": datetime.now().isoformat(),
            "accuracy": overall,  # 兼容旧字段(此处用总体 top8)
            "top8_accuracy": overall,
            "per_position_top8": per_position_topk,
            "edge_detected": edge_detected,
            "edge_positions": edge.get("significant_positions", []) if edge else [],
            "edge_verdict": edge.get("verdict", "") if edge else "",
            **(extra or {}),
        }
        self.learning_history.append(entry)
        if len(self.learning_history) > 200:
            self.learning_history = self.learning_history[-200:]
        self._save_history()

    def diagnose_weaknesses(self, min_samples: int = 5) -> Dict[str, Any]:
        """识别有足够证据支持的薄弱位置、模型和融合逻辑。

        只消费真实对账记录中的 ``model_position_hits``，并返回证据数量；
        未达到样本门槛的结果标记为 ``insufficient_evidence``，禁止自动调参。
        """
        records = [
            record
            for record in self.learning_history
            if isinstance(record.get("model_position_hits"), dict)
        ]
        position_records = [
            record
            for record in self.learning_history
            if isinstance(record.get("per_position_top8"), dict)
        ]
        diagnosis: Dict[str, Any] = {
            "sample_size": len(records),
            "position_sample_size": len(position_records),
            "min_samples": min_samples,
            "status": "insufficient_evidence",
            "weak_positions": [],
            "weak_models": [],
            "weak_model_positions": [],
            "logic_signals": [],
        }
        if len(position_records) < min_samples:
            return diagnosis

        position_rates: Dict[str, List[float]] = {}
        for record in position_records:
            for position, value in record.get("per_position_top8", {}).items():
                try:
                    position_rates.setdefault(position, []).append(float(value))
                except (TypeError, ValueError):
                    logger.warning('[silent-except] src/core/self_learning.py:L610 in diagnose_weaknesses: (TypeError, ValueError) 异常被静默吞掉，已留痕', exc_info=True)
                    continue
        for position, values in position_rates.items():
            if len(values) >= min_samples:
                rate = float(np.mean(values))
                if rate < _TOP8_WARN_BELOW:
                    diagnosis["weak_positions"].append(
                        {
                            "position": position,
                            "top8_rate": round(rate, 4),
                            "samples": len(values),
                            "gap_vs_baseline": round(rate - _TOP8_BASELINE, 4),
                        }
                    )

        model_rates: Dict[Tuple[str, str], List[float]] = {}
        for record in records:
            for position, models in record.get("model_position_hits", {}).items():
                if not isinstance(models, dict):
                    continue
                for model_name, value in models.items():
                    try:
                        model_rates.setdefault((model_name, position), []).append(float(value))
                    except (TypeError, ValueError):
                        logger.warning('[silent-except] src/core/self_learning.py:L633 in diagnose_weaknesses: (TypeError, ValueError) 异常被静默吞掉，已留痕', exc_info=True)
                        continue
        eligible_mp: List[Tuple[str, str, float, int]] = []  # 所有样本充足的 (model,position,rate,n)
        for (model_name, position), values in model_rates.items():
            if len(values) < min_samples:
                continue
            rate = float(np.mean(values))
            eligible_mp.append((model_name, position, rate, len(values)))
            if rate < _TOP3_WARN_BELOW:
                diagnosis["weak_model_positions"].append(
                    {
                        "model": model_name,
                        "position": position,
                        "top3_rate": round(rate, 4),
                        "samples": len(values),
                        "gap_vs_baseline": round(rate - _TOP3_BASELINE, 4),
                    }
                )

        grouped_models: Dict[str, List[float]] = {}
        for item in diagnosis["weak_model_positions"]:
            grouped_models.setdefault(item["model"], []).append(item["top3_rate"])
        diagnosis["weak_models"] = [
            {
                "model": model_name,
                "mean_top3_rate": round(float(np.mean(values)), 4),
                "weak_positions": len(values),
                "samples": int(
                    sum(
                        item["samples"]
                        for item in diagnosis["weak_model_positions"]
                        if item["model"] == model_name
                    )
                ),
            }
            for model_name, values in grouped_models.items()
            if len(values) >= 1 and float(np.mean(values)) < _TOP3_WARN_BELOW
        ]

        if diagnosis["weak_positions"]:
            diagnosis["logic_signals"].append("position_specific_degradation")
        if diagnosis["weak_models"]:
            diagnosis["logic_signals"].append("model_specific_degradation")
        # === 问题B修复: FDR(BH) + 置换/MC 族wise 双重门控 (替代原 any(top3_rate<0.24)) ===
        # 原判据在 30 组合 i.i.d. 零假设下每周期必然触发(单组合 P=0.528220),
        # 驱动 ~25min 全量重训, 与模型质量无关。见 _SEVERE_ALPHA 注释。
        _eval_severe_failure(diagnosis, eligible_mp)
        diagnosis["status"] = (
            "actionable" if diagnosis["logic_signals"] else "no_confirmed_weakness"
        )
        return diagnosis

    def detect_edge(self, window: Optional[int] = None) -> Dict[str, Any]:
        """【V10.8 摘帽改造】基于近期记录的边缘判定, 判断是否存在稳定可 exploit 边缘。

        优先用 walk-forward 的 edge_detected; 辅以近期 top8_accuracy 是否稳定高于基线(0.80)。
        """
        hist = self.learning_history if window is None else self.learning_history[-window:]
        edge_records = [r for r in hist if r.get("edge_detected") is not None]
        if not edge_records:
            return {"edge_detected": False, "stable": False, "reason": "无边缘记录"}
        recent = edge_records[-self.window :]
        detected = [r for r in recent if r.get("edge_detected")]
        stable = len(detected) >= max(1, int(len(recent) * 0.5))
        top8s = [r.get("top8_accuracy", 0.0) for r in recent if "top8_accuracy" in r]
        above_baseline = bool(np.mean(top8s) > 0.80) if top8s else False
        return {
            "edge_detected": bool(detected),
            "stable": stable,
            "recent_detections": len(detected),
            "recent_n": len(recent),
            "above_baseline": above_baseline,
            "mean_top8": round(float(np.mean(top8s)), 4) if top8s else 0.0,
            "reason": (
                f"近期 {len(detected)}/{len(recent)} 次边缘检测为正; "
                f"top8 均值 {float(np.mean(top8s)):.4f}"
                if top8s
                else "无 top8 记录"
            ),
        }

    def record_suggestion_outcome(
        self,
        suggestion_id: str,
        status: SuggestionStatus,
        actual_effect: Optional[float] = None,
        notes: str = "",
    ) -> bool:
        """按 id 更新建议结局（状态/实际效果/备注）并落盘；id 不存在返回 False。"""

        for record in self.suggestion_history:
            if record.get("id") == suggestion_id:
                record["status"] = status.value
                record["outcome_timestamp"] = datetime.now().isoformat()
                if actual_effect is not None:
                    record["actual_effect"] = round(float(actual_effect), 6)
                if notes:
                    record["outcome_notes"] = notes
                self._save_suggestion_history()
                logger.info(
                    f"[SelfLearning V10] Outcome recorded: id={suggestion_id}, "
                    f"status={status.value}, effect={actual_effect}"
                )
                return True
        logger.warning(f"[SelfLearning V10] Suggestion not found: {suggestion_id}")
        return False

    def get_suggestion_history(
        self,
        status_filter: Optional[SuggestionStatus] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """返回建议历史（可按状态过滤），按时间戳倒序，最多 limit 条。"""

        records = list(self.suggestion_history)
        if status_filter:
            records = [r for r in records if r.get("status") == status_filter.value]
        records.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        return records[:limit]

    def get_suggestion_statistics(self) -> Dict[str, Any]:
        """建议采纳率与实际效果统计（均值/中位数/极值/正效果率）；无效果样本时为 None/0。"""

        total = len(self.suggestion_history)
        applied = sum(1 for r in self.suggestion_history if r.get("status") == "applied")
        rejected = sum(1 for r in self.suggestion_history if r.get("status") == "rejected")
        pending = sum(1 for r in self.suggestion_history if r.get("status") == "pending")

        effects = [
            r["actual_effect"]
            for r in self.suggestion_history
            if r.get("status") == "applied"
            and "actual_effect" in r
            and r["actual_effect"] is not None
        ]

        stats = {
            "total_suggestions": total,
            "applied_count": applied,
            "rejected_count": rejected,
            "pending_count": pending,
            "adoption_rate": round(applied / total * 100, 1) if total > 0 else 0.0,
        }

        if effects:
            effects_arr = np.array(effects)
            stats.update(
                {
                    "avg_actual_effect": round(float(np.mean(effects_arr)), 6),
                    "median_actual_effect": round(float(np.median(effects_arr)), 6),
                    "max_actual_effect": round(float(np.max(effects_arr)), 6),
                    "min_actual_effect": round(float(np.min(effects_arr)), 6),
                    "effect_sample_size": len(effects),
                    "positive_effect_rate": round(
                        sum(1 for e in effects if e > 0) / len(effects) * 100, 1
                    ),
                }
            )
        else:
            stats.update(
                {
                    "avg_actual_effect": None,
                    "median_actual_effect": None,
                    "effect_sample_size": 0,
                    "positive_effect_rate": 0.0,
                }
            )

        return stats

    def _metric_accuracy_series(self, hist: Optional[List[Dict[str, Any]]] = None) -> List[float]:
        """【2026-08-30 修复 P0】口径感知的 accuracy 序列提取。

        learning_history.json 混有历史遗留的旧口径记录(2026-04, acc≈0.15-0.27,
        5位全中口径, 无 top8_accuracy 字段)与 Top-8 新口径记录(acc≈0.75-0.76)。
        若混用计算 std/CV/peak，动态阈值与退化检测会被旧口径污染而失真。
        规则：历史中只要存在 top8_accuracy 记录，就仅统计含该字段的记录(新口径)；
        否则(纯旧口径历史)回退 accuracy 字段。
        """
        hist = list(hist) if hist is not None else list(self.learning_history)
        if any("top8_accuracy" in r for r in hist):
            return [float(r["top8_accuracy"]) for r in hist if "top8_accuracy" in r]
        return [float(r["accuracy"]) for r in hist if "accuracy" in r]

    def calculate_dynamic_threshold(self, history=None) -> Dict[str, Any]:
        """按准确率变异系数(CV)自适应重训阈值：base*(1+CV*volatility_factor)，上限 5 倍下限 0.3 倍。

            序列经 _metric_accuracy_series 口径隔离，旧口径记录不参与波动估计。
            """
        hist = history or self.learning_history
        # 【2026-08-30 修复 P0】口径感知：只统计与近期记录同一口径的 accuracy 序列，
        # 剔除因新旧口径混用导致的 std/CV 膨胀(dynamic threshold 被 cap 到 ×5 上限)。
        accs = self._metric_accuracy_series(hist)

        if len(accs) < self.min_history:
            return {
                "dynamic_threshold": self.retrain_threshold,
                "volatility": 0.0,
                "base_threshold": self.retrain_threshold,
                "sample_size": len(accs),
                "reason": "Insufficient samples, using base threshold",
            }

        std_val = float(np.std(accs))
        mean_val = float(np.mean(accs))

        cv = std_val / mean_val if mean_val > 0 else 0.0
        dynamic = self.retrain_threshold * (1.0 + cv * self.volatility_factor)
        dynamic = min(dynamic, self.retrain_threshold * 5.0)
        dynamic = max(dynamic, self.retrain_threshold * 0.3)

        return {
            "dynamic_threshold": round(dynamic, 6),
            "volatility": round(cv, 6),
            "std": round(std_val, 6),
            "base_threshold": self.retrain_threshold,
            "sample_size": len(accs),
            "reason": f"CV={cv:.4f}, dynamic_factor={1.0 + cv * self.volatility_factor:.4f}",
        }

    @staticmethod
    def mann_kendall_test(series: List[float]) -> Dict[str, Any]:
        """Mann-Kendall 趋势检验（连续性校正 z、解析双侧 p）。

            p<0.05 判显著增/减(increasing/decreasing)；否则 |tau|>0.15 判弱趋势
            (improving/declining)；样本 <4 返回 unknown。重训判据与告警的趋势信号源。
            """
        n = len(series)
        if n < 4:
            return {"tau": 0.0, "p_value": 1.0, "trend": "unknown", "significance": False}

        s = 0
        for i in range(n - 1):
            for j in range(i + 1, n):
                diff = series[j] - series[i]
                if diff > 0:
                    s += 1
                elif diff < 0:
                    s -= 1

        var_s = n * (n - 1) * (2 * n + 5) / 18.0
        if var_s == 0:
            return {"tau": 0.0, "p_value": 1.0, "trend": "stable", "significance": False}

        z = (s - np.sign(s)) / math.sqrt(var_s) if s != 0 else 0.0
        from math import erf, sqrt

        p_value = 2.0 * (1.0 - 0.5 * (1.0 + erf(abs(z) / sqrt(2.0))))
        tau = 2.0 * s / (n * (n - 1)) if n > 1 else 0.0

        if p_value < 0.05:
            trend = "increasing" if tau > 0 else "decreasing"
            significant = True
        elif abs(tau) > 0.15:
            trend = "improving" if tau > 0 else "declining"
            significant = False
        else:
            trend = "stable"
            significant = False

        return {
            "tau": round(float(tau), 6),
            "p_value": round(float(p_value), 6),
            "z_stat": round(float(z), 4),
            "trend": trend,
            "significant": significant,
            "s_score": s,
        }

    def compute_comprehensive_score(self, history=None) -> Dict[str, Any]:
        """多维综合评分：准确率/命中率/置信度/稳定性加权，缺失指标权重归一化，clip [0,1]。

            Top-8 口径稳态约 0.65、重退化 <0.40；旧口径 x2 放大公式已移除(2026-08-30 S3)。
            """
        hist = history or self.learning_history[-self.window :]
        # 【2026-08-30 修复 P0】口径感知：accuracy 组件只统计与近期同一口径的记录，
        # 避免旧口径残留(acc≈0.15-0.27)拉低 avg_acc 导致综合评分失真。
        accs = self._metric_accuracy_series(hist)
        hit_rates = [r.get("hit_rate", 0.0) for r in hist if "hit_rate" in r]
        confidences = [r.get("confidence", 0.0) for r in hist if "confidence" in r]

        if not accs:
            return {
                "comprehensive_score": 0.0,
                "accuracy_component": 0.0,
                "hit_rate_component": 0.0,
                "confidence_component": 0.0,
                "stability_component": 0.0,
                "metrics_available": ["none"],
            }

        avg_acc = float(np.mean(accs))
        avg_hit = float(np.mean(hit_rates)) if hit_rates else 0.0
        avg_conf = float(np.mean(confidences)) if confidences else 0.0
        std_acc = float(np.std(accs))
        stability = 1.0 / (1.0 + std_acc * 10)

        # 【2026-08-30 修复 S3】旧公式 w_acc*avg_acc*2.0 按旧口径(5位全中~0.33)标定，
        # Top-8 口径(acc≈0.80)下恒≈0.95 饱和，导致 <0.15/<0.20 判断全部失效。
        # 改为：去掉 ×2 放大 + 对「实际可用指标」的权重归一化，缺失指标不再用
        # 0.5/0.7 虚高填充，使分数在 Top-8 口径下具备真实区分度（稳态≈0.65，重退化<0.40）。
        w_acc, w_hit, w_conf, w_stab = 0.40, 0.20, 0.20, 0.20
        components = [(w_acc, avg_acc)]
        if hit_rates:
            components.append((w_hit, avg_hit))
        if confidences:
            components.append((w_conf, avg_conf))
        components.append((w_stab, stability))
        total_w = sum(w for w, _ in components)
        score = sum(w / total_w * v for w, v in components)
        score = max(0.0, min(1.0, score))

        available = []
        if accs:
            available.append("accuracy")
        if hit_rates:
            available.append("hit_rate")
        if confidences:
            available.append("confidence")

        return {
            "comprehensive_score": round(score, 4),
            "accuracy_component": round(w_acc / total_w * avg_acc, 4),
            "hit_rate_component": round(w_hit / total_w * avg_hit, 4) if hit_rates else 0.0,
            "confidence_component": round(w_conf / total_w * avg_conf, 4) if confidences else 0.0,
            "stability_component": round(w_stab / total_w * stability, 4),
            "avg_accuracy": round(avg_acc, 4),
            "avg_hit_rate": round(avg_hit, 4),
            "avg_confidence": round(avg_conf, 4),
            "stability_index": round(stability, 4),
            "metrics_available": available,
        }

    def check_performance_alert(self) -> Dict[str, Any]:
        """性能告警：Top-8 命中对照 0.74/0.77 告警线 + MK 趋势 + 综合分<0.40 三路信号。

            新口径下边缘(exploit)信号以 POSITIVE/INFO 记入 reasons；返回 alert_level 与理由列表。
            """
        perf = self.evaluate_recent_performance()
        mk_result = self._mk_trend_recent()
        comp_score = self.compute_comprehensive_score()

        alert_level = AlertLevel.NORMAL
        reasons: List[str] = []

        if perf["count"] == 0:
            return {
                "alert_level": AlertLevel.NORMAL.value,
                "reasons": ["Insufficient historical data"],
                "current_accuracy": 0.0,
                "comprehensive_score": 0.0,
                "trend": "unknown",
            }

        current_acc = perf["accuracy"]
        trend = mk_result.get("trend", perf.get("trend", "unknown"))

        # === V10.8 摘帽改造: Top-8 样本外命中基线相对判定 ===
        recent_records = self.learning_history[-self.window :]
        using_top8 = any("top8_accuracy" in r for r in recent_records)
        edge = self.detect_edge()
        if using_top8:
            # 新口径: accuracy 字段即总体 Top-8 命中率, 随机基线 0.80
            if current_acc < _TOP8_ALERT_BELOW:
                alert_level = AlertLevel.URGENT
                reasons.append(
                    f"URGENT: Top-8 样本外命中 {current_acc:.4f} 显著低于随机基线 {_TOP8_BASELINE} "
                    f"(阈值 {_TOP8_ALERT_BELOW})，疑似特征/数据管线故障"
                )
            elif current_acc < _TOP8_WARN_BELOW:
                if alert_level != AlertLevel.URGENT:
                    alert_level = AlertLevel.WARNING
                reasons.append(
                    f"WARNING: Top-8 样本外命中 {current_acc:.4f} 低于随机基线 {_TOP8_BASELINE} (阈值 {_TOP8_WARN_BELOW})"
                )
            # 边缘(可预判性)信号
            if edge.get("edge_detected") and edge.get("stable"):
                reasons.append(
                    f"POSITIVE: 检出稳定可 exploit 边缘 (top8 均值 {edge.get('mean_top8')})，知识图谱可放大"
                )
            elif edge.get("edge_detected"):
                reasons.append(
                    f"INFO: 检出边缘但不稳定 ({edge.get('recent_detections')}/{edge.get('recent_n')})，继续观察"
                )
            else:
                reasons.append(
                    f"INFO: 未检出稳定边缘 (top8 均值 {edge.get('mean_top8', 0.0)})，系统维持随机基线"
                )
        else:
            # 旧口径(5 位全中比例 ~0.33)兼容: 沿用既有阈值
            if current_acc <= self.urgent_accuracy:
                alert_level = AlertLevel.URGENT
                reasons.append(
                    f"URGENT: current accuracy {current_acc:.4f} below urgent line {self.urgent_accuracy}"
                )
            elif current_acc <= self.warning_accuracy:
                if alert_level != AlertLevel.URGENT:
                    alert_level = AlertLevel.WARNING
                reasons.append(
                    f"WARNING: current accuracy {current_acc:.4f} below warning line {self.warning_accuracy}"
                )

        if trend in ("declining", "decreasing"):
            is_significant = mk_result.get("significant", False)
            label = "significant" if is_significant else ""
            if alert_level != AlertLevel.URGENT and alert_level.value < AlertLevel.WARNING.value:
                alert_level = AlertLevel.WARNING
            reasons.append(
                f"{'WARNING' if alert_level == AlertLevel.WARNING else 'URGENT'}: {label} declining trend "
                f"(tau={mk_result.get('tau', 0):.4f}, p={mk_result.get('p_value', 1):.4f})"
            )
            if is_significant and (not using_top8) and current_acc < 0.15:
                alert_level = AlertLevel.URGENT
                reasons.append(
                    "Significant declining trend with low accuracy -> upgraded to URGENT"
                )

        # 【2026-08-30 修复 S3】旧阈值 0.15 按旧公式(含 ×2 放大、饱和≈0.95)标定,
        # 在新口径分数域(稳态≈0.65 / 重退化<0.40)下几乎永不到达 → 综合告警失效。
        # 重标到 0.40(top8 重退化线)。注意旧口径 (not using_top8) 仅记录不升级告警。
        if comp_score["comprehensive_score"] < 0.40:
            if (
                (not using_top8)
                and alert_level != AlertLevel.URGENT
                and alert_level.value < AlertLevel.WARNING.value
            ):
                alert_level = AlertLevel.WARNING
            reasons.append(
                f"Low comprehensive score ({comp_score['comprehensive_score']:.4f}), "
                f"recommend monitoring multi-dimensional performance"
            )

        if not reasons:
            reasons.append("All metrics normal")

        return {
            "alert_level": alert_level.value,
            "reasons": reasons,
            "current_accuracy": round(current_acc, 4),
            "comprehensive_score": comp_score["comprehensive_score"],
            "trend": trend,
            "mk_significant": mk_result.get("significant", False),
            "dynamic_threshold_info": self.calculate_dynamic_threshold(),
        }

    def _mk_trend_recent(self) -> Dict[str, Any]:
        """近窗口口径隔离序列的 MK 检验；有效样本 <4 返回 unknown。"""

        recent = self.learning_history[-self.window :]
        # 【2026-08-30 修复 P0】口径感知：趋势检验只使用与近期一致的 top8 记录
        accs = self._metric_accuracy_series(recent)
        if len(accs) >= 4:
            return self.mann_kendall_test(accs)
        return {"tau": 0.0, "p_value": 1.0, "trend": "unknown", "significance": False}

    def evaluate_recent_performance(self, window: int = 0) -> Dict[str, Any]:
        """近窗口性能概要：口径隔离均值/极差/标准差与趋势（>=4 样本用 MK，3 样本用线性斜率）。"""

        w = window or self.window
        recent = self.learning_history[-w:]
        total = len(self.learning_history)

        if not recent:
            return {
                "total_records": total,
                "recent_performance": {"accuracy": 0.0, "trend": "unknown", "count": 0},
                "accuracy": 0.0,
                "trend": "unknown",
                "count": 0,
            }

        # 【2026-08-30 修复 P0】口径感知：仅统计与近期一致的 top8 记录，
        # 旧口径条目(accuracy≈0.15-0.27)不进入均值/趋势/计数。
        accs = self._metric_accuracy_series(recent)
        if not accs:
            return {
                "total_records": total,
                "recent_performance": {"accuracy": 0.0, "trend": "unknown", "count": 0},
                "accuracy": 0.0,
                "trend": "unknown",
                "count": 0,
            }

        avg = float(np.mean(accs))

        if len(accs) >= 4:
            mk = self.mann_kendall_test(accs)
            trend = mk["trend"]
        elif len(accs) >= 3:
            x = np.arange(len(accs))
            slope = float(np.polyfit(x, accs, 1)[0])
            if slope > 0.002:
                trend = "improving"
            elif slope < -0.002:
                trend = "declining"
            else:
                trend = "stable"
        else:
            trend = "stable"

        perf = {
            "accuracy": avg,
            "trend": trend,
            "count": len(accs),
            "max": float(np.max(accs)),
            "min": float(np.min(accs)),
            "std": float(np.std(accs)),
        }

        return {
            "total_records": total,
            "recent_performance": perf,
            **perf,
        }

    def should_trigger_retrain(self) -> Tuple[bool, str]:
        """重训判据（按序短路）：Top-8 低于 0.74 管线故障线 -> 显著下降趋势 ->
            下降且综合分<0.40 -> 历史均值跌幅超动态阈值 -> URGENT 告警。返回 (是否重训, 理由)。
            """
        if len(self.learning_history) < self.min_history:
            return (
                False,
                f"Insufficient history ({len(self.learning_history)} < {self.min_history})",
            )

        recent = self.evaluate_recent_performance()
        early = self.evaluate_recent_performance(window=max(1, self.window // 2))
        dyn_thresh_info = self.calculate_dynamic_threshold()
        dyn_threshold = dyn_thresh_info["dynamic_threshold"]
        mk = self._mk_trend_recent()
        comp = self.compute_comprehensive_score()

        # === V10.8 摘帽改造: Top-8 显著低于随机基线 -> 管线故障, 触发重训 ===
        recent_records = self.learning_history[-self.window :]
        using_top8 = any("top8_accuracy" in r for r in recent_records)
        if using_top8 and recent["accuracy"] < _TOP8_ALERT_BELOW:
            return True, (
                f"[Top-8 基线] 样本外 Top-8 命中 {recent['accuracy']:.4f} 显著低于随机基线 {_TOP8_BASELINE}, "
                f"疑似特征/数据管线故障, 触发重训以恢复"
            )

        if recent["count"] == 0:
            return False, "No recent valid evaluation data"

        if mk["trend"] in ("decreasing", "declining") and mk["significant"]:
            return True, (
                f"[Mann-Kendall] Detected {'non-' if mk['trend']=='decreasing' else ''}significant declining trend "
                f"(tau={mk['tau']:.4f}, p={mk['p_value']:.4f}), "
                f"recent accuracy={recent['accuracy']:.4f}, comprehensive score={comp['comprehensive_score']:.4f}"
            )

        if mk["trend"] in ("declining", "decreasing"):
            # 【2026-08-30 修复 P1】旧阈值 0.12 按旧公式(含×2放大、饱和≈0.95)标定，
            # 在新分数域(稳态≈0.65/重退化<0.40)下几乎永不到达 → 该重训判据成死分支。
            # 同步为 0.40(与 check_performance_alert 的 Top-8 重退化线一致)。
            if comp["comprehensive_score"] < 0.40:
                return True, (
                    f"[Comprehensive judgment] Declining trend(tau={mk['tau']:.4f}) + "
                    f"low comprehensive score({comp['comprehensive_score']:.4f}), recommend retraining"
                )

        # 【2026-08-30 修复 P0】口径感知：历史均值比较必须与近期同一口径，
        # 避免旧口径记录(acc≈0.15-0.27)把 hist_avg 拉低导致 drop 计算失真。
        all_accs = self._metric_accuracy_series()
        if len(all_accs) >= 2 * self.min_history:
            historical_accs = all_accs[: -self.window]
            if historical_accs:
                hist_avg = float(np.mean(historical_accs))
                drop = hist_avg - recent["accuracy"]
                if drop > dyn_threshold:
                    return True, (
                        f"[Dynamic threshold] Accuracy drop exceeds dynamic threshold "
                        f"(historical avg {hist_avg:.4f} -> recent avg {recent['accuracy']:.4f}, "
                        f"drop {drop:.4f}, dynamic threshold {dyn_threshold:.4f}, "
                        f"volatility CV={dyn_thresh_info['volatility']:.4f})"
                    )

        alert = self.check_performance_alert()
        if alert["alert_level"] == AlertLevel.URGENT.value:
            return True, (
                f"[URGENT alert] {'; '.join(alert['reasons'])}. "
                f"Recommend immediate retraining to restore model performance."
            )

        return False, (
            f"Performance good (recent avg {recent['accuracy']:.4f}, "
            f"trend={mk['trend']}, comprehensive score={comp['comprehensive_score']:.4f}, "
            f"dynamic threshold={dyn_threshold:.4f})"
        )

    def decide_learning_action(self) -> Dict[str, Any]:
        """根据证据选择下一步学习动作，并返回可审计的决策轨迹。

        这是规则化的决策层，不把随机探索误报为学习；任何自动动作都必须
        能追溯到样本量、趋势、告警和重训判据。
        """
        performance = self.evaluate_recent_performance()
        alert = self.check_performance_alert()
        should_retrain, retrain_reason = self.should_trigger_retrain()
        weakness = self.diagnose_weaknesses()
        sample_size = int(performance.get("count", 0))
        trend = performance.get("trend", "unknown")

        if sample_size < self.min_history:
            action = "collect_more_data"
            rationale = f"样本不足: {sample_size} < {self.min_history}"
        elif weakness.get(
            "status"
        ) == "actionable" and "severe_model_position_failure" in weakness.get("logic_signals", []):
            action = "logic_diagnosis_and_full_retrain"
            rationale = "检测到严重的模型×位置失败，先诊断融合逻辑，再执行全量重训"
        elif alert.get("alert_level") == AlertLevel.URGENT.value or should_retrain:
            action = "full_retrain"
            rationale = retrain_reason
        elif weakness.get("status") == "actionable":
            action = "logic_adjustment_and_validation"
            rationale = "检测到位置或模型特异性薄弱，调整融合权重并进行样本外验证"
        elif trend in ("declining", "decreasing"):
            action = "incremental_retrain"
            rationale = "趋势下降但尚未达到全量重训门槛，先进行增量适应并验证"
        else:
            action = "monitor_and_validate"
            rationale = "表现稳定，继续样本外验证并等待新反馈"

        confidence = min(0.95, sample_size / max(sample_size + self.window, 1))
        # 问题B加重项: 默认 confidence 是样本量函数(样本充分度), 非证据强度。
        # 对 severe 动作改用族wise p 反推的置信度 -> 真正反映"非噪声"的证据强度。
        if action == "logic_diagnosis_and_full_retrain":
            swp = weakness.get("severe_familywise_p")
            if isinstance(swp, (int, float)):
                confidence = round(min(0.95, max(0.0, 1.0 - float(swp))), 4)
        decision = {
            "id": f"DEC-{uuid.uuid4().hex[:10].upper()}",
            "timestamp": datetime.now().isoformat(),
            "action": action,
            "confidence": round(float(confidence), 4),
            "rationale": rationale,
            "evidence": {
                "sample_size": sample_size,
                "min_history": self.min_history,
                "accuracy": performance.get("accuracy", 0.0),
                "trend": trend,
                "alert_level": alert.get("alert_level"),
                "should_retrain": should_retrain,
                "retrain_reason": retrain_reason,
                "weakness_status": weakness.get("status"),
                "weak_positions": weakness.get("weak_positions", []),
                "weak_models": weakness.get("weak_models", []),
                "logic_signals": weakness.get("logic_signals", []),
            },
            "next_check": "下一期真实开奖对账后重新评估",
        }
        try:
            _DECISION_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            history = []
            if _DECISION_HISTORY_PATH.exists():
                raw = json.loads(_DECISION_HISTORY_PATH.read_text(encoding="utf-8"))
                history = raw if isinstance(raw, list) else []
            history.append(decision)
            _DECISION_HISTORY_PATH.write_text(
                json.dumps(history[-100:], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"[SelfLearning] 学习决策轨迹保存失败: {exc}")
        return decision

    def _determine_priority(
        self, accuracy_drop_pct: float, current_acc: float, trend: str
    ) -> SuggestionPriority:
        """按跌幅/当前命中率/趋势映射建议优先级（URGENT/IMPORTANT/REGULAR）。"""

        if accuracy_drop_pct > 0.10 or current_acc <= self.urgent_accuracy:
            return SuggestionPriority.URGENT
        if (
            accuracy_drop_pct > 0.05
            or current_acc <= self.warning_accuracy
            or trend in ("decreasing", "declining")
        ):
            return SuggestionPriority.IMPORTANT
        return SuggestionPriority.REGULAR

    def _estimate_optimization_effect(
        self,
        category: str,
        current_acc: float,
        historical_stats: Optional[Dict[str, float]] = None,
    ) -> Tuple[float, float, float, float]:
        """按建议类别取基础效果三元组并按当前命中率缩放；有同类历史实测效果时按 0.4/0.6
            融合并校准置信度。返回 (low, mid, high, confidence)。
            """
        base_effects = {
            "n_estimators_increase": (0.01, 0.03, 0.06, 0.65),
            "n_estimators_decrease": (-0.005, 0.005, 0.02, 0.45),
            "max_depth_adjust": (0.005, 0.02, 0.05, 0.55),
            "learning_rate_adjust": (0.005, 0.025, 0.05, 0.60),
            "data_quality_fix": (0.03, 0.08, 0.15, 0.75),
            "feature_engineering": (0.02, 0.05, 0.12, 0.65),
            "retraining_full": (0.02, 0.06, 0.12, 0.70),
            "regularization": (0.01, 0.03, 0.07, 0.55),
            "cross_validation": (0.005, 0.015, 0.04, 0.70),
            "ensemble_expansion": (0.01, 0.04, 0.09, 0.60),
            "incremental_learning": (0.005, 0.02, 0.05, 0.55),
        }

        defaults = (0.01, 0.03, 0.06, 0.50)
        low, mid, high, conf = base_effects.get(category, defaults)

        if current_acc < self.urgent_accuracy:
            scale = 1.8
        elif current_acc < self.warning_accuracy:
            scale = 1.4
        elif current_acc > self.warning_accuracy + 0.08:
            scale = 0.6
        else:
            scale = 1.0

        low *= scale
        mid *= scale
        high *= scale

        if historical_stats and historical_stats.get("avg_actual_effect") is not None:
            hist_eff = abs(historical_stats["avg_actual_effect"])
            pos_rate = historical_stats.get("positive_effect_rate", 50) / 100.0
            mid = mid * 0.4 + hist_eff * 0.6
            low = min(low, mid * 0.3)
            high = max(high, mid * 2.0)
            conf = conf * 0.5 + pos_rate * 0.5

        conf = max(0.25, min(0.95, conf))
        return round(low, 4), round(mid, 4), round(high, 4), round(conf, 3)

    def _compute_accuracy_drop(self) -> Tuple[float, float, float]:
        # 【2026-08-30 修复 P0】口径感知：peak 必须取与近期同一口径的序列，
        # 否则旧口径记录(acc≈0.15-0.27)会污染 max/均值对比。
        """口径隔离的峰值->近期跌幅 (绝对, 相对, 峰值)；有效样本 <3 返回 (0,0,0)。"""

        all_accs = self._metric_accuracy_series()
        if len(all_accs) < 3:
            return 0.0, 0.0, 0.0

        peak = float(np.max(all_accs))
        recent = self.evaluate_recent_performance()
        current = recent["accuracy"]

        if peak <= 0:
            return 0.0, 0.0, peak

        drop_abs = peak - current
        drop_pct = drop_abs / peak
        return drop_abs, drop_pct, peak

    def _generate_parameter_suggestions(
        self,
        perf: Dict[str, Any],
        mk: Dict[str, Any],
        comp: Dict[str, Any],
        alert: Dict[str, Any],
    ) -> List[OptimizationSuggestion]:
        suggestions: List[OptimizationSuggestion] = []
        acc = perf["accuracy"]
        std = perf["std"]
        trend = mk.get("trend", "unknown")
        drop_abs, drop_pct, peak = self._compute_accuracy_drop()
        priority = self._determine_priority(drop_pct, acc, trend)
        hist_stats = self._get_similar_historical_stats(category_prefix="param")

        for param_name, knowledge in _PARAMETER_KNOWLEDGE_BASE.items():
            default_val = knowledge["default"]
            config_key = {
                "max_depth": "stacking.base_config.max_depth",
                "learning_rate": "stacking.base_config.learning_rate",
                "n_estimators": "stacking.base_config.n_estimators",
            }.get(param_name, f"stacking.base_config.{param_name}")
            current_config_value = get_model_config().get(config_key, default_val)
            try:
                current_config_value = float(current_config_value)
                if param_name in ("max_depth", "n_estimators"):
                    current_config_value = int(round(current_config_value))
            except (TypeError, ValueError):
                current_config_value = default_val
            matched_rule = None

            for rule in knowledge["rules"]:
                cond = rule["condition"]
                try:
                    # 改用 AST 白名单安全求值，替代裸 eval（globals 缺 __builtins__ 禁用会被注入）
                    from src.core.utils.safe_eval import safe_eval

                    cond_eval = safe_eval(
                        cond,
                        {
                            "accuracy": acc,
                            "std": std,
                            "trend": trend,
                            "drop_pct": drop_pct,
                            "peak": peak,
                        },
                    )
                    if cond_eval:
                        matched_rule = rule
                        break
                except Exception:
                    logger.warning('[silent-except] src/core/self_learning.py:L1398 in _generate_parameter_suggestions: Exception 异常被静默吞掉，已留痕', exc_info=True)
                    continue

            if matched_rule is None:
                continue

            action = matched_rule["action"]
            factor = matched_rule["factor"]

            if action == "increase":
                rec_val = current_config_value * factor
            elif action == "decrease":
                rec_val = current_config_value * factor
            elif action == "fine_tune":
                rec_val = current_config_value * factor
            else:
                rec_val = default_val

            rec_val = max(knowledge["min"], min(knowledge["max"], rec_val))
            range_margin = (knowledge["max"] - knowledge["min"]) * 0.2
            range_lo = max(knowledge["min"], rec_val - range_margin)
            range_hi = min(knowledge["max"], rec_val + range_margin)

            cat_key = f"{param_name}_{action}"
            eff_low, eff_mid, eff_high, eff_conf = self._estimate_optimization_effect(
                cat_key, acc, hist_stats
            )

            sug = OptimizationSuggestion(
                category=f"parameter_{param_name}",
                priority=priority,
                title=f"Adjust {param_name}: {current_config_value} -> {int(rec_val) if rec_val == int(rec_val) else rec_val}",
                description=matched_rule["reason"],
                parameter_name=param_name,
                current_value=current_config_value,
                recommended_value=rec_val,
                value_range_min=round(range_lo, 4),
                value_range_max=round(range_hi, 4),
                unit="" if param_name != "learning_rate" else "",
                estimated_improvement_low=eff_low,
                estimated_improvement_mid=eff_mid,
                estimated_improvement_high=eff_high,
                confidence_level=eff_conf,
                reasoning=(
                    f"Current accuracy={acc:.4f}(peak={peak:.4f}, drop={drop_pct*100:.1f}%), "
                    f"volatility(std)={std:.4f}, trend={trend}. "
                    f"Matched rule: {matched_rule['reason']}"
                ),
                source_metrics={
                    "accuracy": acc,
                    "peak": peak,
                    "drop_pct": drop_pct,
                    "std": std,
                    "trend": trend,
                },
            )
            suggestions.append(sug)

        return suggestions

    def _generate_data_and_model_suggestions(
        self,
        perf: Dict[str, Any],
        mk: Dict[str, Any],
        comp: Dict[str, Any],
        alert: Dict[str, Any],
    ) -> List[OptimizationSuggestion]:
        suggestions: List[OptimizationSuggestion] = []
        acc = perf["accuracy"]
        std = perf["std"]
        trend = mk.get("trend", "unknown")
        drop_abs, drop_pct, peak = self._compute_accuracy_drop()
        hist_stats = self._get_similar_historical_stats(category_prefix="model")
        # 【2026-08-30 修复 S2】口径探测: 近期是否属于 Top-8 命中率口径, 用于选择正确的
        # 波动阈值 / 基线判断, 消除旧口径硬编码(0.06/0.15)在 Top-8 口径下的误触发。
        _using_top8 = any(
            "top8_accuracy" in r for r in self.learning_history[-self.window :]
        )

        if alert["alert_level"] == AlertLevel.URGENT.value:
            eff_l, eff_m, eff_h, eff_c = self._estimate_optimization_effect(
                "retraining_full", acc, hist_stats
            )
            suggestions.append(
                OptimizationSuggestion(
                    category="model_retraining",
                    priority=SuggestionPriority.URGENT,
                    title="Execute full model retraining",
                    description=(
                        "Currently in URGENT state, need immediate retraining. "
                        "Recommend checking data source quality then full retrain with latest data."
                    ),
                    estimated_improvement_low=eff_l,
                    estimated_improvement_mid=eff_m,
                    estimated_improvement_high=eff_h,
                    confidence_level=eff_c,
                    reasoning=(
                        f"accuracy={acc:.4f} below urgent line {self.urgent_accuracy}, "
                        f"dropped {drop_pct*100:.1f}% from peak {peak:.4f}"
                    ),
                    source_metrics={
                        "accuracy": acc,
                        "alert_level": alert["alert_level"],
                        "drop_pct": drop_pct,
                    },
                )
            )

            eff_l2, eff_m2, eff_h2, eff_c2 = self._estimate_optimization_effect(
                "data_quality_fix", acc, hist_stats
            )
            suggestions.append(
                OptimizationSuggestion(
                    category="data_quality",
                    priority=SuggestionPriority.URGENT,
                    title="Comprehensive review of data source quality and timeliness",
                    description=(
                        "In URGENT state, must first rule out data issues. Check: "
                        "(1) Is data up-to-date (2) Are there outliers (3) Has feature engineering pipeline degraded"
                    ),
                    estimated_improvement_low=eff_l2,
                    estimated_improvement_mid=eff_m2,
                    estimated_improvement_high=eff_h2,
                    confidence_level=eff_c2,
                    reasoning="Root cause analysis for URGENT state usually points to data quality or concept drift",
                    source_metrics={"accuracy": acc},
                )
            )

        if trend in ("declining", "decreasing"):
            sig_mark = "(statistically significant)" if mk.get("significant") else ""
            pri = SuggestionPriority.IMPORTANT if drop_pct <= 0.10 else SuggestionPriority.URGENT
            eff_l, eff_m, eff_h, eff_c = self._estimate_optimization_effect(
                "incremental_learning", acc, hist_stats
            )
            suggestions.append(
                OptimizationSuggestion(
                    category="strategy_incremental",
                    priority=pri,
                    title=f"Enable incremental learning strategy to counter declining trend{sig_mark}",
                    description=(
                        f"Detected accuracy declining trend (tau={mk['tau']:.4f}), "
                        f"recommend enabling incremental or online learning to continuously adapt to data distribution changes."
                    ),
                    estimated_improvement_low=eff_l,
                    estimated_improvement_mid=eff_m,
                    estimated_improvement_high=eff_h,
                    confidence_level=eff_c,
                    reasoning=f"Mann-Kendall tau={mk['tau']:.4f}, p={mk['p_value']:.4f}, trend={trend}",
                    source_metrics={
                        "tau": mk.get("tau", 0),
                        "p_value": mk.get("p_value", 1),
                        "trend": trend,
                        "significant": mk.get("significant", False),
                    },
                )
            )

        if std > (_TOP8_STD_HIGH if _using_top8 else _OLD_STD_HIGH):
            pri = self._determine_priority(drop_pct, acc, trend)
            eff_l, eff_m, eff_h, eff_c = self._estimate_optimization_effect(
                "regularization", acc, hist_stats
            )
            _std_threshold = _TOP8_STD_HIGH if _using_top8 else _OLD_STD_HIGH
            suggestions.append(
                OptimizationSuggestion(
                    category="stability_regularization",
                    priority=pri,
                    title=f"Enhance regularization to reduce volatility (std={std:.4f})",
                    description=(
                        f"Detected high volatility (CV={self.calculate_dynamic_threshold()['volatility']:.4f}). "
                        "Recommendations: (1) Increase L1/L2 regularization strength "
                        "(2) Raise cross-validation folds to 8-10 (3) Check training data consistency"
                    ),
                    estimated_improvement_low=eff_l,
                    estimated_improvement_mid=eff_m,
                    estimated_improvement_high=eff_h,
                    confidence_level=eff_c,
                    reasoning=f"Standard deviation={std:.4f} exceeds threshold {_std_threshold}, indicating model instability",
                    source_metrics={"std": std, "accuracy": acc},
                )
            )

        if acc < self.urgent_accuracy:
            pri = SuggestionPriority.URGENT
            eff_l, eff_m, eff_h, eff_c = self._estimate_optimization_effect(
                "feature_engineering", acc, hist_stats
            )
            suggestions.append(
                OptimizationSuggestion(
                    category="model_diagnosis",
                    priority=pri,
                    title=f"Full diagnosis of model architecture (accuracy only {acc:.4f})",
                    description=(
                        "Extremely low accuracy requires systematic investigation: "
                        "(1) Feature engineering quality and correlation analysis "
                        "(2) Whether model architecture matches problem complexity "
                        "(3) Label annotation quality and consistency (4) Data leakage check"
                    ),
                    estimated_improvement_low=eff_l,
                    estimated_improvement_mid=eff_m,
                    estimated_improvement_high=eff_h,
                    confidence_level=eff_c,
                    reasoning=f"Accuracy {acc:.4f} below urgent line {self.urgent_accuracy}, possible systemic issues",
                    source_metrics={"accuracy": acc},
                )
            )
        elif acc < self.warning_accuracy:
            pri = SuggestionPriority.IMPORTANT
            eff_l, eff_m, eff_h, eff_c = self._estimate_optimization_effect(
                "feature_engineering", acc, hist_stats
            )
            suggestions.append(
                OptimizationSuggestion(
                    category="feature_enhancement",
                    priority=pri,
                    title=f"Expand feature engineering or try different base models (accuracy={acc:.4f})",
                    description=(
                        "Accuracy at low level. Recommendations: "
                        "(1) Introduce more temporal features (lag terms, rolling statistics) "
                        "(2) Try deep learning methods (3) Adjust ensemble weight allocation strategy"
                    ),
                    estimated_improvement_low=eff_l,
                    estimated_improvement_mid=eff_m,
                    estimated_improvement_high=eff_h,
                    confidence_level=eff_c,
                    reasoning="Accuracy below warning line, significant room for improvement",
                    source_metrics={"accuracy": acc},
                )
            )
        elif acc > self.warning_accuracy + 0.08:
            pri = SuggestionPriority.REGULAR
            eff_l, eff_m, eff_h, eff_c = self._estimate_optimization_effect(
                "ensemble_expansion", acc, hist_stats
            )
            suggestions.append(
                OptimizationSuggestion(
                    category="performance_fine_tuning",
                    priority=pri,
                    title=f"Fine-tune high-performance model (accuracy={acc:.4f})",
                    description=(
                        "Model performing well, further exploration possible: "
                        "(1) Reduce learning rate to 0.01-0.03 for fine-tuning "
                        "(2) Integrate more heterogeneous weak classifiers "
                        "(3) Deep analysis of high-confidence predictions"
                    ),
                    estimated_improvement_low=eff_l,
                    estimated_improvement_mid=eff_m,
                    estimated_improvement_high=eff_h,
                    confidence_level=eff_c,
                    reasoning="Accuracy significantly above baseline, entering fine-tuning phase",
                    source_metrics={"accuracy": acc},
                )
            )

        if comp["comprehensive_score"] < 0.40 and acc > (_TOP8_ALERT_BELOW if _using_top8 else 0.15):
            pri = SuggestionPriority.IMPORTANT
            eff_l, eff_m, eff_h, eff_c = self._estimate_optimization_effect(
                "cross_validation", acc, hist_stats
            )
            missing = []
            if "hit_rate" not in comp.get("metrics_available", []):
                missing.append("hit_rate")
            if "confidence" not in comp.get("metrics_available", []):
                missing.append("confidence")
            miss_text = f", missing {', '.join(missing)} records" if missing else ""

            suggestions.append(
                OptimizationSuggestion(
                    category="metric_completeness",
                    priority=pri,
                    title=f"Supplement missing metrics to improve comprehensive scoring (current={comp['comprehensive_score']:.4f}){miss_text}",
                    description=(
                        f"While accuracy is acceptable ({acc:.4f}), comprehensive score is low. "
                        f"Please ensure hit_rate and confidence are recorded during evaluation for more complete assessment."
                    ),
                    estimated_improvement_low=eff_l,
                    estimated_improvement_mid=eff_m,
                    estimated_improvement_high=eff_h,
                    confidence_level=eff_c,
                    reasoning=f"Comprehensive score={comp['comprehensive_score']:.4f}<0.40 threshold, available metrics={comp.get('metrics_available', [])}",
                    source_metrics={
                        "comprehensive_score": comp["comprehensive_score"],
                        "accuracy": acc,
                    },
                )
            )

        return suggestions

    def _get_similar_historical_stats(
        self, category_prefix: str = ""
    ) -> Optional[Dict[str, float]]:
        """汇总同类(类别前缀匹配)已落地建议的实际效果统计；无样本返回 None。"""

        relevant = [
            r
            for r in self.suggestion_history
            if r.get("status") == "applied"
            and "actual_effect" in r
            and r["actual_effect"] is not None
            and (not category_prefix or category_prefix in r.get("category", ""))
        ]
        if not relevant:
            return None
        effects = [r["actual_effect"] for r in relevant]
        return {
            "avg_actual_effect": float(np.mean(effects)),
            "median_actual_effect": float(np.median(effects)),
            "effect_sample_size": len(effects),
            "positive_effect_rate": sum(1 for e in effects if e > 0) / len(effects),
        }

    def generate_structured_suggestions(self) -> List[OptimizationSuggestion]:
        suggestions: List[OptimizationSuggestion] = []

        perf = self.evaluate_recent_performance()
        mk = self._mk_trend_recent()
        comp = self.compute_comprehensive_score()
        alert = self.check_performance_alert()

        if perf["count"] == 0:
            suggestions.append(
                OptimizationSuggestion(
                    category="system",
                    priority=SuggestionPriority.REGULAR,
                    title="Initialize system: complete first training",
                    description="History empty, recommend completing at least one full training to establish baseline.",
                    confidence_level=0.90,
                    reasoning="No historical evaluation data",
                )
            )
            self._persist_suggestions(suggestions)
            return suggestions

        edge_sugs = self._generate_edge_suggestions()

        # [F-08] 检测是否处于 NO_EDGE 状态（i.i.d. 下常态：无可预判边缘）
        edge = self.detect_edge()
        is_no_edge = not edge.get("edge_detected", False)

        param_sugs = self._generate_parameter_suggestions(perf, mk, comp, alert)
        model_sugs = self._generate_data_and_model_suggestions(perf, mk, comp, alert)

        if is_no_edge:
            # NO_EDGE 状态下，将参数/模型调优建议降级为探索性，避免与"无可预判边缘"结论矛盾
            for sug in param_sugs + model_sugs:
                sug.category = f"exploratory_{sug.category}"
                sug.description = f"[探索性建议 - 当前未检出可预判边缘] {sug.description}"
                sug.confidence_level = min(sug.confidence_level, 0.3)

        # 【2026-08-24·阶段2】经验驱动的策略类建议(ensemble_weights) 合并
        strategy_sugs = self._generate_strategy_suggestions()

        # 【2026-08-24·客户诉求】自动特征学习闭环第 5 类建议: add/drop features
        # 来自 auto_feature_learner 的 invalid_feature_mask.json(甄别无效) 与
        # auto_feature_discoveries.json(过三门候选)。默认经 feature_policy.json 解耦落地，
        # auto_apply 关闭时不动作。仅当 config feature_auto_learning.* 开启且过门才产出。
        feature_sugs = self._generate_feature_suggestions()

        # 【2026-08-24·客户诉求】多窗口最优融合的融合方式决策(第 6 类 fusion_action)
        fusion_sugs = self._generate_fusion_suggestions()

        # 【2026-08-24·范式二】短窗结构突变建议 (第 7 类 short_window_break)
        # 客户长期诉求的精确落地: 长期均匀≠短期均匀, 短窗(10期)内 digit 频率可能
        # 对均匀局部偏离, 是可被检测/利用的真实结构。本类建议把 StructuralBreakMonitor
        # 的短窗突变结论转成自学习"思考"动作, 经 auto_apply 门控 + A/B 待命落地。
        swb_sugs = self._generate_short_window_break_suggestions()

        # 【2026-08-27·客户诉求】经验回放建议 (第 8 类 experience_replay)
        # 核心哲学: 不先验定义噪声/上限。某信号即便曾被 FDR 判为"噪声/不通过"，
        # 只要经验回放库里跨多次部署的真实样本外战绩(Wilson 下界)稳定高于基线，
        # 即视为可信任信号，建议提升融合权重/重新纳入可信集——让经验而非先验裁决。
        er_sugs = self._generate_experience_replay_suggestions()

        # 【2026-09-01·客户诉求】号码变化点事件洞察建议 (第 9 类 changepoint_insight)
        # 消费 changepoint_ledger 的事件级台账: 观测期事件 + 后验甄别 continue 的
        # 突破口候选。诚实纪律: 仅建议不动作, 生产裁定必须经验回放 Wilson 门。
        cp_sugs = self._generate_changepoint_suggestions()

        # 【2026-09-02·客户诉求】偏振状态观测建议 (第 10 类 polarization_state)
        # 消费 polarization_state.json (Layer D 只读读数: D3 记忆 + D4 回复力总闸)。
        # 属"变化感知器"标注，非 param/model 调优 -> 不入 is_no_edge 降级循环，系统不被 i.i.d. 锁死。
        pol_sugs = self._generate_polarization_state_suggestions()

        # 【2026-09-02·客户诉求】方向裁决建议 (第 11 类 direction_arbiter)
        # 消费 direction_arbiter.json (Layer D · D2 三方向 OOS+置换+FDR)。同类"变化感知器"标注。
        arb_sugs = self._generate_direction_arbiter_suggestions()

        # 【2026-09-02·客户诉求】体制切换利用建议 (第 12 类 regime_exploiter)
        # 消费 regime_exploiter.json (Layer D · D5，门控休眠)。休眠态返回空列表(不制造噪声)。
        reg_sugs = self._generate_regime_exploiter_suggestions()

        all_sugs = (
            edge_sugs
            + param_sugs
            + model_sugs
            + strategy_sugs
            + feature_sugs
            + fusion_sugs
            + swb_sugs
            + er_sugs
            + cp_sugs
            + pol_sugs
            + arb_sugs
            + reg_sugs
        )
        all_sugs.sort(key=lambda s: (s.priority.value, -s.estimated_improvement_mid), reverse=True)

        seen_keys = set()
        for sug in all_sugs:
            # 经验回放允许同一类别下按 name 各保留一条(逐模型/逐特征组独立裁决)，
            # 避免"类别去重"吞掉 stacking/copula 等多模型判别建议；其余类别仍按类别去重。
            if sug.category == "experience_replay":
                # 【2026-08-27 审计修复】去重键纳入 dim，避免同 name 跨维度(strategy/
                # feature_group/model)被合并吞掉——例如 by_model[stacking] 与 by_strategy
                # 同名项冲突时仅保留先处理者，导致真正的 per-model 调权建议丢失。
                _sm = (getattr(sug, "source_metrics", None) or {})
                _key = ("experience_replay", _sm.get("dim"), _sm.get("name"))
            elif sug.category == "changepoint_insight":
                # 变化点事件按位置独立保留(观测中事件与突破口候选可并存)
                _sm = (getattr(sug, "source_metrics", None) or {})
                _key = ("changepoint_insight", _sm.get("position"), _sm.get("action"))
            else:
                _key = sug.category
            if _key not in seen_keys:
                suggestions.append(sug)
                seen_keys.add(_key)

        self._persist_suggestions(suggestions)
        return suggestions

    def _load_group_ablation(self) -> Dict[str, Any]:
        """读取特征组消融影子实验结果（Stage 0 归因底座，只读）。

        merit_ledger 的 by_feature_group 中，各组始终同时启用 ⇒ 100% 共现 ⇒
        无法把战绩归因到单个组。消融实验提供单组的独立增益估计，用于交叉验证。
        返回 {"groups": {组名: {"delta":.., "ci_low":.., "ci_high":.., "n_samples":..}},
              "baseline_top8":.., "cycle":..}；文件缺失/损坏时返回 {}。
        """
        try:
            from src.core.features.group_ablation import OUTPUT_PATH as _ABL_PATH
        except Exception:
            return {}
        try:
            if not _ABL_PATH.exists():
                return {}
            import json as _json

            d = _json.loads(_ABL_PATH.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _ablation_conflict(abl_stat: Dict[str, Any], action: str) -> bool:
        """消融证据与经验裁决是否冲突（置信区间整体与裁决方向相反）。"""
        try:
            lo = float(abl_stat.get("ci_low", 0.0))
            hi = float(abl_stat.get("ci_high", 0.0))
        except Exception:
            return False
        if action == "boost":
            return hi < 0  # 声称该组有益，但消融显示其贡献显著为负
        if action == "degrade":
            return lo > 0  # 声称该组无益，但消融显示其贡献显著为正
        return False

    def _generate_experience_replay_suggestions(self) -> List["OptimizationSuggestion"]:
        """【2026-08-27·客户诉求】经验回放建议 (第 8 类)。

        不先验定义噪声/上限。读取经验回放库的 merit_ledger，对任一策略/特征组：
        若其跨多次部署的真实样本外命中率的 Wilson 置信下界稳定高于长期基线(0.80)，
        即便它曾被 FDR/置换门「判为噪声/不通过」，也应由经验裁决为可信任信号，
        建议提升其融合权重或重新纳入可信信号集。反之，若经验战绩长期低于基线，
        亦由经验判定为弱信号，无需先验宣布。
        """
        out: List["OptimizationSuggestion"] = []
        try:
            from src.core.learning.experience_replay import merit_ledger

            ledger = merit_ledger(min_deployments=3)
        except Exception:
            return out

        baseline = 0.80
        # 特征组消融影子实验证据（Stage 0；缺失时不影响原逻辑）
        _ablation = self._load_group_ablation()
        if _ablation.get("groups"):
            logger.info(
                f"[组消融] 已载入 {len(_ablation['groups'])} 组的消融证据 "
                f"(cycle={_ablation.get('cycle')}, 基线={_ablation.get('baseline_top8')})；"
                f"注意：消融为分布外输入的影子度量，仅作交叉验证，不作因果结论"
            )
        # 同时审视「策略」「特征组」「模型」三个维度的经验战绩。
        # by_model 为最细粒度：直接甄别 stacking/copula/hmm/mamba/itransformer/bayesian 谁真可信。
        for dim, table in (
            ("strategy", ledger.get("by_strategy", {})),
            ("feature_group", ledger.get("by_feature_group", {})),
            ("model", ledger.get("by_model", {})),
        ):
            for name, stat in table.items():
                if not stat.get("credible"):
                    continue
                # 防御：避免位置键(wan/qian/...)被误当作策略/特征组进入闭环
                if name in ("wan", "qian", "bai", "shi", "ge"):
                    continue
                # ensemble 非 6 模型融合权重键(消费端 _known_union 不含)，落 decisions 必被忽略，跳过避免噪声
                if name == "ensemble":
                    continue

                # 【2026-08-30 Stage 0】特征组维度用消融影子实验交叉验证。
                # 原因：by_feature_group 中各组 100% 共现，无法单独归因；消融提供独立估计。
                # 冲突时抑制该条调权建议（避免"盲调"），并如实记录冲突证据。
                _abl_stat = None
                if dim == "feature_group":
                    _key = name[3:] if str(name).startswith("fg:") else str(name)
                    _abl_stat = (_ablation.get("groups") or {}).get(_key)

                rate = stat.get("oos_hit_rate", 0.0)
                lo = stat.get("wilson_lower", 0.0)
                n = stat.get("deployments", 0)
                # 经验裁决：下界稳定高于基线 → 可信任（即便曾被先验判为噪声）
                if lo > baseline:
                    if _abl_stat is not None and self._ablation_conflict(_abl_stat, "boost"):
                        logger.warning(
                            f"[经验回放×消融冲突] feature_group[{name}] 经验战绩超基线，"
                            f"但消融显示其贡献显著为负(Δ={_abl_stat.get('delta')}, "
                            f"CI=[{_abl_stat.get('ci_low')},{_abl_stat.get('ci_high')}])；"
                            f"抑制提权建议，留待更多证据"
                        )
                        continue
                    # 经验权重调整量：与「超出基线的幅度」正相关，但有界（≤+0.08），
                    # 预测器消费时会再次 clamp([0.03,0.60]) 并归一化，绝不破坏 6 模型融合契约。
                    _adj = round(min(0.08, max(0.02, (lo - baseline) * 0.5)), 3)
                    _sm = {
                        "dim": dim,
                        "name": name,
                        "action": "boost",
                        "weight_adjust": _adj,
                        "oos_hit_rate": rate,
                        "wilson_lower": lo,
                        "deployments": n,
                    }
                    out.append(
                        OptimizationSuggestion(
                            category="experience_replay",
                            priority=SuggestionPriority.IMPORTANT,
                            title=f"经验回放: {dim}[{name}] 实战战绩稳定超基线",
                            description=(
                                f"{dim} [{name}] 跨 {n} 次部署的样本外 Top-8 命中率 "
                                f"{rate:.1%} (Wilson 下界 {lo:.1%} > 基线 {baseline:.0%})。"
                                f"即便曾被 FDR/置换门判为噪声，经验证据显示其为可信任信号，"
                                f"建议提升融合权重(Δw=+{_adj:.2f})或重新纳入可信信号集。"
                            ),
                            confidence_level=round(min(0.95, 0.6 + (lo - baseline) * 2.0), 2),
                            reasoning=(
                                f"经验回放 merit_ledger: n={n}, hits={stat.get('hits')}, "
                                f"wilson_lower={lo:.4f} > baseline; 先验否决被经验证据覆盖。"
                            ),
                            source_metrics=_sm,
                        )
                    )
                # 经验裁决：上界稳定低于基线 → 由经验判为弱信号（非先验宣布）
                elif stat.get("wilson_upper", 1.0) < baseline:
                    if _abl_stat is not None and self._ablation_conflict(_abl_stat, "degrade"):
                        logger.warning(
                            f"[经验回放×消融冲突] feature_group[{name}] 经验战绩低于基线，"
                            f"但消融显示其贡献显著为正(Δ={_abl_stat.get('delta')}, "
                            f"CI=[{_abl_stat.get('ci_low')},{_abl_stat.get('ci_high')}])；"
                            f"抑制降权建议，留待更多证据"
                        )
                        continue
                    # 经验降权量：与「低于基线的幅度」正相关，有界（≥−0.08）
                    _adj = -round(
                        min(0.08, max(0.02, (baseline - stat.get("wilson_upper", 0)) * 0.5)), 3
                    )
                    _sm = {
                        "dim": dim,
                        "name": name,
                        "action": "degrade",
                        "weight_adjust": _adj,
                        "oos_hit_rate": rate,
                        "wilson_upper": stat.get("wilson_upper", 0),
                        "deployments": n,
                    }
                    out.append(
                        OptimizationSuggestion(
                            category="experience_replay",
                            priority=SuggestionPriority.REGULAR,
                            title=f"经验回放: {dim}[{name}] 实战战绩弱于基线",
                            description=(
                                f"{dim} [{name}] 跨 {n} 次部署样本外命中率 {rate:.1%} "
                                f"(Wilson 上界 {stat.get('wilson_upper', 0):.1%} < 基线 {baseline:.0%})。"
                                f"由经验判为弱信号，建议降低权重(Δw={_adj:.2f})或暂停使用"
                                f"（依据真实战绩，非先验假设）。"
                            ),
                            confidence_level=0.55,
                            reasoning=(
                                f"经验回放 merit_ledger: n={n}, wilson_upper={stat.get('wilson_upper')} "
                                f"< baseline; 经验证据支持降权。"
                            ),
                            source_metrics=_sm,
                        )
                    )
        # 【自纠正·2026-08-27 复检】每周期用当前 merit 重算并覆写经验回放策略文件，
        # 使 6 模型融合权重始终反映最新真实样本外战绩（中立模型决策自动剔除，杜绝陈旧残留）。
        try:
            from src.core.learning.experience_replay import sync_experience_replay_policy as _sync

            _sync()
        except Exception as e:
            logger.warning(f"[self_learning.py:L2008] 静默异常已留痕: {e!r}")
        return out

    def _generate_edge_suggestions(self) -> List["OptimizationSuggestion"]:
        """【V10.8 摘帽改造】由 walk-forward 边缘判定驱动的闭环建议(知识图谱)。

        有稳定边缘 -> 建议放大(启用 cross_period_state 类特征组并过 FDR 门);
        边缘不稳定 -> 持续观察; 无边缘 -> 诚实报告维持随机基线。
        """
        edge = self.detect_edge()
        sugs: List["OptimizationSuggestion"] = []
        if not edge.get("edge_detected"):
            sugs.append(
                OptimizationSuggestion(
                    category="edge_report",
                    priority=SuggestionPriority.REGULAR,
                    title="无稳定可预判边缘: 维持随机基线",
                    description=(
                        f"walk-forward 样本外评估未检出 FDR 显著的可预判边缘 "
                        f"(top8 均值 {edge.get('mean_top8', 0.0)}，基线 {_TOP8_BASELINE})。"
                        f"系统保持诚实: 不强行拟合伪信号。"
                    ),
                    confidence_level=0.80,
                    reasoning=edge.get("reason", "no edge"),
                )
            )
            return sugs
        if edge.get("stable"):
            sugs.append(
                OptimizationSuggestion(
                    category="knowledge_graph",
                    priority=SuggestionPriority.IMPORTANT,
                    title="检测到稳定边缘: 放大知识图谱增益",
                    description=(
                        f"近期 {edge.get('recent_detections')}/{edge.get('recent_n')} 次边缘检测为正且稳定 "
                        f"(top8 均值 {edge.get('mean_top8')})。建议: 启用 cross_period_state 类特征组并过 FDR 门, "
                        f"将边缘特征注入知识图谱, 逐步放大可预判增益。"
                    ),
                    confidence_level=0.70,
                    reasoning=edge.get("reason", "stable edge"),
                )
            )
        else:
            sugs.append(
                OptimizationSuggestion(
                    category="edge_monitor",
                    priority=SuggestionPriority.REGULAR,
                    title="边缘不稳定: 持续观察, 暂不放大",
                    description=(
                        f"检出边缘但不稳定 ({edge.get('recent_detections')}/{edge.get('recent_n')})。"
                        f"维持监控, 待稳定后再注入知识图谱。"
                    ),
                    confidence_level=0.60,
                    reasoning=edge.get("reason", "unstable edge"),
                )
            )
        return sugs

    def _generate_strategy_suggestions(self) -> List["OptimizationSuggestion"]:
        """【2026-08-24·阶段2】由经验诊断驱动的『预测策略』建议。

        与参数调优不同，本类建议直接产出下一期融合权重(ensemble_weights)，
        经 auto_apply -> apply_suggestion -> predictor.apply_strategy_weights 落地到预测动作。

        经验来源(均为已落地的真实反馈闭环):
          - diagnose_weaknesses(): 哪些模型近期 Top3 命中率显著低于 0.30(样本>=5)
          - 默认 6 模型基准权重(self_learning 不直接持权重, 由 predictor 提供)

        设计边界(诚实且安全):
          - 即使在 NO_EDGE(无可预判边缘)下也允许产出——因为它是对『已观测表现』的稳健再平衡,
            不是宣称预测边缘/拟合伪信号; 且落地后受 predictor 的 min_weight 地板与可配置 max_weight 护栏约束。
          - 仅当确有弱模型证据(sample>=5 且 rate<0.30)才下调其权重, 其余模型按"被下调量再分配"自然升高,
            不 artificially 抬高任何模型到虚假置信。
          - 若无弱模型证据 -> 返回空列表(维持基准权重, 不制造动作)。
        """
        sugs: List["OptimizationSuggestion"] = []
        weakness = self.diagnose_weaknesses(min_samples=5)
        weak = weakness.get("weak_models", [])
        if not weak:
            return sugs  # 无经验证据 -> 不动作

        # 默认 6 模型基准(与 predictor 默认一致)
        base = {
            "stacking": 0.25,
            "hmm": 0.15,
            "copula": 0.15,
            "bsts": 0.10,
            "mamba": 0.15,
            "itransformer": 0.20,
        }
        # 依据弱模型观测命中率(rate<0.30)计算惩罚比例: penalty = clip(rate/0.30, 0.5, 1.0)
        penalties = {}
        for item in weak:
            m = item.get("model")
            rate = float(item.get("mean_top3_rate", 0.30))
            samples = int(item.get("samples", 0))
            if not m or samples < 5 or m not in base:
                continue
            pen = float(np.clip(rate / 0.30, 0.5, 1.0))
            penalties[m] = pen

        if not penalties:
            return sugs

        # 计算再平衡权重: 弱模型按 penalty 下调, 释放量按非弱模型基准比例再分配
        adjusted = dict(base)
        released = 0.0
        for m, pen in penalties.items():
            new_w = base[m] * pen
            released += base[m] - new_w
            adjusted[m] = new_w
        strong = [m for m in base if m not in penalties]
        if strong and released > 0:
            s0 = sum(base[m] for m in strong)
            for m in strong:
                adjusted[m] = base[m] + released * (base[m] / s0)
        # 归一化(防御)
        s = float(sum(adjusted.values()))
        if s <= 0:
            return sugs
        adjusted = {m: round(v / s, 4) for m, v in adjusted.items()}

        # 仅当与基准有实质差异才建议
        max_delta = max(abs(adjusted[m] - base[m]) for m in base)
        if max_delta < 0.01:
            return sugs

        sugs.append(
            OptimizationSuggestion(
                category="ensemble_weights",
                priority=SuggestionPriority.IMPORTANT,
                title="经验再平衡: 下调近期弱模型权重",
                description=(
                    f"基于 {weak} 的近期 Top3 命中率诊断, 对弱模型按观测表现下调融合权重, "
                    f"释放量再分配给稳健模型。再平衡权重={adjusted}。该动作由学习/经验驱动, "
                    f"经 apply_strategy_weights 落地到下一期预测融合。"
                ),
                parameter_name="ensemble_weights",
                recommended_value=1.0,  # 标记位(真实权重见 source_metrics)
                confidence_level=0.70,
                reasoning=f"弱模型证据: {penalties}",
                source_metrics={"weights": adjusted, "base": base, "weak": weak},
            )
        )
        return sugs

    def _generate_short_window_break_suggestions(self) -> List["OptimizationSuggestion"]:
        """【2026-08-24·范式二】短窗结构突变建议 (第 7 类 short_window_break)。

        客户长期诉求的精确落地: 长期均匀≠短期均匀。本方法消费 StructuralBreakMonitor
        (最短期 10 期窗口单样本卡方 + FDR-BH) 的落盘结论, 把"某位置短窗 digit 频率
        对均匀显著偏离"转成自学习'思考'动作。

        建议内容:
          - 标注哪些位置当前处于短窗偏离状态 (over/under 方向 + 偏离 digit 集合)
          - 推荐该位置在预测时'缩小覆盖/加权偏离 digit'的方向性指令 (供 predictor 可选锐化)

        安全约束 (与项目铁律一致):
          - 仅读取 StructuralBreakMonitor 已落盘的 state, 不重新计算、不泄漏开奖后信息
          - 默认 auto_apply 不落地 (REGULAR + phase2 A/B 门未开); 仅进入 suggestion_history 供观察
          - 无突变时返回空列表 (诚实: 不制造伪动作)
          - 任何写生产权重都走既有 auto_apply 门控 (conf>=0.55, priority<=2, A/B 待命)
        """
        sugs: List["OptimizationSuggestion"] = []
        try:
            # 【2026-08-29 清理】原此处还导入 StructuralBreakMonitor，但本函数只消费其
            # 已落盘的 state(_STATE_PATH)，从不实例化该类 —— 属未使用导入，移除。
            from src.core.analysis.structural_break_monitor import _STATE_PATH

            import os as _os

            if not _os.path.exists(_STATE_PATH):
                return sugs  # 监测未运行过 -> 不动作
            with open(_STATE_PATH, "r", encoding="utf-8") as fh:
                state = json.load(fh)
        except Exception as e:
            logger.warning(f"[自学习] 短窗突变 state 读取失败(非致命): {e}")
            return sugs

        breakout = state.get("breakout_positions", {}) or {}
        if not breakout:
            # 无短窗突变 -> 产出一条 REGULAR 观察建议 (维持监控意识, 不动作)
            sugs.append(
                OptimizationSuggestion(
                    category="short_window_break",
                    priority=SuggestionPriority.REGULAR,
                    title="短窗监测: 当前无显著突变, 维持均匀覆盖",
                    description=(
                        "StructuralBreakMonitor (10期窗口单样本卡方+FDR-BH) 未检出任何位置短窗显著偏离。"
                        "按范式二纪律: 无突变时保持均匀覆盖, 不浪费注数, 不拟合噪声。"
                    ),
                    confidence_level=0.70,
                    reasoning="breakout_positions 为空, 短窗均匀",
                )
            )
            return sugs

        # 有突变 -> 逐位置生成方向性建议 (收窄覆盖/加权偏离 digit)
        for pos, info in breakout.items():
            over = info.get("over_digits", [])
            under = info.get("under_digits", [])
            direction = info.get("direction", "mixed")
            strength = float(info.get("deviation_strength", 0.0))
            # 置信度由偏离强度定 (z 越大越可信), 但封顶 0.75 (短窗样本小, 不夸大)
            conf = min(0.75, 0.50 + abs(strength) * 0.05)
            sugs.append(
                OptimizationSuggestion(
                    category="short_window_break",
                    priority=SuggestionPriority.REGULAR,
                    title=f"短窗突变 [{pos}]: {direction} 偏离, 加权 {over or under}",
                    description=(
                        f"位置 {pos} 最近 10 期 digit 频率对均匀显著偏离 (FDR校正 adj_p="
                        f"{info.get('adj_p_value'):.4f}, 偏离强度 z={strength:.2f}, 方向={direction})。"
                        f"超频 digit={over}, 欠频 digit={under}。建议该位置预测时收窄覆盖或加权偏离 "
                        f"digit 集合 (direction={direction})。落地需经 auto_apply 门控 + phase2 A/B 待命。"
                    ),
                    parameter_name=f"swb_{pos}_bias",
                    recommended_value={"over_digits": over, "under_digits": under, "direction": direction},
                    confidence_level=conf,
                    reasoning=f"10期窗口卡方突变, z={strength:.2f}, adj_p={info.get('adj_p_value'):.4f}",
                    source_metrics={
                        "action": "set_short_window_bias",
                        "position": pos,
                        "over_digits": over,
                        "under_digits": under,
                        "direction": direction,
                        "deviation_strength": strength,
                    },
                )
            )
        return sugs

    def _generate_changepoint_suggestions(self) -> List["OptimizationSuggestion"]:
        """【2026-09-01·客户诉求】号码变化点事件洞察建议 (第 9 类 changepoint_insight)。

        消费 changepoint_ledger 的事件级台账（检出→持续→关闭→后验甄别）：
          - 有 open 事件  -> 提示当前处于变化观测期（哪些位置/哪些数字、持续多久）
          - 有 verdict=continue 的历史事件 -> 提示"突破口候选"（描述性证据，
            长期积累，最终裁定必须经验回放 Wilson 门——不因单事件改生产）
          - 台账为空/无事件 -> 不制造伪动作，返回空列表（诚实纪律）

        安全约束: 只读 changepoint_events.json；REGULAR 优先级 + 不写生产。
        """
        sugs: List["OptimizationSuggestion"] = []
        try:
            from src.core.analysis.changepoint_ledger import (
                _POST_VERIFY_K as _CP_K,
                get_changepoint_insight,
            )

            insight = get_changepoint_insight()
            if not insight.get("available"):
                return sugs
        except Exception as e:
            logger.warning(f"[自学习] 变化点洞察读取失败(非致命): {e}")
            return sugs

        for ev in insight.get("open_events", []):
            pos = ev.get("position")
            over = ev.get("over_digits") or []
            nw = int(ev.get("n_windows_observed") or 1)
            strength = float(ev.get("last_deviation_strength") or 0.0)
            sugs.append(
                OptimizationSuggestion(
                    category="changepoint_insight",
                    priority=SuggestionPriority.REGULAR,
                    title=f"变化点观测中 [{pos}]: 超频 {over} (已持续 {nw} 个监测窗)",
                    description=(
                        f"位置 {pos} 检出号码变化点事件: 超频 digit={over}, 偏离强度 z={strength:.2f}, "
                        f"已持续 {nw} 个监测窗。系统将自动跟踪该事件至关闭, 关闭后取其后 {_CP_K} 期"
                        f"真实开奖做后验甄别(continue/neutral/revert)。当前为观测期, 不动作、不收窄覆盖。"
                    ),
                    confidence_level=0.60,
                    reasoning=f"事件级台账跟踪中: {ev.get('event_id')}",
                    source_metrics={
                        "action": "observe_changepoint",
                        "position": pos,
                        "event_id": ev.get("event_id"),
                        "over_digits": over,
                    },
                )
            )

        for cand in insight.get("breakthrough_candidates", [])[:3]:
            pos = cand.get("position")
            over = cand.get("over_digits") or []
            mf = cand.get("post_mean_over_freq")
            sugs.append(
                OptimizationSuggestion(
                    category="changepoint_insight",
                    priority=SuggestionPriority.REGULAR,
                    title=f"突破口候选 [{pos}]: 关闭后仍超频 (均值频率 {mf})",
                    description=(
                        f"历史变化点事件 {cand.get('event_id')} 关闭后, 其超频 digit={over} 在后续"
                        f"回溯窗口均值频率={mf} (>0.12, 未回归均匀)。按后验甄别口径记为 continue, "
                        f"列为突破口候选。诚实边界: 此为描述性证据积累, 非显著性断言; "
                        f"是否真正可利用必须经验回放跨部署 Wilson 下界门裁定, 不因单事件改生产。"
                    ),
                    confidence_level=0.55,
                    reasoning="post_verify verdict=continue (描述性)",
                    source_metrics={
                        "action": "breakthrough_candidate",
                        "position": pos,
                        "event_id": cand.get("event_id"),
                        "over_digits": over,
                        "post_mean_over_freq": mf,
                    },
                )
            )
        return sugs

    def _generate_polarization_state_suggestions(self) -> List["OptimizationSuggestion"]:
        """【2026-09-02·客户诉求】偏振状态观测建议 (第 10 类 polarization_state)。

        消费 polarization_state.run_polarization_state() 落盘的 models/polarization_state.json
        （Layer D 只读读数：D3 偏振记忆 + D4 回复力总闸）。本类建议是"变化感知器"标注，
        非参数/模型调优，因此【不参与】generate_structured_suggestions 内的 NO_EDGE 降级
        （is_no_edge 仅作用于 param_sugs+model_sugs），系统不被 i.i.d. 锁定。

        诚实纪律:
          · 只标注"短期偏振可观测 / 无记忆 / 无回复力"，不宣称边缘、不注入伪信号；
          · 仅当 Hurst 显著<0.5（回复力真实出现）才升级提示"可激活 D2 revert 分支"；
          · 任何生产裁定必须经经验回放 Wilson 门 + A/B 待命，本类只建议不动作。
        安全约束: 只读 models/polarization_state.json；缺失时惰性调用 run_polarization_state()
        自举（纯历史读 + 新文件写，不碰 latest.json/pkl），失败则空列表(非致命)。
        """
        sugs: List["OptimizationSuggestion"] = []
        state = None
        try:
            import os as _os
            import json as _json
            from src.core.analysis.polarization_state import _STATE_PATH, run_polarization_state

            if not _os.path.exists(_STATE_PATH):
                # 惰性自举：首次/文件丢失时计算一次（纯只读+新文件，安全）
                run_polarization_state()
            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _fh:
                    state = _json.load(_fh)
        except Exception as e:
            logger.warning(f"[自学习] 偏振状态读取/自举失败(非致命): {e}")
            return sugs
        if not state or not state.get("ok"):
            return sugs

        summ = state.get("summary", {}) or {}
        verdict = summ.get("restoring_force_verdict", "")
        vr = summ.get("vr_q10_mean")
        hurst = summ.get("hurst_mean")
        has_mem = bool(summ.get("polarization_has_memory", False))

        # 主标注：i.i.d. 下常态 = 无回复力（高置信如实报告，非伪增益）
        title = "偏振状态: 短期可观测 / 无记忆 / 无回复力（i.i.d. 常态）"
        desc = (
            f"Layer D 读数: 回复力总闸 verdict={verdict}; VR(q=10)均值={vr}, Hurst(R/S)均值={hurst}; "
            f"偏振记忆={'有可利用时间窗' if has_mem else '无(可利用窗宽=0)'}。"
            f"结论: 短期出号偏振可被观测(见 structural_break_state)，但长期拉回仅是稀释(√n 增长)而非回复力，"
            f"故 revert 方向无可预判边缘——作为变化感知器如实标注，不宣称边缘、不注入伪信号。"
        )
        conf = 0.85
        if has_mem:
            # 记忆本身≠可获利边缘，须经 D2 方向裁决 + OOS + FDR 双门
            title = "偏振状态: 检出偏振记忆（可利用时间窗>0，待 D2 裁决）"
            desc = (
                f"块级 ACF 显示偏振可持续(horizon>0)，但回复力总闸仍 verdict={verdict}。"
                f"记忆本身≠可获利边缘，须经 D2 方向裁决(revert/momentum/regime) + OOS + FDR 双门裁定。"
            )
            conf = 0.55
        if isinstance(hurst, (int, float)) and hurst < 0.45:
            # 回复力真实出现的罕见情形：升级提示，但仍只建议不动作
            title = f"偏振状态: Hurst={hurst}<0.5 回复力疑似出现（可激活 D2 revert 分支）"
            desc = (
                f"R/S Hurst={hurst} 显著<0.5，累积偏离呈反持续(真实回复力)。此为 Layer D 设计的"
                f"激活条件：建议经 D2 方向裁决确认 revert 分支，再走经验回放 Wilson 门 + A/B 待命落地。"
                f"当前仅标注，不动作。"
            )
            conf = 0.70
        sugs.append(
            OptimizationSuggestion(
                category="polarization_state",
                priority=SuggestionPriority.REGULAR,
                title=title,
                description=desc,
                confidence_level=conf,
                reasoning=f"Layer D 读数: verdict={verdict}, vr={vr}, hurst={hurst}, mem={has_mem}",
                source_metrics={
                    "restoring_force_verdict": verdict,
                    "vr_q10_mean": vr,
                    "hurst_mean": hurst,
                    "polarization_has_memory": has_mem,
                },
            )
        )
        return sugs

    def _generate_direction_arbiter_suggestions(self) -> List["OptimizationSuggestion"]:
        """【2026-09-02·客户诉求】方向裁决建议 (第 11 类 direction_arbiter)。

        消费 direction_arbiter.run_direction_arbiter() 落盘的 models/direction_arbiter_state.json
        （Layer D · D2 方向判别器：revert/momentum/drift 三方向 walk-forward OOS + 置换 + FDR-BH）。
        本类与 polarization_state 同类——是"变化感知器"标注，非 param/model 调优，
        【不入】 generate_structured_suggestions 的 is_no_edge 降级循环，系统不被 i.i.d. 锁死。

        诚实纪律:
          · 三方向任一 FDR 通过 -> 标注"检出可预判方向(N)"并提示交 D5 + 经验回放 Wilson 门；
          · 全部证伪(FDR 0/45) -> 高置信标注"无方向边缘·证伪收手"，不宣称边缘、不注入伪信号；
          · 关键证据 hot|fire≈0.10(=均匀) 证明 drift 检出的"热 digit"不持续 -> 无体制漂移可获利。
        安全约束: 只读 models/direction_arbiter_state.json；缺失时惰性调用 run_direction_arbiter()
        自举（纯只读+新文件写，不碰 latest.json/pkl），失败则空列表(非致命)。
        """
        sugs: List["OptimizationSuggestion"] = []
        state = None
        try:
            import os as _os
            import json as _json
            from src.core.analysis.direction_arbiter import _STATE_PATH, run_direction_arbiter

            if not _os.path.exists(_STATE_PATH):
                run_direction_arbiter()
            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _fh:
                    state = _json.load(_fh)
        except Exception as e:
            logger.warning(f"[自学习] 方向裁决读取/自举失败(非致命): {e}")
            return sugs
        if not state or not state.get("ok"):
            return sugs

        any_edge = bool(state.get("any_edge"))
        n_pass = int(state.get("n_fdr_pass", 0))
        n_tests = int(state.get("n_tests", 0))
        drift_pass = bool(state.get("drift_direction_passed"))
        verdict = state.get("verdict", "")

        if any_edge:
            title = f"方向裁决: 检出可预判方向 (FDR 通过 {n_pass}/{n_tests})"
            desc = (
                f"D2 方向判别器在 {n_tests} 项检验中 FDR 通过 {n_pass} 项 -> 存在可预判方向。"
                f"其中 drift 方向={'通过' if drift_pass else '未通过'}。按设计交 D5(regime_exploiter)"
                f"+ 经验回放 Wilson 门 + A/B 待命裁决，当前仅标注，不动作。"
            )
            conf = 0.70
        else:
            title = "方向裁决: revert/momentum/drift 三方向均证伪（无方向边缘·证伪收手）"
            desc = (
                f"D2 在 {n_tests} 项检验 FDR 通过 0 项：三方向 OOS Top-8 命中全在 0.79~0.81(紧贴 0.80 基线)，"
                f"最小原始 p 经 BH 校正后仍不显著。关键证据 drift 分支 hot|fire≈0.10(=均匀) 证明检出的"
                f"『热 digit』不持续 -> 无体制漂移可获利。结论: 短期偏振方向无任何可预判边缘，"
                f"作为变化感知器如实标注，不宣称边缘、不注入伪信号（证伪即收手）。"
            )
            conf = 0.90
        sugs.append(
            OptimizationSuggestion(
                category="direction_arbiter",
                priority=SuggestionPriority.REGULAR,
                title=title,
                description=desc,
                confidence_level=conf,
                reasoning=f"D2 verdict={verdict}, FDR通过={n_pass}/{n_tests}, drift通过={drift_pass}",
                source_metrics={
                    "any_edge": any_edge,
                    "n_fdr_pass": n_pass,
                    "n_tests": n_tests,
                    "drift_direction_passed": drift_pass,
                },
            )
        )
        return sugs

    def _generate_regime_exploiter_suggestions(self) -> List["OptimizationSuggestion"]:
        """【2026-09-02·客户诉求】体制切换利用建议 (第 12 类 regime_exploiter)。

        消费 regime_exploiter.run_regime_exploiter() 落盘的 models/regime_exploiter_state.json
        （Layer D · D5 体制切换利用，门控休眠）。本类与 changepoint_insight 同类——仅建议不动作。

        门控纪律:
          · 仅当 D2 drift 方向 FDR 通过(regime_exploiter.active=True)才产出"候选 Top-8 覆盖"建议，
            且该建议须经经验回放 Wilson 门 + A/B 待命才落地，本类不写任何生产权重/top_k；
          · 当前 D2 drift 未通过 -> 模块休眠、candidates=[] -> 本方法**返回空列表**(不制造噪声)。
        安全约束: 只读 models/regime_exploiter_state.json；缺失时惰性调用 run_regime_exploiter()
        自举（纯只读+新文件写，不碰 latest.json/pkl），失败则空列表(非致命)。
        """
        sugs: List["OptimizationSuggestion"] = []
        state = None
        try:
            import os as _os
            import json as _json
            from src.core.analysis.regime_exploiter import _STATE_PATH, run_regime_exploiter

            if not _os.path.exists(_STATE_PATH):
                run_regime_exploiter()
            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _fh:
                    state = _json.load(_fh)
        except Exception as e:
            logger.warning(f"[自学习] 体制利用读取/自举失败(非致命): {e}")
            return sugs
        if not state or not state.get("ok"):
            return sugs
        if not state.get("active"):
            # 休眠态：不制造噪声（诚实纪律，与 changepoint_insight 无事件时空列表一致）
            return sugs
        for c in state.get("candidates", []):
            pos = c.get("position")
            W = c.get("window")
            hot = c.get("hot_digit")
            top8 = c.get("candidate_top8")
            sugs.append(
                OptimizationSuggestion(
                    category="regime_exploiter",
                    priority=SuggestionPriority.REGULAR,
                    title=f"体制覆盖候选 [{pos}@W{W}]: 热 digit={hot} -> 候选 Top-8={top8}",
                    description=(
                        f"D2 drift 方向 FDR 通过 -> D5 活跃态产出候选：位置 {pos} 窗口 {W} 检出 trailing-R "
                        f"热 digit={hot}，候选 Top-8 覆盖={top8}。诚实边界: 此为候选建议，绝不写生产权重；"
                        f"是否真正落地须经经验回放跨部署 Wilson 下界门 + A/B 待命裁决。"
                    ),
                    confidence_level=0.60,
                    reasoning=f"D5 active, gate=D2.drift_fdr_pass, hot={hot}, freq={c.get('trailing_freq')}",
                    source_metrics={
                        "action": "regime_top8_candidate",
                        "position": pos,
                        "window": W,
                        "hot_digit": hot,
                        "candidate_top8": top8,
                    },
                )
            )
        return sugs

    def generate_knowledge_brief(self) -> Dict[str, Any]:
        """【2026-09-01·客户诉求】智能体知识简报 — "我都知道什么、我得出什么结论"。

        汇聚 9 个知识源为一份跨周期积累的统一简报(只读聚合 + 原子落盘):
          1. 绩效现状   : learning_history 的 Top-8 序列 + 近期评估 + 趋势/告警
          2. 建议库     : 结构化建议历史统计(产出/采纳/证伪) + 当前未决建议
          3. 参数基线   : 参数护栏基线与当前值的偏离
          4. 经验回放   : merit_ledger 各维度可信结论(by_model/by_strategy)
          5. 变化点台账 : open 事件 / 突破口候选(changepoint_ledger)
          6. 元选择器   : 知识图谱 capability3 最新 verdict(meta_selection_ledger 尾行)
          7. 偏振状态   : Layer D 只读读数(polarization_state.json: D3 记忆 + D4 回复力总闸)
          8. 方向裁决   : Layer D 只读读数(direction_arbiter.json: revert/momentum/drift 三方向 FDR)
          9. 体制利用   : Layer D 只读读数(regime_exploiter.json: D5 门控态/候选覆盖)

        产出: logs/agent_knowledge_brief.json (原子写) + 返回 dict(供报告/日志消费)。
        设计纪律: 纯只读聚合, 不改任何生产状态; 任何子源缺失都降级为 null 而非失败。
        """
        brief: Dict[str, Any] = {
            "schema_version": "1.0",
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "performance": None,
            "suggestions": None,
            "param_baseline": None,
            "experience_replay": None,
            "changepoint": None,
            "meta_selection": None,
            "polarization": None,
            "direction": None,
            "regime": None,
            "conclusions": [],
        }

        # 1) 绩效现状
        try:
            perf = self.evaluate_recent_performance(window=10)
            mk = self._mk_trend_recent()
            alert = self.check_performance_alert()
            brief["performance"] = {
                "recent_window": perf,
                "trend": {"direction": mk.get("direction"), "p_value": mk.get("p_value")},
                "alert_level": (alert or {}).get("level"),
                "alert_message": (alert or {}).get("message"),
            }
        except Exception as e:
            logger.warning(f"[知识简报] 绩效聚合失败(降级): {e}")

        # 2) 建议库
        try:
            stats = self.get_suggestion_statistics()
            brief["suggestions"] = {"statistics": stats}
        except Exception as e:
            logger.warning(f"[知识简报] 建议库聚合失败(降级): {e}")

        # 3) 参数基线偏离
        try:
            baseline = self._load_param_baseline()
            if baseline:
                brief["param_baseline"] = {
                    k: v for k, v in baseline.items() if k != "updated_at"
                }
        except Exception as e:
            logger.warning(f"[知识简报] 参数基线聚合失败(降级): {e}")

        # 4) 经验回放 merit
        try:
            _mr = Path(__file__).resolve().parent.parent.parent / "logs" / "experience_replay" / "merit_ledger.json"
            if _mr.exists():
                brief["experience_replay"] = json.loads(_mr.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"[知识简报] 经验回放聚合失败(降级): {e}")

        # 5) 变化点台账
        try:
            from src.core.analysis.changepoint_ledger import get_changepoint_insight

            brief["changepoint"] = get_changepoint_insight()
        except Exception as e:
            logger.warning(f"[知识简报] 变化点聚合失败(降级): {e}")

        # 6) 元选择器最新裁定
        try:
            _ml = Path(__file__).resolve().parent.parent.parent / "logs" / "meta_selection_ledger.jsonl"
            if _ml.exists():
                _lines = [ln for ln in _ml.read_text(encoding="utf-8").splitlines() if ln.strip()]
                if _lines:
                    brief["meta_selection"] = json.loads(_lines[-1])
        except Exception as e:
            logger.warning(f"[知识简报] 元选择器聚合失败(降级): {e}")

        # 7) 偏振状态 (Layer D 只读读数)
        try:
            import os as _os
            import json as _json
            from src.core.analysis.polarization_state import _STATE_PATH

            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _pfh:
                    brief["polarization"] = _json.load(_pfh)
        except Exception as e:
            logger.warning(f"[知识简报] 偏振状态聚合失败(降级): {e}")

        # 8) 方向裁决 (Layer D · D2)
        try:
            import os as _os
            import json as _json
            from src.core.analysis.direction_arbiter import _STATE_PATH as _ARB_PATH

            if _os.path.exists(_ARB_PATH):
                with open(_ARB_PATH, "r", encoding="utf-8") as _afh:
                    brief["direction"] = _json.load(_afh)
        except Exception as e:
            logger.warning(f"[知识简报] 方向裁决聚合失败(降级): {e}")

        # 9) 体制利用 (Layer D · D5)
        try:
            import os as _os
            import json as _json
            from src.core.analysis.regime_exploiter import _STATE_PATH as _REG_PATH

            if _os.path.exists(_REG_PATH):
                with open(_REG_PATH, "r", encoding="utf-8") as _rfh:
                    brief["regime"] = _json.load(_rfh)
        except Exception as e:
            logger.warning(f"[知识简报] 体制利用聚合失败(降级): {e}")

        # 结论提炼（人可读的"我认为"）
        try:
            _c = brief["conclusions"]
            _p = brief.get("performance") or {}
            _rw = (_p.get("recent_window") or {})
            if _rw.get("count"):
                _acc = _rw.get("accuracy")
                _c.append(
                    f"近 {_rw.get('count')} 期 Top-8 命中率均值 {_acc:.4f}（基线 0.80），"
                    f"趋势 {_rw.get('trend') or 'unknown'}"
                    f"（区间 {_rw.get('min'):.4f}~{_rw.get('max'):.4f}）"
                )
            _mr = (brief.get("experience_replay") or {}).get("by_model") or {}
            _credible = [m for m, v in _mr.items() if v.get("credible")]
            if _credible:
                _c.append(f"经验回放判定可信模型: {', '.join(sorted(_credible))}")
            _cp = (brief.get("changepoint") or {})
            if _cp.get("open_events"):
                _c.append(
                    f"变化点观测中: {len(_cp['open_events'])} 个事件未关闭"
                    + (f"；突破口候选 {len(_cp.get('breakthrough_candidates', []))} 个" if _cp.get("breakthrough_candidates") else "")
                )
            _ps = (brief.get("polarization") or {})
            _ps_sum = _ps.get("summary") or {}
            if _ps_sum:
                _c.append(
                    f"偏振状态(Layer D): {_ps_sum.get('restoring_force_verdict')}"
                    f"（VR(q=10)={_ps_sum.get('vr_q10_mean')}, Hurst={_ps_sum.get('hurst_mean')}, "
                    f"记忆={'有' if _ps_sum.get('polarization_has_memory') else '无'}）"
                )
            _arb = (brief.get("direction") or {})
            if _arb.get("verdict"):
                _c.append(
                    f"方向裁决(D2): {_arb.get('verdict')}"
                    f"（FDR通过={_arb.get('n_fdr_pass')}/{_arb.get('n_tests')}, "
                    f"drift方向={'通过' if _arb.get('drift_direction_passed') else '未通过'}）"
                )
            _reg = (brief.get("regime") or {})
            if _reg:
                _c.append(
                    f"体制利用(D5): {'活跃' if _reg.get('active') else '休眠'}"
                    f"（gate={_reg.get('gate')}；{_reg.get('reason')}）"
                )
            _ms = (brief.get("meta_selection") or {})
            if _ms.get("verdict"):
                _c.append(f"知识图谱元选择器最新裁定: {_ms.get('verdict')}")
        except Exception as e:
            logger.warning(f"[知识简报] 结论提炼失败(降级): {e}")

        try:
            from src.core.utils.atomic_io import atomic_write_json

            atomic_write_json(
                str(Path(__file__).resolve().parent.parent.parent / "logs" / "agent_knowledge_brief.json"),
                brief,
            )
        except Exception as e:
            logger.warning(f"[知识简报] 落盘失败(非阻断): {e}")
        return brief

    def _generate_fusion_suggestions(self) -> List["OptimizationSuggestion"]:
        """【2026-08-24·客户诉求】多窗口最优融合的『融合方式决策』建议（第 6 类）。

        客户诉求：各窗口最优模型各给出当期推理结果，最后综合——且"两套都做"
        （vote_topk 投票版 + prob_avg 概率平均版），"最终用哪套"由智能自学习决策。

        本方法产出 fusion_action 建议，经 auto_apply -> apply_suggestion ->
        logs/fusion_policy.json 落地，由 window_winners_fusion 在下一周期读取消费。

        决策逻辑（诚实、i.i.d. 守纪律、持续跟踪而非卡死天数）：
          - 无真实样本外 A/B 跟踪数据前，默认建议 blend(0.5/0.5)：两套都参与、不裸奔放大任何一套。
          - i.i.d. 下两套预期等价（FDR 全 0、Top-8 上限 0.80），blend 是最稳健的默认；
          - phase2_ab_gate 改为持续跟踪评估(不再卡死 30 天): 每期都记录两变体命中并输出 verdict,
            一旦 treatment 相对 control 达成 lift≥0.5pp + 置换 p<0.05 + 近期趋势稳定,
            自学习即升级为"选优"(choice=更优那套)或 per_position 建议; 无需等待固定天数。
          - 当前阶段（影子期）：仅产出初始化 blend 建议 + 证据，不伪称某套更优。
        """
        sugs: List["OptimizationSuggestion"] = []
        try:
            from pathlib import Path as _P

            ds_path = (
                _P(__file__).resolve().parent.parent.parent
                / "logs"
                / "deep_strategy_optimization.json"
            )
            if not ds_path.exists():
                return sugs
            ds = json.loads(ds_path.read_text(encoding="utf-8"))
            cwa = ds.get("cross_window_analysis", {}) or {}
            matrix = cwa.get("matrix") or {}
            per_window_winner = cwa.get("per_window_winner") or {}

            # 各窗口赢家 top8 表现跨度（判断是否有"选优"空间）
            winner_scores = []
            for name, scores in matrix.items():
                for w, s in (scores or {}).items():
                    if w in per_window_winner and per_window_winner[w] == name:
                        winner_scores.append(float(s or 0.0))
            spread = (max(winner_scores) - min(winner_scores)) if winner_scores else 0.0

            # i.i.d. 守纪律：无真实样本外 A/B 数据 -> 默认 blend
            edge = self.detect_edge()
            is_no_edge = not edge.get("edge_detected", False)

            # 持续跟踪: 仅当已有 fusion_policy 晋级 A/B 且真实数据支持时才考虑选优；
            # 影子期一律 blend（诚实：两套在 i.i.d. 下等价）。不再卡死固定天数。
            choice = "blend"
            vote_weight, prob_weight = 0.5, 0.5

            sugs.append(
                OptimizationSuggestion(
                    category="fusion_action",
                    priority=SuggestionPriority.REGULAR,
                    title="多窗口融合决策: 默认 blend(0.5/0.5)",
                    description=(
                        f"各窗口最优模型当期推理已产出 vote_topk(投票版) 与 prob_avg(概率平均版) 两套综合。"
                        f"{'当前 i.i.d. 无可预判边缘' if is_no_edge else '尚未累积真实样本外 A/B 数据'}，"
                        f"两套预期等价（Top-8 上限 0.80），故默认 blend 两套等权参与，不裸奔放大任何一套。"
                        f"各窗口赢家 top8 跨度={spread:.4f}。"
                        f"phase2_ab_gate 已改为持续跟踪评估(不卡死 30 天): 一旦真实样本外 lift≥0.5pp "
                        f"+ 置换 p<0.05 + 近期趋势稳定, 自学习将升级为选优(choice=更优那套)或 per_position 决策。"
                    ),
                    parameter_name="fusion_choice",
                    recommended_value=1.0,
                    confidence_level=0.80 if is_no_edge else 0.60,
                    reasoning=f"i.i.d.={is_no_edge}, winner_spread={spread:.4f}, 影子期无A/B数据",
                    source_metrics={
                        "action": "set_fusion_choice",
                        "choice": choice,
                        "vote_weight": vote_weight,
                        "prob_weight": prob_weight,
                        "per_position": {},
                        "evidence": {
                            "winner_spread": round(spread, 4),
                            "is_no_edge": is_no_edge,
                            "ab_ready": False,
                        },
                    },
                )
            )
        except Exception as e:
            logger.warning(f"[自学习] fusion 建议生成失败: {e}")
        return sugs

    def _generate_feature_suggestions(self) -> List["OptimizationSuggestion"]:
        """【2026-08-24·客户诉求】自动特征学习闭环第 5 类建议: add / drop features。

        客户原话: "更倾向于通过自动学习，发现新的数据特征和甑别无效特征，
        而不是一直都是基于固定特征策略做筛选"。

        两类建议:
          - drop_features: 来自 invalid_feature_mask.json（被甄别的无效/高冗余特征），
            落地后由 engineer.extract_all_features 在训练/预测共用 mask 反向剔除。
          - add_features: 来自 auto_feature_discoveries.json 中过三门的候选（FDR+置换+OOS），
            落地后经 feature_policy.json 加入 enabled_features（下一周期 22:00 加载生效）。

        安全约束（与项目铁律一致）:
          - 仅当 config feature_auto_learning.* 对应开关开启才产出（默认全关）。
          - add_features 候选必须已过 SignificanceGate 三门，否则视为噪声候选不动作。
          - auto_apply 关闭时建议不落地（维持现状固定特征策略）。
          - 不 artificially 宣称预测增益；诚实标记为"自动学习发现的候选/无效甄别"。
        """
        sugs: List["OptimizationSuggestion"] = []
        from src.core.features.experiments_state import (
            is_auto_feature_discovery_active,
            is_invalid_feature_active,
        )

        # ---- drop_features: 无效特征甄别 ----
        if is_invalid_feature_active():
            try:
                from src.core.features.auto_feature_learner import (
                    load_invalid_mask,
                    get_invalid_features,
                )

                invalid = get_invalid_features()
                mask = load_invalid_mask() or {}
                if invalid:
                    sugs.append(
                        OptimizationSuggestion(
                            category="feature_action",
                            priority=SuggestionPriority.REGULAR,
                            title=f"自动甄别: 剔除 {len(invalid)} 个无效/高冗余特征",
                            description=(
                                f"自学习通过多方法投票+相关性甄别, 判定以下特征无贡献/高冗余: "
                                f"{invalid}。落地后经 feature_policy.json 由 engineer 在训练/预测"
                                f"共用 mask 反向剔除(特征契约一致)。reason={mask.get('reason', {})}"
                            ),
                            confidence_level=0.70,
                            reasoning=f"invalid_detection 开启, mask 含 {len(invalid)} 个无效特征",
                            source_metrics={"action": "drop_features", "features": invalid},
                        )
                    )
            except Exception as e:
                logger.warning(f"[feature_sug] 无效特征建议生成失败(非阻断): {e}")

        # ---- add_features: 自动发现过门候选 ----
        if is_auto_feature_discovery_active():
            try:
                from src.core.features.auto_feature_learner import get_passed_discoveries

                passed = get_passed_discoveries()
                if passed:
                    sugs.append(
                        OptimizationSuggestion(
                            category="feature_action",
                            priority=SuggestionPriority.REGULAR,
                            title=f"自动发现: {len(passed)} 个过三门新特征候选",
                            description=(
                                f"自动特征发现引擎(CandidateGenerator + SignificanceGate)在 "
                                f"FDR-BH + 置换检验 + 样本外增益门三重校正下, 检出 {len(passed)} 个"
                                f"具备真实边际预测力的新特征候选: {passed}。落地后经 feature_policy.json"
                                f"加入 enabled_features(下一周期 22:00 加载生效), 并经 A/B 对照达标才全量。"
                            ),
                            confidence_level=0.65,
                            reasoning="auto_feature_discovery 开启, 候选过三门",
                            source_metrics={"action": "add_features", "features": passed},
                        )
                    )
                else:
                    # 诚实报告: i.i.d. 稳态下无过门候选(验证无伪信号逃逸)
                    logger.info(
                        "[feature_sug] auto_feature_discovery 开启, 但当前无过三门候选 "
                        "(i.i.d. 稳态预期: 0 个有效新特征)"
                    )
            except Exception as e:
                logger.warning(f"[feature_sug] 新特征建议生成失败(非阻断): {e}")

        return sugs

    def generate_optimization_suggestions(self) -> List[str]:
        """生成结构化建议并渲染为文本行列表（邮件报告入口）。"""

        structured = self.generate_structured_suggestions()
        return [s.to_display_text() for s in structured]

    def _persist_suggestions(self, suggestions: List[OptimizationSuggestion]) -> None:
        """持久化建议到历史记录。

        内容级去重策略（修复V10.3堆积BUG）：
        - 同 category + 参数名 + 推荐值 → 视为同一建议
        - 已 pending 的不重复追加
        - 已 applied/rejected/expired 的用新记录覆盖（允许重试）
        - 总数超 200 条时，优先保留最新 pending，淘汰最老 applied
        """
        for sug in suggestions:
            record = sug.to_dict()
            sug_key = self._suggestion_key(record)

            # 查找是否已有相同内容的记录
            existing_idx = None
            for idx, r in enumerate(self.suggestion_history):
                if self._suggestion_key(r) == sug_key:
                    existing_idx = idx
                    break

            if existing_idx is not None:
                existing = self.suggestion_history[existing_idx]
                if existing.get("status") == "pending":
                    # 相同内容已在 pending，跳过不追加
                    continue
                else:
                    # 已被 applied/rejected/expired → 用新记录覆盖（允许重试）
                    self.suggestion_history[existing_idx] = record
            else:
                self.suggestion_history.append(record)

        # 容量控制：保留 ≤200 条
        if len(self.suggestion_history) > 200:
            # 优先保留所有 pending 记录
            pending = [r for r in self.suggestion_history if r.get("status") == "pending"]
            others = [r for r in self.suggestion_history if r.get("status") != "pending"]
            # 按 timestamp 排序，淘汰最老的 applied/rejected/expired
            others_sorted = sorted(others, key=lambda r: r.get("timestamp", ""), reverse=True)
            # 最多保留 (200 - pending数) 条其他状态
            keep_others = 200 - len(pending)
            self.suggestion_history = pending + others_sorted[:keep_others]

        self._save_suggestion_history()

    def _suggestion_key(self, record: Dict) -> str:
        """生成建议内容级唯一标识。

        【2026-08-24·修复BUG-2 横跳】原 key 仅 cat|param_name|recommended_value，
        对 fusion_action(硬编码 recommended_value=1.0) 与 ensemble_weights(硬编码 1.0)
        每轮 key 相同 -> 已 applied 记录被覆盖为 pending -> 造成决策反复横跳/每轮重写策略文件。
        现对这两类把真正有区别的 '决策内容' 纳入 key：
          - fusion_action: 用 source_metrics.choice（blend/vote_topk/...）区分
          - ensemble_weights: 用弱模型快照弱项（避免同 key 下 source_metrics.weights 被静默覆盖）
        其余类保持原逻辑。
        """
        cat = record.get("category", "")
        param = record.get("parameter", {})
        param_name = param.get("name", "") if isinstance(param, dict) else ""
        recommended = param.get("recommended_value", "") if isinstance(param, dict) else ""
        sm = record.get("source_metrics", {}) or {}
        if cat == "fusion_action":
            choice = sm.get("choice", "")
            return f"{cat}|{choice}"
        if cat == "ensemble_weights":
            weak = sm.get("weak", [])
            weak_key = ",".join(sorted(str(w.get("model", "")) for w in weak if isinstance(w, dict)))
            return f"{cat}|{param_name}|{weak_key}"
        if cat == "experience_replay":
            # 逐模型/逐特征组独立裁决：用 (dim, name, action) 区分，避免 stacking/copula 等被误判为同一建议而只保留首条
            _name = sm.get("name", "")
            _action = sm.get("action", "")
            _dim = sm.get("dim", "")
            return f"{cat}|{_dim}|{_name}|{_action}"
        return f"{cat}|{param_name}|{recommended}"

    # =====================================================================
    #  自动应用机制（新增 V10.3 - 解决建议堆积不执行问题）
    # =====================================================================

    # ---- S8 护栏：全局配置直写保护 ----------------------------------------

    def _load_param_baseline(self) -> Dict[str, Any]:
        """读取「未经自学习改动」的参数基线快照；缺失返回空 dict。"""

        try:
            if _PARAM_BASELINE_PATH.exists():
                data = json.loads(_PARAM_BASELINE_PATH.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
        except Exception as e:
            logger.warning(f"[self_learning.py:L2986] 静默异常已留痕: {e!r}")
        return {}

    def _save_param_baseline(self, baseline: Dict[str, Any]) -> None:
        """原子写参数基线快照（S8 漂移熔断对照基准）；失败仅告警。"""

        try:
            _PARAM_BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
            from src.core.utils.atomic_io import atomic_write_text

            atomic_write_text(
                _PARAM_BASELINE_PATH,
                json.dumps(baseline, ensure_ascii=False, indent=2),
            )
        except Exception as exc:
            logger.warning(f"[SelfLearning S8] 参数基线快照写入失败(非阻断): {exc}")

    def _append_param_change_log(self, entry: Dict[str, Any]) -> None:
        """只增审计台账：记录每一次全局参数写入/拦截，保证可追溯。"""
        try:
            _PARAM_CHANGE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(_PARAM_CHANGE_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as exc:
            logger.debug(f"[SelfLearning S8] 参数变更台账写入失败: {exc}")

    def _param_guard(
        self,
        cfg_key: str,
        old_val: Any,
        new_val: float,
    ) -> Tuple[bool, float, str]:
        """S8 护栏：全局配置直写前三道校验。

        返回 ``(allowed, final_val, reason)``；``allowed=False`` 时调用方应跳过写入。
        """
        try:
            old_f = float(old_val)
        except (TypeError, ValueError):
            return False, float(new_val), f"旧值 {old_val!r} 非数值, 拒绝自动改写"

        clamped = float(new_val)

        # 1) 绝对边界：拦截失控取值
        bounds = _PARAM_BOUNDS.get(cfg_key)
        if bounds is not None:
            lo, hi = bounds
            if clamped < lo or clamped > hi:
                clamped = max(lo, min(hi, clamped))
                logger.warning(
                    f"[SelfLearning S8] 建议值 {new_val} 越界, 已夹回安全域 "
                    f"[{lo}, {hi}] -> {clamped} (key={cfg_key})"
                )

        # 2) 单步限幅：防止单步跳变与逐轮漂移累积
        if old_f != 0:
            ratio = abs(clamped - old_f) / abs(old_f)
            if ratio > _MAX_STEP_CHANGE_RATIO:
                direction = 1.0 if clamped > old_f else -1.0
                clamped = old_f * (1.0 + direction * _MAX_STEP_CHANGE_RATIO)
                logger.warning(
                    f"[SelfLearning S8] 单步变化 {ratio:.1%} 超上限 "
                    f"{_MAX_STEP_CHANGE_RATIO:.0%}, 已限幅为 {clamped} (key={cfg_key})"
                )

        # 3) 累计漂移：相对「未经自学习改动」基线的漂移熔断
        baseline = self._load_param_baseline()
        if cfg_key not in baseline:
            baseline[cfg_key] = {
                "value": old_f,
                "captured_at": datetime.now().isoformat(),
                "source": "pre_auto_tuning",
            }
            self._save_param_baseline(baseline)
            base_f = old_f
        else:
            try:
                base_f = float(baseline[cfg_key].get("value", old_f))
            except (TypeError, ValueError, AttributeError):
                base_f = old_f

        if base_f != 0:
            drift = abs(clamped - base_f) / abs(base_f)
            if drift > _MAX_CUM_DRIFT_RATIO:
                return (
                    False,
                    clamped,
                    f"累计漂移 {drift:.1%} 超上限 {_MAX_CUM_DRIFT_RATIO:.0%} "
                    f"(基线 {base_f} -> 拟写 {clamped}), 熔断交人工复核",
                )

        return True, clamped, "ok"

    def apply_suggestion(
        self,
        suggestion_id: Optional[str] = None,
        category: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """应用一条优化建议。

        参数:
            suggestion_id: 直接指定建议ID
            category:     指定类别（如 "parameter_max_depth"），自动选最新的pending
            dry_run:      True=只返回要做什么，不实际修改

        返回:
            {"applied": bool, "message": str, "params_updated": dict}
        """
        # 1. 找到目标建议
        target = None
        if suggestion_id:
            for r in reversed(self.suggestion_history):
                if r.get("id") == suggestion_id:
                    target = r
                    break
        elif category:
            for r in reversed(self.suggestion_history):
                if r.get("category") == category and r.get("status") == "pending":
                    target = r
                    break

        if not target:
            return {
                "applied": False,
                "message": f"未找到 pending 建议: id={suggestion_id}, cat={category}",
            }

        if target.get("status") == "applied":
            return {"applied": False, "message": f"建议已应用过: {target.get('id')}"}

        cat = target.get("category", "")
        param = target.get("parameter", {})
        param_name = param.get("name", "") if isinstance(param, dict) else ""
        recommended = param.get("recommended_value") if isinstance(param, dict) else None

        result = {
            "suggestion_id": target.get("id"),
            "category": cat,
            "parameter": param_name,
            "current_value": param.get("current_value") if isinstance(param, dict) else None,
            "recommended_value": recommended,
            "dry_run": dry_run,
        }

        if dry_run:
            result["applied"] = True
            result["message"] = (
                f"[dry-run] 将更新 {param_name}: {param.get('current_value')} → {recommended}"
            )
            return result

        # 2-0. 【2026-08-24·阶段2】策略类建议(ensemble_weights) 落地到预测器融合
        # 解耦设计: 不自学习持有 predictor 实例(避免重复构建/耦合),
        # 而是将经验再平衡权重持久化到 logs/applied_strategy_weights.json,
        # 由 enhanced_predictor._apply_dynamic_weights_if_enabled 在 predict 前读取并 apply_strategy_weights。
        # 这样"学习/经验决策"无需持有预测器即可真正落到下一期预测动作。
        if cat == "ensemble_weights":
            sm = target.get("source_metrics", {})
            w = sm.get("weights")
            if not isinstance(w, dict) or len(w) != 6:
                result["applied"] = False
                result["message"] = f"ensemble_weights 建议权重缺失或维度异常: {w}"
                return result
            try:
                from pathlib import Path as _P

                _spath = _P(__file__).resolve().parent.parent.parent / "logs" / "applied_strategy_weights.json"
                _payload = {
                    "weights": w,
                    "applied_at": datetime.now().isoformat(),
                    "source_suggestion_id": target.get("id"),
                    "weak": sm.get("weak"),
                }
                _spath.parent.mkdir(parents=True, exist_ok=True)
                # 【2026-08-27 修复】原子写：避免 predictor 在写中途读到半截策略(经验再平衡静默 no-op)
                from src.core.utils.atomic_io import atomic_write_json

                atomic_write_json(_spath, _payload)
                result["applied"] = True
                result["message"] = f"已将经验再平衡权重持久化(预测器下次 predict 读取应用): {w}"
                for record in self.suggestion_history:
                    if record.get("id") == target.get("id"):
                        record["status"] = "applied"
                        record["applied_at"] = datetime.now().isoformat()
                        record["applied_params"] = {"ensemble_weights": w}
                        record["rollback_available"] = False
                        break
                self._save_suggestion_history()
                return result
            except Exception as exc:
                result["applied"] = False
                result["message"] = f"ensemble_weights 持久化失败: {exc}"
                return result

        # 2-1. 【2026-08-24·客户诉求】特征动作建议(feature_action) 落地到特征策略文件
        # 解耦设计: 与 ensemble_weights 同思路——自学习产出的特征决策经
        # logs/feature_policy.json 落地, engineer.extract_all_features 读取应用,
        # 不侵入生产主路径热代码。两种动作:
        #   - drop_features: 反向剔除无效特征(invalid_feature_mask.json 已由 detector 产出,
        #     此处仅记录策略动作, 实际剔除由 engineer 读 mask 完成)
        #   - add_features: 将过三门候选加入 enabled_features(下一周期 22:00 加载生效)
        if cat == "feature_action":
            sm = target.get("source_metrics", {})
            action = sm.get("action")
            features = sm.get("features") or []
            if action not in ("drop_features", "add_features") or not features:
                result["applied"] = False
                result["message"] = f"feature_action 参数异常: action={action}, features={features}"
                return result
            try:
                from pathlib import Path as _P

                _ppath = (
                    _P(__file__).resolve().parent.parent.parent
                    / "logs"
                    / "feature_policy.json"
                )
                _payload = {
                    "action": action,
                    "features": features,
                    "applied_at": datetime.now().isoformat(),
                    "source_suggestion_id": target.get("id"),
                }
                _ppath.parent.mkdir(parents=True, exist_ok=True)
                # 【2026-08-27 修复】原子写：避免 engineer 在写中途读到半截特征策略
                from src.core.utils.atomic_io import atomic_write_json

                atomic_write_json(_ppath, _payload)
                result["applied"] = True
                result["message"] = (
                    f"特征策略已持久化(engineer 下次 extract 读取应用): {action} -> {features}"
                )
                for record in self.suggestion_history:
                    if record.get("id") == target.get("id"):
                        record["status"] = "applied"
                        record["applied_at"] = datetime.now().isoformat()
                        record["applied_params"] = {"feature_action": _payload}
                        record["rollback_available"] = False
                        break
                self._save_suggestion_history()
                return result
            except Exception as exc:
                result["applied"] = False
                result["message"] = f"feature_action 持久化失败: {exc}"
                return result

        # 2-2. 【2026-08-24·客户诉求】融合方式决策建议(fusion_action) 落地到 fusion_policy.json
        # 解耦设计：与 ensemble_weights / feature_action 同构——自学习只持久化"用哪套综合"
        # 的决策，由 window_winners_fusion.load_fusion_policy 在下一周期读取消费，
        # 不持有 predictor、不侵入生产主路径。
        if cat == "fusion_action":
            sm = target.get("source_metrics", {})
            action = sm.get("action")
            choice = sm.get("choice")
            if action != "set_fusion_choice" or choice not in (
                "vote_topk",
                "prob_avg",
                "per_position",
                "blend",
            ):
                result["applied"] = False
                result["message"] = f"fusion_action 参数异常: action={action}, choice={choice}"
                return result
            try:
                from pathlib import Path as _P

                _fpath = (
                    _P(__file__).resolve().parent.parent.parent
                    / "logs"
                    / "fusion_policy.json"
                )
                _payload = {
                    "choice": choice,
                    "vote_weight": float(sm.get("vote_weight", 0.5)),
                    "prob_weight": float(sm.get("prob_weight", 0.5)),
                    "per_position": sm.get("per_position") or {},
                    "applied_at": datetime.now().isoformat(),
                    "source_suggestion_id": target.get("id"),
                }
                _fpath.parent.mkdir(parents=True, exist_ok=True)
                # 【2026-08-27 修复】原子写：避免综合层在写中途读到半截融合决策
                from src.core.utils.atomic_io import atomic_write_json

                atomic_write_json(_fpath, _payload)
                result["applied"] = True
                result["message"] = (
                    f"融合决策已持久化(综合层下次 fuse 读取消费): choice={choice}, "
                    f"vote_weight={_payload['vote_weight']}, prob_weight={_payload['prob_weight']}"
                )
                for record in self.suggestion_history:
                    if record.get("id") == target.get("id"):
                        record["status"] = "applied"
                        record["applied_at"] = datetime.now().isoformat()
                        record["applied_params"] = {"fusion_action": _payload}
                        record["rollback_available"] = False
                        break
                self._save_suggestion_history()
                return result
            except Exception as exc:
                result["applied"] = False
                result["message"] = f"fusion_action 持久化失败: {exc}"
                return result

        # 2-3. 【2026-08-27·范式二重构】经验回放建议(experience_replay) 落地闭环
        # 闭环：merit_ledger 经验裁决 → 第8类建议 → 此处持久化 → 预测器读取应用
        # 直接调整 6 模型融合权重(boost 提权 / degrade 降权)，让经验而非先验驱动生产预测。
        # 与 ensemble_weights/feature_action/fusion_action 同构：自学习只持久化决策，
        # 由预测器 _apply_dynamic_weights_if_enabled 在下次 predict 读取消费，不持有 predictor。
        if cat == "experience_replay":
            sm = target.get("source_metrics") or {}
            dim = sm.get("dim")
            name = sm.get("name")
            action = sm.get("action")
            if action not in ("boost", "degrade") or not name:
                result["applied"] = False
                result["message"] = (
                    f"experience_replay 参数异常: dim={dim}, name={name}, action={action}"
                )
                return result
            # 仅模型维度(bayesian/bsts 同义)落盘为融合权重调整；特征组等非模型维度跳过，保持 policy 干净
            _KNOWN_MODELS = {"stacking", "hmm", "copula", "bayesian", "bsts", "mamba", "itransformer"}
            if name not in _KNOWN_MODELS:
                result["applied"] = False
                result["message"] = (
                    f"experience_replay 非模型维度(name={name})，不写融合权重，跳过"
                )
                return result
            try:
                # 【2026-08-27 复检·自纠正核心】apply = 用当前 merit 重算并覆写策略文件。
                # 策略文件始终是当前真实样本外战绩的纯函数，故单一 apply 即触发全量自纠正：
                # 即便本次仅一个模型达标，其余已中立模型的陈旧决策也会被一并剔除，
                # 从根本上杜绝"一次离群期提权 -> 永久残留"。每周期 _generate_experience_replay_suggestions
                # 也会调用一次，保证稳态 i.i.d.(无模型达标)时陈旧决策仍被清理。
                from src.core.learning.experience_replay import sync_experience_replay_policy

                ok = sync_experience_replay_policy()
                if not ok:
                    result["applied"] = False
                    result["message"] = "经验回放策略重算失败(维持上一周期决策)"
                    return result
                result["applied"] = True
                result["message"] = (
                    f"经验回放策略已按当前 merit 重算(本建议 {action} {name} 已校验并入册)"
                )
                for record in self.suggestion_history:
                    if record.get("id") == target.get("id"):
                        record["status"] = "applied"
                        record["applied_at"] = datetime.now().isoformat()
                        record["applied_params"] = {
                            "experience_replay": {"action": action, "name": name}
                        }
                        record["rollback_available"] = False
                        break
                self._save_suggestion_history()
                return result
            except Exception as exc:
                result["applied"] = False
                result["message"] = f"experience_replay 持久化失败: {exc}"
                return result

        # 2. 应用参数修改（修复 V10.3：正确使用 ModelConfig.set() API）
        updated_params = {}
        # 参数名 → YAML 配置路径映射
        _PARAM_KEY_MAP = {
            "max_depth": "stacking.base_config.max_depth",
            "learning_rate": "stacking.base_config.learning_rate",
            "reg_alpha": "stacking.base_config.reg_alpha",
            "reg_lambda": "stacking.base_config.reg_lambda",
            "n_estimators": "stacking.base_config.n_estimators",
            "C": "stacking.meta_config.C",
        }
        if param_name and recommended is not None:
            try:
                config = get_model_config()
                cfg_key = _PARAM_KEY_MAP.get(param_name, f"stacking.base_config.{param_name}")
                if config.get(cfg_key) is not None:
                    old_val = config.get(cfg_key)
                    # max_depth 验证要求 int，对小数取整
                    if param_name == "max_depth":
                        new_val = round(float(recommended))
                    else:
                        new_val = float(recommended)
                    # 【2026-08-30 优化 S8】全局配置直写护栏 + 只增审计台账
                    _allowed, new_val, _guard_reason = self._param_guard(
                        cfg_key, old_val, new_val
                    )
                    _log_entry = {
                        "timestamp": datetime.now().isoformat(),
                        "cycle": datetime.now().strftime("%Y-%m-%d"),
                        "suggestion_id": target.get("id"),
                        "param_key": cfg_key,
                        "old": old_val,
                        "requested": float(recommended),
                        "final": new_val,
                        "guard_reason": _guard_reason,
                    }
                    if not _allowed:
                        _log_entry["action"] = "blocked"
                        self._append_param_change_log(_log_entry)
                        result["applied"] = False
                        result["message"] = f"S8 护栏拦截({cfg_key}): {_guard_reason}"
                        logger.warning(
                            f"[SelfLearning S8] 已拦截全局参数改写: {cfg_key} "
                            f"{old_val} -> {recommended} | {_guard_reason}"
                        )
                        return result
                    # max_depth 经限幅后需重新取整
                    if param_name == "max_depth":
                        new_val = round(float(new_val))
                    config._validate()
                    config.set(cfg_key, new_val)
                    config._validate()
                    config.save()  # 持久化到 model_config.yaml
                    updated_params[cfg_key] = {"old": old_val, "new": new_val}
                    _log_entry["action"] = "applied"
                    self._append_param_change_log(_log_entry)
                    # 升级为 warning：该写入影响后续全部训练，必须可见而非静默
                    logger.warning(
                        f"[SelfLearning S8] 已改写全局配置 {cfg_key}: {old_val} → {new_val} "
                        f"(建议原值 {recommended}; 护栏={_guard_reason})；"
                        f"将影响后续全部训练, 可用 rollback_suggestion 回滚"
                    )
                else:
                    # 参数不在标准路径，尝试直接写入
                    if config.get(param_name) is not None:
                        old_val = config.get(param_name)
                        new_val = (
                            round(float(recommended))
                            if param_name == "max_depth"
                            else float(recommended)
                        )
                        config.set(param_name, new_val)
                        config.save()
                        updated_params[param_name] = {"old": old_val, "new": new_val}
                    else:
                        result["applied"] = False
                        result["message"] = (
                            f"参数 {param_name}(key={cfg_key}) 不在 ModelConfig 中，跳过"
                        )
                        return result
            except Exception as exc:
                result["applied"] = False
                result["message"] = f"参数更新失败: {exc}"
                return result

        # 3. 更新状态为 applied
        for record in self.suggestion_history:
            if record.get("id") == target.get("id"):
                record["status"] = "applied"
                record["applied_at"] = datetime.now().isoformat()
                record["applied_params"] = updated_params
                record["rollback_available"] = bool(updated_params)
                break
        self._save_suggestion_history()

        result["applied"] = True
        result["message"] = f"已应用建议 {target.get('id')}，参数: {updated_params}"
        result["params_updated"] = updated_params
        return result

    def rollback_suggestion(self, suggestion_id: str) -> Dict[str, Any]:
        """回滚一条已应用的参数建议，并保留审计记录。"""
        target = next(
            (record for record in self.suggestion_history if record.get("id") == suggestion_id),
            None,
        )
        applied_params = target.get("applied_params", {}) if target else {}
        if (
            not target
            or target.get("status") != SuggestionStatus.APPLIED.value
            or not applied_params
        ):
            return {"rolled_back": False, "message": "找不到可回滚的已应用建议"}

        try:
            config = get_model_config()
            restored = {}
            for config_key, values in applied_params.items():
                if not isinstance(values, dict) or "old" not in values:
                    continue
                config.set(config_key, values["old"])
                restored[config_key] = values["old"]
            config._validate()
            config.save()
            target["status"] = SuggestionStatus.REJECTED.value
            target["rolled_back_at"] = datetime.now().isoformat()
            target["rollback_params"] = restored
            self._save_suggestion_history()
            return {"rolled_back": True, "suggestion_id": suggestion_id, "restored": restored}
        except Exception as exc:
            logger.warning(f"[SelfLearning] 建议回滚失败: {exc}")
            return {"rolled_back": False, "message": f"回滚失败: {exc}"}

    # ---- 自适应门控阈值 ----------------------------------------------------
    # 【2026-08-29 客户诉求】门控阈值必须由【真实战绩】决定，不得定死。
    # 固化阈值(conf=0.55/prio=2)从未被战绩检验过，且会系统性误杀好建议却永不被发现。
    # 本类常量是自适应结果的**二次护栏**：即便上游返回异常值也夹回安全区间。
    _STATIC_CONF_DEFAULT = 0.55
    _ADAPTIVE_CONF_FLOOR = 0.35
    _ADAPTIVE_CONF_CEIL = 0.80
    _ADAPTIVE_CONF_MAX_DEVIATION = 0.15  # 相对静态默认值的最大偏移

    def _resolve_confidence_threshold(self) -> Tuple[float, str]:
        """由反事实真实战绩反推置信度阈值（有界、单步受限、可熔断）。

        返回 ``(effective_threshold, source)``，source ∈ {adaptive, fallback, disabled}。

        与项目"不留伪信号 / 证伪即收手"铁律一致的护栏：
          * **证据不足(样本<30)绝不调整** —— 不拿噪声当信号；
          * 结果 clip 到 [FLOOR, CEIL]；
          * 相对静态默认值的偏移受 MAX_DEVIATION 限制；
          * 任何异常一律回退静态默认值，绝不阻断主链；
          * 环境变量 ``PL5_ADAPTIVE_THRESHOLD=0`` 可一键熔断回退。
        """
        fallback = float(self._STATIC_CONF_DEFAULT)
        flag = os.environ.get("PL5_ADAPTIVE_THRESHOLD", "1").strip().lower()
        if flag in ("0", "false", "no", "off"):
            return fallback, "disabled"
        try:
            from src.core.learning.counterfactual_ledger import suggest_threshold_adjustment

            sug = suggest_threshold_adjustment()
            if not isinstance(sug, dict) or not sug.get("adjust"):
                return fallback, "fallback(证据不足或无需调整)"
            val = float(sug.get("suggested", fallback))
            if val != val:  # NaN 防御
                return fallback, "fallback(NaN)"
            val = max(float(self._ADAPTIVE_CONF_FLOOR), min(float(self._ADAPTIVE_CONF_CEIL), val))
            dev = float(self._ADAPTIVE_CONF_MAX_DEVIATION)
            val = max(fallback - dev, min(fallback + dev, val))
            return val, f"adaptive({sug.get('action', '')})"
        except Exception as exc:  # 自适应失败绝不影响主链
            logger.debug(f"[adaptive-threshold] 自适应失败，回退静态值: {exc}")
            return fallback, "fallback(异常)"

    def auto_apply_suggestions(
        self,
        confidence_threshold: Optional[float] = None,
        priority_threshold: int = 2,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """自动应用高置信度建议。

        【2026-08-29】``confidence_threshold=None``（默认）时，阈值由**反事实真实
        战绩**自适应推出（见 _resolve_confidence_threshold），而非使用固化先验。
        调用方显式传值则视为其明确意图，予以尊重并跳过自适应。

        护栏：证据不足 / 异常 / ``PL5_ADAPTIVE_THRESHOLD=0`` 时一律回退静态默认
        0.55；自适应结果被 clip 到 [0.35, 0.80] 且偏移不超过 ±0.15。

        规则:
        - confidence_level >= confidence_threshold
        - priority.value <= priority_threshold (1=urgent, 2=important, 3=regular)
        - status == pending
        - 参数必须在 ModelConfig 中

        参数:
            confidence_threshold: 最低置信度（None=由战绩自适应，默认；显式传值则跳过自适应）
            priority_threshold:   最低优先级值（默认2=IMPORTANT；URGENT=3/IMPORTANT=2/REGULAR=1，
                             值越大越紧急；仅自动应用优先级值 >= 该阈值的建议，REGULAR 仅记录供人工审阅）
            dry_run:             True=只报告，不实际修改

        返回:
            {"applied": [dict], "skipped": [dict], "dry_run": bool}
        """
        # 【2026-08-29】门控阈值由战绩自适应：仅在调用方未显式指定时生效，
        # 显式传参视为调用方明确意图并予以尊重（保证始终可覆盖）。
        if confidence_threshold is None:
            confidence_threshold, _thr_source = self._resolve_confidence_threshold()
        else:
            confidence_threshold = float(confidence_threshold)
            _thr_source = "caller-specified"

        pending = [r for r in self.suggestion_history if r.get("status") == "pending"]
        if not pending:
            return {"applied": [], "skipped": [], "dry_run": dry_run, "message": "无 pending 建议"}

        applied_list = []
        skipped_list = []

        # 按 confidence_level 降序排列，优先应用高置信
        pending_sorted = sorted(pending, key=lambda r: -r.get("confidence_level", 0))

        # 【2026-08-24·修复BUG-4 时间错位】建议新鲜度窗口：仅应用生成于最近
        # _MAX_SUGGESTION_AGE_DAYS 天内的建议，避免用多轮前的过期诊断决策调当前生产
        # （例：3 轮前诊断模型 A 弱生成下调建议，3 轮后 A 已恢复，但退化触发 auto_apply
        # 仍会套用过期诊断 -> 错误下调当前已恢复的模型）。
        _MAX_SUGGESTION_AGE_DAYS = int(os.environ.get("PL5_SUGGESTION_MAX_AGE_DAYS", "7"))

        # 【2026-08-29 反事实账本·纯增量】记录每一次「采纳/跳过」决策及当时生效的阈值快照。
        # 目的：让系统能从"没做的事"中学习 —— 被跳过的建议日后方可与真实开奖战绩 JOIN，
        # 用断点回归(RDD)检验该阈值切割是否真的含信息，从而由**战绩数据**决定阈值存废，
        # 而非让 0.55 / 2 这类固化先验永远锁死（客户诉求：进化不能仅依赖过去固有认知）。
        # 稳定性：本记录不改动任何判断逻辑，异常仅 debug，绝不阻断主链。
        _thr_snapshot = {
            "confidence_threshold": confidence_threshold,
            "priority_threshold": priority_threshold,
        }

        def _cf_record(rec, adopted, reason):
            """反事实账本落盘辅助：把采纳/跳过决策写入 counterfactual_ledger；失败仅 debug 不阻断。（auto_apply_suggestions 内嵌套）"""

            try:
                from src.core.learning.counterfactual_ledger import record_decision

                record_decision(
                    cycle=datetime.now().strftime("%Y-%m-%d"),
                    category=rec.get("category", ""),
                    confidence_level=float(rec.get("confidence_level", 0) or 0),
                    priority=int(rec.get("priority", 0) or 0),
                    adopted=adopted,
                    reason=reason,
                    suggestion_id=rec.get("id"),
                    thresholds=_thr_snapshot,
                )
            except Exception as _cf_exc:  # 记录失败绝不影响主流程
                logger.debug(f"[counterfactual] 决策记录跳过: {_cf_exc}")

        for record in pending_sorted:
            conf = record.get("confidence_level", 0)
            prio = record.get("priority", 99)
            cat = record.get("category", "")

            # 新鲜度校验（所有类通用；fusion_action 因每轮持续决策通常新鲜，不受影响）
            _ts = record.get("timestamp")
            if _ts:
                try:
                    _age = (datetime.now() - datetime.fromisoformat(str(_ts))).days
                    if _age > _MAX_SUGGESTION_AGE_DAYS:
                        skipped_list.append(
                            {
                                "id": record.get("id"),
                                "category": cat,
                                "reason": f"建议过期(生成于 {_age} 天前, 超 {_MAX_SUGGESTION_AGE_DAYS} 天窗口)",
                                "conf": conf,
                                "priority": prio,
                            }
                        )
                        _cf_record(
                            record,
                            False,
                            f"建议过期(生成于 {_age} 天前, 超 {_MAX_SUGGESTION_AGE_DAYS} 天窗口)",
                        )
                        continue
                except Exception as e:
                    logger.warning(f"[self_learning.py:L3628] 静默异常已留痕: {e!r}")

            # 过滤条件
            if conf < confidence_threshold:
                skipped_list.append(
                    {
                        "id": record.get("id"),
                        "category": cat,
                        "reason": f"置信度不足: {conf} < {confidence_threshold}",
                        "conf": conf,
                        "priority": prio,
                    }
                )
                _cf_record(record, False, f"置信度不足: {conf} < {confidence_threshold}")
                continue
            # priority 值口径: URGENT=3, IMPORTANT=2, REGULAR=1（值越大越紧急）
            # 仅自动应用优先级值 >= priority_threshold 的建议（默认2=IMPORTANT，REGULAR 跳过仅记录）
            # 【2026-08-24·修复BUG-1 融合决策断裂】fusion_action 是"每轮持续融合方式决策"，
            # 设计即 REGULAR(1)，但主链 auto_apply(priority_threshold=2) 会把它永久跳过 ->
            # fusion_policy.json 永不写出，多窗口融合子系统永远停在默认 blend 影子态，
            # 自学习"融合方式决策"能力形同虚设。故对 fusion_action 豁免 priority 过滤。
            if prio < priority_threshold and cat != "fusion_action":
                skipped_list.append(
                    {
                        "id": record.get("id"),
                        "category": cat,
                        "reason": f"优先级不足(仅记录): {prio} < {priority_threshold}",
                        "conf": conf,
                        "priority": prio,
                    }
                )
                _cf_record(record, False, f"优先级不足(仅记录): {prio} < {priority_threshold}")
                continue

            # 尝试应用
            res = self.apply_suggestion(suggestion_id=record.get("id"), dry_run=dry_run)
            if res.get("applied"):
                applied_list.append(res)
                # 【2026-08-29 复检修正】dry_run 仅为**演练**、未真实落地，**不入账**。
                # 原实现记 adopted=False + reason="已应用"，语义自相矛盾；更严重的是
                # 该记录会被当作"未采纳"计入**跳过组**，污染 RDD 判定 —— 可能让系统
                # 误判"阈值在误杀"从而错误放宽。演练不产生真实后果，不应进入战绩账本。
                if not dry_run:
                    _cf_record(record, True, "已应用")
            else:
                skipped_list.append(
                    {
                        "id": record.get("id"),
                        "category": cat,
                        "reason": res.get("message", "未知原因"),
                        "conf": conf,
                        "priority": prio,
                    }
                )
                _cf_record(record, False, str(res.get("message", "未知原因")))

        summary = {
            "applied": applied_list,
            "skipped": skipped_list,
            "dry_run": dry_run,
            "total_pending": len(pending),
            "applied_count": len(applied_list),
            "skipped_count": len(skipped_list),
        }
        logger.info(
            f"[SelfLearning V10] auto_apply 完成: "
            f"applied={len(applied_list)} skipped={len(skipped_list)} "
            f"(conf>={confidence_threshold}[{_thr_source}], "
            f"prio<={priority_threshold}, dry={dry_run})"
        )
        return summary

    def get_suggestion_report(self) -> List[str]:
        """生成建议文本报告：总数/优先级分布 + 逐条渲染 + 历史效果统计；无建议时输出稳定声明。"""

        structured = self.generate_structured_suggestions()
        text_lines: List[str] = []

        if not structured:
            text_lines.append("System running stably, all metrics normal")
            return text_lines

        urgent_count = sum(1 for s in structured if s.priority == SuggestionPriority.URGENT)
        important_count = sum(1 for s in structured if s.priority == SuggestionPriority.IMPORTANT)
        regular_count = sum(1 for s in structured if s.priority == SuggestionPriority.REGULAR)

        text_lines.append(f"=== V10.0 Optimization Suggestion Report ===")
        text_lines.append(
            f"Total {len(structured)} suggestions | Urgent:{urgent_count} Important:{important_count} Regular:{regular_count}"
        )
        text_lines.append("")

        for i, sug in enumerate(structured, 1):
            text_lines.append(f"--- Suggestion #{i} [{sug.priority.label}] ---")
            text_lines.append(sug.to_display_text())
            text_lines.append("")

        stats = self.get_suggestion_statistics()
        if stats["effect_sample_size"] > 0:
            text_lines.append("--- Historical Suggestion Effect Statistics ---")
            text_lines.append(
                f"Adoption rate: {stats['adoption_rate']}% | "
                f"Avg actual effect: {stats['avg_actual_effect']} | "
                f"Positive effect rate: {stats['positive_effect_rate']}%"
            )

        return text_lines

    def flush(self) -> None:
        """清空内存中的评估历史并落盘（保留文件但置空记录列表）。"""

        self.learning_history = []
        self._save_history()
        logger.info("[SelfLearning V10] Memory state flushed")

    def get_summary(self) -> Dict[str, Any]:
        """汇总自学习全景（性能/告警/动态阈值/综合分/学习决策/建议清单）供外部报告消费。"""

        perf = self.evaluate_recent_performance()
        need_retrain, reason = self.should_trigger_retrain()
        alert = self.check_performance_alert()
        dyn = self.calculate_dynamic_threshold()
        comp = self.compute_comprehensive_score()
        sug_stats = self.get_suggestion_statistics()
        learning_decision = self.decide_learning_action()

        structured_sugs = self.generate_structured_suggestions()
        suggestions_dicts = [s.to_dict() for s in structured_sugs]

        return {
            "version": "V10.0",
            "total_records": len(self.learning_history),
            "recent_performance": perf,
            "should_retrain": need_retrain,
            "retrain_reason": reason,
            "alert_status": alert,
            "dynamic_threshold": dyn,
            "comprehensive_score": comp,
            "learning_decision": learning_decision,
            "suggestions": suggestions_dicts,
            "suggestion_statistics": sug_stats,
        }