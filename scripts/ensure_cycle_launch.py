#!/usr/bin/env python3
"""周期启动兜底入口（幂等，供计划任务调用）。

## 这个脚本为什么存在

计划任务 ``PL5_DailyCycle`` 原动作是 ``pl5_daily.py schedule --once``——**绕过**
了生产启动的全部护栏（22:45 审计门 / 重启配额 / 内存下限 / 双拉锁），
所以它只能被 Disabled 掉，于是长期以 ``Disabled + LastTaskResult=267011（从未运行）``
的形态挂在任务表里，每轮巡检都要人工判一次「属预期」。这属于**用禁用代替设计**。

本脚本把该任务改成**第三条启动网**（L1 guard → L2 sentinel → 本任务），
关键在于**不新造任何启动逻辑**：真正拉起只调
``monitor.pl5_guard._maybe_restart()``，六道护栏一条不少：

1. ``pre_audit_lock_active()`` 持锁 → 推迟（先修复后启动，客户铁律）
2. ``today_cycle_done()`` 已完成 → 不动
3. 重启配额（``logs/restart_cap.json``，与 guard/sentinel 共享单源）
4. 可用内存下限
5. ``cycle_launch_lock`` 内二次确认「pipeline 仍缺失」（杜绝双拉）
6. 解释器预检（venv python 真能跑起来才扣配额）

因此它**天然幂等**：主链已在跑 → 直接 exit 0，不扣配额、不碰生产状态。

## 退出码

* ``0`` —— 已尽力（已在跑 / 本周期已完成 / 审计门持锁推迟 / 已成功拉起 / 护栏拒绝）
* ``3`` —— 探测自身异常（只写日志，不影响生产；不得据此重试）

用法::

    venv/Scripts/python.exe scripts/ensure_cycle_launch.py
    venv/Scripts/python.exe scripts/ensure_cycle_launch.py --dry-run --json
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "monitor")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

STATUS = ROOT / "logs" / "scheduler_v8_status.json"
RUN_LOG = ROOT / "logs" / "ensure_cycle_launch.log"


def _snapshot():
    """采集决策所需的只读指纹（不改变任何状态）。"""
    from monitor.pl5_proc_utils import (
        MAX_PIPELINE_RESTARTS_PER_DAY,
        find_pipeline_pid,
        pre_audit_lock_active,
        read_restart_cap,
        today_cycle_done,
    )

    try:
        used, key = read_restart_cap()
    except Exception as e:
        used, key = None, "read_restart_cap 异常: %s" % e
    return {
        "now": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "pipeline_pid": find_pipeline_pid(),
        "cycle_done": bool(today_cycle_done(STATUS)),
        "audit_lock": bool(pre_audit_lock_active()),
        "restart_used": used,
        "restart_cap": MAX_PIPELINE_RESTARTS_PER_DAY,
        "restart_key": key,
    }


def _decide(snap):
    """返回 (action, reason)；action ∈ already_running|cycle_done|defer_audit|launch。"""
    if snap["pipeline_pid"]:
        return "already_running", "主链在跑 (pid=%s)" % snap["pipeline_pid"]
    if snap["cycle_done"]:
        return "cycle_done", "本周期(23:01 窗口)已完成"
    if snap["audit_lock"]:
        return "defer_audit", "22:45 审计门持锁 → 推迟启动（先修复后启动）"
    return "launch", "主链缺失且本周期未完成 → 交 _maybe_restart 六道护栏裁决"


def main(argv=None):
    ap = argparse.ArgumentParser(description="周期启动兜底（幂等，复用 guard 护栏）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只打印决策，不调用 _maybe_restart")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = ap.parse_args(argv)

    try:
        snap = _snapshot()
        action, reason = _decide(snap)
    except Exception as e:  # 探测异常绝不冒名为「已启动」
        line = {"ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "action": "probe_error", "reason": repr(e), "dry_run": args.dry_run}
        _append_log(line)
        print(json.dumps(line, ensure_ascii=False))
        return 3

    launched = False
    if action == "launch" and not args.dry_run:
        # 唯一启动路径：复用 guard 的 _maybe_restart（内含审计门/配额/内存/锁/解释器预检）
        from monitor.pl5_guard import _maybe_restart

        _maybe_restart("scheduled-ensure %s" % snap["now"])
        # 回读：护栏可能拒绝，如实记录结果而不是假设已启动
        try:
            snap["pipeline_pid_after"] = _snapshot()["pipeline_pid"]
        except Exception:
            snap["pipeline_pid_after"] = None
        launched = bool(snap.get("pipeline_pid_after"))

    line = dict(snap)
    line.update({"ts": snap["now"], "action": action, "reason": reason,
                 "dry_run": bool(args.dry_run), "launched": launched})
    _append_log(line)

    if args.json:
        print(json.dumps(line, ensure_ascii=False))
    else:
        print("[ensure-cycle] %s | action=%s | %s%s"
              % (line["ts"], action, reason, " | [dry-run]" if args.dry_run else ""))
        if action == "launch" and not args.dry_run:
            print("[ensure-cycle] launched=%s pid=%s"
                  % (launched, line.get("pipeline_pid_after")))
    return 0


def _append_log(line):
    """单行 JSONL 留痕（计划任务无 stdout 消费者，必须自己落盘）。"""
    try:
        RUN_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(RUN_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception as e:
        # 留痕失败不得改变退出码语义（生产启动决策已在上面完成），
        # 但仍要留可见痕迹：写 stderr 而非静默 pass（计划任务历史里可检索）。
        print("[ensure-cycle] WARN 留痕写盘失败: %r" % (e,), file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
