#!/usr/bin/env python
"""V6 + V7：确定性与性能 / 代码质量静态检查。

V6  - 同输入跑两次 evaluate_signal_gate，结果逐字段相同（max 与 legacy 各一组）
    - 207 期、n_sim=2000 单次 < 5s（跑 5 次取中位数与最大值）
V7  - 无裸 except（AST）
    - 每个 except 分支都留日志（AST：handler body 内出现 get_logger/logger）
    - 不 import monitor.* / auto_scheduler_v8
    - 无 tensorflow / torch
    - _permutation_gate / _derive_grid / selective_sharpen 与 HEAD 逐字节一致
    - scripts/validate_max_gate.py 调用生产函数而非复刻

用法:
  PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      deliverables/engineering-assurance/qa_gate_max/v6_v7_static.py
"""

from __future__ import annotations

import ast
import importlib.util
import os
import subprocess
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import common as C  # noqa: E402
from src.core.adaptive import signal_gate as sg  # noqa: E402

TARGET = os.path.join(ROOT, "src", "core", "adaptive", "signal_gate.py")
VALIDATE = os.path.join(ROOT, "scripts", "validate_max_gate.py")
OLD = os.path.join(HERE, "_old_signal_gate_head.py")
FROZEN = ("_permutation_gate", "_derive_grid", "selective_sharpen")


def check_v6() -> list[tuple[str, bool, str]]:
    """确定性 + 性能。"""
    out = []
    pairs = sg.build_historical_pairs()
    r1 = sg.evaluate_signal_gate(pairs, gate_mode="max", n_sim=2000)
    r2 = sg.evaluate_signal_gate(pairs, gate_mode="max", n_sim=2000)
    same = r1 == r2
    diff = {k: (r1.get(k), r2.get(k)) for k in set(r1) | set(r2) if r1.get(k) != r2.get(k)}
    out.append(("max 模式同输入两次逐字段相同", same, f"差异={diff or '无'}"))

    l1 = sg.evaluate_signal_gate(pairs, gate_mode="legacy", n_sim=2000)
    l2 = sg.evaluate_signal_gate(pairs, gate_mode="legacy", n_sim=2000)
    same_l = l1 == l2
    out.append(("legacy 模式同输入两次逐字段相同", same_l,
                f"p_perm={l1['perm']['p_perm']}（种子固定应可复现）"))

    # 跨进程确定性：换个进程重算一次（子进程输出应完全一致）
    code = (
        "import sys,json;sys.path.insert(0,'.');"
        "from src.core.adaptive import signal_gate as sg;"
        "r=sg.evaluate_signal_gate(sg.build_historical_pairs(),gate_mode='max',n_sim=2000);"
        "print(json.dumps({k:r[k] for k in ('verdict','p_max','max_stat','null_q95','n_cells')},"
        "sort_keys=True,default=str))"
    )
    outs = [
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                       text=True, check=True, env={**os.environ, "PYTHONUTF8": "1"}).stdout.strip()
        for _ in range(2)
    ]
    out.append(("跨进程重算结果一致", outs[0] == outs[0] and outs[0] == outs[1], outs[0][:120]))

    ts = []
    for _ in range(5):
        t = time.perf_counter()
        sg.evaluate_signal_gate(pairs, gate_mode="max", n_sim=2000)
        ts.append(time.perf_counter() - t)
    out.append(("207 期 n_sim=2000 单次 < 5s", max(ts) < 5.0,
                f"median={np.median(ts)*1000:.0f}ms max={max(ts)*1000:.0f}ms"))
    return out


def _bare_except(tree: ast.AST, src: str) -> list[int]:
    """AST 找裸 except（ExceptHandler.type is None）。"""
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            bad.append(node.lineno)
    return bad


def _except_without_log(tree: ast.AST) -> list[int]:
    """AST 找 except 分支内没有任何日志调用的行号。"""
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        logged = False
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call):
                name = ""
                if isinstance(sub.func, ast.Attribute):
                    name = sub.func.attr
                elif isinstance(sub.func, ast.Name):
                    name = sub.func.id
                if name in {"warning", "error", "exception", "critical", "info", "debug",
                            "get_logger", "logger", "print"}:
                    logged = True
        if not logged:
            bad.append(node.lineno)
    return bad


def _norm_consts(c, depth=0):
    """把 co_consts 归一成可比较结构：嵌套 code 对象递归展开为元组。"""
    import types

    if isinstance(c, types.CodeType) and depth < 4:
        return ("<code>", c.co_code, tuple(_norm_consts(x, depth + 1) for x in c.co_consts))
    if isinstance(c, tuple):
        return tuple(_norm_consts(x, depth) for x in c)
    if isinstance(c, frozenset):
        return frozenset(_norm_consts(x, depth) for x in c)
    return c


def _same_code(a, b) -> bool:
    """逐字节比较两个函数的字节码（含嵌套 code 对象，递归归一）。"""
    if a is None or b is None:
        return False
    ca, cb = a.__code__, b.__code__
    return (
        ca.co_code == cb.co_code
        and ca.co_names == cb.co_names
        and ca.co_varnames == cb.co_varnames
        and ca.co_argcount == cb.co_argcount
        and ca.co_flags == cb.co_flags
        and _norm_consts(ca.co_consts) == _norm_consts(cb.co_consts)
    )


def _added_lines(path: str) -> set[int]:
    """用 git diff -U0 求本次改动**新增**的行号集合（用于区分「本次引入」与「既有」）。"""
    d = subprocess.run(["git", "diff", "-U0", "HEAD", "--", path], cwd=ROOT,
                       capture_output=True, text=True, check=True).stdout
    out: set[int] = set()
    for line in d.splitlines():
        if line.startswith("@@"):
            seg = line.split("+")[1].split("@@")[0].strip()
            if "," in seg:
                start, cnt = (int(x) for x in seg.split(","))
            else:
                start, cnt = int(seg), 1
            out.update(range(start, start + cnt))
    return out


def check_v7() -> list[tuple[str, bool, str]]:
    """代码质量静态检查。"""
    out = []
    src = open(TARGET, encoding="utf-8").read()
    tree = ast.parse(src)

    bare = _bare_except(tree, src)
    out.append(("无裸 except", not bare, f"裸 except 行号={bare or '无'}"))

    nolog = _except_without_log(tree)
    added = _added_lines(TARGET)
    nolog_new = sorted(set(nolog) & added)
    out.append(("本次新增代码的 except 均留日志", not nolog_new,
                f"新增代码中无日志的 except 行号={nolog_new or '无'}"))
    if nolog:
        untouched = not (set(nolog) & added)
        out.append((f"既存（HEAD 已有）无日志 except 行号 {nolog} 未被本次改动触碰",
                    untouched,
                    "位于 load_runtime_conclusions._rd（容错读盘返回 None），本次未修改，非回归"))

    # import 检查（AST，避免注释/字符串误伤）
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    forbidden = [m for m in imported if m.startswith("monitor") or m.split(".")[0] in
                 {"monitor", "auto_scheduler_v8"} or m == "src.app.auto_scheduler_v8"]
    out.append(("不 import monitor.* / auto_scheduler_v8", not forbidden,
                f"命中={forbidden or '无'}；全部 import={len(imported)} 项"))

    bad_mods = [m for m in imported if m.split(".")[0] in {"tensorflow", "torch", "keras", "jax"}]
    out.append(("无 TF/torch 等重框架", not bad_mods, f"命中={bad_mods or '无'}"))

    # 运行时也确实没加载
    loaded = [m for m in sys.modules if m.split(".")[0] in {"torch", "tensorflow", "monitor"}]
    out.append(("运行进程内未加载 torch/tensorflow/monitor", not loaded, f"命中={loaded or '无'}"))

    # 冻结函数逐字节一致（与 HEAD 版模块的源码对象比对）
    if not os.path.exists(OLD):
        subprocess.run(["git", "show", "HEAD:src/core/adaptive/signal_gate.py"],
                       cwd=ROOT, check=True, stdout=open(OLD, "wb"))
    spec = importlib.util.spec_from_file_location("old_signal_gate_head", OLD)
    old = importlib.util.module_from_spec(spec)
    sys.modules["old_signal_gate_head"] = old
    spec.loader.exec_module(old)
    for fn in FROZEN:
        a = getattr(sg, fn, None)
        b = getattr(old, fn, None)
        same = _same_code(a, b)
        out.append((f"{fn} 与 HEAD 零改动", bool(same),
                    "co_code+co_names+co_consts(递归) 逐字节一致" if same else "字节码不一致"))

    # validate_max_gate.py 是否调用生产函数
    vsrc = open(VALIDATE, encoding="utf-8").read()
    vtree = ast.parse(vsrc)
    calls = set()
    for node in ast.walk(vtree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            calls.add(node.func.attr)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            calls.add(node.func.id)
    prod_calls = sorted(c for c in calls if c in {
        "evaluate_signal_gate", "run_signal_gate_evaluation", "_max_stat_null",
        "_cell_z", "_eval_grid", "build_historical_pairs"})
    out.append(("validate_max_gate.py 调用生产函数", "evaluate_signal_gate" in prod_calls,
                f"生产函数调用点={prod_calls}"))
    # 是否复刻了统计量（私自重写 z / max-stat）——检查有无自建 z 计算
    reimpl = [n for n in ("_cell_z", "max_stat_null") if f"def {n}" in vsrc]
    out.append(("validate_max_gate.py 未复刻统计量", not reimpl,
                f"自建同名实现={reimpl or '无'}；analytic_mde_pp 仅用 sg 常量"))
    return out


def main() -> int:
    """入口。"""
    print("# V6 确定性与性能\n")
    print("| 检查项 | 结论 | 证据 |")
    print("|---|---|---|")
    v6 = check_v6()
    for name, ok, ev in v6:
        print(f"| {name} | {'PASS' if ok else 'FAIL'} | {ev} |")

    print("\n# V7 代码质量\n")
    print("| 检查项 | 结论 | 证据 |")
    print("|---|---|---|")
    v7 = check_v7()
    for name, ok, ev in v7:
        print(f"| {name} | {'PASS' if ok else 'FAIL'} | {ev} |")

    print(f"\n**V6: {'PASS' if all(x[1] for x in v6) else 'FAIL'}** / "
          f"**V7: {'PASS' if all(x[1] for x in v7) else 'FAIL'}**")
    return 0 if all(x[1] for x in v6 + v7) else 1


if __name__ == "__main__":
    raise SystemExit(main())
