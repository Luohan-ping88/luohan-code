"""Read-only launch-window observer for PL5 nightly cycle.

Monitors (does NOT modify) the production system from 22:20 until 01:30:
  - pipeline / guard / keepalive process presence
  - memory pressure (gate = 85% used)
  - early feature markers in logs (continuous_review reorder, multi-scale
    fusion, adaptive confidence threshold)
  - any ERROR / Traceback / Exception surfacing in recent log lines

Writes a structured observation log; exits with a summary.
"""
import datetime
import glob
import json
import os
import time

import psutil

ROOT = "F:/PL5"
LOGDIR = os.path.join(ROOT, "logs")
OBS = os.path.join(ROOT, "_launch_observation.log")

FEATURE_MARKERS = [
    "多尺度融合", "PL5_USE_FUSED_STRATEGY", "cross_window",
    "continuous_review", "复盘", "_resolve_confidence_threshold",
    "自适应", "confidence_threshold", "fuse_strategies",
]
ERR_KEYS = ["Traceback", "Error", "Exception", "FATAL", "崩溃", "NameError", "AttributeError"]


def now():
    return datetime.datetime.now()


def snapshot(tag):
    rec = {"t": now().strftime("%H:%M:%S"), "tag": tag}
    vm = psutil.virtual_memory()
    rec["mem_pct"] = round(vm.percent, 1)
    rec["mem_avail_mb"] = vm.available // 1e6
    procs = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cl = " ".join(p.info["cmdline"] or [])
            if "python" in (p.info["name"] or "").lower():
                if any(k in cl for k in ["auto_scheduler", "pl5_daily", "pl5_launcher",
                                         "pl5_guard", "pl5_keepalive", "run_full_pipeline", "scheduler"]):
                    procs.append((p.info["pid"], cl[:130]))
        except Exception as e:
            import sys as _sw
            print(f"[_observe_launch.py:L44] 静默异常已留痕: {e!r}", file=_sw.stderr)
    rec["procs"] = procs
    rec["pipeline_up"] = any(("pl5_daily" in c or "auto_scheduler" in c or "run_full_pipeline" in c) for _, c in procs)
    rec["guard_up"] = any("pl5_guard" in c for _, c in procs)
    rec["keepalive_up"] = any("pl5_keepalive" in c for _, c in procs)

    hits = {}
    logs = sorted(glob.glob(os.path.join(LOGDIR, "*.log")) + glob.glob(os.path.join(ROOT, "*.log")),
                  key=os.path.getmtime, reverse=True)[:6]
    for lf in logs:
        try:
            with open(lf, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()[-100:]
            mh = [ln.strip() for ln in lines if any(k in ln for k in FEATURE_MARKERS + ERR_KEYS)]
            if mh:
                hits[os.path.basename(lf)] = mh[-15:]
        except Exception as e:
            import sys as _sw
            print(f"[_observe_launch.py:L61] 静默异常已留痕: {e!r}", file=_sw.stderr)
    rec["log_hits"] = hits
    return rec


def main():
    start = now().replace(hour=23, minute=21, second=0, microsecond=0)
    start = max(now(), start)
    wait = (start - now()).total_seconds()
    with open(OBS, "a", encoding="utf-8") as fo:
        fo.write(f"=== observer armed {now()} first_check={start} wait={wait:.0f}s\n")
    if wait > 0:
        time.sleep(wait)

    end = now().replace(hour=1, minute=30, second=0, microsecond=0)
    if end <= now():
        end = now() + datetime.timedelta(minutes=30)
    alerts = []
    while now() <= end:
        rec = snapshot("loop")
        with open(OBS, "a", encoding="utf-8") as fo:
            fo.write(json.dumps(rec, ensure_ascii=False) + "\n")
        # problem detection
        if now() > now().replace(hour=23, minute=46) and not rec["pipeline_up"]:
            msg = f"!! PROBLEM @ {rec['t']}: pipeline not started by 23:46"
            alerts.append(msg)
            with open(OBS, "a", encoding="utf-8") as fo:
                fo.write(msg + "\n")
        if rec["mem_pct"] >= 85:
            msg = f"!! MEMORY GATE @ {rec['t']}: used={rec['mem_pct']}%"
            alerts.append(msg)
            with open(OBS, "a", encoding="utf-8") as fo:
                fo.write(msg + "\n")
        # scan err keys
        for lf, mh in rec["log_hits"].items():
            if any(k in " ".join(mh) for k in ["Traceback", "NameError", "AttributeError", "FATAL"]):
                msg = f"!! ERROR in {lf} @ {rec['t']}"
                alerts.append(msg)
                with open(OBS, "a", encoding="utf-8") as fo:
                    fo.write(msg + " :: " + " | ".join(mh[-3:]) + "\n")
        time.sleep(360)

    # final cumulative feature sweep
    with open(OBS, "a", encoding="utf-8") as fo:
        fo.write("=== cumulative feature-marker sweep ===\n")
        seen = set()
        logs = sorted(glob.glob(os.path.join(LOGDIR, "*.log")), key=os.path.getmtime, reverse=True)[:10]
        for lf in logs:
            try:
                with open(lf, "r", encoding="utf-8", errors="ignore") as f:
                    txt = f.read()
                for m in FEATURE_MARKERS:
                    if m in txt:
                        seen.add(m)
            except Exception as e:
                import sys as _sw
                print(f"[_observe_launch.py:L117] 静默异常已留痕: {e!r}", file=_sw.stderr)
        fo.write("feature markers seen: " + (", ".join(sorted(seen)) if seen else "NONE") + "\n")
        fo.write("alerts: " + (str(len(alerts)) + " -> " + " || ".join(alerts) if alerts else "0") + "\n")
        fo.write(f"=== observer done {now()} ===\n")
    print("OBSERVATION COMPLETE ->", OBS)


if __name__ == "__main__":
    main()
