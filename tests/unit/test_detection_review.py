"""[检测复盘] 30 轮判定的口径测试：同日去重、CANDIDATE 优先、近失手阈值、样本不足。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
_spec = importlib.util.spec_from_file_location("detection_review", ROOT / "scripts" / "detection_review.py")
dr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dr)


def _rec(date: str, q: float, verdict: str = "NO_SIGNAL") -> dict:
    return {
        "ts": f"{date}T06:20:00+08:00",
        "verdicts": {sid: verdict for sid in dr.PREREGISTERED},
        "q": {sid: q for sid in dr.PREREGISTERED},
        "n": {sid: 10000 for sid in dr.PREREGISTERED},
        "mde_pp": {sid: 1.2 for sid in dr.PREREGISTERED},
    }


def _recs(n_days: int, q: float, verdict: str = "NO_SIGNAL", start: int = 1) -> list[dict]:
    return [_rec(f"2026-{11 + (start + i) // 28:02d}-{(start + i) % 28 + 1:02d}", q, verdict)
            for i in range(n_days)]


def test_same_day_reruns_counted_once():
    recs = [_rec("2026-10-23", 0.6), _rec("2026-10-23", 0.5), _rec("2026-10-24", 0.4)]
    s = dr.summarize(recs, min_rounds=30)
    assert s["rounds"] == 2
    # 同日保留最后一条 -> 10-23 记 0.5
    assert s["per_detector"]["marginal_pooled_recent"]["min_q"] == 0.4


def test_insufficient_rounds():
    s = dr.summarize(_recs(3, 0.6), min_rounds=30)
    v, reason = dr.decide(s)
    assert v == "INSUFFICIENT_ROUNDS"
    assert "27" in reason


def test_candidate_wins_even_if_min_q_high():
    recs = _recs(30, 0.6)
    recs[5] = _rec("2026-12-06", 0.03, verdict="CANDIDATE")
    s = dr.summarize(recs, min_rounds=30)
    v, _ = dr.decide(s)
    assert v == "CONTINUE"
    assert s["per_detector"]["marginal_pooled_recent"]["n_candidate"] == 1


def test_near_miss_gives_continue_weak():
    s = dr.summarize(_recs(30, 0.18), min_rounds=30)
    v, reason = dr.decide(s)
    assert v == "CONTINUE_WEAK"
    assert "0.18" in reason


def test_pivot_when_all_far_from_threshold():
    s = dr.summarize(_recs(30, 0.62), min_rounds=30)
    v, reason = dr.decide(s)
    assert v == "PIVOT_RECOMMENDED"
    assert "样本效率" in reason


def test_empty_ledger_is_insufficient():
    s = dr.summarize([], min_rounds=30)
    v, _ = dr.decide(s)
    assert v == "INSUFFICIENT_ROUNDS"
    assert s["rounds"] == 0
