"""多窗口最优融合（每个任务周期）综合层。

客户诉求：各个测试窗口最优秀的模型各给出当期推理结果，最后进行综合。
口径：每个任务周期（非天级、非历史期）—— 5 窗口各选当期最优策略 →
各策略在当期 predict → 把多个"各窗口最优模型在当期推理结果"做结果级综合。

综合层同时产出两套（用户拍板"两个都做"）：
  A. vote_topk  —— Top-k 加权投票版（票权 = 各窗口 Top-8 命中率）
  B. prob_avg   —— 概率加权平均版（各策略 fused_probs 按窗口命中率加权平均 → Top-8）

"最终用哪一套"由智能自学习决策（self_learning 的 fusion_action 建议 →
logs/fusion_policy.json）。本模块默认影子运行：不覆盖 final_prediction.json，
仅落盘 + 供报告并排；经 phase2_ab_gate A/B 验证后才允许驱动生产。

守纪律：
  - 不持有 predictor 实例的热状态，每次 fuse 调用都是"apply 策略 → predict → 还原"的瞬时操作；
  - 不修改生产主路径数值；
  - 22:00 新周期加载本模块字节码生效。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import numpy as np

from src.core.utils.time_utils import now_utc8

logger = logging.getLogger("PL5.src.core.fusion.window_winners_fusion")

# ── 路径 ──────────────────────────────────────────────────────────────
_ROOT = Path(__file__).resolve().parent.parent.parent.parent
_LOGS = _ROOT / "logs"
_FUSION_STATE = _LOGS / "window_winners_fusion.json"
_FUSION_POLICY = _LOGS / "fusion_policy.json"
_SCHEDULER_CONFIG_PATH = _ROOT / "config" / "scheduler_config_v8.json"

POSITION_NAMES = ["wan", "qian", "bai", "shi", "ge"]
N_DIGITS = 10  # 每个位置 0-9


def is_promotion_enabled(config_path: Path | str | None = None) -> bool:
    """【P-5】读取 config/scheduler_config_v8.json -> fusion_action.promote_to_production。

    安全默认（缺省 False = 纯影子）：
      - 配置文件缺失 / 字段缺失 / JSON 损坏 / 结构异常 一律返回 False；
      - 仅管理员在 scheduler_config_v8.json 显式写 ``fusion_action.promote_to_production:
        true`` 才返回 True（允许融合策略提升生产）。
    """
    path = Path(config_path) if config_path else _SCHEDULER_CONFIG_PATH
    try:
        if not path.exists():
            return False
        cfg = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            return False
        fa = cfg.get("fusion_action")
        if not isinstance(fa, dict):
            return False
        return bool(fa.get("promote_to_production", False))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[融合] promote_to_production 读取失败, 按影子模式处理: {e}")
        return False


def load_fusion_policy() -> dict[str, Any]:
    """读取智能自学习产出的融合决策（logs/fusion_policy.json）。

    返回结构（自愈为默认 blend）：
      {"choice": "blend", "vote_weight": 0.5, "prob_weight": 0.5,
       "per_position": {...}, "applied_at": ..., "source_suggestion_id": ...}
    choice ∈ {vote_topk, prob_avg, per_position, blend}
    """
    default = {
        "choice": "blend",
        "vote_weight": 0.5,
        "prob_weight": 0.5,
        "per_position": {},
        "applied_at": None,
        "source_suggestion_id": None,
    }
    if not _FUSION_POLICY.exists():
        return default
    try:
        p = json.loads(_FUSION_POLICY.read_text(encoding="utf-8"))
        # 字段补全，避免消费方 KeyError
        for k, v in default.items():
            p.setdefault(k, v)
        if p.get("choice") not in ("vote_topk", "prob_avg", "per_position", "blend"):
            p["choice"] = "blend"
        return p
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[融合] fusion_policy 读取失败，回退默认 blend: {e}")
        return default


def _weighted_topk_vote(winner_results: list[dict[str, Any]], weights: list[float], k: int = 8) -> dict[str, list[int]]:
    """综合 A：对各策略当期 Top-k 集合做加权投票。

    winner_results[i] = {pos: top_k_list}
    weights[i]         = 该策略所属窗口的 Top-8 命中率（越高说话越重）
    每位置：把 k×len(strategies) 个候选数字按累计票数排序，取前 k。
    """
    out: dict[str, list[int]] = {}
    wsum = float(sum(weights)) or 1.0
    norm_w = [w / wsum for w in weights]
    for pos in POSITION_NAMES:
        votes = np.zeros(N_DIGITS, dtype=np.float64)
        for res, w in zip(winner_results, norm_w):
            tk = res.get(pos, {}).get("top_k") if isinstance(res.get(pos), dict) else res.get(pos)
            if not tk:
                continue
            for d in tk[:k]:
                if 0 <= int(d) < N_DIGITS:
                    votes[int(d)] += w
        order = np.argsort(-votes)
        out[pos] = [int(x) for x in order[:k]]
    return out


def _weighted_prob_avg(winner_results: list[dict[str, Any]], weights: list[float], k: int = 8) -> dict[str, Any]:
    """综合 B：对各策略当期 fused_probs（10 维）按窗口命中率加权平均 → Top-8。

    返回 {pos: {"top_k": [...], "probs": [...]}}，保留完整概率语义。
    """
    out: dict[str, Any] = {}
    wsum = float(sum(weights)) or 1.0
    norm_w = [w / wsum for w in weights]
    for pos in POSITION_NAMES:
        acc = np.zeros(N_DIGITS, dtype=np.float64)
        got = False
        for res, w in zip(winner_results, norm_w):
            probs = res.get(pos, {}).get("fused_probs") if isinstance(res.get(pos), dict) else None
            if probs is None or len(probs) != N_DIGITS:
                continue
            arr = np.asarray(probs, dtype=np.float64)
            s = arr.sum()
            if s > 0:
                arr = arr / s
            acc += w * arr
            got = True
        if not got:
            acc = np.ones(N_DIGITS, dtype=np.float64) / N_DIGITS  # 无有效概率 → 均匀
        order = np.argsort(-acc)
        out[pos] = {
            "top_k": [int(x) for x in order[:k]],
            "probs": [float(x) for x in acc],
        }
    return out


def _consume_policy(
    vote_topk: dict[str, list[int]],
    prob_avg: dict[str, Any],
    policy: dict[str, Any],
    k: int = 8,
    promote_to_production: bool | None = None,
):
    """按自学习决策融合两套结果，产出最终综合预测（默认 blend 影子）。

    【P-5】影子门控：``promote_to_production`` 缺省读
    ``config/scheduler_config_v8.json -> fusion_action.promote_to_production``
    （缺省/缺失/损坏一律 False）。为 False（默认）时本策略**仅影子消费**——
    只影响影子展示结果（logs/window_winners_fusion.json），绝不写/覆盖生产融合
    权重，且剥离策略文件里任何提权标记（防策略文件自身走私提权语义）；
    为 True（管理员显式开启）才允许提权语义。

    返回 (final_top_k_by_pos: Dict[str,List[int]], decision_label: str)
    """
    if promote_to_production is None:
        promote_to_production = is_promotion_enabled()
    policy = policy or {}
    if not promote_to_production:
        # 影子模式：就地剥离任何提权标记（policy 由 load_fusion_policy 每次新建，
        # 就地剥离安全），防策略文件自身走私提权语义被任何消费方读到。
        policy.pop("promote_to_production", None)
        policy.pop("promote", None)

    choice = policy.get("choice", "blend")
    per_pos = policy.get("per_position") or {}
    vw = float(policy.get("vote_weight", 0.5))
    pw = float(policy.get("prob_weight", 0.5))

    if choice == "vote_topk":
        return {p: vote_topk[p] for p in POSITION_NAMES}, "vote_topk"
    if choice == "prob_avg":
        return {p: prob_avg[p]["top_k"] for p in POSITION_NAMES}, "prob_avg"
    if choice == "per_position":
        final = {}
        for p in POSITION_NAMES:
            sub = (per_pos.get(p) or "blend")
            if sub == "vote_topk":
                final[p] = vote_topk[p]
            elif sub == "prob_avg":
                final[p] = prob_avg[p]["top_k"]
            else:
                final[p] = _blend_one(vote_topk[p], prob_avg[p]["top_k"], vw, pw, k)
        return final, "per_position"
    # blend（默认）
    final = {}
    for p in POSITION_NAMES:
        final[p] = _blend_one(vote_topk[p], prob_avg[p]["top_k"], vw, pw, k)
    return final, "blend"


def _blend_one(vote_tk: list[int], prob_tk: list[int], vw: float, pw: float, k: int) -> list[int]:
    """单位置 blend：以 prob_avg 的概率排名为基准，用 vote_topk 的票数做加权重排。

    简化稳健实现：两集合并集，按 (vote 命中?vw:0) + (prob 排名分*pw) 排序取前 k。
    保证两套结果都参与，不丢信息。
    """
    cand = list(dict.fromkeys(vote_tk + prob_tk))  # 去重保序
    score = {}
    prob_rank = {d: i for i, d in enumerate(prob_tk)}
    for d in cand:
        s = 0.0
        if d in vote_tk:
            s += vw
        if d in prob_tk:
            s += pw * (1.0 - 0.1 * prob_rank.get(d, len(prob_tk)))
        score[d] = s
    order = sorted(cand, key=lambda d: -score[d])
    return order[:k]


def fuse_current_period(
    predictor: Any,
    per_window_winner: dict[Any, str],
    current_features: np.ndarray | None = None,
    recent_original_data: dict[str, np.ndarray] | None = None,
    window_top8: dict[Any, float] | None = None,
    k: int = 8,
) -> dict[str, Any]:
    """对每个任务周期，用各窗口当期最优策略在当期推理并综合。

    参数：
        predictor           生产预测器（EnhancedPL5Predictor 实例）
        per_window_winner  {window: 赢家策略名}（来自 _select_strategy_cross_window）
        current_features   当期特征向量（与 predict 接口一致）
        recent_original_data 当期近原始序列（防泄漏，仅用 target 之前）
        window_top8         {window: 该窗口 Top-8 命中率}（用于票权；缺则回退均匀）
        k                  Top-k 大小

    返回落盘结构（同时写 logs/window_winners_fusion.json）：
        {
          "period": ...,
          "winners": {window: name},
          "vote_topk": {pos: [...]},
          "prob_avg":  {pos: {"top_k":[...], "probs":[...]} },
          "decision":  {choice, final_top_k: {pos:[...]}},
          "policy_source": ...,
          "timestamp": ...,
        }
    纯影子：不修改 predictor 生产状态（调用前快照权重，调用后还原）。
    """
    from src.core.strategy_evaluator import StrategyEvaluator

    try:
        strategies = StrategyEvaluator().define_strategies()
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[融合] define_strategies 失败，跳过综合: {e}")
        return {"success": False, "error": str(e)}

    # 去重赢家策略（多个窗口可能选同一策略）
    unique_winners = list(dict.fromkeys(per_window_winner.values()))
    if not unique_winners:
        return {"success": False, "error": "无有效窗口赢家"}

    # 票权：各策略所属窗口的 top8 命中率之和（同策略多窗口累加）
    weights: list[float] = []
    winner_results: list[dict[str, Any]] = []

    # ── 快照 predictor 当前策略权重，调用后还原（不污染生产） ──
    saved = _snapshot_predictor(predictor)

    try:
        for name in unique_winners:
            cfg = strategies.get(name)
            if not cfg:
                logger.warning(f"[融合] 未知策略 {name!r}，跳过")
                continue
            try:
                predictor.apply_strategy_weights(
                    cfg.get("model_weights"),
                    ensemble_method=cfg.get("ensemble_method"),
                    feature_selection=cfg.get("feature_selection"),
                )
                preds = predictor.predict(
                    features=current_features,
                    recent_original_data=recent_original_data,
                    top_k=k,
                    use_rl=False,
                    use_uncertainty=False,
                )
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[融合] 策略 {name!r} 当期推理失败，跳过: {e}")
                continue

            # 抽取每个位置的 top_k + fused_probs
            per_pos: dict[str, Any] = {}
            for pos in POSITION_NAMES:
                pp = preds.get(pos, {})
                per_pos[pos] = {
                    "top_k": pp.get("top_k", [])[:k],
                    "fused_probs": pp.get("fused_probs"),
                }
            winner_results.append(per_pos)

            # 票权：该策略所赢窗口的 top8 之和
            w = 0.0
            for w_key, w_name in per_window_winner.items():
                if w_name == name and window_top8 and w_key in window_top8:
                    w += float(window_top8[w_key])
            weights.append(w if w > 0 else 1.0)  # 缺命中率时回退等权

        if not winner_results:
            return {"success": False, "error": "所有赢家策略当期推理均失败"}
    finally:
        _restore_predictor(predictor, saved)

    # ── 两套综合 ──
    vote_topk = _weighted_topk_vote(winner_results, weights, k)
    prob_avg = _weighted_prob_avg(winner_results, weights, k)

    # ── 自学习决策消费 ──
    # 【P-5】影子门控：promote_to_production 缺省 False → 策略仅影子消费，
    # 结果只落盘 window_winners_fusion.json（影子文件），绝不写/覆盖生产融合权重。
    promote = is_promotion_enabled()
    policy = load_fusion_policy()
    final_top_k, decision_label = _consume_policy(
        vote_topk, prob_avg, policy, k, promote_to_production=promote
    )
    if not promote:
        logger.info(
            "[融合] 影子模式(promote_to_production=false): 决策仅落盘展示, 不落生产"
        )

    result = {
        "success": True,
        "period": None,
        "winners": {str(w): n for w, n in per_window_winner.items()},
        "vote_topk": vote_topk,
        "prob_avg": prob_avg,
        "decision": {
            "choice": policy.get("choice"),
            "label": decision_label,
            "final_top_k": final_top_k,
        },
        "policy_source": policy.get("source_suggestion_id"),
        "shadow_only": not promote,
        "promote_to_production": promote,
        "n_winners": len(unique_winners),
        "timestamp": now_utc8().isoformat(),
    }

    # ── 落盘（影子，不覆盖 final_prediction.json） ──
    try:
        _LOGS.mkdir(parents=True, exist_ok=True)
        _FUSION_STATE.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        logger.info(
            f"[融合] 多窗口最优综合完成: 赢家={unique_winners}, "
            f"决策={decision_label}, 落盘 {_FUSION_STATE.name}"
        )
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[融合] 落盘失败: {e}")

    return result


# ── predictor 快照/还原（瞬时操作，不污染生产状态） ──
# 【O-42 · 2026-10-07 修复】
# 原快照取 `model_weights` / `feature_selection` —— EnhancedPredictor 上**不存在**这两个属性
# （真名 `_strategy_weights` / `feature_selection_method`，见 enhanced_predictor.py:1168/1186），
# getattr 恒返回 None ⇒ 还原时 apply_strategy_weights(None, ...) 走 else 分支把
# `_strategy_weights` 置 None（enhanced_predictor.py:4291，不打「已应用策略权重」日志），
# ⇒ final_prediction 主推理回落默认动态权重，与 pre_sale 口径不一致 ⇒ C5 自检 0/5。
# 实证：本轮日志 L322384 只打 ensemble_method、无权重行，正是该分支。
# ⚠️ 与 enhanced_predictor.py:4249 的 order 逐一对应；改模型清单必须同步（有回归锁）。
_STRATEGY_WEIGHT_ORDER = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")


def _snapshot_predictor(predictor: Any) -> dict[str, Any]:
    """快照 predictor 的策略态。

    ⛔ 只取**真实存在**的属性：EnhancedPredictor 无 ``model_weights`` / ``feature_selection``，
    误取会静默得到 None 并在还原时清空策略权重（O-42）。
    """
    try:
        sw = getattr(predictor, "_strategy_weights", None)
        return {
            "_strategy_weights": None if sw is None else np.asarray(sw, dtype=float).copy(),
            "ensemble_method": getattr(predictor, "ensemble_method", None),
            "feature_selection_method": getattr(predictor, "feature_selection_method", None),
        }
    except Exception:  # 边界统一捕获全部异常（兜底）
        return {}


def _restore_predictor(predictor: Any, saved: dict[str, Any]) -> None:
    """还原 predictor 策略态（O-42）。

    以 ``_strategy_weights`` 为还原真源；快照为 None（本就无策略权重）时仍显式传 None，
    使其回到「动态权重」态，与快照前一致。
    """
    if not saved:
        return
    try:
        sw = saved.get("_strategy_weights")
        mw = None
        if sw is not None and len(sw) == len(_STRATEGY_WEIGHT_ORDER):
            mw = {m: float(w) for m, w in zip(_STRATEGY_WEIGHT_ORDER, sw)}
        predictor.apply_strategy_weights(
            mw,
            ensemble_method=saved.get("ensemble_method"),
            feature_selection=saved.get("feature_selection_method"),
        )
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[融合] 还原 predictor 策略权重失败: {e}")
        return
    # 双保险：apply_strategy_weights 对 None 不覆写集成/特征法字段，显式兜底还原
    try:
        em = saved.get("ensemble_method")
        fs = saved.get("feature_selection_method")
        if em is not None:
            predictor.ensemble_method = em
        if fs is not None:
            predictor.feature_selection_method = fs
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[融合] 还原 predictor 集成/特征法失败: {e}")
