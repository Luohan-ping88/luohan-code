"""Run-Lock 加固回归测试（2026-09-03）。

覆盖 src/app/auto_scheduler_v8.py 的运行锁三处加固：
  1. _write_run_lock        原子写锁（杜绝并发读者读到半截 JSON）
  2. _clear_stale_os_lock   .oslock 崩溃残留按 mtime 老化清理（否则日循环永久起不来）
  3. _resolve_run_lock      锁内容不可解析时：较新→保守中止不删锁；已老化→按残留清理
  4. _release_run_lock      同上老化门控（原为无条件删除，可能误删运行中实例的锁）

★ 隔离要求：全部在临时目录中跑，通过 monkeypatch 替换模块级 LOGS_DIR，
  绝不触碰生产 logs/ 下真实的 .scheduler_run_lock。
"""
import logging
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import src.app.auto_scheduler_v8 as mod

PASS, FAIL = 0, 0
FAILED_CASES = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        FAILED_CASES.append(name)
        print(f"  FAIL  {name}  {detail}")


def backdate(path: Path, hours: float) -> None:
    t = time.time() - hours * 3600.0
    os.utime(path, (t, t))


def dead_pid() -> int:
    """返回一个确定不存在的 pid。"""
    pid = 999999
    while True:
        try:
            os.kill(pid, 0)
        except OSError:
            return pid
        pid -= 1


def main() -> int:
    sched = object.__new__(mod.AutoSchedulerV8)  # 绕过重型 __init__
    tmp = Path(tempfile.mkdtemp(prefix="pl5_runlock_test_"))
    logs = tmp / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    orig_logs = mod.LOGS_DIR
    mod.LOGS_DIR = logs
    # 【2026-10-05 P2 日志隔离】本用例会触发大量 logger.warning([RUN-LOCK] …)，
    # 而模块级 logger 属 PL5 命名空间、挂生产 logs/system.log（INFO 级落盘）
    # ⇒ 验证探针的告警实打实写进生产日志，表现为 stage=「测试」的 [RUN-LOCK] 记录
    # （实测：09-27 / 09-28 / 09-29 / 10-04 各一批，共 77 条）。生产路径的 stage
    # 只有「加锁」/「解析锁」，故这些记录会与真实生产告警混淆，干扰错误扫描分诊。
    # 注：状态文件（.scheduler_run_lock_failcount）因 monkeypatch 了 mod.LOGS_DIR
    # 已落在 tmp 目录，未污染生产；唯独 logger 不走该路径 ⇒ 此处单独隔离。
    # 本用例只断言返回值与文件状态，不依赖任何日志输出 ⇒ 替换为不落盘的 logger。
    orig_logger = mod.logger
    _probe_logger = logging.getLogger("pl5_probe.test_run_lock_hardening")
    _probe_logger.addHandler(logging.NullHandler())
    _probe_logger.propagate = False
    mod.logger = _probe_logger
    lock = logs / ".scheduler_run_lock"
    oslock = logs / ".scheduler_run_lock.oslock"

    print(f"临时目录: {tmp}\n")
    try:
        # ---------------- 1. 原子写锁 ----------------
        print("[1] _write_run_lock 原子写锁")
        sched._write_run_lock(lock)
        import json

        data = json.loads(lock.read_text(encoding="utf-8"))
        check("写入后为合法 JSON", isinstance(data, dict))
        check("pid == 自身", data.get("pid") == os.getpid(), f"got={data.get('pid')}")
        check("含 started_at 字段", "started_at" in data)
        leftovers = list(logs.glob(".scheduler_run_lock.*.tmp"))
        check("无 .tmp 残留", not leftovers, f"leftover={leftovers}")
        # 覆盖已存在的锁（替换路径）
        sched._write_run_lock(lock)
        check("重复写入仍合法", json.loads(lock.read_text(encoding="utf-8"))["pid"] == os.getpid())
        check("重复写入无 .tmp 残留", not list(logs.glob(".scheduler_run_lock.*.tmp")))

        # ---------------- 2. _lock_age_hours ----------------
        print("\n[2] _lock_age_hours")
        check("缺失文件 → +inf（保证活性）", sched._lock_age_hours(logs / "nope") == float("inf"))
        check("刚写文件 age≈0", sched._lock_age_hours(lock) < 0.01)
        backdate(lock, 5.0)
        check("回拨 5h → age≈5", 4.9 < sched._lock_age_hours(lock) < 5.1)

        # ---------------- 3. _clear_stale_os_lock ----------------
        print("\n[3] _clear_stale_os_lock 老化清理")
        oslock.write_text("", encoding="utf-8")
        check("新鲜 OSlock → 保留(False)", sched._clear_stale_os_lock(oslock) is False)
        check("新鲜 OSlock 文件仍在", oslock.exists())
        backdate(oslock, 24.0)
        check("老化 OSlock → 清理(True)", sched._clear_stale_os_lock(oslock) is True)
        check("老化 OSlock 已删除", not oslock.exists())
        check("文件不存在 → True（可继续）", sched._clear_stale_os_lock(oslock) is True)

        # 阈值可覆盖
        oslock.write_text("", encoding="utf-8")
        backdate(oslock, 2.0)
        os.environ["PL5_RUN_LOCK_STALE_HOURS"] = "1"
        try:
            check(
                "阈值覆盖为 1h 后 age=2h → 清理",
                sched._clear_stale_os_lock(oslock) is True,
            )
        finally:
            os.environ.pop("PL5_RUN_LOCK_STALE_HOURS", None)
        if oslock.exists():
            oslock.unlink()

        # ---------------- 4. _resolve_run_lock ----------------
        print("\n[4] _resolve_run_lock 归属判定")
        # 4a 锁属于自身 → 直接 True
        sched._write_run_lock(lock)
        check("4a 自身持有 → True", sched._resolve_run_lock(lock, oslock) is True)

        # 4b 存活 pid（用自身 pid 但内容非自身时不可能，改用真实存活进程=自身父级不可用）→
        #     用「已死 pid」验证陈旧抢占
        dpid = dead_pid()
        lock.write_text(f'{{"pid": {dpid}}}', encoding="utf-8")
        if oslock.exists():
            oslock.unlink()
        check("4b 已死 pid 的陈旧锁 → 抢占成功(True)", sched._resolve_run_lock(lock, oslock) is True)
        check(
            "4b 抢占后锁归自身",
            json.loads(lock.read_text(encoding="utf-8"))["pid"] == os.getpid(),
        )
        check("4b 结束后 OSlock 已释放", not oslock.exists())

        # 4c 不可解析 + 较新 → 保守中止，且不删锁
        lock.write_text("{broken json!!", encoding="utf-8")
        check("4c 不可解析且较新 → 中止(False)", sched._resolve_run_lock(lock, oslock) is False)
        check("4c ★ 锁未被删除（保互斥）", lock.exists())
        check("4c 锁内容原样保留", lock.read_text(encoding="utf-8") == "{broken json!!")

        # 4d 不可解析 + 已老化 → 按残留清理后抢占
        backdate(lock, 24.0)
        check("4d 不可解析且已老化 → 抢占(True)", sched._resolve_run_lock(lock, oslock) is True)
        check(
            "4d 抢占后锁已重建且归自身",
            json.loads(lock.read_text(encoding="utf-8"))["pid"] == os.getpid(),
        )

        # 4e OSlock 被占用（新鲜）→ 不可抢占
        oslock.write_text("", encoding="utf-8")
        lock.unlink()
        check("4e OSlock 新鲜且被占 → False", sched._resolve_run_lock(lock, oslock) is False)
        oslock.unlink()

        # ---------------- 5. _release_run_lock ----------------
        print("\n[5] _release_run_lock 老化门控（本次拍板项）")
        # 5a 可解析 + 归自身 → 删除
        sched._write_run_lock(lock)
        sched._release_run_lock()
        check("5a 归自身的锁 → 正常释放", not lock.exists())

        # 5b 可解析 + 归他人 → 不删
        lock.write_text(f'{{"pid": {dead_pid()}}}', encoding="utf-8")
        sched._release_run_lock()
        check("5b 归他人的锁 → 不删", lock.exists())

        # 5c 不可解析 + 较新 → ★不删（原行为会删）
        lock.write_text("not-json-at-all", encoding="utf-8")
        sched._release_run_lock()
        check("5c ★ 不可解析且较新 → 不删锁（原行为会删）", lock.exists())
        check("5c 内容未被改动", lock.read_text(encoding="utf-8") == "not-json-at-all")

        # 5d 不可解析 + 已老化 → 清理（保证不会永久卡死）
        backdate(lock, 24.0)
        sched._release_run_lock()
        check("5d 不可解析且已老化 → 清理（保证活性）", not lock.exists())

        # 5e 锁不存在 → 不报错
        try:
            sched._release_run_lock()
            check("5e 锁不存在 → 静默通过", True)
        except Exception as e:
            check("5e 锁不存在 → 静默通过", False, f"{type(e).__name__}: {e}")

        # ---------------- 6. _on_run_lock_error 互斥优先 + 活性兜底 ----------------
        print("\n[6] _on_run_lock_error（2026-09-04：原无条件放行 → 分级处置）")
        # 6a 锁归属自身 → 异常在持锁之后，放行安全，且计数清零
        sched._bump_run_lock_failures()
        sched._bump_run_lock_failures()
        sched._write_run_lock(lock)
        check("6a 锁归自身 → 放行(True)", sched._on_run_lock_error("测试", RuntimeError("x"), lock) is True)
        check("6a ★ 连续失败计数已清零", sched._read_run_lock_failures() == 0)

        # 6b 锁归属无法证明 + 无计数 → 保守中止（原行为会放行！）
        sched._reset_run_lock_failures()
        lock.write_text("{bad", encoding="utf-8")
        check("6b ★ 不可解析+无计数 → 保守(False)（原无条件 True）",
              sched._on_run_lock_error("测试", RuntimeError("x"), lock) is False)
        check("6b 计数=1", sched._read_run_lock_failures() == 1)

        # 6c 未达阈值 → 仍保守
        check("6c 未达阈值(2/3) → 仍保守(False)",
              sched._on_run_lock_error("测试", RuntimeError("x"), lock) is False)
        check("6c 计数=2", sched._read_run_lock_failures() == 2)

        # 6d 达阈值 → 降级放行（保证不永久卡死）
        check("6d 达阈值(3/3) → 降级放行(True)",
              sched._on_run_lock_error("测试", RuntimeError("x"), lock) is True)
        check("6d 计数=3", sched._read_run_lock_failures() == 3)

        # 6e 成功持锁 → 计数清零（环境恢复后自动回到严格互斥）
        sched._write_run_lock(lock)
        sched._reset_run_lock_failures()
        check("6e 成功持锁后计数清零", sched._read_run_lock_failures() == 0)

        # 6f 阈值可覆盖
        sched._reset_run_lock_failures()
        lock.write_text("{bad", encoding="utf-8")
        os.environ["PL5_RUN_LOCK_FAIL_OPEN_AFTER"] = "1"
        try:
            check("6f 阈值=1 → 首次即放行(活性兜底)",
                  sched._on_run_lock_error("测试", RuntimeError("x"), lock) is True)
        finally:
            os.environ.pop("PL5_RUN_LOCK_FAIL_OPEN_AFTER", None)
            sched._reset_run_lock_failures()

        print("\n" + "=" * 62)
        print(f"RESULT: {PASS} PASS / {FAIL} FAIL")
        if FAILED_CASES:
            print("失败用例: " + ", ".join(FAILED_CASES))
        print("=" * 62)
        return 0 if FAIL == 0 else 1
    finally:
        mod.LOGS_DIR = orig_logs
        mod.logger = orig_logger
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
