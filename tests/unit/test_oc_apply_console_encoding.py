"""OC 双门自动巡检在 GBK 控制台下被展示层异常打断（2026-11-09 复检新发现，未编号）。

背景（生产实锤，见 logs/system.log 2026-11-09 01:19:45）：
    `auto_scheduler_v8.py:4702-4715` 的 `oc_decision_sweep` 是 **import 后同进程**
    调用 `scripts.run_oc_apply.main(["--apply", "--provider", "file"])`；主链 stdout
    继承 Windows 控制台 GBK 编码。CLI 展示文案含 emoji（❌/✅/ℹ️），内置输出
    直接抛 `UnicodeEncodeError('gbk', ...)`，整个巡检被上层 `except Exception` 吞成
    「学习写回双门巡检失败(非阻断)」，`apply_gate_rc` 恒为 None ⇒ A1 接线从未跑完。

修复：`run_oc_apply.py` 统一走 `_emit()`，只对不可编码字符做 backslashreplace 回退，
正常 UTF-8 环境输出逐字不变；退出码、写盘、双门判据一律不变。

本文件提供三类机械证据：
  1. 反向用例：裸输出在 GBK 流下**必抛**，`_emit()` 不抛（证明不是掩盖问题）；
  2. 正向用例：UTF-8 流下输出逐字不变（证明未削输出、未改语义）；
  3. 静态回归锁：tokenize 剥注释 + AST 剥 docstring，锁住 `main()` 内无裸输出调用，
     并带 `_emit` 调用数与回退 handler 的正向断言（防空表 / 防误删）。
"""
from __future__ import annotations

import ast
import io
import tokenize
from pathlib import Path

import pytest

import scripts.run_oc_apply as probe

_REPO = Path(__file__).resolve().parents[2]
_SRC = (_REPO / "scripts" / "run_oc_apply.py").read_text(encoding="utf-8")
_EMOJI_TEXT = "ℹ️  --apply 模式：双门通过者自动生效"


def _gbk_stream():
    """返回 (TextIOWrapper(bytes, gbk, strict), bytes 缓冲)。"""
    buf = io.BytesIO()
    return io.TextIOWrapper(buf, encoding="gbk", errors="strict"), buf


def test_bare_output_would_fail_but_emit_survives_gbk():
    """反向用例：不修则必抛；修复后不抛，中文保留、emoji 转义为 ASCII。"""
    stream, _ = _gbk_stream()
    with pytest.raises(UnicodeEncodeError):
        print(_EMOJI_TEXT, file=stream)
        stream.flush()

    stream2, buf2 = _gbk_stream()
    probe._emit(_EMOJI_TEXT, file=stream2)
    stream2.flush()
    out = buf2.getvalue().decode("gbk")
    assert "模式" in out, "GBK 可编码的中文必须逐字保留"
    assert "\\u2139" in out, "不可编码字符必须 backslashreplace 为 ASCII 转义"


def test_emit_preserves_utf8_output_verbatim(capsys):
    """正向用例：UTF-8 环境不走回退，输出与原文逐字一致。"""
    text = "✅ 零变更纪律校验通过：dry-run ⇒ 无任何写回（生产预测/台账均未改动）。"
    probe._emit(text)
    assert capsys.readouterr().out == text + "\n"


def test_console_calls_are_all_emit_locked():
    """静态回归锁：tokenize 剥注释 + AST 剥 docstring，带正向断言。"""
    # ① tokenize：注释与字符串里的字样不算 NAME，只认真实标识符。
    toks = list(tokenize.generate_tokens(io.StringIO(_SRC).readline))
    bare_print_names = [
        t for t in toks if t.type == tokenize.NAME and t.string == "print"
    ]
    assert len(bare_print_names) == 1, (
        "只允许 `_RAW_PRINT = print` 这一处内置引用；"
        f"检出 {len(bare_print_names)} 处裸 print 标识符"
    )

    # ② AST：剥掉所有 docstring（模块/函数/类），避免文档字符串里的字样干扰。
    tree = ast.parse(_SRC)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                node.body.pop(0)

    main_def = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    calls = [n for n in ast.walk(main_def) if isinstance(n, ast.Call)]
    bare = [c for c in calls if isinstance(c.func, ast.Name) and c.func.id == "print"]
    emit = [c for c in calls if isinstance(c.func, ast.Name) and c.func.id == "_emit"]
    assert not bare, "main() 内不得出现裸 print 调用（GBK 控制台会抛编码异常）"
    assert len(emit) >= 20, f"_emit 调用数异常={len(emit)}（防空表 / 防误删）"

    # ③ 正向断言：回退 handler 真实存在，不是空壳函数。
    emit_def = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_emit"
    )
    handlers = [
        h for n in ast.walk(emit_def) if isinstance(n, ast.Try) for h in n.handlers
    ]
    assert len(handlers) == 1 and (
        isinstance(handlers[0].type, ast.Name)
        and handlers[0].type.id == "UnicodeEncodeError"
    ), "_emit 必须且只需显式捕获 UnicodeEncodeError 并回退（不得被叠加/绕过）"
