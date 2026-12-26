"""_build_task_map 启动自检回归测试：
A) 全部主链+可选处理器可解析（无缺失）；
B) 模拟误删某主链 def → 必须早起 RuntimeError（而非构造期 AttributeError 崩溃循环）。
"""

import importlib.util
import logging
import sys
from pathlib import Path

# [O-32 bootstrap 2026-10-04] 与 audit_gate_lock.py / cycle_ownership_probe.py 同款修复：
# `python scripts/<x>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError。
# 必须在 src 导入前把项目根（F:\PL5）插入 sys.path。
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "auto_scheduler_v8", str(_ROOT / "src" / "app" / "auto_scheduler_v8.py")
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
Cls = mod.AutoSchedulerV8


def make_stub():
    inst = Cls.__new__(Cls)
    inst.logger = get_logger(__name__)
    inst.logger.addHandler(logging.NullHandler())
    inst.config = {}
    # 【2026-10-25 P1.4 GATE_BLOCK 根因修复】本 stub 用 __new__ 绕过 __init__，
    # 而 _build_task_map() 尾部（auto_scheduler_v8.py:L824 `if self.orchestrator is not None`）
    # 依赖 __init__ 里 L108 赋值的 self.orchestrator = None（H7 active_tasks 机制引入）。
    # stub 缺该属性 -> AttributeError -> 既非成功标记也非失败模式 -> 审计按失败处理 GATE_BLOCK。
    # 生产路径安全：__init__ L108(赋值) 先于 L151(_build_task_map 调用)，属**测试侧失配**非生产回归。
    # 置 None 使 stub 走与「编排器未初始化」一致的空转分支，符合自检语义。
    inst.orchestrator = None
    return inst


# ── A) 正常解析 ──
inst = make_stub()
inst._build_task_map()
main = inst.custom_tasks
missing = [k for k in main if k not in inst.task_map]
assert not missing, f"主链缺失: {missing}"
# 2026-08-31: 8 个额外优化任务已删除(详见 auto_scheduler_v8.py _build_task_map 注释)，
# 注册任务由 28 降为 20(16 主链 + 4 可选)。下限同步更新为 20，防误删回归。
assert len(inst.task_map) >= 20, f"注册数异常: {len(inst.task_map)}"
print(f"[OK] A) 全部主链处理器解析成功: task_map={len(inst.task_map)} custom_tasks={len(main)}")

# ── B) 任务图负例 → 早起失败 ──
# 【2026-12-27 收口】原负例通过 `del Cls.task_reconcile_archive` 依赖「处理器方法名」
# 字面量：方法一旦移入 mixin / 更名，负例就不再产生信号。现改为直接构造任务图负例
# —— 传入一个注册表中不存在的运行时任务，必须由 `validate_task_graph` 抛
# TaskGraphError（与「处理器漏登记」等价的启动期硬失败语义）。
from src.app._task_graph import TaskGraphError, validate_task_graph  # noqa: E402

validate_task_graph()  # 正例：当前注册表/主链/依赖自洽
print("[OK] B0) validate_task_graph 正例通过")

try:
    validate_task_graph(["__removed_handler__"])
    print("[FAIL] B) 未登记的任务未触发早起失败 —— 漏洞仍在!")
    sys.exit(1)
except TaskGraphError as e:
    print(f"[OK] B) 任务图负例 → 早起失败(清晰报错): {str(e)[:80]}...")
except AttributeError as e:
    print(f"[FAIL] B) 仍抛 AttributeError 崩溃循环: {e}")
    sys.exit(1)

print("ALL_SELFCHECK_PASS")
