"""LBSC M0-A / M2 前置 v8 接线守卫：process_monitor + lateral_supply 任务注册与锚位。

覆盖（Tessa D 层四层）：
  - 层1 动态：enabled=True 下 _build_task_map 后两任务挂链且锚位正确
    （process_monitor == data_fetch+1；lateral_supply 在 send_report 之前）、
    task_map 两键 handler callable。
  - 层2 默认关：config={} / 节缺失 / enabled="garbage"（非布尔真值）→ 两任务都不挂链
    （失败关闭语义，门控严格 `is True` 判断）。
  - 层3 锁：注册表含两新元组（真源 src/app/scheduler/task_registry.py）；
    两 handler 的 except 体内存在 `return False`；两门控默认 False 且严格布尔。
  - 层4（既有测试更新见 test_scheduler_chain.py / test_o20_all_success_gate.py）。

构造实例复用 tests/unit/test_scheduler_chain.py 的 _bare_scheduler() 范式
（__new__ 跳过重型 __init__，仅注入最小属性），全程不触碰生产状态/结果文件。

【2026-12-15 架构重构】任务注册表/门控规则已从 auto_scheduler_v8.py 迁到
src/app/scheduler/task_registry.py（原实现为 ~330 行顺序 if/else + 三份主链副本）。
层3 断言随之指向声明式真源，不再解析已不存在的 `_registry` 局部字面量与 insert if 块。
"""

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app.auto_scheduler_v8 import AutoSchedulerV8
from src.app.scheduler.task_registry import GATED_TASKS, TASK_REGISTRY

SRC_PATH = Path(__file__).resolve().parents[2] / "src" / "app" / "auto_scheduler_v8.py"


# ---------------------------------------------------------------------------
# 层1/层2 公共构造（复用 test_scheduler_chain._bare_scheduler 范式）
# ---------------------------------------------------------------------------
def _bare_scheduler():
    """跳过重型 __init__ 的 AutoSchedulerV8 实例，仅挂载 _build_task_map 所需最小属性。"""
    obj = AutoSchedulerV8.__new__(AutoSchedulerV8)
    # _sync_chain_tasks_into_orchestrator_state 只需 orchestrator.state["tasks"]
    obj.orchestrator = SimpleNamespace(state={"tasks": {}})
    return obj


class TestLayer1DynamicInsertion:
    """层1 动态：enabled=True 时挂链 + 锚位 + handler 可调用。"""

    def test_enabled_tasks_inserted_at_anchors(self):
        sched = _bare_scheduler()
        sched.config = {
            "process_monitor": {"enabled": True},
            "lateral_supply": {"enabled": True},
        }
        sched._build_task_map()
        ct = sched.custom_tasks

        # process_monitor: 锚 data_fetch+1（data_fetch 之后立即执行）
        assert "process_monitor" in ct
        assert ct.index("process_monitor") == ct.index("data_fetch") + 1

        # lateral_supply: send_report 之后（【审计 H1/H7 2026-10-25】影子裁决不得
        # 阻塞交付——direction_admission_shadow 家族曾实测卡 ~24min/CPU 100%，
        # 置于交付前会等量拖慢邮件。旧锁「先于报告吃最新 verdict」随之退役，
        # 顺序耦合改由「影子在交付后按链序仍后于 signal_gate_sweep」承接）。
        assert "lateral_supply" in ct
        assert ct.index("lateral_supply") > ct.index("send_report")

        # task_map 两键 handler callable
        for key in ("process_monitor", "lateral_supply"):
            assert key in sched.task_map, f"task_map 缺 {key}"
            _disp, _handler = sched.task_map[key]
            assert callable(_handler), f"{key} 的 handler 不可调用"

    def test_insertion_idempotent(self):
        # 重跑 _build_task_map 不产生重复（防重复守卫）
        sched = _bare_scheduler()
        sched.config = {
            "process_monitor": {"enabled": True},
            "lateral_supply": {"enabled": True},
        }
        sched._build_task_map()
        first = list(sched.custom_tasks)
        sched._build_task_map()
        assert sched.custom_tasks == first
        assert sched.custom_tasks.count("process_monitor") == 1
        assert sched.custom_tasks.count("lateral_supply") == 1


class TestLayer2DefaultOff:
    """层2 默认关：config={} / 节缺失 / enabled="garbage" → 两任务都不挂链。"""

    @pytest.mark.parametrize(
        "config",
        [
            {},  # config 全空
            {"process_monitor": {}, "lateral_supply": {}},  # 节缺失 enabled 键
            {
                "process_monitor": {"enabled": "garbage"},
                "lateral_supply": {"enabled": "garbage"},
            },  # 非布尔真值 → 失败关闭
            {
                "process_monitor": {"enabled": False},
                "lateral_supply": {"enabled": False},
            },  # 显式 False
        ],
    )
    def test_disabled_tasks_not_in_chain(self, config):
        sched = _bare_scheduler()
        sched.config = config
        sched._build_task_map()
        assert "process_monitor" not in sched.custom_tasks
        assert "lateral_supply" not in sched.custom_tasks


# ---------------------------------------------------------------------------
# 层3 AST 锁（直接解析生产源码，非复刻实现）
# ---------------------------------------------------------------------------
def _module_tree() -> ast.Module:
    return ast.parse(SRC_PATH.read_text(encoding="utf-8"))


def _find_function(tree: ast.Module, name: str):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def _registry_entries() -> list[tuple]:
    """注册表三元组（真源：task_registry.TASK_REGISTRY）。"""
    return list(TASK_REGISTRY)


def _has_except_return_false(fn) -> bool:
    """handler 的任一 except 体内是否存在 `return False`。"""
    for node in ast.walk(fn):
        if isinstance(node, ast.ExceptHandler):
            for stmt in ast.walk(node):
                if (
                    isinstance(stmt, ast.Return)
                    and isinstance(stmt.value, ast.Constant)
                    and stmt.value.value is False
                ):
                    return True
    return False


def _has_enabled_default_false_if(section: str) -> bool:
    """门控声明是否满足「默认 False + 严格布尔」的失败关闭语义（声明式真源）。"""
    gate = next((g for g in GATED_TASKS if g.config_key == section), None)
    return bool(gate is not None and gate.default is False and gate.strict is True)


class TestLayer3AstLock:
    """层3 锁：注册表元组 / except return False / 门控默认 False 且严格布尔。"""

    def test_registry_contains_new_entries(self):
        entries = _registry_entries()
        assert (
            "process_monitor",
            "任务18: 过程监控证据产出",
            "task_process_monitor",
        ) in entries
        assert (
            "lateral_supply",
            "任务19: 侧边界供给裁决(影子)",
            "task_lateral_supply_sweep",
        ) in entries

    @pytest.mark.parametrize(
        "handler_name",
        ["task_process_monitor", "task_lateral_supply_sweep"],
    )
    def test_handler_except_has_return_false(self, handler_name):
        tree = _module_tree()
        fn = _find_function(tree, handler_name)
        assert fn is not None, f"缺 handler: {handler_name}"
        assert _has_except_return_false(fn), f"{handler_name} 的 except 体内缺 return False"

    @pytest.mark.parametrize("section", ["process_monitor", "lateral_supply"])
    def test_gate_defaults_false_and_strict(self, section):
        assert _has_enabled_default_false_if(section), (
            f"{section} 门控必须 default=False 且 strict=True（失败关闭：非布尔真值视为关闭）"
        )
