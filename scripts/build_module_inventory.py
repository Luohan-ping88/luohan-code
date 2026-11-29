"""PL5 模块清单与扇入盘点（审计 H9 配套，只读生成清单，不删除代码）。

输出:
  - deliverables/module_inventory.csv
  - deliverables/module_inventory_summary.json

分类依据: config/module_policy.yaml 的 production/experimental/archive_candidates。
"""

from __future__ import annotations

import ast
import csv
import json
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
POLICY = ROOT / "config" / "module_policy.yaml"
OUT_DIR = ROOT / "deliverables"
CSV_PATH = OUT_DIR / "module_inventory.csv"
SUMMARY_PATH = OUT_DIR / "module_inventory_summary.json"


def _module_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    name = ".".join(rel.parts)
    return name[:-9] if name.endswith(".__init__") else name


def _imports(tree: ast.AST, module_name: str, is_package: bool) -> set[str]:
    """解析绝对 + 相对导入，避免把包内相对引用误判为零扇入。"""
    deps: set[str] = set()
    parts = module_name.split(".")
    base = parts if is_package else parts[:-1]

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                trim = node.level - 1
                prefix = base[: len(base) - trim] if trim <= len(base) else []
                mod = ".".join(prefix + ([node.module] if node.module else []))
                if mod:
                    deps.add(mod)
                for alias in node.names:
                    deps.add(".".join(prefix + ([node.module] if node.module else []) + [alias.name]))
            elif node.module and node.module.startswith("src."):
                deps.add(node.module)
                # `from src.pkg import submodule` 也必须把 submodule 计入扇入；
                # 只加 pkg 会把真正的消费者漏掉（shadow_track_adapters 等）。
                for alias in node.names:
                    deps.add(f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("src."):
                    deps.add(alias.name)
    return deps


def _classify(module: str, policy: dict) -> str:
    for prefix in policy.get("archive_candidates") or []:
        if module == prefix or module.startswith(prefix + "."):
            return "archive"
    for prefix in policy.get("production_trees") or []:
        if module == prefix or module.startswith(prefix + "."):
            return "production"
    for prefix in policy.get("experimental_trees") or []:
        if module == prefix or module.startswith(prefix + "."):
            return "experimental"
    return "unclassified"


def main() -> int:
    policy = yaml.safe_load(POLICY.read_text(encoding="utf-8")) if POLICY.exists() else {}
    modules: dict[str, Path] = {}
    for p in SRC.rglob("*.py"):
        if "__pycache__" in p.parts or "_archive" in p.parts:
            continue
        modules[_module_name(p)] = p

    fanin: dict[str, int] = defaultdict(int)
    for name, path in modules.items():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="ignore"))
        except (SyntaxError, OSError):
            continue
        for dep in _imports(tree, name, path.name == "__init__.py"):
            if dep in modules and dep != name:
                fanin[dep] += 1

    rows = []
    counts: dict[str, int] = defaultdict(int)
    zero_by_class: dict[str, int] = defaultdict(int)
    for name in sorted(modules):
        cls = _classify(name, policy)
        zero = fanin.get(name, 0) == 0
        counts[cls] += 1
        if zero:
            zero_by_class[cls] += 1
        rows.append(
            {
                "module": name,
                "class": cls,
                "fan_in": fanin.get(name, 0),
                "zero_fanin": zero,
                "path": str(modules[name].relative_to(ROOT)),
            }
        )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with CSV_PATH.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else [])
        writer.writeheader()
        writer.writerows(rows)

    summary = {
        "schema": "pl5.module_inventory/1.0",
        "total": len(rows),
        "by_class": dict(counts),
        "zero_fanin_by_class": dict(zero_by_class),
        "zero_fanin_total": sum(1 for r in rows if r["zero_fanin"]),
        "csv": str(CSV_PATH.relative_to(ROOT)),
    }
    SUMMARY_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        "[module_inventory] total=%s zero_fanin=%s by_class=%s"
        % (summary["total"], summary["zero_fanin_total"], summary["by_class"])
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
