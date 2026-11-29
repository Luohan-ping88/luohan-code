#!/usr/bin/env python3
"""日循环算力成本审计（只读）：钱花在哪个环节，可检出信息只占多少。

背景
----
2026-10-20 分析结论：Top-8 期望命中率是数学恒等 0.80；「信息」已用序贯检验判为
未检出（BF01≈18）。那么每期 6h+ 的算力里，有多少是在「制造区分度」、多少是在
「产出研究资产」、多少只是 I/O —— 这是唯一还能产生真实收益的优化方向（降本）。

口径纪律
--------
* `[OPERATION_SUCCESS] <OP> | duration=<ms>` 是**精确打点**，可直接聚合。
* `TASK_SCHEDULE` 是**任务级容器**，其 duration 覆盖子操作 ⇒ **与子操作嵌套，
  禁止与其它项相加**，只单列参考。
* 占比分母一律用**主链 wall time**（日志首末时间戳之差），不用各项之和。

用法
----
    venv\\Scripts\\python.exe scripts/cycle_cost_audit.py
    ... --log logs/daily_cycle_run_PROD_20261020.log
    ... --json-out logs/cycle_cost_audit.json

退出码：0 正常；3 日志不可读或无 duration 打点。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 环节分类（改这里就能换口径；未登记的一律进 other 并单列，避免静默丢弃）
PREDICTIVE_OPS = ("FEATURE_ENGINEERING", "PREDICTION", "MODEL_LOAD", "MODEL_SAVE")
DATA_OPS = ("DATA_FETCH", "DATA_PARSE", "EMAIL_SEND")
CONTAINER_OPS = ("TASK_SCHEDULE",)  # 任务级容器，与子操作嵌套，不计入占比

OP_RE = re.compile(r"\[OPERATION_SUCCESS\]\s+([A-Z_]+)\s+\|\s+duration=([0-9.]+)ms(?:\s*\|\s*result=(.*))?")
TS_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\]")
BANNER_RE = re.compile(r"PL5 V[\d.]+ 自动调度器")
# 真·特征工程完成打点（engineer.py 内），与 OPERATION_SUCCESS 标签无关
FE_DONE_RE = re.compile(r"V10\.0 特征工程完成(（缓存）)?: (\d+) 列, 耗时: ([0-9.]+)s")


def _hms(line: str):
    m = TS_RE.match(line)
    if not m:
        return None
    h, mi, s = (int(x) for x in m.groups())
    return h * 3600 + mi * 60 + s


def _aggregate(lines):
    """聚合一段日志行：ops / 真特征工程打点 / 首末时间戳。"""
    ops = {}
    fe_calls = []
    first_ts = last_ts = None
    for line in lines:
        ts = _hms(line)
        if ts is not None:
            if first_ts is None:
                first_ts = ts
            last_ts = ts
        # 打点行常带 [HH:MM:SS] 前缀，不能因时间戳已解析就跳过 OP 解析
        for op, ms, payload in OP_RE.findall(line):
            d = ops.setdefault(op, {"count": 0, "ms": 0.0, "train_like": 0})
            d["count"] += 1
            d["ms"] += float(ms)
            # 【2026-10-21 标签纠错】`FEATURE_ENGINEERING` 这个 OPERATION 的
            # result 里带 positions_trained/models —— 它实际包住的是
            # 「训练 6 模型 × 5 位置」整段，不是特征工程本身。不区分就会把
            # 835s/次当特征工程成本（曾据此得出「特征工程占 70.6% wall」的错结论）。
            if payload and "positions_trained" in payload:
                d["train_like"] += 1
        m = FE_DONE_RE.search(line)
        if m:
            fe_calls.append((bool(m.group(1)), int(m.group(2)), float(m.group(3))))
    return ops, fe_calls, first_ts, last_ts


def _fe_stats(fe_calls, wall):
    """真·特征工程统计（engineer 完成打点，与 OP 标签解耦）。"""
    total = sum(c[2] for c in fe_calls)
    full = [c for c in fe_calls if not c[0]]
    cached = [c for c in fe_calls if c[0]]
    xs = sorted(c[2] for c in full) or [0.0]
    return {
        "calls": len(fe_calls),
        "full_calls": len(full),
        "cached_calls": len(cached),
        "total_seconds": total,
        "share_of_wall": (total / wall) if wall else None,
        "per_call_p50": xs[len(xs) // 2],
        "per_call_max": xs[-1],
        "cols_seen": sorted({c[1] for c in fe_calls}),
    }


def audit(log_path: str):
    if not os.path.isfile(log_path):
        return None

    with open(log_path, encoding="utf-8", errors="ignore") as fh:
        lines = fh.readlines()

    ops, fe_calls, first_ts, last_ts = _aggregate(lines)
    wall = None
    if first_ts is not None and last_ts is not None:
        wall = (last_ts - first_ts) % 86400  # 跨零点

    # 【O-96】单日志文件可含多轮：按调度器 banner 切段，并用**最后一段**
    # 作为「本轮」口径。混在一起算会把两轮的可省时长叠加成假结论。
    bans = [i for i, ln in enumerate(lines) if BANNER_RE.search(ln)]
    segs = [(bans[j], bans[j + 1] if j + 1 < len(bans) else len(lines))
            for j in range(len(bans))]
    last_cycle = None
    if segs:
        a, b = segs[-1]
        _lops, _lfe, _lf, _ll = _aggregate(lines[a:b])
        lwall = ((_ll - _lf) % 86400) if (_lf is not None and _ll is not None) else None
        last_cycle = {
            "start_line": a + 1,
            "wall_seconds": lwall,
            "ops": len(_lops),
            "real_feature_engineering": _fe_stats(_lfe, lwall),
        }

    def _cls(op: str) -> str:
        if op in CONTAINER_OPS:
            return "container"
        if op in PREDICTIVE_OPS:
            return "predictive"
        if op in DATA_OPS:
            return "data_io"
        return "other"

    rows = []
    for op, d in sorted(ops.items(), key=lambda kv: -kv[1]["ms"]):
        sec = d["ms"] / 1000.0
        rows.append(
            {
                "op": op,
                "count": d["count"],
                "seconds": sec,
                "per_call": sec / d["count"] if d["count"] else None,
                "class": _cls(op),
                "share_of_wall": (sec / wall) if wall else None,
                "train_like_count": d.get("train_like", 0),
                # 全部调用都像训练 ⇒ 该 OP 标签名不副实，必须显式告警
                "label_suspect": bool(d["count"] and d.get("train_like", 0) == d["count"]),
            }
        )

    by_class: dict[str, float] = {}
    for r in rows:
        if r["class"] == "container":
            continue
        by_class[r["class"]] = by_class.get(r["class"], 0.0) + r["seconds"]

    label_warnings = [
        "%s 的 %d/%d 次调用 result 含 positions_trained/models ⇒ 实际是"
        "「训练 6 模型×5 位置」整段，非特征工程本身；"
        "真特征工程见 real_feature_engineering" %
        (r["op"], r["train_like_count"], r["count"])
        for r in rows
        if r["label_suspect"]
    ]

    return {
        "log": log_path,
        "wall_seconds": wall,
        "first_ts": first_ts,
        "last_ts": last_ts,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "ops": rows,
        "by_class_seconds": by_class,
        "by_class_share_of_wall": (
            {k: v / wall for k, v in by_class.items()} if wall else {}
        ),
        "real_feature_engineering": _fe_stats(fe_calls, wall),
        "cycles_detected": len(segs) or 1,
        "last_cycle": last_cycle,
        "label_warnings": label_warnings,
        "note": (
            "TASK_SCHEDULE 是任务级容器，duration 覆盖子操作，与各 OP 嵌套，"
            "不可与其它项相加；占比分母统一用主链 wall time。"
            "⛔ 降本判断只认 real_feature_engineering（engineer 完成打点）或 "
            "last_cycle.real_feature_engineering，"
            "不得用 OP 标签 FEATURE_ENGINEERING 的 duration 反推特征工程成本。"
            "⛔ 单日志可含多轮：整文件口径会把两轮相加，判本轮须用 last_cycle。"
        ),
    }


def _fmt_pct(x):
    return f"{x*100:.1f}%" if x is not None else "—"


def main(argv=None):
    ap = argparse.ArgumentParser(description="PL5 日循环算力成本审计（只读）")
    ap.add_argument("--log", default=None, help="主链日志路径；缺省取 logs/ 下最新 daily_cycle_run_*.log")
    ap.add_argument("--json-out", default=os.path.join(ROOT, "logs", "cycle_cost_audit.json"))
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
            print("[COST] 未找到 daily_cycle_run_*.log", file=sys.stderr)
            return 3
        log_path = max(cands, key=os.path.getmtime)

    res = audit(log_path)
    if not res or not res["ops"]:
        print("[COST] 无法解析 duration 打点", file=sys.stderr)
        return 3

    with open(args.json_out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=2)

    if not args.quiet:
        wall = res["wall_seconds"]
        print(f"[COST] {os.path.basename(log_path)}  wall={wall}s ({wall/3600:.2f}h)")
        print(f'       {"OP":<24}{"次数":>6}{"总秒":>10}{"占wall":>9}{"单次":>10}  分类')
        for r in res["ops"]:
            print(
                f'       {r["op"]:<24}{r["count"]:>6}{r["seconds"]:>10.1f}'
                f'{_fmt_pct(r["share_of_wall"]):>9}'
                f'{(r["per_call"] or 0):>10.2f}s  {r["class"]}'
            )
        print("       ── 按类汇总（不含 container）")
        for k, v in sorted(res["by_class_seconds"].items(), key=lambda kv: -kv[1]):
            print(f'       {k:<24}{v:>10.1f}s{_fmt_pct(res["by_class_share_of_wall"].get(k)):>9}')
        fe = res.get("real_feature_engineering") or {}
        lc = res.get("last_cycle") or {}
        lfe = lc.get("real_feature_engineering") or {}
        print(f'       ── 周期切分: 检出 {res.get("cycles_detected")} 轮'
              + (f'（本轮起点行 {lc.get("start_line")}，wall={lc.get("wall_seconds")}s）'
                 if lc else ""))
        use = lfe if lfe.get("calls") else fe
        scope = "本轮" if lfe.get("calls") else "整文件"
        if use.get("calls"):
            print(f"       ── 真·特征工程（{scope}，engineer 完成打点，与 OP 标签解耦）")
            print(f'       调用 {use["calls"]} 次（全量 {use["full_calls"]} / 命中 '
                  f'{use["cached_calls"]}）  合计 {use["total_seconds"]:.1f}s '
                  f'{_fmt_pct(use["share_of_wall"])}  p50 {use["per_call_p50"]:.1f}s')
        for w in res.get("label_warnings") or []:
            print(f"       ⚠️ 标签纠错: {w}")
        print(f'       → {args.json_out}')
    return 0


if __name__ == "__main__":
    sys.exit(main())
