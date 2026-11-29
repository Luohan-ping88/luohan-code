"""鲁棒审计门锁守望器（2026-10-04 轮，修复重跑误判）。

判定：必须「已观测到 status==running」才接受非 running 终态；
若从未见过 running，仅当退出文件 mtime >= 本守望器启动时刻（证明是本轮
新审计落盘，而非上轮 GATE_BLOCK 残留）且含 exit_code 才接受。
超时 6600s 无决策则 WATCHER_TIMEOUT（不杀审计，晨检为准）。
"""
import json
import sys
import time
from pathlib import Path

EXIT = Path("F:/PL5/logs/pre_cycle_audit_exit.json")
WATCHER_START = time.time()          # 仅接受本守望器启动之后落盘的终态
DEADLINE = time.time() + 6600
SEEN_RUNNING = False


def read():
    try:
        return json.loads(EXIT.read_text(encoding="utf-8"))
    except Exception:
        return {}


while time.time() < DEADLINE:
    d = read()
    status = d.get("status")
    mtime = EXIT.stat().st_mtime if EXIT.exists() else 0
    if status == "running":
        SEEN_RUNNING = True
    if status is not None and status != "running":
        if SEEN_RUNNING:
            print("GATE_DETERMINED exit_code=%s at %s"
                  % (d.get("exit_code"), time.strftime("%H:%M:%S")))
            sys.exit(0)
        # 未见过 running：仅当文件比本守望器更新（即本轮新审计终态）才接受
        if mtime >= WATCHER_START and "exit_code" in d:
            print("GATE_DETERMINED(fresh) exit_code=%s at %s"
                  % (d.get("exit_code"), time.strftime("%H:%M:%S")))
            sys.exit(0)
    time.sleep(15)

print("WATCHER_TIMEOUT_NO_DECISION at " + time.strftime("%H:%M:%S"))
