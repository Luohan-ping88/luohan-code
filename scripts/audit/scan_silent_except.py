"""扫描指定文件中的「静默吞异常」：except 块内既不留日志也不重抛。

用法: python scripts/audit/scan_silent_except.py <file1> [file2 ...]
"""
from __future__ import annotations

import ast
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

LOG_CALLS = {
    "logger.error",
    "logger.warning",
    "logger.info",
    "logger.debug",
    "logger.exception",
    "logger.critical",
    "log.error",
    "log.warning",
    "log.info",
    "log.debug",
    "log.exception",
    "structured_logger.log_operation_failure",
    "warnings.warn",
}


def _has_raise(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Raise) for n in ast.walk(node))


def _has_log(node: ast.AST) -> bool:
    """块内（含嵌套）是否存在日志/告警调用。"""
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            name = ast.unparse(n.func)
            if name in LOG_CALLS or name.endswith((".warning", ".error", ".exception")):
                return True
    return False


def _is_silent(body: list[ast.stmt]) -> bool:
    """判断 except 块是否静默：既不留日志/告警，也不重抛。"""
    for node in body:
        if _has_raise(node) or _has_log(node):
            return False
    return True


def scan(path: str) -> list[tuple[int, str]]:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        src = f.read()
    tree = ast.parse(src, filename=path)
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if _is_silent(node.body):
                out.append((node.lineno, ast.unparse(node.body[0]) if node.body else "<empty>"))
    return out


def main() -> int:
    total = 0
    for path in sys.argv[1:]:
        hits = scan(path)
        total += len(hits)
        print(f"\n=== {path}  静默 except: {len(hits)} 处 ===")
        for ln, body in hits:
            print(f"  L{ln}: {body[:90]}")
    print(f"\n合计: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
