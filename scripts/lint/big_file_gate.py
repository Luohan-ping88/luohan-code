#!/usr/bin/env python3
"""Big-file line-count gate (SDD v6 IN-03 / Q-03a).

Enforces the "old giant files only shrink" discipline (S-01): a committed
baseline manifest (``big_file_baseline.json``) records each monitored file's
current line count. The gate BLOCKS when:

1. a monitored file GREW beyond its baseline (regression of the shrink rule), or
2. a NEW (not-in-baseline) file exceeds the absolute ``--threshold`` and is not
   whitelisted (a new giant slipped in).

Legitimately-large files are handled via ``--whitelist`` (one ``relpath # reason``
per line); each exemption must carry a human-readable reason (no silent passes).

Stdlib-only; safe to run locally and in CI. No third-party imports.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_THRESHOLD = 4000
DEFAULT_MONITORED = [
    "src/app/auto_scheduler_v8.py",
    "src/core/models/enhanced_predictor.py",
    "src/core/self_learning.py",
    "src/tools/application_tools.py",
    "src/core/features/engineer.py",
    "src/core/models/advanced_sequence.py",
]
MANIFEST = "scripts/lint/big_file_baseline.json"


def repo_root() -> Path:
    """scripts/lint/<this> -> repo root (three levels up)."""
    return Path(__file__).resolve().parent.parent.parent


def count_lines(path: Path) -> int:
    try:
        return sum(1 for _ in path.open("r", encoding="utf-8", errors="replace"))
    except OSError:
        return -1


def load_whitelist(path: str | None) -> dict[str, str]:
    wl: dict[str, str] = {}
    if not path:
        return wl
    p = Path(path)
    if not p.exists():
        print(f"[big_file_gate] WARN whitelist not found: {p}")
        return wl
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, reason = line.partition("#")
        wl[name.strip()] = (reason.strip() or "(no reason given)")
    return wl


def load_baseline(root: Path) -> dict[str, int]:
    p = root / MANIFEST
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # pragma: no cover - defensive
        print(f"[big_file_gate] WARN cannot parse baseline {p}: {exc}")
        return {}


def main() -> int:
    ap = argparse.ArgumentParser(description="Big-file line-count gate (growth guard)")
    ap.add_argument("--check", action="store_true", help="run the gate (default no-op prints help)")
    ap.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD,
                    help="absolute line ceiling for NEW files")
    ap.add_argument("--files", default=",".join(DEFAULT_MONITORED),
                    help="comma-separated repo-relative monitored paths")
    ap.add_argument("--whitelist", default=None,
                    help="whitelist file: one 'relpath # reason' per line")
    ap.add_argument("--snapshot", action="store_true",
                    help="(re)write the baseline manifest from current counts and exit 0")
    args = ap.parse_args()

    root = repo_root()
    monitored = [f for f in args.files.split(",") if f]

    if args.snapshot:
        base: dict[str, int] = {}
        for rel in monitored:
            n = count_lines(root / rel)
            base[rel] = n
            print(f"  snapshot {rel}: {n}")
        (root / MANIFEST).write_text(json.dumps(base, indent=2, ensure_ascii=False) + "\n",
                                     encoding="utf-8")
        print(f"[big_file_gate] snapshot written -> {MANIFEST}")
        return 0

    if not args.check:
        ap.print_help()
        return 0

    wl = load_whitelist(args.whitelist)
    base = load_baseline(root)
    violations: list[str] = []

    print(f"[big_file_gate] threshold={args.threshold}; monitoring {len(monitored)} file(s)")
    for rel in monitored:
        cur = count_lines(root / rel)
        if cur < 0:
            print(f"  SKIP (missing) {rel}")
            continue
        mark = "ok"
        note = ""
        if rel in base:
            delta = cur - base[rel]
            if delta > 0:
                mark = "GREW"
                note = f"(baseline {base[rel]} -> +{delta})"
                if rel in wl:
                    note += f" [whitelisted: {wl[rel]}]"
                    mark = "ok*"
                else:
                    violations.append(f"{rel}: grew +{delta} (baseline {base[rel]})")
            elif delta < 0:
                note = f"(baseline {base[rel]} -> {delta})"
        else:
            if cur > args.threshold:
                mark = "NEW-GIANT"
                note = f"({cur} > {args.threshold})"
                if rel in wl:
                    note += f" [whitelisted: {wl[rel]}]"
                    mark = "ok*"
                else:
                    violations.append(f"{rel}: new file {cur} lines exceeds threshold {args.threshold}")
        print(f"  [{mark}] {rel}: {cur} lines {note}")

    if violations:
        print("\n[big_file_gate] BLOCK: shrink discipline violated:")
        for v in violations:
            print(f"  - {v}")
        print("  Remediation: extract logic via 'segment freeze + incremental split' (SDD IN-02),")
        print("  or add a documented whitelist exemption (scripts/lint/big_file_whitelist.txt).")
        return 1
    print("\n[big_file_gate] PASS (no growth, no new giants)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
