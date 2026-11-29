#!/usr/bin/env python3
"""特征工程「输入指纹」统计（只读）：同一份输入到底被算了几遍、能省多少。

背景
----
`cycle_cost_audit.py` 实测：顶层 `FEATURE_ENGINEERING` **20 次/期、单次 ~827s、
合计 16550s = 70.6% 主链 wall**，而推理只占 0.6%。问题不是"算得慢"，而是"同一份
输入可能被算了多遍"（`deep_strategy_optimization` 一个任务就占 6 次）。

判定依据
--------
`src/core/features/engineer.py:extract_all_features` 入口会打一行
    `[FE-FP] <md5> rows=… last=… draw=… top=… method=… contract=…`
与随后的 `[OPERATION_SUCCESS] FEATURE_ENGINEERING | duration=<ms>` 配对，
即可回答：同一指纹出现几次、每次都花了多少、去重后能省多少。

⛔ 只读：不改任何生产状态。口径上限提示见输出末行。

用法
----
    venv\\Scripts\\python.exe scripts/feature_input_fingerprint.py
    ... --log logs/daily_cycle_run_PROD_20261020.log --json-out logs/fe_fingerprint.json

退出码：0 有数据；3 无 FE-FP 打点（通常是插桩尚未经历一轮主链）或日志不可读。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import OrderedDict, defaultdict
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FP_RE = re.compile(
    r"\[FE-FP\]\s+([0-9a-f]{6,32})\s+rows=(\d+)\s+last=(\S+)\s+draw=(\S+)\s+"
    r"top=(\S+)\s+method=(\S+)\s+contract=(\d)"
)
FE_DUR_RE = re.compile(r"\[OPERATION_SUCCESS\]\s+FEATURE_ENGINEERING\s+\|\s+duration=([0-9.]+)ms")
TASK_RE = re.compile(r"执行任务:\s*([a-z_]+)")
TS_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\]")


def _hms(line):
    m = TS_RE.match(line)
    if not m:
        return None
    h, mi, s = (int(x) for x in m.groups())
    return h * 3600 + mi * 60 + s


def parse(log_path: str):
    """返回 [(task, fingerprint, meta, seconds_or_None), ...]。"""
    rows = []
    pending = None  # (task, fp, meta, ts)
    cur_task = None
    orphans = 0
    if not os.path.isfile(log_path):
        return None
    with open(log_path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            m = TASK_RE.search(line)
            if m:
                cur_task = m.group(1)
            m = FP_RE.search(line)
            if m:
                fp, rows_n, last, draw, top, method, contract = m.groups()
                if pending is not None:
                    orphans += 1  # 上一个指纹没等到 duration（可能异常/中断）
                pending = (
                    cur_task,
                    fp,
                    {
                        "rows": int(rows_n),
                        "last": last,
                        "draw": draw,
                        "top": top,
                        "method": method,
                        "contract": int(contract),
                        "ts": _hms(line),
                    },
                )
                continue
            m = FE_DUR_RE.search(line)
            if m:
                sec = float(m.group(1)) / 1000.0
                if pending is None:
                    # ⛔ 插桩前的旧日志没有 [FE-FP] 行，此时**不得**用占位指纹归组
                    # （否则 20 次会被误并成 1 个"指纹"，得出"可省 95%"的假结论）
                    rows.append((cur_task, None, {}, sec))
                else:
                    rows.append((pending[0], pending[1], pending[2], sec))
                    pending = None
    return {"rows": rows, "orphans": orphans, "dangling": pending}


def summarize(parsed):
    raw_rows = parsed["rows"]
    if not raw_rows:
        return None
    # 仅统计有真实指纹的打点；无指纹的（插桩前日志）单列计数，不参与去重
    rows = [r for r in raw_rows if r[1]]
    n_unfingerprinted = len(raw_rows) - len(rows)
    if not rows:
        return None
    groups: "OrderedDict[str, dict]" = OrderedDict()
    for task, fp, meta, sec in rows:
        g = groups.setdefault(
            fp, {"fingerprint": fp, "meta": meta, "count": 0, "seconds": 0.0, "tasks": defaultdict(int)}
        )
        g["count"] += 1
        g["seconds"] += sec
        g["tasks"][task or "unknown"] += 1

    total = sum(r[3] for r in rows)
    saving = 0.0
    detail = []
    for g in groups.values():
        per_call = g["seconds"] / g["count"] if g["count"] else 0.0
        dup = g["count"] - 1
        save = dup * per_call
        saving += save
        detail.append(
            {
                "fingerprint": g["fingerprint"],
                "meta": g["meta"],
                "count": g["count"],
                "seconds": g["seconds"],
                "per_call": per_call,
                "duplicate_calls": dup,
                "saveable_seconds": save,
                "tasks": dict(g["tasks"]),
            }
        )
    detail.sort(key=lambda d: -d["saveable_seconds"])

    by_task = defaultdict(lambda: {"count": 0, "seconds": 0.0, "fingerprints": set()})
    for task, fp, _meta, sec in rows:
        t = by_task[task or "unknown"]
        t["count"] += 1
        t["seconds"] += sec
        t["fingerprints"].add(fp)
    task_rows = [
        {
            "task": k,
            "calls": v["count"],
            "unique_fingerprints": len(v["fingerprints"]),
            "seconds": v["seconds"],
            "intra_task_duplicates": v["count"] - len(v["fingerprints"]),
        }
        for k, v in sorted(by_task.items(), key=lambda kv: -kv[1]["seconds"])
    ]

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "calls": len(rows),
        "unique_fingerprints": len(groups),
        "total_seconds": total,
        "saveable_seconds": saving,
        "saveable_ratio": (saving / total) if total else None,
        "groups": detail,
        "by_task": task_rows,
        "orphans": parsed["orphans"],
        "dangling": bool(parsed["dangling"]),
        "unfingerprinted_calls": n_unfingerprinted,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="PL5 特征工程输入指纹统计（只读）")
    ap.add_argument("--log", default=None)
    ap.add_argument("--json-out", default=os.path.join(ROOT, "logs", "fe_fingerprint.json"))
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    log_path = args.log
    if not log_path:
        logs_dir = os.path.join(ROOT, "logs")
        cands = [
            os.path.join(logs_dir, n)
            for n in os.listdir(logs_dir)
            if n.startswith("daily_cycle_run_") and n.endswith(".log")
        ]
        if not cands:
            print("[FEFP] 未找到 daily_cycle_run_*.log", file=sys.stderr)
            return 3
        log_path = max(cands, key=os.path.getmtime)

    parsed = parse(log_path)
    if parsed is None:
        print(f"[FEFP] 日志不可读: {log_path}", file=sys.stderr)
        return 3
    res = summarize(parsed)
    if res is None:
        print(
            "[FEFP] 该日志无有效 [FE-FP] 指纹 —— 插桩于 2026-10-20 加入，"
            f"需等下一轮主链（23:01 起）产出后再跑。"
            f"（本日志有 {len(parsed['rows'])} 条特征工程打点，但均无指纹行，"
            "**不得**用占位指纹推算可省时长）",
            file=sys.stderr,
        )
        return 3

    res["log"] = log_path
    with open(args.json_out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=2)

    if not args.quiet:
        print(f"[FEFP] {os.path.basename(log_path)}")
        print(f"       调用 {res['calls']} 次 / 唯一指纹 {res['unique_fingerprints']} 个 / "
              f"合计 {res['total_seconds']:.1f}s")
        print(f"       **若同指纹只算一次，可省 {res['saveable_seconds']:.1f}s "
              f"（{res['saveable_ratio']*100:.1f}% 的特征工程耗时）**")
        print(f'       {"指纹":<14}{"次数":>5}{"总秒":>10}{"单次":>9}{"可省":>10}  任务')
        for g in res["groups"][:10]:
            print(f'       {g["fingerprint"]:<14}{g["count"]:>5}{g["seconds"]:>10.1f}'
                  f'{g["per_call"]:>9.1f}{g["saveable_seconds"]:>10.1f}  '
                  + ",".join(f"{k}x{v}" for k, v in g["tasks"].items())[:44])
        print(f'       {"任务":<32}{"次数":>5}{"唯一指纹":>9}{"总秒":>10}{"任务内重复":>11}')
        for t in res["by_task"]:
            print(f'       {t["task"]:<32}{t["calls"]:>5}{t["unique_fingerprints"]:>9}'
                  f'{t["seconds"]:>10.1f}{t["intra_task_duplicates"]:>11}')
        if res["orphans"]:
            print(f'       ⚠️ {res["orphans"]} 个指纹未等到 duration（异常/中断）')
        print(f'       → {args.json_out}')
    return 0


if __name__ == "__main__":
    sys.exit(main())
