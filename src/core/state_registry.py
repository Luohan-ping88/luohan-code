"""状态文件注册表加载与新鲜度巡检。

设计目的（对应审计 H4/H6/M4）：
  - 所有生产状态文件必须登记 owner / writers / readers / cadence / max_age_days；
  - 巡检只读，不修复、不写生产状态，唯一输出 logs/state_registry_check.json；
  - 任何“未登记、缺失、过期、只写不读”都显式列出，供 daily_check / OC 消费。

用法:
    python -m src.core.state_registry --check
    python -m src.core.state_registry --check --strict   # 有 stale/missing 时退出码 1
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "config" / "state_registry.yaml"
REPORT_PATH = ROOT / "logs" / "state_registry_check.json"
_TZ = timezone(timedelta(hours=8))


@dataclass
class StateEntry:
    name: str
    path: str
    owner: str = ""
    writers: list[str] = field(default_factory=list)
    readers: list[str] = field(default_factory=list)
    cadence: str = "unknown"
    max_age_days: float = 0.0
    atomic: bool = False
    mode: str = "observation"
    notes: str = ""
    allow_multi_writer: bool = False


def load_registry(path: Path | str = REGISTRY_PATH) -> list[StateEntry]:
    """加载并校验注册表结构；文件缺失/损坏返回空列表（fail-open，避免阻断巡检）。"""
    p = Path(path)
    if not p.exists():
        logger.warning(f"[state_registry] 注册表不存在: {p}")
        return []
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.error(f"[state_registry] 注册表解析失败: {exc!r}")
        return []

    output: list[StateEntry] = []
    seen: set[str] = set()
    for item in raw.get("states", []) or []:
        if not isinstance(item, dict) or not item.get("name") or not item.get("path"):
            logger.warning(f"[state_registry] 跳过非法条目: {item!r}")
            continue
        name = str(item["name"])
        if name in seen:
            logger.warning(f"[state_registry] 重复登记已忽略: {name}")
            continue
        seen.add(name)
        output.append(
            StateEntry(
                name=name,
                path=str(item["path"]),
                owner=str(item.get("owner", "")),
                writers=[str(x) for x in (item.get("writers") or [])],
                readers=[str(x) for x in (item.get("readers") or [])],
                cadence=str(item.get("cadence", "unknown")),
                max_age_days=float(item.get("max_age_days", 0) or 0),
                atomic=bool(item.get("atomic", False)),
                mode=str(item.get("mode", "observation")),
                notes=str(item.get("notes", "")),
                allow_multi_writer=bool(item.get("allow_multi_writer", False)),
            )
        )
    return output


def _resolve(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def load_monitoring_layers(path: Path | str = REGISTRY_PATH) -> dict[str, Any]:
    """读取注册表中的 ``monitoring_layers`` 段（监控职责边界声明）。

    该段把「哪一层负责什么、禁止做什么」从代码注释提升为机器可读契约，
    使新成员无需阅读实现即可判断某个监控点应归属何处。
    """
    p = Path(path)
    if not p.exists():
        return {}
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[state_registry] monitoring_layers 解析失败: {exc!r}")
        return {}
    layers = raw.get("monitoring_layers") or {}
    return layers if isinstance(layers, dict) else {}


def check_registry(
    registry_path: Path | str = REGISTRY_PATH,
    now: float | None = None,
) -> dict[str, Any]:
    """执行只读巡检，返回结构化结果并落盘 logs/state_registry_check.json。"""
    now = time.time() if now is None else now
    entries = load_registry(registry_path)
    missing: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    writer_only: list[dict[str, Any]] = []
    unreadable: list[dict[str, Any]] = []
    multi_writer: list[dict[str, Any]] = []
    ok = 0

    for e in entries:
        p = _resolve(e.path)
        if not p.exists():
            if e.mode != "archive":
                missing.append({"name": e.name, "path": e.path, "mode": e.mode})
            continue
        age_days = (now - p.stat().st_mtime) / 86400.0
        if not e.readers and e.mode != "archive":
            writer_only.append({"name": e.name, "path": e.path, "age_days": round(age_days, 2)})
        # 同一状态文件只允许一个写者模块；确需多写者须显式 allow_multi_writer
        unique_writers = {w for w in e.writers if w}
        if len(unique_writers) > 1 and not e.allow_multi_writer and e.mode != "archive":
            multi_writer.append(
                {"name": e.name, "path": e.path, "writers": sorted(unique_writers)}
            )
        if e.mode != "archive" and e.max_age_days > 0 and age_days > e.max_age_days:
            stale.append(
                {
                    "name": e.name,
                    "path": e.path,
                    "age_days": round(age_days, 2),
                    "max_age_days": e.max_age_days,
                    "mode": e.mode,
                }
            )
            continue
        ok += 1

    layers = load_monitoring_layers(registry_path)
    layer_missing = [
        {"layer": name, "owner_dir": str((spec or {}).get("owner_dir") or "")}
        for name, spec in layers.items()
        if not str((spec or {}).get("owner_dir") or "")
        or not (ROOT / str(spec.get("owner_dir") or "")).is_dir()
    ]

    report = {
        "schema": "pl5.state_registry_check/1.0",
        "generated_at": datetime.now(_TZ).isoformat(),
        "registry_path": str(Path(registry_path)),
        "total": len(entries),
        "ok": ok,
        "missing": missing,
        "stale": stale,
        "writer_only": writer_only,
        "multi_writer": multi_writer,
        "monitoring_layers": {
            "declared": sorted(layers.keys()),
            "missing": layer_missing,
        },
        "unreadable": unreadable,
        "summary": {
            "missing_count": len(missing),
            "stale_count": len(stale),
            "writer_only_count": len(writer_only),
            "multi_writer_count": len(multi_writer),
            "layer_missing_count": len(layer_missing),
        },
    }
    try:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(REPORT_PATH, report, indent=2)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[state_registry] 巡检报告落盘失败(非阻断): {exc!r}")
    return report


def _print_report(report: dict[str, Any]) -> None:
    summary = report.get("summary", {})
    print(
        "[state_registry] total=%s ok=%s missing=%s stale=%s writer_only=%s "
        "multi_writer=%s layer_missing=%s"
        % (
            report["total"],
            report["ok"],
            len(report["missing"]),
            len(report["stale"]),
            len(report["writer_only"]),
            summary.get("multi_writer_count", 0),
            summary.get("layer_missing_count", 0),
        )
    )
    for row in report["missing"]:
        print(f"  MISSING  {row['name']:<34} {row['path']}")
    for row in report["stale"]:
        print(
            f"  STALE    {row['name']:<34} {row['age_days']}d > {row['max_age_days']}d  "
            f"({row['path']})"
        )
    for row in report["writer_only"]:
        print(f"  WRITE-ONLY {row['name']:<32} {row['path']}")
    for row in report.get("multi_writer", []):
        print(f"  MULTI-WRITER {row['name']:<30} {row['writers']}")
    for row in report.get("monitoring_layers", {}).get("missing", []):
        print(f"  LAYER-MISSING {row['layer']:<28} {row['owner_dir']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 状态注册表巡检")
    parser.add_argument("--check", action="store_true", help="执行巡检并打印摘要")
    parser.add_argument("--strict", action="store_true", help="存在 missing/stale 时返回 1")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = parser.parse_args(argv)

    report = check_registry()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_report(report)
    if args.strict and (
        report["missing"]
        or report["stale"]
        or report.get("multi_writer")
        or report.get("monitoring_layers", {}).get("missing")
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
