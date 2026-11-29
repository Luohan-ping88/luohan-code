"""F841 批量修复 codemod。

分类处理（比 ruff --unsafe-fixes 更干净）：
- 赋值右侧为「纯值」（无 Call/Await/副作用候选）→ 删除整行
- 右侧含调用（保守保留副作用）→ 转为裸表达式语句
- 非单行简单赋值 / 多目标赋值 / 行内含 noqa → 跳过并记录

守门：每文件改后 ast.parse 必须通过，否则回滚该文件。
"""

from __future__ import annotations

import ast
import io
import os
import re
import subprocess
import sys

ROOT = r"F:\PL5"
PY = sys.executable


def collect_f841():
    r = subprocess.run(
        [PY, "-m", "ruff", "check", "src/", "scripts/", "tests/", "--select", "F841", "--output-format", "concise"],
        capture_output=True, text=True, cwd=ROOT,
    )
    targets = {}
    for line in r.stdout.splitlines():
        m = re.match(r"^(src|scripts|tests)[^:]*\.py:(\d+):\d+", line.replace("\\", "/"))
        if m:
            rel = m.group(1) + line.split(":", 0)[0][len(m.group(1)):]  # 保留原相对路径
    # 上面的路径重建太绕，直接用原始行
    targets = {}
    for line in r.stdout.splitlines():
        m = re.match(r"^(src|scripts|tests)([^:]*)\.py:(\d+):", line)
        if m:
            rel = (m.group(1) + m.group(2) + ".py").replace("\\", "/")
            targets.setdefault(rel, set()).add(int(m.group(3)))
    return targets


def has_call(node) -> bool:
    for n in ast.walk(node):
        if isinstance(n, (ast.Call, ast.Await, ast.NamedExpr)):
            return True
    return False


def process_file(path: str, linenos: set[int]) -> tuple[int, int]:
    """返回 (deleted, kept_as_expr)。"""
    src = io.open(path, encoding="utf-8", errors="replace").read()
    lines = src.split("\n")
    tree = ast.parse(src)

    # 找到目标行上的 Assign 节点（单行、单目标）
    assigns = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and n.lineno in linenos and n.end_lineno == n.lineno:
            assigns[n.lineno] = n

    deleted = kept = 0
    for ln in sorted(linenos, reverse=True):
        i = ln - 1
        if i >= len(lines):
            continue
        if "noqa" in lines[i]:
            continue
        node = assigns.get(ln)
        if node is None or len(node.targets) != 1:
            continue  # 非简单赋值，保守跳过
        value = node.value
        if has_call(value):
            # 保留副作用：整行替换为裸表达式（缩进保持）
            col = node.col_offset
            expr = ast.unparse(value)
            lines[i] = " " * col + expr
            kept += 1
        else:
            # 纯值：整行删除
            del lines[i]
            deleted += 1

    new = "\n".join(lines)
    try:
        ast.parse(new)
    except SyntaxError as e:
        print(f"  !! {path} ast.parse 失败，回滚: {e}")
        return 0, 0
    io.open(path, "w", encoding="utf-8", newline="").write(new)
    return deleted, kept


def main():
    targets = collect_f841()
    total_files = len(targets)
    print(f"F841 目标: {sum(len(v) for v in targets.values())} 处 / {total_files} 文件")
    tot_d = tot_k = 0
    for rel, linenos in sorted(targets.items()):
        path = os.path.join(ROOT, rel)
        d, k = process_file(path, linenos)
        tot_d += d
        tot_k += k
        if d or k:
            print(f"  {rel}: 删行 {d} / 转裸表达式 {k}")
    print(f"\n合计: 删行 {tot_d} / 转裸表达式 {tot_k}")


if __name__ == "__main__":
    main()
