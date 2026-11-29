"""O-77 影子留痕锁：`execute_with_retry` 对「任务返回 False」的处理边界。

背景（10-13 事故 O-77）：
  ``src/app/auto_scheduler_v8.py::execute_with_retry`` 把 ``task_func`` 的
  ``return False`` **当作成功**（直接 return result，重试判定只看异常），
  10-13 因此掩盖了 send_report 实际 3 次失败 —— 四段式失败 0、20/20 全假阳性。

本轮（2026-10-14）**不改判定**（该判定波及全部 20 个任务，须先积累真实频次再定），
只加**纯观测留痕**：``result is False`` 时打一条 WARNING。本锁钉死三件事：

  1. 留痕分支存在（含 ``result is False`` 严格判定，不是 ``not result``）；
  2. 该分支是**纯观测**——body 内只允许日志调用，不得有 return / raise / 赋值 /
     状态变更，否则就是偷偷改了行为；
  3. ``return result`` 仍在原处（判定确实未改）。

第 2 条是关键：它把「纯影子」这个承诺变成可执行的约束，防止后续有人借留痕之名
顺手改判定（那会是一次未经影子对照的重大行为变动）。
"""
import ast
import os
import textwrap

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TARGET = os.path.join(REPO_ROOT, "src", "app", "auto_scheduler_v8.py")


def _load_target_source():
    assert os.path.isfile(TARGET), f"目标文件不存在：{TARGET}"
    return open(TARGET, encoding="utf-8").read()


def _find_method(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def _find_is_false_branch(method):
    """返回 execute_with_retry 内 `result is False` 的 If 节点（严格 `is`，非 `not`）。"""
    for node in ast.walk(method):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id == "result"
            and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Is)
            and isinstance(test.comparators[0], ast.Constant)
            and test.comparators[0].value is False
        ):
            return node
    return None


# ── 1. 留痕分支存在，且用严格 `is False` ──────────────────────────────
def test_false_shadow_branch_exists():
    tree = ast.parse(_load_target_source())
    method = _find_method(tree, "execute_with_retry")
    assert method is not None, "未找到 execute_with_retry，函数可能已改名/移除"
    branch = _find_is_false_branch(method)
    assert branch is not None, (
        "execute_with_retry 内未找到 `result is False` 留痕分支（O-77 影子留痕丢失）"
    )


def test_strict_is_false_not_falsy():
    """反证不是 `if not result:` —— 那会把 0/''/[] 等合法返回值误计成失败信号。"""
    src = _load_target_source()
    method = _find_method(ast.parse(src), "execute_with_retry")
    body_src = ast.get_source_segment(src, method) or ""
    assert "if not result" not in body_src.replace(" ", ""), (
        "检测到大概率的 `if not result` 写法：会把 0/''/[] 等合法返回值误判，"
        "必须改用严格 `result is False`"
    )


# ── 2. 该分支必须是纯观测（不得偷偷改判定） ───────────────────────────
_LOG_ATTRS = {"warning", "info", "debug", "error", "exception"}
_MUTATING_NODES = (ast.Return, ast.Raise, ast.Assign, ast.AugAssign,
                   ast.AnnAssign, ast.Delete, ast.Await, ast.Global, ast.Nonlocal)


def test_shadow_branch_is_pure_observation():
    tree = ast.parse(_load_target_source())
    method = _find_method(tree, "execute_with_retry")
    branch = _find_is_false_branch(method)
    assert branch is not None

    offenders = [
        type(child).__name__
        for child in ast.walk(branch)
        if child is not branch and isinstance(child, _MUTATING_NODES)
    ]
    assert not offenders, (
        f"留痕分支内出现副作用语句 {sorted(set(offenders))} —— "
        "本分支承诺纯观测（只打日志），不得改变控制流或状态"
    )
    # 分支内出现的唯一调用必须是日志调用
    calls = [n for n in ast.walk(branch) if isinstance(n, ast.Call)]
    assert calls, "留痕分支内没有任何日志调用，留痕形同虚设"
    for c in calls:
        fn = c.func
        ok = (
            isinstance(fn, ast.Attribute)
            and isinstance(fn.value, ast.Name)
            and fn.attr in _LOG_ATTRS
        )
        assert ok, "留痕分支内出现了非日志调用，违反「纯观测」承诺"
    assert "O-77" in ast.get_source_segment(_load_target_source(), branch) or any(
        isinstance(n, ast.Constant) and isinstance(n.value, str) and "O-77" in n.value
        for n in ast.walk(branch)
    ), "留痕分支缺少 [O-77] 标记，日志不可检索"


# ── 3. 判定未改：`return result` 仍在 ────────────────────────────────
def test_return_result_still_unconditional():
    """`return result` 必须仍在 try 体内且无条件（判定确实未被改动）。"""
    tree = ast.parse(_load_target_source())
    method = _find_method(tree, "execute_with_retry")
    returns = [n for n in ast.walk(method) if isinstance(n, ast.Return)]
    plain = [
        r for r in returns
        if isinstance(r.value, ast.Name) and r.value.id == "result"
    ]
    assert plain, "execute_with_retry 内未找到 `return result`，判定路径可能被改动"
    # 该 return 不得位于 `if result is False` 分支内
    branch = _find_is_false_branch(method)
    if branch is not None:
        for r in plain:
            assert not any(r is n for n in ast.walk(branch)), (
                "`return result` 落进了 is-False 分支内，说明判定已被改动"
            )


# ── 4. 有牙齿：检测器能抓出「借留痕之名改判定」 ───────────────────────
def _parse_snippet_method(src):
    return _find_method(ast.parse(textwrap.dedent(src)), "execute_with_retry")


def test_detector_flags_behavior_change_in_branch():
    rogue = """
    def execute_with_retry(self, task_func, task_name, *args, **kwargs):
        while True:
            try:
                result = task_func(*args, **kwargs)
                if result is False:
                    logger.warning("[O-77] x")
                    return False
                return result
            except Exception:
                raise
    """
    m = _parse_snippet_method(rogue)
    branch = _find_is_false_branch(m)
    assert branch is not None
    has_return = any(isinstance(n, ast.Return) for n in ast.walk(branch))
    assert has_return, "检测器漏判：分支内塞了 return 却没被识别（锁无牙齿）"


def test_detector_flags_falsy_check():
    """`if not result:` 变体必须被 test_strict_is_false_not_falsy 拒绝。"""
    rogue = """
    def execute_with_retry(self, task_func, task_name, *args, **kwargs):
        while True:
            try:
                result = task_func(*args, **kwargs)
                if not result:
                    logger.warning("[O-77] x")
                return result
            except Exception:
                raise
    """
    m = _parse_snippet_method(rogue)
    # 严格 `is False` 检测器应当抓不到（这正是它与 not-result 的区别）
    assert _find_is_false_branch(m) is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
