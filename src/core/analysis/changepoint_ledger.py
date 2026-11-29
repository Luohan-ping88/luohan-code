#!/usr/bin/env python3
"""
changepoint_ledger.py — 号码变化点事件台账与后验甄别（智能自学习·知识积累要素）

==========================================================
动机（客户诉求的精确落地）
==========================================================
客户要求智能自学习模块"自动分析研究数据中号码的变化点，从中找出突破口"。
StructuralBreakMonitor（范式二）已能逐周期检测短窗 digit 频率偏离并落盘
state + 摘要 ledger（breakout_detected 布尔），但存在三个缺口：

  1. 摘要级记录：只记"本期是否有突破"，不记"哪个位置、哪些数字、何时开始、
     持续多久"——事件生命周期信息丢失，知识无法跨周期积累。
  2. 无后验甄别：变化点消失后，从不回溯验证"该事件的超频数字在事件关闭后
     的 K 期内是继续超频(突破口)还是回归均匀(噪声)"——突破口甄别无从谈起。
  3. 无消费方：structural_break_ledger.jsonl 仅写不读。

本模块补齐三点（纯观测/落盘，不改任何预测数值/权重/top_k）：

  - 事件生命周期：open（首次检出）→ persist（持续，更新 last_seen/强度）→
    close（不再显著）。落盘 logs/changepoint_events.json（状态文档，原子写）
    + logs/changepoint_events_history.jsonl（append-only 审计流）。
  - 后验甄别：事件关闭后取其后 K 期真实开奖，计算超频数字实测频率 vs 均匀
    0.10，给描述性 verdict：continue（均值 >0.12，疑似真结构）/ neutral /
    revert（<0.10，均值回归，未达准入门）。诚实标注：这是描述性统计而非显著性
    断言——【2026-09-02 勘误】原引"Layer B 边际偏离对下期零预测力已有实证"
    表述过度：该实证只押了动量方向（over_digits 继续超频），回归方向从未检验；
    且 7709 期复核显示 over_digits 下期命中 0.2555~0.2737 ≈ 随机基线
    0.2629~0.2645（并非原记的"≈0.2"）。正确结论是"方向未定"而非"零预测力"。
    本台账的作用是长期积累证据；方向裁决移交 Layer D2，机会是否存在由
    Layer D4 回复力总闸（VR+Hurst）判定；任何"真突破口"的最终裁定必须
    经验回放 merit 的样本外 Wilson 下界门，绝不因单事件改生产。
  - 洞察输出：summary + breakthrough_candidates（verdict=continue 的历史
    事件），供 self_learning 生成 changepoint_insight 建议与知识简报消费。

设计纪律：
  - 全程防御式，任何异常不阻断调用方（feedback_learning 主链）；
  - 只写 logs/ 下自有文件，绝不触碰 latest.json/pkl 等运行进程读写文件；
  - i.i.d. 0.80 长期基线认知不变：系统是"变化感知器"，不是 KPI 追逐器。
"""
from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import os
from typing import Any

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

# 【O-32 批次0 2026-09-30】原 logging.getLogger(__name__) 不在 PL5 命名空间，
# 其 INFO 会被 root handler（level=WARNING）静默丢弃 —— 本模块 L308
# 「[变化点台账] 同步完成」是台账成功的**唯一正向留痕**，实测 system.log 0 行，
# 导致复检只能看到失败(313/370)、永远无法证明同步成功。
# 改用 get_logger(__name__)：DetailFormatter 只剥离开头的 "PL5."，
# 渲染出的源标签与原来**逐字符相同**（零台账 grep 风险），但 INFO 可落盘。
# （import logging 保留但已无属性引用，见下方 noqa）
logger = get_logger(__name__)

_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
_STATE_PATH = os.path.join(_ROOT, "models", "structural_break_state.json")
_HISTORY_TXT = os.path.join(_ROOT, "data", "raw", "pl5_history.txt")
_EVENTS_PATH = os.path.join(_ROOT, "logs", "changepoint_events.json")
_HISTORY_JSONL = os.path.join(_ROOT, "logs", "changepoint_events_history.jsonl")

_POST_VERIFY_K = 10          # 事件关闭后回溯期数

# 【2026-10-06 零假设验伪修正】原 _CONTINUE_THRESHOLD = 0.12 是拍脑袋值，从未校准。
# 实测口径：scripts/verify_selflearn_pattern_null.py —— 用**纯均匀随机数字**
# （i.i.d. 零假设：不存在任何模式）喂**真实生产函数** _post_verify，trials=6000：
#     零假设下 mean_over_freq 分布: mean=0.1006  P50=0.1000  P75=0.1333
#                                   P90=0.1667  P95=0.2000  P99=0.2333
#     阈值 0.12 → continue 误报率 34.83%   ← 旧值：三分之一纯噪声被记为「疑似真结构」
#     阈值 0.20 → continue 误报率  1.23%   ← 新值：对齐零分布 P95
# 真实台账实测（logs/changepoint_events.json, n=37）：关闭后超频数字实测频率
# **均值恰为 0.1000 = 均匀基线**，且 36/37 事件 adj_p_value > 0.05 → 与零假设不可区分。
# 故把「疑似真结构」判据对齐零分布 P95，杜绝把抽样噪声记成突破口。
_CONTINUE_THRESHOLD = 0.20   # = 零分布 P95；> 此值才记 continue（误报 ~1.2%）
_NULL_P95_OVER_FREQ = 0.20   # 冻结的零分布 P95（审计/回归锁用，勿随意改）
_REVERT_THRESHOLD = 0.10     # < 0.10 → revert(均值回归)
_UNITY = 0.10


def _now() -> str:
    return now_utc8().isoformat(timespec="seconds")


def _load_events_doc() -> dict[str, Any]:
    """读事件状态文档（缺失/损坏时自愈为空结构）。"""
    default = {"schema_version": "1.0", "updated_at": None, "events": []}
    if not os.path.exists(_EVENTS_PATH):
        return default
    try:
        with open(_EVENTS_PATH, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        if not isinstance(d, dict) or not isinstance(d.get("events"), list):
            return default
        d.setdefault("schema_version", "1.0")
        return d
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[ChangepointLedger] 事件文档读取失败，自愈为空: %s", e)
        return default


def _save_events_doc(doc: dict[str, Any], history_records: list[dict] | None = None) -> None:
    """原子写状态文档 + append 审计流。"""
    doc["updated_at"] = _now()
    atomic_write_json(_EVENTS_PATH, doc)
    if history_records:
        try:
            with open(_HISTORY_JSONL, "a", encoding="utf-8") as fh:
                fh.writelines(json.dumps(rec, ensure_ascii=False, default=str) + "\n" for rec in history_records)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[ChangepointLedger] 审计流写入失败(非阻断): %s", e)


def _load_state() -> dict[str, Any] | None:
    if not os.path.exists(_STATE_PATH):
        return None
    try:
        with open(_STATE_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[ChangepointLedger] 监测 state 读取失败: %s", e)
        return None


def _load_periods_digits() -> tuple[list[int], dict[str, list[int]]] | None:
    """读历史文件，返回 (periods 升序, {pos: digits})。格式与 StructuralBreakMonitor 一致。"""
    if not os.path.exists(_HISTORY_TXT):
        return None
    periods: list[int] = []
    cols: dict[str, list[int]] = {p: [] for p in _POSITIONS}
    try:
        with open(_HISTORY_TXT, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 7:
                    continue
                try:
                    period = int(parts[0])
                    digits = [int(parts[2 + i]) for i in range(5)]
                except (ValueError, IndexError):
                    logger.warning('[silent-except] src/core/analysis/changepoint_ledger.py:L127 in _load_periods_digits: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                    continue
                periods.append(period)
                for pos, d in zip(_POSITIONS, digits):
                    cols[pos].append(d)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[ChangepointLedger] 历史读取失败: %s", e)
        return None
    if not periods:
        return None
    return periods, cols


def _extract_active(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """从监测 state 提取当前活跃变化点指纹。

    判定口径（与 monitor 主判定一致）：位置主窗 FDR 显著且偏离方向为超频
    (deviation_strength>0)；跨位置共识位（breakout_positions）无条件纳入。
    指纹 = (position, 排序后 over_digits 元组) —— 同位同数字集视为同一事件。
    """
    active: dict[str, dict[str, Any]] = {}
    per = state.get("per_position_short") or {}
    consensus = state.get("breakout_positions") or {}
    for pos in _POSITIONS:
        entry = per.get(pos) or {}
        prim = entry.get("primary") or {}
        sig = bool(prim.get("fdr_significant"))
        strength = float(prim.get("deviation_strength") or 0.0)
        over = sorted(int(d) for d in (prim.get("over_digits") or []))
        cons = consensus.get(pos) or {}
        if (not sig or strength <= 0) and not cons:
            continue
        key = f"{pos}|{','.join(map(str, over))}"
        active[key] = {
            "position": pos,
            "over_digits": over,
            "under_digits": sorted(int(d) for d in (prim.get("under_digits") or [])),
            "deviation_strength": round(strength, 4),
            "adj_p_value": prim.get("adj_p_value"),
            "structure_S": (entry.get("conditional_edge") or {}).get("current_S"),
            "consensus": bool(cons),
            "layer": state.get("breakout_layer"),
        }
    return active


def _post_verify(event: dict[str, Any], periods: list[int], cols: dict[str, list[int]]) -> dict[str, Any]:
    """对已关闭事件做后验甄别：关闭点后 K 期超频数字实测频率 vs 0.10。

    描述性 verdict（非显著性断言，诚实标注）：
      continue — 关闭后超频数字均值频率仍 > _CONTINUE_THRESHOLD（疑似真结构，
                 进入 breakthrough_candidates，长期积累待经验回放 Wilson 门裁定）；
      revert   — < _REVERT_THRESHOLD（均值回归，按噪声结案）；
      neutral  — 其余。
    """
    close_idx = int(event.get("close_index", -1))
    if close_idx < 0 or close_idx + 1 >= len(periods):
        return {"verdict": "pending", "reason": "insufficient_periods"}
    post = close_idx + 1
    seg = list(range(post, min(post + _POST_VERIFY_K, len(periods))))
    if not seg:
        return {"verdict": "pending", "reason": "insufficient_periods"}
    pos = event["position"]
    over = event.get("over_digits") or []
    if not over:
        return {"verdict": "pending", "reason": "no_over_digits"}
    freqs = []
    for d in over:
        col = cols.get(pos) or []
        if post + len(seg) > len(col):
            break
        freq = sum(1 for i in seg if col[i] == d) / len(seg)
        freqs.append(freq)
    if not freqs:
        return {"verdict": "pending", "reason": "data_unavailable"}
    mean_freq = sum(freqs) / len(freqs)
    if mean_freq > _CONTINUE_THRESHOLD:
        verdict = "continue"
    elif mean_freq < _REVERT_THRESHOLD:
        verdict = "revert"
    else:
        verdict = "neutral"
    return {
        "verdict": verdict,
        "mean_over_freq": round(mean_freq, 4),
        "per_digit_freq": {str(d): round(f, 4) for d, f in zip(over, freqs)},
        "n_periods": len(seg),
        "post_periods": [int(periods[i]) for i in seg[:3]] + ["..."],
        # 【2026-10-06】自带零假设基准，使每条 verdict 可自证是否真的超出噪声
        "continue_threshold": _CONTINUE_THRESHOLD,
        "null_baseline": {
            "uniform_expect": _UNITY,          # i.i.d. 下任一数字频率期望
            "p95_over_freq": _NULL_P95_OVER_FREQ,
            "exceeds_null_p95": bool(mean_freq > _NULL_P95_OVER_FREQ),
        },
        "note": "描述性统计非显著性断言；continue 仅代表长期积累的候选证据，生产裁定须经经验回放 Wilson 门",
    }


def update_changepoint_ledger() -> dict[str, Any]:
    """主入口：同步事件生命周期 + 触发到期后验甄别。防御式，永远返回 dict。

    在 feedback_learning 任务中 StructuralBreakMonitor.monitor() 之后调用。
    """
    result: dict[str, Any] = {"ok": False, "opened": 0, "persisted": 0, "closed": 0, "verified": 0}
    try:
        state = _load_state()
        if not state:
            result["error"] = "monitor_state_unavailable"
            return result
        doc = _load_events_doc()
        events: list[dict[str, Any]] = doc.get("events", [])
        active = _extract_active(state)
        now = _now()
        history: list[dict[str, Any]] = []

        # 1) 同步生命周期
        seen_keys = set()
        for ev in events:
            if ev.get("status") != "open":
                continue
            key = f"{ev['position']}|{','.join(map(str, ev.get('over_digits') or []))}"
            seen_keys.add(key)
            if key in active:
                cur = active.pop(key)
                ev["last_seen"] = now
                ev["last_deviation_strength"] = cur["deviation_strength"]
                ev["last_structure_S"] = cur.get("structure_S")
                ev["n_windows_observed"] = int(ev.get("n_windows_observed", 1)) + 1
                ev["consensus"] = ev.get("consensus", False) or cur.get("consensus", False)
                result["persisted"] += 1
                history.append({"ts": now, "action": "persist", "event_id": ev["event_id"]})
            else:
                ev["status"] = "closed"
                ev["closed_at"] = now
                # close_index 待第 2 步用历史长度统一回填
                result["closed"] += 1
                history.append({"ts": now, "action": "close", "event_id": ev["event_id"]})
        for key, cur in active.items():
            ev = {
                "event_id": f"cp-{now.replace(':', '').replace('-', '')}-{cur['position']}",
                "status": "open",
                "opened_at": now,
                "last_seen": now,
                "first_index": None,
                "close_index": None,
                "n_windows_observed": 1,
                **cur,
            }
            events.append(ev)
            result["opened"] += 1
            history.append({"ts": now, "action": "open", "event_id": ev["event_id"], **cur})

        # 2) 索引对齐（open 事件首次/关闭事件末次的数组下标，供后验回溯）
        pd = _load_periods_digits()
        if pd:
            periods, cols = pd
            n = len(periods)
            {p: i for i, p in enumerate(periods)}
            # state.generated_at 对应"最近已开奖期"，即数组末位
            for ev in events:
                if ev.get("first_index") is None and ev.get("status") in ("open", "closed"):
                    ev["first_index"] = n - 1
                if ev.get("status") == "closed" and ev.get("close_index") in (None, -1):
                    ev["close_index"] = n - 1

            # 3) 后验甄别：closed 且无结论(或仍 pending 等数据)的事件
            for ev in events:
                _pv = ev.get("post_verify") or {}
                if ev.get("status") == "closed" and (not _pv or _pv.get("verdict") == "pending"):
                    pv = _post_verify(ev, periods, cols)
                    ev["post_verify"] = pv
                    if pv.get("verdict") != "pending":
                        result["verified"] += 1
                        history.append(
                            {
                                "ts": now,
                                "action": "verify",
                                "event_id": ev["event_id"],
                                "verdict": pv.get("verdict"),
                                "mean_over_freq": pv.get("mean_over_freq"),
                            }
                        )

        _save_events_doc(doc, history)
        result["ok"] = True
        result["open_events"] = sum(1 for e in events if e.get("status") == "open")
        result["total_events"] = len(events)
        logger.info(
            "[变化点台账] 同步完成: 新开=%d 持续=%d 关闭=%d 后验甄别=%d 活跃=%d/%d",
            result["opened"], result["persisted"], result["closed"],
            result["verified"], result.get("open_events", 0), result["total_events"],
        )
    except Exception as e:
        logger.warning("[变化点台账] 更新失败(非阻断): %s", e, exc_info=True)
        result["error"] = str(e)
    return result


def get_changepoint_insight() -> dict[str, Any]:
    """产出变化点洞察摘要（供 self_learning 建议与知识简报消费）。只读。"""
    out: dict[str, Any] = {
        "available": False,
        "open_events": [],
        "summary": {"total": 0, "open": 0, "closed": 0, "continue": 0, "revert": 0, "neutral": 0, "pending": 0},
        "breakthrough_candidates": [],
        "honesty_note": (
            "变化点台账为事件级观测与后验甄别：verdict=continue 是描述性候选证据，"
            "非显著性断言；最终生产裁定必须经验回放 merit 样本外 Wilson 下界门。"
            "【2026-09-02 勘误】Layer B 实证只押了动量方向，结论应为『方向未定』"
            "而非『零预测力』；方向交 Layer D2 裁决，机会存在性交 Layer D4 回复力总闸。"
        ),
    }
    try:
        doc = _load_events_doc()
        events = doc.get("events", [])
        s = out["summary"]
        s["total"] = len(events)
        for ev in events:
            st = ev.get("status")
            if st == "open":
                s["open"] += 1
                out["open_events"].append(
                    {
                        "event_id": ev.get("event_id"),
                        "position": ev.get("position"),
                        "over_digits": ev.get("over_digits"),
                        "opened_at": ev.get("opened_at"),
                        "n_windows_observed": ev.get("n_windows_observed"),
                        "last_deviation_strength": ev.get("last_deviation_strength"),
                    }
                )
            elif st == "closed":
                s["closed"] += 1
                pv = (ev.get("post_verify") or {})
                v = pv.get("verdict", "pending")
                if v in s:
                    s[v] += 1
                if v == "continue":
                    out["breakthrough_candidates"].append(
                        {
                            "event_id": ev.get("event_id"),
                            "position": ev.get("position"),
                            "over_digits": ev.get("over_digits"),
                            "opened_at": ev.get("opened_at"),
                            "closed_at": ev.get("closed_at"),
                            "post_mean_over_freq": pv.get("mean_over_freq"),
                        }
                    )
        out["available"] = True
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[变化点台账] 洞察生成失败: %s", e)
        out["error"] = str(e)
    return out


if __name__ == "__main__":
    r = update_changepoint_ledger()
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print(json.dumps(get_changepoint_insight(), ensure_ascii=False, indent=2))
