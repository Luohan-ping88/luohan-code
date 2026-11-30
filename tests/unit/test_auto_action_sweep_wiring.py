"""闭环监督动作仲裁接线守卫（2026-11-22「阶段1影子模式」落地）。

镜像 test_supervisor_sweep_wiring.py 范式，锁定：
  - 层1 动态：enabled=True（或缺省）时挂主链，锚位 supervisor_sweep 之后、
    observability_center_sweep 之前（否则 OC 快照看到本任务 pending → O-111②）。
  - 层2 回退：enabled=False 不挂链；依赖图声明 supervisor_sweep（需本周期六维快照）。
  - 层3 AST：任务体必跑影子仲裁脚本（带 --mode/--state-path/--ledger-path），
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


def _bare(config: dict) -> AutoSchedulerV8:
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
    def test_anchor_supervisor_then_auto_action_then_oc(self):
        sched = _bare({
            "closed_loop_auto_action": {"enabled": True},
            "supervisory_subsystem": {"enabled": True},
        })
        sched._build_task_map()
        ct = sched.custom_tasks
        assert "auto_action_sweep" in ct
        assert ct.index("supervisor_sweep") < ct.index("auto_action_sweep")
        assert ct.index("auto_action_sweep") < ct.index("observability_center_sweep")
        _disp, handler = sched.task_map["auto_action_sweep"]
        assert callable(handler)

    def test_default_on_when_section_missing(self):
        sched = _bare({})
        sched._build_task_map()
        assert "auto_action_sweep" in sched.custom_tasks

    def test_disabled_removed_from_chain(self):
        sched = _bare({"closed_loop_auto_action": {"enabled": False}})
        sched._build_task_map()
        assert "auto_action_sweep" not in sched.custom_tasks

    def test_dependency_on_supervisor(self):
        sched = _bare({"closed_loop_auto_action": {"enabled": True}})
        sched._build_task_map()
        assert sched.task_dependencies["auto_action_sweep"] == ["supervisor_sweep"]

    def test_oc_depends_on_both_supervision_tasks(self):
        """P1-A：OC 依赖须含两份监督任务，关闭任务由 active 过滤自动剔除。"""
        sched = _bare({})
        sched._build_task_map()
        oc_deps = sched.task_dependencies["observability_center_sweep"]
        assert "supervisor_sweep" in oc_deps
        assert "auto_action_sweep" in oc_deps

    def test_insertion_idempotent(self):
        sched = _bare({"closed_loop_auto_action": {"enabled": True}})
        sched._build_task_map()
        first = list(sched.custom_tasks)
        sched._build_task_map()
        assert sched.custom_tasks == first
        assert sched.custom_tasks.count("auto_action_sweep") == 1

    def test_config_section_present(self):
        root = Path(__file__).resolve().parents[2]
        cfg = json.loads((root / "config" / "scheduler_config_v8.json").read_text(encoding="utf-8"))
        sec = cfg.get("closed_loop_auto_action")
        assert isinstance(sec, dict) and sec.get("enabled") is True
        assert sec.get("mode") == "apply"
        assert sec.get("state_path") == "models/auto_action_state.json"
        assert sec.get("verify_state_path") == "models/auto_action_verify_state.json"
        assert sec.get("breaker", {}).get("failure_threshold") == 3
        assert sec.get("verify", {}).get("pending_max_cycles") == 2


class TestStaticLocks:
    def _src(self) -> str:
        tree = ast.parse(SRC_PATH.read_text(encoding="utf-8"))
        return ast.unparse(
            _find_method(tree, "AutoSchedulerV8", "task_auto_action_sweep")
        ).replace("'", '"')

    def test_shadow_script_invoked(self):
        src = self._src()
        assert "run_auto_action.py" in src
        assert '"--mode"' in src and '"--state-path"' in src and '"--ledger-path"' in src

    def test_verify_paths_passed_and_payload_reported(self):
        src = self._src()
        assert '"--verify-state-path"' in src and '"--verify-ledger-path"' in src
        assert '"verify_status"' in src and '"breaker_open"' in src

    def test_nonblocking_error_path(self):
        tree = ast.parse(SRC_PATH.read_text(encoding="utf-8"))
        fn = _find_method(tree, "AutoSchedulerV8", "task_auto_action_sweep")
        assert any(isinstance(n, ast.Try) for n in ast.walk(fn))
        assert "非阻断" in ast.unparse(fn)
        handler = fn.body[-1]
        assert isinstance(handler, ast.Try)
        assert isinstance(handler.handlers[0].body[-1], ast.Return)
        assert ast.unparse(handler.handlers[0].body[-1]) == "return True"
