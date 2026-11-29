#!/usr/bin/env python
"""Champion / Challenger 独立 lockbox 复核。

用途
----
把「频率基线」作为 champion challenger，在一个**未被开发期校准 CV 使用**的
lockbox 子集上复核：

* champion 候选：``frequency_expanding``（严格扩展窗口频率）
* challenger：``uniform``（零信息基线）、``recency_weighted_frequency``（近因频率）
* 若该区间存在生产预测归档，则附加 production 对照

默认独立集：500 期 lockbox 中 ``period < 2026222`` 的 419 期
（校准 CV 使用的是 2026222..2026302，二者不重叠）。

本脚本只读 lockbox/processed/archive，只写 ``results/``；不改生产预测。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation.archive_dataset import (  # noqa: E402
    POSITIONS,
    extract_archive_records,
    frequency_baseline,
    git_commit,
    load_archive,
    load_history,
    metrics,
    paired_bootstrap,
    recency_frequency_baseline,
    sha256_file,
)
from src.core.evaluation.exclusion_metrics import summarize_by_position  # noqa: E402
from src.core.evaluation.lockbox import load_lockbox  # noqa: E402

DEFAULT_LOCKBOX = ROOT / "experiments" / "lockbox" / "latest.json"
DEFAULT_PROCESSED = ROOT / "data" / "processed" / "pl5_processed.csv"
DEFAULT_ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"


def _fmt(value: Any, digits: int = 6) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not np.isfinite(v):
        return "nan"
    return f"{v:.{digits}f}"


def _decision(
    freq_vs_uniform: dict[str, Any],
    rec_vs_freq: dict[str, Any],
    top8_freq: float,
    top8_uniform: float,
) -> dict[str, Any]:
    """按预注册规则给出 champion 决策。"""
    logloss_win = (
        np.isfinite(freq_vs_uniform["ci95_high"]) and freq_vs_uniform["ci95_high"] < 0
    )
    noninferior = (top8_freq - top8_uniform) >= -0.01
    promote = bool(logloss_win and noninferior)
    recency_win = np.isfinite(rec_vs_freq["ci95_high"]) and rec_vs_freq["ci95_high"] < 0
    return {
        "frequency_vs_uniform_logloss_win": bool(logloss_win),
        "top8_noninferior": bool(noninferior),
        "promote_frequency": promote,
        "recency_beats_frequency": bool(recency_win),
        "verdict": "PROMOTE_FREQUENCY"
        if promote
        else ("HOLD" if not logloss_win else "HOLD_TOPNONINFERIOR"),
        "note": (
            "PROMOTE_FREQUENCY: 频率在独立集上 log loss 显著优于均匀且 Top-8 非劣；"
            "仍需 prospective lockbox 复核 production-vs-frequency。"
        ),
    }


def build_report(
    lockbox_path: Path,
    processed_path: Path,
    archive_path: Path,
    before: int | None = None,
    after: int | None = None,
    half_life: float = 500.0,
) -> dict[str, Any]:
    lockbox = load_lockbox(lockbox_path)
    periods_all = [int(x) for x in lockbox["periods"]]
    periods = [
        p
        for p in periods_all
        if (before is None or p < int(before)) and (after is None or p > int(after))
    ]
    if not periods:
        raise ValueError("过滤后没有 lockbox 期号")

    hist_periods, hist_digits = load_history(processed_path)
    hist_map = {int(p): hist_digits[i] for i, p in enumerate(hist_periods)}
    periods = [p for p in periods if p in hist_map]
    if not periods:
        raise ValueError("过滤后的 lockbox 期号在 processed 历史中不存在")
    Y = np.stack([hist_map[p] for p in periods], axis=0)
    P_uniform = np.full((len(periods), len(POSITIONS), 10), 0.1)
    P_freq = frequency_baseline(periods, hist_periods, hist_digits)
    P_rec = recency_frequency_baseline(
        periods, hist_periods, hist_digits, half_life=half_life
    )

    baselines: dict[str, Any] = {
        "frequency_expanding": metrics(P_freq, Y, k=8),
        "uniform": metrics(P_uniform, Y, k=8),
        "recency_weighted_frequency": metrics(P_rec, Y, k=8),
    }
    paired = {
        "frequency_vs_uniform": paired_bootstrap(P_freq, P_uniform, Y),
        "recency_vs_frequency": paired_bootstrap(P_rec, P_freq, Y),
    }

    production_coverage = 0
    production_common: list[int] = []
    try:
        archive = load_archive(archive_path)
        ap, AP, AY, _ = extract_archive_records(archive, k=8)
        prod_map = {int(p): (AP[i], AY[i]) for i, p in enumerate(ap)}
        production_common = [p for p in periods if p in prod_map]
        production_coverage = len(production_common)
        if production_common:
            P_prod = np.stack([prod_map[p][0] for p in production_common], axis=0)
            Y_prod = np.stack([prod_map[p][1] for p in production_common], axis=0)
            idx = [periods.index(p) for p in production_common]
            P_freq_common = P_freq[idx]
            baselines["production"] = metrics(P_prod, Y_prod, k=8)
            paired["production_vs_frequency"] = paired_bootstrap(
                P_prod, P_freq_common, Y_prod
            )
    except Exception as exc:
        paired["production_error"] = {"error": repr(exc)[:200]}

    decision = _decision(
        paired["frequency_vs_uniform"],
        paired["recency_vs_frequency"],
        baselines["frequency_expanding"]["top8"],
        baselines["uniform"]["top8"],
    )
    if "production_vs_frequency" in paired:
        prod = paired["production_vs_frequency"]
        decision["frequency_beats_production"] = bool(
            np.isfinite(prod["ci95_high"]) and prod["ci95_high"] < 0
        )
    else:
        decision["frequency_beats_production"] = None

    per_position = {
        "frequency_expanding": summarize_by_position(P_freq, Y, POSITIONS, k=8),
        "uniform": summarize_by_position(P_uniform, Y, POSITIONS, k=8),
        "recency_weighted_frequency": summarize_by_position(P_rec, Y, POSITIONS, k=8),
    }

    return {
        "schema": "pl5.champion_challenger/1.0",
        "generated_at": datetime.now().astimezone().isoformat(),
        "code_commit": git_commit(ROOT),
        "lockbox": {
            "path": str(lockbox_path.relative_to(ROOT))
            if lockbox_path.is_relative_to(ROOT)
            else str(lockbox_path),
            "sha256": sha256_file(lockbox_path),
            "n_total": len(periods_all),
            "before": before,
            "after": after,
            "n_used": len(periods),
            "period_start": int(periods[0]),
            "period_end": int(periods[-1]),
        },
        "source_processed": str(processed_path.relative_to(ROOT))
        if processed_path.is_relative_to(ROOT)
        else str(processed_path),
        "source_processed_sha256": sha256_file(processed_path),
        "half_life": float(half_life),
        "production_coverage": int(production_coverage),
        "production_periods": production_common,
        "baselines": baselines,
        "paired": paired,
        "per_position": per_position,
        "decision": decision,
    }


def _render_markdown(report: dict[str, Any]) -> str:
    lock = report["lockbox"]
    lines = [
        "# PL5 Champion / Challenger 独立 lockbox 复核",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 代码版本：`{report['code_commit']}`",
        f"- lockbox：`{lock['path']}`（{lock['n_total']} 期，使用 {lock['n_used']} 期）",
        f"- 独立集范围：{lock['period_start']}..{lock['period_end']}"
        f"（before={lock['before']}, after={lock['after']}）",
        f"- 近因频率半衰期：{report['half_life']} 期",
        f"- production 覆盖：{report['production_coverage']} 期",
        "",
        "## 指标",
        "",
        "| 方案 | log loss | Brier | ECE | Top-8 | Top-3 | Top-1 | 排除概率和 | margin |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, m in report["baselines"].items():
        e = m["exclusion"]
        lines.append(
            f"| {name} | {_fmt(m['log_loss'])} | {_fmt(m['brier'])} | {_fmt(m['ece'])} | "
            f"{_fmt(m['top8'], 4)} | {_fmt(m['top3'], 4)} | {_fmt(m['top1'], 4)} | "
            f"{_fmt(e['mean_excluded_mass'])} | {_fmt(e['mean_margin'])} |"
        )
    lines += [
        "",
        "## 配对 log loss 差值（A - B）",
        "",
        "| 对照 | 平均差 | 95% CI 下限 | 95% CI 上限 | N |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, d in report["paired"].items():
        if "error" in d:
            lines.append(f"| {name} | - | - | - | - |")
            continue
        lines.append(
            f"| {name} | {_fmt(d['mean_diff'])} | {_fmt(d['ci95_low'])} | "
            f"{_fmt(d['ci95_high'])} | {d['n']} |"
        )
    lines += [
        "",
        "## 决策",
        "",
        "```json",
        json.dumps(report["decision"], ensure_ascii=False, indent=2),
        "```",
        "",
        "## 分位置（频率基线）",
        "",
        "| 位置 | Top-8 | 排除概率和 | margin |",
        "|---|---:|---:|---:|",
    ]
    for pos, m in report["per_position"]["frequency_expanding"].items():
        lines.append(
            f"| {pos} | {_fmt(m['topk_hit_rate'], 4)} | "
            f"{_fmt(m['mean_excluded_mass'])} | {_fmt(m['mean_margin'])} |"
        )
    lines += [
        "",
        "## 说明",
        "",
        "- 独立集为 500 期 lockbox 中 `period < 2026222` 的 419 期，未参与校准 CV。",
        "- production 预测归档通常只覆盖 2026222 之后；覆盖为 0 时无法在该独立集上比较生产。",
        "- 频率/近因频率只使用 `period < target` 的历史，无未来泄漏。",
        "- 最终仍需 prospective lockbox（未来期号）复核 production-vs-frequency。",
        "- 本脚本只读数据、只写 `results/`，不改变生产预测。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 Champion/Challenger 独立 lockbox 复核")
    parser.add_argument("--lockbox", type=Path, default=DEFAULT_LOCKBOX)
    parser.add_argument("--processed", type=Path, default=DEFAULT_PROCESSED)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--before", type=int, default=2026222, help="独立集上界（不含）")
    parser.add_argument("--after", type=int, default=None, help="独立集下界（不含）")
    parser.add_argument("--half-life", type=float, default=500.0)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--tag", default="champion_challenger")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)

    report = build_report(
        args.lockbox,
        args.processed,
        args.archive,
        before=args.before,
        after=args.after,
        half_life=args.half_life,
    )
    markdown = _render_markdown(report)
    print(markdown)
    if args.no_write:
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = args.out_dir / f"{args.tag}_{stamp}.json"
    md_path = args.out_dir / f"{args.tag}_{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")
    print(f"\n[champion] JSON: {json_path}")
    print(f"[champion] MD:   {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
