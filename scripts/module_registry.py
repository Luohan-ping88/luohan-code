"""PL5 模块登记表生成器（只读静态分析，绝不修改任何源码）。

用途
----
重建 ``deliverables/engineering-assurance/module-registry-2026-10-25.csv``：
对 ``src/`` 下每个 ``.py`` 统计「谁 import 它」，输出 活模块 / 孤立 / 包入口 分类与
处置建议，供客户逐条拍板（**本脚本只盘点，不移动/删除任何文件**）。

为什么需要重做（审计 A4）
------------------------
首版登记表由一次性脚本生成且**没有落盘**（全仓搜不到生成器）⇒ 表格不可复现。
更关键的是首版导入图**未解析相对导入**（``from .x import y``，``node.level >= 1``）：
``ast.ImportFrom.module`` 对相对导入只给出 ``"x"``，而模块表键名是 ``"src.core.pkg.x"``，
两者匹配不上 ⇒ 这类引用被**整片漏计**，孤儿数从真实 41 被高估到 140（见
``system-audit-2026-10-25.md`` 文末「勘误（09:20）」）。本脚本显式解析三层引用：

1. 相对导入 ``from . import x`` / ``from .x import y`` / ``from ..x import y``
   —— 用当前文件所在包路径回溯 ``level - 1`` 层拼出绝对模块名；
   ``node.module is None``（``from . import x``）时目标名来自 ``node.names``；
2. 绝对导入 ``import a.b.c`` / ``from a.b import c``；
3. 带 ``src.`` 前缀的绝对导入 ``from src.x import y``。

分类口径（与勘误后的处置计划对齐）
----------------------------------
* ``包入口`` = ``__init__.py``（``src/__init__.py`` 本身不计入，与首版一致）；
* ``活模块`` = ``prod_importers > 0``；
* ``孤立``   = 其余（**含「仅测试引用」与「疑似动态引用」**，二者不再单列一类，
  分别由 ``test_importers`` / ``maybe_dynamic`` 两列标注 —— 口径同勘误表
  「仅测试引用（并入孤立/活，按测试引用单独标注）」）。
  如需首版的 5 分类视图，加 ``--legacy-classes``。

importer 作用域（影响计数的关键约定）
------------------------------------
* 扫描范围：仓库内所有 ``.py``，排除 ``EXCLUDE_DIRS``（venv / _archive / backups /
  node_modules / tmp / frontend / **results** 等）；
* ``results/`` 必须排除 —— 里面有 ``results/architecture_audit_*/export/src/...``
  这类**源码快照副本**，把它们当 importer 会让 2 个真孤儿（``health_monitor``、
  ``sklearn_compat``）误判为活模块；
* ``tests/`` 下的文件记为 ``test_importers``，其余（``src/`` ``scripts/`` ``monitor/``
  ``analysis/`` 及根目录启动脚本）记为 ``prod_importers``。

用法
----
    python scripts/module_registry.py                       # 写默认 CSV
    python scripts/module_registry.py --out X.csv --json-summary Y.json
    python scripts/module_registry.py --positive-control     # 只跑阳性对照
    python scripts/module_registry.py --legacy-classes       # 5 分类视图

退出码：0 = 正常；2 = 阳性对照失败（相对导入仍未计入 ⇒ 结果不可信）。
"""

from __future__ import annotations

import argparse
import ast
import collections
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
ASSURANCE_DIR = PROJECT_ROOT / "deliverables" / "engineering-assurance"
DEFAULT_OUT = ASSURANCE_DIR / "module-registry-2026-10-25.csv"

#: 仅在**仓库顶层**命中时跳过的目录。
#: `results` 是关键项：内含 architecture_audit 的源码快照，见模块 docstring。
#: 刻意只匹配顶层 —— `src/core/backup/` 是真实源码包，不能因名字含 backup 就漏登记。
EXCLUDE_TOPLEVEL = frozenset({
    ".git", ".venv", "venv", "venv_tf", "_archive", "backups", "backup",
    "node_modules", "tmp", "results", "frontend", "dist", "build",
    ".pytest_cache", ".ruff_cache", ".dumate", ".tmp", ".trae",
    ".codebuddy", ".workbuddy", ".github",
})

#: 任意层级命中都跳过的目录（缓存/虚拟环境，绝不可能含生产源码）。
EXCLUDE_ANYWHERE = frozenset({
    "__pycache__", ".git", ".pytest_cache", ".ruff_cache",
    "venv", "venv_tf", "node_modules", ".mypy_cache", ".benchmarks",
})

#: 输出列名与顺序（与首版 CSV 完全一致，供下游 Excel 直接复用）。
COLUMNS: Tuple[str, ...] = (
    "module", "path", "loc", "prod_importers", "test_importers",
    "maybe_dynamic", "class", "suggested_action", "mtime",
)

CLASS_PACKAGE = "包入口"
CLASS_LIVE = "活模块"
CLASS_TEST_ONLY = "仅测试引用"
CLASS_DYNAMIC = "疑似动态引用"
CLASS_ORPHAN = "孤立"

ACTION_DELETE = "候选删除（死子系统）"
ACTION_MANUAL = "需人工确认"

#: 阳性对照（审计勘误明确点名的两个相对导入者，见 `--positive-control`）。
POSITIVE_CONTROLS: Tuple[str, ...] = (
    "src/agents/orchestrator.py",
    "src/core/training/__init__.py",
)


# ---------------------------------------------------------------------------
# 文件枚举与模块命名
# ---------------------------------------------------------------------------

def iter_py_files(root: Path = PROJECT_ROOT) -> List[Path]:
    """递归列出参与扫描的 .py 文件（sorted，保证输出幂等）。

    排除规则见 ``EXCLUDE_TOPLEVEL``（仅顶层）与 ``EXCLUDE_ANYWHERE``（任意层级）。
    """
    files: List[Path] = []
    for path in root.rglob("*.py"):
        rel_parts = path.relative_to(root).parts
        if rel_parts and rel_parts[0] in EXCLUDE_TOPLEVEL:
            continue
        if any(part in EXCLUDE_ANYWHERE for part in rel_parts[:-1]):
            continue
        files.append(path)
    return sorted(files)


def module_name_of(path: Path, root: Path = PROJECT_ROOT) -> str:
    """把文件路径转成点分模块名（``__init__.py`` 取包名）。

    Args:
        path: .py 文件绝对路径。
        root: 仓库根（模块名的起点）。

    Returns:
        例如 ``src/core/utils/logger.py`` → ``"src.core.utils.logger"``；
        ``src/core/utils/__init__.py`` → ``"src.core.utils"``。
    """
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def package_of(path: Path, root: Path = PROJECT_ROOT) -> str:
    """返回文件所在包的点分名（用于解析相对导入）。

    Args:
        path: .py 文件绝对路径。
        root: 仓库根。

    Returns:
        ``src/core/adaptive/engine.py`` → ``"src.core.adaptive"``；
        ``src/core/adaptive/__init__.py`` → ``"src.core.adaptive"``（自身即包）。
    """
    return ".".join(path.relative_to(root).parts[:-1])


def is_test_file(path: Path, root: Path = PROJECT_ROOT) -> bool:
    """判断是否为测试代码（计 test_importers 而非 prod_importers）。"""
    rel_parts = path.relative_to(root).parts
    return "tests" in rel_parts[:-1] or path.name.startswith("test_")


# ---------------------------------------------------------------------------
# AST 解析：把 import 语句解析成绝对模块名
# ---------------------------------------------------------------------------

def _iter_string_constants(tree: ast.AST) -> Iterable[str]:
    """产出该语法树里所有字符串常量（用于疑似动态引用探测）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


#: 点分标识符（``src.core.foo`` / ``foo``）切词正则
_DOTTED_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")


def _dotted_tokens(strings: Iterable[str]) -> Set[str]:
    """从字符串常量里切出「看起来像模块名」的点分 token。

    只做文本切词，不做语义判断 —— 命中即标 ``maybe_dynamic='Y'``，
    含义是「该模块名曾以字符串形式出现」，**不等于**确有动态导入。
    """
    tokens: Set[str] = set()
    for text in strings:
        for match in _DOTTED_TOKEN_RE.finditer(text):
            token = match.group(0).strip(".")
            if "." in token:  # 模块登记名一定带点（src.xxx.yyy）
                tokens.add(token)
    return tokens


def _dynamic_import_literals(tree: ast.AST) -> Set[str]:
    """收集 ``import_module("x")`` / ``__import__("x")`` 的字面量实参。"""
    literals: Set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute):
            fname = func.attr
        elif isinstance(func, ast.Name):
            fname = func.id
        else:
            continue
        if fname not in ("import_module", "__import__"):
            continue
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                literals.add(arg.value)
    return literals


def resolve_import_targets(path: Path, root: Path = PROJECT_ROOT
                           ) -> Tuple[Set[str], Set[str], Set[str], bool]:
    """解析单个文件的 import，返回 (绝对模块名集合, 动态导入字面量, 全部字符串常量, 是否解析成功)。

    相对导入规则（本函数是 A4 勘误的修复核心）：
    ``from .[module] import name`` 的绝对目标 = 当前包路径去掉 ``level - 1`` 层后
    再拼上 ``module``（可能为 None）。

    Args:
        path: 待解析的 .py 文件。
        root: 仓库根。

    Returns:
        (targets, dynamic_literals, string_constants, parsed_ok)
        - targets：解析出的绝对模块名（含 ``a`` / ``a.b`` 这类父级前缀，
          因为 ``import a.b.c`` 同时会执行 ``a`` 与 ``a.b`` 的 ``__init__``）；
        - dynamic_literals：``import_module`` / ``__import__`` 的字符串实参；
        - string_constants：文件内全部字符串常量（供 maybe_dynamic 判据）；
        - parsed_ok：False 表示该文件解析失败（语法错误/读盘失败）。
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
    except (SyntaxError, OSError, ValueError):
        return set(), set(), set(), False

    pkg_name = package_of(path, root)
    pkg_parts: List[str] = pkg_name.split(".") if pkg_name else []
    targets: Set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                segments = alias.name.split(".")
                for i in range(1, len(segments) + 1):
                    targets.add(".".join(segments[:i]))
        elif isinstance(node, ast.ImportFrom):
            target = ""
            if node.level and node.level >= 1:
                # 相对导入：回溯 level-1 层
                cut = len(pkg_parts) - (node.level - 1)
                if cut < 0:
                    continue  # 越过仓库根的非法相对导入
                base = ".".join(pkg_parts[:cut])
                target = base + ("." + node.module if node.module else "")
            else:
                # 绝对导入（含 src.x 前缀写法）
                target = node.module or ""
            if not target:
                continue
            targets.add(target)
            for alias in node.names:
                if alias.name == "*":
                    continue
                targets.add(target + "." + alias.name)

    return targets, _dynamic_import_literals(tree), set(_iter_string_constants(tree)), True


# ---------------------------------------------------------------------------
# 导入图与分类
# ---------------------------------------------------------------------------

def build_registry(root: Path = PROJECT_ROOT) -> Dict[str, object]:
    """构建模块登记表数据（纯内存，不写文件）。

    Args:
        root: 仓库根。

    Returns:
        dict，含 ``rows``（每模块一条 dict）、``counts``（分类计数）、
        ``parse_errors``（解析失败文件数）、``scanned_files``（扫描文件数）。
    """
    modules: Dict[str, Path] = {}
    for path in iter_py_files(root):
        if path.relative_to(root).parts[0] != "src":
            continue
        name = module_name_of(path, root)
        if not name:
            continue
        modules[name] = path
    # 与首版一致：src/__init__.py 本身不作为一行登记（它是根命名空间）
    modules.pop("src", None)

    prod_importers: Dict[str, Set[str]] = collections.defaultdict(set)
    test_importers: Dict[str, Set[str]] = collections.defaultdict(set)
    dynamic_literals_by_file: Dict[Path, Set[str]] = {}

    scanned = 0
    parse_errors = 0
    dynamic_across_files: Dict[str, List[Path]] = collections.defaultdict(list)
    for path in iter_py_files(root):
        scanned += 1
        targets, dyn_literals, strings, parsed_ok = resolve_import_targets(path, root)
        if not parsed_ok:
            parse_errors += 1
            continue
        dynamic_literals_by_file[path] = dyn_literals
        is_test = is_test_file(path, root)
        for target in targets:
            owner = modules.get(target)
            if owner is None or owner == path:
                continue
            bucket = test_importers if is_test else prod_importers
            bucket[target].add(str(path.relative_to(root)))
        # 疑似动态引用：字符串里出现过该模块的点分名即记一笔（宽口径，只作标注）
        for token in _dotted_tokens(strings):
            segments = token.split(".")
            for i in range(len(segments), 0, -1):
                candidate = ".".join(segments[:i])
                owner = modules.get(candidate)
                if owner is None:
                    break  # 更短的父级必然也不在表里
                if owner != path:
                    dynamic_across_files[candidate].append(path)

    maybe_dynamic = {name: bool(v) for name, v in dynamic_across_files.items()}

    # 动态导入字面量命中（窄口径，供 --legacy-classes 的「疑似动态引用」）
    dynamic_hits: Set[str] = set()
    for path, literals in dynamic_literals_by_file.items():
        if is_test_file(path, root):
            continue
        for literal in literals:
            segments = literal.split(".")
            for i in range(1, len(segments) + 1):
                candidate = ".".join(segments[:i])
                owner = modules.get(candidate)
                if owner is not None and owner != path:
                    dynamic_hits.add(candidate)

    live_names: Set[str] = {name for name, path in modules.items()
                            if path.stem != "__init__" and prod_importers.get(name)}

    rows: List[Dict[str, object]] = []
    for name in sorted(modules):
        path = modules[name]
        n_prod = len(prod_importers.get(name, ()))
        n_test = len(test_importers.get(name, ()))
        is_dyn = bool(maybe_dynamic.get(name))
        if path.stem == "__init__":
            klass = CLASS_PACKAGE
        elif n_prod > 0:
            klass = CLASS_LIVE
        elif n_test > 0:
            klass = CLASS_TEST_ONLY
        elif is_dyn:
            klass = CLASS_DYNAMIC
        else:
            klass = CLASS_ORPHAN

        if klass in (CLASS_LIVE, CLASS_PACKAGE):
            action = ""
        else:
            # 处置建议是**再生启发式**（首版的判定规则已随脚本一同丢失，无法复原）：
            #   候选删除（死子系统）= 零引用（prod/test/动态三列全 0）
            #                        或 本模块所在包的子树里已无任何活模块；
            #   其余（只被 tests 或字符串提及）= 需人工确认。
            # 无论哪种都只是**建议**，最终以 disposal-plan 逐批人工拍板为准。
            parent = name.rsplit(".", 1)[0]
            dead_subtree = not any(other.startswith(parent + ".") for other in live_names)
            zero_ref = (n_prod == 0 and n_test == 0 and not is_dyn)
            action = ACTION_DELETE if (dead_subtree or zero_ref) else ACTION_MANUAL

        try:
            loc = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            loc = 0
        rows.append({
            "module": name,
            "path": str(path.relative_to(root)),
            "loc": loc,
            "prod_importers": n_prod,
            "test_importers": n_test,
            "maybe_dynamic": "Y" if is_dyn else "",
            "_legacy_class": klass,
            "_dynamic_hit": name in dynamic_hits,
            "suggested_action": action,
            "mtime": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d"),
        })

    return {
        "rows": rows,
        "counts": _count_classes(rows, legacy=False),
        "counts_legacy": _count_classes(rows, legacy=True),
        "parse_errors": parse_errors,
        "scanned_files": scanned,
        "n_modules": len(modules),
        "_prod_importers": prod_importers,
        "_test_importers": test_importers,
    }


def _effective_class(row: Dict[str, object], legacy: bool) -> str:
    """按选定口径给出 class 值（errata 三分类 / legacy 五分类）。"""
    if not legacy:
        klass = str(row["_legacy_class"])
        if klass in (CLASS_TEST_ONLY, CLASS_DYNAMIC):
            return CLASS_ORPHAN
        return klass
    return str(row["_legacy_class"])


def _count_classes(rows: Sequence[Dict[str, object]], legacy: bool) -> Dict[str, int]:
    """统计各分类数量。"""
    counter: collections.Counter = collections.Counter()
    for row in rows:
        counter[_effective_class(row, legacy)] += 1
    ordered = collections.OrderedDict()
    for key in (CLASS_LIVE, CLASS_ORPHAN, CLASS_PACKAGE, CLASS_TEST_ONLY, CLASS_DYNAMIC):
        if counter.get(key):
            ordered[key] = counter[key]
    return dict(ordered)


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------

def write_csv(rows: Sequence[Dict[str, object]], out_path: Path, legacy: bool = False) -> None:
    """把登记表写成 CSV（utf-8-sig，保留首版列序，兼容 Excel 直接打开）。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "module": row["module"],
                "path": row["path"],
                "loc": row["loc"],
                "prod_importers": row["prod_importers"],
                "test_importers": row["test_importers"],
                "maybe_dynamic": row["maybe_dynamic"],
                "class": _effective_class(row, legacy),
                "suggested_action": row["suggested_action"],
                "mtime": row["mtime"],
            })


def positive_control(registry: Dict[str, object]) -> Tuple[bool, List[str]]:
    """阳性对照：证明「相对导入没再漏」。

    审计勘误点名的两个相对导入者（``src/agents/orchestrator.py``、
    ``src/core/training/__init__.py``）所依赖的子模块，必须被计成
    ``prod_importers > 0``（即活模块）。若仍为 0 ⇒ 相对导入依旧漏计。

    Args:
        registry: ``build_registry()`` 的返回。

    Returns:
        (是否全部通过, 逐条报告行)
    """
    lines: List[str] = []
    ok = True
    for rel_path in POSITIVE_CONTROLS:
        path = PROJECT_ROOT / rel_path
        if not path.exists():
            ok = False
            lines.append("❌ 对照文件不存在: %s" % rel_path)
            continue
        lines.append("对照 %s：" % rel_path)
        tree_targets: List[str] = []
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
        except (SyntaxError, OSError) as exc:
            ok = False
            lines.append("  ❌ 解析失败: %r" % (exc,))
            continue
        pkg_parts = package_of(path).split(".") if package_of(path) else []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level and node.level >= 1:
                cut = len(pkg_parts) - (node.level - 1)
                base = ".".join(pkg_parts[:cut])
                target = base + ("." + node.module if node.module else "")
                for alias in node.names:
                    if alias.name != "*":
                        tree_targets.append(target + "." + alias.name)
                tree_targets.append(target)
        checked = 0
        for target in sorted(set(tree_targets)):
            row = next((r for r in registry["rows"] if r["module"] == target), None)  # type: ignore[union-attr]
            if row is None:
                continue  # 相对导入里的名字不是模块（是类/函数），跳过
            checked += 1
            n_prod = int(row["prod_importers"])
            mark = "✅" if n_prod > 0 else "❌"
            if n_prod <= 0:
                ok = False
            lines.append("  %s %s  prod_importers=%d  class=%s"
                         % (mark, target, n_prod, _effective_class(row, False)))
        if checked == 0:
            ok = False
            lines.append("  ❌ 未解析出任何相对导入目标（解析器失效）")
    return ok, lines


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI 入口：构建导入图 → 写 CSV / JSON 摘要 → 打印分类计数。"""
    parser = argparse.ArgumentParser(
        description="PL5 模块登记表生成器（只读 ast 静态分析，不改源码）")
    parser.add_argument("--out", default=str(DEFAULT_OUT),
                        help="输出 CSV 路径（默认 deliverables/engineering-assurance/"
                             "module-registry-2026-10-25.csv）")
    parser.add_argument("--json-summary", default=None,
                        help="可选：把分类计数与元信息写成 JSON")
    parser.add_argument("--legacy-classes", action="store_true",
                        help="用首版 5 分类口径（仅测试引用/疑似动态引用单列）写 class 列")
    parser.add_argument("--positive-control", action="store_true",
                        help="只跑阳性对照（验证相对导入已计入），不写任何文件")
    args = parser.parse_args(argv)

    registry = build_registry(PROJECT_ROOT)
    rows: List[Dict[str, object]] = registry["rows"]  # type: ignore[assignment]

    if args.positive_control:
        ok, lines = positive_control(registry)
        print("=== 阳性对照（相对导入是否已计入 prod_importers）===")
        for line in lines:
            print(line)
        print("结论: %s" % ("PASS 相对导入未漏计" if ok else "FAIL 相对导入仍漏计"))
        return 0 if ok else 2

    out_path = Path(args.out)
    write_csv(rows, out_path, legacy=args.legacy_classes)

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "repo_root": str(PROJECT_ROOT),
        "out_csv": str(out_path),
        "scanned_files": registry["scanned_files"],
        "n_modules": registry["n_modules"],
        "parse_errors": registry["parse_errors"],
        "class_scheme": "legacy5" if args.legacy_classes else "errata3",
        "counts": _count_classes(rows, legacy=args.legacy_classes),
        "counts_legacy": registry["counts_legacy"],
    }
    if args.json_summary:
        summary_path = Path(args.json_summary)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("扫描 .py 文件: %d（解析失败 %d）" % (registry["scanned_files"], registry["parse_errors"]))
    print("登记模块数: %d" % registry["n_modules"])
    print("分类计数(%s): %s" % (payload["class_scheme"], payload["counts"]))
    print("分类计数(legacy5): %s" % registry["counts_legacy"])
    print("CSV 已写入: %s" % out_path)

    ok, lines = positive_control(registry)
    for line in lines:
        print(line)
    print("阳性对照: %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
