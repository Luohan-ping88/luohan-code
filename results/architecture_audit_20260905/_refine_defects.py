# -*- coding: utf-8 -*-
"""
缺陷精化扫描（第二轮，只读）
目的：从第一轮粗筛中分离出真正可动作的高价值缺陷，剔除良性噪声。

精化点：
1) 异常捕获分级
   A[high]   bare `except:`                        —— 吞掉 KeyboardInterrupt/SystemExit
   B[high]   `except Exception/BaseException:` 且体为 pass/docstring —— 完全静默
   C[medium] `except Exception:` 体无日志、无 raise                —— 静默失败（吞默认值）
   D[info]   `except Exception:` 体有日志或 raise                  —— 合规，仅登记
2) 模块级可变全局：剔除 `__all__` 等良性声明
3) 无界缓存检测：模块级 dict/list 若在函数内被写入/追加，且文件内无 clear/上界检查 → 内存泄漏风险
"""
import ast
import io
import json
import os
from collections import defaultdict, Counter

ROOT = r"F:\PL5"
OUT_DIR = os.path.join(ROOT, "results", "architecture_audit_20260905")

SCAN_DIRS = ["src", "scripts", "monitor"]
SCAN_ROOT_FILES = [
    "main.py", "pl5_daily.py", "pl5_launcher.py",
    "pl5_intelligent_system.py", "start_sentinel.py", "launch_simple.py",
]
EXCLUDE_DIR_PARTS = {
    "__pycache__", "_archive", "venv", "backups", ".workbuddy", ".git",
    "node_modules", "results", "logs", "models", "data", "docs", "frontend",
    "experiments", "reports", "health", "analysis", "knowledge_graph", "cpp_core",
}

LOG_CALL_HINTS = ("logger", "logging", "log.", "warn", "error", "info", "debug",
                  "print", "traceback", "exc_info", "exception")


def iter_files():
    seen = set()
    for d in SCAN_DIRS:
        base = os.path.join(ROOT, d)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [x for x in dirnames
                           if x not in EXCLUDE_DIR_PARTS and not x.startswith(".")]
            for fn in filenames:
                if fn.endswith(".py"):
                    p = os.path.join(dirpath, fn)
                    if p not in seen:
                        seen.add(p)
                        yield p
    for fn in SCAN_ROOT_FILES:
        p = os.path.join(ROOT, fn)
        if os.path.isfile(p) and p not in seen:
            seen.add(p)
            yield p


def body_has_log_or_raise(handler):
    """判断 except handler 体内是否有日志记录或 raise。"""
    found = {"log": False, "raise": False}
    for node in ast.walk(handler):
        if isinstance(node, ast.Raise):
            found["raise"] = True
        if isinstance(node, ast.Call):
            fn = node.func
            name = ""
            if isinstance(fn, ast.Name):
                name = fn.id
            elif isinstance(fn, ast.Attribute):
                name = fn.attr
            low = name.lower()
            if any(h in low for h in LOG_CALL_HINTS):
                found["log"] = True
    return found


def handler_body_is_noop(handler):
    """handler 体是否仅为 pass / 纯字符串（docstring）。"""
    body = [n for n in handler.body if not (isinstance(n, ast.Expr)
            and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str))]
    if not body:
        return True
    return all(isinstance(n, ast.Pass) for n in body)


def analyze(path):
    rel = os.path.relpath(path, ROOT).replace("\\", "/")
    with io.open(path, "r", encoding="utf-8", errors="replace") as f:
        src = f.read()
    try:
        tree = ast.parse(src, filename=path)
    except Exception as e:  # noqa: BLE001
        return rel, [], []
    lines = src.splitlines()
    defects = []

    # ---- 1) 异常捕获分级 ----
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if node.type is None:
            defects.append({"kind": "except_A_bare", "severity": "high",
                            "lineno": node.lineno,
                            "detail": "bare except: 吞掉 KeyboardInterrupt/SystemExit"})
            continue
        tname = ast.unparse(node.type) if hasattr(ast, "unparse") else ""
        flags = body_has_log_or_raise(node)
        if tname in ("Exception", "BaseException"):
            if handler_body_is_noop(node):
                defects.append({"kind": "except_B_silent_broad", "severity": "high",
                                "lineno": node.lineno,
                                "detail": "except %s: 完全静默（体为空/pass）" % tname})
            elif not flags["log"] and not flags["raise"]:
                defects.append({"kind": "except_C_swallow", "severity": "medium",
                                "lineno": node.lineno,
                                "detail": "except %s: 无日志无 re-raise（静默失败）" % tname})
            else:
                defects.append({"kind": "except_D_handled", "severity": "info",
                                "lineno": node.lineno,
                                "detail": "except %s: 有日志/re-raise（合规）" % tname})
        else:
            # 具体异常类型
            if handler_body_is_noop(node) and not flags["log"]:
                defects.append({"kind": "except_specific_silent", "severity": "medium",
                                "lineno": node.lineno,
                                "detail": "except %s: 静默吞掉（无日志）" % tname})

    # ---- 2&3) 模块级可变全局 + 无界缓存 ----
    globals_mut = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if isinstance(node.value, (ast.Dict, ast.List, ast.Set)):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        globals_mut[t.id] = node.lineno
    # 剔除良性：__all__ 等
    benign = {"__all__"}
    globals_mut = {k: v for k, v in globals_mut.items() if k not in benign}

    # 检测对这些全局的写入/追加
    mutated = defaultdict(list)
    for node in ast.walk(tree):
        # G[key] = ...
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name):
                    if t.value.id in globals_mut:
                        mutated[t.value.id].append(("subscript_assign", node.lineno))
        # G.append(...) / G.update(...) / G.setdefault(...)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id in globals_mut:
                if node.func.attr in ("append", "update", "setdefault", "add", "extend"):
                    mutated[node.func.value.id].append((node.func.attr, node.lineno))

    # 是否有 clear / 上界检查
    has_clear = set()
    has_bound = set()
    for gname in mutated:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name) and node.func.value.id == gname:
                    if node.func.attr in ("clear", "pop", "popitem"):
                        has_clear.add(gname)
        # 上界检查： len(G) > N 或  len(G) >= N
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                left = node.left
                if isinstance(left, ast.Call) and isinstance(left.func, ast.Name) and left.func.id == "len":
                    if left.args and isinstance(left.args[0], ast.Name) and left.args[0].id == gname:
                        has_bound.add(gname)

    for gname, ops in mutated.items():
        if gname in has_clear or gname in has_bound:
            continue
        first_lineno = globals_mut.get(gname, ops[0][1])
        defects.append({
            "kind": "unbounded_global_cache", "severity": "high",
            "lineno": first_lineno,
            "detail": "模块级容器 %s 在函数内被写入(%d 处: %s)，文件内未见 clear/上界检查 → 无界增长风险"
                      % (gname, len(ops), ", ".join(sorted({o[0] for o in ops}))),
        })
    for gname, ln in globals_mut.items():
        if gname not in mutated:
            defects.append({
                "kind": "module_mutable_global", "severity": "low",
                "lineno": ln,
                "detail": "模块级可变对象 %s（未被写入，常量性质，风险低）" % gname,
            })

    return rel, defects, lines


def main():
    all_defects = defaultdict(list)
    per_file = defaultdict(Counter)
    n_files = 0
    for p in iter_files():
        rel, defects, lines = analyze(p)
        n_files += 1
        for d in defects:
            rec = {"file": rel, "lineno": d["lineno"], "severity": d["severity"],
                   "detail": d["detail"]}
            all_defects[d["kind"]].append(rec)
            per_file[rel][d["severity"]] += 1

    print("=== 精化缺陷扫描完成（文件数 %d）===" % n_files)
    print("\n%-28s %8s  %s" % ("类别", "数量", "严重等级"))
    order = ["except_A_bare", "except_B_silent_broad", "except_C_swallow",
             "except_specific_silent", "unbounded_global_cache",
             "module_mutable_global", "except_D_handled"]
    for k in order:
        if k in all_defects:
            sev = all_defects[k][0]["severity"]
            print("%-28s %8d  %s" % (k, len(all_defects[k]), sev))
    for k in sorted(all_defects):
        if k not in order:
            print("%-28s %8d  %s" % (k, len(all_defects[k]), all_defects[k][0]["severity"]))

    print("\n=== 高危缺陷文件 TOP 15（high+medium）===")
    rows = []
    for f, c in per_file.items():
        rows.append((c.get("high", 0), c.get("medium", 0), f))
    rows.sort(reverse=True)
    for h, m, f in rows[:15]:
        print("high=%-3d medium=%-3d  %s" % (h, m, f))

    out = os.path.join(OUT_DIR, "defects_refined.json")
    with io.open(out, "w", encoding="utf-8") as fp:
        json.dump({k: v for k, v in all_defects.items()}, fp, ensure_ascii=False, indent=1)
    print("\n输出: %s" % out)

    # 打印每类前若干样本，供报告引用
    print("\n=== 各类样本（前 5 条，带 file:line）===")
    for k in order:
        if k not in all_defects:
            continue
        print("\n--- %s (%d) ---" % (k, len(all_defects[k])))
        for s in all_defects[k][:5]:
            print("  %s:%d  %s" % (s["file"], s["lineno"], s["detail"][:88]))


if __name__ == "__main__":
    main()
