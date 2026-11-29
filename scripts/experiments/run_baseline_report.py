#!/usr/bin/env python
"""生成 PL5 基线报告：生产预测 vs 均匀 vs 扩展频率。

数据来源
--------
* ``data/archive/prediction_archive.json``：已对账记录的 ``fused_probs`` 与 ``actual``。
* ``data/processed/pl5_processed.csv``：用于构造**严格扩展窗口**的频率基线
  （每期只用该期之前的数据，避免未来泄漏）。

输出
----
``results/baseline_report_<timestamp>.json`` 与 ``.md``。

本脚本只读生产数据、只写 ``results/``，不修改模型、权重、主链配置或生产状态。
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
    sha256_file,
)
from src.core.evaluation.exclusion_metrics import summarize_by_position  # noqa: E402


def _fmt(value: Any, digits: int = 6) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not np.isfinite(v):
        return "nan"
    return f"{v:.{digits}f}"


def _render_markdown(report: dict[str, Any]) -> str:
    base = report["baselines"]
    lines = [
        "# PL5 基线报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 代码版本：`{report['code_commit']}`",
        f"- 数据源：`{report['source_archive']}`",
        f"- 归档记录数：{report['n_archive_records']}",
        f"- 可用记录数：{report['n_records']}（跳过 {report['skipped_records']}）",
        f"- 期号范围：{report['period_start']} .. {report['period_end']}",
        f"- Top-K：{report['top_k']}",
        "",
        "## 总体指标",
        "",
        "| 方案 | log loss | Brier | ECE | Top-8 | Top-1 | 排除概率和 | margin |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, m in base.items():
        e = m["exclusion"]
        lines.append(
            f"| {name} | {_fmt(m['log_loss'])} | {_fmt(m['brier'])} | {_fmt(m['ece'])} | "
            f"{_fmt(m['top8'], 4)} | {_fmt(m['top1'], 4)} | "
            f"{_fmt(e['mean_excluded_mass'])} | {_fmt(e['mean_margin'])} |"
        )
    lines += [
        "",
        "## 生产 vs 基线（配对 log loss 差值，生产 - 基线）",
        "",
        "| 对照 | 平均差 | 95% CI 下限 | 95% CI 上限 | N |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, d in report["paired"].items():
        lines.append(
            f"| {name} | {_fmt(d['mean_diff'])} | {_fmt(d['ci95_low'])} | "
            f"{_fmt(d['ci95_high'])} | {d['n']} |"
        )
    lines += [
        "",
        "## 分位置（生产）",
        "",
        "| 位置 | 观测数 | Top-8 | 排除概率和 | margin | 实际名次均值 | 命中时排除质量 | 未中时排除质量 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for pos, m in report["per_position"].items():
        lines.append(
            f"| {pos} | {m['n_observations']} | {_fmt(m['topk_hit_rate'], 4)} | "
            f"{_fmt(m['mean_excluded_mass'])} | {_fmt(m['mean_margin'])} | "
            f"{_fmt(m['mean_actual_rank'], 4)} | {_fmt(m['excluded_mass_when_hit'])} | "
            f"{_fmt(m['excluded_mass_when_miss'])} |"
        )
    recent = report["recent"]
    lines += [
        "",
        f"## 最近 {recent['n_periods']} 期（生产）",
        "",
        f"- log loss：{_fmt(recent['production']['log_loss'])}",
        f"- Brier：{_fmt(recent['production']['brier'])}",
        f"- ECE：{_fmt(recent['production']['ece'])}",
        f"- Top-8：{_fmt(recent['production']['top8'], 4)}",
        f"- 排除概率和：{_fmt(recent['production']['exclusion']['mean_excluded_mass'])}",
        "",
        "## 说明",
        "",
        "- `0.80` 是 10 选 8 的零假设参照，不是能力上限；报告只陈述观测，不做因果推断。",
        "- `排除概率和 = 1 - sum(Top-8 概率)`；越小越好，是 Top-8 命中率的概率版本。",
        "- `margin = p(第8名) - p(第9名)`；越小说明 Top-8 边界越接近噪声。",
        "- 频率基线严格使用 `period < target` 的历史，避免未来数据泄漏。",
        "- 仅统计「已对账 + actual 完整 + 10 维 fused_probs」的记录；跳过多因未对账或缺概率。",
        "- 本报告由 `scripts/experiments/run_baseline_report.py` 生成，只读生产数据、只写 `results/`。",
        "",
    ]
    return "\n".join(lines)


def build_report(
    archive_path: Path,
    processed_path: Path,
    top_k: int = 8,
    recent: int = 60,
) -> dict[str, Any]:
    archive = load_archive(archive_path)
    periods, P, Y, skipped = extract_archive_records(archive, k=top_k)
    if len(periods) == 0:
        raise ValueError("没有可用记录（需 reconciled + actual + 10 维 fused_probs）")

    history_periods, history_digits = load_history(processed_path)
    P_freq = frequency_baseline(periods, history_periods, history_digits)
    P_uniform = np.full_like(P, 1.0 / 10.0)

    baselines = {
        "production": metrics(P, Y, top_k),
        "uniform": metrics(P_uniform, Y, top_k),
        "frequency_expanding": metrics(P_freq, Y, top_k),
    }
    paired = {
        "uniform": paired_bootstrap(P, P_uniform, Y),
        "frequency_expanding": paired_bootstrap(P, P_freq, Y),
    }
    per_position = summarize_by_position(P, Y, POSITIONS, k=top_k)

    n_recent = int(min(max(recent, 1), len(periods)))
    P_recent = P[-n_recent:]
    Y_recent = Y[-n_recent:]
    recent_block = {
        "n_periods": n_recent,
        "period_start": periods[-n_recent],
        "period_end": periods[-1],
        "production": metrics(P_recent, Y_recent, top_k),
        "per_position": summarize_by_position(P_recent, Y_recent, POSITIONS, k=top_k),
    }

    return {
        "schema": "pl5.baseline_report/1.0",
        "generated_at": datetime.now().astimezone().isoformat(),
        "code_commit": git_commit(ROOT),
        "source_archive": str(archive_path.relative_to(ROOT))
        if archive_path.is_relative_to(ROOT)
        else str(archive_path),
        "source_archive_sha256": sha256_file(archive_path),
        "source_processed": str(processed_path.relative_to(ROOT))
        if processed_path.is_relative_to(ROOT)
        else str(processed_path),
        "source_processed_sha256": sha256_file(processed_path),
        "n_archive_records": len(archive),
        "n_records": len(periods),
        "skipped_records": int(skipped),
        "period_start": int(periods[0]),
        "period_end": int(periods[-1]),
        "top_k": int(top_k),
        "baselines": baselines,
        "paired": paired,
        "per_position": per_position,
        "recent": recent_block,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 PL5 基线报告")
    parser.add_argument(
        "--archive",
        type=Path,
        default=ROOT / "data" / "archive" / "prediction_archive.json",
    )
    parser.add_argument(
        "--processed",
        type=Path,
        default=ROOT / "data" / "processed" / "pl5_processed.csv",
    )
    parser.add_argument("--out-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--recent", type=int, default=60)
    parser.add_argument("--tag", default="baseline")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)

    report = build_report(
        archive_path=args.archive,
        processed_path=args.processed,
        top_k=args.top_k,
        recent=args.recent,
    )
    markdown = _render_markdown(report)

    print(markdown)
    if args.no_write:
        return 0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = args.out_dir / f"{args.tag}_report_{stamp}.json"
    md_path = args.out_dir / f"{args.tag}_report_{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")
    print(f"\n[baseline] JSON: {json_path}")
    print(f"\n[baseline] MD:   {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
