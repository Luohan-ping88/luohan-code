"""周期归属判定：找出 F:\\PL5 下在跑的 pl5_daily.py 流水线 PID，比较 create_time 与今日 22:00 锚点。

用法： venv/Scripts/python.exe scripts/_cycle_ownership_probe.py
输出： 单行 JSON 摘要 + 人类可读表格
"""
import json
import os
import sys
from datetime import datetime

import psutil
import logging

ROOT = r"F:\PL5"
CURRENT_CYCLE_START = datetime.now().replace(hour=22, minute=0, second=0, microsecond=0)


def classify(proc, anchor):
    """返回 (kind, create_time) 或 (None, None)。"""
    try:
        if proc.pid == os.getpid():
            return None, None
        exe = ""
        try:
            exe = proc.exe() or ""
        except Exception:
            logging.getLogger(__name__).warning('[silent-except] scripts/cycle_ownership_probe.py:L25 in classify: Exception 异常被静默吞掉，已留痕', exc_info=True)
            pass
        cmdline = []
        try:
            cmdline = proc.cmdline() or []
        except Exception:
            logging.getLogger(__name__).warning('[silent-except] scripts/cycle_ownership_probe.py:L30 in classify: Exception 异常被静默吞掉，已留痕', exc_info=True)
            pass
        cwd = ""
        try:
            cwd = proc.cwd() or ""
        except Exception:
            logging.getLogger(__name__).warning('[silent-except] scripts/cycle_ownership_probe.py:L35 in classify: Exception 异常被静默吞掉，已留痕', exc_info=True)
            pass

        in_pl5 = ROOT.lower() in exe.lower() or ROOT.lower() in cwd.lower() or any(
            ROOT.lower() in str(a).lower() for a in cmdline
        )
        if not in_pl5:
            return None, None

        cl = " ".join(cmdline)
        # 流水线本体：pl5_daily.py + schedule（spawn worker 会继承父 cmdline，属正常）
        if "pl5_daily.py" in cl and "schedule" in cl:
            ct = datetime.fromtimestamp(proc.create_time())
            # 排除本探测脚本自身（命令行含脚本名）
            if "_cycle_ownership_probe" in cl or "python.exe -c" in cl:
                return None, None
            return ("pipeline", ct)
        if "pl5_guard.py" in cl:
            ct = datetime.fromtimestamp(proc.create_time())
            return ("guard", ct)
        if "pl5_keepalive.py" in cl:
            ct = datetime.fromtimestamp(proc.create_time())
            return ("keepalive", ct)
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return None, None
    return None, None


def main():
    found = {"pipeline": [], "guard": [], "keepalive": []}
    for p in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
        kind, ct = classify(p, CURRENT_CYCLE_START)
        if kind:
            try:
                rss = round(p.memory_info().rss / 1024 / 1024)
            except Exception:
                rss = -1
            found[kind].append({
                "pid": p.pid,
                "create": ct.strftime("%Y-%m-%d %H:%M:%S"),
                "age_min": round((datetime.now() - ct).total_seconds() / 60, 1),
                "rss_mb": rss,
                "own_cycle": ct >= CURRENT_CYCLE_START,
            })

    anchor_str = CURRENT_CYCLE_START.strftime("%Y-%m-%d %H:%M:%S")
    print(f"== 周期归属判定  now={datetime.now():%Y-%m-%d %H:%M:%S}  anchor={anchor_str} ==")
    verdict = None
    for kind in ("pipeline", "guard", "keepalive"):
        items = found[kind]
        print(f"\n[{kind}] 计数={len(items)}")
        for it in items:
            tag = "本周期(≥锚点)" if it["own_cycle"] else "★上周期残留(<锚点)"
            print(f"   PID {it['pid']:>7}  create={it['create']}  age={it['age_min']}min  RSS={it['rss_mb']}MB  → {tag}")
        if kind == "pipeline" and items:
            own = [i for i in items if i["own_cycle"]]
            stale = [i for i in items if not i["own_cycle"]]
            if own:
                verdict = "OWN_CYCLE_KEEP"
            elif stale:
                verdict = "STALE_MUST_KILL"

    if verdict is None:
        verdict = "NO_PIPELINE"

    print(f"\n判定: {verdict}")
    print("JSON=" + json.dumps({"anchor": anchor_str, "found": found, "verdict": verdict}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
