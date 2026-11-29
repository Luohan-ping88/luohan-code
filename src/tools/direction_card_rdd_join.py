#!/usr/bin/env python
"""SG-15 / T17 · 方向卡反事实台账 RDD JOIN 脚本。

把「方向卡采纳决策」(logs/experience_replay/counterfactual_ledger.jsonl, kind==
direction_card_decision) 与真实开奖战绩 (prediction_records.jsonl, kind==
prediction_outcome) 按 target_period JOIN，输出：
  - 采纳组（accepted=True，即落地的 L1 偏置）vs 未采纳组（skipped / accepted=False）
    的 Top-8 命中率 + Wilson 95% 区间 + 区间重叠；
  - 区间重叠 = 两组战绩无显著差异 = 该指导未带来增益（允许结论为「未达准入门」）。
  - 附带 RDD 思路：阈值（此处为采纳/未采纳的边界）附近是否出现战绩跳跃。

用法:
    py -3.12 src/tools/direction_card_rdd_join.py [--json out.json]
退出码: 0 = 成功（无论是否有结论）；仅 I/O 致命错误才非 0。
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from pathlib import Path
from typing import Any

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.learning.counterfactual_ledger import (  # noqa: E402
    _PREDICTION_FILE,  # type: ignore
    read_card_decisions,
)

logging.basicConfig(level=logging.INFO, format="[rdd_join] %(message)s")
logger = get_logger(__name__)

_Z = 1.96


def _load_outcomes_by_period() -> dict[int, float]:
    """从 prediction_records.jsonl 按 target_period 读取真实 Top-8 命中率（0~1）。"""
    rates: dict[int, float] = {}
    if not _PREDICTION_FILE.exists():
        return rates
    try:
        with open(_PREDICTION_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[direction_card_rdd_join] 行处理异常已跳过: {_e}")
                    continue
                if r.get("kind") != "prediction_outcome":
                    continue
                tp = r.get("target_period")
                hr = r.get("hit_results") or {}
                if tp is None or not isinstance(hr, dict) or not hr:
                    continue
                try:
                    key = int(tp)
                except (TypeError, ValueError) as _e:
                    logger.warning(f"[direction_card_rdd_join] 行处理异常已跳过: {_e}")
                    continue
                hits = sum(
                    1 for v in hr.values() if isinstance(v, dict) and v.get("top8_hit")
                )
                rates[key] = hits / float(len(hr))
    except Exception as exc:  # pragma: no cover  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"读取 prediction_records 失败: {exc}")
    return rates


def _wilson(successes: float, total: int) -> dict[str, float]:
    if total <= 0:
        return {"rate": 0.0, "lo": 0.0, "hi": 0.0, "n": 0}
    p = successes / total
    denom = 1.0 + _Z * _Z / total
    centre = (p + _Z * _Z / (2 * total)) / denom
    margin = (
        _Z * math.sqrt(p * (1 - p) / total + _Z * _Z / (4 * total * total)) / denom
    )
    return {
        "rate": round(p, 4),
        "lo": round(max(0.0, centre - margin), 4),
        "hi": round(min(1.0, centre + margin), 4),
        "n": total,
    }


def _group_rates(decisions: list[dict], outcomes: dict[int, float]) -> tuple[list[float], list[float]]:
    adopted: list[float] = []
    skipped: list[float] = []
    for d in decisions:
        tp = d.get("target_period")
        if tp is None:
            continue
        try:
            rate = outcomes.get(int(tp))
        except (TypeError, ValueError):
            rate = None
        if rate is None:
            continue
        (adopted if bool(d.get("accepted")) else skipped).append(rate)
    return adopted, skipped


def run_rdd_join() -> dict[str, Any]:
    decisions = read_card_decisions()
    outcomes = _load_outcomes_by_period()
    adopted, skipped = _group_rates(decisions, outcomes)

    res: dict[str, Any] = {
        "n_card_decisions": len(decisions),
        "n_outcomes": len(outcomes),
        "n_joined": len(adopted) + len(skipped),
        "adopted": _wilson(sum(adopted), len(adopted)),
        "skipped": _wilson(sum(skipped), len(skipped)),
    }
    a, s = res["adopted"], res["skipped"]
    res["intervals_overlap"] = bool(
        a["n"] and s["n"] and a["lo"] <= s["hi"] and s["lo"] <= a["hi"]
    )
    res["delta_rate"] = round(a["rate"] - s["rate"], 4)
    if not (a["n"] + s["n"]):
        res["verdict"] = "暂无可 JOIN 样本（需先有方向卡决策 + 对应期真实开奖战绩）"
    elif res["intervals_overlap"]:
        res["verdict"] = (
            "采纳组与未采纳组战绩区间重叠：该方向指导未显现增益"
            "（允许结论为「未达准入门」，不构成真伪裁决）"
        )
    else:
        res["verdict"] = "采纳组与未采纳组战绩区间分离：方向指导似带来增益，建议继续观测"
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="方向卡反事实 RDD JOIN")
    ap.add_argument("--json", type=str, default=None, help="可选：输出 JSON 报告到此路径")
    args = ap.parse_args()

    report = run_rdd_join()
    print("=" * 70)
    print("方向卡反事实台账 · 采纳组 vs 未采纳组 RDD JOIN")
    print("=" * 70)
    print(f"方向卡决策记录数 : {report['n_card_decisions']}")
    print(f"真实战绩期数     : {report['n_outcomes']}")
    print(f"成功 JOIN 样本   : {report['n_joined']}")
    print(
        f"采纳组   Top8命中 : rate={report['adopted']['rate']}  "
        f"Wilson[{report['adopted']['lo']}, {report['adopted']['hi']}]  n={report['adopted']['n']}"
    )
    print(
        f"未采纳组 Top8命中 : rate={report['skipped']['rate']}  "
        f"Wilson[{report['skipped']['lo']}, {report['skipped']['hi']}]  n={report['skipped']['n']}"
    )
    print(f"区间重叠         : {report['intervals_overlap']}")
    print(f"Δ命中率          : {report['delta_rate']}")
    print(f"结论             : {report['verdict']}")
    print("=" * 70)

    if args.json:
        try:
            Path(args.json).parent.mkdir(parents=True, exist_ok=True)
            with open(args.json, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=2)
            logger.info(f"报告已写出: {args.json}")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"写出 JSON 失败: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
