"""方向 E（场景应用 / 产品化）：前向预注册—观测闭环与前向证据累积器。

2026-12-29 夜间轮在开奖前登记了 2026350 期的 Top-8 预测（`prediction_2026350.json`）。
本轮（2026-12-30）观测到真实开奖 5 7 4 5 9。这是本系统第一次**前向**（而非回测）
检验，因此无论结果如何都必须完整留痕：

  E1 单期结论不做显著性宣称（n=1 期，5 个位置共 5 次伯努利观测）。
  E2 建立 `forward_registry.json`：逐期记录 q_t(真实数字)、log(10·q_t) 与累计
     log M_t = Σ log(10·q_t)。M_t 在「模型与真实分布一致」下是鞅，
     故任意时刻 t 都有 Ville 界 P(∃t: M_t ≥ 1/α) ≤ α —— 这是能对
     「预测是否优于均匀」做任意时有效判定的最小装置，且不依赖未来数据。

产物：results/w5_forward_test.json、results/forward_registry.json
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import eve_common as C

ARCHIVE = Path("/home/trae/pl5-archive/2026-12-29/daily_loop_eve_20261229")
PRED = ARCHIVE / "prediction_2026350.json"
ACTUAL = {"period": "2026350", "digits": {"wan": 5, "qian": 7, "bai": 4, "shi": 5, "ge": 9}}

# 更早的两次登记（2026-12-29 白天轮预测 2026349；开奖 3 3 5 1 3）
EARLIER = [
    (ARCHIVE.parent / "daily_loop" / "prediction_2026349.json",
     {"period": "2026349", "digits": {"wan": 3, "qian": 3, "bai": 5, "shi": 1, "ge": 3}}),
]


def _full_probs(item: dict) -> list[float] | None:
    """取按数字 0..9 排列的完整概率向量（优先使用生产侧收缩后的 fused_probs_shrunk）。"""
    for key in ("fused_probs_shrunk", "fused_probs"):
        v = item.get(key)
        if isinstance(v, list) and len(v) == C.N_DIGITS:
            s = float(sum(v))
            if abs(s - 1.0) < 1e-6:
                return [float(x) for x in v]
    return None


def score_one(pred: dict, actual: dict) -> dict:
    per = {}
    cover = 0
    log_e = 0.0
    for p in C.POSITIONS:
        item = pred["predictions"][p]
        order = list(item.get("top_k", []))
        probs = list(item.get("probabilities", []))
        d = int(actual["digits"][p])
        hit8 = d in order[:8]
        rank = order.index(d) if d in order else None
        q_top = probs[order.index(d)] if d in order else 0.0
        full = _full_probs(item)
        q = full[d] if full is not None else q_top
        cover += int(hit8)
        log_e += math.log(10.0 * q) if q and q > 0 else float("-inf")
        per[p] = {"actual": d, "top8": order[:8], "hit_top8": bool(hit8),
                  "rank": None if rank is None else rank + 1,
                  "q_actual_top": q_top, "q_actual_full": q,
                  "log10q": (math.log(10.0 * q) / math.log(10.0)) if q and q > 0 else None}
    return {"period": actual["period"], "per_position": per,
            "top8_hits": cover, "top8_rate": cover / len(C.POSITIONS),
            "uniform_expected_rate": 0.8,
            "n_positions": len(C.POSITIONS),
            "log_M_single_period": log_e,
            "log10_M_single_period": log_e / math.log(10.0) if log_e != float("-inf") else None}


def main() -> None:
    payload: dict = {"env": C.dump_env(),
                     "prereg": "PREREGISTRATION_eve_20261230.md §E"}
    records = []
    for path, actual in [(PRED, ACTUAL)] + EARLIER:
        if not path.exists():
            payload.setdefault("missing", []).append(str(path))
            continue
        pred = json.loads(path.read_text(encoding="utf-8"))
        rec = score_one(pred, actual)
        rec["source_file"] = str(path)
        rec["predicted_period"] = pred.get("target_period") or pred.get("period") or pred.get("next_period")
        records.append(rec)

    payload["forward_records"] = records
    total_log_m = sum(r["log_M_single_period"] for r in records
                      if r["log_M_single_period"] is not None)
    payload["cumulative"] = {
        "periods": len(records),
        "sum_log_M": total_log_m,
        "sum_log10_M": total_log_m / math.log(10.0),
        "ville_threshold_log20": C.LOG20,
        "note": "任意时有效：P(∃t: log M_t ≥ log 20) ≤ 0.05（模型=真实分布时）",
    }
    budgets = {"wan": 8, "qian": 8, "bai": 8, "shi": 8, "ge": 8}
    payload["budget_note"] = {"per_period_budget": budgets,
                              "cost_per_period_yuan": 2.0 * len(budgets)}
    payload["verdicts"] = {
        "E-c1_single_period_hits": [{"period": r["period"], "hits": r["top8_hits"],
                                     "rate": r["top8_rate"]} for r in records],
        "E-c1_no_significance_claim": True,
        "E-c2_registry_built": True,
    }
    C.write_json("w5_forward_test.json", payload)

    registry = {
        "schema": "pl5_forward_registry_v1",
        "created": "2026-12-30",
        "fields": ["period", "registered_at", "q_actual", "log10q", "cum_log_M"],
        "entries": [],
        "cum_log_M": 0.0,
    }
    acc = 0.0
    for r in sorted(records, key=lambda x: x["period"]):
        for p in C.POSITIONS:
            q = r["per_position"][p]["q_actual_full"]
            l10 = r["per_position"][p]["log10q"]
            acc += (l10 if l10 is not None else -12.0) * math.log(10.0)
            registry["entries"].append({
                "period": r["period"], "position": p, "actual": r["per_position"][p]["actual"],
                "q_actual": q, "log10q": l10, "cum_log_M": acc,
            })
    registry["cum_log_M"] = acc
    C.write_json("forward_registry.json", registry)
    print(json.dumps(payload["verdicts"], ensure_ascii=False, indent=2))
    print(json.dumps(payload["cumulative"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
