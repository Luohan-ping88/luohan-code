"""audit gate 锁 CLI ——「先修复后启动」的门控操作工具。

客户要求（2026-09-05 23:11）：22:00 锚点体系不变，但主链必须等启动前
全自动排查修复彻底完成后再拉起。本工具管理 logs/pre_cycle_audit.lock，
guard / sentinel 拉起 pipeline 前会检查该锁（单一真源
monitor/pl5_proc_utils.pre_audit_lock_active()）。

子命令:
  create                 创建/刷新锁（排查进行中语义，blocked=false）
  release                释放锁（GATE_PASS，guard 将恢复常规自愈拉起主链）
  block --reason R [--until ISO8601]   GATE_BLOCK：禁拉起直至 valid_until（默认次日 21:00）
  status                 打印锁内容与 active 判定

用法示例（自动化第一步）:
  venv/Scripts/python.exe scripts/audit_gate_lock.py create
"""
import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "monitor")):
    if p not in sys.path:
        sys.path.insert(0, p)

from pl5_proc_utils import (  # noqa: E402
    PRE_AUDIT_LOCK_PATH,
    pre_audit_lock_active,
    write_audit_lock,
)
import logging


def cmd_create(args):
    payload = write_audit_lock(blocked=False, reason="pre-cycle audit running")
    print(f"LOCK_CREATED {PRE_AUDIT_LOCK_PATH.name} pid={payload['pid']} created={payload['created']}")
    return 0


def cmd_release(args):
    data = None
    try:
        data = __import__("json").loads(PRE_AUDIT_LOCK_PATH.read_text(encoding="utf-8"))
    except Exception:
        logging.getLogger(__name__).warning('[silent-except] scripts/audit_gate_lock.py:L44 in cmd_release: Exception 异常被静默吞掉，已留痕', exc_info=True)
        pass
    if data and data.get("blocked"):
        print("LOCK_STILL_BLOCKED -> 拒绝 release（GATE_BLOCK 状态须用 block --until 覆盖或等过期）")
        return 2
    try:
        PRE_AUDIT_LOCK_PATH.unlink()
        print("LOCK_RELEASED -> guard/sentinel 恢复常规自愈（60s~5min 内拉起主链）")
        return 0
    except FileNotFoundError:
        print("LOCK_ABSENT -> 无锁可释放（视为已释放）")
        return 0
    except OSError as e:
        print(f"LOCK_RELEASE_FAIL {e}")
        return 1


def cmd_block(args):
    until = args.until
    if not until:
        until = (datetime.now() + timedelta(days=1)).replace(
            hour=21, minute=0, second=0, microsecond=0
        ).isoformat(timespec="seconds")
    write_audit_lock(blocked=True, valid_until=until, reason=args.reason)
    print(f"LOCK_BLOCKED until={until} reason={args.reason}")
    return 0


def cmd_status(args):
    active = pre_audit_lock_active()
    exists = PRE_AUDIT_LOCK_PATH.exists()
    print(f"lock_exists={exists} lock_active={active}")
    if exists:
        try:
            print(PRE_AUDIT_LOCK_PATH.read_text(encoding="utf-8"))
        except OSError as e:
            print(f"read_fail {e}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="PL5 pre-cycle audit gate lock")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("create").set_defaults(fn=cmd_create)
    sub.add_parser("release").set_defaults(fn=cmd_release)
    bp = sub.add_parser("block")
    bp.add_argument("--reason", required=True)
    bp.add_argument("--until", default=None, help="ISO8601，默认次日 21:00")
    bp.set_defaults(fn=cmd_block)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
