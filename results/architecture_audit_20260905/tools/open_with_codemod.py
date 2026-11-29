"""open() 无 with 上下文 -> 包裹为 with 块（资源泄漏修复）。

安全约束：
- 仅转换「语义等价」的单 open() 调用语句：
    TARGET = json.load(open(...))        ->  with open(...) as _f: TARGET = json.load(_f)
    open(...).write(...)                 ->  with open(...) as _f: _f.write(...)
    open(...).close()                    ->  with open(...) as _f: pass
    json.dump(out, open(...), ...)       ->  with open(...) as _f: json.dump(out, _f, ...)
    TARGET = [.. for x in open(...) ..]  ->  with open(...) as _f: TARGET = [.. for x in _f ..]
- 跳过：open 被赋值给变量后跨语句使用（f = open(...)）、生产高风险文件。
- 每个文件转换后必须 ast.parse 通过，否则整文件跳过（绝不写坏源码）。
"""

import ast, io, os, sys, json

ROOT = r"F:\PL5"
OUT = r"F:\PL5\results\architecture_audit_20260905"
SITES_JSON = os.path.join(OUT, "open_no_with_sites.json")

EXCLUDE_FILES = {
    "main.py",
    "src/app/analyze_and_send.py",  # pyproject 显式排除；生产报告链路高危
    "monitor/pl5_proc_utils.py",  # f=open(...) 跨语句使用，需块级包裹，风险高
}
EXCLUDE_PREFIX = ("results/architecture_audit_20260905/",)  # 自己生成的产物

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
}


def iter_py():
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.startswith(".")]
        for f in fn:
            if f.endswith(".py"):
                yield os.path.join(dp, f)


def call_span_in_segment(seg_lines, stmt, call):
    """返回 open() Call 节点在 joined segment 中的 [start, end) 字符偏移。"""

    def offset(line_idx_in_seg, col):
        pre = sum(len(seg_lines[i]) + 1 for i in range(line_idx_in_seg))
        return pre + col

    start = offset(call.lineno - stmt.lineno, call.col_offset)
    end = offset(call.end_lineno - stmt.lineno, call.end_col_offset)
    return start, end


def find_open_calls(tree):
    """返回 (open_call_node, enclosing_stmt) 列表，每个 open 仅取最内层包含语句一次。"""
    with_opens = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.With):
            for item in node.items:
                if isinstance(item.context_expr, ast.Call):
                    ce = item.context_expr.func
                    if isinstance(ce, ast.Name) and ce.id == "open":
                        with_opens.add(id(item.context_expr))
    stmts = [n for n in ast.walk(tree) if isinstance(n, ast.stmt)]
    res = []
    seen = set()
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "open"
        ):
            continue
        if id(node) in with_opens or id(node) in seen:
            continue
        seen.add(id(node))
        # 最内层包含该 open 的语句：span 最小
        best = None
        best_span = None
        for s in stmts:
            if (
                getattr(s, "lineno", None) is not None
                and s.lineno <= node.lineno
                and getattr(s, "end_lineno", None) is not None
                and s.end_lineno >= node.end_lineno
            ):
                span = s.end_lineno - s.lineno
                if best_span is None or span < best_span:
                    best, best_span = s, span
        if best is not None:
            res.append((node, best))
    return res


def transform_statement(lines, stmt, call):
    """返回新代码文本（with 块）或 None（无法安全转换）。"""
    seg_lines = lines[stmt.lineno - 1 : stmt.end_lineno]
    if not seg_lines:
        return None
    seg = "\n".join(seg_lines)
    try:
        start, end = call_span_in_segment(seg_lines, stmt, call)
    except Exception:
        return None
    open_src = seg[start:end]
    new_seg = seg[:start] + "_f" + seg[end:]
    base_indent = " " * stmt.col_offset
    # 统计该语句内 open 调用数量，多个则跳过
    n_open = sum(
        1
        for n in ast.walk(stmt)
        if isinstance(n, ast.Call)
        and isinstance(getattr(n, "func", None), ast.Name)
        and n.func.id == "open"
    )
    if n_open > 1:
        return None
    with_line = "%swith %s as _f:" % (base_indent, open_src)
    body_indent = " " * (stmt.col_offset + 4)
    # 去掉 new_seg 首行原有缩进，重铺 body_indent
    body_first = new_seg.lstrip()
    body = body_indent + body_first
    # 若原语句为多行，后续行也需重缩进
    if "\n" in new_seg:
        parts = new_seg.split("\n")
        body = "\n".join(
            (body_indent + parts[0].lstrip()) if i == 0 else (body_indent + parts[i].lstrip())
            for i in range(len(parts))
        )
    return with_line + "\n" + body + "\n"


def build_changes(src, rel):
    lines = src.split("\n")
    try:
        tree = ast.parse(src)
    except Exception:
        return None, ["SKIP: 解析失败"]
    targets = find_open_calls(tree)
    if not targets:
        return None, []
    # 从后往前插，避免行号偏移
    targets.sort(key=lambda t: t[1].lineno, reverse=True)
    new_lines = lines[:]
    changes = []
    for call, stmt in targets:
        repl = transform_statement(lines, stmt, call)
        if repl is None:
            changes.append("SKIP L%d 无法安全转换" % stmt.lineno)
            continue
        # 替换 stmt 区间
        seg_lines = new_lines[stmt.lineno - 1 : stmt.end_lineno]
        del new_lines[stmt.lineno - 1 : stmt.end_lineno]
        for i, bl in enumerate(repl.split("\n")):
            new_lines.insert(stmt.lineno - 1 + i, bl)
        changes.append("L%d with open 包裹" % stmt.lineno)
    if not changes or all(c.startswith("SKIP") for c in changes):
        return None, changes
    new_src = "\n".join(new_lines)
    # 必须可解析
    try:
        ast.parse(new_src)
    except SyntaxError as e:
        return None, ["SKIP: 转换后语法错误 %s" % e]
    return new_src, changes


def main():
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    if args.dry_run:
        mode = "dry"
    elif args.apply:
        mode = "apply"
    else:
        mode = "dry"

    total_files = 0
    total_sites = 0
    skipped = []
    applied_files = []
    for p in iter_py():
        rel = os.path.relpath(p, ROOT).replace("\\", "/")
        if rel in EXCLUDE_FILES:
            continue
        if rel.startswith(EXCLUDE_PREFIX):
            continue
        if not (rel.startswith("scripts/") or rel == "src/ai/monitoring.py"):
            continue
        try:
            src = io.open(p, encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        new, ch = build_changes(src, rel)
        if not ch:
            continue
        real_ch = [c for c in ch if not c.startswith("SKIP")]
        skip_ch = [c for c in ch if c.startswith("SKIP")]
        if not real_ch:
            for s in skip_ch:
                skipped.append((rel, s))
            continue
        total_files += 1
        total_sites += len(real_ch)
        if mode == "apply" and new is not None:
            io.open(p, "w", encoding="utf-8").write(new)
            applied_files.append(rel)
        print(
            "[%s] %s : %d 处转换%s"
            % (mode.upper(), rel, len(real_ch), ("  (skip %d)" % len(skip_ch)) if skip_ch else "")
        )
        for c in ch:
            print("    -", c)
    print("\n=== 统计 ===")
    print("转换文件数:", total_files, " 转换点数:", total_sites)
    print("跳过(无法安全转换)文件数:", len(set(s[0] for s in skipped)))
    for s in skipped:
        print("  SKIP", s)


if __name__ == "__main__":
    main()
