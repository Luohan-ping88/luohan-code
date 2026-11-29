# -*- coding: utf-8 -*-
"""从 static_analysis.json 提取架构视图（只读）。"""
import io
import json
import os
from collections import defaultdict, Counter

OUT_DIR = os.path.join(r"F:\PL5", "results", "architecture_audit_20260905")
data = json.load(io.open(os.path.join(OUT_DIR, "static_analysis.json"), encoding="utf-8"))

fidx = data["file_index"]
funcs = data["functions"]
classes = data["classes"]
summary = data["summary"]


def top_group(path):
    """返回二级/三级目录分组，如 src/core/features/engineer.py -> src/core/features"""
    parts = path.split("/")
    if parts[0] in ("src", "scripts", "monitor"):
        if len(parts) >= 3 and parts[0] == "src":
            return "/".join(parts[:3])
        return "/".join(parts[:2])
    return parts[0]


print("=" * 70)
print("1) 目录分组聚合（文件数 / 行数 / 函数数）")
print("=" * 70)
grp = defaultdict(lambda: {"files": 0, "lines": 0, "funcs": 0, "classes": 0})
for f in fidx:
    g = top_group(f["path"])
    grp[g]["files"] += 1
    grp[g]["lines"] += f["n_lines"]
    grp[g]["funcs"] += f["n_functions"]
    grp[g]["classes"] += f["n_classes"]
print("%-32s %6s %9s %7s %7s" % ("分组", "文件", "行数", "函数", "类"))
for g, v in sorted(grp.items(), key=lambda x: -x[1]["lines"])[:28]:
    print("%-32s %6d %9d %7d %7d" % (g, v["files"], v["lines"], v["funcs"], v["classes"]))

print()
print("=" * 70)
print("2) 被依赖最多的内部模块 TOP 25（核心枢纽 / 入度）")
print("=" * 70)
indeg = Counter()
for f in fidx:
    for dep in f["imports_internal"]:
        indeg[dep] += 1
for mod, n in indeg.most_common(25):
    print("%6d  %s" % (n, mod))

print()
print("=" * 70)
print("3) 依赖外部最多的项目模块 TOP 15（出度 / 扇出）")
print("=" * 70)
for f in sorted(fidx, key=lambda x: -len(x["imports_internal"]))[:15]:
    print("%3d 依赖  %s" % (len(f["imports_internal"]), f["module"]))

print()
print("=" * 70)
print("4) 最长函数 TOP 20")
print("=" * 70)
for fn in sorted(funcs, key=lambda x: -x["length_lines"])[:20]:
    print("%5d 行  %-58s %s:%d-%d" % (
        fn["length_lines"], fn["qualname"][:58], fn["file"], fn["lineno"], fn["end_lineno"]))

print()
print("=" * 70)
print("5) 缺陷密度最高文件 TOP 20（按缺陷数）")
print("=" * 70)
for f in sorted(fidx, key=lambda x: -x["n_defects"])[:20]:
    print("%4d 缺陷  %-60s (%d 行)" % (f["n_defects"], f["path"][:60], f["n_lines"]))

print()
print("=" * 70)
print("6) 函数 docstring 缺失最多文件 TOP 20（补全优先级）")
print("=" * 70)
nodoc = Counter()
totalf = Counter()
for fn in funcs:
    totalf[fn["file"]] += 1
    if not fn["has_docstring"]:
        nodoc[fn["file"]] += 1
rows = []
for f, miss in nodoc.items():
    rows.append((miss, totalf[f], f))
rows.sort(reverse=True)
for miss, tot, f in rows[:20]:
    pct = 100.0 * miss / tot if tot else 0
    print("缺 %4d / 共 %4d (%5.1f%%)  %s" % (miss, tot, pct, f))

print()
print("=" * 70)
print("7) 最大类 TOP 15（按方法数）")
print("=" * 70)
for c in sorted(classes, key=lambda x: -x["n_methods"])[:15]:
    print("%4d 方法  %-40s %s:%d  doc=%s" % (
        c["n_methods"], c["name"][:40], c["file"], c["lineno"], c["has_docstring"]))

print()
print("=" * 70)
print("8) 外部依赖包 TOP 30")
print("=" * 70)
for pkg, n in summary["top_external_packages"][:30]:
    print("%6d  %s" % (n, pkg))

print()
print("=" * 70)
print("9) 缺陷样本（每类前 6 条，带 file:line）")
print("=" * 70)
for kind, samples in data["defect_samples"].items():
    print("\n--- %s (共 %d) ---" % (kind, len(samples)))
    for s in samples[:6]:
        print("  %s:%d  [%s] %s" % (s["file"], s["lineno"], s["severity"], s["detail"][:70]))
