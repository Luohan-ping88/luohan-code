"""日循环触发器看门狗（只读）：当天过了触发宽限期仍无 start 记录 ⇒ 判触发器失效。

背景（2026-12-14）：`PL5_Cloud_DailyCycle` 计划任务丢失导致当日循环未启动，
旧口径把「01:00 无 start」一律写成「未到启动点」，延误发现。本脚本提供硬告警：

    python scripts/guard/cycle_trigger_watchdog.py            # 默认 01:00 + 10 分钟宽限
    python scripts/guard/cycle_trigger_watchdog.py --expected 01:00 --grace 10

退出码：0=已启动或未到触发点；3=触发器失效（过了宽限期仍无 start）；2=参数错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / "logs" / "cloud_daily_cycle_history.jsonl"


def check_trigger(
    history_path: Path | str,
    now: datetime | None = None,
    expected: str = "01:00",
    grace_minutes: int = 10,
) -> dict:
    """返回 {status, started_at, deadline, detail}；status ∈ ok/pending/trigger_failure。"""
    now = now or datetime.now().astimezone()
    today = now.date().isoformat()
    hh, mm = (int(x) for x in expected.split(":"))
    deadline = now.replace(hour=hh, minute=mm, second=0, microsecond=0) + timedelta(
        minutes=grace_minutes
    )

    started_at = None
    try:
        lines = Path(history_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            rec = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(rec, dict) or rec.get("event") != "start":
            continue
        ts = rec.get("started_at") or rec.get("start_time")
        if isinstance(ts, str) and ts[:10] == today:
            started_at = ts  # 取当天最后一次 start（含手动补跑）

    if started_at:
        return {
            "status": "ok",
            "started_at": started_at,
            "deadline": deadline.isoformat(),
            "detail": f"今日 {today} 已启动（含手动补跑）",
        }
    if now < deadline:
        return {
            "status": "pending",
            "started_at": None,
            "deadline": deadline.isoformat(),
            "detail": f"未到触发点（{expected} + {grace_minutes} 分钟宽限）",
        }
    return {
        "status": "trigger_failure",
        "started_at": None,
        "deadline": deadline.isoformat(),
        "detail": (
            f"ALERT {today} 已过 {deadline.strftime('%H:%M')} 仍无 start 记录，"
            "判定触发器失效：检查计划任务 PL5_Cloud_DailyCycle 是否存在/被禁用"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PL5 日循环触发器看门狗（只读）")
    ap.add_argument("--expected", default="01:00", help="每日触发时刻 HH:MM，默认 01:00")
    ap.add_argument("--grace", type=int, default=10, help="宽限分钟数，默认 10")
    ap.add_argument("--history", default=str(HISTORY), help="history jsonl 路径")
    args = ap.parse_args(argv)

    res = check_trigger(args.history, expected=args.expected, grace_minutes=args.grace)
    print(json.dumps(res, ensure_ascii=False))
    if res["status"] == "trigger_failure":
        print(res["detail"], file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
