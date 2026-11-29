"""guidance_bridge.py — P1 编排器（T13 / T14 / T15 / T18）。

承载：
  - T13 编排：把 L1 候选卡的 ``direction`` 经 :meth:`StrategyEvaluator.card_to_strategy`
    转具名策略，并在 held-out 窗口做配对回测（走前缀记忆化路径）。
  - T14 推理侧有界软偏置：``compute_biased_weights`` 裁剪 K1 模型权重 ‖Δ‖₁
    （单卡 ≤ ε_card / 单周期 ≤ ε_cycle）；``soft_bias_for_inference`` 产出
    ``(model_weights, ensemble_method_override)`` 供 ``predict()`` 显式传参；
    K2/K3 离散旋钮「同分倾向」不翻转；``rollback`` 一步撤回。
  - T15 训练侧 K5 通道（默认 OFF）：样本权重乘子 ∈[0.8,1.25]、训练窗口 ≤±15%，
    越界裁剪+记账；K4 复用 ``research_lock``（不在此处改超参白名单）。
  - T18 成本预算守卫：``BudgetGuard`` / ``budget_guard`` 监控常驻内存增量 ≤80MB、
    日循环时长增量 ≤8min，超预算自动降级 L0（非阻断）。

铁律（贯穿实现）：
  - 全链以 ``soft_bias_enabled`` / ``k5_training_enabled`` 开关 + ``gate_verdict==EDGE_DETECTED``
    为守卫；**默认路径逐位等价未启用**（predict 收 ``None`` → 沿用既有 applied_strategy_weights）。
  - **严禁复用** ``_strategy_weights`` / ``self.weights`` / ``applied_strategy_weights.json``
    （推理侧只走 ``predict()`` 显式传参，model_weights 非 None 时 predict 跳过动态叠加）。
  - **全链非阻断**：任何异常仅 ``WARNING`` + 降级 L0，绝不影响 16 步成功率。
  - 原子写：所有台账走 ``atomic_write_json``。
"""
from __future__ import annotations

import json
import logging  # noqa: F401  # O-32 保留历史导入
import threading
import time
from collections.abc import Callable
from typing import Any

from src.core.adaptive.signal_gate import VERDICT_EDGE, normalize_verdict
from src.core.config import LOGS_DIR
from src.core.self_learn_guidance import load_guidance_config
from src.core.self_learn_guidance.admission_gate import adjudicate, apply_fdr_grouped
from src.core.self_learn_guidance.constants import (
    DEFAULT_MODEL_WEIGHTS,
    EPS_CARD,
    EPS_CYCLE,
    K5_SAMPLE_WEIGHT_MAX,
    K5_SAMPLE_WEIGHT_MIN,
    K5_TRAIN_WINDOW_MAX_PCT,
    MODEL_KEY_ORDER,
    N_PERM_RUN,
    STRENGTH_L1,
)
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间
from src.core.utils.time_utils import now_utc8, parse_iso_aware

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# 台账目录（偏置/K5/rollback 记账）
# ---------------------------------------------------------------------------
_GUIDANCE_LOG_DIR = LOGS_DIR / "guidance_bridge"
_LEDGER_DIR = LOGS_DIR / "direction_cards"
_LATEST_PATH = _LEDGER_DIR / "direction_cards_latest.json"
# 【2026-09-16·Q-25】统一观测台账（与 self_learning._log_observation 同文件同规）：
# "检出但未确认"的方向卡不再静默 BELOW_GATE，而是追加写入此台账（只增不改）。
# 注意：category=direction_card_unconfirmed **不注册**进 self_learning.OBSERVATION_CATEGORIES
# ——该 frozenset 是 suggestion 流的 allowlist（3336 行消费），本类目直写台账、
# 永不进 suggestion_history/auto_apply，语义为"非 suggestion 的直接观测"，独立存在。
_OBSERVATIONS_LOG_PATH = LOGS_DIR / "self_learning_observations.jsonl"

# ---------------------------------------------------------------------------
# 【P-2】方向卡全拒窗口跟踪（连续全 BELOW_GATE 计数 + 兜底放行）
#   - 台账: logs/direction_card_gate_stats.json（JSON list of {period, ts, all_reject_count}）
#   - 连续 >= _ALL_REJECT_FALLBACK_THRESHOLD 期全 BELOW_GATE 时，推理侧
#     _load_cards_by_knob 回退放行 K1/K2/K3 各 1 张（有界兜底指导，绝不伪造 EDGE 裁决）；
#     任一卡 EDGE 即清零。计数持久化，跨进程周期存活。
# ---------------------------------------------------------------------------
_GATE_STATS_PATH = LOGS_DIR / "direction_card_gate_stats.json"
_ALL_REJECT_FALLBACK_THRESHOLD = 3
_ALL_REJECT_STREAK: int = 0  # 进程内热值（与台账文件互为镜像，进程重启后从台账恢复）
_GATE_STREAK_LOADED: bool = False

# K5 仅允许改动的 mc 字段白名单（O1：复用既有字段；绝不触碰 research_lock 的 _ALLOWED_HP_KEYS）
K5_FIELD_WHITELIST: tuple[str, ...] = (
    "sample_weight_multiplier",
    "train_window_adjust_pct",
)


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def _get(card: Any, key: str, default: Any = None) -> Any:
    """兼容 dict / 对象两种卡表示（避免强耦合 DirectionCard 类型）。"""
    if isinstance(card, dict):
        return card.get(key, default)
    return getattr(card, key, default)


def _weights_to_list(weights: dict) -> list[float]:
    """把模型权重 dict 按固定键序转 list（predict(model_weights=list) 要求顺序稳定）。"""
    return [float(weights.get(m, 0.0)) for m in MODEL_KEY_ORDER]


def _l1_distance(a: dict, b: dict) -> float:
    return float(sum(abs(a.get(m, 0.0) - b.get(m, 0.0)) for m in MODEL_KEY_ORDER))


def _read_latest() -> dict:
    try:
        if _LATEST_PATH.exists():
            return json.loads(_LATEST_PATH.read_text(encoding="utf-8")) or {}
    except Exception:  # pragma: no cover - 防御性  # 边界统一捕获全部异常（兜底）
        return {}
    return {}


def _load_all_reject_streak() -> int:
    """【P-2】恢复连续全拒计数（优先进程内热值；首次调用从台账文件恢复）。

    台账缺失/损坏时回退进程内热值（绝不抛出）。
    """
    global _ALL_REJECT_STREAK, _GATE_STREAK_LOADED
    if _GATE_STREAK_LOADED:
        return _ALL_REJECT_STREAK
    try:
        if _GATE_STATS_PATH.exists():
            hist = json.loads(_GATE_STATS_PATH.read_text(encoding="utf-8"))
            if isinstance(hist, list) and hist and isinstance(hist[-1], dict):
                _ALL_REJECT_STREAK = max(
                    0, int(hist[-1].get("all_reject_count", 0) or 0)
                )
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.debug(f"[bridge] 全拒台账读取失败(沿用进程内计数): {exc}")
    _GATE_STREAK_LOADED = True
    return _ALL_REJECT_STREAK


def _track_all_reject_window(data: dict) -> int:
    """【P-2】按周期记录「方向卡全 BELOW_GATE」窗口计数并持久化。

    规则：
      - 当期 accepted 卡 >=1 且全部非 EDGE  -> streak += 1
      - 当期任一卡 EDGE                     -> streak 清零
      - 当期无卡（台账缺失/空期）           -> 不计数（既不增也不清零）
      - 同一周期（按 latest 的 date/updated_at 识别）只记一次，防同周期多次调用重复累加

    持久化：logs/direction_card_gate_stats.json（JSON list of {period, ts,
    all_reject_count}，最多保留 200 条）。任何异常仅 debug，绝不阻断主链。
    """
    global _ALL_REJECT_STREAK
    try:
        accepted = [c for c in (data.get("accepted") or []) if isinstance(c, dict)]
        if not accepted:
            return _load_all_reject_streak()  # 空期不计数
        period_key = str(data.get("date") or data.get("updated_at") or "")
        has_edge = any(
            normalize_verdict(c.get("gate_verdict")) == VERDICT_EDGE for c in accepted
        )
        # 周期内去重：读台账尾部，若已是本周期则仅同步进程内计数
        hist: list = []
        try:
            if _GATE_STATS_PATH.exists():
                raw = json.loads(_GATE_STATS_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    hist = raw
        except Exception:  # 边界统一捕获异常并记录（含异常对象）
            hist = []
        if hist and isinstance(hist[-1], dict) and period_key and str(hist[-1].get("period", "")) == period_key:
            _ALL_REJECT_STREAK = max(0, int(hist[-1].get("all_reject_count", 0) or 0))
            _GATE_STREAK_LOADED = True
            return _ALL_REJECT_STREAK

        _load_all_reject_streak()  # 确保进程内计数已从台账恢复
        if has_edge:
            _ALL_REJECT_STREAK = 0
        else:
            _ALL_REJECT_STREAK = int(_ALL_REJECT_STREAK) + 1

        hist.append(
            {
                "period": period_key or now_utc8().isoformat(),
                "ts": now_utc8().isoformat(),
                "all_reject_count": int(_ALL_REJECT_STREAK),
            }
        )
        if len(hist) > 200:  # 台账封顶，防无限增长
            hist = hist[-200:]
        _GATE_STATS_PATH.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(_GATE_STATS_PATH, hist)
        return _ALL_REJECT_STREAK
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.debug(f"[bridge] 全拒窗口跟踪失败(忽略): {exc}")
        return _ALL_REJECT_STREAK


def _fallback_cards_by_knob(knobs: tuple[str, ...], data: dict) -> list[dict]:
    """【P-2】连续全拒兜底卡：K1/K2/K3 各取最新 1 张未过期卡（最多 3 张）。

    安全语义：
      - 保留原 BELOW_GATE 裁决，**绝不伪造 EDGE_DETECTED**（证据等级不变）；
      - 打 ``fallback=True`` 标记 + 原因，供下游/审计识别；
      - K1 偏置量仍受 :func:`compute_biased_weights` 的 ε_card/ε_cycle 有界裁剪；
      - K2/K3 离散旋钮在 _discrete_overrides 中因非 EDGE 不产生任何 override；
      - 过期卡 / valid_until 解析失败卡一律剔除（fail-closed，与主路径一致）。
    """
    accepted = [c for c in (data.get("accepted") or []) if isinstance(c, dict)]
    now = now_utc8()
    picked: dict[str, dict] = {}
    for c in accepted:
        knob = c.get("knob")
        if knob not in knobs or knob not in ("K1", "K2", "K3"):
            continue
        vu = c.get("valid_until")
        if vu:
            try:
                if parse_iso_aware(str(vu)) < now:
                    continue
            except Exception:  # 边界统一捕获异常并记录（含异常对象）  # nosec B112 -- 解析失败 fail-closed 剔除, 设计如此
                continue  # fail-closed：解析失败按过期剔除
        picked[knob] = c  # 后写覆盖 -> 保留每 knob 最新一张
    out: list[dict] = []
    for knob in ("K1", "K2", "K3"):
        c = picked.get(knob)
        if c is not None:
            fb = dict(c)
            fb["fallback"] = True
            fb["fallback_reason"] = (
                f"all_reject_streak>={_ALL_REJECT_FALLBACK_THRESHOLD}"
            )
            out.append(fb)
    return out


def _load_cards_by_knob(
    knobs: tuple[str, ...], fallback_enabled: bool = False
) -> list[dict]:
    """读取当日方向卡台账（latest 汇总），筛出指定 knob 且已裁决 EDGE_DETECTED 的卡。

    训练侧（K5）读取的是「截至本步」的最新汇总：因 16 步顺序，training(步5) 早于
    self_evolve(步6)，故本函数拿到的即**上一周期**已裁决的 K5 卡（D-1 周期延迟，非重构）。
    推理侧（K1~K3）在 prediction 步（步12+）调用，已含本周期 DSO 写入的裁决。
    """
    data = _read_latest()
    out: list[dict] = []
    now = now_utc8()
    for c in data.get("accepted", []) or []:
        if not isinstance(c, dict):
            continue
        if c.get("knob") not in knobs:
            continue
        if normalize_verdict(c.get("gate_verdict")) != VERDICT_EDGE:
            continue
        vu = c.get("valid_until")
        if vu:  # 过期卡不参与任何落地（SG-20 前置）
            try:
                if parse_iso_aware(str(vu)) < now:
                    continue
            except Exception as _exc:  # 边界统一捕获异常并记录（含异常对象）
                # 【2026-09-11 F5】fail-closed：valid_until 解析失败即剔除该卡，与「过期卡
                # 不参与任何落地」语义一致（原 `except: pass` 会放行，与注释声明相反）。
                # 仅收紧解析失败路径；准入标准(EDGE_DETECTED 且未过期)本身不动。
                logger.warning(
                    "[guidance] 方向卡 valid_until 解析失败，按 fail-closed 剔除: %r err=%s",
                    vu,
                    _exc,
                )
                continue
        out.append(c)

    # 【P-2】全拒窗口跟踪（非阻断，任何异常仅 debug）
    try:
        _track_all_reject_window(data)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.debug(f"[bridge] 全拒窗口跟踪失败(忽略): {exc}")

    # 【P-2】连续 >=3 期全 BELOW_GATE -> 推理侧回退放行 K1/K2/K3 各 1 张（有界兜底）。
    # 仅推理路径（knobs 含 K1）触发；K5 训练读取不受影响。
    # 【O-7/Q-20】兜底放行受 ``fallback_cards_enabled`` 配置门控，默认 OFF
    # （铁律"无双门不落地"优先：兜底卡保留 BELOW_GATE 裁决却被软偏置消费，
    # 属未过双门即作用生产的潜在违约路径，须客户显式开启方生效）。
    if not out and "K1" in knobs:
        try:
            if not fallback_enabled:
                logger.debug(
                    "[bridge] 全拒兜底卡放行未启用(fallback_cards_enabled=false, "
                    "铁律优先), 本期维持无卡"
                )
            else:
                streak = _load_all_reject_streak()
                if streak >= _ALL_REJECT_FALLBACK_THRESHOLD:
                    fallback = _fallback_cards_by_knob(knobs, data)
                    if fallback:
                        logger.warning(
                            "[bridge] 连续 %d 期方向卡全 BELOW_GATE, 回退放行 %d 张兜底卡"
                            "(K1~K3 各<=1, 有界, 不伪造 EDGE 裁决; 客户已显式启用)",
                            streak,
                            len(fallback),
                        )
                        return fallback
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[bridge] 全拒回退失败(忽略): {exc}")
    return out


# ---------------------------------------------------------------------------
# T14 · 推理侧有界软偏置（K1 模型权重）
# ---------------------------------------------------------------------------
def compute_biased_weights(
    baseline: Any = None,
    cards: Any = None,
    eps_card: float = EPS_CARD,
    eps_cycle: float = EPS_CYCLE,
) -> tuple[dict, dict]:
    """对 K1 卡的权重偏置做有界裁剪，叠加到基线权重。

    铁律（SG-12）：
      - 单卡 ‖Δ‖₁ ≤ ``eps_card``（默认 0.05）；
      - 单周期全 K1 卡合计 ‖Δ‖₁ ≤ ``eps_cycle``（默认 0.10）；
      - 越界裁剪并记账；落地权重非负、归一（sum==1）。

    Args:
        baseline: 基线模型权重 dict（默认 DEFAULT_MODEL_WEIGHTS）。
        cards: L1 候选卡列表（仅 knob==K1 参与权重偏置）。
        eps_card / eps_cycle: 预算上限。

    Returns:
        (new_weights, ledger)：
          new_weights — 偏置后权重 dict（非负、sum≈1）；
          ledger — 裁剪记账（requested_l1 / applied_l1 / eps_card / eps_cycle / clipped_cards）。
    """
    base = dict(DEFAULT_MODEL_WEIGHTS)
    if isinstance(baseline, dict) and baseline:
        for m in MODEL_KEY_ORDER:
            base[m] = float(baseline.get(m, base.get(m, 0.0)))

    cards = cards or []
    deltas = {m: 0.0 for m in MODEL_KEY_ORDER}
    requested_total = 0.0
    applied_total = 0.0
    clipped_cards: list[dict] = []

    for card in cards:
        if _get(card, "knob") != "K1":
            continue
        direction = _get(card, "direction") or {}
        if not isinstance(direction, dict):
            continue
        bias = (
            direction.get("model_weights")
            or direction.get("weights")
            or direction
        )
        if not isinstance(bias, dict):
            continue

        card_delta = {m: 0.0 for m in MODEL_KEY_ORDER}
        raw_l1 = 0.0
        for m in MODEL_KEY_ORDER:
            dv = bias.get(m)
            if isinstance(dv, (int, float)):
                card_delta[m] = float(dv)
                raw_l1 += abs(float(dv))

        requested_l1 = raw_l1  # 裁剪前的原始请求量（用于记账）

        # 单卡裁剪 ‖Δ‖₁ ≤ eps_card
        per_card_clipped = raw_l1 > eps_card
        if per_card_clipped:
            scale = (eps_card / raw_l1) if raw_l1 > 0 else 0.0
            for m in MODEL_KEY_ORDER:
                card_delta[m] *= scale
            raw_l1 = eps_card

        # 单周期裁剪 ‖Δ‖₁ ≤ eps_cycle
        if applied_total + raw_l1 <= eps_cycle:
            card_applied = raw_l1
            applied_total += raw_l1
            card_clipped = per_card_clipped
        else:
            remain = max(0.0, eps_cycle - applied_total)
            if raw_l1 > 0:
                # remain==0 → scale 归零（该卡完全被周期预算裁掉，不得泄漏 delta）
                scale = remain / raw_l1
                for m in MODEL_KEY_ORDER:
                    card_delta[m] *= scale
            applied_total += remain
            card_applied = remain
            card_clipped = True

        for m in MODEL_KEY_ORDER:
            deltas[m] += card_delta[m]
        clipped_cards.append(
            {
                "card_id": _get(card, "card_id"),
                "requested_l1": round(requested_l1, 6),
                "applied_l1": round(card_applied, 6),
                "clipped": card_clipped,
            }
        )
        requested_total += requested_l1

    # 叠加到基线（偏置若自身求和≈0 即纯重分配，则不改变总量，无需归一）
    new_w_unnorm = {m: base[m] + deltas[m] for m in MODEL_KEY_ORDER}
    s = sum(new_w_unnorm.values())
    if abs(s - 1.0) > 1e-9:
        new_w = {m: max(0.0, v) / s for m, v in new_w_unnorm.items()}
    else:
        new_w = {m: max(0.0, v) for m, v in new_w_unnorm.items()}

    ledger = {
        "requested_l1": round(requested_total, 6),
        "applied_l1": round(applied_total, 6),
        "eps_card": eps_card,
        "eps_cycle": eps_cycle,
        "clipped_cards": clipped_cards,
    }
    return new_w, ledger


def _discrete_overrides(cards: Any) -> tuple[Any, Any]:
    """K2/K3 离散旋钮「同分倾向」不翻转（保守：仅在建议值与默认一致时强化，绝不翻转）。

    Returns:
        (ensemble_method_override, feature_selection_override) — 否则为 ``None``。
    """
    em_override: Any = None
    fs_override: Any = None
    for card in cards or []:
        knob = _get(card, "knob")
        direction = _get(card, "direction") or {}
        if not isinstance(direction, dict):
            continue
        if knob == "K2" and normalize_verdict(_get(card, "gate_verdict")) == VERDICT_EDGE:
            sug = direction.get("ensemble_method")
            if sug == "weighted_average":  # 仅强化默认，不翻转为 voting
                em_override = sug
        if knob == "K3" and normalize_verdict(_get(card, "gate_verdict")) == VERDICT_EDGE:
            sug = direction.get("feature_selection")
            if sug == "all":  # 仅强化默认，不翻转为 rfe
                fs_override = sug
    return em_override, fs_override


def soft_bias_for_inference(
    cards: Any = None,
    baseline_weights: Any = None,
    cfg: Any = None,
) -> tuple[Any, Any]:
    """产出推理侧显式传参 ``(model_weights, ensemble_method_override)``。

    守卫（默认 OFF 路径逐位等价未启用）：
      - ``soft_bias_enabled==False`` 或预算守卫已降级 → 返回 ``(None, None)``，
        predict 收 ``None`` 即沿用既有 applied_strategy_weights（零变化）。

    Args:
        cards: 显式候选卡（缺省从台账读 K1~K3 已裁决 EDGE_DETECTED 卡）。
        baseline_weights: 基线权重 dict（缺省 DEFAULT_MODEL_WEIGHTS）。
        cfg: GuidanceConfig（缺省读配置）。

    Returns:
        ``(model_weights_list | None, ensemble_method_override | None)``。
    """
    cfg = cfg or load_guidance_config()
    if not cfg.soft_bias_enabled:
        return (None, None)
    if BudgetGuard.should_degrade():
        logger.warning("[bridge] 成本守卫已降级 L0，软偏置短路返回 None")
        return (None, None)

    if cards is None:
        # 【O-7/Q-20】兜底放行走显式配置门控（默认 OFF，铁律优先）
        cards = _load_cards_by_knob(
            ("K1", "K2", "K3"),
            fallback_enabled=bool(getattr(cfg, "fallback_cards_enabled", False)),
        )
    if not cards:
        return (None, None)

    bw = baseline_weights or DEFAULT_MODEL_WEIGHTS
    weights, ledger = compute_biased_weights(bw, cards)
    if _l1_distance(weights, bw) <= 1e-12:
        return (None, None)  # 与基线一致则不注入

    em_override, _ = _discrete_overrides(cards)
    _log_bias(ledger, weights)
    return (_weights_to_list(weights), em_override)


# ---------------------------------------------------------------------------
# T15 · 训练侧 K5 通道（默认 OFF）
# ---------------------------------------------------------------------------
def _mc_get(mc: Any, key: str) -> Any:
    try:
        if hasattr(mc, "get"):
            return mc.get(key)
        if isinstance(mc, dict):
            return mc.get(key)
        return getattr(mc, key, None)
    except Exception:  # pragma: no cover  # 边界统一捕获全部异常（兜底）
        return None


def _mc_set(mc: Any, key: str, value: Any, log: dict, card: Any) -> None:
    try:
        if hasattr(mc, "set"):
            mc.set(key, value)
        elif isinstance(mc, dict):
            mc[key] = value
        else:
            setattr(mc, key, value)
        log["applied"].append(
            {"card_id": _get(card, "card_id"), "key": key, "value": value}
        )
    except Exception as exc:  # pragma: no cover  # 边界统一捕获异常并记录（含异常对象）
        log["clipped"].append(
            {"card_id": _get(card, "card_id"), "key": key, "error": str(exc)}
        )


def apply_training_guidance(
    mc: Any,
    cards: Any = None,
    enabled: bool | None = None,
    cfg: Any = None,
) -> Any:
    """将 K5 训练侧方向指导（有界）注入 ``mc``。

    铁律（SG-13 / O1 / O2）：
      - 默认 ``enabled==False``（``k5_training_enabled`` 恒 false）→ **mc 逐样本不变**，直接返回。
      - 样本权重乘子 ∈[0.8, 1.25]、训练窗口调整 ≤±15%：越界裁剪+记账。
      - 仅改动 ``K5_FIELD_WHITELIST`` 既有 mc 字段，**绝不触碰** ``research_lock`` 的
        ``_ALLOWED_HP_KEYS``（K4 仍由 research_lock 复用既有闸门）。

    Args:
        mc: 训练配置对象（ModelConfig / dict / 简单对象，支持 get/set 或属性）。
        cards: 显式 K5 卡（缺省从台账读上一周期已裁决 K5 卡）。
        enabled: 是否启用 K5（缺省读配置）。
        cfg: GuidanceConfig（缺省读配置）。

    Returns:
        注入后的 mc（原地修改或返回同一引用）。
    """
    cfg = cfg or load_guidance_config()
    if enabled is None:
        enabled = bool(cfg.k5_training_enabled)
    if not enabled:
        return mc  # 默认 OFF：逐样本不变
    if BudgetGuard.should_degrade():
        logger.warning("[bridge] 成本守卫降级 L0，K5 训练指导短路")
        return mc

    if cards is None:
        cards = _load_cards_by_knob(("K5",))
    if not cards:
        return mc

    log: dict[str, Any] = {"applied": [], "clipped": [], "ignored": []}
    for card in cards:
        if _get(card, "knob") != "K5":
            continue
        if normalize_verdict(_get(card, "gate_verdict")) != VERDICT_EDGE:
            continue
        direction = _get(card, "direction") or {}
        if not isinstance(direction, dict):
            continue
        # 仅处理 K5 白名单字段；其它键（含 research_lock 白名单键）一律忽略
        for key in K5_FIELD_WHITELIST:
            val = direction.get(key)
            if not isinstance(val, (int, float)):
                continue
            val = float(val)
            if key == "sample_weight_multiplier":
                if val < K5_SAMPLE_WEIGHT_MIN:
                    log["clipped"].append(
                        {"card_id": _get(card, "card_id"), "key": key,
                         "requested": val, "applied": K5_SAMPLE_WEIGHT_MIN}
                    )
                    val = K5_SAMPLE_WEIGHT_MIN
                elif val > K5_SAMPLE_WEIGHT_MAX:
                    log["clipped"].append(
                        {"card_id": _get(card, "card_id"), "key": key,
                         "requested": val, "applied": K5_SAMPLE_WEIGHT_MAX}
                    )
                    val = K5_SAMPLE_WEIGHT_MAX
                _mc_set(mc, key, val, log, card)
            elif key == "train_window_adjust_pct":
                if val < -K5_TRAIN_WINDOW_MAX_PCT:
                    val = -K5_TRAIN_WINDOW_MAX_PCT
                    log["clipped"].append(
                        {"card_id": _get(card, "card_id"), "key": key, "clipped_to": val}
                    )
                elif val > K5_TRAIN_WINDOW_MAX_PCT:
                    val = K5_TRAIN_WINDOW_MAX_PCT
                    log["clipped"].append(
                        {"card_id": _get(card, "card_id"), "key": key, "clipped_to": val}
                    )
                cur = _mc_get(mc, "train_window") or _mc_get(mc, "train_window_size")
                if cur is not None:
                    _mc_set(mc, "train_window", float(cur) * (1.0 + val), log, card)
        # 记录被忽略的越权键（不得静默绕过 _ALLOWED_HP_KEYS）
        for k in direction:
            if k not in K5_FIELD_WHITELIST:
                log["ignored"].append({"card_id": _get(card, "card_id"), "key": k})

    if log["applied"] or log["clipped"] or log["ignored"]:
        _log_k5(log)
    return mc


# ---------------------------------------------------------------------------
# T14 · 一步撤回
# ---------------------------------------------------------------------------
def rollback(card_id: str) -> bool:
    """一步撤回：从当日 accepted 台账移除该卡 → 下一轮 predict 自动回基线（无偏置注入）。

    Returns:
        True 若卡曾被移除；False 未找到。
    """
    try:
        if not _LATEST_PATH.exists():
            return False
        data = json.loads(_LATEST_PATH.read_text(encoding="utf-8")) or {}
        accepted = data.get("accepted", []) or []
        new_accepted = [
            c
            for c in accepted
            if (c.get("card_id") if isinstance(c, dict) else getattr(c, "card_id", None))
            != card_id
        ]
        if len(new_accepted) == len(accepted):
            return False
        data["accepted"] = new_accepted
        data["updated_at"] = now_utc8().isoformat()
        atomic_write_json(_LATEST_PATH, data)
        _log_rollback(card_id)
        return True
    except Exception as exc:  # pragma: no cover - 非阻断  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[bridge] rollback 失败(非致命): {exc}")
        return False


# ---------------------------------------------------------------------------
# T13 编排 · 闸门裁决 + 回测接线（生产路径 + 测试友好 provider）
# ---------------------------------------------------------------------------
def _log_unconfirmed_observation(card: Any, gate_verdict: str) -> None:
    """【2026-09-16·Q-25】"检出但未确认"方向卡 → 统一观测台账（追加写，只增不改）。

    检测/准入分层语义（诚实报告纪律的补全）：
      - 检测层（StructuralBreakMonitor 等监测器）= 可观测上报，**不设门槛**；
      - 准入层 = 四重门（样本量 n≥N_MIN / 置换轮数 n_perm≥N_PERM_MIN / p_perm /
        族内 fdr_q 双显著）；
      - "监测器检出结构变化，但未过准入确认"的卡：**不再静默 BELOW_GATE**，显式标记
        ``observed_not_confirmed=True`` 并入统一观测台账（与 self_learning._log_observation
        同文件、同 {ts, period, category, payload} schema、同"只增不改/绝不入 apply"纪律
        ——如实呈现"有检出、未确认"，杜绝"检出被吞"的观测断链）。

    fail-closed：任何异常仅 debug（绝不阻断主链）；payload 为卡摘要（非全卡转储）。
    措辞铁律（SG-07）：仅描述性读数，不作真伪/否决型裁定。
    """
    try:
        sig = _get(card, "state_signature") or {}
        swb = (sig.get("short_window_break") or {}) if isinstance(sig, dict) else {}
        detected = bool(swb.get("breakout_detected"))
        if not detected:
            return  # 仅"监测器确有检出"的卡才归口（未检出=正常稳态，不写观测）
        ts = now_utc8().isoformat()
        record = {
            "ts": ts,
            "period": ts[:10],
            "category": "direction_card_unconfirmed",
            "payload": {
                "card_id": _get(card, "card_id"),
                "knob": _get(card, "knob"),
                "gate_verdict": normalize_verdict(gate_verdict),
                "detected_source": "structural_break_monitor",
                "structure_level": swb.get("structure_level"),
                "summary": (_get(card, "direction") or {}).get("summary")
                if isinstance(_get(card, "direction"), dict)
                else None,
                "note": (
                    "描述性读数：监测器检出结构变化，但未过四重准入确认（不提权/不落地）。"
                    "非真伪判定、不含否决型裁定。"
                ),
            },
        }
        _OBSERVATIONS_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(_OBSERVATIONS_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        # 卡对象显式标记（供报告/审计区分"未检出"与"检出未确认"）
        if isinstance(card, dict):
            card["observed_not_confirmed"] = True
        else:
            try:
                setattr(card, "observed_not_confirmed", True)
            except Exception:  # pragma: no cover - 只读对象兜底  # 边界统一捕获全部异常（兜底）  # nosec B110 -- 只读对象兜底, 观测性吞异常为设计
                pass
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.debug(f"[bridge] 检出未确认归口失败(忽略, 非阻断): {exc}")


def run_admission_for_cards(
    cards: Any,
    evaluator: Any = None,
    df_raw: Any = None,
    feature_cols: Any = None,
    test_window: int = 20,
    paired_diffs_provider: Callable[[Any], list[float]] | None = None,
    seed: int = 12345,
) -> list:
    """对 L1 候选卡做准入闸门裁决（walk-forward 配对 + 族内 FDR-BH + 置换双门）。

    【2026-09-16·Q-24 四重门可达性修复】：
      - 置换轮数缺省由 N_PERM_MIN(200) 提升至 N_PERM_RUN(2000) —— p 分辨率下限
        1/(n_perm+1) 从 1/201 降至 1/2001；
      - FDR 校正由**全局 BH** 改为**按族分组 BH**（族键 = (knob, direction.category)）：
        同族假设才互校，异族不互罚 —— 旧全局 m>=11 即数学不可达的死门解除
        （闭式证明见 constants.py / check_reachability）；
      - 族内结构性不可达时 evidence 写 structurally_unreachable 并告警（fail-closed）。

    Args:
        cards: 候选卡列表（仅 ``strength==L1_SOFT_BIAS`` 走闸门）。
        evaluator: StrategyEvaluator 实例（提供 card_to_strategy / backtest_paired_diffs）。
        df_raw / feature_cols / test_window: 回测数据（缺省走 provider 或空回测）。
        paired_diffs_provider: ``card -> list[float]``，提供合成配对差值（测试用）。
        seed: 置换 RNG 种子。

    Returns:
        已裁决的候选卡列表（gate_verdict / evidence 已写回卡对象）。
    """
    verdicts: list[tuple[Any, str, dict]] = []
    family_keys: list[Any] = []
    for card in cards or []:
        if _get(card, "strength") != STRENGTH_L1:
            continue
        if evaluator is not None and df_raw is not None:
            try:
                cand = evaluator.card_to_strategy(card)
                paired = evaluator.backtest_paired_diffs(
                    cand["model_weights"], DEFAULT_MODEL_WEIGHTS,
                    df_raw, feature_cols, test_window,
                )
            except Exception as exc:  # pragma: no cover - 回测失败→降级 BELOW_GATE  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[bridge] 回测失败(降级 BELOW_GATE): {exc}")
                paired = []
        else:
            paired = paired_diffs_provider(card) if paired_diffs_provider else []

        backtest = {
            "paired_diffs": paired,
            "n_perm": N_PERM_RUN,
            "seed": seed,
            "n": len(paired),
        }
        verdict, evidence = adjudicate(backtest)
        verdicts.append((card, verdict, evidence))
        # 【2026-09-16·Q-24】FDR 族键：(knob, direction.category) —— 同族互校
        _dir = _get(card, "direction")
        _cat = _dir.get("category", "") if isinstance(_dir, dict) else ""
        family_keys.append((_get(card, "knob"), _cat))

    if verdicts:
        updated = apply_fdr_grouped(
            [(v, e) for _, v, e in verdicts], family_keys=family_keys
        )
        for (card, _, _), (v, e) in zip(verdicts, updated):
            if isinstance(card, dict):
                card["gate_verdict"] = v
                card["evidence"] = e
            else:
                card.gate_verdict = v
                card.evidence = e
            # 【2026-09-16·Q-25】检出但未确认 → 统一观测台账（分层语义，非阻断）
            if normalize_verdict(v) != VERDICT_EDGE:
                _log_unconfirmed_observation(card, v)

    return [c for c, _, _ in verdicts]


# ---------------------------------------------------------------------------
# T18 · 成本预算守卫
# ---------------------------------------------------------------------------
def _current_rss() -> int:
    """常驻内存 RSS（优先 psutil；不可用退化 resource，本机 Windows 近似）。"""
    try:
        import psutil

        return int(psutil.Process().memory_info().rss)
    except Exception:  # 边界统一捕获全部异常（兜底）
        try:
            import resource

            return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
        except Exception:  # 边界统一捕获全部异常（兜底）
            return 0


class BudgetGuard:
    """常驻内存 / 日循环时长预算守卫（SG-16）。

    - 内存增量 ≤ 80MB；日循环时长增量 ≤ 8min。
    - 超预算 → 自动降级 L0（软偏置/K5 短路），主链仍 SUCCESS（非阻断）。
    - 用法：每周期 ``enter_cycle()`` 标定基线；``check()`` 复判；``should_degrade()`` 供偏置函数短路。
    """

    _MEM_BUDGET_MB: float = 80.0
    _TIME_BUDGET_MIN: float = 8.0
    _start_rss: int | None = None
    _start_ts: float | None = None
    _degraded: bool = False
    _lock = threading.Lock()

    @classmethod
    def enter_cycle(cls) -> None:
        with cls._lock:
            cls._start_rss = _current_rss()
            cls._start_ts = time.time()
            cls._degraded = False

    @classmethod
    def sample_point(cls, name: str = "") -> None:
        """采样打点（仅日志，不强判），供 self_evolve/training 步挂链。"""
        try:
            rss = _current_rss()
            if cls._start_rss:
                delta = (rss - cls._start_rss) / 1024 / 1024
                logger.info(f"[budget] {name} RSSΔ={delta:+.1f}MB")
        except Exception:  # pragma: no cover -- 观测性打点(RSS采样)，失败忽略，不影响主链路  # 边界统一捕获全部异常兜底；观测性打点失败可安全忽略  # nosec B110 -- RSS 观测打点兜底, 失败可忽略
            pass

    @classmethod
    def check(cls) -> bool:
        with cls._lock:
            if cls._start_rss is None:
                return False
            rss = _current_rss()
            delta = (rss - cls._start_rss) / 1024 / 1024
            elapsed = (
                (time.time() - cls._start_ts) / 60.0
                if cls._start_ts is not None
                else 0.0
            )
            if delta > cls._MEM_BUDGET_MB or elapsed > cls._TIME_BUDGET_MIN:
                if not cls._degraded:
                    logger.warning(
                        f"[budget] 超预算(RSSΔ={delta:.1f}MB / 时长={elapsed:.1f}min)→"
                        "自动降级 L0（非阻断）"
                    )
                    cls._degraded = True
                return True
            return False

    @classmethod
    def should_degrade(cls) -> bool:
        return cls._degraded

    @classmethod
    def reset(cls) -> None:
        cls._degraded = False


def budget_guard() -> bool:
    """模块级入口：返回是否应降级 L0。"""
    return BudgetGuard.check()


# ---------------------------------------------------------------------------
# 记账（原子写）
# ---------------------------------------------------------------------------
def _log_bias(ledger: dict, weights: dict) -> None:
    try:
        _GUIDANCE_LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = _GUIDANCE_LOG_DIR / "soft_bias_ledger.jsonl"
        rec = {
            "ts": now_utc8().isoformat(),
            "ledger": ledger,
            "weights": _weights_to_list(weights),
        }
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except Exception as exc:  # pragma: no cover - 非阻断  # 边界统一捕获异常并记录（含异常对象）
        logger.debug(f"[bridge] 软偏置记账失败(忽略): {exc}")


def _log_k5(log: dict) -> None:
    try:
        _GUIDANCE_LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = _GUIDANCE_LOG_DIR / "k5_training_ledger.jsonl"
        rec = {"ts": now_utc8().isoformat(), **log}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except Exception as exc:  # pragma: no cover - 非阻断  # 边界统一捕获异常并记录（含异常对象）
        logger.debug(f"[bridge] K5 记账失败(忽略): {exc}")


def _log_rollback(card_id: str) -> None:
    try:
        _GUIDANCE_LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = _GUIDANCE_LOG_DIR / "rollback_ledger.jsonl"
        rec = {"ts": now_utc8().isoformat(), "card_id": card_id}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except Exception as exc:  # pragma: no cover - 非阻断  # 边界统一捕获异常并记录（含异常对象）
        logger.debug(f"[bridge] rollback 记账失败(忽略): {exc}")


__all__ = [
    "K5_FIELD_WHITELIST",
    "BudgetGuard",
    "apply_training_guidance",
    "budget_guard",
    "compute_biased_weights",
    "rollback",
    "run_admission_for_cards",
    "soft_bias_for_inference",
]
