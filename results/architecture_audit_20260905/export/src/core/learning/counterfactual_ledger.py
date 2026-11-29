# -*- coding: utf-8 -*-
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
import math
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import logging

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

    return datetime.now().isoformat(timespec="seconds")


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    """容错读取 jsonl：坏行跳过，绝不因单条损坏阻断分析。"""
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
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
                    logging.getLogger(__name__).warning('[silent-except] src/core/learning/counterfactual_ledger.py:L107 in _read_jsonl: Exception 异常被静默吞掉，已留痕', exc_info=True)
                    continue
    except Exception:
        return out
    return out


def _append(rec: Dict[str, Any]) -> bool:
    """append-only 单行落盘（追加写不存在半截替换问题，fsync 后返回）。"""
    try:
        _REPLAY_DIR.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            with open(_DECISION_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                f.flush()
                os.fsync(f.fileno())
        return True
    except Exception:
        return False


def record_decision(
    cycle: str,
    category: str,
    confidence_level: float,
    priority: int,
    adopted: bool,
    reason: str = "",
    suggestion_id: Optional[str] = None,
    thresholds: Optional[Dict[str, Any]] = None,
    target_period: Optional[int] = None,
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


# ---- 目标期号推断（2026-08-29 P2：把 JOIN 键从 cycle 升级为 target_period）----
# 背景：原按 cycle(日期) 与经验回放库 JOIN。若 self_evolve(记决策) 与
# reconcile(回填战绩) **跨午夜**，两者落在不同 cycle 而 JOIN 不上 -> 样本静默损失。
# target_period(期号) 是天然唯一键，不受跨午夜影响。
# 设计：不依赖调用方透传（避免改主链），由本模块自行推断；带**日缓存**避免重复 I/O；
#       推断失败返回 None -> 分析时自动回退 cycle 口径，不影响正确性。
_TP_CACHE: Dict[str, Any] = {"date": None, "value": None}


def _current_target_period() -> Optional[int]:
    """尽力推断当前预测目标期号(=最新已开奖期号+1)。失败返回 None。

    pl5_history.txt 行格式: "<期号> <日期> d0 d1 d2 d3 d4 ..."，故第 1 列为期号。
    """
    today = datetime.now().strftime("%Y-%m-%d")
    if _TP_CACHE.get("date") == today:
        return _TP_CACHE.get("value")
    val = None
    try:
        path = _ROOT / "data" / "raw" / "pl5_history.txt"
        last = None
        if path.exists():
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    parts = line.split()
                    if not parts:
                        continue
                    try:
                        last = int(parts[0])
                    except (ValueError, IndexError):
                        logging.getLogger(__name__).warning('[silent-except] src/core/learning/counterfactual_ledger.py:L201 in _current_target_period: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                        continue
        val = (last + 1) if last is not None else None
    except Exception:
        val = None
    _TP_CACHE["date"] = today
    _TP_CACHE["value"] = val
    return val


def _load_outcomes_by_cycle() -> Dict[str, float]:
    """从经验回放库读取每个 cycle 的真实 Top-8 命中率（0~1）。

    hit_results 形如 {"wan": {"top8_hit": True}, ...}（位置键型）。
    """
    rates: Dict[str, float] = {}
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


def _load_outcomes_by_period() -> Dict[int, float]:
    """按 target_period 读取真实 Top-8 命中率。

    期号是比日期更可靠的 JOIN 键：不受 self_evolve / reconcile 跨午夜影响。
    """
    rates: Dict[int, float] = {}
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
            logging.getLogger(__name__).warning('[silent-except] src/core/learning/counterfactual_ledger.py:L244 in _load_outcomes_by_period: (TypeError, ValueError) 异常被静默吞掉，已留痕', exc_info=True)
            continue
        hits = sum(1 for v in hr.values() if isinstance(v, dict) and v.get("top8_hit"))
        rates[key] = hits / float(len(hr))
    return rates


def _group_by_cycle(decisions: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """按 cycle 分组决策记录；非 decision 类型跳过。"""

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for d in decisions:
        if d.get("kind") != "decision":
            continue
        grouped.setdefault(str(d.get("cycle")), []).append(d)
    return grouped


def _wilson(successes: float, total: int) -> Dict[str, float]:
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


def counterfactual_merit(min_samples: int = 30) -> Dict[str, Any]:
    """反事实战绩对比：采纳组 vs 跳过组，各自对应 cycle 的真实命中率。

    分组口径：某 cycle 只要有 >=1 条被采纳的决策即归"采纳组"，
    否则（该 cycle 建议全被跳过）归"跳过组"。

    返回两组的样本量 / 命中率 / Wilson 95% 区间 / 区间是否重叠。
    区间重叠 = 两组战绩无显著差异 = 当前阈值切割可能不含信息。
    """
    decisions = _read_jsonl(_DECISION_FILE)
    # 【2026-08-29 P2】双键 JOIN：优先 target_period（不受跨午夜影响），回退 cycle
    outcomes_c = _load_outcomes_by_cycle()
    outcomes_p = _load_outcomes_by_period()
    adopted_rates: List[float] = []
    skipped_rates: List[float] = []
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
        if any(bool(d.get("adopted")) for d in decs):
            adopted_rates.append(hr)
        else:
            skipped_rates.append(hr)

    res = {
        "adopted": _wilson(sum(adopted_rates), len(adopted_rates)),
        "skipped": _wilson(sum(skipped_rates), len(skipped_rates)),
        "min_samples": min_samples,
        "sufficient": (len(adopted_rates) + len(skipped_rates)) >= min_samples,
        # JOIN 口径可观测：by_period 越多说明期号键生效，跨午夜样本损失越少
        "join": {"by_period": join_by_period, "by_cycle": join_by_cycle},
    }
    a, s = res["adopted"], res["skipped"]
    # 区间重叠 => 无显著差异 => 阈值可能在误杀（或阈值根本不含信息）
    res["intervals_overlap"] = bool(a["n"] and s["n"] and a["lo"] <= s["hi"] and s["lo"] <= a["hi"])
    res["delta_rate"] = round(a["rate"] - s["rate"], 4)
    return res


def threshold_discontinuity_test(
    margin: float = 0.10,
    min_samples: int = _MIN_SAMPLES_FOR_RDD,
) -> Dict[str, Any]:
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
                logging.getLogger(__name__).warning('[silent-except] src/core/learning/counterfactual_ledger.py:L357 in threshold_discontinuity_test: Exception 异常被静默吞掉，已留痕', exc_info=True)
                continue

    # 【2026-08-29 P2】双键 JOIN：优先 target_period，回退 cycle
    outcomes_c = _load_outcomes_by_cycle()
    outcomes_p = _load_outcomes_by_period()
    band_lo, band_hi = cur_thr - margin, cur_thr + margin

    def in_band(d: Dict[str, Any]) -> bool:
        """决策的 confidence_level 是否落在 RDD 带宽内；解析失败视为不在带内。"""

        try:
            return band_lo <= float(d.get("confidence_level") or 0.0) <= band_hi
        except Exception:
            return False

    adopted_rates: List[float] = []
    skipped_rates: List[float] = []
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
    res: Dict[str, Any] = {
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


def _load_adjust_state() -> Dict[str, Any]:
    """读取阈值调整状态（迟滞计数 / 上次调整位置）。损坏时返回空 dict。"""
    if not _ADJUST_STATE_FILE.exists():
        return {}
    try:
        with open(_ADJUST_STATE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_adjust_state(st: Dict[str, Any]) -> None:
    """持久化调整状态（优先原子写；失败退化为普通写；再失败静默）。

    状态丢失只影响迟滞/冷却计数，不影响阈值计算的正确性（最坏情况是重新计数）。
    """
    try:
        _REPLAY_DIR.mkdir(parents=True, exist_ok=True)
        from src.core.utils.atomic_io import atomic_write_json

        atomic_write_json(_ADJUST_STATE_FILE, st)
    except Exception:
        try:
            with open(_ADJUST_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False, indent=2)
        except Exception as e:
            import sys as _sw; print(f"[counterfactual_ledger.py:L449] 静默异常已留痕: {e!r}", file=_sw.stderr)


def _count_distinct_cycles() -> int:
    """账本中不同 cycle(日期) 的数量——用作冷却期的"周期刻度"。"""
    return len(
        {str(r.get("cycle")) for r in _read_jsonl(_DECISION_FILE) if r.get("cycle")}
    )


def suggest_threshold_adjustment(
    min_samples: int = _MIN_SAMPLES_FOR_ADJUST,
    hysteresis: int = DEFAULT_HYSTERESIS,
    cooldown_cycles: int = DEFAULT_COOLDOWN_CYCLES,
) -> Dict[str, Any]:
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
    if not cf.get("sufficient"):
        return {
            "adjust": False,
            "evidence": "insufficient",
            "current": cur,
            "suggested": cur,
            "reason": f"样本不足({cf['adopted']['n'] + cf['skipped']['n']} < {min_samples})，维持现阈值",
        }

    overlap = bool(rdd.get("intervals_overlap"))
    skipped_better = cf["delta_rate"] < 0  # 跳过组战绩反而更好 => 阈值在误杀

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
        "evidence": "sufficient",
        "action": action,
        "direction": direction,
        "current": round(cur, 4),
        "counterfactual": {
            "adopted": cf["adopted"],
            "skipped": cf["skipped"],
            "delta_rate": cf["delta_rate"],
            "intervals_overlap": cf["intervals_overlap"],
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