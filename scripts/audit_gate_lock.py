"""audit gate 锁 CLI ——「先修复后启动」的门控操作工具。

客户要求（2026-09-05 23:11，2026-10-08 改锚）：日循环锚点体系已平移至 23:01
（+1h1m 整体联动），但主链必须等启动前全自动排查修复彻底完成后再拉起。
本工具管理 logs/pre_cycle_audit.lock，
guard / sentinel 拉起 pipeline 前会检查该锁（单一真源
monitor/pl5_proc_utils.pre_audit_lock_active()）。

子命令:
  create                 创建/刷新锁（排查进行中语义，blocked=false）
  release                释放锁（GATE_PASS，guard 将恢复常规自愈拉起主链）
  block --reason R [--until ISO8601]   GATE_BLOCK：禁拉起直至 valid_until（默认次日 22:01，即新窗口 23:01 前 1h 缓冲）
  status                 打印锁内容与 active 判定

用法示例（自动化第一步）:
  venv/Scripts/python.exe scripts/audit_gate_lock.py create
"""
import argparse
import os
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from datetime import datetime, timedelta
from pathlib import Path
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "monitor")):
    if p not in sys.path:
        sys.path.insert(0, p)

import logging  # noqa: F401, E402  # O-32 保留历史导入

from pl5_proc_utils import (  # noqa: E402
    PRE_AUDIT_LOCK_FRESH_SEC,
    PRE_AUDIT_LOCK_PATH,
    pre_audit_lock_active,
    write_audit_lock,
)

# 审计/wrapper 进程的 cmdline 标识（用于 pid 复用防护）
_AUDIT_CMDLINE_TOKENS = ("pre_cycle_deep_audit", "run_audit_clean")


def _live_audit_holder():
    """当前门锁是否被一个**存活的审计进程**持有。

    返回 (pid, cmdline) 或 None。只读，绝不删锁（fresh/stale 判定是 guard 单源）。
    """
    import json as _json
    import time as _time

    try:
        data = _json.loads(PRE_AUDIT_LOCK_PATH.read_text(encoding="utf-8"))
        age = _time.time() - PRE_AUDIT_LOCK_PATH.stat().st_mtime
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:  # 损坏/不可读 -> 无法判定 -> 按无人持有
        print(f"[audit_gate_lock] ⚠️ 门锁不可读（按无人持有）: {e!r}", file=sys.stderr)
        return None
    if age > PRE_AUDIT_LOCK_FRESH_SEC:
        return None
    pid = (data or {}).get("pid")
    if not pid:
        return None
    try:
        import psutil
    except ImportError as e:  # 未装 psutil：无法做进程身份判定
        print(f"[audit_gate_lock] ⚠️ 缺少 psutil，按无人持有: {e!r}", file=sys.stderr)
        return None
    try:
        if not psutil.pid_exists(int(pid)):
            return None
        cmd = " ".join(psutil.Process(int(pid)).cmdline() or [])
    except (psutil.Error, ValueError, TypeError) as e:
        # psutil.Error 覆盖 NoSuchProcess/AccessDenied/ZombieProcess；
        # ValueError/TypeError：pid 非法
        print(f"[audit_gate_lock] ⚠️ 持锁进程身份判定失败（按无人持有）: {e!r}", file=sys.stderr)
        return None
    if not any(t in cmd for t in _AUDIT_CMDLINE_TOKENS):
        return None
    return (pid, cmd)


def cmd_create(args):
    """创建/刷新门锁。

    [O-93·A1 2026-10-17] 拒绝覆写**他人正在持有**的锁：
    历史缺陷 = create 无条件以自身 pid 覆写，而调用方常是寿命只有数秒的一次性
    进程（AI 自动化第一步）。覆写后锁里记的是一个随即消失的 pid，
    run_audit_clean 的幂等守卫据 pid 存活判定就会得出「无人持锁」→ 放行第二轮
    审计 → 两轮审计互相覆盖 exit.json/报告。故此处先做「活持有者」检查。
    本进程自己持有时（重复 create）照常刷新；`--force` 可显式绕过。
    """
    if not getattr(args, "force", False):
        # [N-1] GATE_BLOCK 未过期 -> 拒绝降级为「排查中」锁。
        # BLOCK 是「存在问题禁止启动」的放行裁决，只有 GATE_PASS 收口才可解除；
        # 若被一次幂等无关的 create 抹成 running 锁，45min 老化后 guard 就会
        # 把带病系统拉起（比审计重复跑危险得多）。IDLE f2 模拟与本 commit 一同验证。
        try:
            import json as _json

            _data = _json.loads(PRE_AUDIT_LOCK_PATH.read_text(encoding="utf-8"))
        except Exception:
            _data = None
        if isinstance(_data, dict) and _data.get("blocked"):
            vu = _data.get("valid_until")
            expired = True
            if vu:
                try:
                    expired = datetime.now() >= datetime.fromisoformat(str(vu))
                except Exception:
                    expired = True
            if not expired:
                print(f"LOCK_BLOCK_UNTIL={vu} -> 拒绝降级（GATE_BLOCK 仅能由 GATE_PASS "
                      f"收口解除；确需强制请用 --force）")
                return 0
        holder = _live_audit_holder()
        if holder is not None and holder[0] != os.getpid():
            print(f"LOCK_HELD_BY_PID={holder[0]} -> 拒绝覆写（已有排查实例在跑）；"
                  f"确需强制请用 --force。cmd={holder[1][:120]}")
            return 0  # 幂等成功：锁本就该是持锁状态，不是错误
    payload = write_audit_lock(blocked=False, reason="pre-cycle audit running")
    print(f"LOCK_CREATED {PRE_AUDIT_LOCK_PATH.name} pid={payload['pid']} created={payload['created']}")
    return 0


def cmd_release(args):
    data = None
    try:
        data = __import__("json").loads(PRE_AUDIT_LOCK_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        get_logger(__name__).warning('[silent-except] scripts/audit_gate_lock.py:L44 in cmd_release: 锁文件不可读/损坏，按无阻断标记继续 release', exc_info=True)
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
            hour=22, minute=1, second=0, microsecond=0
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
    cp = sub.add_parser("create")
    cp.add_argument("--force", action="store_true", help="强制覆写（绕过活持有者检查）")
    cp.set_defaults(fn=cmd_create)
    sub.add_parser("release").set_defaults(fn=cmd_release)
    bp = sub.add_parser("block")
    bp.add_argument("--reason", required=True)
    bp.add_argument("--until", default=None, help="ISO8601，默认次日 22:01（新窗口 23:01 前 1h 缓冲）")
    bp.set_defaults(fn=cmd_block)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
