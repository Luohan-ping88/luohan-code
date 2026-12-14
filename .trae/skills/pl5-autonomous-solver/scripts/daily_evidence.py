"""PL5 日循环健康检查（只读，不落盘）。

用法：python .trae/skills/pl5-autonomous-solver/scripts/daily_evidence.py
输出：日循环起止与成败、调度状态、任务耗时、归档期数/空洞/ud 覆盖、预测期号。
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]  # .trae/skills/<skill>/scripts/<file> → 仓库根
LOGS = ROOT / "logs"
POS = ["wan", "qian", "bai", "shi", "ge"]


def load(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        return {"__err__": str(e)}


print("==== history tail (compact) ====")
h = LOGS / "cloud_daily_cycle_history.jsonl"
if h.exists():
    for line in h.read_text(encoding="utf-8").strip().splitlines()[-2:]:
        try:
            d = json.loads(line)
            keys = ("event", "status", "start_time", "end_time", "duration_seconds",
                    "success_count", "total_tasks", "failed_tasks", "timeout_tasks", "exit_code")
            print({k: d.get(k) for k in keys if k in d})
        except Exception:
            print("raw:", line[:160])

print("\n==== trigger watchdog ====")
try:
    import importlib.util as _ilu

    _spec = _ilu.spec_from_file_location(
        "cycle_trigger_watchdog", ROOT / "scripts" / "guard" / "cycle_trigger_watchdog.py"
    )
    _wd = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_wd)
    _r = _wd.check_trigger(LOGS / "cloud_daily_cycle_history.jsonl")
    print(f"  status={_r['status']} started_at={_r['started_at']} deadline={_r['deadline']}")
    print(f"  {_r['detail']}")
except Exception as _e:
    print(f"  watchdog unavailable: {_e}")

print("\n==== scheduler status ====")
s = load(LOGS / "scheduler_v8_status.json")
for k in ("last_run", "last_successful_run", "last_run_success", "last_run_success_count",
          "last_failed_tasks", "last_timeout_tasks"):
    if k in s:
        print(f"  {k}: {s[k]}")

print("\n==== cycle_timing ====")
t = load(LOGS / "cycle_timing.json")
tasks = t.get("tasks") or {}
total = t.get("total_sec") or 0
print(f"  cycle={t.get('cycle')} total_sec={total}")
for k in ("training", "incremental_training", "evaluation", "first_prediction_verification",
          "second_prediction_verification", "third_prediction_verification",
          "deep_strategy_optimization", "reconcile_archive", "data_fetch", "send_report"):
    if k in tasks and total:
        print(f"  {k}: {tasks[k]}s ({tasks[k] / total * 100:.1f}%)")

print("\n==== archive ====")
arch = load(ROOT / "data" / "archive" / "prediction_archive.json")
recs = arch.get("records", arch)
ps = sorted(int(k) for k in recs if str(k).isdigit())
if ps:
    holes = [p for p in range(ps[0], ps[-1] + 1) if p not in set(ps)]
    ud = []
    for p in ps:
        preds = recs[str(p)].get("predictions") or {}
        if any(isinstance(preds.get(x), dict) and preds[x].get("uncertainty_detail") for x in POS):
            ud.append(p)
    n_rec = sum(1 for p in ps if recs[str(p)].get("reconciled"))
    print(f"  periods={len(ps)} range={ps[0]}..{ps[-1]} reconciled={n_rec}/{len(ps)}")
    print(f"  holes({len(holes)})={holes}")
    print(f"  ud periods({len(ud)})={ud[-8:]}")

print("\n==== prediction period ====")
for name in ("final_prediction.json", "pre_sale_prediction.json"):
    d = load(LOGS / name)
    print(f"  {name}: latest={d.get('latest_period')} next={d.get('next_period')}")
