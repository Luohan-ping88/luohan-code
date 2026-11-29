# -*- coding: utf-8 -*-
"""Δ-head 取向特征影子对账脚本（只读，P1）。

用途（PRD R4/P1：供审核确认员做影子权重晋升评估，不做任何写盘）：
1. 逐期完整性核对：扫描 logs/shadow/orientation_head/orientation_head_*.jsonl，
   校验 schema/orientation_head_shadow.v1 必需字段、features_flat 120 维、
   applied=false（C2 锚点）、p_base/delta/delta_top8 形状合法性；
2. Δ 分布 vs 理论均值 0：逐位置描述性统计（均值/标准差/max|Δ|），i.i.d.
   零假设仅作参照（M1），未达准入门 ≠ 证伪（M2）；
3. 写盘失败计数：读影子目录 state.json 的 write_failures / n_updates。

退出码：0=无结构性违规（含无影子文件）；1=存在结构性违规（缺字段/形状
不符/applied≠False/JSON 解析失败）。用法::

    python scripts/shadow_orientation_head_report.py [--dir logs/shadow/orientation_head]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.logger import get_logger  # noqa: E402

logger = get_logger(__name__)

DEFAULT_SHADOW_DIR = ROOT / "logs" / "shadow" / "orientation_head"
SCHEMA_VERSION = "orientation_head_shadow.v1"
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10
FEAT_DIM = 120

REQUIRED_KEYS = (
    "schema", "period", "ts", "n_hist", "features", "features_flat",
    "p_base", "delta", "delta_top8", "applied", "insufficient",
    "config", "degraded", "degrade_reason",
)


def _check_record(rec: dict[str, Any], line_no: int, source: Path) -> list[str]:
    """单条影子记录结构校验，返回违规描述列表（空 = 通过）。"""
    issues: list[str] = []
    where = f"{source.name}:{line_no}"
    for key in REQUIRED_KEYS:
        if key not in rec:
            issues.append(f"{where} 缺少必需字段 {key}")
    if rec.get("schema") != SCHEMA_VERSION:
        issues.append(f"{where} schema={rec.get('schema')!r} != {SCHEMA_VERSION!r}")
    if rec.get("applied") is not False:
        issues.append(f"{where} applied={rec.get('applied')!r} != False（C2 锚点被破坏）")
    flat = rec.get("features_flat")
    if not isinstance(flat, list) or len(flat) != FEAT_DIM:
        issues.append(
            f"{where} features_flat 长度 {len(flat) if isinstance(flat, list) else type(flat).__name__} != {FEAT_DIM}"
        )
    for key, width in (("p_base", N_DIGITS), ("delta", N_DIGITS)):
        block = rec.get(key)
        if not isinstance(block, dict):
            issues.append(f"{where} {key} 不是 dict")
            continue
        for pos in POSITIONS:
            row = block.get(pos)
            if not isinstance(row, list) or len(row) != width:
                issues.append(f"{where} {key}.{pos} 形状非法（应为 {width} 个数）")
    top8 = rec.get("delta_top8")
    if not isinstance(top8, dict):
        issues.append(f"{where} delta_top8 不是 dict")
    else:
        for pos in POSITIONS:
            row = top8.get(pos)
            if not isinstance(row, list) or len(row) != 8 or len(set(row)) != 8:
                issues.append(f"{where} delta_top8.{pos} 应为 8 个互不重复数字")
            elif not all(isinstance(d, int) and 0 <= d < N_DIGITS for d in row):
                issues.append(f"{where} delta_top8.{pos} 含非法数字")
    return issues


def _delta_stats(records: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """逐位置 Δ 描述性统计（vs 理论均值 0，仅描述不作门控）。"""
    stats: dict[str, dict[str, float]] = {}
    for pi, pos in enumerate(POSITIONS):
        vals = [
            float(rec["delta"][pos][d])
            for rec in records
            for d in range(N_DIGITS)
        ]
        if not vals:
            stats[pos] = {"n": 0.0}
            continue
        arr = np_like(vals)
        stats[pos] = {
            "n": float(len(vals)),
            "mean": float(arr["mean"]),
            "std": float(arr["std"]),
            "min": float(arr["min"]),
            "max": float(arr["max"]),
            "max_abs": float(arr["max_abs"]),
        }
    return stats


def np_like(vals: list[float]) -> dict[str, float]:
    """纯标准库描述统计（避免脚本依赖 numpy import 失败环境）。"""
    n = len(vals)
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / n
    return {
        "mean": mean,
        "std": var ** 0.5,
        "min": min(vals),
        "max": max(vals),
        "max_abs": max(abs(v) for v in vals),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Δ-head 取向影子对账（只读）")
    parser.add_argument(
        "--dir",
        default=str(DEFAULT_SHADOW_DIR),
        help="影子目录（默认 logs/shadow/orientation_head）",
    )
    args = parser.parse_args(argv)
    shadow_dir = Path(args.dir)

    lines: list[str] = []
    lines.append(f"[orientation_head 对账] 影子目录: {shadow_dir}")

    # ── 逐期完整性 ──────────────────────────────────────────────────────
    files = sorted(shadow_dir.glob("orientation_head_*.jsonl")) if shadow_dir.exists() else []
    records: list[dict[str, Any]] = []
    issues: list[str] = []
    total_lines = 0
    for f in files:
        try:
            content = f.read_text(encoding="utf-8").splitlines()
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            issues.append(f"{f.name} 读取失败: {exc}")
            continue
        for i, raw in enumerate(content, start=1):
            if not raw.strip():
                continue
            total_lines += 1
            try:
                rec = json.loads(raw)
            except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
                issues.append(f"{f.name}:{i} JSON 解析失败: {exc}")
                continue
            issues.extend(_check_record(rec, i, f))
            records.append(rec)

    lines.append(
        f"逐期完整性: 文件 {len(files)} 个 / 记录 {len(records)} 条"
        + (f"（解析行 {total_lines}）" if total_lines else "")
    )
    periods = [str(r.get("period", "")) for r in records]
    dup = len(periods) - len(set(periods))
    if dup:
        issues.append(f"存在 {dup} 条重复期号记录（逐期完整性可疑）")
    empty = [str(r.get("period", "?")) for r in records if r.get("insufficient")]
    if empty:
        lines.append(f"insufficient=true 期（窗口缺数，share/z 为 null）: {empty[:10]}")

    # ── Δ 分布 vs 理论均值 0（描述性，M1/M2 措辞）────────────────────────
    if records:
        stats = _delta_stats(records)
        lines.append("Δ 分布（理论均值 0 = i.i.d. 零假设参照；未达准入门 ≠ 证伪）:")
        for pos, st in stats.items():
            if st.get("n", 0) == 0:
                lines.append(f"  {pos}: 无样本")
                continue
            lines.append(
                f"  {pos}: n={int(st['n'])} mean={st['mean']:+.6f} "
                f"std={st['std']:.6f} range=[{st['min']:+.4f}, {st['max']:+.4f}] "
                f"max|Δ|={st['max_abs']:.6f}"
            )
    else:
        lines.append("Δ 分布: 无影子记录（enabled=false 或影子尚未运行）")

    # ── 写盘失败计数 ────────────────────────────────────────────────────
    state_path = shadow_dir / "state.json" if shadow_dir.exists() else None
    if state_path is not None and state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            lines.append(
                f"学习器状态: n_updates={state.get('n_updates', '?')} "
                f"write_failures={state.get('write_failures', '?')} "
                f"updated_at={state.get('updated_at', '?')}"
            )
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            issues.append(f"state.json 解析失败: {exc}")
    else:
        lines.append("学习器状态: 无 state.json（学习器尚未持久化）")

    # ── 汇总与退出码 ────────────────────────────────────────────────────
    if issues:
        lines.append(f"结构性违规 {len(issues)} 项:")
        lines.extend(f"  - {x}" for x in issues[:50])
        if len(issues) > 50:
            lines.append(f"  ...（其余 {len(issues) - 50} 项略）")
        report = "\n".join(lines)
        print(report)
        logger.warning("[orientation_head 对账] 发现结构性违规 %d 项", len(issues))
        return 1
    lines.append("结论: 无结构性违规（记录完整、applied=false 恒成立）")
    print("\n".join(lines))
    logger.info("[orientation_head 对账] 完成: %d 条记录, 无结构性违规", len(records))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
