#!/usr/bin/env python
"""Prospective lockbox 评估：production vs frequency vs uniform。

前置：先运行 ``build_prospective_lockbox.py --sync`` 累积未来期号。
当期内数 >= ``min_periods_for_eval`` 且 production 归档覆盖足够时才产出决策；
否则输出 ``NOT_READY`` / ``WAITING_PRODUCTION``。

本脚本只读数据、只写 ``results/``，不改变生产预测。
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
)
from src.core.evaluation.exclusion_metrics import summarize_by_position  # noqa: E402

DEFAULT_LOCKBOX = ROOT / "experiments" / "lockbox" / "prospective_20261113.json"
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


def _production_decision(
    prod_vs_freq: dict[str, Any],
    top8_prod: float,
    top8_freq: float,
) -> dict[str, Any]:
    """production 与 frequency 的配对比较（差值 = production - frequency）。"""
    high = prod_vs_freq.get("ci95_high", float("nan"))
    low = prod_vs_freq.get("ci95_low", float("nan"))
    noninferior = (top8_freq - top8_prod) >= -0.01
    if np.isfinite(high) and high < 0:
        return {
            "verdict": "KEEP_PRODUCTION",
            "production_better": True,
            "frequency_better": False,
            "top8_noninferior": bool(noninferior),
            "note": "production log loss 显著低于 frequency，维持生产。",
        }
    if np.isfinite(low) and low > 0:
        return {
            "verdict": "PROMOTE_FREQUENCY" if noninferior else "HOLD_TOP8",
            "production_better": False,
            "frequency_better": True,
            "top8_noninferior": bool(noninferior),
            "note": (
                "frequency log loss 显著低于 production；"
                + ("Top-8 非劣，可晋升。" if noninferior else "Top-8 未达非劣，暂不晋升。")
            ),
        }
    return {
        "verdict": "HOLD",
        "production_better": False,
        "frequency_better": False,
        "top8_noninferior": bool(noninferior),
        "note": "两者 log loss 差异不显著，维持生产并继续积累。",
    }


def build_report(
    lockbox_path: Path,
    processed_path: Path,
    archive_path: Path,
    min_periods: int = 30,
) -> dict[str, Any]:
    base = {
        "schema": "pl5.prospective_eval/1.0",
        "generated_at": datetime.now().astimezone().isoformat(),
        "code_commit": git_commit(ROOT),
        "lockbox_path": str(lockbox_path.relative_to(ROOT))
        if lockbox_path.is_relative_to(ROOT)
        else str(lockbox_path),
        "min_periods": int(min_periods),
    }
    try:
        raw = json.loads(lockbox_path.read_text(encoding="utf-8"))
        periods = sorted({int(x) for x in (raw.get("periods") or [])})
    except Exception as exc:
        base.update(
            {
                "status": "NOT_READY",
                "reason": f"lockbox 读取失败: {exc!r}",
                "n_periods": 0,
            }
        )
        return base
    if not periods:
        base.update(
            {
                "status": "NOT_READY",
                "reason": (
                    "prospective lockbox 尚未积累期号"
                    f"（start_period={raw.get('start_period')}）；请先运行 "
                    "build_prospective_lockbox.py --sync"
                ),
                "n_periods": 0,
            }
        )
        return base

    hist_periods, hist_digits = load_history(processed_path)
    hist_map = {int(p): hist_digits[i] for i, p in enumerate(hist_periods)}
    actual_periods = [p for p in periods if p in hist_map]
    base.update(
        {
            "n_periods": len(periods),
            "n_with_actual": len(actual_periods),
            "period_start": min(periods) if periods else None,
            "period_end": max(periods) if periods else None,
        }
    )
    if len(actual_periods) < min_periods:
        base.update(
            {
                "status": "NOT_READY",
                "reason": f"实际开奖期数 {len(actual_periods)} < {min_periods}",
            }
        )
        return base

    Y = np.stack([hist_map[p] for p in actual_periods], axis=0)
    P_freq = frequency_baseline(actual_periods, hist_periods, hist_digits)
    P_uniform = np.full_like(P_freq, 0.1)
    baselines = {
        "frequency_expanding": metrics(P_freq, Y, k=8),
        "uniform": metrics(P_uniform, Y, k=8),
    }
    paired = {"frequency_vs_uniform": paired_bootstrap(P_freq, P_uniform, Y)}

    production: dict[str, Any] = {
        "covered": 0,
        "status": "WAITING_PRODUCTION",
        "note": "production 归档尚未覆盖足够 prospective 期号。",
    }
    try:
        archive = load_archive(archive_path)
        ap, AP, AY, _ = extract_archive_records(archive, k=8)
        prod_map = {int(p): (AP[i], AY[i]) for i, p in enumerate(ap)}
        common = [p for p in actual_periods if p in prod_map]
        production["covered"] = len(common)
        if len(common) >= min_periods:
            idx = [actual_periods.index(p) for p in common]
            P_prod = np.stack([prod_map[p][0] for p in common], axis=0)
            Y_prod = np.stack([prod_map[p][1] for p in common], axis=0)
            P_freq_common = P_freq[idx]
            baselines["production"] = metrics(P_prod, Y_prod, k=8)
            paired["production_vs_frequency"] = paired_bootstrap(
                P_prod, P_freq_common, Y_prod
            )
            production.update({"status": "READY", "note": ""})
            production["decision"] = _production_decision(
                paired["production_vs_frequency"],
                baselines["production"]["top8"],
                baselines["frequency_expanding"]["top8"],
            )
    except Exception as exc:
        production.update({"status": "ERROR", "note": repr(exc)[:200]})

    base.update(
        {
            "status": "READY" if production["status"] == "READY" else "WAITING_PRODUCTION",
            "baselines": baselines,
            "paired": paired,
            "production": production,
            "per_position_frequency": summarize_by_position(
                P_freq, Y, POSITIONS, k=8
            ),
        }
    )
    return base


def _render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# PL5 Prospective Lockbox 评估",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 代码版本：`{report['code_commit']}`",
        f"- lockbox：`{report['lockbox_path']}`",
        f"- 状态：`{report['status']}`",
        f"- 累计期数：{report.get('n_periods', 0)}，有开奖：{report.get('n_with_actual', 0)}",
        f"- production 覆盖：{report.get('production', {}).get('covered', 0)}",
    ]
    if report["status"] != "READY":
        lines += ["", f"原因：{report.get('reason') or report.get('production', {}).get('note')}", ""]
        return "\n".join(lines)
    lines += [
        "",
        "## 指标",
        "",
        "| 方案 | log loss | Brier | ECE | Top-8 | Top-3 | Top-1 | 排除概率和 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, m in report["baselines"].items():
        e = m["exclusion"]
        lines.append(
            f"| {name} | {_fmt(m['log_loss'])} | {_fmt(m['brier'])} | {_fmt(m['ece'])} | "
            f"{_fmt(m['top8'], 4)} | {_fmt(m['top3'], 4)} | {_fmt(m['top1'], 4)} | "
            f"{_fmt(e['mean_excluded_mass'])} |"
        )
    lines += [
        "",
        "## 配对 log loss 差值",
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
        "## 决策",
        "",
        "```json",
        json.dumps(report["production"].get("decision", {}), ensure_ascii=False, indent=2),
        "```",
        "",
        "## 说明",
        "",
        "- 只有实际开奖期数与 production 覆盖都达到 `min_periods` 才产出决策。",
        "- 评估只读 prospective lockbox / processed / archive，不改变生产预测。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 Prospective Lockbox 评估")
    parser.add_argument("--lockbox", type=Path, default=DEFAULT_LOCKBOX)
    parser.add_argument("--processed", type=Path, default=DEFAULT_PROCESSED)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--min-periods", type=int, default=30)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--tag", default="prospective_eval")
    args = parser.parse_args(argv)

    report = build_report(
        args.lockbox, args.processed, args.archive, min_periods=args.min_periods
    )
    markdown = _render_markdown(report)
    print(markdown)
    if report.get("status") != "READY":
        # 未就绪时不落盘：避免每周期向 results/ 堆积 NOT_READY/WAITING_PRODUCTION
        # 报告。状态行走 stdout，调度器日志会捕获作为观测。
        print(f"[{args.tag}] status={report.get('status')}，未写产物文件")
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = args.out_dir / f"{args.tag}_{stamp}.json"
    md_path = args.out_dir / f"{args.tag}_{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")
    print(f"\n[prospective] JSON: {json_path}")
    print(f"[prospective] MD:   {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
