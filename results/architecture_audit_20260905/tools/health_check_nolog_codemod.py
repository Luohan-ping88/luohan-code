"""health_check.py 灰度补日志：8 处「错误进返回值但不进 system.log」的 handler。

仅插入 logger.warning（含 exc_info），不改任何控制流/返回值。
理由：监护者自身失效必须留持久痕（P0 理由），这些仅在检查本身抛异常时触发（低频高信号）。
"""

import ast, io, sys

PATH = r"F:\PL5\src\core\monitoring\health_check.py"
LOG_CALLS = {"debug", "info", "warning", "warn", "error", "critical", "exception", "log"}


def has_log(node):
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute) and f.attr in LOG_CALLS:
                return True
    return False


def has_raise(node):
    return any(isinstance(n, ast.Raise) for n in ast.walk(node))


def enclosing_func_name(tree, target):
    best = None
    best_span = None
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if n.lineno <= target.lineno and n.end_lineno >= target.end_lineno:
                span = n.end_lineno - n.lineno
                if best_span is None or span < best_span:
                    best, best_span = n, span
    return best.name if best else "<module>"


def main():
    apply = "--apply" in sys.argv
    src = io.open(PATH, encoding="utf-8", errors="replace").read()
    lines = src.split("\n")
    tree = ast.parse(src)
    targets = []
    for h in [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)]:
        if has_log(h) or has_raise(h):
            continue
        body_str = " ".join(ast.unparse(x) for x in h.body)
        if "silent-except" in body_str:
            continue
        targets.append(h)
    print("目标 handler 数:", len(targets))
    # 从后往前插
    targets.sort(key=lambda h: h.lineno, reverse=True)
    new_lines = lines[:]
    n_ins = 0
    for h in targets:
        fname = enclosing_func_name(tree, h)
        indent = " " * h.body[0].col_offset
        log_line = '%slogger.warning("[health_check] %s 检查异常: %%s", e, exc_info=True)' % (
            indent,
            fname,
        )
        insert_at = h.body[0].lineno - 1
        new_lines.insert(insert_at, log_line)
        n_ins += 1
        print("  L%d %s +warning" % (h.lineno, fname))
    new_src = "\n".join(new_lines)
    ast.parse(new_src)  # 守门
    print("插入 %d 处, 语法校验通过" % n_ins)
    if apply:
        io.open(PATH, "w", encoding="utf-8").write(new_src)
        print("APPLIED")
    else:
        print("DRY-RUN (未写入)")


if __name__ == "__main__":
    main()
