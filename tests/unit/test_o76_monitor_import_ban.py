"""O-76 回归锁：禁止包外代码导入 monitor 下有副作用的子模块。

背景（10-13 事故 O-76，实测）：
  * ``monitor/pl5_guard.py`` —— 模块级 ``basicConfig`` 挂 FileHandler 并**接管导入方
    root logger**；且导入即打 ``[GUARD-START] pid=…``，与真实 guard 启动记录
    **不可区分**，属污染进程取证的「幻影启动记录」。
  * ``monitor/pl5_keepalive.py`` —— **导入即进入「防止睡眠模式」主循环并挂住进程**
    （10-13 后台 import 实测卡死）。

豁免（逐条登记，注明理由）：
  * ``monitor/pl5_proc_utils.py`` —— 无模块级 basicConfig、无主循环，是唯一被批准
    的「取常量」入口（现有 3 处生产调用：preflight_check / pre_cycle_deep_audit ×2）。
  * monitor 包**内部**相互导入不受限 —— 其副作用本就落在包内，不构成跨进程污染。
  * ``scripts/ensure_cycle_launch.py``（2026-11-14 新增，**唯一一处按文件的受控例外**）：
    它是周期启动第三网，必须复用 ``pl5_guard._maybe_restart`` 的六道护栏；且导入只写
    在 ``main()`` 的 ``action == "launch"`` 分支里（**函数内惰性导入**，模块导入期零副作用，
    该文件也不被任何模块 import）。本测试对该例外附加两条硬约束：文件必须存在、
    **模块级**出现禁用导入仍然判违规（见 ``test_exemptions_are_live_and_function_scoped``）。

本锁断言**导入图**（行为），不断言实现文本，避免实现重构后假失败。
"""
import ast
import os
import sys
import textwrap

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 扫描范围：活跃代码根目录
SCAN_ROOTS = ["src", "scripts", "monitor", "tests"]

# 排除：历史副本 / 归档 / 导出物 / 工具缓存 / 第三方
SKIP_DIRS = {
    "backups", "_archive", "results", ".workbuddy", "venv", "venv_tf",
    "__pycache__", "node_modules", "experiments", ".git",
}

# 有副作用的子模块（短名）→ 禁用
BANNED_SUBMODULES = {"pl5_guard", "pl5_keepalive"}

# 唯一豁免的包外可导入子模块
ALLOWED_SUBMODULES = {"pl5_proc_utils"}

# 按文件的受控例外（相对仓库根；仅对函数内惰性导入生效，模块级导入仍判违规）
EXEMPT_FILES = {
    "scripts/ensure_cycle_launch.py": (
        "第三启动网：必须复用 pl5_guard._maybe_restart 的六道护栏（审计门/配额/内存/双拉锁），"
        "否则只能像旧 PL5_DailyCycle 一样被 Disabled。导入位于 main() 的 launch 分支内，"
        "模块导入期零副作用；本文件是脚本，不被任何模块 import。"
    ),
}


def _iter_py_files():
    for root in SCAN_ROOTS:
        base = os.path.join(REPO_ROOT, root)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                if fn.endswith(".py"):
                    yield os.path.join(dirpath, fn)


def _is_inside_monitor_package(path, root):
    """判定是否位于扫描根下的 monitor/ 包内。

    ``root`` 必须与 ``path`` 同源（同一盘符），否则 relpath 会抛
    ``ValueError: path is on mount 'C:', start on mount 'F:'``。
    """
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    return rel.startswith("monitor/")


def _collect_monitor_imports_from_source(src, path):
    """返回 [(lineno, module_full_name)]，只收绝对导入（跳过相对导入）。"""
    tree = ast.parse(src)
    out = []
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.ImportFrom):
            # node.level > 0 是相对导入（如 `from .monitor import X`），指向的是
            # 当前包内的兄弟模块，**不是**顶层 monitor 包 —— 必须跳过，否则误报。
            if node.level > 0 or not node.module:
                continue
            mods = [node.module]
            # `from monitor import pl5_guard` 的 node.module == "monitor"，
            # 真实目标在 node.names 里，拼回全名再判。
            if node.module == "monitor":
                mods = ["monitor." + a.name for a in node.names]
        elif isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        else:
            continue
        for m in mods:
            if m == "monitor" or m.startswith("monitor."):
                out.append((node.lineno, m))
    return out


def _function_scoped_import_lines(src: str) -> set[int]:
    """返回位于函数体（含嵌套）内的 import 行号集合。

    用于「按文件豁免」的硬约束：只有**惰性**导入才配豁免；模块级/类体导入会在
    导入期执行副作用，仍必须判违规。
    """
    tree = ast.parse(src)
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(node):
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    lines.add(sub.lineno)
    return lines


def _scan_tree(root_dir=None):
    """扫描并返回 (violations, scanned_count, allowed_hits)。"""
    violations = []
    scanned = 0
    allowed = []
    scan_root = REPO_ROOT if root_dir is None else root_dir
    files = list(_iter_py_files()) if root_dir is None else _iter_files_under(root_dir)
    for path in files:
        try:
            src = open(path, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError):
            continue
        try:
            imports = _collect_monitor_imports_from_source(src, path)
        except SyntaxError:
            continue
        scanned += 1
        for lineno, mod in imports:
            tail = mod.split(".", 1)[1] if "." in mod else ""
            short = tail.split(".", 1)[0]
            if _is_inside_monitor_package(path, scan_root):
                allowed.append((path, lineno, mod))  # 包内互导：豁免
            elif short in BANNED_SUBMODULES:
                rel = os.path.relpath(path, scan_root).replace(os.sep, "/")
                if (
                    root_dir is None
                    and rel in EXEMPT_FILES
                    and lineno in _function_scoped_import_lines(src)
                ):
                    allowed.append((path, lineno, mod))  # 受控例外：文件已登记且为惰性导入
                    continue
                violations.append((rel, lineno, mod))
            elif short in ALLOWED_SUBMODULES:
                allowed.append((path, lineno, mod))
    return violations, scanned, allowed


def _iter_files_under(root_dir):
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if fn.endswith(".py"):
                yield os.path.join(dirpath, fn)


# ── 1. 主断言：包外零违规 ────────────────────────────────────────────
def test_no_banned_monitor_import_outside_package():
    violations, scanned, _ = _scan_tree()
    assert not violations, (
        "包外代码导入了有副作用的 monitor 子模块（pl5_guard 会打幻影 [GUARD-START] "
        "并接管 root logger；pl5_keepalive 导入即进防睡眠主循环挂死进程）。"
        "取常量请只走 monitor.pl5_proc_utils。违规明细：\n"
        + "\n".join(f"  {p}:{ln}  {m}" for p, ln, m in violations)
    )
    assert scanned > 0


# ── 2. 防空转：扫描范围必须真的覆盖到文件，且豁免项真实存在 ──────────
def test_scan_is_nonempty_and_exemptions_live():
    _, scanned, allowed = _scan_tree()
    # 扫描规模守卫：活跃代码远多于 100 个文件，过低说明扫描根被误改/路径失效。
    assert scanned >= 100, f"扫描到的 .py 仅 {scanned} 个，扫描根可能失效（防空转）"
    # 豁免项守卫：pl5_proc_utils 是唯一被允许的包外入口，必须真的有生产调用，
    # 否则说明「允许清单」已空转（要么没人用了该收紧，要么扫描逻辑失效）。
    assert any("pl5_proc_utils" in m for _, _, m in allowed), (
        "未扫到任何 monitor.pl5_proc_utils 调用，豁免清单可能已空转 —— "
        "要么收紧豁免，要么修正扫描逻辑"
    )
    for path, _, _ in allowed:
        assert os.path.isfile(path), f"扫描命中了不存在的文件：{path}"


# ── 3. 防退化（有牙齿）：三种写法都必须被抓出 ────────────────────────
@pytest.mark.parametrize(
    "snippet",
    [
        "from monitor.pl5_guard import _DEP_FILES\n",
        "import monitor.pl5_keepalive\n",
        "from monitor import pl5_guard\n",
        "import monitor.pl5_guard as g\n",
    ],
)
def test_detector_has_teeth(tmp_path, snippet):
    """用真实违规样本反证检测器不是空转（4 种导入写法全须命中）。"""
    (tmp_path / "rogue.py").write_text(snippet, encoding="utf-8")
    violations, scanned, _ = _scan_tree(str(tmp_path))
    assert scanned == 1
    assert len(violations) == 1, (
        f"检测器漏抓了违规写法：{snippet!r}（命中 {violations}）"
    )


def test_detector_allows_proc_utils(tmp_path):
    """反证不会误伤：pl5_proc_utils 与包内互导、无关导入均不得判违规。"""
    cases = [
        "from monitor.pl5_proc_utils import find_pipeline_pid\n",
        "from monitor.performance_monitor import PerformanceMonitor\n",  # 非禁用子模块
        "from .monitor import ImmuneSystem\n",  # 相对导入：指向 src.agents.monitor
        "import os\nimport sys\n",
    ]
    for i, c in enumerate(cases):
        (tmp_path / f"ok{i}.py").write_text(c, encoding="utf-8")
    violations, scanned, _ = _scan_tree(str(tmp_path))
    assert scanned == len(cases)
    assert not violations, f"误伤了合规写法：{violations}"


# ── 4. 防腐烂：相对导入不得被当成绝对导入误判（O-76 实测易踩） ────────
def test_relative_import_not_misread_as_top_level_monitor():
    src = textwrap.dedent(
        """
        from .monitor import ImmuneSystem
        from ..monitor import Other
        """
    )
    hits = _collect_monitor_imports_from_source(src, "src/agents/orchestrator.py")
    assert hits == [], f"相对导入被误判为顶层 monitor 包：{hits}"


# ── 5. 防腐烂：常量清单必须与磁盘真实文件对齐 ────────────────────────
def test_banned_modules_exist_on_disk():
    """禁用的子模块必须真的存在，否则本锁是在锁一个不存在的名字（空转）。"""
    for name in BANNED_SUBMODULES:
        p = os.path.join(REPO_ROOT, "monitor", name + ".py")
        assert os.path.isfile(p), f"禁用清单里的 {p} 不存在，豁免/禁用清单需同步更新"
    for name in ALLOWED_SUBMODULES:
        p = os.path.join(REPO_ROOT, "monitor", name + ".py")
        assert os.path.isfile(p), f"允许清单里的 {p} 不存在"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))


def test_exemptions_are_live_and_function_scoped():
    """受控例外必须真实存在且确实是惰性导入（防空挂 / 防被改成模块级）。"""
    assert EXEMPT_FILES, "受控例外表为空时本用例失去意义"
    for rel, reason in EXEMPT_FILES.items():
        assert reason.strip(), f"{rel} 的豁免理由为空"
        path = os.path.join(REPO_ROOT, rel)
        assert os.path.isfile(path), f"豁免登记的文件不存在：{rel}"
        src = open(path, encoding="utf-8").read()
        banned = [
            (ln, mod)
            for ln, mod in _collect_monitor_imports_from_source(src, path)
            if mod.split(".")[-1] in BANNED_SUBMODULES
        ]
        assert banned, f"{rel} 已不再导入被禁子模块 —— 豁免应删除（空挂）"
        scoped = _function_scoped_import_lines(src)
        assert all(ln in scoped for ln, _ in banned), (
            f"{rel} 存在模块级/类体级禁用导入：{banned}；只有函数内惰性导入才可豁免"
        )
