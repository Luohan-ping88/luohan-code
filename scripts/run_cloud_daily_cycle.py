"""云端副本日循环入口（Windows 计划任务专用）。

背景：机器上原有的 PL5_DailyCycle 指向 F:\\PL5（本地客户轨），云端仓库副本
没有任何每日触发器，导致「系统能跑但不会自动跑」。本脚本由
``PL5_Cloud_DailyCycle`` 计划任务调用，只操作仓库副本：
  - 强制 cwd = 仓库根，sys.path 注入仓库根；
  - 调用 AutoSchedulerV8.run_full_pipeline()；
  - 把每轮 start/finish 追加到 logs/cloud_daily_cycle_history.jsonl，
    跨周期重置（workflow_state 每日重置）仍可追溯；
  - 退出码：0=本轮全部任务成功，1=有失败/阻断，2=启动或未捕获异常。
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HISTORY_PATH = ROOT / "logs" / "cloud_daily_cycle_history.jsonl"
STATUS_PATH = ROOT / "logs" / "scheduler_v8_status.json"


def _now() -> str:
    return datetime.now().astimezone().isoformat()


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _append(record: dict) -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with HISTORY_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _status_snapshot() -> dict:
    status = _read_json(STATUS_PATH)
    return {
        "last_run": status.get("last_run"),
        "last_successful_run": status.get("last_successful_run"),
        "last_run_success": status.get("last_run_success"),
        "success_count": status.get("last_run_success_count"),
        "total": status.get("last_run_total"),
        "failed_tasks": status.get("last_failed_tasks", []),
        "timeout_tasks": status.get("last_timeout_tasks", []),
    }


def _lingering_children() -> dict:
    """记录收尾时刻仍存活的子进程（只记录，不 kill）。

    背景：12-04 轮次结束后仍留有 CPU=0/RSS=0 的同脚本壳进程，父进程已退出。
    这里只做证据留痕，避免自动 kill 误杀正在收尾的 worker。
    psutil 不可用时返回空结果，不影响主流程。
    """
    try:
        import psutil
    except Exception as exc:  # 依赖缺失不阻断日循环
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}

    children = []
    try:
        for ch in psutil.Process(os.getpid()).children(recursive=True):
            try:
                with ch.oneshot():
                    cmdline = " ".join(ch.cmdline())
                    if "run_cloud_daily_cycle.py" not in cmdline:
                        continue
                    children.append(
                        {
                            "pid": ch.pid,
                            "status": ch.status(),
                            "started_at": datetime.fromtimestamp(ch.create_time())
                            .astimezone()
                            .isoformat(),
                            "cpu_sec": round(sum(ch.cpu_times()[:2]), 1),
                            "rss_mb": round(ch.memory_info().rss / 1024 / 1024, 1),
                        }
                    )
            except Exception:
                continue
    except Exception as exc:
        return {"available": True, "error": f"{type(exc).__name__}: {exc}"}
    return {"available": True, "count": len(children), "processes": children}


def main() -> int:
    os.chdir(ROOT)
    started = _now()
    started_monotonic = datetime.now()
    _append(
        {
            "event": "start",
            "started_at": started,
            "pid": os.getpid(),
            "cwd": str(ROOT),
            "entry": "scripts/run_cloud_daily_cycle.py",
        }
    )

    exit_code = 2
    error = None
    pipeline_ok = None
    try:
        from src.app.auto_scheduler_v8 import AutoSchedulerV8

        scheduler = AutoSchedulerV8()
        pipeline_ok = scheduler.run_full_pipeline()
        snapshot = _status_snapshot()
        # run_full_pipeline 内部已按「真实失败/阻断」写 last_run_success；
        # 但重叠执行时它会提前返回 False 且不更新状态文件，此时若只看状态
        # 会读到上一轮的 True（假绿），故必须同时要求本轮返回值为 True。
        exit_code = 0 if (pipeline_ok is True and snapshot.get("last_run_success")) else 1
    except Exception as exc:  # 计划任务必须留下失败证据，不能静默退出
        error = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
        snapshot = _status_snapshot()
    finally:
        finished = _now()
        record = {
            "event": "finish",
            "finished_at": finished,
            "started_at": started,
            "pid": os.getpid(),
            "duration_sec": round((datetime.now() - started_monotonic).total_seconds(), 1),
            "exit_code": exit_code,
            "pipeline_return": pipeline_ok,
            "status": snapshot if "snapshot" in locals() else {},
            "error": error,
            "lingering_children": _lingering_children(),
        }
        _append(record)
        print(json.dumps(record, ensure_ascii=False, default=str))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
