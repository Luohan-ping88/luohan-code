#!/usr/bin/env python3
"""CI gate: block NEW blind/broad `except` handlers.

两种模式：

1. **文件清单模式**（历史行为）：只扫 argv 传入的文件（通常是本次改动的文件），
   命中任何宽泛 handler 即失败。适合 pre-commit / PR 增量。
2. **全树棘轮模式**（``--check``，2026-12-24 接入 CI）：扫全树（src + monitor +
   scripts），与 ``broad_except_baseline.json`` 的总数比较，**只减不增**。
   为什么必须有这一档：文件清单模式在 CI 的 push 事件里拿不到可靠的 diff 基准，
   历史上从未真正接进流水线 —— 于是「宽泛 except 棘轮门」事实上不存在，基线
   从 1,343 一路涨到 1,845。棘轮模式与 ``big_file_gate`` 同构：新增一条就红。

A "broad/blind" handler is one that catches:
  - bare `except:`                       (also caught by flake8 E722)
  - `except Exception:` / `except BaseException:`
  - `except (A, Exception):`             (tuple containing a blind base)

Usage:
    # 增量（历史用法）
    python scripts/lint/check_no_new_broad_except.py $(git diff --name-only origin/main...HEAD)
    # CI 棘轮（只减不增）
    python scripts/lint/check_no_new_broad_except.py --check
    # 收敛后重算基线（必须与减少量一致，不得手工下调）
    python scripts/lint/check_no_new_broad_except.py --update-baseline
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

# Directories to never scan (third-party / generated / archive).
_SKIP_DIRS = {
    ".git", ".venv", "venv", ".dumate", ".tmp", ".trae", ".codebuddy",
    ".workbuddy", ".github", "_archive", "backups", "node_modules",
    "__pycache__",
}
# 2026-12-27：analyze_and_send.py 的永久豁免已删除。该文件原有 35 处宽泛 handler
# 已按「先加日志→再收窄类型→最后删豁免」收敛为 1 处（邮件发送最后兜底，已注明
# 保留理由与监控口径），现与全树同口径计数。
_SKIP_FILES: set[str] = set()

_BLIND_BASES = {"Exception", "BaseException"}


def _is_broad(node: ast.ExceptHandler) -> bool:
    t = node.type
    if t is None:
        return True  # bare except
    if isinstance(t, ast.Name) and t.id in _BLIND_BASES:
        return True
    if isinstance(t, ast.Tuple):
        return any(isinstance(e, ast.Name) and e.id in _BLIND_BASES for e in t.elts)
    return False


def scan_file(path: Path) -> list[tuple[int, str]]:
    findings: list[tuple[int, str]] = []
    try:
        src = path.read_text(encoding="utf-8", errors="ignore")
        tree = ast.parse(src)
    except (OSError, SyntaxError):
        return findings
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and _is_broad(node):
            findings.append((node.lineno, _handler_signature(node, src)))
    return findings


def _handler_signature(node: ast.ExceptHandler, src: str) -> str:
    if node.type is None:
        return "except:"
    try:
        seg = ast.get_source_segment(src, node) or ""
    except (TypeError, ValueError, IndexError):
        seg = ""
    if not seg:
        seg = ast.dump(node.type)
    head = seg.splitlines()[0] if seg else "except ..."
    return head[:80]


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


BASELINE = "scripts/lint/broad_except_baseline.json"
SCAN_ROOTS = ("src", "monitor", "scripts")


def _iter_py_files(root: Path, scan_roots=SCAN_ROOTS):
    for top in scan_roots:
        base = root / top
        if not base.is_dir():
            continue
        for p in base.rglob("*.py"):
            if set(p.parts) & _SKIP_DIRS:
                continue
            if p.name in _SKIP_FILES:
                continue
            yield p


def count_tree(root: Path | None = None) -> dict:
    """统计全树宽泛 handler 数量（按顶层目录分组），供棘轮比对。"""
    root = root or _repo_root()
    by_dir: dict[str, int] = {}
    total = 0
    for p in _iter_py_files(root):
        n = len(scan_file(p))
        if not n:
            continue
        top = p.relative_to(root).parts[0]
        by_dir[top] = by_dir.get(top, 0) + n
        total += n
    return {"total": total, "by_dir": by_dir}


def _load_baseline(root: Path) -> dict:
    p = root / BASELINE
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def run_ratchet(root: Path | None = None, update: bool = False) -> int:
    """全树棘轮：total 不得超过基线；``--update-baseline`` 重写基线。"""
    root = root or _repo_root()
    cur = count_tree(root)
    if update:
        payload = {
            **cur,
            "note": "宽泛 except 全树基线（只减不增）。减少后由 --update-baseline 重算。",
        }
        (root / BASELINE).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"OK: baseline updated -> total={cur['total']} {cur['by_dir']}")
        return 0

    base = _load_baseline(root)
    if not base:
        print(f"ERROR: 缺少基线 {BASELINE}（先跑 --update-baseline 固化当前值）")
        return 1
    limit = int(base.get("total", 0))
    if cur["total"] > limit:
        print(
            f"ERROR: 宽泛 except 总数回退：{cur['total']} > 基线 {limit}"
            f"（+{cur['total'] - limit}）"
        )
        for d, n in sorted(cur["by_dir"].items()):
            b = int((base.get("by_dir") or {}).get(d, 0))
            flag = "  <-- 增长" if n > b else ""
            print(f"  {d}: {n} (baseline {b}){flag}")
        print("修复：把新增的 `except Exception` 收窄到具体类型，或记日志后显式重新抛出。")
        return 1
    if cur["total"] < limit:
        print(
            f"OK: 宽泛 except {cur['total']} < 基线 {limit}"
            f"（已收敛 {limit - cur['total']}；跑 --update-baseline 固化）"
        )
        return 0
    print(f"OK: 宽泛 except 总数 {cur['total']} == 基线（无回退）")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--check", action="store_true", help="全树棘轮模式（CI）")
    ap.add_argument("--update-baseline", action="store_true", help="重算全树基线")
    args = ap.parse_args(argv[1:])

    if args.check or args.update_baseline:
        return run_ratchet(update=args.update_baseline)

    files = [a for a in args.files if a.strip()]
    if not files:
        print("OK: no files provided to scan (nothing to gate).")
        return 0

    offenders: list[tuple[str, int, str]] = []
    scanned = 0
    for raw in files:
        p = Path(raw)
        if not p.is_file() or p.suffix != ".py":
            continue
        if set(p.parts) & _SKIP_DIRS:
            continue
        if p.name in _SKIP_FILES:
            continue
        scanned += 1
        for lineno, sig in scan_file(p):
            offenders.append((str(p), lineno, sig))

    if offenders:
        print("ERROR: new broad/blind `except` handlers found (blocked by CI gate):")
        for f, ln, sig in offenders:
            print(f"  {f}:{ln}  {sig}")
        print(
            "\nFix: narrow to a specific exception (e.g. `except ValueError:`), "
            "or, if truly unrecoverable, log and explicitly re-raise."
        )
        print(
            "Existing 963 broad handlers are deferred (see "
            "results/code_style_audit_20260823.md); this gate blocks only NEW ones."
        )
        return 1

    print(f"OK: scanned {scanned} file(s), no new broad/blind except.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
