"""
复盘 → 科研 桥接（LIVE · 纯证据链路）
======================================

把复盘平台产出的**三类产物**全部转换为科研候选假设，导出 review_hypotheses.json，
供 task_research_sweep 经四重门独立复核：

  1. 特征策略逻辑 (strategy_library.json 中 VALIDATED 的策略)
  2. 超参数 / 学习率 (review_hyperparam_proposals.json 中的提案，含 baseline_anchor)
  3. 知识图谱致用结论 (kg_attribution.json 的归因/决策审计，作为研究线索)

设计纪律
--------
  * 只搬运、不修饰、不升级：复盘已判的证据原样转为假设，绝不自己下结论。
  * 诚实留白：基线持平主导下若各类均无内容，导出 0 条，不伪造。
  * 由 continuous_review.orchestrate 在每轮复盘末尾调用（复盘任务已 ON → 本条链路在线）。
"""

from __future__ import annotations

import json
from pathlib import Path

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8
from src.platforms.artifact_bus import PLATFORM_ARTIFACTS, publish

logger = get_logger(__name__)

_STRAT_PATH = Path(PLATFORM_ARTIFACTS["review_strategy_library"]["path"])
_PROP_PATH = Path(PLATFORM_ARTIFACTS["review_hyperparam_proposals"]["path"])
_KG_PATH = Path(PLATFORM_ARTIFACTS["kg_attribution"]["path"])
_OUT_NAME = "review_hypotheses"
# kg_attribution 允许的最大滞后（正常「链末写、次日链首读」≈24h）。
_KG_MAX_AGE_HOURS = 36.0


def _age_hours(ts) -> float | None:
    """把 ISO8601 时间戳换算成「距今多少小时」；无法解析返回 None。"""
    if not ts:
        return None
    try:
        from datetime import datetime

        d = datetime.fromisoformat(str(ts))
        now = now_utc8()
        if d.tzinfo is None:
            d = d.replace(tzinfo=now.tzinfo)
        return (now - d).total_seconds() / 3600.0
    except Exception as e:  # 边界统一捕获全部异常（兜底）
        logger.warning(
            "[review_to_research_bridge.py:L94 _age_hours] 时间戳解析失败(按不可判定处理): %r", e
        )
        return None


def export_review_hypotheses(run_logger=None) -> dict:
    """把复盘三类产物导出为科研候选假设。返回 {strategy, hyperparam, kg, ...}。"""
    strategy_hyps = _strategy_hypotheses()
    hyperparam_hyps = _hyperparam_hypotheses()
    kg_hyps = _kg_hypotheses()

    total = len(strategy_hyps) + len(hyperparam_hyps) + len(kg_hyps)
    payload = {
        "hypotheses": strategy_hyps + hyperparam_hyps + kg_hyps,
        "categories": {
            "strategy": len(strategy_hyps),
            "hyperparam": len(hyperparam_hyps),
            "kg": len(kg_hyps),
        },
        "count": total,
    }
    ok = publish(_OUT_NAME, payload, run_logger=run_logger)
    note = (
        f"导出 {total} 条复盘假设（策略 {len(strategy_hyps)} / 超参学习率 {len(hyperparam_hyps)} "
        f"/ 知识图谱致用 {len(kg_hyps)}）供科研四重门复核"
        if total
        else "复盘三类产物暂无内容（基线持平主导，诚实留白，不伪造假设）"
    )
    return {
        "exported": total,
        "published": ok,
        "note": note,
        "strategy": len(strategy_hyps),
        "hyperparam": len(hyperparam_hyps),
        "kg": len(kg_hyps),
    }


def _strategy_hypotheses() -> list:
    if not _STRAT_PATH.exists():
        return []
    try:
        lib = json.loads(_STRAT_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获全部异常（兜底）
        logger.warning("[review_to_research_bridge.py:L74 _strategy_hypotheses] 策略假设文件解析失败(按 空列表 处理): %r", e)
        return []
    hyps = []
    for sig, info in (lib.get("strategies", {}) or {}).items():
        if info.get("status") != "VALIDATED":
            continue
        hyps.append(
            {
                "kind": "strategy",
                "source": "continuous_review",
                "signature": sig,
                "rule": info.get("rule"),
                "feature": info.get("feature"),
                "position": info.get("position"),
                "matched_hit_rate": info.get("matched_hit_rate"),
                "baseline": info.get("baseline"),
                "p_binom": info.get("p_binom"),
                "p_perm": info.get("p_perm"),
                "fdr_reject": info.get("fdr_reject"),
                "perm_passed": info.get("perm_passed"),
                "confirmations": info.get("confirmations"),
                "lockable": False,  # 策略仅作特征策略清单，不直接锁超参
                "hypothesis": (
                    f"复盘策略[{info.get('rule')}] 在预测前可观测条件成立时，该位 top-k 命中率显著>基线，"
                    f"可作为选择性预测/信号门控候选，需经科研四重门独立复核"
                ),
                "tags": ["from_review", "signal_gating_candidate"],
                "exported_at": now_utc8().isoformat(timespec="seconds"),
            }
        )
    return hyps


def _hyperparam_hypotheses() -> list:
    if not _PROP_PATH.exists():
        return []
    try:
        d = json.loads(_PROP_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获全部异常（兜底）
        logger.warning("[review_to_research_bridge.py:L112 _hyperparam_hypotheses] 超参提案文件解析失败(按 空列表 处理): %r", e)
        return []
    hyps = []
    anchor = d.get("baseline_anchor")
    for item in d.get("proposals", []) or []:
        hyps.append(_mk_hp_hyp(item))
    if anchor:
        hyps.append(_mk_hp_hyp(anchor))
    return hyps


def _mk_hp_hyp(item: dict) -> dict:
    return {
        "kind": "hyperparam",
        "source": "continuous_review",
        "hyperparams": item.get("hyperparams", {}),
        "reason": item.get("reason"),
        "signal_source": item.get("signal_source"),
        "lockable": bool(item.get("lockable", False)),
        "priority": item.get("priority", 0),
        "hypothesis": (
            f"复盘提案超参 {item.get('hyperparams', {})}（{item.get('reason', '')}）"
            f"若在四重门下显著优于 i.i.d. 基线，则晋升为训练锁"
        ),
        "tags": ["from_review", "hyperparam_candidate"],
        "exported_at": now_utc8().isoformat(timespec="seconds"),
    }


def _kg_hypotheses() -> list:
    if not _KG_PATH.exists():
        return []
    try:
        kg = json.loads(_KG_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获全部异常（兜底）
        logger.warning("[review_to_research_bridge.py:L146 _kg_hypotheses] 知识图谱归因文件解析失败(按 空列表 处理): %r", e)
        return []
    if not (kg.get("attribution") or kg.get("explain")):
        return []
    # 【O-128·2026-11-01】新鲜度门：写者若已停更，这份归因就不是「上一日结论」而是历史残影。
    # 原实现无条件导出，使一份 2026-08-19 的旧文件每轮都被当成新假设送进科研四重门。
    _gen = kg.get("generated_at")
    _age = _age_hours(_gen)
    if _age is None or _age > _KG_MAX_AGE_HOURS:
        logger.warning(
            "[复盘→科研] kg_attribution 过期或时间戳不可解析(generated_at=%s, age=%s h > %.0f h)"
            " -> 本轮不导出 kg 假设（请检查 send_report 的 KG 反推是否报错）",
            _gen,
            f"{_age:.2f}" if _age is not None else "NA",
            _KG_MAX_AGE_HOURS,
        )
        return []
    return [
        {
            "kind": "kg",
            "source": "continuous_review(kg_feedback)",
            "attribution": kg.get("attribution"),
            "explain": kg.get("explain"),
            "kg_generated_at": _gen,
            "kg_age_hours": round(_age, 2),
            "lockable": False,
            "hypothesis": (
                "知识图谱归因/决策审计结论提示的关注点（模型×位置命中矩阵、决策路径审计），"
                "作为科研后续假设的线索来源，需经四重门独立验证"
            ),
            "tags": ["from_kg", "research_lead"],
            "exported_at": now_utc8().isoformat(timespec="seconds"),
        }
    ]


if __name__ == "__main__":
    import pprint

    pprint.pprint(export_review_hypotheses())
