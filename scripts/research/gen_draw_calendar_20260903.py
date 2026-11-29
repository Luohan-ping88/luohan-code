"""数据驱动生成 config/draw_calendar.json（零硬编码，可每年重跑延展）。

方法：排列五除春节/国庆外每天开奖 → CSV 中相邻开奖日期的「空档」即休市区间。
从 data/processed/pl5_processed.csv 扫描日期间隙，推断 kind（spring/national/other），
写出 config/draw_calendar.json。绝不硬编码"14天/年"。
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]  # F:/PL5
CSV = ROOT / "data" / "processed" / "pl5_processed.csv"
OUT = ROOT / "config" / "draw_calendar.json"

# 已由领域知识/用户确认、但尚未进入 CSV 的「已知休市」（每年数据更新后重跑本脚本，
# 并据此处补登新一年春节/国庆）。仅收录确定无疑的，避免误标开奖日为休市。
# 2026 国庆(10/1–10/4) 因 CSV 截至 09-02 尚未出现，必须显式补入，否则 10/1–10/4
# 新鲜度闸门会误 HOLD。2027 春节待体彩公告后补登。
KNOWN_SUSPENSIONS = [
    {"start": "2026-10-01", "end": "2026-10-04", "kind": "national",
     "note": "国庆休市(用户确认 10/1–10/4，10/5 开奖)；CSV 截至 09-02 尚未出现，显式补入"},
]


def _infer_kind(start: date, end: date) -> str:
    # 国庆：10 月 1–7 附近的空档
    if end.month == 10 and 1 <= end.day <= 7:
        return "national"
    # 春节：1–2 月的空档（农历新年前后）
    if start.month in (1, 2) or end.month in (1, 2):
        return "spring"
    return "other"


def _overlaps(s: dict, others) -> bool:
    s0 = date.fromisoformat(s["start"])
    s1 = date.fromisoformat(s["end"])
    for o in others:
        o0 = date.fromisoformat(o["start"])
        o1 = date.fromisoformat(o["end"])
        if not (s1 < o0 or s0 > o1):
            return True
    return False


def main() -> dict:
    df = pd.read_csv(CSV, usecols=["period", "date"])
    df["d"] = pd.to_datetime(df["date"])
    df = df.sort_values("d").reset_index(drop=True)

    suspensions = []
    for i in range(len(df) - 1):
        cur = df.loc[i, "d"]
        nxt = df.loc[i + 1, "d"]
        gap = (nxt - cur).days
        if gap > 1:
            g_start = cur + pd.Timedelta(days=1)
            g_end = nxt - pd.Timedelta(days=1)
            g_start_d = g_start.date()
            g_end_d = g_end.date()
            kind = _infer_kind(g_start_d, g_end_d)
            suspensions.append(
                {
                    "start": g_start_d.isoformat(),
                    "end": g_end_d.isoformat(),
                    "kind": kind,
                    "days": (g_end_d - g_start_d).days + 1,
                }
            )

    # 合并「已知休市」：仅追加不与数据派生区间重叠者（避免重复/矛盾）
    for s in KNOWN_SUSPENSIONS:
        if not _overlaps(s, suspensions):
            suspensions.append(
                {
                    "start": s["start"],
                    "end": s["end"],
                    "kind": s["kind"],
                    "days": (
                        date.fromisoformat(s["end"]) - date.fromisoformat(s["start"])
                    ).days
                    + 1,
                    "note": s.get("note", ""),
                }
            )

    suspensions.sort(key=lambda x: x["start"])
    cal = {
        "source": "scripts/research/gen_draw_calendar_20260903.py (data/processed/pl5_processed.csv + 已知休市补登)",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "rule": "相邻开奖日期的空档即休市区间；绝不硬编码天数。每年数据更新后重跑本脚本延展，并据公告补登新一年春节/国庆。",
        "suspensions": suspensions,
    }
    OUT.write_text(
        json.dumps(cal, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"wrote {OUT} : {len(suspensions)} suspension intervals")
    # 简要按年汇总
    from collections import defaultdict

    by_year = defaultdict(lambda: {"spring": 0, "national": 0, "other": 0, "n": 0})
    for s in suspensions:
        y = int(s["start"][:4])
        by_year[y][s["kind"]] += s["days"]
        by_year[y]["n"] += 1
    for y in sorted(by_year):
        b = by_year[y]
        print(
            f"  {y}: 春节{b['spring']}天 国庆{b['national']}天 其他{b['other']}天 共{b['n']}段"
        )
    return cal


if __name__ == "__main__":
    main()
