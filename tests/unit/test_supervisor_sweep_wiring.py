"""监督子系统接线守卫（2026-11-22「六维监督子系统」落地）。

锁定三件事（镜像 test_lockbox_sweep_wiring.py 范式）：
  - 层1 动态：enabled=True（或缺省）时挂主链，且锚位在 send_report 之后、
    observability_center_sweep 之前（否则 OC 快照会看到本任务 pending，
    触发 O-111② 同类 pipeline.healthy 结构性恒 False）。
  - 层2 回退：enabled=False 时不挂链；依赖图声明 send_report。
  - 层3 AST：任务体每周期必跑采集器；带 --report-dir / --snapshot-path；
    异常非阻断（try/except 且 except 内 return True）。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

from src.app.auto_scheduler_v8 import AutoSchedulerV8

SRC_PATH = Path(__file__).resolve().parents[2] / "src" / "app" / "auto_scheduler_v8.py"
# 【大文件拆分 2026-11-30】任务体已迁入 Mixin，AST 守卫需同时扫描两份真源。
MIXIN_PATH = (
    Path(__file__).resolve().parents[2] / "src" / "app" / "_scheduler_task_handlers.py"
)


def _bare_scheduler(config: dict) -> AutoSchedulerV8:
    obj = AutoSchedulerV8.__new__(AutoSchedulerV8)
    obj.orchestrator = SimpleNamespace(state={"tasks": {}})
    obj.config = config
    return obj


def _find_method(tree: ast.Module, cls_name: str, fn_name: str) -> ast.FunctionDef:
    for path in (SRC_PATH, MIXIN_PATH):
        parsed = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(parsed):
            if isinstance(node, ast.ClassDef) and node.name in (cls_name, "TaskHandlersMixin"):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name == fn_name:
                        return item
    raise AssertionError(f"{cls_name}.{fn_name} 未找到")


class TestInsertion:
    """层1/层2：挂链、锚位、回退开关、依赖声明。"""

    def test_enabled_anchor_between_report_and_oc(self):
        sched = _bare_scheduler({"supervisory_subsystem": {"enabled": True}})
        sched._build_task_map()
        ct = sched.custom_tasks
        assert "supervisor_sweep" in ct
        assert ct.index("send_report") < ct.index("supervisor_sweep")
        assert ct.index("supervisor_sweep") < ct.index("observability_center_sweep")
        _disp, handler = sched.task_map["supervisor_sweep"]
        assert callable(handler)

    def test_default_on_when_section_missing(self):
        sched = _bare_scheduler({})
        sched._build_task_map()
        assert "supervisor_sweep" in sched.custom_tasks

    def test_disabled_removed_from_chain(self):
        sched = _bare_scheduler({"supervisory_subsystem": {"enabled": False}})
        sched._build_task_map()
        assert "supervisor_sweep" not in sched.custom_tasks

    def test_dependency_declared(self):
        sched = _bare_scheduler({"supervisory_subsystem": {"enabled": True}})
        sched._build_task_map()
        assert sched.task_dependencies["supervisor_sweep"] == ["send_report"]

    def test_oc_depends_on_both_supervision_tasks(self):
        """P1-A：OC 快照须晚于 supervisor/auto_action，否则编排路径下会抢跑（O-111②）。"""
        sched = _bare_scheduler({})
        sched._build_task_map()
        oc_deps = sched.task_dependencies["observability_center_sweep"]
        assert "supervisor_sweep" in oc_deps
        assert "auto_action_sweep" in oc_deps

    def test_insertion_idempotent(self):
        sched = _bare_scheduler({"supervisory_subsystem": {"enabled": True}})
        sched._build_task_map()
        first = list(sched.custom_tasks)
        sched._build_task_map()
        assert sched.custom_tasks == first
        assert sched.custom_tasks.count("supervisor_sweep") == 1

    def test_config_section_present(self):
        root = Path(__file__).resolve().parents[2]
        cfg = json.loads((root / "config" / "scheduler_config_v8.json").read_text(encoding="utf-8"))
        sec = cfg.get("supervisory_subsystem")
        assert isinstance(sec, dict) and sec.get("enabled") is True
        assert sec.get("snapshot_path") == "logs/supervisor_snapshot.json"


class TestStaticLocks:
    """层3 AST：采集器必调 + 参数透传 + 非阻断。"""

    def _src(self) -> str:
        tree = ast.parse(SRC_PATH.read_text(encoding="utf-8"))
        return ast.unparse(
            _find_method(tree, "AutoSchedulerV8", "task_supervisor_sweep")
        ).replace("'", '"')

    def test_collector_invoked_unconditionally(self):
        src = self._src()
        assert "build_supervisor_report.py" in src
        assert '"--report-dir"' in src
        assert '"--snapshot-path"' in src

    def test_collector_never_gated_by_readiness(self):
        """反向用例：采集器调用不得位于任何就绪度门控 If 子树内（每周期必跑）。"""
        tree = ast.parse(SRC_PATH.read_text(encoding="utf-8"))
        fn = _find_method(tree, "AutoSchedulerV8", "task_supervisor_sweep")
        parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(fn):
            for child in ast.iter_child_nodes(parent):
                parents[child] = parent
        nodes = [
            n for n in ast.walk(fn)
            if isinstance(n, ast.Constant) and n.value == "build_supervisor_report.py"
        ]
        assert nodes, "采集器脚本名消失"
        for node in nodes:
            cur = node
            while cur in parents and cur is not fn:
                cur = parents[cur]
                if isinstance(cur, ast.If):
                    cond = ast.unparse(cur.test)
                    assert not any(
                        k in cond for k in ("n_actual", "n_ledger", "min_periods", "overall", "verdict")
                    ), "采集器被就绪度门控（必须每周期必跑）"

    def test_nonblocking_error_path(self):
        tree = ast.parse(SRC_PATH.read_text(encoding="utf-8"))
        fn = _find_method(tree, "AutoSchedulerV8", "task_supervisor_sweep")
        assert any(isinstance(n, ast.Try) for n in ast.walk(fn))
        src = ast.unparse(fn)
        assert "非阻断" in src
        handler = fn.body[-1]
        assert isinstance(handler, ast.Try)
        assert isinstance(handler.handlers[0].body[-1], ast.Return)
        assert ast.unparse(handler.handlers[0].body[-1]) == "return True"
