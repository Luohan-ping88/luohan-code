"""统一的超智能自学习决策层。

该模块不直接改模型参数，而是把分散的反馈收敛为一个可审计的学习契约。
只有证据充足、信号通过统计门、风险可控且不在冷却期时，才允许升级到自动训练动作。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from collections.abc import Iterable
from pathlib import Path  # 仍在用: _ROOT 与 tmp 清理
from typing import Any

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

import numpy as np  # noqa: E402

# 历史兼容：signal_report 可能来自已落盘旧 state（旧值 "NO_EDGE" → 新值 "BELOW_GATE"）。
from src.core.adaptive.signal_gate import normalize_verdict  # noqa: E402

_ROOT = Path(__file__).parent.parent.parent.parent
_STATE_PATH = _ROOT / "models" / "super_learning_state.json"

# 【2026-08-30 修复 P3】波动率风险门阈值做口径感知(与 self_learning 对齐)：
#   - Top-8 口径(记录含 top8_accuracy): 单期噪声 std≈sqrt(0.8*0.2/5)≈0.18,
#     窗口均值序列波动更小, 用 0.25 作高波动线(低于该值视为稳定, 不过度收紧风险门);
#   - 旧口径(5位全中~0.33): 维持原 0.08(旧标定)。
_TOP8_VOLATILITY_CEIL = 0.25
_OLD_VOLATILITY_CEIL = 0.08
# 【2026-12-20】适当评分（-ΔNLL）序列的波动率上限。ΔNLL 以 0 为「与均匀分布等技能」
# 基线，滚动窗口估计的逐周期波动与 Top-8 命中率同量级，沿用 0.25 作高波动线。
_PROPER_VOLATILITY_CEIL = 0.25


class SuperLearningCoordinator:
    """把多源反馈转换为保守、可回滚的下一步学习计划。"""

    def __init__(self, model_config: Any | None = None):
        cfg = model_config.get_dict("super_learning", {}) if model_config else {}
        self.enabled = bool(cfg.get("enabled", True))
        self.auto_apply = bool(cfg.get("auto_apply", False))
        self.min_samples = int(cfg.get("min_samples", 10))
        self.cooldown_cycles = int(cfg.get("cooldown_cycles", 2))
        self.max_parameter_change = float(cfg.get("max_parameter_change", 0.2))
        self.max_strategy_concentration = float(cfg.get("max_strategy_concentration", 0.8))
        self._state = self._load_state()

    @staticmethod
    def _load_state() -> dict[str, Any]:
        try:
            if _STATE_PATH.exists():
                raw = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
                return raw if isinstance(raw, dict) else {}
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[super_learning.py:L50] 静默异常已留痕: {e!r}")
        return {}

    def _save_state(self, result: dict[str, Any]) -> None:
        try:
            _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps(
                {
                    "updated_at": now_utc8().isoformat(),
                    "last": result,
                    "history": (self._state.get("history", []) + [result])[-100:],
                },
                ensure_ascii=False,
                indent=2,
            )
            from src.core.utils.atomic_io import atomic_write_text

            # 【2026-08-29 加固】统一走 atomic_io：tmp+fsync+os.replace 自带 WinError 32 退避重试
            atomic_write_text(_STATE_PATH, data)
        except Exception:  # 边界统一捕获全部异常（兜底）
            try:
                if Path(str(_STATE_PATH) + ".tmp").exists():
                    Path(str(_STATE_PATH) + ".tmp").unlink()
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[super_learning.py:L74] 静默异常已留痕: {e!r}")

    @staticmethod
    def _finite(value: Any, default: float = 0.0) -> float:
        try:
            value = float(value)
            return value if np.isfinite(value) else default
        except (TypeError, ValueError):
            return default

    def evaluate(
        self,
        performance_records: Iterable[dict[str, Any]],
        drift_report: dict[str, Any] | None = None,
        signal_report: dict[str, Any] | None = None,
        strategy_report: dict[str, Any] | None = None,
        lr_recommendation: dict[str, Any] | None = None,
        current_learning_rate: float | None = None,
        strict_context: bool = False,
        canary_passed: bool = False,
        cycle: str = "unknown",
        oc_evidence: dict[str, Any] | None = None,
        context_refs: dict[str, Any] | None = None,
        context_fresh: bool | None = None,
        proper_report: dict[str, Any] | None = None,
        force: bool = False,
        idempotent_same_cycle: bool = False,
    ) -> dict[str, Any]:
        """生成统一学习契约；所有输入都按不可信遥测处理。

        【2026-10-25 审计 H3 修复】每周期只允许一条契约记录：
        - ``idempotent_same_cycle=True`` 时，若 ``_state.last.cycle`` 已是本周期，
          直接返回既有结果，不再重复计算/覆盖（生产 learning_contract 使用）；
        - 默认 False 保持历史语义（同周期重复调用仍走 cooldown 门），便于既有测试与回放；
        - ``context_refs`` 记录每个证据源的 period / updated_at / fresh，供审计重放；
        - ``context_fresh=False`` 时强制 action=collect_more_data，避免用陈旧证据训练。

        【2026-12-20】``proper_report`` 为恰当评分证据（ΔNLL vs 均匀分布，通常来自
        ``no_signal_gate.collect_evidence()``）：未通过 ACCEPT 时 ``gates.proper=False``，
        晋升类动作（incremental_retrain / auto_apply）不再被放行。缺省 ``None`` =
        无证据 → fail-open，保持历史行为。
        """
        if idempotent_same_cycle and not force:
            last = self._state.get("last") or {}
            if str(last.get("cycle")) == str(cycle):
                cached = dict(last)
                cached["idempotent"] = True
                return cached

        records = [r for r in performance_records if isinstance(r, dict)]
        recent = records[-20:]
        # 【2026-12-20 打破死循环】学习目标优先用「恰当评分」：top8_accuracy 的零假设
        # 期望恒为 0.80（8 个不同数字覆盖 10 个数字中的 8 个），其涨跌只是采样噪声，
        # 用它当目标必然「这轮提升、下轮回退」。学习历史一旦带 delta_nll（模型分布相对
        # 均匀分布的配对 NLL 差），就用 -ΔNLL 当分数：越大越好，0 = 与均匀分布等技能。
        _proper_vals = [
            self._finite(r.get("delta_nll"), np.nan) for r in recent if "delta_nll" in r
        ]
        _proper_vals = [v for v in _proper_vals if np.isfinite(v)]
        _using_proper = len(_proper_vals) >= self.min_samples
        # 【2026-08-30 修复 P3】口径感知：recent 中只要存在 top8_accuracy 记录，
        # 就只统计含该字段的记录(新口径)，剔除旧口径残留(acc≈0.15-0.27)。
        _using_top8 = any("top8_accuracy" in r for r in recent)
        if _using_proper:
            scores = [-v for v in _proper_vals]
        elif _using_top8:
            scores = [self._finite(r.get("top8_accuracy"), np.nan) for r in recent]
        else:
            scores = [self._finite(r.get("accuracy"), np.nan) for r in recent]
        scores = [s for s in scores if np.isfinite(s)]
        sample_size = len(scores)
        mean_score = float(np.mean(scores)) if scores else 0.0
        volatility = float(np.std(scores)) if len(scores) > 1 else 0.0
        # 波动率风险门承诺口径感知的上限：适当评分/Top-8 → 0.25；旧口径 → 0.08。
        if _using_proper:
            volatility_ceil = _PROPER_VOLATILITY_CEIL
        else:
            volatility_ceil = _TOP8_VOLATILITY_CEIL if _using_top8 else _OLD_VOLATILITY_CEIL
        # 命中率均值仅作诊断留痕（不再充当学习目标），避免审计时把两者混为一谈。
        _acc_key = "top8_accuracy" if _using_top8 else "accuracy"
        _acc_vals = [self._finite(r.get(_acc_key), np.nan) for r in recent]
        _acc_vals = [v for v in _acc_vals if np.isfinite(v)]
        mean_acc = float(np.mean(_acc_vals)) if _acc_vals else 0.0
        drift = drift_report or {}
        signal = signal_report or {}
        strategy = strategy_report or {}
        drift_level = str(drift.get("level", "stable")).lower()
        # 历史兼容：signal_report 可能来自已落盘的旧 state（旧值 "NO_EDGE"，
        # 2026-09-10 退役为 "BELOW_GATE"），判定前先归一。
        signal_verdict = str(
            normalize_verdict(signal.get("verdict", signal.get("status", "unknown")))
        ).upper()
        signal_passed = signal_verdict in {"EDGE", "EDGE_DETECTED", "PASS", "SIGNAL"}
        # 【影子赛道·写回(Leg B, 默认 OFF, warn-only)】
        # 仅当 signal_gate 的「写回开关」显式启用、且该 site 存在经 group-sequential 裁决
        # PROMOTE 的影子赛道时，才把 signal 门提升为通过。只抬门、不改 verdict 诚实值；
        # 其余 gates(evidence/risk/cooldown/context) 与 canary 仍照常门控 auto_apply → 非破坏性。
        shadow_override = False
        if not signal_passed:
            try:
                from src.core.analysis import shadow_track_adapters as _sta
                from src.core.analysis.shadow_gate_registry import is_shadow_apply_enabled
                if is_shadow_apply_enabled("signal_gate") and _sta.has_promoted_track("signal_gate"):
                    signal_passed = True
                    shadow_override = True
                    logger.info(
                        "[SuperLearning] 影子赛道 PROMOTE 覆盖 signal 门(warn-only, "
                        "verdict 保持诚实=%s)", signal_verdict,
                    )
            except Exception:
                logger.warning(
                    "[SuperLearning] 影子赛道 PROMOTE 覆盖 signal 门判定异常(非阻断，已留痕)",
                    exc_info=True,
                )
        # 【2026-12-20 打破死循环】恰当评分门：只有当「模型分布 vs 均匀分布」的配对
        # ΔNLL 显著为负时，才承认训练产物赢得了影响力。无证据（空报告）→ fail-open，
        # 保持历史行为；有证据但未通过 → 只降级为观察/验证，不做晋升类动作。
        proper = proper_report if isinstance(proper_report, dict) else {}
        proper_verdict = str(proper.get("verdict", "") or "").upper()
        proper_passed = (not proper) or proper_verdict in {"ACCEPT", "EDGE_DETECTED"}
        strategy_weights = strategy.get("weights", {})
        weight_values = (
            [self._finite(v) for v in strategy_weights.values()]
            if isinstance(strategy_weights, dict)
            else []
        )
        strategy_concentration = max(weight_values, default=0.0)
        lr_change = 0.0
        if current_learning_rate and lr_recommendation:
            proposed_lr = self._finite(lr_recommendation.get("base_lr"), current_learning_rate)
            lr_change = abs(proposed_lr - current_learning_rate) / max(
                abs(current_learning_rate), 1e-12
            )
        last_cycle = self._state.get("last", {}).get("cycle")
        history = self._state.get("history", [])
        recent_same = sum(
            1 for item in history[-self.cooldown_cycles :] if item.get("cycle") == cycle
        )

        gates = {
            "evidence": sample_size >= self.min_samples,
            "signal": signal_passed,
            "proper": proper_passed,
            "risk": (
                drift_level not in {"severe", "critical"}
                and volatility <= volatility_ceil
                and strategy_concentration <= self.max_strategy_concentration
                and lr_change <= self.max_parameter_change
            ),
            "cooldown": recent_same == 0 and cycle != last_cycle,
            "context": (
                context_fresh is not False
                and (
                    not strict_context
                    or (
                        drift_report is not None
                        and strategy_report is not None
                        and lr_recommendation is not None
                    )
                )
            ),
        }
        confidence = min(
            0.99,
            (sample_size / max(self.min_samples * 2, 1)) * 0.5
            + (1.0 - min(volatility / 0.08, 1.0)) * 0.3
            + (0.2 if gates["signal"] else 0.0),
        )
        if not self.enabled:
            action = "observe"
        elif context_fresh is False:
            # 陈旧证据不得驱动训练/调参：显式降级为“补数据/补证据”。
            action = "collect_more_data"
        elif not gates["evidence"]:
            action = "collect_more_data"
        elif drift_level in {"severe", "critical"}:
            action = "full_retrain" if gates["cooldown"] else "observe"
        elif not gates["signal"]:
            action = "validate_signal"
        elif all(gates.values()) and confidence >= 0.65:
            action = "incremental_retrain"
        else:
            action = "monitor_and_validate"

        result = {
            "version": "V12.0",
            "cycle": cycle,
            "timestamp": now_utc8().isoformat(),
            "action": action,
            "auto_apply_allowed": bool(
                self.auto_apply
                and canary_passed
                and all(gates.values())
                and action in {"incremental_retrain", "full_retrain"}
            ),
            "confidence": round(float(confidence), 4),
            "evidence": {
                "sample_size": sample_size,
                "mean_top8_accuracy": round(mean_acc, 6),
                "score_metric": (
                    "proper_delta_nll" if _using_proper
                    else ("top8_accuracy" if _using_top8 else "accuracy")
                ),
                "mean_score": round(mean_score, 6),
                "using_proper_scoring": _using_proper,
                "proper_scoring": proper,
                "proper_verdict": proper_verdict,
                "volatility": round(volatility, 6),
                "volatility_ceil": volatility_ceil,
                "using_top8": _using_top8,
                "drift_level": drift_level,
                "signal_verdict": signal_verdict,
                "signal_shadow_override": shadow_override,
                "strategy_concentration": round(strategy_concentration, 6),
                "learning_rate_change": round(lr_change, 6),
                "lr_recommendation": lr_recommendation or {},
            },
            "gates": gates,
            # 【审计 H6】证据来源与新鲜度快照：便于复判“当时到底看到了什么”。
            "context_refs": context_refs or {},
            "context_fresh": context_fresh,
            # 【侧供消费端】OC 决策摘要纯透传（不参与门控/裁决，仅可审计上下文）
            "oc_evidence": oc_evidence or {},
            "guardrails": {
                "max_parameter_change": self.max_parameter_change,
                "max_strategy_concentration": self.max_strategy_concentration,
                "requires_canary_validation": action in {"incremental_retrain", "full_retrain"},
                "rollback_required": action in {"incremental_retrain", "full_retrain"},
                "canary_passed": bool(canary_passed),
            },
        }
        self._save_state(result)
        self._state["last"] = result
        self._state.setdefault("history", []).append(result)
        # 【2026-08-22 可观测性】重训类建议在 auto_apply=False 时永不落地（"死建议"），
        # 显式记录便于监控/复盘识别：一旦历史中反复出现该类建议，说明门控或配置需重新评估。
        if action in {"incremental_retrain", "full_retrain"} and not self.auto_apply:
            logger.info(
                f"[SuperLearning] 建议 action={action}(confidence={round(float(confidence), 4)}) "
                f"但 auto_apply=False, 仅记录不落地(需解锁 canary/信号门后统一开启)"
            )
        return result

    # ------------------------------------------------------------------
    # 【审计 H3】读取侧：训练消费“上一周期契约”，而不是在本周期重复评估。
    # ------------------------------------------------------------------
    def load_last_decision(self) -> dict[str, Any]:
        """返回最近一次落盘契约（含 cycle），无记录返回空 dict。"""
        last = self._state.get("last") or {}
        return dict(last) if isinstance(last, dict) else {}

    def load_previous_decision(
        self, current_cycle: str | int, max_age_cycles: int = 2
    ) -> dict[str, Any]:
        """返回严格早于 current_cycle 的最近契约。

        规则：
          - 同周期记录不允许作为“训练前置决策”（避免自证）；
          - 落后 1~max_age_cycles 个周期可用；更旧视为失效，返回空 dict。
        """
        last = self.load_last_decision()
        if not last:
            return {}
        prev = last.get("cycle")
        if prev is None:
            return {}
        if str(prev) == str(current_cycle):
            return {}
        try:
            delta = int(str(current_cycle)) - int(str(prev))
        except (TypeError, ValueError):
            return last
        if 1 <= delta <= int(max_age_cycles):
            return last
        return {}

    def get_last_decision(self, current_cycle: str | int | None = None) -> dict[str, Any]:
        """兼容入口：给定当前周期时走 previous 语义，否则返回最后一条。"""
        return (
            self.load_previous_decision(current_cycle)
            if current_cycle is not None
            else self.load_last_decision()
        )


def load_previous_super_learning_decision(
    current_cycle: str | int, max_age_cycles: int = 2
) -> dict[str, Any]:
    """模块级便捷函数：供 task_train / engine 读取上一周期契约。"""
    try:
        return SuperLearningCoordinator().load_previous_decision(
            current_cycle, max_age_cycles=max_age_cycles
        )
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[SuperLearning] 读取上一周期契约失败(按无契约处理): {exc!r}")
        return {}
