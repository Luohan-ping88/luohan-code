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

# ── B) 误删主链 def → 早起失败 ──
inst2 = make_stub()
# 模拟 2026-08-14 事故：task_reconcile_archive 的 def 被删（方法在类上，须从类删）
# 【2026-12-15 修复】该 handler 现由 TaskHandlersMixin 提供（src/app/_scheduler_task_handlers.py），
# 并非 AutoSchedulerV8 自身属性 ⇒ 原 `del Cls.task_reconcile_archive` 必然抛 AttributeError，
# 使本自检（pre_cycle_deep_audit P1.4 门）恒失败。改为在 MRO 中定位真正持有该方法的类，
# 删除后于 finally 恢复，避免污染同进程后续逻辑。
_owner = next(c for c in Cls.__mro__ if "task_reconcile_archive" in c.__dict__)
_removed = _owner.__dict__["task_reconcile_archive"]
delattr(_owner, "task_reconcile_archive")
# 【2026-10-08 复检修复·O-50】负例必然让 _build_task_map() 走模块级 logger
# （auto_scheduler_v8.py:L80 `get_logger("scheduler")`）打出 2 条 ERROR 到
# logs/system.log —— 与「主链 def 真被误删」的告警**完全同形**，导致每日复检第 4 条
# 错误扫描必然误报一次。判定逻辑一字不改，仅在负例期间把该 logger 抬到 CRITICAL
# 屏蔽预期告警，结束后恢复；正例(A)的解析结果不受影响。
# 注：直接 `logging.getLogger("scheduler")` 取到的是**另一个**空 logger（真实名是
# `PL5.scheduler`，get_logger() 统一加 PL5. 前缀，见 src/core/utils/logger.py:L167）
# → 屏蔽不生效（本轮首版踩此坑：实测 system.log 仍多 2 行 ERROR）。此处直接复用
# 被测模块的 logger 对象，既准确又不新增命名空间字面量（O-37/O-39 扫描项）。
_sched_log = getattr(mod, "logger", None)
if _sched_log is None:  # 兜底：模块无 logger 属性时退回「模块名」logger（非字面量）
    _sched_log = logging.getLogger(mod.__name__)
_prev_level = _sched_log.level
_sched_log.setLevel(logging.CRITICAL)
try:
    try:
        inst2._build_task_map()
        print("[FAIL] B) 误删主链 def 未触发早起失败 —— 漏洞仍在!")
        sys.exit(1)
    except RuntimeError as e:
        print(f"[OK] B) 误删主链 def → 早起失败(清晰报错): {str(e)[:80]}...")
    except AttributeError as e:
        print(f"[FAIL] B) 仍抛 AttributeError 崩溃循环: {e}")
        sys.exit(1)
finally:
    setattr(_owner, "task_reconcile_archive", _removed)
    _sched_log.setLevel(_prev_level)

print("ALL_SELFCHECK_PASS")
