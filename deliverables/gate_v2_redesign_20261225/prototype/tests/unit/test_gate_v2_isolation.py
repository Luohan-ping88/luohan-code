"""隔离性/默认行为不变：门控 v2 不得被生产链路引用，也不得改变主链。

这是"不推送远端、不改主链默认行为"的机器可检证明：

1. ``src/`` 下除 ``gate_v2`` 自身外，没有任何模块 import 它；
2. 生产门控模块（proper_scoring_gate / regime_policy / ...）的公开裁决口径不变
   （行为对照由既有测试保证；此处锁住"零引用"这一结构事实）；
3. ``gate_v2`` 的开关默认关闭。
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GATE_DIR = REPO / "src" / "core" / "evaluation" / "gate_v2"


def _iter_src_files():
    for path in (REPO / "src").rglob("*.py"):
        if GATE_DIR in path.parents:
            continue
        yield path


def test_no_production_module_imports_gate_v2():
    offenders = []
    for path in _iter_src_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "gate_v2" not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and "gate_v2" in node.module:
                offenders.append(str(path.relative_to(REPO)))
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if "gate_v2" in alias.name:
                        offenders.append(str(path.relative_to(REPO)))
    assert not offenders, f"生产链路引用了 gate_v2: {offenders}"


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
