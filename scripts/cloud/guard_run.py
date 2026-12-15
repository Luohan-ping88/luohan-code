"""方案 A：幂等日循环执行器（防双跑 + 缺跑补跑）。

systemd timer、cron、人工三者都调用本脚本，由它统一裁决是否真的执行：
  1. 文件锁：同一时刻只允许一个实例（跨调度器、跨进程）；
  2. 幂等：当天已有 start 记录就跳过（``--force`` 强制重跑）；
  3. 补跑：已过计划时刻且当天没有 start 记录 → 立即执行；
  4. 失败可见：当天已开跑但最近一轮不健康时返回 1，让 unit 变红并触发告警。

退出码：0=已执行且成功 / 无需执行；1=本轮失败或当天已失败；2=环境/参数错误。

用法：
    python scripts/cloud/guard_run.py                 # 由 timer/cron 调用
    python scripts/cloud/guard_run.py --dry-run       # 只看决策
    python scripts/cloud/guard_run.py --force         # 强制重跑
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.cloud import policy  # noqa: E402

CYCLE_ENTRY = "scripts/run_cloud_daily_cycle.py"
HISTORY_REL = Path("logs") / "cloud_daily_cycle_history.jsonl"
LOCK_REL = Path("logs") / ".pl5_cycle.lock"


def acquire_lock(path: Path):
    """非阻塞独占锁；已被占用返回 None。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "a+")
    except OSError:
        return None
    try:
        # 锁文件为空时先写 1 字节：Windows 的 msvcrt.locking 要求锁定区域存在，
        # 否则会抛 OSError 被误判为"已被占用"，导致永远跳过执行。
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(" ")
            fh.flush()
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def read_records(history_path: Path) -> list[dict]:
    try:
        text = history_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return policy.parse_history(text)


def run_cycle(root: Path) -> int:
    """以仓库根为 cwd 执行日循环，继承 stdout/stderr。"""
    proc = subprocess.run(
        [sys.executable, CYCLE_ENTRY],
        cwd=str(root),
        check=False,
    )
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 云端日循环幂等执行器")
    parser.add_argument("--repo", default=str(_ROOT), help="仓库根目录")
    parser.add_argument(
        "--schedule-hour",
        type=int,
        default=policy.DEFAULT_SCHEDULE_HOUR,
        help="计划触发小时（本地时区）",
    )
    parser.add_argument(
        "--grace-minutes",
        type=int,
        default=policy.DEFAULT_GRACE_MINUTES,
        help="到点后的判定余量（分钟）",
    )
    parser.add_argument("--force", action="store_true", help="忽略当天已完成记录，强制重跑")
    parser.add_argument("--dry-run", action="store_true", help="只输出决策，不执行")
    parser.add_argument("--now", default="", help="覆盖当前时间（ISO8601，便于复现）")
    args = parser.parse_args(argv)

    root = Path(args.repo).resolve()
    if not (root / CYCLE_ENTRY).exists():
        print(json.dumps({"error": f"入口不存在: {root / CYCLE_ENTRY}"}, ensure_ascii=False))
        return 2

    now = None
    if args.now:
        now = policy.parse_ts(args.now)
        if now is None:
            print(json.dumps({"error": f"无法解析 --now: {args.now}"}, ensure_ascii=False))
            return 2

    lock = acquire_lock(root / LOCK_REL)
    if lock is None:
        print(
            json.dumps({"run": False, "reason": "another_instance_running"}, ensure_ascii=False)
        )
        return 0

    try:
        records = read_records(root / HISTORY_REL)
        decision = policy.decide_run(
            records,
            now=now,
            schedule_hour=args.schedule_hour,
            grace_minutes=args.grace_minutes,
            force=args.force,
        )
        print(json.dumps({"decision": decision}, ensure_ascii=False))

        if not decision["run"]:
            return int(decision.get("exit_code") or 0)
        if args.dry_run:
            return 0

        code = run_cycle(root)
        print(json.dumps({"cycle_exit_code": code}, ensure_ascii=False))
        return 0 if code == 0 else 1
    finally:
        try:
            lock.close()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
