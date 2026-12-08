"""编码卫生守卫：Python 源码不得含 U+FFFD 替换字符（乱码回归）。

2026-12-08~09 的自动化提交曾三次把中文注释/docstring 写成乱码
（如 ``[LAO] 采集 A=5`` 变成 ``[LAO] ?? A=5``）。乱码虽不改变运行时行为，
但会污染源码可读性与日志排查。本测试扫描 ``src/ scripts/ tests/`` 下的 .py，
出现 U+FFFD 即失败，防止同类编码回归。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = ("src", "scripts", "tests")


def _files_with_replacement_char():
    bad = []
    for d in SCAN_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for p in base.rglob("*.py"):
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                bad.append((p.relative_to(ROOT).as_posix(), "not-utf8"))
                continue
            n = text.count("\ufffd")
            if n:
                bad.append((p.relative_to(ROOT).as_posix(), n))
    return bad


def test_no_replacement_characters_in_python_sources():
    bad = _files_with_replacement_char()
    assert bad == [], f"源码含 U+FFFD 乱码或非 UTF-8 编码（编码回归）：{bad}"
