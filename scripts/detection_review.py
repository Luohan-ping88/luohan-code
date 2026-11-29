"""检测层 30 轮复盘（只读）：回答"预注册的三路，有没有一路曾经接近过门限"。

背景
----
`src/core/detection/framework.py` 每周期往 `logs/detection_ledger.jsonl` 追加一行。
单看某一轮没有意义（本来就没信号）；**看 30 轮才知道**：

* 如果 30 轮里没有任何 CANDIDATE、且最小 q 一直很远（>0.2），那说明这三路
  **在当前数据量下结构上没有希望**——此时正确的动作是转去提高样本效率/换数据源，
  而不是继续加检验（加检验只会让 BH 门限更严）。
* 如果有过 CANDIDATE，就继续，并按状态机的连续计数走。

判定口径（写死，不许每轮改）
--------------------------
    rounds = 台账里的**不同日期数**（同一天手工重跑不重复计）
    rounds < 30                        -> INSUFFICIENT_ROUNDS
    任一预注册检测器出现过 CANDIDATE    -> CONTINUE
    否则 min_q < 0.20                  -> CONTINUE_WEAK（曾接近过门限）
    否则                               -> PIVOT_RECOMMENDED

只读：不写 models/、不改检测器、不产生任何 apply 动作。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:      # 允许 `python scripts/detection_review.py` 直接运行
    sys.path.insert(0, str(ROOT))

from src.core.config import LOGS_DIR  # noqa: E402
from src.core.utils.logger import get_logger  # noqa: E402

logger = get_logger(__name__)

LEDGER_PATH = Path(LOGS_DIR) / "detection_ledger.jsonl"
STATE_PATH = Path(LOGS_DIR) / "detection_state.json"
REVIEW_PATH = Path(LOGS_DIR) / "detection_review.json"

MIN_ROUNDS = 30
NEAR_MISS_Q = 0.20
PREREGISTERED = ("marginal_pooled_recent", "top8_max_gate", "run_k1_pooled")


def summarize(records: list[dict[str, Any]], min_rounds: int = MIN_ROUNDS) -> dict[str, Any]:
    """把台账记录汇总成每路的轮数/判定分布/最小 q。"""
    by_date: dict[str, dict] = {}
    for rec in records:
        ts = str(rec.get("ts") or "")
        if not ts:
            continue
        by_date[ts[:10]] = rec          # 同一天多条 -> 保留最后一条（重跑覆盖）

    rounds = len(by_date)
    per: dict[str, dict] = {}
    for sid in PREREGISTERED:
        verdicts: Counter[str] = Counter()
        qs: list[float] = []
        for rec in by_date.values():
            v = (rec.get("verdicts") or {}).get(sid)
            if v:
                verdicts[v] += 1
            q = (rec.get("q") or {}).get(sid)
            if isinstance(q, (int, float)):
                qs.append(float(q))
        per[sid] = {
            "rounds": sum(verdicts.values()),
            "verdicts": dict(verdicts),
            "n_candidate": verdicts.get("CANDIDATE", 0),
            "min_q": min(qs) if qs else None,
            "median_q": (sorted(qs)[len(qs) // 2] if qs else None),
        }
    return {
        "rounds": rounds,
        "min_rounds": min_rounds,
        "dates": sorted(by_date)[:5] + (["…"] if rounds > 5 else []),
        "per_detector": per,
    }


def decide(summary: dict[str, Any]) -> tuple[str, str]:
    """按写死的口径给结论。"""
    rounds = int(summary.get("rounds") or 0)
    if rounds < int(summary.get("min_rounds") or MIN_ROUNDS):
        need = int(summary["min_rounds"]) - rounds
        return "INSUFFICIENT_ROUNDS", f"已记录 {rounds} 轮，还需约 {need} 轮（每周期 +1）"

    per = summary.get("per_detector") or {}
    if any((v.get("n_candidate") or 0) > 0 for v in per.values()):
        hits = [k for k, v in per.items() if (v.get("n_candidate") or 0) > 0]
        return "CONTINUE", f"出现过 CANDIDATE：{hits}；按状态机继续跟踪"

    best = None
    for sid, v in per.items():
        if v.get("min_q") is not None and (best is None or v["min_q"] < best[1]):
            best = (sid, v["min_q"])
    if best and best[1] < NEAR_MISS_Q:
        return "CONTINUE_WEAK", f"未出 CANDIDATE，但 {best[0]} 的最小 q={best[1]:.4f} < {NEAR_MISS_Q}，曾接近门限"
    return ("PIVOT_RECOMMENDED",
            "30 轮内 0 个 CANDIDATE 且最小 q 远高于门限 ⇒ 当前数据量下这三路结构上无望；"
            "应转向提高样本效率或换数据源，而非继续增加检验")


def load_records(path: Path = LEDGER_PATH) -> list[dict]:
    if not path.exists():
        return []
    out: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as exc:
            logger.warning("[detection_review] 跳过损坏台账行: %s", exc)
    return out


def run() -> dict[str, Any]:
    records = load_records()
    summary = summarize(records)
    verdict, reason = decide(summary)
    state = {}
    if STATE_PATH.exists():
        try:
            state = json.loads(STATE_PATH.read_text(encoding="utf-8")).get("detectors", {})
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("[detection_review] state 读取失败: %s", exc)
    review = {
        "schema": "pl5.detection_review/1.0",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "summary": summary,
        "state": state,
        "verdict": verdict,
        "reason": reason,
        "policy": {"min_rounds": MIN_ROUNDS, "near_miss_q": NEAR_MISS_Q,
                   "rule": "rounds<30→INSUFFICIENT; 有过CANDIDATE→CONTINUE; min_q<0.2→CONTINUE_WEAK; 否则 PIVOT"},
    }
    REVIEW_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = REVIEW_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(REVIEW_PATH)
    return review


def _main() -> int:
    rv = run()
    s = rv["summary"]
    print(f"[DETECTION-REVIEW] 轮数 {s['rounds']}/{s['min_rounds']}  判定={rv['verdict']}")
    print(f"  理由: {rv['reason']}")
    print(f"{'检测器':<26}{'轮数':>6}{'CANDIDATE':>10}{'min_q':>9}{'median_q':>10}")
    for sid, v in s["per_detector"].items():
        mq = f"{v['min_q']:.4f}" if v["min_q"] is not None else "-"
        md = f"{v['median_q']:.4f}" if v["median_q"] is not None else "-"
        print(f"{sid:<26}{v['rounds']:>6}{v['n_candidate']:>10}{mq:>9}{md:>10}")
    print(f"→ {REVIEW_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
