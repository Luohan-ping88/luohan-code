"""
反事实账本 (Counterfactual Ledger)
==================================

【2026-08-29 客户诉求】智能自学习模型的进化，不能仅仅依赖过去固有的思维模式与认知。

问题诊断
--------
现有 ``SelfLearning.auto_apply_suggestions`` 用**固化阈值**筛选建议::

    confidence_threshold = 0.55   # 谁定的？为什么不是 0.62？从未被战绩检验过
    priority_threshold   = 2      # 曾导致 fusion_action 被永久跳过，只能靠人工开豁免补丁

更严重的是：**被跳过的建议只记原因，从不验证"如果当初采纳了会怎样"**。
这造成两个后果:

  1. 系统只从"做过的事"学习，从不从"没做的事"学习 —— 样本利用率极低；
  2. 阈值一旦定下即成"固有认知"，永远不会被数据推翻 —— 即便它在
     **系统性误杀好建议**，系统也永远不知道。

本模块做什么
------------
以**纯增量**方式补齐反事实闭环（不改动任何现有判断逻辑）:

  1. 忠实记录每一次「采纳 / 跳过」决策，连同当时生效的阈值快照；
  2. 按 cycle 与经验回放库的真实开奖战绩 JOIN，形成
     「采纳组 vs 跳过组」的**反事实战绩对比**；
  3. 用**断点回归(Regression Discontinuity, RDD)**思路做阈值有效性检验:
     在阈值附近的带宽内，若采纳组与跳过组战绩无显著差异，说明该阈值
     切割**不含信息** —— 即它在误杀，应由数据驱动放宽，而不是永远锁死。

稳定性设计（与项目铁律一致）
----------------------------
  * **纯记录 + 只读分析**：本模块绝不直接修改任何生产开关。
  * 阈值调整建议**有界**(clip) + **最小样本**要求 + **单步限幅** + **熔断**，
    且须经既有 auto_apply 门控才可能落地。
  * 任何异常仅告警/静默，绝不阻断 11h 主日循环。
  * 依赖仅标准库，可安全被主循环 import。

落盘位置
--------
  logs/experience_replay/counterfactual_ledger.jsonl   (append-only)

JOIN 键约定与已知限制
---------------------
本账本按 **cycle(YYYY-MM-DD)** 与经验回放库的 prediction_outcome 做 JOIN 取真实战绩。
已核对 ``auto_scheduler_v8.py`` 中 record_prediction_outcome 的 cycle 同为
``datetime.now().strftime("%Y-%m-%d")``，格式一致。

已知限制（后续迭代项，非缺陷）：
  * 日循环 22:00 启动，self_evolve(记决策) 与 reconcile(回填战绩) 若**跨午夜**，
    会落到不同 cycle 而 JOIN 不上，该样本自动被跳过（不影响正确性，仅损失样本）。
  * 更健壮的键是 target_period，但 auto_apply_suggestions 当前上下文中无该值，
    留待后续把目标期号透传进来后改用。
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from pathlib import Path
from typing import Any

from src.core.utils.time_utils import now_utc8

# 【2026-09-24 O-9 批次A】模块级日志器：except 块禁止 print（客户硬约束）
_LOGGER = logging.getLogger("PL5.src.core.learning.counterfactual_ledger")

# 与 experience_replay 同根：F:/PL5/src/core/learning -> parents[3] = F:/PL5
_ROOT = Path(__file__).resolve().parents[3]
_REPLAY_DIR = _ROOT / "logs" / "experience_replay"
_DECISION_FILE = _REPLAY_DIR / "counterfactual_ledger.jsonl"
_PREDICTION_FILE = _REPLAY_DIR / "prediction_records.jsonl"

_LOCK = threading.Lock()
SCHEMA_VERSION = "1.0"

# Wilson 置信区间 z（95%）
_Z = 1.96

# ---- 阈值调整建议的硬边界（稳定性护栏，防自适应变成无界漂移）----
_CONF_MIN = 0.35  # 置信度阈值下限（再低等于放弃筛选）
_CONF_MAX = 0.80  # 置信度阈值上限（再高等于永不采纳）
_MAX_STEP = 0.05  # 单次调整最大步长
_MIN_SAMPLES_FOR_ADJUST = 30  # 给出调整建议所需的最小样本数（证据不足即不动）
_MIN_SAMPLES_FOR_RDD = 20  # 断点回归所需最小样本


def _now_iso() -> str:
    """当前时间 ISO 字符串（秒级），用作记录时间戳。"""

    return now_utc8().isoformat(timespec="seconds")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    """容错读取 jsonl：坏行跳过，绝不因单条损坏阻断分析。"""
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    if isinstance(rec, dict):
                        out.append(rec)
                except Exception:
                    logging.getLogger("PL5.src.core.learning.counterfactual_ledger").warning('[silent-except] src/core/learning/counterfactual_ledger.py:L107 in _read_jsonl: Exception 异常被静默吞掉，已留痕', exc_info=True)
                    continue
    except Exception:  # 边界统一捕获全部异常（兜底）
        return out
    return out


def _append(rec: dict[str, Any]) -> bool:
    """append-only 单行落盘（追加写不存在半截替换问题，fsync 后返回）。"""
    try:
        _REPLAY_DIR.mkdir(parents=True, exist_ok=True)
        with _LOCK, open(_DECISION_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return True
    except Exception:  # 边界统一捕获全部异常（兜底）
        return False


def record_decision(
    cycle: str,
    category: str,
    confidence_level: float,
    priority: int,
    adopted: bool,
    reason: str = "",
    suggestion_id: str | None = None,
    thresholds: dict[str, Any] | None = None,
    target_period: int | None = None,
) -> bool:
    """记录一次「采纳 / 跳过」决策。

    本函数是**纯增量**：调用方原有判断逻辑完全不变，只是把决策结果
    额外落盘，供日后用真实战绩反事实复盘。

    thresholds: 当时生效的阈值快照，例如
        {"confidence_threshold": 0.55, "priority_threshold": 2}
    记录它是关键 —— 否则日后无法判断某次跳过是"当时的阈值"造成的。

    target_period: 目标期号。不传时由本模块自行推断（见 _current_target_period）。
    它是比 cycle 更可靠的 JOIN 键（不受跨午夜影响）。
    """
    rec = {
        "schema_version": SCHEMA_VERSION,
        "kind": "decision",
        "recorded_at": _now_iso(),
        "cycle": cycle,
        # 【2026-08-29 P2】期号 JOIN 键：优先用 target_period（唯一且不受跨午夜影响）。
        # 推断失败为 None -> 分析时自动回退 cycle 口径，不影响正确性。
        "target_period": (
            target_period if target_period is not None else _current_target_period()
        ),
        "suggestion_id": suggestion_id,
        "category": category,
        "confidence_level": float(confidence_level or 0.0),
        "priority": int(priority or 0),
        "adopted": bool(adopted),
        "reason": reason or "",
        "thresholds": dict(thresholds or {}),
    }
    return _append(rec)


# ------------------------------------------------------------------
# 和尾约束策略台账（2027-01-01 客户策略「和尾约束逐位候选」）
# ------------------------------------------------------------------
# 与既有决策记录共存于同一账本文件，但 kind 不同
# （"sum_tail_prediction" / "sum_tail_outcome"），既有 counterfactual_merit /
# 阈值分析按 kind=="decision" 过滤，互不干扰。纯记录 + 只读汇总，不改生产权重。
def record_sum_tail_prediction(
    target_period: int | str,
    tail_probs: list[float],
    *,
    applied: bool = False,
    skill: str | None = None,
    cycle: str | None = None,
    extra: dict[str, Any] | None = None,
) -> bool:
    """把和尾预测（分布 / top1 / top3 / top5）回封自学习台账。

    同期幂等：同 target_period 已有相同 ``tail_probs`` 与 ``applied`` 记录时跳过
    （pre_sale 与 final 双跑、日循环重跑均不重复记账）。返回是否新写入。
    """
    try:
        tp = int(target_period)
    except (TypeError, ValueError):
        return False
    try:
        probs = [float(v) for v in list(tail_probs or [])[:10]]
    except (TypeError, ValueError):
        return False
    if len(probs) != 10:
        return False
    probs = _st_normalize_probs(probs)
    if not probs:
        return False
    order = sorted(range(10), key=lambda i: (-probs[i], i))
    rec = {
        "schema_version": SCHEMA_VERSION,
        "kind": "sum_tail_prediction",
        "recorded_at": _now_iso(),
        "cycle": cycle or now_utc8().strftime("%Y-%m-%d"),
        "target_period": tp,
        "tail_probs": probs,
        "top1": int(order[0]),
        "top3": [int(i) for i in order[:3]],
        "top5": [int(i) for i in order[:5]],
        "applied": bool(applied),
        "skill": skill,
        "extra": dict(extra or {}),
    }
    try:
        for r in _read_jsonl(_DECISION_FILE):
            if (
                r.get("kind") == "sum_tail_prediction"
                and r.get("target_period") == tp
                and r.get("tail_probs") == probs
                and bool(r.get("applied")) == bool(applied)
            ):
                return False
    except (OSError, ValueError, TypeError):
        pass
    return _append(rec)


def _st_normalize_probs(probs: list[float]) -> list[float]:
    """和尾分布归一化（非法/全零返回空列表表示拒绝写入）。"""
    vals = [p if (isinstance(p, float) and p == p and p > 0) else 0.0 for p in probs]
    s = sum(vals)
    if s <= 0:
        return []
    return [round(v / s, 6) for v in vals]


def record_sum_tail_outcome(
    target_period: int | str, actual_digits: list[int] | tuple[int, ...]
) -> bool:
    """开奖对账后回填和尾命中（top1/top3/top5 与实际和尾），按 target_period 去重。

    没有该期和尾预测记录时不写（返回 False），不凭空生成样本。
    """
    try:
        tp = int(target_period)
        digits = [int(d) for d in actual_digits]
    except (TypeError, ValueError):
        return False
    if len(digits) < 5:
        return False
    rows = _read_jsonl(_DECISION_FILE)
    if any(
        r.get("kind") == "sum_tail_outcome" and r.get("target_period") == tp for r in rows
    ):
        return False
    pred = None
    for r in rows:
        if r.get("kind") == "sum_tail_prediction" and r.get("target_period") == tp:
            pred = r
    if pred is None:
        return False
    actual_tail = int(sum(digits[:5])) % 10
    top1 = pred.get("top1")
    top3 = list(pred.get("top3") or [])
    top5 = list(pred.get("top5") or [])
    rec = {
        "schema_version": SCHEMA_VERSION,
        "kind": "sum_tail_outcome",
        "recorded_at": _now_iso(),
        "cycle": now_utc8().strftime("%Y-%m-%d"),
        "target_period": tp,
        "actual_tail": actual_tail,
        "top1_hit": bool(top1 == actual_tail),
        "top3_hit": bool(actual_tail in top3),
        "top5_hit": bool(actual_tail in top5),
        "applied": bool(pred.get("applied")),
    }
    return _append(rec)


def sum_tail_merit() -> dict[str, Any]:
    """和尾策略自学习汇总：已对账样本的 top1/top3/top5 命中率（对照均匀基线）。"""
    rows = _read_jsonl(_DECISION_FILE)
    preds = [r for r in rows if r.get("kind") == "sum_tail_prediction"]
    outs = [r for r in rows if r.get("kind") == "sum_tail_outcome"]
    n = len(outs)

    def _rate(key: str) -> float | None:
        if not n:
            return None
        return round(sum(1 for r in outs if r.get(key)) / float(n), 4)

    return {
        "n_predictions": len(preds),
        "n_outcomes": n,
        "applied_n": sum(1 for r in outs if r.get("applied")),
        "top1_hit_rate": _rate("top1_hit"),
        "top3_hit_rate": _rate("top3_hit"),
        "top5_hit_rate": _rate("top5_hit"),
        # 均匀基线（0-9 等概率）：top1=0.1 / top3=0.3 / top5=0.5
        "baseline": {"top1": 0.1, "top3": 0.3, "top5": 0.5},
    }


# ------------------------------------------------------------------
# 方向卡反事实台账（SG-15 / T17）：采纳组 vs 未采纳组 配对战绩
# ------------------------------------------------------------------
def _today_str() -> str:
    """当前日期 YYYY-MM-DD（与 auto_scheduler 的 cycle 口径一致）。"""
    return now_utc8().strftime("%Y-%m-%d")


def _card_attr(card: Any, key: str, default: Any = None) -> Any:
    """兼容 dict / 对象两种卡表示。"""
    if isinstance(card, dict):
        return card.get(key, default)
    return getattr(card, key, default)


def log_card_decision(
    card: Any,
    accepted: bool,
    threshold_snapshot: dict[str, Any] | None = None,
    period: int | None = None,
    reason: str = "",
) -> bool:
    """记录一张方向卡的「采纳 / 未采纳（skipped）」决策（SG-15）。

    与既有 ``record_decision``（超参阈值采纳）共存于同一账本文件，但 ``kind`` 不同
    （``"direction_card_decision"``），既有 ``counterfactual_merit`` 等分析函数按 ``kind=="decision"``
    过滤，互不干扰。

    记录含当时生效阈值快照（ε_card / ε_cycle / gate_threshold），供 RDD 脚本做
    「采纳组 vs 未采纳组」配对战绩对比。原子/纯记录语义，绝不修改任何生产开关。

    Args:
        card: 方向卡（dict 或对象，需含 card_id/knob/gate_verdict/strength 等）。
        accepted: True=采纳；False=未采纳（skipped）。
        threshold_snapshot: 当时生效阈值快照
            ``{"epsilon_card", "epsilon_cycle", "gate_threshold"}``（缺省留 None）。
        period: 目标期号（缺省自动推断）。
        reason: 采纳/未采纳理由（如 rollback / 过期 / 未过闸门）。

    Returns:
        True 若成功落盘。
    """
    snap = threshold_snapshot or {}
    rec = {
        "schema_version": SCHEMA_VERSION,
        "kind": "direction_card_decision",
        "recorded_at": _now_iso(),
        "cycle": _today_str(),
        # 与既有决策共用 target_period 主键（不受跨午夜影响），便于与 prediction_outcome JOIN
        "target_period": (
            int(period) if period is not None else _current_target_period()
        ),
        "card_id": _card_attr(card, "card_id"),
        "knob": _card_attr(card, "knob"),
        "gate_verdict": _card_attr(card, "gate_verdict"),
        "strength": _card_attr(card, "strength"),
        "epsilon_card": (
            float(snap.get("epsilon_card"))
            if snap.get("epsilon_card") is not None
            else None
        ),
        "epsilon_cycle": (
            float(snap.get("epsilon_cycle"))
            if snap.get("epsilon_cycle") is not None
            else None
        ),
        "gate_threshold": snap.get("gate_threshold"),
        "accepted": bool(accepted),
        "reason": reason or "",
        "strategy_name": _card_attr(card, "strategy_name"),
    }
    return _append(rec)


def read_card_decisions() -> list[dict[str, Any]]:
    """读取全部方向卡决策记录（kind=="direction_card_decision"）。"""
    return [
        r for r in _read_jsonl(_DECISION_FILE) if r.get("kind") == "direction_card_decision"
    ]


# ---- 目标期号推断（2026-08-29 P2：把 JOIN 键从 cycle 升级为 target_period）----
# 背景：原按 cycle(日期) 与经验回放库 JOIN。若 self_evolve(记决策) 与
# reconcile(回填战绩) **跨午夜**，两者落在不同 cycle 而 JOIN 不上 -> 样本静默损失。
# target_period(期号) 是天然唯一键，不受跨午夜影响。
# 设计：不依赖调用方透传（避免改主链），由本模块自行推断；带**日缓存**避免重复 I/O；
#       推断失败返回 None -> 分析时自动回退 cycle 口径，不影响正确性。
_TP_CACHE: dict[str, Any] = {"date": None, "value": None}


def _current_target_period() -> int | None:
    """尽力推断当前预测目标期号(=最新已开奖期号+1)。失败返回 None。

    pl5_history.txt 行格式: "<期号> <日期> d0 d1 d2 d3 d4 ..."，故第 1 列为期号。
    """
    today = now_utc8().strftime("%Y-%m-%d")
    if _TP_CACHE.get("date") == today:
        return _TP_CACHE.get("value")
    val = None
    try:
        path = _ROOT / "data" / "raw" / "pl5_history.txt"
        last = None
        last_date = None
        if path.exists():
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    parts = line.split()
                    if not parts:
                        continue
                    try:
                        last = int(parts[0])
                        last_date = parts[1] if len(parts) > 1 else None
                    except (ValueError, IndexError):
                        logging.getLogger("PL5.src.core.learning.counterfactual_ledger").warning('[silent-except] src/core/learning/counterfactual_ledger.py:L201 in _current_target_period: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                        continue
        if last is None:
            val = None
        else:
            # 【跨年重置 2026-12-31】期号跨年归零（2026-12-31 → 2027-01-01 是
            # 2027001，而非 last+1=2026352）；错误期号会让 target_period JOIN
            # 键与真实开奖期对不上，自学习样本被静默丢弃。
            try:
                from src.core.adaptive.period_calendar import compute_next_period

                val = int(compute_next_period(last, last_date))
            except Exception:
                val = last + 1
    except Exception:  # 边界统一捕获全部异常（兜底）
        val = None
    _TP_CACHE["date"] = today
    _TP_CACHE["value"] = val
    return val


def _load_outcomes_by_cycle() -> dict[str, float]:
    """从经验回放库读取每个 cycle 的真实 Top-8 命中率（0~1）。

    hit_results 形如 {"wan": {"top8_hit": True}, ...}（位置键型）。
    """
    rates: dict[str, float] = {}
    for r in _read_jsonl(_PREDICTION_FILE):
        if r.get("kind") != "prediction_outcome":
            continue
        cyc = r.get("cycle")
        hr = r.get("hit_results") or {}
        if not cyc or not isinstance(hr, dict) or not hr:
            continue
        hits = sum(1 for v in hr.values() if isinstance(v, dict) and v.get("top8_hit"))
        rates[str(cyc)] = hits / float(len(hr))
    return rates


def _load_outcomes_by_period() -> dict[int, float]:
    """按 target_period 读取真实 Top-8 命中率。

    期号是比日期更可靠的 JOIN 键：不受 self_evolve / reconcile 跨午夜影响。
    """
    rates: dict[int, float] = {}
    for r in _read_jsonl(_PREDICTION_FILE):
        if r.get("kind") != "prediction_outcome":
            continue
        tp = r.get("target_period")
        hr = r.get("hit_results") or {}
        if tp is None or not isinstance(hr, dict) or not hr:
            continue
        try:
            key = int(tp)
        except (TypeError, ValueError):
            logging.getLogger("PL5.src.core.learning.counterfactual_ledger").warning('[silent-except] src/core/learning/counterfactual_ledger.py:L244 in _load_outcomes_by_period: (TypeError, ValueError) 异常被静默吞掉，已留痕', exc_info=True)
            continue
        hits = sum(1 for v in hr.values() if isinstance(v, dict) and v.get("top8_hit"))
        rates[key] = hits / float(len(hr))
    return rates


def _group_by_cycle(decisions: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """按 cycle 分组决策记录；非 decision 类型跳过。"""

    grouped: dict[str, list[dict[str, Any]]] = {}
    for d in decisions:
        if d.get("kind") != "decision":
            continue
        grouped.setdefault(str(d.get("cycle")), []).append(d)
    return grouped


def _wilson(successes: float, total: int) -> dict[str, float]:
    """Wilson 95% 区间（此处 successes 为命中率之和，用于连续比率近似）。"""
    if total <= 0:
        return {"rate": 0.0, "lo": 0.0, "hi": 0.0, "n": 0}
    p = successes / total
    denom = 1.0 + _Z * _Z / total
    centre = (p + _Z * _Z / (2 * total)) / denom
    margin = _Z * math.sqrt(p * (1 - p) / total + _Z * _Z / (4 * total * total)) / denom
    return {
        "rate": round(p, 4),
        "lo": round(max(0.0, centre - margin), 4),
        "hi": round(min(1.0, centre + margin), 4),
        "n": total,
    }


def counterfactual_merit(min_samples: int = 30) -> dict[str, Any]:
    """反事实战绩对比：采纳组 vs 跳过组，各自对应 cycle 的真实命中率。

    【2026-11-03 F1 修复】原实现存在三个统计缺陷，实测已使「自主进化」失去选择能力：
      1. ``sufficient`` 只要求「采纳+跳过」总数 >= min_samples ⇒ 单臂 47 条、
         对照组 0 条也能通过；随后 ``delta_rate = 采纳率 − 0 = 采纳率本身``，
         被上游读成「采纳带来 +79pp 增益」。
      2. ``intervals_overlap`` 用 ``bool(a.n and s.n and …)``：任一组为空时返回
         False，而 False 在语义上表示「区间不重叠 = 有显著差异」⇒ **空对照组
         反而被判为显著**。语义二义（重叠 / 不可判定）必须拆开。
      3. 分组口径是 cycle 级「全或无」：某周期只要有 >=1 条采纳即整周期归采纳组。
         实测 47 个周期**全部**含至少 1 条采纳（纯跳过周期 = 0）⇒ 跳过组
         结构性恒为空，根因不是 JOIN 失败。

    现口径：
      * ``sufficient`` = **双侧**各自 >= min_samples（单臂不再放行）
      * ``intervals_overlap`` / ``delta_rate`` = 任一组 ``n == 0`` 时返回 **None**
        （不可判定），调用方必须显式处理 None，不得当布尔用
      * 新增 ``by_ratio``：按「周期内采纳比例 >=0.5 / <0.5」分箱，**每周期一个样本**
        （无重复计数），天然具备对照组，作为可用的替代对照口径
    """
    decisions = _read_jsonl(_DECISION_FILE)
    # 【2026-08-29 P2】双键 JOIN：优先 target_period（不受跨午夜影响），回退 cycle
    outcomes_c = _load_outcomes_by_cycle()
    outcomes_p = _load_outcomes_by_period()
    adopted_rates: list[float] = []
    skipped_rates: list[float] = []
    ratio_rows: list[tuple[float, float]] = []  # (周期内采纳比例, 该周期命中率)
    join_by_period = 0
    join_by_cycle = 0

    for cyc, decs in _group_by_cycle(decisions).items():
        hr = None
        for d in decs:  # 任一条决策命中期号即可（同周期决策共享目标期号）
            tp = d.get("target_period")
            if tp is not None:
                try:
                    cand = outcomes_p.get(int(tp))
                except (TypeError, ValueError):
                    cand = None
                if cand is not None:
                    hr = cand
                    break
        if hr is not None:
            join_by_period += 1
        else:
            hr = outcomes_c.get(cyc)
            if hr is not None:
                join_by_cycle += 1
        if hr is None:
            continue  # 该 cycle 尚无开奖战绩，无法评判
        n_dec = len(decs)
        n_adopt = sum(1 for d in decs if bool(d.get("adopted")))
        ratio_rows.append((round(n_adopt / n_dec, 4) if n_dec else 0.0, hr))
        if n_adopt:
            adopted_rates.append(hr)
        else:
            skipped_rates.append(hr)

    a = _wilson(sum(adopted_rates), len(adopted_rates))
    s = _wilson(sum(skipped_rates), len(skipped_rates))

    # 周期内采纳比例分箱对照：每周期仅 1 个样本，避免同周期重复计数。
    # 采用**中位数分箱**（固定 0.5 会极端失衡，实测 1:46）。
    # ⚠️ 分位数分组属**观察性对照**，会引入分组选择偏差，故仅作报告，
    #    不参与阈值调整决策（决策只认双侧 sufficient）。
    _ratios = sorted(r for r, _ in ratio_rows)
    _mid = _ratios[len(_ratios) // 2] if _ratios else 0.5
    hi = [hr for r, hr in ratio_rows if r > _mid]
    lo = [hr for r, hr in ratio_rows if r <= _mid]
    if not hi or not lo:  # 全部比例相同 -> 无可分性，退回 0.5 切分
        _mid = 0.5
        hi = [hr for r, hr in ratio_rows if r >= 0.5]
        lo = [hr for r, hr in ratio_rows if r < 0.5]
    br_a, br_s = _wilson(sum(hi), len(hi)), _wilson(sum(lo), len(lo))
    br_overlap = (
        None
        if (br_a["n"] == 0 or br_s["n"] == 0)
        else bool(br_a["lo"] <= br_s["hi"] and br_s["lo"] <= br_a["hi"])
    )
    _min_side = max(10, min_samples // 2)

    res = {
        "adopted": a,
        "skipped": s,
        "min_samples": min_samples,
        # 双侧判据：单臂不足即视为证据不足
        "sufficient": bool(a["n"] >= min_samples and s["n"] >= min_samples),
        "sufficient_by_ratio": bool(br_a["n"] >= _min_side and br_s["n"] >= _min_side),
        "by_ratio": {
            "high_adopt": br_a,
            "low_adopt": br_s,
            "split": _mid,
            "split_kind": "median",
            "exploratory": True,
            "note": "分位数分箱为观察性对照，含分组选择偏差，仅作报告不驱动阈值调整",
            "intervals_overlap": br_overlap,
            "delta_rate": round(br_a["rate"] - br_s["rate"], 4),
        },
        # JOIN 口径可观测：by_period 越多说明期号键生效，跨午夜样本损失越少
        "join": {"by_period": join_by_period, "by_cycle": join_by_cycle},
        "n_cycles_with_outcome": len(ratio_rows),
    }
    # 三态：任一组为空 -> None（不可判定），禁止当作 False(不重叠) 使用
    _degenerate = (a["n"] == 0 or s["n"] == 0)
    res["intervals_overlap"] = (
        None if _degenerate else bool(a["lo"] <= s["hi"] and s["lo"] <= a["hi"])
    )
    res["delta_rate"] = None if _degenerate else round(a["rate"] - s["rate"], 4)

    if not res["sufficient"] and not res["sufficient_by_ratio"]:
        res["verdict"] = "证据不足(任一侧样本不够)，维持现阈值"
    elif res["intervals_overlap"] is None and br_overlap is None:
        res["verdict"] = "两组均无法构造对照(存在空臂)，不得据此调整阈值"
    else:
        # 优先用「采纳比例分箱」口径（有效对照），无则退回 cycle 级二分
        overlap = br_overlap if res["sufficient_by_ratio"] else res["intervals_overlap"]
        if overlap is None:
            res["verdict"] = "对照口径不可判定(空臂)，维持现阈值"
        elif overlap:
            res["verdict"] = "两组战绩区间重叠：阈值切割不含信息，疑似误杀，建议放宽"
        else:
            res["verdict"] = "两组战绩区间不重叠：阈值含信息，维持或收紧"
    return res


def threshold_discontinuity_test(
    margin: float = 0.10,
    min_samples: int = _MIN_SAMPLES_FOR_RDD,
) -> dict[str, Any]:
    """阈值断点回归(RDD)检验：阈值附近带宽内，采纳/跳过是否有战绩跳跃。

    原理：若阈值确含信息，则紧邻阈值两侧的样本战绩应出现**跳跃**；
    若两侧战绩连续（无跳跃），则该阈值只是人为划线，正在误杀好建议。

    带宽 = 当前生效阈值 ± margin（默认 0.10）。
    """
    decisions = [d for d in _read_jsonl(_DECISION_FILE) if d.get("kind") == "decision"]
    if not decisions:
        return {"sufficient": False, "reason": "无决策记录", "n": 0}

    # 当前生效阈值 = 最近一次记录中的阈值快照
    cur_thr = 0.55
    for d in reversed(decisions):
        t = d.get("thresholds") or {}
        if isinstance(t, dict) and t.get("confidence_threshold") is not None:
            try:
                cur_thr = float(t["confidence_threshold"])
                break
            except Exception:
                logging.getLogger("PL5.src.core.learning.counterfactual_ledger").warning('[silent-except] src/core/learning/counterfactual_ledger.py:L357 in threshold_discontinuity_test: Exception 异常被静默吞掉，已留痕', exc_info=True)
                continue

    # 【2026-08-29 P2】双键 JOIN：优先 target_period，回退 cycle
    outcomes_c = _load_outcomes_by_cycle()
    outcomes_p = _load_outcomes_by_period()
    band_lo, band_hi = cur_thr - margin, cur_thr + margin

    def in_band(d: dict[str, Any]) -> bool:
        """决策的 confidence_level 是否落在 RDD 带宽内；解析失败视为不在带内。"""

        try:
            return band_lo <= float(d.get("confidence_level") or 0.0) <= band_hi
        except Exception:  # 边界统一捕获全部异常（兜底）
            return False

    adopted_rates: list[float] = []
    skipped_rates: list[float] = []
    for d in decisions:
        if not in_band(d):
            continue
        hr = None
        tp = d.get("target_period")
        if tp is not None:
            try:
                hr = outcomes_p.get(int(tp))
            except (TypeError, ValueError):
                hr = None
        if hr is None:
            hr = outcomes_c.get(str(d.get("cycle")))
        if hr is None:
            continue
        (adopted_rates if d.get("adopted") else skipped_rates).append(hr)

    n_total = len(adopted_rates) + len(skipped_rates)
    res: dict[str, Any] = {
        "current_threshold": cur_thr,
        "band": [round(band_lo, 4), round(band_hi, 4)],
        "sufficient": n_total >= min_samples,
        "min_samples": min_samples,
        "n": n_total,
        "adopted": _wilson(sum(adopted_rates), len(adopted_rates)),
        "skipped": _wilson(sum(skipped_rates), len(skipped_rates)),
    }
    a, s = res["adopted"], res["skipped"]
    res["intervals_overlap"] = bool(a["n"] and s["n"] and a["lo"] <= s["hi"] and s["lo"] <= a["hi"])
    if not res["sufficient"]:
        res["verdict"] = "证据不足(样本不够)，维持现阈值"
    elif res["intervals_overlap"]:
        # 阈值两侧无跳跃 => 阈值不含信息 => 被它卡掉的建议与通过的同样好
        res["verdict"] = "阈值附近无战绩跳跃：该阈值切割不含信息，疑似误杀，建议放宽"
    else:
        res["verdict"] = "阈值附近存在战绩跳跃：阈值含信息，维持或收紧"
    res["delta_rate"] = round(a["rate"] - s["rate"], 4)
    return res


# ---- 迟滞/冷却护栏 (2026-08-29 上线前审计 P1：防自适应阈值振荡) ----
# 问题：自适应阈值可能被战绩噪声驱动而【振荡】(放宽→收紧→放宽来回摆动)。
#   * 迟滞 hysteresis    : 需**连续 N 次同方向**建议才真正调整（默认 2 次）
#   * 冷却 cooldown_cycles: 调整后需间隔 M 个**不同 cycle** 才允许下次调整（默认 3）
# 二者叠加后，单次噪声最多推进一次计数，无法直接改变阈值。
_ADJUST_STATE_FILE = _REPLAY_DIR / "threshold_adjust_state.json"
DEFAULT_HYSTERESIS = 2
DEFAULT_COOLDOWN_CYCLES = 3


def _load_adjust_state() -> dict[str, Any]:
    """读取阈值调整状态（迟滞计数 / 上次调整位置）。损坏时返回空 dict。"""
    if not _ADJUST_STATE_FILE.exists():
        return {}
    try:
        with open(_ADJUST_STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # 边界统一捕获全部异常（兜底）
        return {}


def _save_adjust_state(st: dict[str, Any]) -> None:
    """持久化调整状态（优先原子写；失败退化为普通写；再失败静默）。

    状态丢失只影响迟滞/冷却计数，不影响阈值计算的正确性（最坏情况是重新计数）。
    """
    try:
        _REPLAY_DIR.mkdir(parents=True, exist_ok=True)
        from src.core.utils.atomic_io import atomic_write_json

        atomic_write_json(_ADJUST_STATE_FILE, st)
    except Exception:  # 边界统一捕获全部异常（兜底）
        try:
            with open(_ADJUST_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False, indent=2)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            # 【2026-09-24 O-9 批次A】控制流零变更：仍在最内层 except 内，函数照常返回 None。
            # 留痕原因：原子写失败已退化为普通写，此处再失败 = 调整状态彻底丢失
            # （迟滞/冷却计数复位，门控判定会静默偏离）。
            _LOGGER.error(
                "[counterfactual_ledger] 调整状态写盘彻底失败 (%s): %r —— "
                "迟滞/冷却计数将复位，账本状态静默丢失",
                _ADJUST_STATE_FILE, e, exc_info=True,
            )


def _count_distinct_cycles() -> int:
    """账本中不同 cycle(日期) 的数量——用作冷却期的"周期刻度"。"""
    return len(
        {str(r.get("cycle")) for r in _read_jsonl(_DECISION_FILE) if r.get("cycle")}
    )


def suggest_threshold_adjustment(
    min_samples: int = _MIN_SAMPLES_FOR_ADJUST,
    hysteresis: int = DEFAULT_HYSTERESIS,
    cooldown_cycles: int = DEFAULT_COOLDOWN_CYCLES,
) -> dict[str, Any]:
    """基于反事实战绩，给出**有界**的置信度阈值调整建议。

    护栏（稳定性优先）：
      * **样本不足** -> 不动（evidence=insufficient）
      * **迟滞**：需连续 ``hysteresis`` 次**同方向**建议才调整（默认 2）
      * **冷却**：调整后需间隔 ``cooldown_cycles`` 个不同 cycle（默认 3）
      * **单步限幅** <= _MAX_STEP；结果 **clip** 到 [_CONF_MIN, _CONF_MAX]
      * 本函数**只返回建议，绝不写任何生产配置**；是否落地由既有
        auto_apply 门控与人工/A-B 决定。

    迟滞+冷却的目的：防止阈值被噪声驱动而振荡（放宽→收紧→放宽）。
    """
    cf = counterfactual_merit(min_samples=min_samples)
    rdd = threshold_discontinuity_test()

    cur = float(rdd.get("current_threshold") or 0.55)

    # 【2026-11-03 F1】决策只认「双侧 sufficient」的 cycle 级二分；
    # by_ratio（分位数分箱）属观察性对照，含分组选择偏差，仅随报告输出，**不驱动调整**。
    overlap = cf.get("intervals_overlap")
    delta = cf.get("delta_rate")
    evidence_kind = "by_cycle_binary"

    if not cf.get("sufficient"):
        return {
            "adjust": False,
            "evidence": "insufficient",
            "current": cur,
            "suggested": cur,
            "reason": (
                f"双侧样本不足(采纳 {cf['adopted']['n']} / 跳过 {cf['skipped']['n']}，"
                f"各需 >= {min_samples})，维持现阈值"
            ),
            "counterfactual": {
                "adopted": cf.get("adopted"),
                "skipped": cf.get("skipped"),
                "by_ratio_exploratory": cf.get("by_ratio"),
                "evidence_kind": evidence_kind,
            },
        }
    if overlap is None:
        # 空臂/无法构造对照：语义是「不可判定」，绝不可当作「区间不重叠(有差异)」
        return {
            "adjust": False,
            "evidence": "undetermined",
            "current": cur,
            "suggested": cur,
            "reason": "对照组为空或不可构造，两组命中率差无法判定；按「证据不足不动」处置",
            "counterfactual": {
                "adopted": cf.get("adopted"),
                "skipped": cf.get("skipped"),
                "by_ratio": cf.get("by_ratio"),
                "evidence_kind": evidence_kind,
            },
        }

    skipped_better = bool(delta is not None and delta < 0)  # 跳过组战绩反而更好 => 阈值在误杀

    if overlap or skipped_better:
        # 阈值不含信息 / 在误杀 -> 放宽（下调阈值，让更多建议进入）
        target = cur - _MAX_STEP
        action = "放宽(下调阈值)"
        direction = "loosen"
    else:
        # 采纳组显著更好 -> 阈值有效，可小幅收紧以求稳
        target = cur + _MAX_STEP / 2
        action = "收紧(上调阈值)"
        direction = "tighten"

    base_payload = {
        "evidence": evidence_kind,
        "action": action,
        "direction": direction,
        "current": round(cur, 4),
        "counterfactual": {
            "adopted": cf["adopted"],
            "skipped": cf["skipped"],
            "by_ratio": cf.get("by_ratio"),
            "delta_rate": delta,
            "intervals_overlap": overlap,
            "evidence_kind": evidence_kind,
        },
        "rdd_verdict": rdd.get("verdict"),
    }

    # ---- 护栏 A：冷却 ----
    st = _load_adjust_state()
    n_cycles = _count_distinct_cycles()
    last_idx = st.get("last_adjust_cycle_idx")
    if last_idx is not None and (n_cycles - int(last_idx)) < cooldown_cycles:
        return {
            **base_payload,
            "adjust": False,
            "suggested": round(cur, 4),
            "cooldown": True,
            "reason": (
                f"冷却中: 距上次调整仅 {n_cycles - int(last_idx)} 个周期 "
                f"(< {cooldown_cycles})，维持现阈值"
            ),
        }

    # ---- 护栏 B：迟滞（需连续 N 次同方向）----
    same = st.get("last_direction") == direction
    cnt = (int(st.get("same_dir_count") or 0) + 1) if same else 1
    if cnt < hysteresis:
        _save_adjust_state(
            {
                "last_direction": direction,
                "same_dir_count": cnt,
                "last_adjust_cycle_idx": last_idx,
                "updated_at": _now_iso(),
            }
        )
        return {
            **base_payload,
            "adjust": False,
            "suggested": round(cur, 4),
            "hysteresis_count": cnt,
            "hysteresis_need": hysteresis,
            "reason": f"迟滞未满足: 同向计数 {cnt}/{hysteresis}，维持现阈值",
        }

    # ---- 允许调整 ----
    suggested = max(_CONF_MIN, min(_CONF_MAX, target))
    # 单步限幅复核（clip 之后再夹一次步长，防边界处跳变）
    suggested = max(cur - _MAX_STEP, min(cur + _MAX_STEP, suggested))
    _save_adjust_state(
        {
            "last_direction": direction,
            "same_dir_count": 0,
            "last_adjust_cycle_idx": n_cycles,
            "last_value": round(suggested, 4),
            "updated_at": _now_iso(),
        }
    )

    return {
        **base_payload,
        "adjust": abs(suggested - cur) > 1e-9,
        "suggested": round(suggested, 4),
        "bounds": [_CONF_MIN, _CONF_MAX],
        "max_step": _MAX_STEP,
        "note": "本建议不写任何生产配置；须经既有 auto_apply 门控与 A/B 才可落地",
    }
