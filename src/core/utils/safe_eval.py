"""安全表达式求值器（AST 白名单），用于替代裸 eval()。

仅允许：数字/字符串/布尔常量、白名单变量名、算术/比较/布尔运算符、
括号、以及对白名单函数的调用。禁止属性访问、下标、导入、赋值、
以及任何对 builtins / 对象内省（__class__ 等）的访问，从而消除
eval 代码注入与沙箱逃逸风险。

典型用途：计算器表达式、规则/条件表达式（如 "accuracy < 0.5 and trend == 'down'"）。
"""

import ast
import math
import operator
from collections.abc import Callable
from typing import Any

# 允许的二元运算符
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

# 允许的一元运算符
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}

# 允许的比较运算符
_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}

# 默认允许的函数（无副作用的纯函数）
DEFAULT_FUNCTIONS: dict[str, Callable] = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "pow": pow,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log2": math.log2,
    "log10": math.log10,
    "exp": math.exp,
    "floor": math.floor,
    "ceil": math.ceil,
}

# 允许的常量名
_CONST_NAMES = {"pi": math.pi, "e": math.e, "True": True, "False": False, "None": None}


class SafeEvalError(ValueError):
    """表达式包含不允许的语法或名称。"""


def safe_eval(
    expression: str,
    variables: dict[str, Any] | None = None,
    functions: dict[str, Callable] | None = None,
) -> Any:
    """在 AST 白名单约束下求值表达式。

    Args:
        expression: 表达式字符串（算术/比较/布尔）。
        variables: 允许引用的变量名 -> 值。
        functions: 允许调用的函数名 -> 可调用对象；默认 DEFAULT_FUNCTIONS。

    Returns:
        求值结果。

    Raises:
        SafeEvalError: 表达式含不允许的语法、名称或调用。
    """
    if not isinstance(expression, str):
        raise SafeEvalError("表达式必须是字符串")
    variables = variables or {}
    funcs = DEFAULT_FUNCTIONS if functions is None else functions

    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise SafeEvalError(f"表达式语法错误: {exc}") from exc

    return _eval_node(tree.body, variables, funcs)


def _eval_node(node: ast.AST, variables: dict[str, Any], funcs: dict[str, Callable]) -> Any:
    # 常量（数字/字符串/布尔/None）
    if isinstance(node, ast.Constant):
        return node.value

    # 变量名 / 常量名
    if isinstance(node, ast.Name):
        if node.id in variables:
            return variables[node.id]
        if node.id in _CONST_NAMES:
            return _CONST_NAMES[node.id]
        raise SafeEvalError(f"不允许的名称: {node.id!r}")

    # 二元运算
    if isinstance(node, ast.BinOp):
        op = _BIN_OPS.get(type(node.op))
        if op is None:
            raise SafeEvalError(f"不允许的运算符: {type(node.op).__name__}")
        return op(_eval_node(node.left, variables, funcs), _eval_node(node.right, variables, funcs))

    # 一元运算
    if isinstance(node, ast.UnaryOp):
        op = _UNARY_OPS.get(type(node.op))
        if op is None:
            raise SafeEvalError(f"不允许的一元运算符: {type(node.op).__name__}")
        return op(_eval_node(node.operand, variables, funcs))

    # 布尔运算 and/or（惰性求值）
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result = True
            for v in node.values:
                result = _eval_node(v, variables, funcs)
                if not result:
                    return result
            return result
        if isinstance(node.op, ast.Or):
            result = False
            for v in node.values:
                result = _eval_node(v, variables, funcs)
                if result:
                    return result
            return result
        raise SafeEvalError(f"不允许的布尔运算: {type(node.op).__name__}")

    # 比较（支持链式 a < b < c）
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, variables, funcs)
        for op_node, comparator in zip(node.ops, node.comparators):
            op = _CMP_OPS.get(type(op_node))
            if op is None:
                raise SafeEvalError(f"不允许的比较运算符: {type(op_node).__name__}")
            right = _eval_node(comparator, variables, funcs)
            if not op(left, right):
                return False
            left = right
        return True

    # 函数调用（仅限白名单函数；math.func 形式映射到同名白名单函数）
    if isinstance(node, ast.Call):
        func = _resolve_func(node.func, funcs)
        args = [_eval_node(a, variables, funcs) for a in node.args]
        if node.keywords:
            raise SafeEvalError("不允许关键字参数")
        return func(*args)

    raise SafeEvalError(f"不允许的语法: {type(node).__name__}")


def _resolve_func(func_node: ast.AST, funcs: dict[str, Callable]) -> Callable:
    """解析被调用函数：支持 'func' 与 'math.func' 两种形式（后者映射到白名单同名函数）。"""
    if isinstance(func_node, ast.Name):
        name = func_node.id
    elif (
        isinstance(func_node, ast.Attribute)
        and isinstance(func_node.value, ast.Name)
        and func_node.value.id == "math"
    ):
        name = func_node.attr  # math.sqrt -> 白名单中的 'sqrt'
    else:
        raise SafeEvalError("不允许的函数调用形式")
    if name in funcs:
        return funcs[name]
    raise SafeEvalError(f"不允许调用的函数: {name!r}")
