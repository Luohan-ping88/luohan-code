#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OC 重活（--provider prod 门二真实回测）**窗口守卫运行器**（子进程 + 自带上限）。

背景（实测 2026-10-14）：门二全量配对回测需逐执行器拟合 held-out 预测器，**单轮 >15min
仍未完成**（疑似长时间静默）。故本运行器：
- 只在**安全窗**跑（见 oc_window_guard）；
- 用子进程 + `--max-seconds` **自带硬上限**（超时即停并留痕），避免挂死。

仅离线；**不改生产预测**（OC_APPLY_ENABLED 恒 False）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.observability.oc_window_guard import (  # noqa: E402
    in_heavy_block,
    pre_audit_lock_active,
    should_defer,
)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="OC 重活窗口守卫运行器（--provider prod，子进程自带上限）")
    ap.add_argument("--repo", default=str(_ROOT))
    ap.add_argument("--out", default=None, help="输出目录（默认 <repo>/logs/oc_apply_prod）")
    ap.add_argument("--check-only", action="store_true", help="只评估守卫, 不跑")
    ap.add_argument("--force", action="store_true", help="绕过窗口守卫")
    ap.add_argument("--max-seconds", type=int, default=600, help="子进程硬上限（默认 600s）")
    args = ap.parse_args(argv)

    repo = Path(args.repo)
    out = Path(args.out) if args.out else repo / "logs" / "oc_apply_prod"
    out.mkdir(parents=True, exist_ok=True)

    now = datetime.now()
    lock = pre_audit_lock_active(repo) if not args.force else None
    defer, reason = should_defer(now, lock=lock, force=args.force)

    print("=" * 74)
    print("OC 重活窗口守卫运行器")
    print(f"  now={now:%Y-%m-%d %H:%M}  in_heavy_block={in_heavy_block(now)}  pre_audit_lock={lock}")
    print(f"  decision: {'DEFER' if defer else 'PROCEED'}  reason={reason}  max_seconds={args.max_seconds}")
    print("=" * 74)

    if args.check_only:
        return 0
    if defer:
        print("⏸  非安全窗（或审计门持有）→ 推迟重活，不执行。")
        return 0

    cmd = [sys.executable, str(_ROOT / "scripts" / "run_oc_apply.py"),
           "--repo", str(repo), "--out", str(out), "--provider", "prod"]
    t0 = time.time()
    status, rc, tail = "completed", 0, []
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=args.max_seconds)
        rc = int(proc.returncode)
        tail = (proc.stdout or "").splitlines()[-10:]
    except subprocess.TimeoutExpired:
        status, rc = f"timeout>{args.max_seconds}s", 124
    except Exception as e:
        status, rc = f"error:{e!r}", 1

    rec = {
        "ts": time.time(), "ts_iso": now.isoformat(), "status": status, "rc": rc,
        "in_heavy_block": in_heavy_block(now), "pre_audit_lock": lock,
        "elapsed_sec": round(time.time() - t0, 1), "max_seconds": args.max_seconds,
        "out_dir": str(out), "tail": tail,
    }
    report = out / f"windowed_report_{now:%Y%m%d_%H%M%S}.json"
    report.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"status={status} rc={rc} elapsed={rec['elapsed_sec']}s -> {report}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
