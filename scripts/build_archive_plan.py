"""零扇入模块归档确认清单（只读分析，不移动/不删除任何文件）。

输入:
  - deliverables/module_inventory.csv（build_module_inventory.py 产物）
  - config/module_policy.yaml
输出:
  - deliverables/module_archive_plan.csv
  - deliverables/module_archive_summary.json

判定原则（保守）:
  * 包 __init__.py / 显式 __main__ 入口 / 计划任务引用 → 保留；
  * 测试引用 / 运行时字符串引用 → 保留（可能是动态 import）；
  * 无任何引用且不在策略 archive_candidates → 归档候选；
  * 在策略 archive_candidates 且无引用 → 优先归档。
"""

from __future__ import annotations

import ast
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "deliverables" / "module_inventory.csv"
POLICY = ROOT / "config" / "module_policy.yaml"
OVERRIDES = ROOT / "config" / "module_archive_overrides.yaml"
PLAN_CSV = ROOT / "deliverables" / "module_archive_plan.csv"
SUMMARY_JSON = ROOT / "deliverables" / "module_archive_summary.json"

_SCAN_DIRS = {"src", "scripts", "monitor", "tests", "config", "health"}
_TEXT_SUFFIXES = {".py", ".ps1", ".json", ".yaml", ".yml", ".txt"}
_EXCLUDE_DIRS = {"__pycache__", "_archive", "venv", "venv_tf"}


def _iter_text_files() -> list[Path]:
    """只扫描代码/测试/配置相关目录，避免把文档/前端大文件纳入 65×N 文本搜索。"""
    out: list[Path] = []
    for p in ROOT.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in _TEXT_SUFFIXES:
            continue
        rel = p.relative_to(ROOT)
        if len(rel.parts) == 1:
            # 根目录只看脚本/配置，不看大文档
            if p.suffix.lower() not in {".py", ".ps1", ".json", ".yaml", ".yml"}:
                continue
        elif rel.parts[0] not in _SCAN_DIRS:
            continue
        if any(part in _EXCLUDE_DIRS for part in rel.parts):
            continue
        out.append(p)
    return out


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _is_entrypoint(path: Path, text: str) -> bool:
    return bool(re.search(r'if\s+__name__\s*==\s*["\']__main__["\']', text))


def main() -> int:
    policy = yaml.safe_load(POLICY.read_text(encoding="utf-8")) if POLICY.exists() else {}
    overrides = yaml.safe_load(OVERRIDES.read_text(encoding="utf-8")) if OVERRIDES.exists() else {}
    archive_override = {str(x.get("module")): x for x in (overrides.get("archive") or [])}
    keep_override = {str(x.get("module")): x for x in (overrides.get("keep") or [])}
    archive_preferred = set(policy.get("archive_candidates") or [])

    rows = list(csv.DictReader(INVENTORY.open(encoding="utf-8-sig")))
    zero = [r for r in rows if r.get("zero_fanin") == "True"]

    corpus: list[tuple[Path, str]] = []
    for p in _iter_text_files():
        if p in {INVENTORY, PLAN_CSV, SUMMARY_JSON}:
            continue
        if p.name in {"build_module_inventory.py", "build_archive_plan.py"}:
            continue
        corpus.append((p, _read(p)))

    scheduled_text = _read(ROOT / "scripts" / "create_scheduled_tasks.ps1")
    plan_rows = []
    counts: dict[str, int] = defaultdict(int)

    for row in zero:
        module = row["module"]
        path = ROOT / row["path"]
        own_text = _read(path)
        is_pkg = path.name == "__init__.py"
        entrypoint = _is_entrypoint(path, own_text) or module == "src.app.auto_scheduler_v8"
        leaf = module.split(".")[-1]
        dotted = module

        test_refs: list[str] = []
        runtime_refs: list[str] = []
        doc_refs: list[str] = []
        for p, text in corpus:
            if p == path:
                continue
            rel = str(p.relative_to(ROOT))
            hit = dotted in text
            if not hit and not is_pkg and len(leaf) >= 6:
                # 叶子名只对较长标识符做文本匹配，降低 schema/memory 等通用词误报。
                hit = bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(leaf)}(?![A-Za-z0-9_])", text))
            if not hit:
                continue
            if rel.startswith("tests" + "/") or rel.startswith("tests" + "\\"):
                test_refs.append(rel)
            elif rel.endswith(".md"):
                doc_refs.append(rel)
            else:
                runtime_refs.append(rel)

        scheduled_ref = module in scheduled_text or leaf in scheduled_text

        if module in keep_override:
            rec, reason = "keep_override", str(keep_override[module].get("reason") or "人工确认保留")
        elif (
            module in archive_override
            and (not test_refs or bool(archive_override[module].get("force")))
        ):
            rec, reason = "archive_preferred", str(
                archive_override[module].get("reason") or "人工确认可归档"
            )
        elif entrypoint:
            rec, reason = "keep_entrypoint", "显式 __main__/计划任务入口"
        elif is_pkg:
            rec, reason = "keep_package", "包 __init__.py，删除会破坏导入"
        elif test_refs:
            rec, reason = "keep_test_referenced", "测试仍引用"
        elif runtime_refs or scheduled_ref:
            rec, reason = "keep_runtime_referenced", "运行时/计划任务仍有字符串引用（可能是动态导入）"
        elif module in archive_preferred:
            rec, reason = "archive_preferred", "策略已列为重复实现，且无测试/运行时引用"
        else:
            rec, reason = "archive_candidate", "无静态/字符串/测试引用，非入口"
        counts[rec] += 1

        plan_rows.append(
            {
                "module": module,
                "path": row["path"],
                "class": row["class"],
                "is_package": is_pkg,
                "is_entrypoint": entrypoint,
                "test_refs": len(test_refs),
                "runtime_refs": len(runtime_refs),
                "doc_refs": len(doc_refs),
                "recommendation": rec,
                "reason": reason,
                "tests_to_archive": ";".join(
                    archive_override.get(module, {}).get("tests") or []
                ),
                "evidence": ";".join((test_refs + runtime_refs + doc_refs)[:4]),
            }
        )

    PLAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    with PLAN_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(plan_rows[0].keys()) if plan_rows else [])
        writer.writeheader()
        writer.writerows(plan_rows)

    summary = {
        "schema": "pl5.module_archive_plan/1.0",
        "total_zero_fanin": len(plan_rows),
        "by_recommendation": dict(counts),
        "archive_candidates": [r["module"] for r in plan_rows if r["recommendation"] == "archive_candidate"],
        "archive_preferred": [r["module"] for r in plan_rows if r["recommendation"] == "archive_preferred"],
        "csv": str(PLAN_CSV.relative_to(ROOT)),
        "apply": False,
        "note": "只读确认清单；执行归档需人工确认后运行 archive_zero_fanin.py --apply。",
    }
    SUMMARY_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        "[archive_plan] zero_fanin=%s archive_candidate=%s archive_preferred=%s keep=%s"
        % (
            summary["total_zero_fanin"],
            len(summary["archive_candidates"]),
            len(summary["archive_preferred"]),
            summary["total_zero_fanin"] - len(summary["archive_candidates"]) - len(summary["archive_preferred"]),
        )
    )
    for rec in ("archive_preferred", "archive_candidate"):
        print(f"  {rec}:")
        for r in plan_rows:
            if r["recommendation"] == rec:
                print(f"    {r['module']}  ({r['path']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
