"""只读进程扫描：guard / keepalive / pipeline 存活与唯一性（复检用）。"""
import os

import psutil

SELF = os.getpid()
TARGETS = {
    "guard": "monitor\\pl5_guard.py",
    "keepalive": "monitor\\pl5_keepalive.py",
}
found = {k: [] for k in TARGETS}
pipeline = []

for p in psutil.process_iter(["pid", "name", "cmdline", "ppid", "create_time"]):
    try:
        info = p.info
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        continue
    if info["pid"] == SELF:
        continue
    name = (info.get("name") or "").lower()
    cmd = info.get("cmdline") or []
    if not cmd:
        continue
    if "python" not in name and "python" not in (cmd[0] or "").lower():
        continue
    last = (cmd[-1] or "").replace("/", "\\")
    ppid = info.get("ppid")
    try:
        pp = psutil.Process(ppid) if ppid else None
        ppname = (pp.name() or "").lower() if pp else ""
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        ppname = ""
    for key, suffix in TARGETS.items():
        if last.endswith(suffix):
            found[key].append((info["pid"], ppid, ppname, last))
    joined = " ".join(cmd).lower()
    if "pl5_intelligent_system" in joined or "auto_scheduler_v8" in joined:
        pass
print("SELF PID", SELF)
for key, items in found.items():
    print(f"{key}: n={len(items)}")
    for it in items:
        print("   pid=%s ppid=%s ppname=%s cmd_last=%s" % it)
# 主链进程（pipeline）
for p in psutil.process_iter(["pid", "name", "cmdline"]):
    try:
        info = p.info
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        continue
    if info["pid"] == SELF:
        continue
    cmd = info.get("cmdline") or []
    if not cmd:
        continue
    joined = " ".join(cmd)
    if "pl5_intelligent_system.py" in joined or "pl5_daily.py" in joined:
        pipeline.append((info["pid"], cmd[-1]))
print("pipeline: n=%d %s" % (len(pipeline), pipeline))
