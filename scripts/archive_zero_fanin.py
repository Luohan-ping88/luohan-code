"""零扇入模块归档执行器（默认 dry-run）。

前置:
  - 先运行 scripts/build_module_inventory.py
  - 再运行 scripts/build_archive_plan.py，人工确认 deliverables/module_archive_plan.csv

只归档 recommendation in {archive_candidate, archive_preferred} 的模块；
移动目标: _archive/auto_<date>/<原相对路径>，并写 manifest 便于回滚。

用法:
  python scripts/archive_zero_fanin.py            # dry-run
  python scripts/archive_zero_fanin.py --apply    # 真正移动
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "deliverables" / "module_archive_plan.csv"
OVERRIDES = ROOT / "config" / "module_archive_overrides.yaml"
MANIFEST = ROOT / "deliverables" / "module_archive_manifest.json"
_TZ = timezone(timedelta(hours=8))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="零扇入模块归档（默认 dry-run）")
    parser.add_argument("--apply", action="store_true", help="真正移动文件；默认只打印")
    parser.add_argument("--date-tag", default=datetime.now(_TZ).strftime("%Y%m%d"))
    args = parser.parse_args(argv)

    if not PLAN.exists():
        print(f"[archive] 缺少计划文件: {PLAN}")
        return 2

    rows = [
        r
        for r in csv.DictReader(PLAN.open(encoding="utf-8-sig"))
        if r.get("recommendation") in {"archive_candidate", "archive_preferred"}
    ]
    if not rows:
        print("[archive] 当前计划没有 archive_candidate/archive_preferred，无需操作")
        return 0

    target_root = ROOT / "_archive" / f"auto_{args.date_tag}"
    overrides = yaml.safe_load(OVERRIDES.read_text(encoding="utf-8")) if OVERRIDES.exists() else {}
    tests_by_module = {
        str(x.get("module")): [str(t) for t in (x.get("tests") or [])]
        for x in (overrides.get("archive") or [])
    }
    existing_entries: list[dict] = []
    if MANIFEST.exists():
        try:
            _old = json.loads(MANIFEST.read_text(encoding="utf-8"))
            existing_entries = list(_old.get("entries") or [])
        except Exception:
            existing_entries = []

    def _entry_key(e: dict) -> str:
        """测试条目与模块条目的 module 字段相同，必须用 kind+source 区分，避免互相覆盖。"""
        return f"test:{e.get('source')}" if e.get("kind") == "test" else str(e.get("module"))

    merged = {_entry_key(e): e for e in existing_entries if e.get("module")}
    manifest: list[dict] = []
    for row in rows:
        src = ROOT / row["path"]
        if not src.exists():
            print(f"[archive] SKIP missing: {row['path']}")
            continue
        rel = Path(row["path"])
        dst = target_root / rel
        digest = _sha256(src)
        print(
            f"[archive] {'MOVE' if args.apply else 'DRY'} {row['module']} "
            f"-> {dst.relative_to(ROOT)}"
        )
        if args.apply:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                print(f"[archive] SKIP target exists: {dst}")
                continue
            shutil.move(str(src), str(dst))
            merged[row["module"]] = {
                "module": row["module"],
                "kind": "module",
                "source": row["path"],
                "target": str(dst.relative_to(ROOT)),
                "sha256": digest,
                "moved_at": datetime.now(_TZ).isoformat(),
            }
            # 专用测试随模块退役（归档，不删除）
            for test_rel in tests_by_module.get(row["module"], []):
                test_src = ROOT / test_rel
                if not test_src.exists():
                    print(f"[archive] SKIP missing test: {test_rel}")
                    continue
                test_dst = target_root / test_rel
                test_digest = _sha256(test_src)
                test_dst.parent.mkdir(parents=True, exist_ok=True)
                if test_dst.exists():
                    print(f"[archive] SKIP target test exists: {test_dst}")
                    continue
                shutil.move(str(test_src), str(test_dst))
                key = f"test:{test_rel}"
                merged[key] = {
                    "module": row["module"],
                    "kind": "test",
                    "source": test_rel,
                    "target": str(test_dst.relative_to(ROOT)),
                    "sha256": test_digest,
                    "moved_at": datetime.now(_TZ).isoformat(),
                }
                print(f"[archive] MOVE test {test_rel} -> {test_dst.relative_to(ROOT)}")

    if args.apply:
        manifest = list(merged.values())
        MANIFEST.write_text(
            json.dumps(
                {
                    "schema": "pl5.module_archive_manifest/1.0",
                    "date_tag": args.date_tag,
                    "entries": manifest,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"[archive] moved={len(manifest)} manifest={MANIFEST.relative_to(ROOT)}")
    else:
        print("[archive] dry-run only; use --apply to move")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
