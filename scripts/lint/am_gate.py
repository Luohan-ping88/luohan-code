#!/usr/bin/env python3
"""AM half-commit gate (SDD v6 IN-03 / G-01).

Detects the "half-committed" working state where a file is staged AND also
modified in the working tree (git status codes ``AM`` / ``MM``). This breaks the
"commit == snapshot" semantic (IN-01(b)) and must be blocked before merge.

Detection: a file is flagged when its ``git status --short`` code has length 2
and the SECOND character is not a space — i.e. staged (first char A/M/D/R)
plus a working-tree modification (second char).

Stdlib-only. No third-party imports.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def git_status_short(root: Path) -> list[str]:
    r = subprocess.run(
        ["git", "-C", str(root), "status", "--short"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        print(f"[am_gate] ERROR git status failed: {r.stderr.strip()}")
        sys.exit(2)
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def find_half_committed(lines: list[str]) -> list[tuple[str, str]]:
    """Return [(relpath, code)] for AM/MM-style entries.

    A half-commit means the file is STAGED (position 0 is a staged indicator
    A/M/D/R/C) AND also modified in the working tree (position 1 is a
    modification indicator M/D/R/C). Pure unstaged edits (`` M``) and untracked
    files (``??``) are NOT half-commits and must not be flagged.
    """
    hits: list[tuple[str, str]] = []
    for ln in lines:
        code = ln[:2]
        if len(code) == 2 and code[0] not in (" ", "?") and code[1] != " ":
            hits.append((ln[3:].strip(), code))
    return hits


def main() -> int:
    ap = argparse.ArgumentParser(description="AM half-commit gate")
    ap.add_argument("--check", action="store_true", help="run the gate")
    args = ap.parse_args()
    if not args.check:
        ap.print_help()
        return 0

    root = repo_root()
    lines = git_status_short(root)
    hits = find_half_committed(lines)

    print(f"[am_gate] scanned {len(lines)} status line(s)")
    if not hits:
        print("[am_gate] PASS (no AM/MM half-commit state)")
        return 0

    print("[am_gate] BLOCK: half-committed (staged + working-tree modified) files found:")
    for path, code in hits:
        print(f"  - {path} [{code}]")
    print("  Remediation: `git add <path>` to include the working-tree change in the")
    print("  staged snapshot, or `git restore --staged <path>` to unstage before editing.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
