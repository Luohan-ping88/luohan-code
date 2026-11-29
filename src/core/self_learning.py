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
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import math
import os
import uuid
from enum import Enum, IntEnum
from pathlib import Path
from typing import Any

import numpy as np

from src.core.config import ModelConfig, get_model_config
from src.core.constants import FUSION_DEFAULT_WEIGHTS
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8, parse_iso_aware

# 【O-32 批次0 2026-09-30】原 logging.getLogger(__name__) 不在 PL5 命名空间，
# 其 INFO 被 root handler（level=WARNING）静默丢弃 —— L2717/2718/2824/3046
# 「[自学习] 偏振/D2/体制利用 重算触发」是**触发类**记录，实测 0 行 ⇒
# 只见失败、不见触发，自愈判定会误判「自学习从未触发」。
# 改用 get_logger(__name__)：渲染标签与原来逐字符相同（零台账 grep 风险），INFO 可落盘。
logger = get_logger(__name__)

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
# 原判据 any(top3_rate < _TOP3_ALERT_BELOW) 在 30 组合(无方向性零假设, 基线 _TOP3_BASELINE)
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

# === 【P-4】观察类建议：只记录、绝不进入 pending apply 队列（2026-09 自学习可达性修复） ===
# 这 6 类是"描述性洞察/变化感知器标注"（与 produce_direction_cards 的 observe_cats 同源），
# 不是可落地动作：只追加写 logs/self_learning_observations.jsonl 供观察/报告，
# 观察类（OBSERVATION_CATEGORIES）：只写观察台账 logs/self_learning_observations.jsonl，
# 绝不进入 suggestion_history -> auto_apply_suggestions / apply_suggestion 永不消费（纯描述，无动作）。
# 【2026-09-27·接线队列】correction_advisory 已从此集合移出：它进入 suggestion_history 队列
# （见 ADVISORY_ONLY_CATEGORIES），由日报告 + 人工评审消费 —— 修复此前"只写日志无人读 = 死代码"。
# 【2026-10-02·单一真源】观察类 category 的**唯一登记处**：新增/移除观察类只改这里，
# OBSERVATION_CATEGORIES 由它派生（此前是一份 9 项字面量，与测试期望的 6 项及
# produce_direction_cards 内部的 observe_cats 副本三者分叉，新增类别时必然漏改）。
OBSERVATION_GENERATOR_CATEGORIES: tuple[str, ...] = (
    "changepoint_insight",
    "polarization_state",
    "direction_arbiter",
    "regime_exploiter",
    "local_state_kinetics",
    "short_window_break",
    "process_integrity",
    "deviation_trajectory",
    "orientation_head_shadow",
    "delta_pattern_short",
    "window_drift_30",
)
OBSERVATION_CATEGORIES: frozenset[str] = frozenset(OBSERVATION_GENERATOR_CATEGORIES)

# 方向卡生产（produce_direction_cards）只处理这 6 类，是 OBSERVATION_CATEGORIES 的**真子集**：
# 其余 3 类（process_integrity / deviation_trajectory / orientation_head_shadow）经由
# _log_observation 或影子域直写台账，不进 suggestion 列表，故不产方向卡。
# ⛔ 语义上不等于全集，禁止与 OBSERVATION_CATEGORIES 互换；新增方向卡类别时须在此登记。
_DIRECTION_CARD_OBSERVE_CATEGORIES: frozenset[str] = frozenset(
    {
        "short_window_break",
        "changepoint_insight",
        "polarization_state",
        "direction_arbiter",
        "regime_exploiter",
        "local_state_kinetics",
    }
)
# 【2026-09-27·接线队列】advisory_only 类别：经 suggestion_history 队列消费（报告 + 人工评审），
# 但 auto_apply_suggestions 与 apply_suggestion 一律跳过 / 拒绝直接落地（影子：applied=False，不改权重）。
# 满足"至少要被消费"（不再死代码），同时守住"不自动改权重"铁律。
ADVISORY_ONLY_CATEGORIES: frozenset[str] = frozenset(
    {
        "correction_advisory",
    }
)


def _health_cfg_get(cfg: Any, key: str, default: Any) -> Any:
    """读 scheduler_config_v8.json 键：优先 ``self_learn_health`` 嵌套节（真源），兼容顶层。

    背景（2026-09-27 trust-but-verify 发现）：correction_advisory / human_correction 系列
    旋钮实际位于 self_learn_health 节内；此前 C-1 与方案A 直接读顶层，等于旋钮从未生效
    （kill-switch 被 fail-open 默认值掩盖）。本 helper 统一修复并保留顶层回退兼容。
    """
    if not isinstance(cfg, dict):
        return default
    _sec = cfg.get("self_learn_health")
    if isinstance(_sec, dict) and key in _sec:
        return _sec[key]
    return cfg.get(key, default)


_OBSERVATION_LOG_PATH = (
    Path(__file__).parent.parent.parent / "logs" / "self_learning_observations.jsonl"
)

# === 【P-6 SUG 门控】phase2 A/B 实验状态文件（只读直读 JSON，不 import phase2_ab_gate，避免耦合） ===
_AB_EXPERIMENT_STATE_PATH = (
    Path(__file__).parent.parent.parent / "logs" / "phase2_ab_experiment.json"
)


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
        "category",
        "confidence_level",
        "current_value",
        "description",
        "estimated_improvement_high",
        "estimated_improvement_low",
        "estimated_improvement_mid",
        "id",
        "parameter_name",
        "priority",
        "reasoning",
        "recommended_value",
        "source_metrics",
        "status",
        "timestamp",
        "title",
        "unit",
        "value_range_max",
        "value_range_min",
    )

    def __init__(
        self,
        category: str,
        priority: SuggestionPriority,
        title: str,
        description: str,
        parameter_name: str | None = None,
        current_value: float | None = None,
        recommended_value: float | None = None,
        value_range_min: float | None = None,
        value_range_max: float | None = None,
        unit: str = "",
        estimated_improvement_low: float = 0.0,
        estimated_improvement_mid: float = 0.0,
        estimated_improvement_high: float = 0.0,
        confidence_level: float = 0.5,
        reasoning: str = "",
        source_metrics: dict[str, Any] | None = None,
    ):
        self.id = f"SUG-{uuid.uuid4().hex[:8].upper()}"
        self.timestamp = now_utc8().isoformat()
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

    def to_dict(self) -> dict[str, Any]:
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
        model_config: ModelConfig | None = None,
        predictor: Any | None = None,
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
        self.learning_history: list[dict[str, Any]] = []
        self.suggestion_history: list[dict[str, Any]] = []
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
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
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
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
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
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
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
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[SelfLearning V10] Failed to save suggestion history: {exc}")

    def record_evaluation(
        self,
        accuracy: float,
        extra: dict[str, Any] | None = None,
        top8_accuracy: float | None = None,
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
        entry: dict[str, Any] = {
            "timestamp": now_utc8().isoformat(),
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
        per_position_topk: dict[str, float],
        edge: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """【V10.8 摘帽改造】记录逐位样本外 Top-k 命中率 + walk-forward 边缘判定。

        这是自学习环真正应消费的信号(替代旧的"5 位全中比例"~0.33 错配指标)。
        per_position_topk: {pos: top8_accuracy}。edge: walkforward edge_verdict dict。
        """
        overall = float(np.mean(list(per_position_topk.values()))) if per_position_topk else 0.0
        edge_detected = bool(edge.get("edge_detected", False)) if edge else False
        entry = {
            "timestamp": now_utc8().isoformat(),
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

    def diagnose_weaknesses(self, min_samples: int = 5) -> dict[str, Any]:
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
        diagnosis: dict[str, Any] = {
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

        position_rates: dict[str, list[float]] = {}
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

        model_rates: dict[tuple[str, str], list[float]] = {}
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
        eligible_mp: list[tuple[str, str, float, int]] = []  # 所有样本充足的 (model,position,rate,n)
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

        grouped_models: dict[str, list[float]] = {}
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
        # 原判据在 30 组合 无方向性零假设下每周期必然触发(单组合 P=0.528220),
        # 驱动 ~25min 全量重训, 与模型质量无关。见 _SEVERE_ALPHA 注释。
        _eval_severe_failure(diagnosis, eligible_mp)
        diagnosis["status"] = (
            "actionable" if diagnosis["logic_signals"] else "no_confirmed_weakness"
        )
        return diagnosis

    def detect_edge(self, window: int | None = None) -> dict[str, Any]:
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
        actual_effect: float | None = None,
        notes: str = "",
    ) -> bool:
        """按 id 更新建议结局（状态/实际效果/备注）并落盘；id 不存在返回 False。"""

        for record in self.suggestion_history:
            if record.get("id") == suggestion_id:
                record["status"] = status.value
                record["outcome_timestamp"] = now_utc8().isoformat()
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
        status_filter: SuggestionStatus | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """返回建议历史（可按状态过滤），按时间戳倒序，最多 limit 条。"""

        records = list(self.suggestion_history)
        if status_filter:
            records = [r for r in records if r.get("status") == status_filter.value]
        records.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        return records[:limit]

    def get_suggestion_statistics(self) -> dict[str, Any]:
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

    def _metric_accuracy_series(self, hist: list[dict[str, Any]] | None = None) -> list[float]:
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

    def calculate_dynamic_threshold(self, history=None) -> dict[str, Any]:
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
    def _infer_effective_n(recent: list[dict[str, Any]], n_windows: int) -> int:
        """[O-104] 反推命中率统计的有效样本量（保守口径）。

        记录里 `per_position_top8` 是「单位置近 N 期 top-8 命中率」，值 = k/N。
        用最小一致分母反推 N（10..120），n_eff = 5 位置 × N（**不**乘窗口个数——
        跨周期滚动窗口每期仅新增 1 期，重叠部分不是新证据）。
        反推失败时退化为 5×窗口数（最小值，最保守）。
        """
        for r in reversed(recent):
            pp = r.get("per_position_top8") or {}
            vals = [float(v) for v in pp.values() if isinstance(v, (int, float))]
            if not vals:
                continue
            for d in range(10, 121):
                if all(abs(v * d - round(v * d)) < 1e-6 for v in vals):
                    return int(5 * d)
        return int(max(5, 5 * n_windows))

    @staticmethod
    def mann_kendall_test(series: list[float]) -> dict[str, Any]:
        """Mann-Kendall 趋势检验（连续性校正 z、解析双侧 p）。

            p<0.05 判显著增/减(increasing/decreasing)；否则 |tau|>0.15 判弱趋势
            (improving/declining)；样本 <4 返回 unknown。重训判据与告警的趋势信号源。
            """
        n = len(series)
        if n < 4:
            return {"tau": 0.0, "p_value": 1.0, "trend": "unknown", "significance": False}

        # 【M-36】向量化 Kendall S = Σ_{i<j} sign(x_j - x_i)，等价原双重循环；
        # 对大 n 加内存保护（退化到按 i 分块向量化，仍 O(n^2) 计算但 C 层执行）。
        x = np.asarray(series, dtype=float)
        if n <= 6000:
            idx_i, idx_j = np.triu_indices(n, k=1)
            s = int(np.sum(np.sign(x[idx_j] - x[idx_i])))
        else:
            s = 0
            for i in range(n - 1):
                s += int(np.sum(np.sign(x[i + 1:] - x[i])))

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

    def compute_comprehensive_score(self, history=None) -> dict[str, Any]:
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

    def check_performance_alert(self) -> dict[str, Any]:
        """性能告警：Top-8 命中对照 0.74/0.77 告警线 + MK 趋势 + 综合分<0.40 三路信号。

            新口径下边缘(exploit)信号以 POSITIVE/INFO 记入 reasons；返回 alert_level 与理由列表。
            """
        perf = self.evaluate_recent_performance()
        mk_result = self._mk_trend_recent()
        comp_score = self.compute_comprehensive_score()

        alert_level = AlertLevel.NORMAL
        reasons: list[str] = []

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
            # 【M-22】原为 `is_significant and (not using_top8) and current_acc < 0.15`：
            # 0.15 是按旧公式（含 ×2 放大、饱和≈0.95）标定的阈值，在新 Top-8 口径
            # （稳态≈0.80）下量纲完全不同。且下方 S3 修复已明确"旧口径仅记录不升级告警"，
            # 此处却仍把旧口径升级为 URGENT，与既定口径自相矛盾。
            # 移除该遗留升级：旧口径只记录原因，告警级别统一由下方综合分阈值体系裁定。
            if is_significant and (not using_top8):
                reasons.append(
                    f"Significant declining trend (legacy caliber acc={current_acc:.4f}); "
                    "not upgraded to URGENT — legacy caliber is record-only"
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

    def _mk_trend_recent(self) -> dict[str, Any]:
        """近窗口口径隔离序列的 MK 检验；有效样本 <4 返回 unknown。"""

        recent = self.learning_history[-self.window :]
        # 【2026-08-30 修复 P0】口径感知：趋势检验只使用与近期一致的 top8 记录
        accs = self._metric_accuracy_series(recent)
        if len(accs) >= 4:
            return self.mann_kendall_test(accs)
        return {"tau": 0.0, "p_value": 1.0, "trend": "unknown", "significance": False}

    def evaluate_recent_performance(self, window: int = 0) -> dict[str, Any]:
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

        trend_p = float("nan")
        trend_sig = False
        if len(accs) >= 4:
            mk = self.mann_kendall_test(accs)
            trend = mk["trend"]
            trend_p = float(mk.get("p_value", float("nan")))
            trend_sig = bool(mk.get("significance", False))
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

        # 【O-104 2026-10-23】命中率口径诚实化。
        # Top-8 的零假设期望恒为 0.80（8/10 数字集合的组合恒等），单窗口由 5 位置 × 30 期
        # 共 150 个独立二项观测构成；跨周期滚动窗口每期只新增 1 期，高度重叠，
        # 把 10 个窗口当独立样本会把 se 低估约 3 倍，把噪声读成「显著下滑」。
        # => 输出保守有效样本量 n_eff（取单窗口 5×30，不叠加重叠收益）+ 95%CI + z + 判定。
        n_eff = self._infer_effective_n(recent, len(accs))
        base = 0.8
        se = math.sqrt(base * (1.0 - base) / n_eff) if n_eff > 0 else float("nan")
        z = (avg - base) / se if se == se and se > 0 else float("nan")
        if z == z:
            p_two = float(2.0 * (1.0 - 0.5 * (1.0 + math.erf(abs(z) / math.sqrt(2.0)))))
            ci_low, ci_high = avg - 1.96 * se, avg + 1.96 * se
            if abs(z) < 1.96:
                verdict = "INDISTINGUISHABLE"
            elif z < 0:
                verdict = "BELOW_BASELINE"
            else:
                verdict = "ABOVE_BASELINE"
        else:
            p_two, ci_low, ci_high, verdict = float("nan"), float("nan"), float("nan"), "UNKNOWN"

        perf = {
            "accuracy": avg,
            "trend": trend,
            "trend_p": trend_p,
            "trend_significant": trend_sig,
            "count": len(accs),
            "max": float(np.max(accs)),
            "min": float(np.min(accs)),
            "std": float(np.std(accs)),
            "baseline": base,
            "n_eff": int(n_eff),
            "se": se,
            "z": z,
            "p_value": p_two,
            "ci_low": ci_low,
            "ci_high": ci_high,
            "verdict": verdict,
        }

        return {
            "total_records": total,
            "recent_performance": perf,
            **perf,
        }

    def _retrain_gate(self, accuracy: float, count: int, source_reason: str):
        """重训守门（P2，基线校正口径）：仅在「已定位的显著下滑」且数据干净时放行。

        设计（对齐客户 2026-09-27 指令：i.i.d. = 长期均衡基线校正基准，非硬约束闸门）：
        - i.i.d. 是长期均衡基线，短期偏振是需定位/校正的真实信号，不再以"下滑恒为噪声"硬阻断学习；
        - 本门保留为**统计功效守门**：仅当样本充足(N≥200)且相对基线(0.80)的偏离达到显著
          (z≤-1.96) 时才放行重训——避免在小样本波动上过度反应（基线校正而非 i.i.d. 拒绝）；
        - 数据完整性破坏由 P0a 硬闸门（phase_process_integrity）单独拦截，不在此重复。
        - 返回 (override, note)：
            None  → 沿用原逻辑（fail-open，异常不破坏主链）
            False → 阻断重训（样本不足或偏离未达显著，避免过度反应）
            True  → 放行（已定位显著下滑 + 数据干净）
        """
        try:
            import math
            min_n_sig = 200  # 二项 SE=sqrt(0.8*0.2/200)=0.028；低于此 N 任何小幅下滑皆噪声
            if count < min_n_sig:
                return False, ("[i.i.d.护栏] 样本 N=%d<%d，命中率下滑在噪声域内，"
                               "不触发重训（拟合噪声=i.i.d.增益陷阱）" % (count, min_n_sig))
            se = math.sqrt(_TOP8_BASELINE * (1.0 - _TOP8_BASELINE) / count)
            z = (accuracy - _TOP8_BASELINE) / se if se > 0 else 0.0
            if z > -1.96:  # 未显著低于基线 → 噪声
                return False, ("[i.i.d.护栏] Top-8=%.4f 相对基线%.2f 的 z=%.2f 未达显著(z>-1.96)，"
                               "下滑属噪声，不触发重训" % (accuracy, _TOP8_BASELINE, z))
            # 显著下滑 + 数据由 P0a 已证干净 → 放行（零假设参照下基本不会到这）
            return True, "[守门通过] 显著下滑且数据干净，允许重训: %s" % source_reason
        except Exception as e:
            # [B-02 静默except加固] 控制流零变更：仍返回 (None, "") 沿用原 fail-open 语义，仅补留痕。
            # 该返回值等价于「守门不下结论」，此前异常与「判定通过」在下游不可区分；留痕后可见。
            logger.warning(
                "[self_learning:L1259 _retrain_gate] "
                "守门统计异常(fail-open 返回 None): %r", e,
            )
            return None, ""  # fail-open 沿用原逻辑

    def should_trigger_retrain(self) -> tuple[bool, str]:
        """重训判据（按序短路）：Top-8 低于 0.74 管线故障线 -> 显著下降趋势 ->
            下降且综合分<0.40 -> 历史均值跌幅超动态阈值 -> URGENT 告警。返回 (是否重训, 理由)。
            """
        if len(self.learning_history) < self.min_history:
            return (
                False,
                f"Insufficient history ({len(self.learning_history)} < {self.min_history})",
            )

        recent = self.evaluate_recent_performance()
        # 【M-21】原此处有一行 `self.evaluate_recent_performance(window=window//2)`，
        # 返回值被丢弃。该函数为纯计算（无缓存写入、无状态更新），故该调用是死代码，
        # 只会把窗口参数的评估耗时翻倍。已删除。
        dyn_thresh_info = self.calculate_dynamic_threshold()
        dyn_threshold = dyn_thresh_info["dynamic_threshold"]
        mk = self._mk_trend_recent()
        comp = self.compute_comprehensive_score()

        # === V10.8 摘帽改造: Top-8 显著低于随机基线 -> 管线故障, 触发重训 ===
        recent_records = self.learning_history[-self.window :]
        using_top8 = any("top8_accuracy" in r for r in recent_records)
        if using_top8 and recent["accuracy"] < _TOP8_ALERT_BELOW:
            gate = self._retrain_gate(recent["accuracy"], recent["count"], "top8_baseline")
            if gate[0] is False:
                return False, gate[1]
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
            gate = self._retrain_gate(recent["accuracy"], recent["count"], "urgent_alert")
            if gate[0] is False:
                return False, gate[1]
            return True, (
                f"[URGENT alert] {'; '.join(alert['reasons'])}. "
                f"Recommend immediate retraining to restore model performance."
            )

        return False, (
            f"Performance good (recent avg {recent['accuracy']:.4f}, "
            f"trend={mk['trend']}, comprehensive score={comp['comprehensive_score']:.4f}, "
            f"dynamic threshold={dyn_threshold:.4f})"
        )

    def decide_learning_action(self) -> dict[str, Any]:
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
        elif alert.get("alert_level") == AlertLevel.URGENT.value and should_retrain:
            # 仅 URGENT 告警（Top-8 噪声破线）不再单独强制全量重训；
            # 必须经 _retrain_gate 守门（显著下滑+数据干净）的 should_retrain 才放行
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
            "timestamp": now_utc8().isoformat(),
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
        # 【2026-09-27 T03】状态桶归属 + 可审计字段（只加不改；旁路观测 fail-open，
        # 任何异常不阻塞决策主路径，仅留痕 bucket=OBSERVE_FAILED）。
        try:
            from src.core.self_learn_guidance.state_signature import build_signature
            from src.core.self_learn_health.bucket_registry import resolve_bucket

            _sig = build_signature(None, None)
            _bucket = resolve_bucket(_sig.sources if isinstance(_sig.sources, dict) else {})
            decision["state_bucket_id"] = str(_bucket.get("bucket_id", "UNCLASSIFIED"))
            decision["state_bucket_detail"] = {
                "matched": bool(_bucket.get("matched")),
                "source": _bucket.get("source", ""),
                "n_sources_present": int(_bucket.get("n_sources_present", 0)),
            }
            decision["input_feature_hash"] = str(getattr(_sig, "data_fingerprint", "") or "")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            decision["state_bucket_id"] = "OBSERVE_FAILED"
            decision["state_bucket_detail"] = {"error": repr(exc)[:200]}
            logger.warning("[SelfLearning][self-learn-health] 桶解析失败(非致命): %r", exc)
        # 结构化 reason_codes / gate_verdicts / schema_version（由既有证据派生，零新增计算）
        try:
            decision["reason_codes"] = [decision.get("action", "")] + list(
                (decision.get("evidence", {}) or {}).get("logic_signals", []) or []
            )
            decision["gate_verdicts"] = {
                "alert_level": (decision.get("evidence", {}) or {}).get("alert_level"),
                "should_retrain": (decision.get("evidence", {}) or {}).get("should_retrain"),
                "weakness_status": (decision.get("evidence", {}) or {}).get("weakness_status"),
            }
            decision["schema_version"] = "1.1-bucket"
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[SelfLearning][self-learn-health] 审计字段派生失败(非致命): %r", exc)
        # 【2026-11-03 F3】confidence 来源标注：实测 89/89 条恒为 0.5，因为其值来自
        # OptimizationSuggestion 构造处的先验常量（0.50/0.55），不是由证据算出来的。
        # 它不参与任何门控判定，但对外呈现为「置信度」会被误读为实测置信。
        # 此处只**新增标注字段**，不改原 confidence（避免影响既有下游门控）。
        try:
            _ev = decision.get("evidence", {}) or {}
            _n = _ev.get("sample_size")
            _strength = (
                round(min(1.0, float(_n) / 30.0), 4)
                if isinstance(_n, (int, float)) and _n > 0
                else None
            )
            decision["confidence_kind"] = "prior_fixed"
            decision["confidence_note"] = (
                "confidence 为构造处先验常量(0.50/0.55)，非实测置信度，不参与门控判定"
            )
            decision["confidence_evidence_strength"] = _strength
        except Exception as exc:  # 标注失败不得影响决策落盘
            logger.debug("[SelfLearning] 置信度来源标注失败(忽略): %r", exc)
        try:
            from src.core.utils.atomic_io import atomic_write_json
            _DECISION_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            history = []
            if _DECISION_HISTORY_PATH.exists():
                raw = json.loads(_DECISION_HISTORY_PATH.read_text(encoding="utf-8"))
                history = raw if isinstance(raw, list) else []
            history.append(decision)
            atomic_write_json(_DECISION_HISTORY_PATH, history[-100:])
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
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
        historical_stats: dict[str, float] | None = None,
    ) -> tuple[float, float, float, float]:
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

    def _compute_accuracy_drop(self) -> tuple[float, float, float]:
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
        perf: dict[str, Any],
        mk: dict[str, Any],
        comp: dict[str, Any],
        alert: dict[str, Any],
    ) -> list[OptimizationSuggestion]:
        suggestions: list[OptimizationSuggestion] = []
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
            except (TypeError, ValueError) as e:
                # [B-02 静默except加固] 控制流零变更：仍回退 default_val，仅补留痕。
                logger.warning(
                    "[self_learning:L1572 _generate_parameter_suggestions] 超参当前值 %r=%r 转数值失败(回退默认 %r): %r",
                    param_name, current_config_value, default_val, e,
                )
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

            if action == "increase" or action == "decrease" or action == "fine_tune":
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
        perf: dict[str, Any],
        mk: dict[str, Any],
        comp: dict[str, Any],
        alert: dict[str, Any],
    ) -> list[OptimizationSuggestion]:
        suggestions: list[OptimizationSuggestion] = []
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
    ) -> dict[str, float] | None:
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

    def generate_structured_suggestions(self) -> list[OptimizationSuggestion]:
        suggestions: list[OptimizationSuggestion] = []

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

        # [F-08] 检测是否处于 NO_EDGE 状态（零假设参照下常态：无可预判边缘）
        edge = self.detect_edge()
        is_no_edge = not edge.get("edge_detected", False)

        param_sugs = self._generate_parameter_suggestions(perf, mk, comp, alert)
        model_sugs = self._generate_data_and_model_suggestions(perf, mk, comp, alert)

        if is_no_edge:
            # 【2026-09-06 去硬顶改造】旧逻辑: 未检出边缘即把参数/模型建议降级为
            # exploratory 并把置信度压到 ≤0.3 —— 等于把"近期未超越基线"当成禁止探索的
            # 硬顶，直接压制模型调优空间。现改为仅做基线比对标注：
            # 不降级 category、不压低 confidence_level；是否落地仍由经验回放 Wilson
            # 下界与 walk-forward 样本外检验裁定（让证据而非基线裁决）。
            for sug in param_sugs + model_sugs:
                sug.description = f"[基线比对: 近期未检出超越基线的稳定边缘] {sug.description}"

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
        # 属"变化感知器"标注，非 param/model 调优 -> 不入 is_no_edge 降级循环，系统不被基线预设结论限制。
        pol_sugs = self._generate_polarization_state_suggestions()

        # 【2026-09-02·客户诉求】方向裁决建议 (第 11 类 direction_arbiter)
        # 消费 direction_arbiter.json (Layer D · D2 三方向 OOS+置换+FDR)。同类"变化感知器"标注。
        arb_sugs = self._generate_direction_arbiter_suggestions()

        # 【2026-09-02·客户诉求】体制切换利用建议 (第 12 类 regime_exploiter)
        # 消费 regime_exploiter.json (Layer D · D5，门控休眠)。休眠态返回空列表(不制造噪声)。
        reg_sugs = self._generate_regime_exploiter_suggestions()

        # 【2026-09-10·客户范式修订】局部状态条件动能读数建议 (第 13 类 local_state_kinetics)
        # ⛔ 与第 1~12 类根本不同：不裁决、不产 NO_EDGE、不把信号判为噪声/伪信号，
        #    也不做回溯否决。只标注「当前模式在历史同签名类比集上的条件分布 + 波动范围 +
        #    当前动能分位 + 延续条件」。纯读数、永不 auto_apply。
        lsk_sugs = self._generate_local_state_kinetics_suggestions()

        # 【2026-10-06·客户拍板】短期变化形态读数建议 (第 14 类 delta_pattern_short)：
        # 客户明确方向——自学习学的是**近期数据的变化形态/模式、变化值的位数范围特征**，
        # 应用面向近期；长期频率均匀性已证明准 i.i.d.，不在那里消耗学习容量。
        # 本类只读数：变化幅度/微变率/跳变率/同数字复读/位域粘滞（[0-4]/[5-9] 转移），
        # 全部与 i.i.d. 解析零假设同报；纯描述、永不 auto_apply、不改生产数值。
        dp_sugs: list = []
        try:
            dp_sugs = self._generate_delta_pattern_suggestions() or []
        except Exception as _dp_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[自学习] 变化形态读数产出失败(非致命, 不影响主链): %s", _dp_err)

        # 【2026-10-06·客户拍板】窗口频率漂移读数建议 (第 15 类 window_drift_30)：
        # 客户定调——i.i.d. 与特征组合匹配不冲突，"前 30 期某几数字频繁、后 30 期
        # 少些（或相当）"本身就是 i.i.d. 抽样变异的显式表现；要做的是把这种模式/
        # 形态特征变化的**趋势·点·值**如实量化并加以利用。零假设基准为 Bin(30,0.1)
        # 精确枚举（MC 复核）；纯描述、永不 auto_apply、不改生产数值。
        wd_sugs: list = []
        try:
            wd_sugs = self._generate_window_drift_suggestions() or []
        except Exception as _wd_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[自学习] 窗口漂移读数产出失败(非致命, 不影响主链): %s", _wd_err)

        # 【2026-09-27·客户诉求】过程完整性感知（监控层接成自学习"眼睛"）：
        # i.i.d. = 长期均衡基线校正基准（非硬约束闸门）；本调用只写观察台账、fail-open，
        # 不改变任何建议/预测/数值行为。定位短期偏振与校正时机，供自学习"看得见"。
        try:
            self._perceive_process_integrity()
        except Exception as _pi_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[自学习] 过程完整性感知调用失败(非致命, 不影响主链): %s", _pi_err)

        # 【2026-09-27·客户诉求 C-0+】跨周期小偏差轨迹追踪 + 影子校正时机信号：
        # 细尺度(50/100/200)对每(位置,数字)算滚动频率偏差序列，检测『同向 + 跨多窗持续』
        # 的早期偏振候选；并产出影子校正时机信号（applied=False，不进 apply 队列、不改权重）。
        # i.i.d. 仅作噪声带标定（基线校正），非拒绝闸门。只读 + fail-open。
        try:
            self._track_deviation_trajectory()
        except Exception as _dt_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[自学习] 偏差轨迹追踪调用失败(非致命, 不影响主链): %s", _dt_err)

        # 【2026-09-27·客户诉求 C-1】C-0+ 候选升级为『建议校正』影子 advisory：
        # 跨尺度确认 + 偏差持续 2+ 期即触发（偏差2+期就要校正）；applied=False，不自动改权重。
        # 【2026-09-27·接线队列】_emit_correction_advisory 现返回 OptimizationSuggestion 列表，
        # 收集进 all_sugs -> _persist_suggestions 进入 suggestion_history（被报告+人工评审消费，修复死代码）。
        ca_sugs: list = []
        try:
            ca_sugs = self._emit_correction_advisory() or []
        except Exception as _ca_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[自学习] 校正建议产出失败(非致命, 不影响主链): %s", _ca_err)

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
            + lsk_sugs
            + dp_sugs
            + wd_sugs
            + ca_sugs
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
            elif sug.category == "local_state_kinetics":
                # LSK 读数按 (位置/特征/连长档) 独立保留，避免类别去重只留一条
                _sm = getattr(sug, "source_metrics", None) or {}
                _key = ("local_state_kinetics", _sm.get("position"), _sm.get("feature"),
                        _sm.get("min_run"))
            elif sug.category == "changepoint_insight":
                # 变化点事件按位置独立保留(观测中事件与突破口候选可并存)
                _sm = (getattr(sug, "source_metrics", None) or {})
                _key = ("changepoint_insight", _sm.get("position"), _sm.get("action"))
            elif sug.category == "delta_pattern_short":
                # 变化形态读数按 (位置/窗口/指标) 独立保留，避免类别去重只留一条
                _sm = (getattr(sug, "source_metrics", None) or {})
                _key = ("delta_pattern_short", _sm.get("position"), _sm.get("window"), _sm.get("metric"))
            elif sug.category == "window_drift_30":
                # 窗口漂移读数按 (action/位置/数字) 独立保留：点态与叠套反应点可并存，
                # 同 action 下 (位置,数字) 唯一，避免类别去重只留一条
                _sm = (getattr(sug, "source_metrics", None) or {})
                _key = (
                    "window_drift_30",
                    _sm.get("action"),
                    _sm.get("position"),
                    _sm.get("digit"),
                )
            elif sug.category == "correction_advisory":
                # 【2026-09-27·接线队列】按 (位置/数字/方向) 独立保留，避免类别去重只留一条；
                # 与 _suggestion_key 的 correction_advisory 分支保持一致。
                _sm = (getattr(sug, "source_metrics", None) or {})
                _key = ("correction_advisory", _sm.get("position"), _sm.get("digit"), _sm.get("direction"))
            else:
                _key = sug.category
            if _key not in seen_keys:
                suggestions.append(sug)
                seen_keys.add(_key)

        self._persist_suggestions(suggestions)

        # 【P0·SG-01/02/05/07】方向卡旁路（L0 观察，零生产影响，全链非阻断）：
        # 把 5+1 类悬挂感知建议转成 DirectionCard 落盘台账 + 进报告。
        # 任何异常仅 WARNING 降级，绝不影响主链 / 16 步成功率统计。
        try:
            self.produce_direction_cards(suggestions)
        except Exception as _dc_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 产方向卡旁路失败(非致命, 不影响主链/16步): {_dc_err}")

        return suggestions

    # ------------------------------------------------------------------
    # 【P0·SG-05】方向卡旁路：5+1 类悬挂感知 -> DirectionCard（L0 观察）
    # ------------------------------------------------------------------
    def _guidance_data_prefix(self) -> tuple[Any, int | None]:
        """尝试取当期数据前缀 ``df.iloc[:t]`` 用于 StateSignature 指纹（只读）。

        取不到时返回 ``(None, None)``（fingerprint 退化为占位，不影响产卡；
        只读，不触碰任何生产 pkl）。
        """
        try:
            import pandas as pd

            from src.core.config import PROCESSED_DATA_DIR

            p = PROCESSED_DATA_DIR / "pl5_processed.csv"
            if p.exists():
                df = pd.read_csv(p)
                return df, len(df)
        except Exception as _e:  # pragma: no cover - 防御性  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 读当期数据前缀失败(方向卡 fingerprint 退化为占位): {_e}")
        return None, None

    def produce_direction_cards(self, suggestions: list[OptimizationSuggestion]) -> None:
        """【P0·SG-05】把 5+1 类悬挂感知建议转成 L0 观察方向卡并落盘台账。

        仅观察：产卡 / 落盘 / 进报告，绝不触碰模型权重 / 特征 / 预测数值。
          - 第 7/9/10/11/12 类 -> 各产一张 L0 观察卡（knob 引用白名单 K1~K5）
          - 第 13 类 local_state_kinetics -> L0 强制钉死（代码拒绝升档，铁律 Q3）
          - ``observe_enabled=false`` 时整体跳过（不产卡、不落盘，SG-04）
          - ``soft_bias_enabled`` 仅作记录，P0 不据其升档（L0 恒定）

        异常安全：单卡失败不影响其他卡；本方法整体失败由调用方 try/except 兜底。
        """
        from src.core.self_learn_guidance import load_guidance_config
        from src.core.self_learn_guidance.card_ledger import write_card
        from src.core.self_learn_guidance.direction_card import build_card_from_suggestion
        from src.core.self_learn_guidance.state_signature import build_signature

        cfg = load_guidance_config()
        if not cfg.observe_enabled:
            # 铁律：observe_enabled=false 时 SG-01~03 完全不执行
            return

        # 【2026-10-02·消除硬编码副本】原为就地硬编码的 6 项集合（与 OBSERVATION_CATEGORIES
        # 分叉的第二份真源），改为引用模块级常量；集合内容与改前逐项一致，行为零变更。
        observe_cats = _DIRECTION_CARD_OBSERVE_CATEGORIES
        sel = [s for s in (suggestions or []) if getattr(s, "category", None) in observe_cats]
        if not sel:
            return

        # 状态签名（只读汇聚 8 源；df 不可得时退化为占位 fingerprint）
        df, t = self._guidance_data_prefix()
        sig = build_signature(df, t)

        for sug in sel:
            try:
                card = build_card_from_suggestion(sug, sig, cfg)
                ok, errs = card.validate()
                if ok:
                    write_card(card, rejected=False)
                else:
                    # 被拒卡同样留痕（rejected 行），不得静默丢弃
                    write_card(card, rejected=True, reject_reason="; ".join(errs))
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[自学习] 单卡产出失败(非致命): {_e}")

    def _load_group_ablation(self) -> dict[str, Any]:
        """读取特征组消融影子实验结果（Stage 0 归因底座，只读）。

        merit_ledger 的 by_feature_group 中，各组始终同时启用 ⇒ 100% 共现 ⇒
        无法把战绩归因到单个组。消融实验提供单组的独立增益估计，用于交叉验证。
        返回 {"groups": {组名: {"delta":.., "ci_low":.., "ci_high":.., "n_samples":..}},
              "baseline_top8":.., "cycle":..}；文件缺失/损坏时返回 {}。
        """
        try:
            from src.core.features.group_ablation import OUTPUT_PATH as _ABL_PATH
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning._load_group_ablation] 导入消融模块失败(降级返回空): {_e}")
            return {}
        try:
            if not _ABL_PATH.exists():
                return {}
            import json as _json

            d = _json.loads(_ABL_PATH.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning._load_group_ablation] 消融结果解析失败(降级返回空): {_e}")
            return {}

    @staticmethod
    def _ablation_conflict(abl_stat: dict[str, Any], action: str) -> bool:
        """消融证据与经验裁决是否冲突（置信区间整体与裁决方向相反）。"""
        try:
            lo = float(abl_stat.get("ci_low", 0.0))
            hi = float(abl_stat.get("ci_high", 0.0))
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning._ablation_conflict] 置信区间解析失败(降级返回 False): {_e}")
            return False
        if action == "boost":
            return hi < 0  # 声称该组有益，但消融显示其贡献显著为负
        if action == "degrade":
            return lo > 0  # 声称该组无益，但消融显示其贡献显著为正
        return False

    def _generate_experience_replay_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-08-27·客户诉求】经验回放建议 (第 8 类)。

        不先验定义噪声/上限。读取经验回放库的 merit_ledger，对任一策略/特征组：
        若其跨多次部署的真实样本外命中率的 Wilson 置信下界稳定高于长期基线(0.80)，
        即便它曾被 FDR/置换门「判为噪声/不通过」，也应由经验裁决为可信任信号，
        建议提升其融合权重或重新纳入可信信号集。反之，若经验战绩长期低于基线，
        亦由经验判定为弱信号，无需先验宣布。
        """
        out: list[OptimizationSuggestion] = []
        try:
            from src.core.learning.experience_replay import merit_ledger

            ledger = merit_ledger(min_deployments=3)
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning._generate_experience_replay_suggestions] 经验回放库读取失败(降级返回空列表): {_e}")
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
        # 【2026-09-26·R3 断污染】merit 账本判别力体检（纯读数，只加日志，绝不入 apply）。
        # 病灶：by_feature_group 25/25 组 proxy=true（弱证据代理）、oos_hit_rate 仅
        # 5 个不同取值（20 组并列 0.9356）→ 零判别力却仍 credible=true，是本通道
        # 批量产出「fg:xxx 不写融合权重」拒绝的上游噪音源。
        _merit_quality = None
        try:
            from src.core.self_learn_health.merit_quality import assess as _assess_merit_quality

            _merit_quality = _assess_merit_quality(ledger, dim="feature_group")
            logger.info(
                "[self-learn-health] merit 判别力体检: dim=feature_group "
                "n_groups=%s distinct_rate_values=%s proxy_ratio=%s credible_count=%s "
                "discriminative=%s status=%s",
                _merit_quality.n_groups,
                _merit_quality.distinct_rate_values,
                _merit_quality.proxy_ratio,
                _merit_quality.credible_count,
                _merit_quality.discriminative,
                _merit_quality.status,
            )
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self-learn-health] merit 判别力体检失败(降级为按 credible 原判据): {_e!r}")

        # 同时审视「策略」「特征组」「模型」三个维度的经验战绩。
        # by_model 为最细粒度：直接甄别 stacking/copula/hmm/mamba/itransformer/bayesian 谁真可信。
        _fg_blocked_by_discriminative = 0
        for dim, table in (
            ("strategy", ledger.get("by_strategy", {})),
            ("feature_group", ledger.get("by_feature_group", {})),
            ("model", ledger.get("by_model", {})),
        ):
            for name, stat in table.items():
                if not stat.get("credible"):
                    continue
                # 【2026-09-26·R3 fail-closed 守卫】feature_group 维度额外要求「判别力」。
                # 仅 credible 不足以消费：多组 oos_hit_rate 并列同值（零判别力）时，
                # 由此生成的调权建议是纯噪音。判别力标志由 experience_replay 逐条标注；
                # 缺失/非 True 一律跳过（fail-closed，缺数不补 False 之外的任何推断）。
                if dim == "feature_group" and stat.get("discriminative") is not True:
                    _fg_blocked_by_discriminative += 1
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
        if _fg_blocked_by_discriminative:
            logger.info(
                "[self-learn-health] 经验回放建议: feature_group 维度因判别力不足跳过 %s 条"
                "（R3 断污染守卫，属预期——该维度当前零判别力）",
                _fg_blocked_by_discriminative,
            )
        # 【自纠正·2026-08-27 复检】每周期用当前 merit 重算并覆写经验回放策略文件，
        # 使 6 模型融合权重始终反映最新真实样本外战绩（中立模型决策自动剔除，杜绝陈旧残留）。
        try:
            from src.core.learning.experience_replay import (
                sync_experience_replay_policy as _sync,
            )

            _sync()
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning.py:L2008] 静默异常已留痕: {e!r}")
        return out

    def _generate_edge_suggestions(self) -> list[OptimizationSuggestion]:
        """【V10.8 摘帽改造】由 walk-forward 边缘判定驱动的闭环建议(知识图谱)。

        有稳定边缘 -> 建议放大(启用 cross_period_state 类特征组并过 FDR 门);
        边缘不稳定 -> 持续观察; 无边缘 -> 诚实报告维持随机基线。
        """
        edge = self.detect_edge()
        sugs: list[OptimizationSuggestion] = []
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

    def _generate_strategy_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-08-24·阶段2】由经验诊断驱动的『预测策略』建议。

        与参数调优不同，本类建议直接产出下一期融合权重(ensemble_weights)，
        经 auto_apply -> apply_suggestion -> predictor.apply_strategy_weights 落地到预测动作。

        经验来源(均为已落地的真实反馈闭环):
          - diagnose_weaknesses(): 哪些模型近期 Top3 命中率显著低于 0.30(样本>=5)
          - 默认 6 模型基准权重(唯一真源 src/core/constants.py::FUSION_DEFAULT_WEIGHTS)

        设计边界(诚实且安全):
          - 即使在 NO_EDGE(无可预判边缘)下也允许产出——因为它是对『已观测表现』的稳健再平衡,
            不是宣称预测边缘/拟合伪信号; 且落地后受 predictor 的 min_weight 地板与可配置 max_weight 护栏约束。
          - 仅当确有弱模型证据(sample>=5 且 rate<0.30)才下调其权重, 其余模型按"被下调量再分配"自然升高,
            不 artificially 抬高任何模型到虚假置信。
          - 若无弱模型证据 -> 返回空列表(维持基准权重, 不制造动作)。
        """
        sugs: list[OptimizationSuggestion] = []
        weakness = self.diagnose_weaknesses(min_samples=5)
        weak = weakness.get("weak_models", [])
        if not weak:
            return sugs  # 无经验证据 -> 不动作

        # 默认 6 模型基准 = 融合唯一真源（src/core/constants.py::FUSION_DEFAULT_WEIGHTS）。
        # 【2026-11-14】此处原为第 4 份手抄字面量（与 enhanced/online/regime 三处同值）。
        # 本方法产出的 ensemble_weights 会经 apply_suggestion -> predictor.apply_strategy_weights
        # 直接进预测动作，若基准与 predictor 兜底值漂移，会以「策略建议」的名义静默改权重。
        # 取副本：下方 adjusted = dict(base) 之外的任何原地改都不能反噬真源。
        base = dict(FUSION_DEFAULT_WEIGHTS)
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

    def _generate_short_window_break_suggestions(self) -> list[OptimizationSuggestion]:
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
        sugs: list[OptimizationSuggestion] = []
        try:
            # 【2026-08-29 清理】原此处还导入 StructuralBreakMonitor，但本函数只消费其
            # 已落盘的 state(_STATE_PATH)，从不实例化该类 —— 属未使用导入，移除。
            import os as _os

            from src.core.analysis.structural_break_monitor import _STATE_PATH

            if not _os.path.exists(_STATE_PATH):
                return sugs  # 监测未运行过 -> 不动作
            with open(_STATE_PATH, "r", encoding="utf-8") as fh:
                state = json.load(fh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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

    def _generate_changepoint_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-01·客户诉求】号码变化点事件洞察建议 (第 9 类 changepoint_insight)。

        消费 changepoint_ledger 的事件级台账（检出→持续→关闭→后验甄别）：
          - 有 open 事件  -> 提示当前处于变化观测期（哪些位置/哪些数字、持续多久）
          - 有 verdict=continue 的历史事件 -> 提示"突破口候选"（描述性证据，
            长期积累，最终裁定必须经验回放 Wilson 门——不因单事件改生产）
          - 台账为空/无事件 -> 不制造伪动作，返回空列表（诚实纪律）

        安全约束: 只读 changepoint_events.json；REGULAR 优先级 + 不写生产。
        """
        sugs: list[OptimizationSuggestion] = []
        try:
            from src.core.analysis.changepoint_ledger import (
                _POST_VERIFY_K as _CP_K,
            )
            from src.core.analysis.changepoint_ledger import (
                get_changepoint_insight,
            )

            insight = get_changepoint_insight()
            if not insight.get("available"):
                return sugs
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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

    def _generate_delta_pattern_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-10-06·客户拍板】短期变化形态读数建议 (第 14 类 delta_pattern_short)。

        客户明确方向：自学习学的是**近期数据的变化形态/模式、变化值的位数范围特征**，
        应用面向近期（长期频率均匀性已证明准 i.i.d.，不在那里消耗学习容量）。
        消费 src/core/analysis/delta_pattern 的读数：变化幅度/微变率/跳变率/
        同数字复读/位域粘滞，逐位置 × 30 期窗口，挑 |z| 最大 3 项展示。

        诚实纪律（不可妥协）:
          · 全部读数与 i.i.d. 解析零假设同报（冻结基准见 delta_pattern._IID_*）；
          · 短窗 z 仅描述性排序，|z| 大不构成"学到模式"的断言；
          · 唯一合法判据 = 同窗对称对照 + 跨部署样本外（走 R2 守门 + 拍板后入契约）；
          · 纯描述、REGULAR 优先级、不进 apply 队列（观察族硬隔离）、不改生产数值。
        """
        sugs: list[OptimizationSuggestion] = []
        try:
            from src.core.analysis.delta_pattern import _top_reads, get_delta_pattern_insight

            insight = get_delta_pattern_insight()
            if not insight.get("available"):
                return sugs
            top = _top_reads(insight, max_items=3)
            if not top:
                return sugs
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 变化形态读数失败(非致命): {e}")
            return sugs

        for rd in top:
            bl = insight.get("iid_baseline", {})
            sugs.append(
                OptimizationSuggestion(
                    category="delta_pattern_short",
                    priority=SuggestionPriority.REGULAR,
                    title=(
                        f"变化形态读数 [{rd['position']}·{rd['window']}期] {rd['label']}: "
                        f"{rd['obs']} (i.i.d.期望见描述)"
                    ),
                    description=(
                        f"位置 {rd['position']} 最近 {rd['window']} 期相邻变化形态: "
                        f"{rd['label']} = {rd['obs']}。该量在 i.i.d. 均匀零假设下的解析期望"
                        f"已随读数内置（如位域粘滞率 0.50、同数字复读率 0.10、跳变率 0.42）。"
                        f"短窗 z={rd['z']} 仅为描述性排序，不构成学到模式的断言；"
                        f"唯一合法判据是同窗对称对照 + 跨部署样本外，入契约须走 R2 守门 + 拍板。"
                        f"诚实边界: 本读数只记录近期变化形态供观察, 不动作、不改生产。"
                    ),
                    confidence_level=0.50,
                    reasoning=f"零假设基准已内置: {json.dumps(bl, ensure_ascii=False)[:120]}",
                    source_metrics={
                        "action": "observe_delta_pattern",
                        "position": rd["position"],
                        "window": rd["window"],
                        "metric": rd["metric"],
                        "obs": rd["obs"],
                        "z": rd["z"],
                    },
                )
            )
        return sugs

    def _generate_window_drift_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-10-06·客户拍板】窗口频率漂移读数建议 (第 15 类 window_drift_30)。

        客户定调：i.i.d. 与特征组合匹配不冲突——"上个 30 期某几数字开出频繁、
        下个 30 期开出少些（或相当）"本身就是 i.i.d. 抽样变异的显式表现；
        要做的是把这种数据模式/形态特征变化的**趋势·点·值**如实量化并加以利用。
        消费 src/core/analysis/window_drift 的读数：末 30 vs 前 30 逐(位置×数字)
        计数差 z（点）、最近 3 个不重叠 30 期窗方向同号（趋势）、按 |z| 排序的
        top 值；挑 |z| 最大 3 项展示。

        诚实纪律（不可妥协）:
          · 零假设基准 = Bin(30,0.1) 精确枚举值（30 万次端到端 MC 复核，偏差
            均 <0.001），全部随读数同报（window_drift._NULL_*）；
          · 50 组多重比较下纯随机 |z|>2 期望出现 2.59 组——单对 |z|>2 绝不构成
            "学到模式"的断言；
          · 唯一合法判据 = 同窗对称对照（hot vs cold）+ 跨部署样本外（R2 守门
            + 拍板后才可入契约）；
          · 纯描述、REGULAR 优先级、不进 apply 队列（观察族硬隔离）、不改生产数值。
        """
        sugs: list[OptimizationSuggestion] = []
        try:
            from src.core.analysis.window_drift import (
                _top_reactive_reads,
                _top_reads,
                get_stacked_drift_insight,
                get_window_drift_insight,
            )

            insight = get_window_drift_insight()
            top = _top_reads(insight, max_items=3) if insight.get("available") else []
            # 【2026-10-06·客户指令】叠套检验反应点读数（最低 5 期及以上叠套）：
            # 滑动差分 + 连续确认，零假设精确枚举（p_confirm=p_single^r，独立性定理）。
            # 默认判据 (s=5,t=4,r=2) 全历史零假设期望反应点 0.023 个——零误报哨兵，
            # 只在极端结构突变（如数字饥饿/垄断级）时触发。
            reactive = []
            try:
                stacked = get_stacked_drift_insight()
                if stacked.get("available"):
                    reactive = _top_reactive_reads(stacked, max_items=2)
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[自学习] 叠套反应点读数失败(非致命): {e}")
            # 【2026-10-06·待拍板项落地】W=15 点态快读（辅助观察列，仅点、不趋势）：
            # 响应 7.5 期（vs W=30 的 15 期）；tie 率 25% 下趋势读数失真，故 max_windows=2
            # 只出点态；零假设走逐 W 精确枚举 + top-1 MC 分位（与 W=30 同一纪律）。
            insight15 = get_window_drift_insight(window=15, max_windows=2)
            fast15 = (
                _top_reads(insight15, max_items=1) if insight15.get("available") else []
            )
            if not top and not reactive and not fast15:
                return sugs
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 窗口漂移读数失败(非致命): {e}")
            return sugs

        agg = insight.get("aggregate") or {}
        for rd in top:
            bl = insight.get("iid_baseline", {})
            trend_label = {"up": "连续上升", "down": "连续下降", "mixed": "方向不连续"}.get(
                rd["trend"], "趋势样本不足(3 窗才判)"
            )
            sugs.append(
                OptimizationSuggestion(
                    category="window_drift_30",
                    priority=SuggestionPriority.REGULAR,
                    title=(
                        f"窗口频率漂移 [{rd['position']}·数字{rd['digit']}] "
                        f"末30期 {rd['counts_last']} 次 vs 前30期 {rd['counts_prev']} 次 "
                        f"(z={rd['drift_z']}, {trend_label}, "
                        f"零假设top-1 P50={bl.get('top1_abs_z_p50')}/P95={bl.get('top1_abs_z_p95')})"
                    ),
                    description=(
                        f"位置 {rd['position']} 数字 {rd['digit']} 最近 3 个不重叠 30 期窗"
                        f"计数（旧→新）={rd['counts']}。末窗 vs 前窗计数差 z={rd['drift_z']}"
                        f"（零假设 sd={bl.get('sd_diff')} 解析），趋势读数={trend_label}。诚实边界: "
                        f"窗口间频率起伏本身是 i.i.d. 抽样变异的显式表现；50 组多重比较下"
                        f"纯随机 |z|>2 期望出现 {bl.get('expected_exceed2_of_50')} 组，"
                        f"本读数只做描述性排序，不构成学到模式的断言。"
                        f"★关键: 本读数 top-1 是 50 组里挑的最大值，其零假设分位数 P50="
                        f"{bl.get('top1_abs_z_p50')}、P95={bl.get('top1_abs_z_p95')}（极值解析），"
                        f"纯随机下 top-1 几乎必然 |z|>2、约 5% 概率 >{bl.get('top1_abs_z_p95')}——"
                        f"单组 |z|≈2.5~3.4 不构成『学到模式』的断言；唯一合法判据是同窗对称对照"
                        f"+ 跨部署样本外，入契约须走 R2 守门 + 拍板。本读数只记录近期漂移形态供观察, "
                        f"不动作、不改生产。"
                    ),
                    confidence_level=0.50,
                    reasoning=(
                        f"零假设基准: 单组P(|z|>2)={bl.get('p_exceed2_single')}, "
                        f"50组期望={bl.get('expected_exceed2_of_50')}, "
                        f"top-1 P50/P95={bl.get('top1_abs_z_p50')}/{bl.get('top1_abs_z_p95')}, "
                        f"trend_null={bl.get('trend_consistent_rate')}"
                    ),
                    source_metrics={
                        "action": "observe_window_drift",
                        "position": rd["position"],
                        "digit": rd["digit"],
                        "counts": rd["counts"],
                        "drift_z": rd["drift_z"],
                        "trend": rd["trend"],
                        "n_exceed2": agg.get("n_exceed2"),
                        "trend_consistent_rate": agg.get("trend_consistent_rate"),
                    },
                )
            )
        for rd in reactive:
            sugs.append(
                OptimizationSuggestion(
                    category="window_drift_30",
                    priority=SuggestionPriority.REGULAR,
                    title=(
                        f"叠套反应点 [{rd['position']}·数字{rd['digit']}] "
                        f"{rd['direction'] == 'up' and '升温' or '降温'} 峰值|d|={rd['peak_abs_d']} "
                        f"持续{rd['run_len']}步 (定位期 {rd['reactive_period']})"
                    ),
                    description=(
                        f"叠套检验（步长 5 期，最低 5 期及以上叠套）检出反应点：位置 "
                        f"{rd['position']} 数字 {rd['digit']} 在期 {rd['reactive_period']} 前后出现"
                        f"{'升温' if rd['direction'] == 'up' else '降温'}突变，滑动差分 |d|≥4 连续 "
                        f"{rd['run_len']} 步确认，峰值 |d|={rd['peak_abs_d']}。诚实边界: 该判据零假设"
                        f"经 Bin(5,0.1) 精确枚举（连续 2 步确认 p_confirm=p_single^2，独立性定理 "
                        f"W≥3s），全历史零假设期望反应点 0.023 个——触发即代表极端结构突变"
                        f"（如数字饥饿/垄断级异常），但只作观察定位登记，不构成模式断言、"
                        f"不动作、不改生产；任何利用须经同窗对称对照 + 跨部署样本外 R2 守门。"
                    ),
                    confidence_level=0.55,
                    reasoning=(
                        "零假设精确枚举: p_single(5,4)=5.498e-4, p_confirm=3.023e-7 "
                        "(scripts/stacked_reactive_param_design.py)"
                    ),
                    source_metrics={
                        "action": "observe_window_drift_reactive",
                        "position": rd["position"],
                        "digit": rd["digit"],
                        "reactive_period": rd["reactive_period"],
                        "direction": rd["direction"],
                        "peak_abs_d": rd["peak_abs_d"],
                        "run_len": rd["run_len"],
                    },
                )
            )
        bl15 = (insight15.get("iid_baseline") or {}) if insight15.get("available") else {}
        for rd in fast15:
            sugs.append(
                OptimizationSuggestion(
                    category="window_drift_30",
                    priority=SuggestionPriority.REGULAR,
                    title=(
                        f"窗口漂移快读(W=15) [{rd['position']}·数字{rd['digit']}] "
                        f"末15期 {rd['counts_last']} 次 vs 前15期 {rd['counts_prev']} 次 "
                        f"(z={rd['drift_z']}, 零假设top-1 P50={bl15.get('top1_abs_z_p50')}"
                        f"/P95={bl15.get('top1_abs_z_p95')})"
                    ),
                    description=(
                        f"【辅助观察列·仅点态】位置 {rd['position']} 数字 {rd['digit']} "
                        f"末 15 期 vs 前 15 期计数差 z={rd['drift_z']}（零假设 sd="
                        f"{bl15.get('sd_diff')} 精确枚举）。快读定位: 响应 7.5 期（W=30 "
                        f"为 15 期）；仅点、不趋势——W=15 tie 率 25.0%，趋势读数失真"
                        f"（window-size-selection-analysis §3）。诚实边界: 50 组多重比较下"
                        f"纯随机 |z|>2 期望出现 {bl15.get('expected_exceed2_of_50')} 组；"
                        f"top-1 是 50 组挑的最大值，零假设 P50={bl15.get('top1_abs_z_p50')}、"
                        f"P95={bl15.get('top1_abs_z_p95')}（MC 模拟带相关零分布）——单组读数"
                        f"不构成学到模式的断言；唯一合法判据是同窗对称对照 + 跨部署样本外。"
                        f"本读数只记录近期快变供观察, 不动作、不改生产。"
                    ),
                    confidence_level=0.50,
                    reasoning=(
                        f"W=15 零假设精确枚举: sd={bl15.get('sd_diff')}, "
                        f"50组期望|z|>2={bl15.get('expected_exceed2_of_50')}, "
                        f"top-1 P50/P95={bl15.get('top1_abs_z_p50')}/{bl15.get('top1_abs_z_p95')}"
                    ),
                    source_metrics={
                        "action": "observe_window_drift_fast15",
                        "position": rd["position"],
                        "digit": rd["digit"],
                        "counts": rd["counts"],
                        "drift_z": rd["drift_z"],
                        "window": 15,
                    },
                )
            )
        return sugs

    def _generate_polarization_state_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-02·客户诉求】偏振状态观测建议 (第 10 类 polarization_state)。

        消费 polarization_state.run_polarization_state() 落盘的 models/polarization_state.json
        （Layer D 只读读数：D3 偏振记忆 + D4 回复力总闸）。本类建议是"变化感知器"标注，
        非参数/模型调优，因此【不参与】generate_structured_suggestions 内的 NO_EDGE 降级
        （is_no_edge 仅作用于 param_sugs+model_sugs），系统不被基线预设结论限制。

        诚实纪律:
          · 只标注"短期偏振可观测 / 无记忆 / 无回复力"，不宣称边缘、不注入伪信号；
          · 仅当 Hurst 显著<0.5（回复力真实出现）才升级提示"可激活 D2 revert 分支"；
          · 任何生产裁定必须经经验回放 Wilson 门 + A/B 待命，本类只建议不动作。
        安全约束: 只读 models/polarization_state.json；缺失时惰性调用 run_polarization_state()
        自举（纯历史读 + 新文件写，不碰 latest.json/pkl），失败则空列表(非致命)。

        【2026-09-09·C2】与 D2 同一缺陷修复：原文判据 ``if not os.path.exists(_STATE_PATH)``
        只判存在、不判新鲜度，09-02 08:24 落盘的 7709 期读数被一路消费到 7716 期。
        现改为「缺失 或 老化超阈值」才重算；阈值 env: PL5_POLARIZATION_MAX_AGE_DAYS（默认 1 天，
        实测单次重算 41.2 秒，日循环内可接受）。
        """
        sugs: list[OptimizationSuggestion] = []
        state = None
        try:
            import json as _json
            import os as _os

            from src.core.analysis import d2_reeval_policy as _pol_policy
            from src.core.analysis.polarization_state import (
                _STATE_PATH,
                run_polarization_state,
            )

            # 【2026-09-09·C2】与 D2 同一缺陷：原判据只判文件存在、从不判新鲜度，
            # 09-02 08:24 落盘的 7709 期偏振读数被一路消费到 7716 期。改为
            # 「缺失 或 老化超阈值」才重算；阈值 env: PL5_POLARIZATION_MAX_AGE_DAYS（默认 1 天）。
            # 实测单次重算 41.2 秒，日循环内可接受。
            _pol_stale, _pol_age, _pol_max = _pol_policy.is_stale(
                _STATE_PATH,
                _pol_policy.ENV_POLARIZATION_MAX_AGE_DAYS,
                _pol_policy.DEFAULT_POLARIZATION_MAX_AGE_DAYS,
            )
            if _pol_stale:
                logger.info(
                    f"[自学习] 偏振状态重算触发: 老化={_pol_age} 天 > 阈值 {_pol_max} 天"
                    if _pol_age is not None else "[自学习] 偏振状态重算触发: state 缺失"
                )
                run_polarization_state()
            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _fh:
                    state = _json.load(_fh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 偏振状态读取/自举失败(非致命): {e}")
            return sugs
        if not state or not state.get("ok"):
            return sugs

        summ = state.get("summary", {}) or {}
        verdict = summ.get("restoring_force_verdict", "")
        vr = summ.get("vr_q10_mean")
        hurst = summ.get("hurst_mean")
        has_mem = bool(summ.get("polarization_has_memory", False))

        # 主标注：零假设参照下常态 = 无回复力（高置信如实报告，非伪增益）
        title = "偏振状态: 短期可观测 / 无记忆 / 无回复力（零假设参照常态）"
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

    def _generate_direction_arbiter_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-02·客户诉求】方向裁决建议 (第 11 类 direction_arbiter)。

        消费 direction_arbiter.run_direction_arbiter() 落盘的 models/direction_arbiter_state.json
        （Layer D · D2 方向判别器：revert/momentum/drift 三方向 walk-forward OOS + 置换 + FDR-BH）。
        本类与 polarization_state 同类——是"变化感知器"标注，非 param/model 调优，
        【不入】 generate_structured_suggestions 的 is_no_edge 降级循环，系统不被基线预设结论限制。

        诚实纪律:
          · 三方向任一 FDR 通过 -> 标注"检出可预判方向(N)"并提示交 D5 + 经验回放 Wilson 门；
          · 全部未达准入门(FDR 0/45) -> 高置信标注"无方向边缘·未达准入门即不提权"，不宣称边缘、不注入伪信号；
          · 关键证据 hot|fire≈0.10(=均匀) 证明 drift 检出的"热 digit"不持续 -> 无体制漂移可获利。
        安全约束: 只读 models/direction_arbiter_state.json；缺失时惰性调用 run_direction_arbiter()
        自举（纯只读+新文件写，不碰 latest.json/pkl），失败则空列表(非致命)。

        【2026-09-09·C2+C3 重算触发改造】原惰性自举条件是
        ``if not os.path.exists(_STATE_PATH): run_direction_arbiter()`` ——
        **只判文件存在、从不判新鲜度**。实测后果：2026-09-02 08:37:46 落盘的 7709 期裁决，
        在数据已到 7716 期时仍被消费，连续 7 天零重算。现改为三条触发路径：
          · bootstrap       —— state 缺失（保持原行为）；
          · stale           —— 裁决老化超过阈值（默认 1 天，实测单次重算仅 40.5 秒）；
                               阈值可用 env PL5_DIRECTION_ARBITER_MAX_AGE_DAYS 覆盖；
          · structural_break—— 结构断点监视器检出新断点（签名变化）时**强制**重算，不等老化。
        """
        sugs: list[OptimizationSuggestion] = []
        state = None
        _reeval_meta: dict = {}
        _recomputed_now = False
        _trigger = ""
        try:
            import json as _json
            import os as _os

            from src.core.analysis import d2_reeval_policy as _policy
            from src.core.analysis.direction_arbiter import (
                _STATE_PATH,
                run_direction_arbiter,
            )

            # 【C2+C3】决策与执行分离：判据集中在 d2_reeval_policy，本处只负责"跑不跑"。
            _decision = _policy.decide_recompute(_STATE_PATH)
            _trigger = str(_decision.get("trigger") or "")
            if _decision.get("need_recompute"):
                _recomputed_now = True
                logger.info(f"[自学习] D2 重算触发: {_decision.get('reason')}")
                run_direction_arbiter(trigger=_trigger)
            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _fh:
                    state = _json.load(_fh)
            # 【C4】累计重估元数据（跨时间多重比较的**暴露**，非校正）。
            # 旧版 state 没有 reevaluation 段 -> 空 dict -> 一律按 0/None 兜底，不得报错。
            if state:
                _reeval_meta = state.get("reevaluation") if isinstance(state.get("reevaluation"), dict) else {}
                _n_reev = _policy.safe_int(_reeval_meta.get("n_reevaluations"), 0)
                _n_pass_cum = _policy.safe_int(_reeval_meta.get("n_drift_fdr_pass_cumulative"), 0)
                _n_tests_now = _policy.safe_int(state.get("n_tests"), 45)
                _first_at = _reeval_meta.get("first_generated_at") or "未知"
                _last_at = _reeval_meta.get("last_reevaluated_at") or "未知"
                _reeval_txt = (
                    f"【跨时间重估历史·C4】本结论为第 {_n_reev} 次重估(首裁 {_first_at}, "
                    f"最近重估 {_last_at}, 本次触发={_trigger or '复用现有裁决'})，"
                    f"历次重估中 drift 方向 FDR 累计通过 {_n_pass_cum} 次；"
                    f"累计检验机会 ≈ {_n_tests_now}×{_n_reev} = {_n_tests_now * _n_reev} 次。"
                    f"D2 内部 FDR-BH+置换仅控制单次重算内的 FPR，不控制跨时间反复重测的累计 FPR——"
                    f"该计数仅如实暴露供判断，未用作任何阈值/alpha 校正参数。"
                )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
                f"+ 经验回放 Wilson 门 + A/B 待命裁决，当前仅标注，不动作。{_reeval_txt}"
            )
            conf = 0.70
        else:
            title = "方向裁决: revert/momentum/drift 三方向均未达准入门（无方向边缘·未达准入门即不提权）"
            desc = (
                f"D2 在 {n_tests} 项检验 FDR 通过 {n_pass} 项：三方向 OOS Top-8 命中全在 0.79~0.81(紧贴 0.80 基线)，"
                f"最小原始 p 经 BH 校正后仍不显著。关键证据 drift 分支 hot|fire≈0.10(=均匀) 证明检出的"
                f"『热 digit』不持续 -> 无体制漂移可获利。结论: 短期偏振方向无任何可预判边缘，"
                f"作为变化感知器如实标注，不宣称边缘、不注入伪信号（未达准入门即不提权；"
                f"非判定该方向为噪声）。{_reeval_txt}"
            )
            conf = 0.90
        sugs.append(
            OptimizationSuggestion(
                category="direction_arbiter",
                priority=SuggestionPriority.REGULAR,
                title=title,
                description=desc,
                confidence_level=conf,
                reasoning=(
                    f"D2 verdict={verdict}, FDR通过={n_pass}/{n_tests}, drift通过={drift_pass}, "
                    f"第 {_n_reev} 次重估(触发={_trigger or '复用现有裁决'}), drift累计通过={_n_pass_cum} 次"
                ),
                source_metrics={
                    "any_edge": any_edge,
                    "n_fdr_pass": n_pass,
                    "n_tests": n_tests,
                    "drift_direction_passed": drift_pass,
                    "n_reevaluations": _n_reev,
                    "n_drift_fdr_pass_cumulative": _n_pass_cum,
                    "last_trigger": _trigger,
                    "recomputed_this_round": _recomputed_now,
                },
            )
        )
        return sugs

    def _generate_local_state_kinetics_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-10·客户范式修订】局部状态条件动能读数建议 (第 13 类 local_state_kinetics)。

        ⛔ 与第 1~12 类的根本差别：本类**不做任何显著性裁决、不产出 NO_EDGE、
        不把出现的信号判定为噪声/伪信号**，也不做回溯性验证来否决信号。
        它只把「当前局部模式」在历史**同状态签名**类比集上的**条件分布与波动范围**
        如实标注出来，回答：**当下这个模式的动能是否还具备延续条件**。

        客户原话要点（2026-09-10）：
          · 信号只对**当前**开奖数据的变化趋势有效；
          · 不得用回溯性验证否决信号；
          · 若要回溯对照，只能针对「某模式的极值变化逻辑」检测它的**波动范围**。

        安全约束:
          · 只读：调 `local_state_kinetics.compute_lsk()`（纯历史读，仅写 logs/）；
          · 不碰 latest.json / *.pkl / 任何生产状态文件，不接生产主链；
          · **永不 auto_apply**（本类无动作可施，纯读数标注），仅入台账供报告/人工查阅；
          · 失败返回空列表（非致命）。
        """
        sugs: list[OptimizationSuggestion] = []
        try:
            from src.core.analysis.local_state_kinetics import compute_lsk

            res = compute_lsk()
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] LSK 读数生成失败(非致命): {e}")
            return sugs
        if not isinstance(res, dict) or res.get("status") != "OK":
            return sugs

        pw = "W%d" % int(res["config"]["primary_window"])
        for r in res.get("results", []):
            for s in r.get("signatures", []):
                n = int(s.get("analogue_n", 0) or 0)
                if n <= 0:
                    continue
                kin = ((s.get("kinetics") or {}).get(pw)) or {}
                dist = kin.get("cond_dist") or {}
                fd = s.get("forward_dist") or {}
                cont = s.get("continuation") or {}

                pos, feat = r.get("position"), r.get("feature")
                state, run = s.get("state"), s.get("current_run")
                kin_now = kin.get("kinetic_now")
                pct = kin.get("percentile_now")
                band = kin.get("band")
                sat = cont.get("satisfied")
                sat_txt = (
                    "满足(动能仍在同类状态高位)"
                    if sat is True
                    else ("不满足(动能已回落至同类状态中低位)" if sat is False else "样本不足, 仅描述")
                )
                pct_txt = ("%.0f%%" % (pct * 100)) if isinstance(pct, (int, float)) else "NA"

                desc = (
                    f"状态签名 {pos}/{feat} 状态={state} 连长={run}(类比 n={n})。"
                    f"动能({pw})当前={kin_now}, 在同类状态条件分布中处 {pct_txt} 分位 [{band}]。"
                    f"条件分布 P10={dist.get('p10')} P50={dist.get('p50')} P90={dist.get('p90')}"
                    f"(min={dist.get('min')} max={dist.get('max')}, 带宽={dist.get('band_width')})。"
                    f"后续 {s.get('forward_k')} 期波动范围 P10={fd.get('p10')} P50={fd.get('p50')} "
                    f"P90={fd.get('p90')}(std={fd.get('std')})。"
                    f"延续条件(动能≥P75={cont.get('threshold')}): {sat_txt}。"
                    f"【本条为描述性读数: 非真伪判定、不含否决型裁定、不作否决依据】"
                )
                sugs.append(
                    OptimizationSuggestion(
                        category="local_state_kinetics",
                        priority=SuggestionPriority.REGULAR,
                        title=(
                            f"LSK 读数: {pos}/{feat} 状态={state} 连长={run} → "
                            f"动能分位 {pct_txt} [{band}], 延续条件{sat_txt}"
                        ),
                        description=desc,
                        confidence_level=0.50,
                        reasoning=(
                            f"条件类比(同签名 n={n}): kin={kin_now} pct={pct_txt} band={band}; "
                            f"延续={sat}; 波动带宽={dist.get('band_width')}; "
                            f"fwd_k={s.get('forward_k')} std={fd.get('std')}"
                        ),
                        source_metrics={
                            "position": pos,
                            "feature": feat,
                            "state": state,
                            "min_run": s.get("min_run"),
                            "current_run": run,
                            "analogue_n": n,
                            "kinetic_window": pw,
                            "kinetic_now": kin_now,
                            "percentile_now": pct,
                            "band": band,
                            "cond_dist": dist,
                            "forward_k": s.get("forward_k"),
                            "forward_dist": fd,
                            "continuation_satisfied": sat,
                            "verdict_style": "descriptive",
                        },
                    )
                )
        return sugs

    def _generate_regime_exploiter_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-02·客户诉求】体制切换利用建议 (第 12 类 regime_exploiter)。

        消费 regime_exploiter.run_regime_exploiter() 落盘的 models/regime_exploiter_state.json
        （Layer D · D5 体制切换利用，门控休眠）。本类与 changepoint_insight 同类——仅建议不动作。

        门控纪律:
          · 仅当 D2 drift 方向 FDR 通过(regime_exploiter.active=True)才产出"候选 Top-8 覆盖"建议，
            且该建议须经经验回放 Wilson 门 + A/B 待命才落地，本类不写任何生产权重/top_k；
          · 当前 D2 drift 未通过 -> 模块休眠、candidates=[] -> 本方法**返回空列表**(不制造噪声)。
        安全约束: 只读 models/regime_exploiter_state.json；缺失时惰性调用 run_regime_exploiter()
        自举（纯只读+新文件写，不碰 latest.json/pkl），失败则空列表(非致命)。

        【2026-09-09·C1-b】原文同为"存在即不重算"。此处除老化阈值外再加一条**上游联动**：
        D5 是 D2 裁决的纯函数，D2 一旦重算，D5 即便未老化也必须同步刷新，否则每日报告的
        reason 仍是旧值（C1 动态文案就白改了）。休眠态刷新开销极小（只读 D2 state，不跑置换）。
        阈值 env: PL5_REGIME_EXPLOITER_MAX_AGE_DAYS（默认 1 天）。
        """
        sugs: list[OptimizationSuggestion] = []
        state = None
        try:
            import json as _json
            import os as _os

            from src.core.analysis import d2_reeval_policy as _reg_policy
            from src.core.analysis.direction_arbiter import (
                _STATE_PATH as _ARB_STATE_PATH,
            )
            from src.core.analysis.regime_exploiter import (
                _STATE_PATH,
                run_regime_exploiter,
            )

            # 【2026-09-09·C1-b】原文同 D2 的"存在即不重算"缺陷。此处额外加一条：
            # D5 是 D2 裁决的**纯函数**，D2 一旦重算，即便 D5 自身未老化也必须跟着刷新，
            # 否则每日报告里看到的仍是 09-02 的旧 reason —— C1 的动态文案就白改了。
            # D5 休眠态开销极小（只读 D2 state，不跑置换），刷新成本可忽略。
            # 阈值 env: PL5_REGIME_EXPLOITER_MAX_AGE_DAYS（默认 1 天）。
            _reg_stale, _reg_age, _reg_max = _reg_policy.is_stale(
                _STATE_PATH,
                _reg_policy.ENV_REGIME_EXPLOITER_MAX_AGE_DAYS,
                _reg_policy.DEFAULT_REGIME_EXPLOITER_MAX_AGE_DAYS,
            )
            if not _reg_stale and _reg_policy.upstream_newer(_STATE_PATH, _ARB_STATE_PATH):
                _reg_stale = True
                logger.info("[自学习] 体制利用重算触发: 上游 D2 裁决已更新 -> D5 同步刷新")
            if _reg_stale:
                run_regime_exploiter()
            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _fh:
                    state = _json.load(_fh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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

    def generate_knowledge_brief(self) -> dict[str, Any]:
        """【2026-09-01·客户诉求】智能体知识简报 — "我都知道什么、我得出什么结论"。

        汇聚 9 个知识源为一份跨周期积累的统一简报(只读聚合 + 原子落盘):
          1. 绩效现状   : learning_history 的 Top-8 序列 + 近期评估 + 趋势/告警
          2. 建议库     : 结构化建议历史统计(产出/采纳/未达准入门) + 当前未决建议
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
        brief: dict[str, Any] = {
            "schema_version": "1.0",
            "generated_at": now_utc8().isoformat(timespec="seconds"),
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
                # 【C-20 修复 2026-09-07】MK 检验返回键为 "trend"（非 "direction"），
                # 旧取值恒为 None，导致知识简报趋势方向永久丢失。
                "trend": {
                    "direction": mk.get("trend"),
                    "p_value": mk.get("p_value"),
                    "tau": mk.get("tau"),
                    "significance": mk.get("significance"),
                },
                "alert_level": (alert or {}).get("level"),
                "alert_message": (alert or {}).get("message"),
            }
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 绩效聚合失败(降级): {e}")

        # 2) 建议库
        try:
            stats = self.get_suggestion_statistics()
            brief["suggestions"] = {"statistics": stats}
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 建议库聚合失败(降级): {e}")

        # 3) 参数基线偏离
        try:
            baseline = self._load_param_baseline()
            if baseline:
                brief["param_baseline"] = {
                    k: v for k, v in baseline.items() if k != "updated_at"
                }
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 参数基线聚合失败(降级): {e}")

        # 4) 经验回放 merit
        try:
            _mr = Path(__file__).resolve().parent.parent.parent / "logs" / "experience_replay" / "merit_ledger.json"
            if _mr.exists():
                brief["experience_replay"] = json.loads(_mr.read_text(encoding="utf-8"))
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 经验回放聚合失败(降级): {e}")

        # 5) 变化点台账
        try:
            from src.core.analysis.changepoint_ledger import get_changepoint_insight

            brief["changepoint"] = get_changepoint_insight()
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 变化点聚合失败(降级): {e}")

        # 6) 元选择器最新裁定
        try:
            _ml = Path(__file__).resolve().parent.parent.parent / "logs" / "meta_selection_ledger.jsonl"
            if _ml.exists():
                _lines = [ln for ln in _ml.read_text(encoding="utf-8").splitlines() if ln.strip()]
                if _lines:
                    brief["meta_selection"] = json.loads(_lines[-1])
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 元选择器聚合失败(降级): {e}")

        # 7) 偏振状态 (Layer D 只读读数)
        try:
            import json as _json
            import os as _os

            from src.core.analysis.polarization_state import _STATE_PATH

            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _pfh:
                    brief["polarization"] = _json.load(_pfh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 偏振状态聚合失败(降级): {e}")

        # 8) 方向裁决 (Layer D · D2)
        try:
            import json as _json
            import os as _os

            from src.core.analysis.direction_arbiter import _STATE_PATH as _ARB_PATH

            if _os.path.exists(_ARB_PATH):
                with open(_ARB_PATH, "r", encoding="utf-8") as _afh:
                    brief["direction"] = _json.load(_afh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 方向裁决聚合失败(降级): {e}")

        # 9) 体制利用 (Layer D · D5)
        try:
            import json as _json
            import os as _os

            from src.core.analysis.regime_exploiter import _STATE_PATH as _REG_PATH

            if _os.path.exists(_REG_PATH):
                with open(_REG_PATH, "r", encoding="utf-8") as _rfh:
                    brief["regime"] = _json.load(_rfh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 体制利用聚合失败(降级): {e}")

        # 结论提炼（人可读的"我认为"）
        try:
            _c = brief["conclusions"]
            _p = brief.get("performance") or {}
            _rw = (_p.get("recent_window") or {})
            if _rw.get("count"):
                _acc = _rw.get("accuracy")
                # 【O-104 2026-10-23】命中率必须带「有效样本量 + 95%CI + z + 判定」，
                # 否则 0.768 与 0.80 的 3.2pp 差会被误读为真实退化（实际 |z|<1.2，纯噪声）。
                _z = _rw.get("z")
                _ne = _rw.get("n_eff")
                _lo, _hi = _rw.get("ci_low"), _rw.get("ci_high")
                _vd = _rw.get("verdict") or "UNKNOWN"
                _tp = _rw.get("trend_p")
                _tr = _rw.get("trend") or "unknown"
                if _rw.get("trend_significant") is False and _tr in ("improving", "declining"):
                    _tr = (f"{_tr}(未显著 p={_tp:.3f})" if isinstance(_tp, float) and _tp == _tp
                           else f"{_tr}(未显著)")
                _nums = all(isinstance(x, float) and x == x for x in (_z, _lo, _hi))
                if _nums:
                    _seg = (f"近 {_rw.get('count')} 期 Top-8 命中率均值 {_acc:.4f}"
                            f"（基线 0.80，有效 n={_ne}，95%CI {_lo:.3f}~{_hi:.3f}"
                            f"，z={_z:+.2f} ⇒ {_vd}）")
                else:
                    _seg = f"近 {_rw.get('count')} 期 Top-8 命中率均值 {_acc:.4f}（基线 0.80）"
                _mn, _mx = _rw.get("min"), _rw.get("max")
                _rng = (f"窗口极差 {_mn:.4f}~{_mx:.4f}"
                        if isinstance(_mn, (int, float)) and isinstance(_mx, (int, float))
                        else "窗口极差 n/a")
                _c.append(f"{_seg}；趋势 {_tr}（{_rng}）")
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 结论提炼失败(降级): {e}")

        try:
            from src.core.utils.atomic_io import atomic_write_json

            atomic_write_json(
                str(Path(__file__).resolve().parent.parent.parent / "logs" / "agent_knowledge_brief.json"),
                brief,
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 落盘失败(非阻断): {e}")
        return brief

    def _generate_fusion_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-08-24·客户诉求】多窗口最优融合的『融合方式决策』建议（第 6 类）。

        客户诉求：各窗口最优模型各给出当期推理结果，最后综合——且"两套都做"
        （vote_topk 投票版 + prob_avg 概率平均版），"最终用哪套"由智能自学习决策。

        本方法产出 fusion_action 建议，经 auto_apply -> apply_suggestion ->
        logs/fusion_policy.json 落地，由 window_winners_fusion 在下一周期读取消费。

        决策逻辑（诚实、i.i.d. 守纪律、持续跟踪而非卡死天数）：
          - 无真实样本外 A/B 跟踪数据前，默认建议 blend(0.5/0.5)：两套都参与、不裸奔放大任何一套。
          - 零假设参照下两套预期等价（FDR 全 0、Top-8 基线 0.80），blend 是最稳健的默认；
          - phase2_ab_gate 改为持续跟踪评估(不再卡死 30 天): 每期都记录两变体命中并输出 verdict,
            一旦 treatment 相对 control 达成 lift≥0.5pp + 置换 p<0.05 + 近期趋势稳定,
            自学习即升级为"选优"(choice=更优那套)或 per_position 建议; 无需等待固定天数。
          - 当前阶段（影子期）：仅产出初始化 blend 建议 + 证据，不伪称某套更优。
        """
        sugs: list[OptimizationSuggestion] = []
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
            # 影子期一律 blend（诚实：两套在 零假设参照下等价）。不再卡死固定天数。
            choice = "blend"
            vote_weight, prob_weight = 0.5, 0.5

            sugs.append(
                OptimizationSuggestion(
                    category="fusion_action",
                    priority=SuggestionPriority.REGULAR,
                    title="多窗口融合决策: 默认 blend(0.5/0.5)",
                    description=(
                        f"各窗口最优模型当期推理已产出 vote_topk(投票版) 与 prob_avg(概率平均版) 两套综合。"
                        f"{'当前未显出可预判边缘（零假设参照）' if is_no_edge else '尚未累积真实样本外 A/B 数据'}，"
                        f"两套预期等价（Top-8 基线 0.80），故默认 blend 两套等权参与，不裸奔放大任何一套。"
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] fusion 建议生成失败: {e}")
        return sugs

    def _generate_feature_suggestions(self) -> list[OptimizationSuggestion]:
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
          - add_features 候选必须已过 SignificanceGate 三门，否则未达准入门，不提权、不动作。
          - auto_apply 关闭时建议不落地（维持现状固定特征策略）。
          - 不 artificially 宣称预测增益；诚实标记为"自动学习发现的候选/无效甄别"。
        """
        sugs: list[OptimizationSuggestion] = []
        from src.core.features.experiments_state import (
            is_auto_feature_discovery_active,
            is_invalid_feature_active,
        )

        # ---- drop_features: 无效特征甄别 ----
        if is_invalid_feature_active():
            try:
                from src.core.features.auto_feature_learner import (
                    get_invalid_features,
                    load_invalid_mask,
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
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[feature_sug] 无效特征建议生成失败(非阻断): {e}")

        # ---- add_features: 自动发现过门候选 ----
        if is_auto_feature_discovery_active():
            try:
                from src.core.features.auto_feature_learner import (
                    get_passed_discoveries,
                )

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
                    # 诚实报告: 基线持平态下无过门候选(验证无伪信号逃逸)
                    logger.info(
                        "[feature_sug] auto_feature_discovery 开启, 但当前无过三门候选 "
                        "(基线持平态预期: 0 个有效新特征)"
                    )
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[feature_sug] 新特征建议生成失败(非阻断): {e}")

        return sugs

    def generate_optimization_suggestions(self) -> list[str]:
        """生成结构化建议并渲染为文本行列表（邮件报告入口）。"""

        structured = self.generate_structured_suggestions()
        return [s.to_display_text() for s in structured]

    def _log_observation(self, record: dict[str, Any]) -> None:
        """【P-4】观察类建议追加写 logs/self_learning_observations.jsonl（只增不改）。

        格式: {ts, period, category, payload}；绝不写入 suggestion_history（即绝不
        进入 pending apply 队列）。任何失败仅 debug —— 观察台账绝不影响主链。
        """
        try:
            sm = record.get("source_metrics") or {}
            period = (
                sm.get("period")
                or str(record.get("timestamp", ""))[:10]
                or "unknown"
            )
            entry = {
                "ts": now_utc8().isoformat(),
                "period": period,
                "category": record.get("category", ""),
                "payload": record,
            }
            _OBSERVATION_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(_OBSERVATION_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[SelfLearning P-4] 观察台账写入失败(忽略): {exc}")

    # === 【2026-09-27·接线队列】观察台账消费器（只读 + fail-open）==================
    # 修复此前"只写日志无人读=死代码"：把 B 路径(process_integrity) 与 C-0+(deviation_trajectory)
    # 的近期观察摘要并入日报告，使感知输出也被消费（可见 + 可追溯），同时零生产写入、零主链影响。
    def _recent_observation_summary_block(self, tail: int = 6) -> list[str]:
        """读取近期观察台账，输出 B / C-0+ 摘要文本行（只读，绝不写，异常降级为空）。

        仅展示最近 tail 条中 category 为 process_integrity / deviation_trajectory 的项，
        把"感知层看见了什么"并入报告，证明感知增强不再死代码。
        """
        lines: list[str] = []
        try:
            if not _OBSERVATION_LOG_PATH.exists():
                return lines
            # 仅读末尾 tail 行，避免全量解析（日志可能很大）
            with open(_OBSERVATION_LOG_PATH, "r", encoding="utf-8") as fh:
                _all = fh.read().splitlines()
            _recent = _all[-tail:] if len(_all) >= tail else _all
            seen = set()
            for raw in reversed(_recent):
                try:
                    rec = json.loads(raw)
                except Exception as e:
                    # [B-02 静默except加固] 控制流零变更：仍跳过该行继续，仅补留痕。
                    # observations.jsonl 为追加写台账，损坏行应可见（否则脏数据永远沉默）。
                    logger.warning(
                        "[self_learning:L3527 _recent_observation_summary_block] observations 行解析失败(跳过该行): %r", e
                    )
                    continue
                cat = rec.get("category", "")
                if cat not in ("process_integrity", "deviation_trajectory"):
                    continue
                pl = rec.get("payload", {})
                # 同 category 只展示最近一条，避免重复刷屏
                if cat in seen:
                    continue
                seen.add(cat)
                if cat == "process_integrity":
                    _status = pl.get("process_status", "?")
                    _psi_flag = pl.get("psi_any_flag", None)
                    _pol = pl.get("polarized_positions", []) or []
                    lines.append(
                        f"[感知·过程完整性] status={_status} psi_any_flag={_psi_flag} "
                        f"偏振位置数={len(_pol)}"
                    )
                elif cat == "deviation_trajectory":
                    _nc = pl.get("n_candidates", 0)
                    _ct = pl.get("correction_timing_shadow", []) or []
                    _top = sorted(
                        _ct, key=lambda x: x.get("approx_persistence_draws", 0), reverse=True
                    )[:3]
                    _top_s = "; ".join(
                        f"{c.get('position')}位d{c.get('digit')}{c.get('direction')}"
                        f"≈{c.get('approx_persistence_draws')}期"
                        for c in _top
                    )
                    lines.append(
                        f"[感知·偏差轨迹] 候选数={_nc} 影子校正时机Top3: {_top_s or '无'}"
                    )
        except Exception as _oexc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[自学习] 观察摘要读取失败(忽略): {_oexc}")
        return lines

    # === 【2026-09-27·客户诉求】过程完整性感知：把监控层接成自学习的"眼睛" ===
    # 新铁律（用户指令，覆盖旧 i.i.d. 硬闸门口径）：
    #   i.i.d. = 长期均衡基线校正基准（不是"噪声→拒绝"的硬约束闸门）；
    #   增强目标 = 短期偏振出现后的"定位"（哪个位置/数字/尺度偏离基线）与"时机"
    #   （偏离出现在哪个窗长、是否持续），供策略校正决策参考。
    # 全程只读 + fail-open：监控异常/数据缺失一律降级为观察标注，绝不阻断主链，
    # 也绝不改变预测/重训/融合数值行为（B 路径：零模型行为变更）。
    def _perceive_process_integrity(self) -> None:
        """过程完整性感知：定位短期偏振 + 给出校正时机观察，写 self_learning_observations.jsonl。

        只读消费既有监控层（run_process_monitor / psi_full / uniformity_scan），产出描述性
        观察记录（category=process_integrity）。不返回建议、不进 apply 队列、不改任何数值。
        """
        try:
            import sys
            from pathlib import Path as _Path
            _root = _Path(__file__).parent.parent.parent
            if str(_root) not in sys.path:
                sys.path.insert(0, str(_root))
            import numpy as np

            from src.core.monitoring.process_monitor import (
                POSITION_KEYS as _MON_POS,
            )
            from src.core.monitoring.process_monitor import (
                load_history,
                run_process_monitor,
            )
            from src.core.monitoring.psi import psi_full
            from src.core.self_learn_health.metrics import uniformity_scan
        except Exception as _imp_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[自学习感知] 监控层导入失败(fail-open): %s", _imp_err)
            return

        try:
            hist_path = _root / "data" / "raw" / "pl5_history.txt"
            if not hist_path.exists():
                return
            records = load_history(str(hist_path))
            n = len(records)
            if n < 2000:  # 样本不足不做偏振定位（观察降级）
                logger.debug("[自学习感知] 样本不足(%d)，跳过过程完整性感知", n)
                return
            digits_matrix = np.asarray([list(r["digits"]) for r in records], dtype=int)
            latest_period = int(records[-1]["period"])

            # 1) 过程监控总览（数据审计 + SPC + KL + 多尺度扫描）
            mon = run_process_monitor(records, n_mc_spc=150, n_mc_kl=150, n_mc_scan=300)
            # 2) 逐位置 PSI（基线 vs 近期窗）—— 定位"哪个位置"偏离长期均衡
            psi_res = psi_full(digits_matrix)
            # 3) 逐位置多尺度均匀性扫描 —— 定位"哪个尺度/窗长"出现偏振
            scan = {}
            for j, key in enumerate(_MON_POS):
                scan[key] = uniformity_scan(
                    list(digits_matrix[:, j]), scales=(50, 100, 200, 500, 1000)
                )

            # 4) 短期偏振定位汇总：哪些位置在哪些尺度上偏离基线
            polarized = [
                {"position": it["position"], "psi": it["psi"], "verdict": it["verdict"]}
                for it in psi_res["items"]
                if it["verdict"] != "ok"
            ]
            scan_flags = {}
            for key, sres in scan.items():
                if sres.get("drift_any"):
                    flagged = [
                        w for w, v in sres.get("scales", {}).items()
                        if isinstance(v, dict) and v.get("drift") is True
                    ]
                    scan_flags[key] = {"drift_any": True, "scales_flagged": flagged}

            payload = {
                "n_records": n,
                "latest_period": latest_period,
                "process_status": mon.get("process_status"),
                "psi_any_flag": psi_res.get("any_flag"),
                "psi_items": psi_res["items"],
                "scan_flags": scan_flags,
                "polarized_positions": polarized,
                "baseline_note": (
                    "i.i.d. 长期均衡为基线校正基准；psi>=0.1 标记短期偏振定位点，"
                    ">=0.25 优先查数据管道完整性。定位与时机供策略校正参考，非噪声拒绝。"
                ),
            }
            self._log_observation({
                "category": "process_integrity",
                "timestamp": now_utc8().isoformat(),
                "source_metrics": {"period": latest_period},
                "payload": payload,
            })
        except Exception as _err:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[自学习感知] 过程完整性感知异常(fail-open): %s", _err)

    def _scan_deviation(self, dm, latest_period, scales=(50, 100, 200),
                       sig_thresh=1.5, lookback=300, min_periods=2) -> list[dict]:
        """只读计算细尺度滚动频率偏差的『同向持续』检测（C-0+/C-1 共用核心，纯计算无 I/O）。

        对每(位置,数字,尺度)算长度 W 的滚动窗频率偏差序列 devs，求尾部『同号且 >= 阈值』
        的连续段长度 run_len。
        ⚠️ 可解释性铁律（2026-09-27 复检 F1）：devs[k] 与 devs[k+1] 重叠 W-1 个元素 -> 强自相关，
        run_len 计的是"连续重叠窗位移数"（每个位移 = 1 期），并非独立的"期数"。触发 run_len=m
        须偏差已持续约 m + (W-1) 期（窗宽 W 致有效持续远大于 run_len）。真正"有效持续期数"≈
        run_len + (W-1)，由 approx_persistence_draws 字段诚实给出（不写"持续 N 期"误导）。
        run_len >= min_periods 才记为检测。i.i.d. 仅作噪声带标定（非拒绝闸门）。返回 detections 列表。
        """
        try:
            import numpy as np
        except Exception as _imp_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[偏差核心] numpy 导入失败(fail-open): %s", _imp_err)
            return []
        pos_keys = ("wan", "qian", "bai", "shi", "ge")
        detections: list[dict] = []
        for pi, pk in enumerate(pos_keys):
            col = dm[-lookback:, pi]
            m = len(col)
            std_by_scale = {W: (0.1 * 0.9 / W) ** 0.5 for W in scales if W <= m}
            if not std_by_scale:
                continue
            for d in range(10):
                ind = (col == d).astype(np.float64)
                cum = np.concatenate(([0.0], np.cumsum(ind)))
                for W, std_iid in std_by_scale.items():
                    thr = sig_thresh * std_iid
                    win_sum = cum[W:] - cum[:-W]      # 长度 m-W+1
                    devs = (win_sum / W) - 0.10
                    if len(devs) == 0:
                        continue
                    last = devs[-1]
                    # 尾部同向且 >= 阈值的连续期数（偏差持续期数）
                    run_len = 0
                    if abs(last) >= thr:
                        run_len = 1
                        for k in range(len(devs) - 2, -1, -1):
                            if ((devs[k] > 0) == (last > 0)) and abs(devs[k]) >= thr:
                                run_len += 1
                            else:
                                break
                    if run_len < min_periods:
                        continue
                    direction = "pos" if last > 0 else "neg"
                    recent = float(last)
                    detections.append({
                        "position": pk, "digit": d, "scale": W,
                        "direction": direction,
                        "run_len": run_len,
                        "approx_persistence_draws": int(run_len + (W - 1)),
                        "recent_deviation": round(recent, 4),
                        "noise_band_std": round(std_iid, 4),
                        "sigma": round(recent / std_iid, 2),
                    })
        return detections

    def _track_deviation_trajectory(self) -> None:
        """跨周期小偏差轨迹追踪 + 影子校正时机信号（C-0+，只读 + 影子，零模型行为变更）。

        用户 2026-09-27 原理：单窗 0.0几 偏差多为 i.i.d. 噪声；仅当『同向 + 跨多窗持续』
        才可能是偏振早期形态。run_len（连续重叠窗位移）>= min_periods(默认 2) 即标早期偏振候选，
        并产出影子校正时机信号（applied=False，仅供人工/后续策略消费，绝不进入 apply 队列）。
        ⚠️ run_len 是『重叠窗位移』非独立『期数』，有效持续≈run_len+W-1 期，由 approx_persistence_draws 诚实给出。
        i.i.d. 仅作噪声带标定（基线校正），非拒绝闸门。全程只读 + fail-open。
        """
        try:
            import json as _json
            import sys
            from pathlib import Path as _Path
            _root = _Path(__file__).parent.parent.parent
            if str(_root) not in sys.path:
                sys.path.insert(0, str(_root))
            import numpy as np

            from src.core.monitoring.process_monitor import load_history
        except Exception as _imp_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[偏差轨迹] 导入失败(fail-open): %s", _imp_err)
            return

        # 软 kill-switch：配置显式 false 时跳过（默认开启，闸门已解除）
        # 【2026-09-27·F3 修复】候选触发持续期数 min_periods 与 C-1 共用同一配置键
        # correction_advisory_min_periods（不再硬编码 2），保证"2+ 期就要校正"语义统一。
        _dt_min_periods = 2
        try:
            _cfg_path = _root / "config" / "scheduler_config_v8.json"
            _cfg = _json.loads(_cfg_path.read_text(encoding="utf-8"))
            if _health_cfg_get(_cfg, "deviation_trajectory_enabled", True) is False:
                return
            _dt_min_periods = int(_health_cfg_get(_cfg, "correction_advisory_min_periods", 2))
        except Exception as e:
            # [B-02 静默except加固] 控制流零变更：仍 fail-open（默认开启 + min_periods=2），仅补留痕。
            # 配置不可读却按「开启」继续，属运维必须可见的降级决策。低频（每周期一次）。
            logger.warning(
                "[self_learning:L3750 _track_deviation_trajectory] deviation_trajectory 配置读取失败(fail-open 默认开启): %r", e
            )
            pass  # fail-open：读不到配置默认开启 + min_periods=2

        try:
            hist_path = _root / "data" / "raw" / "pl5_history.txt"
            if not hist_path.exists():
                return
            records = load_history(str(hist_path))
            n = len(records)
            if n < 2000:  # 样本不足降级
                return
            dm = np.asarray([list(r["digits"]) for r in records], dtype=int)
            latest_period = int(records[-1]["period"])

            SCALES = (50, 100, 200)
            SIG_THRESH = 1.5      # 噪声带倍数（相对 i.i.d. 期望 std）
            MIN_PERIODS = _dt_min_periods  # 【F3】与 C-1 共用配置键 correction_advisory_min_periods
            LOOKBACK = 300        # 滚动序列历史长度

            detections = self._scan_deviation(
                dm, latest_period, scales=SCALES, sig_thresh=SIG_THRESH,
                lookback=LOOKBACK, min_periods=MIN_PERIODS,
            )
            candidates = detections  # 每条已含 approx_persistence_draws（= run_len + scale - 1，真实有效持续期数）
            correction_timing = [
                {
                    "position": c["position"], "digit": c["digit"],
                    "direction": c["direction"], "scale": c["scale"],
                    "run_len": c["run_len"],
                    "approx_persistence_draws": c["approx_persistence_draws"],
                    "recent_deviation": c["recent_deviation"],
                    "recommendation": "monitor_closely_and_consider_strategy_correction_next_cycle",
                    "applied": False,
                }
                for c in candidates
            ]
            payload = {
                "n_records": n,
                "latest_period": latest_period,
                "scales": list(SCALES),
                "min_periods": MIN_PERIODS,
                "sigma_threshold": SIG_THRESH,
                "n_candidates": len(candidates),
                "candidates": candidates,
                "correction_timing_shadow": correction_timing,
                "baseline_note": (
                    "i.i.d. 长期均衡为噪声带标定基准（非拒绝闸门）：单窗 0.0几 多为噪声；"
                    "run_len 计的是『连续重叠窗位移』（每位移=1 期，窗宽 W 致有效持续≈run_len+W-1 期），"
                    "非独立『期数』—— approx_persistence_draws 字段已诚实给出有效持续期数。"
                    "correction_timing_shadow 为影子信号，applied=False，仅供人工/后续策略消费，不自动改权重。"
                ),
            }
            self._log_observation({
                "category": "deviation_trajectory",
                "timestamp": now_utc8().isoformat(),
                "source_metrics": {"period": latest_period},
                "payload": payload,
            })
        except Exception as _err:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[偏差轨迹] 异常(fail-open): %s", _err)

    def _emit_correction_advisory(self) -> list[OptimizationSuggestion]:
        """C-1：把 C-0+ 候选升级为『建议校正』影子 advisory，并接入 suggestion_history 队列。

        升级规则：同一 (位置,数字,方向) 在 >= min_scales(默认2) 个尺度被确认、且持续（重叠窗位移）
        >= min_periods(默认2) → 产出 correction_advisory。
        【2026-09-27·接线队列】返回 OptimizationSuggestion 列表，由 generate_structured_suggestions 收集后
        经 _persist_suggestions 进入 suggestion_history（被日报告 + 人工评审消费），修复此前"只写日志无人读=死代码"。
        铁律（影子）：applied=False；auto_apply_suggestions / apply_suggestion 对其跳过/拒绝直接落地，绝不自动改权重。
        """
        try:
            import json as _json
            import sys
            from collections import defaultdict
            from pathlib import Path as _Path
            _root = _Path(__file__).parent.parent.parent
            if str(_root) not in sys.path:
                sys.path.insert(0, str(_root))
            import numpy as np

            from src.core.monitoring.process_monitor import load_history
        except Exception as _imp_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[校正建议] 导入失败(fail-open): %s", _imp_err)
            return []

        # 软 kill-switch
        try:
            _cfg_path = _root / "config" / "scheduler_config_v8.json"
            _cfg = _json.loads(_cfg_path.read_text(encoding="utf-8"))
            if not _health_cfg_get(_cfg, "deviation_trajectory_enabled", True) or not _health_cfg_get(
                    _cfg, "correction_advisory_enabled", True):
                return []
            min_scales = int(_health_cfg_get(_cfg, "correction_advisory_min_scales", 2))
            min_periods = int(_health_cfg_get(_cfg, "correction_advisory_min_periods", 2))
        except Exception as e:
            # [B-02 静默except加固] 控制流零变更：仍 fail-open 用 (2, 2) 默认值，仅补留痕。
            logger.warning(
                "[self_learning:L3848 _emit_correction_advisory] correction_advisory 配置读取失败(fail-open 用默认 2/2): %r", e
            )
            min_scales, min_periods = 2, 2  # fail-open：读不到配置用默认

        try:
            hist_path = _root / "data" / "raw" / "pl5_history.txt"
            if not hist_path.exists():
                return []
            records = load_history(str(hist_path))
            n = len(records)
            if n < 2000:
                return []
            dm = np.asarray([list(r["digits"]) for r in records], dtype=int)
            latest_period = int(records[-1]["period"])

            SCALES = (50, 100, 200)
            SIG_THRESH = 1.5
            LOOKBACK = 300
            detections = self._scan_deviation(
                dm, latest_period, scales=SCALES, sig_thresh=SIG_THRESH,
                lookback=LOOKBACK, min_periods=min_periods,
            )

            groups = defaultdict(list)
            for det in detections:
                groups[(det["position"], det["digit"], det["direction"])].append(det)

            advisories: list[dict] = []
            adv_sugs: list[OptimizationSuggestion] = []  # 【2026-09-27·接线队列】入 suggestion_history 被消费
            for (pk, d, direction), dets in groups.items():
                confirming_scales = sorted({x["scale"] for x in dets})
                if len(confirming_scales) < min_scales:
                    continue
                max_run = max(x["run_len"] for x in dets)
                if max_run < min_periods:
                    continue
                best = max(dets, key=lambda x: x["sigma"])
                approx = best["approx_persistence_draws"]
                rec_action = f"evaluate_strategy_correction_for_{pk}_toward_{direction}_digit{d}"
                rationale = (
                    f"跨 {len(confirming_scales)} 尺度确认同向持续（重叠窗位移）{max_run} 期"
                    f"(>={min_periods})，有效持续≈{approx} 期；建议评估策略校正（影子，不自动改权重）"
                )
                advisories.append({
                    "position": pk, "digit": d, "direction": direction,
                    "confirmed_scales": confirming_scales,
                    "sustained_periods": max_run,
                    "approx_persistence_draws": approx,
                    "recent_deviation": best["recent_deviation"],
                    "noise_band_std": best["noise_band_std"],
                    "sigma": best["sigma"],
                    "recommended_action": rec_action,
                    "applied": False,
                    "rationale": rationale,
                })
                # 入队建议（影子：REGULAR 优先级 + applied=False，auto_apply 跳过，仅报告+人工评审消费）
                adv_sugs.append(OptimizationSuggestion(
                    category="correction_advisory",
                    priority=SuggestionPriority.REGULAR,
                    title=f"偏振校正建议 [{pk}位 digit{d} {direction}]",
                    description=(
                        f"跨 {len(confirming_scales)} 尺度确认同向偏差，有效持续≈{approx} 期"
                        f"（重叠窗位移 {max_run}）；建议评估策略校正（影子，不自动落地）。"
                    ),
                    confidence_level=round(min(0.90, 0.40 + 0.05 * best["sigma"]), 3),
                    reasoning=rationale,
                    source_metrics={
                        "position": pk, "digit": d, "direction": direction,
                        "confirmed_scales": confirming_scales,
                        "sustained_periods": max_run,
                        "approx_persistence_draws": approx,
                        "sigma": best["sigma"],
                        "recent_deviation": best["recent_deviation"],
                        "recommended_action": rec_action,
                    },
                ))

            payload = {
                "n_records": n,
                "latest_period": latest_period,
                "min_scales": min_scales,
                "min_periods": min_periods,
                "n_advisories": len(advisories),
                "advisories": advisories,
                "baseline_note": (
                    "correction_advisory 为影子建议：applied=False，入 suggestion_history 队列由报告+人工评审消费"
                    "（auto_apply/apply_suggestion 跳过直接落地），绝不自动改权重。真正校正动作由人工/后续专项拍板。"
                ),
            }
            self._log_observation({
                "category": "correction_advisory",
                "timestamp": now_utc8().isoformat(),
                "source_metrics": {"period": latest_period},
                "payload": payload,
            })
            return adv_sugs
        except Exception as _err:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[校正建议] 异常(fail-open): %s", _err)
            return []

    def _persist_suggestions(self, suggestions: list[OptimizationSuggestion]) -> None:
        """持久化建议到历史记录。

        内容级去重策略（修复V10.3堆积BUG）：
        - 同 category + 参数名 + 推荐值 → 视为同一建议
        - 已 pending 的不重复追加
        - 已 applied/rejected/expired 的用新记录覆盖（允许重试）
        - 总数超 200 条时，优先保留最新 pending，淘汰最老 applied

        【P-4】观察类建议（OBSERVATION_CATEGORIES，描述性洞察非可落地动作）：
        只追加写 logs/self_learning_observations.jsonl，**绝不入历史/pending 队列**
        （auto_apply / apply_suggestion 永不消费）；其余类别行为不变。
        """
        for sug in suggestions:
            record = sug.to_dict()
            # 【P-4】观察类：只记观察台账，不入队列
            if record.get("category") in OBSERVATION_CATEGORIES:
                self._log_observation(record)
                continue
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

    def _suggestion_key(self, record: dict) -> str:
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
        if cat == "correction_advisory":
            # 【2026-09-27·接线队列】按 (位置/数字/方向) 区分，避免类别去重只留一条；
            # 与 generate_structured_suggestions 的去重分支保持一致。
            return f"{cat}|{sm.get('position')}|{sm.get('digit')}|{sm.get('direction')}"
        return f"{cat}|{param_name}|{recommended}"

    # =====================================================================
    #  自动应用机制（新增 V10.3 - 解决建议堆积不执行问题）
    # =====================================================================

    # ---- S8 护栏：全局配置直写保护 ----------------------------------------

    def _load_param_baseline(self) -> dict[str, Any]:
        """读取「未经自学习改动」的参数基线快照；缺失返回空 dict。"""

        try:
            if _PARAM_BASELINE_PATH.exists():
                data = json.loads(_PARAM_BASELINE_PATH.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning.py:L2986] 静默异常已留痕: {e!r}")
        return {}

    def _save_param_baseline(self, baseline: dict[str, Any]) -> None:
        """原子写参数基线快照（S8 漂移熔断对照基准）；失败仅告警。"""

        try:
            _PARAM_BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
            from src.core.utils.atomic_io import atomic_write_text

            atomic_write_text(
                _PARAM_BASELINE_PATH,
                json.dumps(baseline, ensure_ascii=False, indent=2),
            )
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[SelfLearning S8] 参数基线快照写入失败(非阻断): {exc}")

    def _append_param_change_log(self, entry: dict[str, Any]) -> None:
        """只增审计台账：记录每一次全局参数写入/拦截，保证可追溯。"""
        try:
            _PARAM_CHANGE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(_PARAM_CHANGE_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[SelfLearning S8] 参数变更台账写入失败: {exc}")

    def _param_guard(
        self,
        cfg_key: str,
        old_val: Any,
        new_val: float,
    ) -> tuple[bool, float, str]:
        """S8 护栏：全局配置直写前三道校验。

        返回 ``(allowed, final_val, reason)``；``allowed=False`` 时调用方应跳过写入。
        """
        try:
            old_f = float(old_val)
        except (TypeError, ValueError) as e:
            # [B-02 静默except加固] 控制流零变更：仍拒绝自动改写并返回 new_val，仅补留痕。
            logger.warning(
                "[self_learning:L4090 _param_guard] 配置键 %s 旧值 %r 非数值(拒绝自动改写): %r", cfg_key, old_val, e
            )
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
                "captured_at": now_utc8().isoformat(),
                "source": "pre_auto_tuning",
            }
            self._save_param_baseline(baseline)
            base_f = old_f
        else:
            try:
                base_f = float(baseline[cfg_key].get("value", old_f))
            except (TypeError, ValueError, AttributeError) as e:
                # [B-02 静默except加固] 控制流零变更：base_f 仍回退 old_f，仅补留痕。
                # 影响：累计漂移分母退化为当期值 ⇒ 漂移护栏判据变松，属应可见的降级。
                logger.warning(
                    "[self_learning:L4134 _param_guard] 配置键 %s 基线值非数值(回退当前值 %r): %r", cfg_key, old_f, e
                )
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

    def _phase2_ab_state(self) -> tuple[bool, str]:
        """【P-6 SUG 门控】读取 phase2 A/B 实验当前状态（只读，不 import phase2_ab_gate）。

        直读 logs/phase2_ab_experiment.json（避免与实验编排代码产生 import 耦合）：
          - status ∈ {running, paused} -> (True, status)（自学习自动写盘冻结）
          - 文件缺失 / JSON 损坏 / 结构异常 / 其它状态 -> (False, ...)
        任何异常一律按"无实验"处理，绝不阻断主链。

        ⛔【F-03 2026-10-28】`retired` **不进冻结集合**，这是刻意的，不要"顺手"加进去。
        语义分工：
          * running = 实验真在跑，改权重会污染对照 ⇒ 冻结，正确；
          * paused  = 人工暂停、随时可 resume ⇒ 冻结，也正确；
          * retired = **终态裁决**（本次：record_daily 零调用方 ⇒ 实验结构上产不出证据
            ⇒ 已按证据退役）⇒ 已无对照可污染，冻结就是纯粹的生产能力压制
            （实证：2026-09-28 一条 parameter_n_estimators 建议被它挂到 2026-10-28）。
        判据：冻结只在"存在一个活的对照实验"时成立；终态不构成冻结理由。
        回归锁：tests/unit/test_phase2_ab_retired.py
        """
        try:
            if not _AB_EXPERIMENT_STATE_PATH.exists():
                return False, "none"
            data = json.loads(_AB_EXPERIMENT_STATE_PATH.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return False, "none"
            status = str(data.get("status", "") or "").strip().lower()
            if status in ("running", "paused"):
                return True, status
            return False, status or "none"
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[SelfLearning P-6] A/B 实验状态读取失败(按无实验处理): {exc}")
            return False, "none"

    def _verify_param_persisted(
        self,
        cfg_key: str,
        expected_val: Any,
        suggestion_id: str | None = None,
    ) -> bool:
        """【P-7】参数写盘固化校验：config.save() 后重读 model_config.yaml 比对。

        若磁盘值与刚写入的预期值不一致（参数值未固化），只记一条 ALERT 到
        logs/self_learning_param_changes.jsonl（只增审计台账）并返回 False；
        **不重试、不循环**。文件缺失/损坏/任何异常均不抛出（绝不影响主链）。
        """
        try:
            # 全新实例 -> 强制从磁盘重读（get_model_config() 是缓存单例，读不到落盘结果）
            disk_cfg = ModelConfig()
            disk_val = disk_cfg.get(cfg_key)
            persisted = False
            if disk_val is not None:
                try:
                    persisted = float(disk_val) == float(expected_val)
                except (TypeError, ValueError) as e:
                    # [B-02 静默except加固] 控制流零变更：仍回退直接等值比较，仅补留痕。
                    logger.warning(
                        "[self_learning:L4196 _verify_param_persisted] 配置键 %s 落盘校验数值比较失败(%r vs %r, 回退等值比较): %r",
                        cfg_key, disk_val, expected_val, e,
                    )
                    persisted = disk_val == expected_val
            if not persisted:
                self._append_param_change_log(
                    {
                        "timestamp": now_utc8().isoformat(),
                        "action": "ALERT_PARAM_NOT_PERSISTED",
                        "suggestion_id": suggestion_id,
                        "param_key": cfg_key,
                        "expected": expected_val,
                        "on_disk": disk_val,
                        "detail": "参数值未固化: config.save() 后重读 model_config.yaml 与预期不一致",
                    }
                )
                logger.warning(
                    "[SelfLearning P-7] 参数值未固化: key=%s 预期=%r 磁盘=%r "
                    "(仅告警留痕, 不重试)",
                    cfg_key,
                    expected_val,
                    disk_val,
                )
            return persisted
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[SelfLearning P-7] 固化校验失败(非致命, 忽略): {exc}")
            return False

    def _applied_corrections_path(self=None) -> "Path":
        """人批准校正产物的落盘路径（logs/applied_corrections.json）；测试可 monkeypatch。"""

        from pathlib import Path as _P

        return _P(__file__).resolve().parent.parent.parent / "logs" / "applied_corrections.json"

    def apply_suggestion(
        self,
        suggestion_id: str | None = None,
        category: str | None = None,
        dry_run: bool = False,
        human_approved: bool = False,
    ) -> dict[str, Any]:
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

        # 【2026-09-27·接线队列→生效】advisory_only 类别（correction_advisory）：
        # 默认仍拒绝（绝不自动改权重，auto_apply 早已跳过）；
        # 仅当显式 human_approved=True（人工在报告/评审中拍板）才落地为有界校正产物，
        # 由预测器在 predict 前真实读取生效（修模型自身系统性偏置，非赌彩票）。
        if cat in ADVISORY_ONLY_CATEGORIES:
            if not human_approved:
                return {
                    "applied": False,
                    "message": (
                        f"advisory_only: {cat} 仅影子建议，需线下人工评估并显式批准"
                        "(human_approved=True)，不可自动/默认落地改权重"
                    ),
                }
            # —— 人批准：写 logs/applied_corrections.json，预测器真实读取生效 ——
            _sm = target.get("source_metrics", {}) or {}
            _pos = _sm.get("position")
            _digit = _sm.get("digit")
            _dir = _sm.get("direction")
            if _pos is None or _digit is None or _dir is None:
                return {
                    "applied": False,
                    "message": f"advisory_only 缺少 position/digit/direction，无法落地校正: {_sm}",
                }
            # kill-switch（fail-open：读不到配置用默认开启）
            try:
                from pathlib import Path as _P

                _cfg_root = _P(__file__).resolve().parent.parent.parent
                _cfg = json.loads(
                    (_cfg_root / "config" / "scheduler_config_v8.json").read_text(encoding="utf-8")
                )
                if not _health_cfg_get(_cfg, "human_correction_enabled", True):
                    return {
                        "applied": False,
                        "message": "human_correction_enabled=false，全局关闭人工校正产物写入",
                    }
                _cap = float(_health_cfg_get(_cfg, "human_correction_magnitude_cap", 0.05))
                _expiry = int(_health_cfg_get(_cfg, "human_correction_expiry_periods", 30))
            except Exception as e:
                # [B-02 静默except加固] 控制流零变更：仍 fail-open 用默认 cap=0.05/expiry=30，仅补留痕。
                # 这两个值是人工校正幅度的安全上界；读不到配置而按默认值继续必须可见。
                logger.warning(
                    "[self_learning:L4316 apply_suggestion] human_correction 配置读取失败(fail-open 用默认 0.05/30): %r", e
                )
                _cfg_root = _P(__file__).resolve().parent.parent.parent
                _cap, _expiry = 0.05, 30
            try:
                from src.core.utils.data_period import read_latest_period

                _hist = _cfg_root / "data" / "raw" / "pl5_history.txt"
                _latest = read_latest_period(_hist)
                _expires = (int(_latest) if _latest is not None else 0) + _expiry
                _entry = {
                    "position": _pos,
                    "digit": int(_digit),
                    "direction": _dir,
                    "baseline_target": 0.10,
                    "magnitude_cap": _cap,
                    "approved_at": now_utc8().isoformat(),
                    "expires_period": _expires,
                    "source_suggestion_id": target.get("id"),
                    "rationale": target.get("reasoning") or target.get("description") or "",
                }
                if dry_run:
                    # dry-run：只构造将要做什么，不写盘、不改 status
                    return {
                        "suggestion_id": target.get("id"),
                        "category": cat,
                        "applied": True,
                        "dry_run": True,
                        "message": (
                            f"[dry-run·人批准] 将写入 {_pos}位 digit{_digit} {_dir} 校正"
                            f"（幅度封顶 {_cap}，到期期号 {_expires}）；未落盘。"
                        ),
                        "params_updated": _entry,
                    }
                _cpath = self._applied_corrections_path()
                _cpath.parent.mkdir(parents=True, exist_ok=True)
                _existing: list = []
                if _cpath.exists():
                    try:
                        _existing = json.loads(_cpath.read_text(encoding="utf-8")).get(
                            "corrections", []
                        ) or []
                    except Exception as e:
                        # [B-02 静默except加固] 控制流零变更：_existing 仍按 [] 处理（随后整体覆盖写回），仅补留痕。
                        # 风险提示：applied_corrections 文件损坏时后续写入会覆盖历史，属必须可见。
                        logger.warning(
                            "[self_learning:L4362 apply_suggestion] applied_corrections 读取失败(按空列表处理): %r", e
                        )
                        _existing = []
                # 同 (pos,digit,direction) 去重覆盖，避免重复堆叠
                _existing = [
                    c
                    for c in _existing
                    if not (
                        c.get("position") == _pos
                        and int(c.get("digit", -1)) == int(_digit)
                        and c.get("direction") == _dir
                    )
                ]
                _existing.append(_entry)
                from src.core.utils.atomic_io import atomic_write_json

                atomic_write_json(
                    _cpath, {"schema_version": "1.0", "corrections": _existing}
                )
                for record in self.suggestion_history:
                    if record.get("id") == target.get("id"):
                        record["status"] = "applied"
                        record["applied_at"] = now_utc8().isoformat()
                        record["applied_params"] = {"human_correction": _entry}
                        record["rollback_available"] = True
                        record["rollback_mechanism"] = (
                            "删除 logs/applied_corrections.json 中对应条目即还原（预测器下次 predict 生效）"
                        )
                        break
                self._save_suggestion_history()
                return {
                    "suggestion_id": target.get("id"),
                    "category": cat,
                    "applied": True,
                    "dry_run": False,
                    "message": (
                        f"[人批准·生效] 已将 {_pos}位 digit{_digit} {_dir} 校正写入 "
                        f"logs/applied_corrections.json（幅度封顶 {_cap}，到期期号 {_expires}），"
                        f"预测器下次 predict 读取生效"
                    ),
                    "params_updated": _entry,
                }
            except Exception as exc:
                logger.warning(
                    "apply_suggestion: advisory 人批准持久化失败: %s", exc, exc_info=True
                )
                return {"applied": False, "message": f"advisory 人批准持久化失败: {exc}"}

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

        # 2-【P6】SUG 门控：phase2 A/B 实验进行中 → 冻结自学习自动写盘。
        # 覆盖 param / feature_action / fusion_action 三类写盘路径（dry_run 不写盘,
        # 已在上面提前返回；ensemble_weights / experience_replay 属经验回放闭环,
        # 不在本门控范围）。实验状态=running/paused 时：跳过自动写入, 建议保留
        # pending 并打 defer 留痕, 待实验结束后重评（不 crash、不重试）。
        _param_like = bool(param_name and recommended is not None) and cat not in (
            "ensemble_weights",
            "experience_replay",
        )
        if cat in ("feature_action", "fusion_action") or _param_like:
            ab_active, ab_status = self._phase2_ab_state()
            if ab_active:
                for record in self.suggestion_history:
                    if record.get("id") == target.get("id"):
                        record["deferred_reason"] = (
                            f"phase2 A/B 实验进行中(status={ab_status}), "
                            "自动写入暂缓, 待实验结束后重评"
                        )
                        record["deferred_at"] = now_utc8().isoformat()
                        break
                self._save_suggestion_history()
                result["applied"] = False
                result["deferred"] = True
                result["message"] = (
                    f"phase2 A/B 实验进行中(status={ab_status}), "
                    f"建议自动写入已暂缓(保留 pending, 未落盘)"
                )
                logger.info(
                    "[SelfLearning P-6] A/B 实验进行中, 建议暂缓写入: id=%s cat=%s",
                    target.get("id"),
                    cat,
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
                    "applied_at": now_utc8().isoformat(),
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
                        record["applied_at"] = now_utc8().isoformat()
                        record["applied_params"] = {"ensemble_weights": w}
                        record["rollback_available"] = False
                        break
                self._save_suggestion_history()
                return result
            except Exception as exc:
                logger.warning("apply_suggestion: ensemble_weights 持久化失败: %s", exc, exc_info=True)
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
        #
        # ⛔【E-4 更正 2026-10-28·实测】上面「engineer.extract_all_features 读取应用」
        #    这句**是错的，已作废**。实测（`grep -rn feature_policy --include=*.py src/`）：
        #      · src/ 内**零读取点** —— 没有任何模块读 logs/feature_policy.json；
        #      · 该文件**从未被产出过**（logs/feature_policy.json 不存在，本分支从未触发）。
        #    因此本分支一旦触发，产物会**只写不读**，属 `no_reader` 断点；
        #    `result["message"]` 里「engineer 下次 extract 读取应用」同样是假声明。
        #    该断点已登记到 `src/core/fusion/artifact_registry.py`（artifact=feature_policy，
        #    effective=ORPHAN/ABSENT，breakpoint=no_reader），由任务22逐期留痕。
        #    ⚠ 若要真正打通，需在 engineer 侧新增读取点并过 A/B 门 —— 属新增能力，
        #      不在本次「去失真」范围内（R3：敌不动我不动）。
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
                    "applied_at": now_utc8().isoformat(),
                    "source_suggestion_id": target.get("id"),
                }
                _ppath.parent.mkdir(parents=True, exist_ok=True)
                # 【2026-08-27 修复】原子写：避免 engineer 在写中途读到半截特征策略
                from src.core.utils.atomic_io import atomic_write_json

                atomic_write_json(_ppath, _payload)
                result["applied"] = True
                # 【E-4 更正】不得声称"engineer 会读取应用"——实测零读取点（见上文长注释）。
                result["message"] = (
                    f"特征策略已落盘但**当前无消费方**(no_reader): {action} -> {features}；"
                    f"engineer 不会读取 logs/feature_policy.json，本决策不影响训练/预测"
                )
                # 显式如实标注消费状态（新增字段，不改既有 applied 语义 ⇒ 零行为变更）
                result["consumed"] = False
                result["breakpoint"] = "no_reader"
                for record in self.suggestion_history:
                    if record.get("id") == target.get("id"):
                        record["status"] = "applied"
                        record["applied_at"] = now_utc8().isoformat()
                        record["applied_params"] = {"feature_action": _payload}
                        record["rollback_available"] = False
                        break
                self._save_suggestion_history()
                return result
            except Exception as exc:
                logger.warning("apply_suggestion: feature_action 持久化失败: %s", exc, exc_info=True)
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
                    "applied_at": now_utc8().isoformat(),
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
                        record["applied_at"] = now_utc8().isoformat()
                        record["applied_params"] = {"fusion_action": _payload}
                        record["rollback_available"] = False
                        break
                self._save_suggestion_history()
                return result
            except Exception as exc:
                logger.warning("apply_suggestion: fusion_action 持久化失败: %s", exc, exc_info=True)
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
            _KNOWN_MODELS = {"stacking", "hmm", "copula", "bsts", "mamba", "itransformer"}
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
                from src.core.learning.experience_replay import (
                    sync_experience_replay_policy,
                )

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
                        record["applied_at"] = now_utc8().isoformat()
                        record["applied_params"] = {
                            "experience_replay": {"action": action, "name": name}
                        }
                        record["rollback_available"] = False
                        break
                self._save_suggestion_history()
                return result
            except Exception as exc:
                logger.warning("apply_suggestion: experience_replay 持久化失败: %s", exc, exc_info=True)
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
                        "timestamp": now_utc8().isoformat(),
                        "cycle": now_utc8().strftime("%Y-%m-%d"),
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
                    # 【P-7】固化校验：重读磁盘 yaml 确认值已真正落盘（未固化仅 ALERT, 不重试）
                    self._verify_param_persisted(cfg_key, new_val, target.get("id"))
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
                        # 【P-7】固化校验（非标准路径分支同样适用；未固化仅 ALERT, 不重试）
                        self._verify_param_persisted(param_name, new_val, target.get("id"))
                        updated_params[param_name] = {"old": old_val, "new": new_val}
                    else:
                        result["applied"] = False
                        result["message"] = (
                            f"参数 {param_name}(key={cfg_key}) 不在 ModelConfig 中，跳过"
                        )
                        return result
            except Exception as exc:
                logger.warning("apply_suggestion: 参数更新失败: %s", exc, exc_info=True)
                result["applied"] = False
                result["message"] = f"参数更新失败: {exc}"
                return result

        # 3. 更新状态为 applied
        for record in self.suggestion_history:
            if record.get("id") == target.get("id"):
                record["status"] = "applied"
                record["applied_at"] = now_utc8().isoformat()
                record["applied_params"] = updated_params
                record["rollback_available"] = bool(updated_params)
                break
        self._save_suggestion_history()

        result["applied"] = True
        result["message"] = f"已应用建议 {target.get('id')}，参数: {updated_params}"
        result["params_updated"] = updated_params
        return result

    def rollback_suggestion(self, suggestion_id: str) -> dict[str, Any]:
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
            target["rolled_back_at"] = now_utc8().isoformat()
            target["rollback_params"] = restored
            self._save_suggestion_history()
            return {"rolled_back": True, "suggestion_id": suggestion_id, "restored": restored}
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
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

    def _resolve_confidence_threshold(self) -> tuple[float, str]:
        """由反事实真实战绩反推置信度阈值（有界、单步受限、可熔断）。

        返回 ``(effective_threshold, source)``，source ∈ {adaptive, fallback, disabled}。

        与项目"不留伪信号 / 未达准入门即不提权"铁律一致的护栏：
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
            from src.core.learning.counterfactual_ledger import (
                suggest_threshold_adjustment,
            )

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
        except Exception as exc:  # 自适应失败绝不影响主链  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[adaptive-threshold] 自适应失败，回退静态值: {exc}")
            return fallback, "fallback(异常)"

    def auto_apply_suggestions(
        self,
        confidence_threshold: float | None = None,
        priority_threshold: int = 2,
        dry_run: bool = False,
    ) -> dict[str, Any]:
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
                    cycle=now_utc8().strftime("%Y-%m-%d"),
                    category=rec.get("category", ""),
                    confidence_level=float(rec.get("confidence_level", 0) or 0),
                    priority=int(rec.get("priority", 0) or 0),
                    adopted=adopted,
                    reason=reason,
                    suggestion_id=rec.get("id"),
                    thresholds=_thr_snapshot,
                )
            except Exception as _cf_exc:  # 记录失败绝不影响主流程  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[counterfactual] 决策记录跳过: {_cf_exc}")

        # ==== 【2026-09-22·过程治理接线】漂移窗口冻结 auto_apply ======================
        # 消费链：results/process_monitor_*.json -> process_governance.gate_auto_apply()
        #   -> R1/R2/R3 治理卡经非劣效门裁决 -> 写 logs/process_governance_decisions.jsonl
        # 稳定性（稳中求进）：
        #   1) 默认 mode="shadow" —— 决策真实计算并留痕，但不改变任何生产行为；
        #      判定权需客户显式把 process_governance.mode 置为 "enforce"。
        #   2) fail-open —— 任何异常一律放行，绝不阻断既有 auto_apply 主链。
        #   3) dry_run 为演练（不真实落地），无需冻结，保持演练可见完整决策。
        _gov_decision = None
        if not dry_run:
            try:
                from src.core.self_learn_guidance.process_governance import gate_auto_apply

                _gov_decision = gate_auto_apply()
            except Exception as _gov_exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[SelfLearning] 过程治理前置门不可用(fail-open 放行): {_gov_exc}")

        if _gov_decision is not None and _gov_decision.blocked:
            _gov_reason = f"过程治理冻结: {_gov_decision.reason}"
            for _r in pending_sorted:
                skipped_list.append(
                    {
                        "id": _r.get("id"),
                        "category": _r.get("category", ""),
                        "reason": _gov_reason,
                        "conf": _r.get("confidence_level", 0),
                        "priority": _r.get("priority", 99),
                    }
                )
                _cf_record(_r, False, _gov_reason)
            logger.warning(
                f"[SelfLearning] 漂移窗口内冻结 auto_apply: "
                f"{len(pending_sorted)} 条 pending 建议全部跳过（不写生产权重）"
            )
            return {
                "applied": [],
                "skipped": skipped_list,
                "dry_run": dry_run,
                "message": _gov_reason,
                "process_governance": _gov_decision.to_dict(),
            }
        # =================================================================================

        for record in pending_sorted:
            conf = record.get("confidence_level", 0)
            prio = record.get("priority", 99)
            cat = record.get("category", "")

            # 【2026-09-27·接线队列】advisory_only 类别（correction_advisory）仅入队列供报告+人工评审，
            # 绝不经 auto_apply 直接落地（影子铁律：不自动改权重）。静默跳过、保持 pending 供人工查阅，
            # 不写反事实账本（避免每轮重复留痕污染 RDD）。
            if cat in ADVISORY_ONLY_CATEGORIES:
                continue

            # 新鲜度校验（所有类通用；fusion_action 因每轮持续决策通常新鲜，不受影响）
            _ts = record.get("timestamp")
            if _ts:
                try:
                    _age = (now_utc8() - parse_iso_aware(str(_ts))).days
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
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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

    def get_suggestion_report(self) -> list[str]:
        """生成建议文本报告：总数/优先级分布 + 逐条渲染 + 历史效果统计；无建议时输出稳定声明。"""

        structured = self.generate_structured_suggestions()
        text_lines: list[str] = []

        if not structured:
            text_lines.append("System running stably, all metrics normal")
            return text_lines

        urgent_count = sum(1 for s in structured if s.priority == SuggestionPriority.URGENT)
        important_count = sum(1 for s in structured if s.priority == SuggestionPriority.IMPORTANT)
        regular_count = sum(1 for s in structured if s.priority == SuggestionPriority.REGULAR)

        text_lines.append("=== V10.0 Optimization Suggestion Report ===")
        text_lines.append(
            f"Total {len(structured)} suggestions | Urgent:{urgent_count} Important:{important_count} Regular:{regular_count}"
        )
        text_lines.append("")

        for i, sug in enumerate(structured, 1):
            text_lines.append(f"--- Suggestion #{i} [{sug.priority.label}] ---")
            text_lines.append(sug.to_display_text())
            text_lines.append("")

        # 【2026-09-27·接线队列】并入 B / C-0+ 感知观察摘要（只读，fail-open），
        # 使过程完整性感知与偏差轨迹追踪输出也被日报告消费，不再死代码。
        try:
            _obs_lines = self._recent_observation_summary_block()
            if _obs_lines:
                text_lines.append("--- 自学习感知观察（B / C-0+，只读摘要） ---")
                text_lines.extend(_obs_lines)
                text_lines.append("")
        except Exception as _ol_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[自学习] 感知观察摘要并入报告失败(忽略): {_ol_err}")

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

    def get_summary(self) -> dict[str, Any]:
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
