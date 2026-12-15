"""架构边界护栏：把「不该发生的跨层依赖」变成 CI 可拦截的断言。

WHY（2026-12-15 架构审计）：
    本仓库历史上多次出现「层次被悄悄穿透」的事故，且都只在特定平台/特定路径才暴露：
      1. ``monitor/pl5_proc_utils.py`` 在**模块级** ``import msvcrt``，而它被
         ``src/core/data/collector.py`` 模块级导入 ⇒ 在 Linux/CI 容器上整条数据层
         import 失败，主链路根本无法启动（云端副本实测复现）。现已改为平台分支。
      2. ``src/ai/`` 是已归档的寄生框架层，禁止被生产代码导入；靠人工 review 无法长期保证。
      3. ``_archive/``（历史快照）同样不得进入生产导入图。
    这些规则此前只写在文档里，故新增本测试把规则前移到门禁。

本测试纯静态（AST），不执行业务代码，秒级完成。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# 生产代码根（与团队知识库「仓库指引」的边界一致）
PRODUCTION_ROOTS: tuple[Path, ...] = (
    REPO_ROOT / "src" / "app",
    REPO_ROOT / "src" / "core",
    REPO_ROOT / "src" / "tools",
    REPO_ROOT / "monitor",
)
PRODUCTION_FILES: tuple[Path, ...] = (
    REPO_ROOT / "main.py",
    REPO_ROOT / "pl5_daily.py",
)

# 禁止从生产代码导入的归档层
FORBIDDEN_IMPORT_PREFIXES: tuple[str, ...] = ("src.ai", "_archive", "src._archive")

# 仅 Windows 存在的模块：允许在 try/except ImportError 内导入，不允许裸模块级导入
WINDOWS_ONLY_MODULES: tuple[str, ...] = (
    "msvcrt",
    "winreg",
    "winsound",
    "_winapi",
    "win32api",
    "win32con",
    "win32process",
    "pywintypes",
)


def _python_files() -> list[Path]:
    files: list[Path] = []
    for root in PRODUCTION_ROOTS:
        files.extend(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)
    files.extend(p for p in PRODUCTION_FILES if p.exists())
    return sorted(files)


def _imported_names(tree: ast.AST) -> set[str]:
    """收集一个 AST 节点下的全部导入目标模块名（含 from x import y 的 x）。"""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.add(node.module)
    return names


def _guarded_import_nodes(tree: ast.Module) -> set[int]:
    """返回「位于 try/except ImportError 保护内」的导入节点 id 集合。"""
    guarded: set[int] = set()

    def _handler_catches_importerror(handler: ast.ExceptHandler) -> bool:
        if handler.type is None:  # 裸 except
            return True
        targets = (
            handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
        )
        return any(
            isinstance(t, ast.Name) and t.id in ("ImportError", "ModuleNotFoundError", "Exception")
            for t in targets
        )

    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and any(_handler_catches_importerror(h) for h in node.handlers):
            for child in node.body:
                for sub in ast.walk(child):
                    guarded.add(id(sub))
    return guarded


@pytest.mark.parametrize("path", _python_files(), ids=lambda p: p.relative_to(REPO_ROOT).as_posix())
def test_production_code_does_not_import_archived_layers(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(FORBIDDEN_IMPORT_PREFIXES), (
                    f"{path.relative_to(REPO_ROOT)} 导入了归档层: {alias.name}"
                )
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(FORBIDDEN_IMPORT_PREFIXES), (
                f"{path.relative_to(REPO_ROOT)} 导入了归档层: {node.module}"
            )


@pytest.mark.parametrize("path", _python_files(), ids=lambda p: p.relative_to(REPO_ROOT).as_posix())
def test_windows_only_modules_are_import_guarded(path: Path):
    """Windows 专属模块必须放在 try/except ImportError 内，否则非 Windows 平台直接崩溃。"""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    guarded = _guarded_import_nodes(tree)

    offenders: list[str] = []
    for node in ast.walk(tree):
        if id(node) not in guarded:
            if isinstance(node, ast.Import):
                offenders.extend(a.name for a in node.names if a.name in WINDOWS_ONLY_MODULES)
            elif isinstance(node, ast.ImportFrom) and (node.module or "") in WINDOWS_ONLY_MODULES:
                offenders.append(node.module or "")

    assert not offenders, (
        f"{path.relative_to(REPO_ROOT)} 在无保护处导入了 Windows 专属模块 {offenders}；"
        "请包在 try/except ImportError 内并提供跨平台分支"
    )


def test_task_registry_is_pure_declaration_layer():
    """注册表是纯声明层：只允许标准库导入，不得反向依赖 src.*（避免循环依赖）。"""
    path = REPO_ROOT / "src" / "app" / "scheduler" / "task_registry.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("src."), alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("src."), node.module


def test_scheduler_modules_do_not_redeclare_main_chain_literal():
    """主链顺序只能来自注册表：调度器里不应再次出现整段主链字面量。"""
    path = REPO_ROOT / "src" / "app" / "auto_scheduler_v8.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.List):
            values = [
                elt.value
                for elt in node.value.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            ]
            if "reconcile_archive" in values and "pre_sale_prediction" in values:
                pytest.fail(
                    "auto_scheduler_v8.py 又重新内联了主链顺序字面量；"
                    "请改为修改 src/app/scheduler/task_registry.py"
                )
