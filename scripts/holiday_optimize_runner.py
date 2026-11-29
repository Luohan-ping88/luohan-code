"""PL5 休市期工程强化队列 —— 状态 / 下一步 / 安全护栏 / 进度登记。

背景
    国庆休市（2026-10-01 ~ 10-04）期间主链已暂停：logs/pre_cycle_audit.lock 处于
    blocked 态、valid_until = 2026-10-04T22:00:00，guard(L1) 与 sentinel(L2) 在
    _maybe_restart / 主循环里都先查 pre_audit_lock_active()，故不会拉起 pipeline。
    机器空出来的这段时间用于工程强化，本脚本给「休市期强化自动化」提供确定性入口。

设计原则
    * 唯一写入文件 = logs/holiday_program_state.json（PL5_HOLIDAY_STATE 可覆盖，测试隔离用）。
    * 护栏优先于进度：超过 window.freeze_after 一律拒绝写操作；检测到 pipeline 在跑
      时拒绝一切写操作（避免与生产争抢 workflow_state / 台账）。
    * 不 import src（避免 import 期副作用触碰生产状态）；仅复用 monitor/pl5_proc_utils
      的精确进程判定。
    * 不引入任何新的运行期依赖。

用法
    venv/Scripts/python.exe scripts/holiday_optimize_runner.py status
    venv/Scripts/python.exe scripts/holiday_optimize_runner.py next
    venv/Scripts/python.exe scripts/holiday_optimize_runner.py check [--full]
    venv/Scripts/python.exe scripts/holiday_optimize_runner.py record --id A-03 --result done --evidence "..."
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "monitor")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 模块级日志器必须走 PL5 命名空间：Python 根 logger 的文件 handler 是 WARNING 级，
# 非 PL5.* 命名空间的 INFO 会被静默丢弃（见 src/core/utils/logger.py 双日志器结构）。
_LOGGER = logging.getLogger("PL5.scripts.holiday_optimize_runner")

PROGRAM_PATH = ROOT / "config" / "holiday_program_20261001.json"
STATE_PATH = Path(
    os.environ.get("PL5_HOLIDAY_STATE")
    or (ROOT / "logs" / "holiday_program_state.json")
)

EXIT_OK = 0
EXIT_ERR = 1
EXIT_GUARDRAIL = 2


# ---------------------------------------------------------------------------
# 读写
# ---------------------------------------------------------------------------
def load_program() -> dict:
    """读队列定义；缺失/损坏返回空壳（调用方须自判）。"""
    try:
        with open(PROGRAM_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        _LOGGER.error("读取队列定义失败 %s: %r", PROGRAM_PATH, exc)
        return {}
    return data if isinstance(data, dict) else {}


def load_state() -> dict:
    """读进度状态；缺失/损坏按空白起算。"""
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"records": [], "started_at": None}
    if not isinstance(data, dict):
        return {"records": [], "started_at": None}
    data.setdefault("records", [])
    return data


def save_state(state: dict) -> None:
    """原子写进度状态（tmp + os.replace，杜绝半截文件）。"""
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(tmp, STATE_PATH)


def _parse_dt(value, fallback=None):
    """解析 ISO8601；支持带时区与 naive 两种写法（本机墙钟比较）。"""
    if not value:
        return fallback
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return fallback
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _now() -> datetime:
    return datetime.now()


# ---------------------------------------------------------------------------
# 护栏
# ---------------------------------------------------------------------------
def check_guardrails(program: dict) -> list:
    """返回违规项列表（空 = 全部通过）。判定不依赖任何可写状态。"""
    problems = []
    window = (program or {}).get("window", {}) or {}

    freeze = _parse_dt(window.get("freeze_after"))
    if freeze is not None and _now() > freeze:
        problems.append(
            f"冻结期已到（freeze_after={window.get('freeze_after')}）："
            "禁止任何代码改动，只允许全量回归 + 冒烟 + 审计干跑"
        )

    try:
        from pl5_proc_utils import find_pipeline_pid

        pid = find_pipeline_pid()
    except Exception as exc:
        _LOGGER.warning("pipeline 判定不可用: %r", exc)
        pid = None
        problems.append(f"pipeline 判定不可用（保守视为不安全）: {exc!r}")
    if pid:
        problems.append(
            f"检测到 pipeline 在跑 (pid={pid})：休市期不应有主链，"
            "拒绝任何写操作，先排查是否门锁失效"
        )
    return problems


def run_smoke() -> int:
    """跑部署前冒烟；返回 exit code（-1 = 未能执行）。"""
    script = ROOT / "scripts" / "pre_deploy_smoke.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(script)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=900,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        _LOGGER.error("冒烟执行失败: %r", exc)
        return -1
    tail = (proc.stdout or "").strip().splitlines()[-8:]
    for line in tail:
        print("    " + line)
    return proc.returncode


# ---------------------------------------------------------------------------
# 命令
# ---------------------------------------------------------------------------
def _progress(program: dict, state: dict):
    done = {r.get("id"): r for r in state.get("records", []) if r.get("result") == "done"}
    items = program.get("items", []) or []
    rows = []
    for it in sorted(items, key=lambda x: x.get("priority", 99)):
        iid = it.get("id")
        rec = done.get(iid)
        rows.append(
            (
                iid,
                it.get("title", ""),
                it.get("category", ""),
                it.get("priority", 99),
                "DONE" if rec else "TODO",
                (rec or {}).get("at", "")[-19:],
                (rec or {}).get("evidence", ""),
            )
        )
    return rows, done


def cmd_status(args) -> int:
    program = load_program()
    if not program:
        print(f"[ERR] 队列定义不可读: {PROGRAM_PATH}")
        return EXIT_ERR
    state = load_state()
    window = program.get("window", {}) or {}
    rows, done = _progress(program, state)

    print("=" * 78)
    print(f"{program.get('program')}  v{program.get('version')}")
    print("=" * 78)
    print(f"强化窗口 : {window.get('start')}  ->  {window.get('end_resume_cycle')}")
    print(f"冻结时刻 : {window.get('freeze_after')}")
    now = _now()
    freeze = _parse_dt(window.get("freeze_after"))
    if freeze is not None:
        if now > freeze:
            print("窗口状态 : ⛔ 冻结期（禁止改码）")
        else:
            left = freeze - now
            print(f"窗口状态 : ✅ 可作业（距冻结 {left.days}d {left.seconds // 3600}h）")
    print(f"进度     : {len(done)}/{len(rows)} 项完成")
    print("-" * 78)
    print(f"{'ID':<6}{'状态':<6}{'类别':<10}{'P':<4}标题")
    for iid, title, cat, pri, st, at, _ev in rows:
        print(f"{iid:<6}{st:<6}{cat:<10}{pri:<4}{title}")
    print("-" * 78)
    nxt = next((r for r in rows if r[4] == "TODO" and not (r[2] == "收口" and _closure_unfrozen(program))), None)
    if nxt is None:
        print("下一步   : 队列已清空（进入冻结收口 E-01）")
    else:
        print(f"下一步   : {nxt[0]} · {nxt[1]}  (P{nxt[3]}, {nxt[2]})")
    if state.get("records"):
        print(f"状态文件 : {STATE_PATH}")
    return EXIT_OK


def _closure_unfrozen(program: dict) -> bool:
    """收口类（category=收口，如 E-01）只允许在冻结时刻之后领取。"""
    freeze = _parse_dt((program.get("window", {}) or {}).get("freeze_after"))
    if freeze is None:
        return False
    return _now() < freeze


def cmd_next(args) -> int:
    program = load_program()
    if not program:
        print(f"[ERR] 队列定义不可读: {PROGRAM_PATH}")
        return EXIT_ERR
    _rows, done = _progress(program, load_state())
    skip_closure = _closure_unfrozen(program)
    for it in sorted(program.get("items", []), key=lambda x: x.get("priority", 99)):
        if it.get("id") in done:
            continue
        if skip_closure and it.get("category") == "收口":
            continue
        print(json.dumps(it, ensure_ascii=False, indent=2))
        return EXIT_OK
    if skip_closure:
        print("WORK_QUEUE_DONE -> 作业队列清空，等待冻结收口（E-01）")
    else:
        print("QUEUE_EMPTY -> 进入冻结收口 E-01")
    return EXIT_OK


def cmd_check(args) -> int:
    program = load_program()
    if not program:
        print(f"[ERR] 队列定义不可读: {PROGRAM_PATH}")
        return EXIT_ERR
    problems = check_guardrails(program)
    print("=" * 78)
    print("休市期加固护栏检查")
    print("=" * 78)
    if problems:
        for p in problems:
            print(f"  ❌ {p}")
    else:
        print("  ✅ 护栏通过：窗口未冻结 + 无 pipeline 运行 → 可安全作业")
    if getattr(args, "full", False):
        if problems:
            print("  ⏭  护栏未过，跳过 --full 的冒烟（避免在不确定状态下动生产路径）")
        else:
            print("  -- 部署前冒烟（--full）--")
            rc = run_smoke()
            print(f"  冒烟 exit={rc}" + ("  ✅" if rc == 0 else "  ❌"))
            if rc != 0:
                problems.append(f"pre_deploy_smoke exit={rc}")
    return EXIT_GUARDRAIL if problems else EXIT_OK


def cmd_record(args) -> int:
    program = load_program()
    problems = check_guardrails(program)
    # 登记『失败/阻塞』也属于进度记录，冻结期仍需可写；仅在冻结期拒绝『done』
    freeze = _parse_dt((program.get("window", {}) or {}).get("freeze_after"))
    if args.result == "done" and freeze is not None and _now() > freeze:
        print("❌ 冻结期禁止登记 done（只允许记录 blocked/skipped 说明）")
        return EXIT_GUARDRAIL
    if problems:
        for p in problems:
            print(f"❌ {p}")
        return EXIT_GUARDRAIL

    state = load_state()
    if state.get("started_at") is None:
        state["started_at"] = _now().isoformat(timespec="seconds")
    state.setdefault("records", []).append(
        {
            "id": args.id,
            "result": args.result,
            "evidence": args.evidence or "",
            "at": _now().isoformat(timespec="seconds"),
        }
    )
    save_state(state)
    print(f"RECORDED {args.id} result={args.result} -> {STATE_PATH.name}")
    return EXIT_OK


def main() -> int:
    ap = argparse.ArgumentParser(description="PL5 休市期工程强化队列运行器")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    sub.add_parser("next").set_defaults(fn=cmd_next)
    ck = sub.add_parser("check")
    ck.add_argument("--full", action="store_true", help="同时跑 pre_deploy_smoke")
    ck.set_defaults(fn=cmd_check)
    rc = sub.add_parser("record")
    rc.add_argument("--id", required=True)
    rc.add_argument("--result", required=True, choices=["done", "blocked", "skipped"])
    rc.add_argument("--evidence", default="")
    rc.set_defaults(fn=cmd_record)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
