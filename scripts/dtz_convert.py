"""DTZ 时区感知转换工具（Phase 3 / 方案 A：非热路径）。

将 datetime 无时区调用统一替换为时区感知写法，消除 ruff DTZ 告警，且保持
"naive=东八区"业务语义（D-03）。

替换规则（语义精确，内部调用本身即带 tz，ruff 不再告警）：
- datetime.now()            -> now_utc8()                              (+08:00)
- datetime.utcnow()         -> datetime.now(timezone.utc)             (UTC，保留 UTC 语义)
- datetime.fromtimestamp(x) -> datetime.fromtimestamp(x, tz=ZoneInfo("Asia/Shanghai")) (+08:00)
- datetime.strptime(s, f)   -> parse_iso_aware(s, fmt=f)               (+08:00)

注入 import：
- now/strptime  -> from src.core.utils.time_utils import now_utc8, parse_iso_aware
- utcnow        -> from datetime import timezone
- fromtimestamp -> from zoneinfo import ZoneInfo

仅处理命令行传入清单中的文件。默认 preview（打印改动与样例，不写盘）；--apply 才改写。
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path

# Low-level modules that must NEVER receive the `from src.core.utils.time_utils
# import ...` injection: time_utils.py *defines* now_utc8/parse_iso_aware (self-
# import => recursion + circular import); logger.py is imported by
# src/core/utils/__init__.py, so importing time_utils from it creates a circular
# import. Both are handled with self-contained tz-aware forms instead.
_DTZ_SKIP_MODULES = {"time_utils.py", "logger.py"}

NL = chr(10)
CR = chr(13)


def find_dt_calls(tree: ast.Module):
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not isinstance(f, ast.Attribute):
            continue
        if f.attr not in ("now", "utcnow", "fromtimestamp", "strptime"):
            continue
        v = f.value
        ok = (isinstance(v, ast.Name) and v.id == "datetime") or (
            isinstance(v, ast.Attribute) and v.attr == "datetime"
            and isinstance(v.value, ast.Name) and v.value.id == "datetime"
        )
        if ok:
            out.append(node)
    return out


def seg(source: str, node: ast.AST) -> str:
    return ast.get_source_segment(source, node) or ""


def char_offset(source: str, lineno: int, col: int) -> int:
    # ast col_offset / end_col_offset are UTF-8 BYTE offsets (CPython). The source
    # string is character-indexed, so accumulate BYTE lengths of preceding lines.
    lines = source.splitlines(keepends=True)
    off = 0
    for i in range(lineno - 1):
        off += len(lines[i].encode("utf-8"))
    return off + col


def build_replacement(node: ast.Call, source: str) -> str:
    attr = node.func.attr  # type: ignore[attr-defined]
    if attr == "now":
        return "now_utc8()"
    if attr == "utcnow":
        return "datetime.now(timezone.utc)"
    if attr == "fromtimestamp":
        args = ", ".join(seg(source, a) for a in node.args)
        return f'datetime.fromtimestamp({args}, tz=ZoneInfo("Asia/Shanghai"))'
    if attr == "strptime":
        a = node.args
        s0 = seg(source, a[0])
        s1 = seg(source, a[1]) if len(a) > 1 else '""'
        return f"parse_iso_aware({s0}, fmt={s1})"
    return seg(source, node)


def inject_import(src: str, imp: str, tree: ast.Module) -> str:
    lines = src.splitlines(keepends=True)
    ins = 0
    for i, ln in enumerate(lines):
        if ln.strip().startswith("from __future__ import"):
            ins = i + 1
    doc = ast.get_docstring(tree)
    if doc:
        first = tree.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            ins = max(ins, first.end_lineno)
    ins = min(len(lines), ins)
    lines.insert(ins, imp)
    return "".join(lines)


def convert_file(path: str, apply: bool):
    had_bom = Path(path).read_bytes()[:3] == bytes([239,187,191])
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        source = fh.read()
    nl = CR + NL if CR + NL in source else NL
    if os.path.basename(path) in _DTZ_SKIP_MODULES:
        return {"file": path, "changes": 0, "skipped": f"skip low-level module {os.path.basename(path)}"}
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return {"file": path, "error": f"SyntaxError: {e}", "changes": 0}

    calls = find_dt_calls(tree)
    if not calls:
        return {"file": path, "changes": 0}

    src_bytes = source.encode("utf-8")
    edits = []
    samples = []
    need = {"timeutils": False, "timezone": False, "zoneinfo": False}
    for node in calls:
        attr = node.func.attr  # type: ignore[attr-defined]
        if attr == "now" or attr == "strptime":
            need["timeutils"] = True
        elif attr == "utcnow":
            need["timezone"] = True
        elif attr == "fromtimestamp":
            need["zoneinfo"] = True
        start = char_offset(source, node.lineno, node.col_offset)
        end = char_offset(source, node.end_lineno, node.end_col_offset)
        rep = build_replacement(node, source)
        edits.append((start, end, rep.encode("utf-8")))
        if len(samples) < 3:
            samples.append((seg(source, node), rep))

    edits.sort(key=lambda e: e[0], reverse=True)
    new_bytes = src_bytes
    for start, end, rep in edits:
        new_bytes = new_bytes[:start] + rep + new_bytes[end:]
    new = new_bytes.decode("utf-8")

    if need["timeutils"] and "from src.core.utils.time_utils import" not in new:
        new = inject_import(new, "from src.core.utils.time_utils import now_utc8, parse_iso_aware\n", tree)
    if need["timezone"] and "from datetime import timezone" not in new:
        new = inject_import(new, "from datetime import timezone\n", tree)
    if need["zoneinfo"] and "from zoneinfo import ZoneInfo" not in new:
        new = inject_import(new, "from zoneinfo import ZoneInfo\n", tree)

    if nl == CR + NL:
        new = new.replace(CR + NL, NL).replace(NL, CR + NL)
    if apply:
        with open(path, "w", encoding=("utf-8-sig" if had_bom else "utf-8"), newline="") as fh:
            fh.write(new)
    return {"file": path, "changes": len(edits), "samples": samples, "preview_only": not apply}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("jsonlist")
    args = ap.parse_args()
    with open(args.jsonlist, encoding="utf-8") as fh:
        sites = json.load(fh)
    files = sorted({s["filename"] for s in sites})
    total = 0
    report = []
    for f in files:
        r = convert_file(f, args.apply)
        if r.get("changes"):
            total += r["changes"]
            report.append(r)
    if args.apply:
        print(f"APPLIED: {len(report)} files, {total} DTZ sites converted.")
    else:
        print(f"PREVIEW: {len(report)} files would change, {total} DTZ sites.")
        for r in report[:50]:
            print(f"  {r['file']}  ({r['changes']})")
            for o, n in r.get("samples", []):
                print(f"      - {o!r}  ->  {n!r}")


if __name__ == "__main__":
    main()
