#!/usr/bin/env python3
"""CI gate (Step 2 of code-style hardening): block NEW blind/broad `except`.

Scans only the files passed as argv (typically the files changed in a PR/push).
It does NOT scan the whole tree, so the ~963 pre-existing broad `except`
handlers documented in results/code_style_audit_20260823.md are intentionally
deferred and do not block CI. This gates *future* regressions only.

A "broad/blind" handler is one that catches:
  - bare `except:`                       (also caught by flake8 E722)
  - `except Exception:` / `except BaseException:`
  - `except (A, Exception):`             (tuple containing a blind base)

Exit code 1 (fail) if any such handler is found in the scanned files.

Usage (CI):
    python scripts/lint/check_no_new_broad_except.py $(git diff --name-only origin/main...HEAD)
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

# Directories to never scan (third-party / generated / archive).
_SKIP_DIRS = {
    ".git", ".venv", "venv", ".dumate", ".tmp", ".trae", ".codebuddy",
    ".workbuddy", ".github", "_archive", "backups", "node_modules",
    "__pycache__",
}
# Files explicitly exempted from the gate (F-06: leave email chain untouched).
_SKIP_FILES = {"analyze_and_send.py"}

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


def main(argv: list[str]) -> int:
    files = [a for a in argv[1:] if a.strip()]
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
