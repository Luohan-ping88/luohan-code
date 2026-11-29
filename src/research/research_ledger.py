#!/usr/bin/env python3
"""
research_ledger.py — 追加式科研台账

沉淀所有跑过的假设及其校正后证据。这是「纯科研平台」的记忆体:
- 留下每一次探索（无论成败），便于复现与趋势观察。
- 不删除 BELOW_GATE 记录（含历史落盘的旧名 NO_EDGE 记录）—— 它们本身就是
  「当前样本未达准入门」证据的一部分，**不等于**该信号被判定为噪声。
"""

from __future__ import annotations

import json
import logging
import os

from src.research.experiment_runner import ResearchRecord

logger = logging.getLogger("PL5.src.research.research_ledger")

LEDGER_PATH = os.path.join("logs", "research_ledger.jsonl")


def append_record(rec: ResearchRecord) -> None:
    os.makedirs(os.path.dirname(LEDGER_PATH), exist_ok=True)
    with open(LEDGER_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
    logger.info("ledger append: %s / %s -> %s", rec.logic, rec.feature_combo, rec.verdict)


def load_ledger() -> list[dict]:
    if not os.path.exists(LEDGER_PATH):
        return []
    out: list[dict] = []
    with open(LEDGER_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    logger.warning('[silent-except] src/research/research_ledger.py:L42 in load_ledger: json.JSONDecodeError 异常被静默吞掉，已留痕', exc_info=True)
                    continue
    return out


def summary() -> dict:
    recs = load_ledger()
    edges = [r for r in recs if r.get("edge_detected")]
    return {
        "total": len(recs),
        "edges_detected": len(edges),
        "edges": [
            {
                "hypothesis": r.get("hypothesis"),
                "logic": r.get("logic"),
                "combo": r.get("feature_combo"),
                "k": r.get("k"),
                "p_perm": r.get("p_perm"),
            }
            for r in edges
        ],
    }
