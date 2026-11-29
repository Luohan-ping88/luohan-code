#!/usr/bin/env python
"""P1 任务互斥隔离单测（2026-09-02）

目标：验证新增的进程内任务级互斥原语 + run_task_manually 判重路径：
  V1 原语基本语义（acquire/release/幂等）
  V2 wait(timeout=0) 仅尝试一次
  V3 跨线程等待：持有者释放后等待者能抢占
  V4 run_task_manually 并发判重：第二路被拦且不执行主体、不标失败
  V5 串行重复调用不受影响（间隔执行仍能正常跑）
  V6 主链 for 循环槽位登记/释放语义（模拟 _last_task_slot 交接）

纪律：全程不实例化真实 PL5SchedulerV8（避免加载模型/写生产文件），
      用 unbound 方法 + fake self 调用真实代码路径。
"""

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def main():
    print("=" * 78)
    print("P1 任务互斥隔离单测 (2026-09-02)")
    print("=" * 78)

    from src.app import auto_scheduler_v8 as M

    acquire = M._task_slot_acquire
    release = M._task_slot_release
    wait = M._task_slot_wait

    # ── V1 原语基本语义 ──
    print("\n[V1] 原语基本语义")
    t1 = "task__v1"
    release(t1)  # 确保干净
    check("首次 acquire 成功", acquire(t1) is True)
    check("重复 acquire 被拒", acquire(t1) is False)
    release(t1)
    check("release 后可再 acquire", acquire(t1) is True)
    release(t1)
    release(t1)  # 幂等
    check("release 幂等", acquire(t1) is True)
    release(t1)

    # ── V2 wait(timeout=0) 仅尝试一次 ──
    print("\n[V2] wait(timeout=0) 仅尝试一次")
    t2 = "task__v2"
    release(t2)
    check("空闲时立即获得", wait(t2, timeout_sec=0) is True)
    t0 = time.time()
    got = wait(t2, timeout_sec=0)
    elapsed = time.time() - t0
    check("被占时不等待直接失败", got is False and elapsed < 0.5, f"elapsed={elapsed:.3f}s")
    release(t2)

    # ── V3 跨线程等待 ──
    print("\n[V3] 跨线程等待（持有者 1.5s 后释放）")
    t3 = "task__v3"
    release(t3)
    acquire(t3)
    result = {"ok": False, "elapsed": -1.0}

    def holder():
        time.sleep(1.5)
        release(t3)

    def waiter():
        _t0 = time.time()
        result["ok"] = wait(t3, timeout_sec=10, poll_sec=0.2)
        result["elapsed"] = time.time() - _t0

    th_h = threading.Thread(target=holder)
    th_w = threading.Thread(target=waiter)
    th_w.start()
    th_h.start()
    th_h.join()
    th_w.join()
    check("等待者最终抢占成功", result["ok"] is True)
    check(
        "等待耗时≈1.5s（确为等待而非并发重跑）",
        1.2 <= result["elapsed"] <= 2.6,
        f"elapsed={result['elapsed']:.2f}s",
    )
    release(t3)

    # ── V4/V5 run_task_manually 并发判重（用 fake self 调真实代码） ──
    print("\n[V4/V5] run_task_manually 并发判重（真实代码路径 + fake self）")

    class FakeOrchestrator:
        def __init__(self):
            self.events = []

        def start_task(self, name):
            self.events.append(("start", name))

        def complete_task(self, name, result=None):
            self.events.append(("complete", name))

        def fail_task(self, name, reason=""):
            self.events.append(("fail", name))

        def get_task_status(self, name):
            return "pending"

        def get_next_pending_task(self):
            return None

    class FakeScheduler:
        """仅提供 run_task_manually 所需的属性，避免加载生产资源。"""

        def __init__(self, run_sec=1.0):
            self.task_map = {"demo_task": ("演示任务", self._task_fn)}
            self.orchestrator = FakeOrchestrator()
            self.workflow_enabled = False
            self.run_count = 0
            self.run_sec = run_sec

        def _task_fn(self):
            self.run_count += 1
            time.sleep(self.run_sec)
            return True

        def _acquire_run_lock(self):
            return True

        def execute_with_retry(self, task_func, task_name, *a, **kw):
            return task_func(*a, **kw)

        # 委派到真实实现（unbound 调用，self 仍为 fake）
        def _run_task_manually_inner(self, task_name, from_chain=False):
            return M.AutoSchedulerV8._run_task_manually_inner(self, task_name, from_chain)

    t4 = "demo_task"
    release(t4)

    sched = FakeScheduler(run_sec=1.0)
    outcomes = {}
    errors = []

    def call():
        try:
            outcomes[threading.current_thread().name] = M.AutoSchedulerV8.run_task_manually(
                sched, t4, False
            )
        except Exception as e:
            errors.append(f"{threading.current_thread().name}: {type(e).__name__}: {e}")

    th_a = threading.Thread(target=call, name="A(主链)")
    th_b = threading.Thread(target=call, name="B(回调链)")
    th_a.start()
    time.sleep(0.2)  # 确保 A 先抢占
    th_b.start()
    th_a.join()
    th_b.join()

    check("无异常抛出", not errors, str(errors))
    check("A 执行成功", outcomes.get("A(主链)") is True, f"outcomes={outcomes}")
    check("B 被互斥拦截（返回 False）", outcomes.get("B(回调链)") is False, f"outcomes={outcomes}")
    check("任务主体仅执行 1 次（去重生效）", sched.run_count == 1, f"run_count={sched.run_count}")
    fails = [e for e in sched.orchestrator.events if e[0] == "fail"]
    check("被拦截方未标 fail_task（不污染 workflow_state）", not fails, f"fail_events={fails}")
    release(t4)

    # ── V6 串行重复调用不受影响 ──
    print("\n[V6] 串行（间隔）重复调用仍可正常执行")
    r1 = M.AutoSchedulerV8.run_task_manually(sched, t4, False)
    r2 = M.AutoSchedulerV8.run_task_manually(sched, t4, False)
    check("串行第一次成功", r1 is True)
    check("串行第二次成功（槽位已释放）", r2 is True)
    check("主体累计执行 3 次（1 并发 + 2 串行）", sched.run_count == 3, f"run_count={sched.run_count}")
    release(t4)

    print("\n" + "=" * 78)
    print(f"总判: {'✅ PASS' if FAIL == 0 else '❌ FAIL'}  (PASS={PASS}, FAIL={FAIL})")
    print("=" * 78)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
