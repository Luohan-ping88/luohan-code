"""复检白名单只读体检：pkl 可加载 / 关键 JSON 可解析 / .tmp_* 残留（不修改任何文件）。"""
import json
import pickle
import sys
from pathlib import Path

sys.path.insert(0, "F:/PL5")  # ⛔ pkl 体检必须先插项目根，否则误报损坏
ROOT = Path("F:/PL5")

PKL_LIMIT = 40
ok, bad = [], []
cnt = 0
# ⛔ 必须排除 venv/venv_tf：第三方包自带的测试 .pkl 不可 load，属环境资产不是项目资产，
# 计入会误报「pkl 损坏」（10-08 实测 venv 6 个 + venv_tf 2 个）。
EXCLUDE_PARTS = ("_archive", "backups", ".workbuddy", "venv", "venv_tf")
for p in sorted(ROOT.rglob("*.pkl")):
    if any(x in p.parts for x in EXCLUDE_PARTS):
        continue
    if cnt >= PKL_LIMIT:
        break
    cnt += 1
    try:
        with open(p, "rb") as fh:
            pickle.load(fh)
        ok.append(str(p))
    except Exception as exc:  # 只读体检，异常即记录
        bad.append((str(p), repr(exc)[:80]))

print("pkl ok=%d bad=%d (scanned %d)" % (len(ok), len(bad), cnt))
for b in bad:
    print("   BAD", b)

KEY_JSON = [
    "logs/workflow_state.json",
    "logs/scheduler_v8_status.json",
    "logs/pre_cycle_audit_exit.json",
    "logs/email_send_lock.json",
    "logs/restart_cap.json",
    "data/archive/prediction_archive.json",
    "models/feature_versions/latest.json",
    "health/determinism_check.json",
]
jf = []
for rel in KEY_JSON:
    p = ROOT / rel
    try:
        json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        jf.append((rel, repr(exc)[:60]))
print("json fail=%d/%d %s" % (len(jf), len(KEY_JSON), jf))

tmps = [str(p) for p in ROOT.rglob(".tmp_*") if ".workbuddy" not in p.parts and "_archive" not in p.parts]
print(".tmp_* =", len(tmps), tmps[:5])

print("system.log size = %.2f MB" % ((ROOT / "logs/system.log").stat().st_size / 1048576))
for extra in ("logs/system.log.1",):
    q = ROOT / extra
    if q.exists():
        print("%s size = %.2f MB" % (extra, q.stat().st_size / 1048576))
