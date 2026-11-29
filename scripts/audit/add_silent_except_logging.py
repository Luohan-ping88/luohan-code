"""M-19 / M-20 —— 为「吞异常 + 静默兜底」的 except 块补充留痕日志。

策略：
  1. 用 AST 定位无日志、无重抛的 except 块；
  2. 若 except 子句未绑定异常名，追加 `as _sil_exc`；
  3. 在块首插入一条 logger.debug（使用 logging 的 %s 惰性格式化，避免热路径
     上 f-string 的提前求值开销）。

幂等：附近 3 行内已含「静默异常留痕」标记的块会被跳过。
"""
from __future__ import annotations

import ast
import io
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

MARK = "静默异常留痕"
LOG_CALLS = {
    "logger.error",
    "logger.warning",
    "logger.info",
    "logger.debug",
    "logger.exception",
    "logger.critical",
}


def _has_raise(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Raise) for n in ast.walk(node))


def _has_log(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            name = ast.unparse(n.func)
            if name in LOG_CALLS or name.endswith((".warning", ".error", ".exception")):
                return True
    return False


def collect(path: str) -> list[ast.ExceptHandler]:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        src = f.read()
    tree = ast.parse(src, filename=path)
    return [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.ExceptHandler) and not (_has_raise(n) or _has_log(n))
    ]


def patch(path: str, tag: str) -> int:
    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    handlers = collect(path)
    handlers.sort(key=lambda h: h.lineno, reverse=True)

    done = 0
    for h in handlers:
        li = h.lineno - 1
        if any(MARK in ln for ln in lines[li : li + 3]):
            continue

        raw = lines[li]
        exc_name = h.name or "_sil_exc"

        if h.name is None:
            m = re.match(r"^(\s*)except\b(.*?):\s*$", raw)
            if not m:
                print(f"  SKIP L{h.lineno}: 非单行 except 子句，需人工处理 -> {raw.strip()!r}")
                continue
            indent, clause = m.group(1), m.group(2).strip()
            lines[li] = f"{indent}except {clause} as {exc_name}:\n"

        body_first = h.body[0]
        pad = " " * body_first.col_offset
        log_stmt = f'{pad}logger.debug("[{MARK}] {tag} L{h.lineno}: %s", {exc_name})\n'

        if body_first.lineno == h.lineno:
            # 形如 `except X: pass` 的单行写法 → 拆成多行
            lines[li] = lines[li].rstrip("\n") + "\n"
            lines.insert(li + 1, f"{pad}{ast.unparse(body_first)}\n")
            lines.insert(li + 1, log_stmt)
        else:
            lines.insert(body_first.lineno - 1, log_stmt)
        done += 1

    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return done


def main() -> int:
    targets = [
        (r"F:\PL5\src\core\models\enhanced_predictor.py", "M-19"),
        (r"F:\PL5\src\core\models\advanced_sequence.py", "M-20"),
    ]
    for path, tag in targets:
        n = patch(path, tag)
        print(f"{tag} {path}: 补留痕 {n} 处")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
