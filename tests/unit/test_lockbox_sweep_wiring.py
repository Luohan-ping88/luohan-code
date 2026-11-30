"""M1-06 锁箱同步/评估接线守卫（2026-11-18「方案 A」落地）。

背景：锁箱 sync 与两个评估脚本此前是手工命令，日循环从未调用，导致连续 5 个
周期只积累台账、锁箱期数停在 0。本文件锁定三件事：

  - 层1 动态：enabled=True（或缺省）时挂主链，且锚位在 send_report 之后、
    observability_center_sweep 之前（否则 OC 快照会看到本任务 pending，
    触发 O-111② 同类 pipeline.healthy 结构性恒 False）。
  - 层2 回退：enabled=False 时不挂链；依赖图声明 send_report。
  - 层3 AST：任务体每周期必跑 sync；两评估均带 --min-periods 门控；
    异常非阻断（try/except 且 except 内 return True）。

构造范式复用 test_v8_lateral_tasks_guard.py：__new__ 跳过重型 __init__。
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
        sched = _bare_scheduler({"prospective_lockbox": {"enabled": True}})
        sched._build_task_map()
        ct = sched.custom_tasks
        assert "lockbox_sweep" in ct
        assert ct.index("send_report") < ct.index("lockbox_sweep")
        assert ct.index("lockbox_sweep") < ct.index("observability_center_sweep")
        _disp, handler = sched.task_map["lockbox_sweep"]
        assert callable(handler)

    def test_default_on_when_section_missing(self):
        """缺省即启用（与 learning_artifact_sweep 同款默认开）。"""
        sched = _bare_scheduler({})
        sched._build_task_map()
        assert "lockbox_sweep" in sched.custom_tasks

    def test_disabled_removed_from_chain(self):
        sched = _bare_scheduler({"prospective_lockbox": {"enabled": False}})
        sched._build_task_map()
        assert "lockbox_sweep" not in sched.custom_tasks

    def test_dependency_declared(self):
        sched = _bare_scheduler({"prospective_lockbox": {"enabled": True}})
        sched._build_task_map()
        assert sched.task_dependencies["lockbox_sweep"] == ["send_report"]

    def test_insertion_idempotent(self):
        sched = _bare_scheduler({"prospective_lockbox": {"enabled": True}})
        sched._build_task_map()
        first = list(sched.custom_tasks)
        sched._build_task_map()
        assert sched.custom_tasks == first
        assert sched.custom_tasks.count("lockbox_sweep") == 1


class TestStaticLocks:
    """层3 AST：sync 必跑 + 评估门控 + 非阻断。"""

    def _src(self) -> str:
        tree = ast.parse(SRC_PATH.read_text(encoding="utf-8"))
        return ast.unparse(
            _find_method(tree, "AutoSchedulerV8", "task_lockbox_sweep")
        ).replace("'", '"')

    def test_sync_runs_unconditionally(self):
        src = self._src()
        assert "build_prospective_lockbox.py" in src
        assert '"--sync"' in src

    def test_lockbox_path_matches_script_default(self):
        """config 的 lockbox_path 必须与 build 脚本 DEFAULT_OUT 逐字一致。

        两份独立常量一旦漂移：sync 会写 A 文件、就绪度读 B 文件，
        n_actual 永久停滞而异常非阻断 ⇒ 第 30 期永不触发评估。
        """
        root = Path(__file__).resolve().parents[2]
        cfg = json.loads((root / "config" / "scheduler_config_v8.json").read_text(encoding="utf-8"))
        rel = (cfg.get("prospective_lockbox") or {}).get("lockbox_path")
        assert rel, "config.prospective_lockbox.lockbox_path 缺失"

        script_tree = ast.parse(
            (root / "scripts" / "experiments" / "build_prospective_lockbox.py").read_text(
                encoding="utf-8"
            )
        )
        default_parts: list[str] = []
        for node in script_tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "DEFAULT_OUT" for t in node.targets
            ):
                parts = [
                    n
                    for n in ast.walk(node.value)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)
                ]
                # ast.walk 是 BFS，取源码列序才能还原 ROOT / "experiments" / ... 的拼接顺序
                default_parts = [n.value for n in sorted(parts, key=lambda n: n.col_offset)]
        assert default_parts, "build_prospective_lockbox.DEFAULT_OUT 未找到"
        assert rel.replace("\\", "/") == "/".join(default_parts)

        # 处理器必须读配置键，且缺省值也等于脚本真源（防止只改配置不改代码）
        fn_tree = ast.parse(SRC_PATH.read_text(encoding="utf-8"))
        fn_src = ast.unparse(
            _find_method(fn_tree, "AutoSchedulerV8", "task_lockbox_sweep")
        ).replace("'", '"')
        assert '_cfg.get("lockbox_path")' in fn_src
        assert "/".join(default_parts) in fn_src

    def test_sync_never_gated(self):
        """反向用例：sync 的脚本名与 --sync 实参不得位于任何 If 子树内。"""
        tree = ast.parse(SRC_PATH.read_text(encoding="utf-8"))
        fn = _find_method(tree, "AutoSchedulerV8", "task_lockbox_sweep")
        parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(fn):
            for child in ast.iter_child_nodes(parent):
                parents[child] = parent
        for lit in ("build_prospective_lockbox.py", "--sync"):
            nodes = [
                n
                for n in ast.walk(fn)
                if isinstance(n, ast.Constant) and n.value == lit
            ]
            assert nodes, f"{lit} 消失（sync 被删或改名）"
            for node in nodes:
                cur = node
                while cur in parents and cur is not fn:
                    cur = parents[cur]
                    if isinstance(cur, ast.If):
                        # 脚本存在性 if（_sync.exists()）是合法防御；就绪度门控才是禁区
                        cond = ast.unparse(cur.test)
                        assert not any(
                            k in cond for k in ("n_actual", "n_ledger", "min_periods")
                        ), f"{lit} 被就绪度门控（sync 必须无条件）"

    def test_both_evals_gated_by_min_periods(self):
        src = self._src()
        assert "run_prospective_lockbox_eval.py" in src
        assert "run_model_probs_shadow.py" in src
        assert src.count("--min-periods") >= 2

    def test_nonblocking_error_path(self):
        tree = ast.parse(SRC_PATH.read_text(encoding="utf-8"))
        fn = _find_method(tree, "AutoSchedulerV8", "task_lockbox_sweep")
        assert any(isinstance(n, ast.Try) for n in ast.walk(fn))
        src = ast.unparse(fn)
        assert "非阻断" in src
        # 异常分支必须以 return True 收尾（非阻断纪律：不阻断后续任务）
        handler = fn.body[-1]
        assert isinstance(handler, ast.Try)
        assert isinstance(handler.handlers[0].body[-1], ast.Return)
        assert ast.unparse(handler.handlers[0].body[-1]) == "return True"
