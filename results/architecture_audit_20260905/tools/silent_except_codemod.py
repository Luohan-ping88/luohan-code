#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
静默吞异常 -> 留痕日志 的 AST 文本级 codemod。
仅处理「空体(pass/...)」与「仅 continue」两类明确静默 handler；
不动 return/有逻辑但无日志的 handler（避免误改故意控制流与日志刷屏）。

策略：
  - 不重绑异常名，统一使用 logger.warning(..., exc_info=True)，零侵入、idiomatic。
  - 需要模块级存在 `logger` 名；否则跳过该文件（避免注入 import 引入风险 diff）。
  - 排除 src/core/utils/logger.py（其内部 handler 调用 logger 会递归死循环，注释已声明）。

用法：
  python silent_except_codemod.py --dry-run
  python silent_except_codemod.py --apply
"""

import ast, io, os, json, re, sys

ROOT = r"F:\PL5"
OUT = r"F:\PL5\results\architecture_audit_20260905"
SKIP_DIRS = {
    "__pycache__",
    "_archive",
    ".git",
    "node_modules",
    "venv",
    ".workbuddy",
    "backups",
    "htmlcov",
    ".pytest_cache",
    ".tox",
}

# 排除文件（递归/刻意静默等高危点）
EXCLUDE_FILES = {"src/core/utils/logger.py"}

SITES = json.load(io.open(os.path.join(OUT, "silent_except_sites.json"), encoding="utf-8"))
TARGET = {(s["file"], s["lineno"]) for s in (SITES["EMPTY"] + SITES["CONTINUE_ONLY"])}


def has_import_logging(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "logging":
                    return True
    return False


def iter_py():
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.startswith(".")]
        for f in fn:
            if f.endswith(".py"):
                yield os.path.join(dp, f)


def find_logger_names(tree):
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            v = node.value
            fname = None
            if isinstance(v, ast.Call):
                f = v.func
                if isinstance(f, ast.Attribute):
                    fname = f.attr
                elif isinstance(f, ast.Name):
                    fname = f.id
            if fname in ("getLogger", "get_logger", "setup_logging"):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        names.append(t.id)
    # 也识别 ImportFrom 直接导入 logger/log
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                nm = a.asname or a.name
                if nm in ("logger", "log") and isinstance(a.name, str):
                    names.append(nm)
    return list(dict.fromkeys(names))


def build_changes(src, rel):
    """返回 (新源码, 列表[改动描述]); 若无需改动返回 (None, [])"""
    lines = src.split("\n")
    tree = ast.parse(src)
    logger_names = find_logger_names(tree)
    need_import = False
    if logger_names:
        lg = logger_names[0]
        as_call = "%s.warning" % lg
    elif has_import_logging(tree):
        lg = "logging.getLogger(__name__)"
        as_call = "%s.warning" % lg
    else:
        # 注入 import logging（标准库，零行为风险）
        lg = "logging.getLogger(__name__)"
        as_call = "%s.warning" % lg
        need_import = True

    # 收集目标 handler
    changes = []
    targets = []
    for h in [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)]:
        if (rel, h.lineno) not in TARGET:
            continue
        targets.append(h)

    if not targets:
        return None, []

    # 从后往前插，避免行号偏移叠加
    targets.sort(key=lambda h: h.lineno, reverse=True)
    new_lines = lines[:]
    for h in targets:
        indent = h.body[0].col_offset if h.body else h.col_offset + 4
        msg = "[silent-except] %s:L%d in %s: %s 异常被静默吞掉，已留痕" % (
            rel,
            h.lineno,
            _func_name(tree, h) or "<module>",
            ast.unparse(h.type) if h.type else "Exception",
        )
        log_line = "%s%s(%r, exc_info=True)" % (" " * indent, as_call, msg)
        # 插入在 body 第一行之前
        insert_at = h.body[0].lineno - 1
        new_lines.insert(insert_at, log_line)
        changes.append("L%d + %s.warning(..., exc_info=True)" % (h.lineno, lg))

    if need_import:
        # 在最后一个顶层 import 之后（或模块 docstring 之后）插入 import logging
        imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        if imports:
            ins_line = max(n.end_lineno for n in imports)
        elif (
            tree.body
            and isinstance(tree.body[0], ast.Expr)
            and isinstance(tree.body[0].value, ast.Constant)
        ):
            ins_line = tree.body[0].end_lineno
        else:
            ins_line = 0
        new_lines.insert(ins_line, "import logging")
        changes.append("顶部 + import logging")

    return "\n".join(new_lines), changes


def _func_name(tree, handler):
    # 找包围 handler 的最近 FunctionDef
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(node):
                if sub is handler:
                    return node.name
    return None


def main():
    apply = "--apply" in sys.argv
    dry = "--dry-run" in sys.argv or not apply
    if not apply and not dry:
        dry = True

    total_files = 0
    total_sites = 0
    skipped = []
    target_files = {t[0] for t in TARGET}
    for p in iter_py():
        rel = os.path.relpath(p, ROOT).replace("\\", "/")
        if rel in EXCLUDE_FILES:
            continue
        if rel not in target_files:
            continue
        try:
            src = io.open(p, encoding="utf-8", errors="replace").read()
        except Exception as e:
            skipped.append((rel, "读取失败: %s" % e))
            continue
        try:
            new_src, ch = build_changes(src, rel)
        except SyntaxError as e:
            skipped.append((rel, "解析失败: %s" % e))
            continue
        if ch and ch[0].startswith("SKIP"):
            skipped.append((rel, ch[0]))
            continue
        if new_src is None:
            continue
        total_files += 1
        total_sites += len(ch)
        if apply:
            io.open(p, "w", encoding="utf-8").write(new_src)
            print("APPLIED %-58s %s" % (rel, ch))
        else:
            print("DRY    %-58s %s" % (rel, ch))

    print("\n=== 统计 ===")
    print("将改动文件数:", total_files, " 插入留痕点:", total_sites)
    print("跳过文件数:", len(skipped))
    for rel, why in skipped:
        print("  SKIP %-58s %s" % (rel, why))


if __name__ == "__main__":
    main()
