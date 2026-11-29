"""只读进程扫描：精确匹配自愈层与主链进程（排除自身 PID / 父进程 / 非 python）。

复检专用一次性探针，无人值守安全：只打印，不写任何文件。
"""
import os
import time

import psutil

TARGETS = [
    "monitor/pl5_guard.py",
    "monitor/pl5_keepalive.py",
    "monitor/cycle_sentinel.py",
    "pl5_daily.py",
    "auto_scheduler_v8.py",
]

me = os.getpid()
ppid = os.getppid()


def norm(s: str) -> str:
    return s.replace("\\", "/")


def scan() -> None:
    print("self pid=%d ppid=%d" % (me, ppid))
    for target in TARGETS:
        hits = []
        for p in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
            try:
                pid = p.info["pid"]
                if pid in (me, ppid):
                    continue
                cl = p.info["cmdline"] or []
                if not cl:
                    continue
                last = cl[-1]
                if not isinstance(last, str):
                    continue
                if not norm(last).endswith(target):
                    continue
                exe = norm(cl[0]) if cl else ""
                if not (exe.endswith("python.exe") or exe.endswith("python")):
                    continue
                hits.append(
                    (
                        pid,
                        time.strftime(
                            "%Y-%m-%d %H:%M:%S", time.localtime(p.info["create_time"])
                        ),
                        p.info["name"],
                        norm(last),
                    )
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            except Exception:
                continue
        print("## %-28s count=%d" % (target, len(hits)))
        for h in hits:
            print("    pid=%-8s start=%s  %s" % (h[0], h[1], h[3]))


if __name__ == "__main__":
    scan()
