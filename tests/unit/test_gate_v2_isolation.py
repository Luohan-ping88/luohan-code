"""隔离性/默认行为不变：门控 v2 只能经影子桥接进入主链，且不得改变主链。

这是"默认不改变现有输出"的机器可检证明：

1. ``src/`` 下除 ``gate_v2`` 自身外，只有白名单模块可以 import
   ``gate_v2.shadow``（影子双写桥），且**不得**直接 import 判据/路由子模块；
2. 白名单里的 import 必须发生在函数体内（惰性导入），模块导入期不得拉起 gate_v2；
3. ``gate_v2`` 的裁决开关默认关闭，影子开关默认 ``shadow``（只记录不决策）。
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GATE_DIR = REPO / "src" / "core" / "evaluation" / "gate_v2"

#: 允许引用 ``gate_v2.shadow`` 的生产模块（影子双写的唯一入口）
SHADOW_CALLSITES = {
    "src/app/auto_scheduler_v8.py",
}
SHADOW_MODULE = "src.core.evaluation.gate_v2.shadow"


def _iter_src_files():
    for path in (REPO / "src").rglob("*.py"):
        if GATE_DIR in path.parents:
            continue
        yield path


def _gate_v2_imports(tree: ast.AST):
    """产出 (node, 完整导入名)。``from X import y`` 记录为 ``X.y``。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and "gate_v2" in node.module:
            for alias in node.names or [None]:
                full = f"{node.module}.{alias.name}" if alias is not None else node.module
                yield node, full
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if "gate_v2" in alias.name:
                    yield node, alias.name


def test_only_allowlisted_modules_reference_gate_v2():
    offenders = []
    for path in _iter_src_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "gate_v2" not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        rel = str(path.relative_to(REPO)).replace(os.sep, "/")
        for _node, module in _gate_v2_imports(tree):
            if rel not in SHADOW_CALLSITES:
                offenders.append(f"{rel} -> {module}")
            elif module != SHADOW_MODULE:
                offenders.append(f"{rel} -> {module}（只允许影子桥，不允许直连判据）")
    assert not offenders, f"生产链路越界引用 gate_v2: {offenders}"


def test_shadow_import_is_lazy_not_module_level():
    """影子桥必须惰性导入：模块导入期不得拉起 gate_v2（避免导入副作用与启动耦合）。"""
    for rel in SHADOW_CALLSITES:
        path = REPO / rel
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:  # 只看模块顶层，函数体内导入属惰性导入
            if not isinstance(node, ast.Import | ast.ImportFrom):
                continue
            for _imp, module in _gate_v2_imports(node):
                raise AssertionError(f"{rel} 在模块顶层导入了 {module}，应改为函数内惰性导入")



def test_gate_v2_switch_is_off_by_default():
    # 清理环境变量后再判断，避免开发机上的临时设置影响断言
    old = {k: os.environ.pop(k, None) for k in ("PL5_GATE_V2", "PL5_GATE_V2_ENABLED")}
    try:
        from src.core.evaluation.gate_v2 import enabled

        assert enabled() is False
    finally:
        for k, v in old.items():
            if v is not None:
                os.environ[k] = v


def test_gate_v2_has_no_write_side_effects_on_import(tmp_path):
    """导入本包不应创建任何文件（台账路径必须由调用方显式给出）。"""
    import importlib
    import sys

    mods = [m for m in sys.modules if m.startswith("src.core.evaluation.gate_v2")]
    for m in mods:
        del sys.modules[m]
    before = {p for p in REPO.rglob("*") if p.is_file()}
    importlib.import_module("src.core.evaluation.gate_v2")
    after = {p for p in REPO.rglob("*") if p.is_file()}
    assert after == before
