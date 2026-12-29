"""裸 python 收口回归锁 —— ``src/ai/tools/code_tool.py`` 的解释器必须钉 ``sys.executable``。

背景（2026-10-29）：全仓**唯一**一处裸 ``python`` spawn 就在该文件的
``_execute_python()``。裸 ``python`` 靠 PATH 解析，而本仓库
``venv\\Scripts\\python.exe`` 没有自带 ``python312.dll``，必须靠在 PATH 上解析到
基座目录（所以 ``build_safe_env()`` 现在会**无条件前置**基座目录）。

两者叠加的残留风险：若某环境的 PATH 里 ``F:\\PL5\\venv\\Scripts`` 排第一而**缺**
基座目录，前置之后基座目录会跑到 ``venv\\Scripts`` 前面 —— 裸 ``python`` 就会
解析到基座 3.12（其 site-packages 里没有 venv 的 pandas/numpy 等依赖）。
把解释器钉成 ``sys.executable`` 后，这个问题**结构上不再存在**，不必给 PATH 排序
加启发式规则。

本用例的目的**不是**测业务逻辑，而是钉住「不允许退回裸 python」。

⛔ 只读、不起真进程（``subprocess`` 被替身接管）。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from src.ai.tools import code_tool as code_tool_mod  # noqa: E402
from src.ai.tools.code_tool import CodeTool  # noqa: E402


class _SubprocessStub:
    """``subprocess`` 模块替身：只记录调用，不真的起进程。

    保留 ``TimeoutExpired``（``_execute_python`` 的 except 子句会用到该名字）。
    """

    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, calls: list) -> None:
        self._calls = calls

    def run(self, args, **kwargs):  # 与 subprocess.run 同签名语义
        self._calls.append((list(args), dict(kwargs)))
        return SimpleNamespace(stdout="", stderr="", returncode=0)


def test_execute_python_pins_sys_executable(monkeypatch):
    """spawn 的第一个参数必须是 ``sys.executable``（绝对路径），不是裸 ``python``。"""
    calls: list = []
    monkeypatch.setattr(code_tool_mod, "subprocess", _SubprocessStub(calls))

    result = CodeTool()._execute_python("print('hi')")

    assert len(calls) == 1, "应当恰好 spawn 一次解释器"
    args, kwargs = calls[0]
    assert args[0] == sys.executable, "解释器必须钉 sys.executable，实测 %r" % (args[0],)
    assert args[0] != "python", "不得退回裸 python（靠 PATH 解析 = 随 PATH 波动换环境）"
    assert Path(args[0]).is_absolute(), "必须是绝对路径（B607 partial path 不再适用）"
    # 只校验「看起来是解释器可执行体」：Windows=python.exe，POSIX=python3/python3.14
    assert Path(args[0]).name.lower().startswith("python")
    # 临时脚本仍作为第二个参数传入（位置语义未变）
    assert str(args[1]).lower().endswith(".py")

    # 顺手钉住不得被「顺手改掉」的既有语义
    assert kwargs.get("timeout") == 30
    assert kwargs.get("capture_output") is True
    assert kwargs.get("text") is True
    assert result["success"] is True
    assert result["returncode"] == 0


def test_no_bare_python_literal_in_source():
    """源码级哨兵：除**语言枚举行**外，不得出现 ``["python"`` 裸解释器字面量。

    比行为用例更早发现回归 —— 即使将来有人复制出第二条 spawn 分支，
    本断言也会直接打红。

    ⚠️ 不能全文一刀切禁止 ``["python"``：``parameters`` 里的
    ``"enum": ["python", "javascript", "bash"]`` 是工具的语言枚举（描述
    "用户想跑哪种语言"），与 spawn 无关，属合法出现（2026-10-29 实测首个版本
    就在这里误红）。故豁免条件 = 该行含 ``"enum"``。
    """
    text = (_REPO / "src" / "ai" / "tools" / "code_tool.py").read_text(encoding="utf-8")
    bad_lines = [
        lineno
        for lineno, line in enumerate(text.splitlines(), 1)
        if ('["python"' in line or "['python'" in line) and '"enum"' not in line
    ]
    assert not bad_lines, f"出现裸 python 字面量（enum 行除外）: 行 {bad_lines}"
    assert "sys.executable" in text, "解释器必须来自 sys.executable"
