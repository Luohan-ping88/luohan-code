"""O-104 回归锁：`task_signal_gate_sweep` 日志格式化必须 None 安全。

背景（2026-10-24 事故，本轮 signal_gate_sweep FAILED）：
  工作树把 ``signal_gate.DEFAULT_GATE_MODE`` 定为 ``"max"`` 后，
  ``_evaluate_max_stat`` **刻意**把 ``perm.p_perm`` 置为 ``None``
  （legacy 标签置换门在该模式下不参与判定，判定改由 ``p_max`` 承担）；
  而 ``src/app/auto_scheduler_v8.py::task_signal_gate_sweep`` 仍写
  ``f"p_perm={result['perm']['p_perm']:.4f}"`` ⇒ ``None.__format__``
  抛 ``TypeError: unsupported format string passed to NoneType.__format__``
  ⇒ 逃逸到外层 except ⇒ 任务被打成 FAILED。

  爆炸半径（本轮实测，远不止一个任务）：
    1. 主链 24 任务里 1 个 FAILED ⇒ ``workflow_status=failed``；
    2. guard 判 pipeline DOWN ⇒ 自动重启；重启后复用回调链、**同一任务再次失败**
       ⇒ 6 连败打满 ``logs/restart_cap.json`` 日上限（6/6），
       05:47 起持续报 ``restart cap reached -> manual attention needed``；
    3. 该任务块内「检测架构 v1 sweep」位于故障点之后 ⇒ **整轮从未执行**
       （日志中 0 条 ``[检测]``）。

本锁钉死三件事（防止排版失败再次改变任务状态）：
  1. ``task_signal_gate_sweep`` 内**不得**再出现把 ``:.Nf`` 直接套在
     ``perm['p_perm']`` / ``best_cell`` 字段上的写法；
  2. 该函数体内必须存在一个 None 安全的格式化助手（嵌套 def）；
  3. 新增判定量 ``p_max`` 必须出现在完成日志里（max 模式判定语义的可观测性）。
"""
import ast
import os

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TARGET = os.path.join(REPO_ROOT, "src", "app", "auto_scheduler_v8.py")
METHOD = "task_signal_gate_sweep"


def _source():
    assert os.path.isfile(TARGET), f"目标文件不存在：{TARGET}"
    return open(TARGET, encoding="utf-8").read()


def _method_node(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def test_method_exists():
    tree = ast.parse(_source())
    assert _method_node(tree, METHOD) is not None, f"{METHOD} 不存在（是否改名/删除？）"


def test_no_direct_numeric_format_on_perm_or_best_cell():
    """不得再有 `result['perm']['p_perm']:.4f` 这类把格式符直接套在可能为 None 的字段上。"""
    src = _source()
    tree = ast.parse(src)
    node = _method_node(tree, METHOD)
    assert node is not None

    lines = src.splitlines()
    seg = "\n".join(lines[node.lineno - 1 : node.end_lineno])

    # 精确定位故障形态：下标/取键后紧跟 `:.Nf`
    for bad in ("['p_perm']:.", '["p_perm"]:.', ".get('rate'):.", '.get("rate"):.',
                ".get('coverage'):.", '.get("coverage"):.'):
        assert bad not in seg, (
            f"{METHOD} 仍存在直接数值格式化 `{bad}` —— 一旦该字段为 None 即抛 "
            f"TypeError 并把任务打成 FAILED（O-104）。请改用 None 安全格式化助手。"
        )


def test_none_safe_formatter_present():
    src = _source()
    tree = ast.parse(src)
    node = _method_node(tree, METHOD)
    assert node is not None

    nested = [n for n in ast.walk(node)
              if isinstance(n, ast.FunctionDef) and n is not node]
    assert nested, (
        f"{METHOD} 内缺少 None 安全格式化助手（应有一个嵌套 def，"
        f"对 None/非数值返回占位串而非抛异常）"
    )


def test_p_max_is_logged():
    """max 模式下真正承担判定的是 p_max，完成日志必须可见（否则诊断信息丢失）。"""
    src = _source()
    tree = ast.parse(src)
    node = _method_node(tree, METHOD)
    assert node is not None

    lines = src.splitlines()
    seg = "\n".join(lines[node.lineno - 1 : node.end_lineno])
    assert "p_max" in seg, f"{METHOD} 完成日志未输出 p_max（max 模式判定量不可见）"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
