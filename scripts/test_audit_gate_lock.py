"""audit gate 锁回归测试（隔离 tmp，绝不触碰生产锁 logs/pre_cycle_audit.lock）。

覆盖 pre_audit_lock_active() 全分支 + CLI 往返（env 覆盖锁路径）。
运行: venv/Scripts/python.exe scripts/test_audit_gate_lock.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "monitor"))

import pl5_proc_utils as pu  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="pl5_audit_gate_test_"))
LOCK = TMP / "pre_cycle_audit.lock"
pu.PRE_AUDIT_LOCK_PATH = LOCK  # 测试进程内重定向；guard/sentinel 独立进程不受影响

PASS, FAIL = 0, []


def check(name, cond):
    global PASS
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL  {name}")


def set_lock(payload=None, age_sec=0, raw=None):
    if raw is not None:
        LOCK.write_text(raw, encoding="utf-8")
    elif payload is not None:
        LOCK.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    if age_sec:
        old = time.time() - age_sec
        os.utime(LOCK, (old, old))


def case(name):
    print(f"\n[{name}]")


# 1 无锁
case("1 无锁 -> False（常规自愈）")
LOCK.unlink(missing_ok=True)
check("no lock -> inactive", pu.pre_audit_lock_active() is False)

# 2 排查进行中：新鲜锁
case("2 新鲜普通锁（排查中）-> True")
set_lock({"pid": 1, "blocked": False}, age_sec=0)
check("fresh lock -> active", pu.pre_audit_lock_active() is True)
check("fresh lock not deleted", LOCK.exists())

# 3 普通锁老化 -> False + 清除
case("3 普通锁老化 50min -> False 且清除")
set_lock({"pid": 1, "blocked": False}, age_sec=50 * 60)
check("stale lock -> inactive", pu.pre_audit_lock_active() is False)
check("stale lock deleted", not LOCK.exists())

# 4 blocked 未过期
case("4 blocked 未过期 -> True（本轮禁启动）")
set_lock({"pid": 1, "blocked": True,
          "valid_until": (datetime.now() + timedelta(hours=1)).isoformat()}, age_sec=60 * 60)
check("blocked future -> active", pu.pre_audit_lock_active() is True)
check("blocked lock kept", LOCK.exists())

# 5 blocked 已过期 -> False + 清除
case("5 blocked 已过期 -> False 且清除（恢复自愈）")
set_lock({"pid": 1, "blocked": True,
          "valid_until": (datetime.now() - timedelta(minutes=5)).isoformat()}, age_sec=60 * 60)
check("blocked expired -> inactive", pu.pre_audit_lock_active() is False)
check("expired blocked deleted", not LOCK.exists())

# 6 blocked 无 valid_until
case("6 blocked 无 valid_until：新鲜 True / 老化 False+清除")
set_lock({"pid": 1, "blocked": True, "valid_until": None}, age_sec=0)
check("blocked no-vu fresh -> active", pu.pre_audit_lock_active() is True)
set_lock({"pid": 1, "blocked": True, "valid_until": None}, age_sec=50 * 60)
check("blocked no-vu stale -> inactive", pu.pre_audit_lock_active() is False)
check("blocked no-vu stale deleted", not LOCK.exists())

# 7 半截 JSON
case("7 半截 JSON：新鲜保守 True / 老化 False+清除")
set_lock(raw='{"pid": 1, "blocked": ', age_sec=0)
check("corrupt fresh -> active(conservative)", pu.pre_audit_lock_active() is True)
set_lock(raw='{"pid": 1, "blocked": ', age_sec=50 * 60)
check("corrupt stale -> inactive", pu.pre_audit_lock_active() is False)
check("corrupt stale deleted", not LOCK.exists())

# 8 write_audit_lock 原子写 + 内容可读
case("8 write_audit_lock 写入可读（tmp+os.replace 原子写）")
payload = pu.write_audit_lock(blocked=False, reason="t", pid=42)
data = json.loads(LOCK.read_text(encoding="utf-8"))
check("roundtrip pid", data["pid"] == 42)
check("roundtrip blocked", data["blocked"] is False)
check("tmp file cleaned", not pu.PRE_AUDIT_LOCK_PATH.with_suffix(".tmp").exists())

# 9 CLI 往返（env 覆盖锁路径的子进程，隔离）
case("9 CLI create/status/release 往返")
env = dict(os.environ, PL5_AUDIT_LOCK_PATH=str(LOCK))
cli = str(ROOT / "scripts" / "audit_gate_lock.py")
py = sys.executable
r1 = subprocess.run([py, cli, "create"], capture_output=True, text=True, env=env)
check("cli create rc=0", r1.returncode == 0)
check("cli create made lock", LOCK.exists())
check("cli status active", pu.pre_audit_lock_active() is True)
r2 = subprocess.run([py, cli, "release"], capture_output=True, text=True, env=env)
check("cli release rc=0", r2.returncode == 0)
check("cli release removed lock", not LOCK.exists())
check("cli status inactive after release", pu.pre_audit_lock_active() is False)
# CLI release 对 blocked 锁应拒绝
r3 = subprocess.run([py, cli, "block", "--reason", "t"], capture_output=True, text=True, env=env)
check("cli block rc=0", r3.returncode == 0)
r4 = subprocess.run([py, cli, "release"], capture_output=True, text=True, env=env)
check("cli release on blocked rc=2 (refuse)", r4.returncode == 2)
check("blocked lock survives refused release", LOCK.exists())

# 10 调用方 import 冒烟：guard/sentinel 能加载新符号
case("10 build_safe_env 返回语义（回归哨兵：防 return 丢失）")
_env = pu.build_safe_env()
check("build_safe_env returns dict", isinstance(_env, dict))
check("build_safe_env has OMP_NUM_THREADS", _env.get("OMP_NUM_THREADS") in ("1", "4"))
check("build_safe_env strips PL5_FAST", "PL5_FAST" not in _env)

case("11 guard/sentinel 模块级 import 冒烟")
import importlib.util  # noqa: E402

ok_guard = ok_sent = False
try:
    spec = importlib.util.spec_from_file_location("pl5_guard_smoke", ROOT / "monitor" / "pl5_guard.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    ok_guard = hasattr(m, "pre_audit_lock_active")
except Exception:
    ok_guard = False
try:
    spec = importlib.util.spec_from_file_location("cycle_sentinel_smoke", ROOT / "monitor" / "cycle_sentinel.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    ok_sent = hasattr(m, "pre_audit_lock_active")
except Exception:
    ok_sent = False
check("guard imports pre_audit_lock_active", ok_guard)
check("sentinel imports pre_audit_lock_active", ok_sent)

print("\n" + "=" * 50)
print(f"RESULT: {PASS} PASS / {len(FAIL)} FAIL")
if FAIL:
    print("FAILED:", *FAIL, sep="\n  - ")
sys.exit(1 if FAIL else 0)
