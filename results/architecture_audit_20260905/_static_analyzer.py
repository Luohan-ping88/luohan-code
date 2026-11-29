# -*- coding: utf-8 -*-
"""
PL5 全量静态分析器（只读、零副作用）

设计约束（针对本机 7.7GB 内存 + 24/7 生产周期正在运行的场景）：
- 使用 ast 解析，不 import 任何被测模块，避免触发模型加载 / 训练 / 网络请求
- 单进程、低内存，不启动子进程、不做并行
- 只读源码，不写入任何生产目录

输出：results/architecture_audit_20260905/static_analysis.json
"""
import ast
import io
import json
import os
import sys
from collections import defaultdict

ROOT = r"F:\PL5"
OUT_DIR = os.path.join(ROOT, "results", "architecture_audit_20260905")

# 扫描范围：生产源码主干
SCAN_DIRS = ["src", "scripts", "monitor"]
SCAN_ROOT_FILES = [
    "main.py", "pl5_daily.py", "pl5_launcher.py",
    "pl5_intelligent_system.py", "start_sentinel.py", "launch_simple.py",
]
# 排除：归档 / 缓存 / 备份 / 虚拟环境 / 交付物自身
EXCLUDE_DIR_PARTS = {
    "__pycache__", "_archive", "venv", "backups", ".workbuddy", ".git",
    "node_modules", "results", "logs", "models", "data", "docs", "frontend",
    "experiments", "reports", "health", "analysis", "knowledge_graph", "cpp_core",
}
EXCLUDE_FILE_SUFFIX = (".pyc", ".pyo")


def iter_python_files():
    """遍历全部待扫描 .py 文件（绝对路径）。"""
    seen = set()

    def add(path):
        if path in seen:
            return
        seen.add(path)
        yield path

    for d in SCAN_DIRS:
        base = os.path.join(ROOT, d)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            # 目录级过滤（原地修改 dirnames 阻止下钻）
            dirnames[:] = [
                x for x in dirnames
                if x not in EXCLUDE_DIR_PARTS and not x.startswith(".")
            ]
            for fn in filenames:
                if fn.endswith(".py") and not fn.endswith(EXCLUDE_FILE_SUFFIX):
                    yield from add(os.path.join(dirpath, fn))

    for fn in SCAN_ROOT_FILES:
        p = os.path.join(ROOT, fn)
        if os.path.isfile(p):
            yield from add(p)


def read_source(path):
    """读取源码，容忍非 UTF-8 编码。"""
    with io.open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def safe_parse(path):
    """解析为 AST；失败返回 (None, error_str)。"""
    try:
        src = read_source(path)
        return ast.parse(src, filename=path), None, src
    except SyntaxError as e:
        return None, "SyntaxError: %s" % e, ""
    except Exception as e:  # noqa: BLE001 - 分析器自身需健壮
        return None, "%s: %s" % (type(e).__name__, e), ""


def module_name_for(abs_path):
    """将绝对路径映射为项目内模块名（如 src/core/features/engineer.py -> src.core.features.engineer）。"""
    rel = os.path.relpath(abs_path, ROOT)
    rel = rel.replace("/", os.sep).replace("\\", "/")
    if rel.endswith(".py"):
        rel = rel[:-3]
    parts = rel.split("/")
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else rel


def resolve_internal(target_module_parts, current_module_parts):
    """
    判断 import 是否指向项目内部模块。
    返回 (is_internal, resolved_module_name)
    """
    if not target_module_parts:
        return False, ""
    top = target_module_parts[0]
    # 项目可导入顶层包/模块
    project_tops = {"src", "scripts", "monitor", "config", "main",
                    "pl5_daily", "pl5_launcher", "pl5_intelligent_system"}
    if top in project_tops:
        return True, ".".join(target_module_parts)
    # 相对导入（level>0）在调用处单独处理
    return False, ".".join(target_module_parts)


class FunctionInfo(dict):
    pass


def analyze_file(path):
    """分析单个文件，返回结构化结果。"""
    tree, err, src = safe_parse(path)
    mod = module_name_for(path)
    lines = src.splitlines() if src else []
    info = {
        "path": os.path.relpath(path, ROOT).replace("\\", "/"),
        "abs_path": path,
        "module": mod,
        "n_lines": len(lines),
        "parse_error": err,
        "module_docstring": False,
        "classes": [],
        "functions": [],
        "imports_internal": [],
        "imports_external": [],
        "imports_relative": [],
        "defects": [],
    }
    if tree is None:
        return info

    if ast.get_docstring(tree):
        info["module_docstring"] = True

    # ---- import 收集 ----
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                is_int, resolved = resolve_internal(parts, mod.split("."))
                if is_int:
                    info["imports_internal"].append(resolved)
                else:
                    info["imports_external"].append(parts[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                info["imports_relative"].append(
                    {"level": node.level, "module": node.module or "",
                     "names": [a.name for a in node.names]}
                )
                target = (node.module or "")
                if target:
                    parts = target.split(".")
                    is_int, resolved = resolve_internal(parts, mod.split("."))
                    if is_int:
                        info["imports_internal"].append(resolved)
            else:
                target = node.module or ""
                parts = target.split(".")
                is_int, resolved = resolve_internal(parts, mod.split("."))
                if is_int:
                    info["imports_internal"].append(resolved)
                elif target:
                    info["imports_external"].append(parts[0])

    # ---- 类与函数 ----
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            info["classes"].append({
                "name": node.name,
                "lineno": node.lineno,
                "end_lineno": getattr(node, "end_lineno", node.lineno),
                "n_methods": len(methods),
                "has_docstring": ast.get_docstring(node) is not None,
                "bases": [ast.unparse(b) for b in node.bases] if hasattr(ast, "unparse") else [],
            })

    def scan_func(node, cls_name=None):
        fname = node.name
        start = node.lineno
        end = getattr(node, "end_lineno", node.lineno)
        length = end - start + 1
        doc = ast.get_docstring(node)
        args = node.args
        n_args = len(args.posonlyargs) + len(args.args) + len(args.kwonlyargs)
        if getattr(args, "vararg", None):
            n_args += 1
        if getattr(args, "kwarg", None):
            n_args += 1
        annotated = sum(
            1 for a in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)
            if a.annotation is not None
        )
        fi = FunctionInfo({
            "name": fname,
            "qualname": ("%s.%s" % (cls_name, fname)) if cls_name else fname,
            "class": cls_name,
            "lineno": start,
            "end_lineno": end,
            "length_lines": length,
            "n_args": n_args,
            "n_annotated_args": annotated,
            "has_docstring": doc is not None,
            "has_return_annotation": node.returns is not None,
            "is_async": isinstance(node, ast.AsyncFunctionDef),
            "decorators": [ast.unparse(d) if hasattr(ast, "unparse") else "" for d in node.decorator_list],
        })
        info["functions"].append(fi)

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # 归属类（取最近外层 ClassDef）
            cls_name = None
            for parent in ast.walk(tree):
                if isinstance(parent, ast.ClassDef) and node in list(ast.walk(parent)):
                    # 仅取直接定义在类体中的方法
                    if node in parent.body:
                        cls_name = parent.name
                        break
            scan_func(node, cls_name)

    # ---- 缺陷模式扫描（带行号） ----
    def add_defect(kind, lineno, detail, severity):
        info["defects"].append({
            "kind": kind, "lineno": lineno, "detail": detail, "severity": severity,
        })

    # 1) 裸 except / 静默吞异常
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                add_defect("bare_except", node.lineno, "except: 无异常类型（会吞掉 KeyboardInterrupt/SystemExit）", "high")
            else:
                tname = ast.unparse(node.type) if hasattr(ast, "unparse") else ""
                body_is_pass = (
                    len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
                )
                # 判断 handler 体内是否只有 pass / Ellipsis / 纯字符串（docstring）
                only_doc = all(
                    isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                    and isinstance(s.value.value, str)
                    for s in node.body
                )
                if body_is_pass or (only_doc and len(node.body) > 0):
                    add_defect("silent_except", node.lineno, "except %s: 静默吞异常（仅 pass/注释）" % tname, "medium")
                elif tname in ("Exception", "BaseException"):
                    add_defect("broad_except", node.lineno, "except %s: 宽泛捕获" % tname, "low")

    # 2) 可变默认参数（经典 Python 陷阱）
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defaults = list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]
            for d in defaults:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    add_defect("mutable_default_arg", node.lineno,
                               "函数 %s 使用可变默认参数" % node.name, "medium")

    # 3) open() 未使用 with（资源泄漏风险）
    #     准确判定：收集所有 with 语句的 context_expr 节点 id，
    #     只有当 open() 调用不在此集合中时才判定为“未托管”。
    with_ctx_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                with_ctx_ids.add(id(item.context_expr))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            fname = None
            if isinstance(fn, ast.Name):
                fname = fn.id
            elif isinstance(fn, ast.Attribute):
                fname = fn.attr
            if fname == "open" and id(node) not in with_ctx_ids:
                add_defect("open_no_with", node.lineno,
                           "open() 未处于 with 上下文（句柄可能未关闭）", "medium")

    # 4) eval / exec（代码注入与调试困难）
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in ("eval", "exec", "compile"):
                add_defect("dynamic_exec", node.lineno, "调用 %s()" % node.func.id, "high")

    # 5) 长函数（可维护性与潜在复杂度）
    for f in info["functions"]:
        if f["length_lines"] > 100:
            sev = "high" if f["length_lines"] > 300 else "medium"
            add_defect("long_function", f["lineno"],
                       "%s 长度 %d 行" % (f["qualname"], f["length_lines"]), sev)

    # 6) 模块级可变全局（潜在无界缓存 / 状态泄漏）
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            if value is None:
                continue
            if isinstance(value, (ast.Dict, ast.List, ast.Set)):
                for t in targets:
                    if isinstance(t, ast.Name):
                        add_defect("module_mutable_global", node.lineno,
                                   "模块级可变对象 %s（需确认是否有上界）" % t.id, "low")

    # 7) TODO/FIXME/HACK（技术债标记）
    for i, line in enumerate(lines, 1):
        low = line.lower()
        for marker in ("fixme", "hack", "xxx"):
            if marker in low and ("#" in line):
                add_defect("tech_debt_marker", i, "代码中含 %s 标记" % marker.upper(), "info")
                break
        else:
            if "todo" in low and "#" in line:
                add_defect("tech_debt_marker", i, "代码中含 TODO 标记", "info")

    return info


def main():
    files = list(iter_python_files())
    results = []
    for i, p in enumerate(files):
        results.append(analyze_file(p))

    ok = [r for r in results if not r["parse_error"]]
    bad = [r for r in results if r["parse_error"]]

    total_lines = sum(r["n_lines"] for r in results)
    all_funcs = [f for r in ok for f in r["functions"]]
    all_classes = [c for r in ok for c in r["classes"]]
    funcs_with_doc = sum(1 for f in all_funcs if f["has_docstring"])
    classes_with_doc = sum(1 for c in all_classes if c["has_docstring"])
    mods_with_doc = sum(1 for r in results if r["module_docstring"])

    # 内/外依赖图
    internal_edges = defaultdict(set)
    for r in ok:
        for dep in r["imports_internal"]:
            internal_edges[r["module"]].add(dep)

    external_counter = defaultdict(int)
    for r in ok:
        for dep in r["imports_external"]:
            external_counter[dep] += 1

    defect_counter = defaultdict(int)
    defect_samples = defaultdict(list)
    for r in results:
        for d in r["defects"]:
            defect_counter[d["kind"]] += 1
            defect_samples[d["kind"]].append({
                "file": r["path"], "lineno": d["lineno"],
                "detail": d["detail"], "severity": d["severity"],
            })

    summary = {
        "scan_root": ROOT,
        "n_files": len(results),
        "n_files_parsed": len(ok),
        "n_files_failed": len(bad),
        "total_lines": total_lines,
        "n_functions": len(all_funcs),
        "n_functions_with_docstring": funcs_with_doc,
        "docstring_coverage_functions_pct": round(100.0 * funcs_with_doc / len(all_funcs), 2) if all_funcs else 0.0,
        "n_classes": len(all_classes),
        "n_classes_with_docstring": classes_with_doc,
        "n_modules_with_docstring": mods_with_doc,
        "docstring_coverage_modules_pct": round(100.0 * mods_with_doc / len(results), 2) if results else 0.0,
        "long_functions_gt_100": sum(1 for f in all_funcs if f["length_lines"] > 100),
        "long_functions_gt_300": sum(1 for f in all_funcs if f["length_lines"] > 300),
        "top_external_packages": sorted(external_counter.items(), key=lambda x: -x[1])[:40],
        "defect_counts": dict(defect_counter),
        "internal_edges": {k: sorted(v) for k, v in internal_edges.items()},
        "files_failed": [{"file": r["path"], "error": r["parse_error"]} for r in bad],
    }

    # 精简版每文件索引（避免 JSON 过大）
    file_index = [{
        "path": r["path"],
        "module": r["module"],
        "n_lines": r["n_lines"],
        "n_classes": len(r["classes"]),
        "n_functions": len(r["functions"]),
        "module_docstring": r["module_docstring"],
        "imports_internal": sorted(set(r["imports_internal"])),
        "n_defects": len(r["defects"]),
        "parse_error": r["parse_error"],
    } for r in results]

    payload = {
        "summary": summary,
        "file_index": file_index,
        "defect_samples": {k: v for k, v in defect_samples.items()},
        "functions": [{
            "file": r["path"], "qualname": f["qualname"], "lineno": f["lineno"],
            "end_lineno": f["end_lineno"], "length_lines": f["length_lines"],
            "n_args": f["n_args"], "has_docstring": f["has_docstring"],
            "has_return_annotation": f["has_return_annotation"],
            "class": f["class"],
        } for r in ok for f in r["functions"]],
        "classes": [{
            "file": r["path"], "name": c["name"], "lineno": c["lineno"],
            "n_methods": c["n_methods"], "has_docstring": c["has_docstring"],
            "bases": c["bases"],
        } for r in ok for c in r["classes"]],
    }

    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, "static_analysis.json")
    with io.open(out, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=1)

    # 控制台摘要
    s = summary
    print("=== PL5 静态分析完成 ===")
    print("扫描文件数      : %d (解析成功 %d / 失败 %d)" % (s["n_files"], s["n_files_parsed"], s["n_files_failed"]))
    print("代码总行数      : %d" % s["total_lines"])
    print("函数总数        : %d (有 docstring %d, 覆盖率 %.2f%%)"
          % (s["n_functions"], s["n_functions_with_docstring"], s["docstring_coverage_functions_pct"]))
    print("类总数          : %d (有 docstring %d)" % (s["n_classes"], s["n_classes_with_docstring"]))
    print("模块 docstring  : %d/%d (%.2f%%)"
          % (s["n_modules_with_docstring"], s["n_files"], s["docstring_coverage_modules_pct"]))
    print("长函数 >100 行  : %d  (其中 >300 行: %d)" % (s["long_functions_gt_100"], s["long_functions_gt_300"]))
    print("\n缺陷统计:")
    for k, v in sorted(s["defect_counts"].items(), key=lambda x: -x[1]):
        print("  %-22s %d" % (k, v))
    print("\n输出: %s" % out)


if __name__ == "__main__":
    main()
