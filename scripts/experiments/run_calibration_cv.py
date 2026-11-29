#!/usr/bin/env python
"""时间序列 OOS 校准评估（Walk-forward calibration CV）。

协议
----
对 ``min_train`` 之后的每一期 t：

1. 只用 ``period < t`` 的生产 ``fused_probs`` 拟合校准参数；
2. 对第 t 期应用校准；
3. 汇总所有 OOS 预测，与 raw / uniform / 扩展频率基线比较。

方法
----
* ``raw``：生产原始概率。
* ``temp_global``：全局温度缩放。
* ``temp_position``：按位置温度缩放。
* ``shrink_global``：全局均匀收缩。
* ``shrink_position``：按位置均匀收缩。
* ``temp_shrink_position``：先按位置温度，再按位置收缩。
* ``uniform``：固定 0.1。
* ``frequency_expanding``：严格扩展窗口频率。

本脚本只读归档、只写 ``results/``；不修改生产预测、模型或主链配置。
注意：这是**开发期验证**，不是最终 lockbox 验收；结果需在独立 lockbox 上复核。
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
from src.core.models.probability_calibration import (  # noqa: E402
    apply_reference_shrinkage_per_position,
    apply_shrinkage_per_position,
    apply_temperature,
    apply_temperature_per_position,
    fit_reference_shrinkage,
    fit_reference_shrinkage_per_position,
    fit_shrinkage,
    fit_shrinkage_per_position,
    fit_temperature,
    fit_temperature_per_position,
    shrink_to_reference,
    shrink_to_uniform,
)

METHODS = (
    "raw",
    "temp_global",
    "temp_position",
    "shrink_global",
    "shrink_position",
    "temp_shrink_position",
    "freq_blend_global",
    "freq_blend_position",
    "uniform",
    "frequency_expanding",
)


def _summary(values: list[float]) -> dict[str, Any]:
    arr = np.asarray(values, dtype=np.float64)
    if arr.size == 0:
        return {"n": 0, "mean": float("nan"), "min": float("nan"), "max": float("nan")}
    return {
        "n": int(arr.size),
        "mean": float(arr.mean()),
        "min": float(arr.min()),
        "max": float(arr.max()),
    }


def _apply_methods(
    train_p: np.ndarray,
    train_y: np.ndarray,
    train_freq: np.ndarray,
    test_p: np.ndarray,
    freq_p: np.ndarray,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """在第 t 期上拟合并应用所有方法；单方法失败回退 raw。"""
    out: dict[str, np.ndarray] = {"raw": test_p}
    fit_info: dict[str, Any] = {}
    errors: dict[str, str] = {}

    def _safe(name: str, fn: Any, fallback: np.ndarray | None = None) -> None:
        try:
            out[name] = fn()
        except Exception as exc:  # 单方法失败不影响其它方法
            out[name] = test_p if fallback is None else fallback
            errors[name] = repr(exc)[:200]

    # 全局温度
    def _temp_global() -> np.ndarray:
        fit = fit_temperature(train_p.reshape(-1, 10), train_y.reshape(-1))
        fit_info["temp_global"] = fit["temperature"]
        return apply_temperature(test_p, fit["temperature"])

    _safe("temp_global", _temp_global)

    # 按位置温度
    def _temp_position() -> np.ndarray:
        fits = fit_temperature_per_position(train_p, train_y)
        temps = [f["temperature"] for f in fits]
        fit_info["temp_position"] = temps
        return apply_temperature_per_position(test_p, temps)

    _safe("temp_position", _temp_position)

    # 全局收缩
    def _shrink_global() -> np.ndarray:
        fit = fit_shrinkage(train_p.reshape(-1, 10), train_y.reshape(-1))
        fit_info["shrink_global"] = fit["lam"]
        return shrink_to_uniform(test_p, fit["lam"])

    _safe("shrink_global", _shrink_global)

    # 按位置收缩
    def _shrink_position() -> np.ndarray:
        fits = fit_shrinkage_per_position(train_p, train_y)
        lams = [f["lam"] for f in fits]
        fit_info["shrink_position"] = lams
        return apply_shrinkage_per_position(test_p, lams)

    _safe("shrink_position", _shrink_position)

    # 先温度后收缩（按位置）
    def _temp_shrink_position() -> np.ndarray:
        temp_fits = fit_temperature_per_position(train_p, train_y)
        temps = [f["temperature"] for f in temp_fits]
        train_cal = apply_temperature_per_position(train_p, temps)
        shrink_fits = fit_shrinkage_per_position(train_cal, train_y)
        lams = [f["lam"] for f in shrink_fits]
        test_cal = apply_temperature_per_position(test_p, temps)
        fit_info["temp_shrink_position"] = {"temperatures": temps, "lambdas": lams}
        return apply_shrinkage_per_position(test_cal, lams)

    _safe("temp_shrink_position", _temp_shrink_position)

    # 生产概率向扩展频率先验收缩（全局）
    def _freq_blend_global() -> np.ndarray:
        fit = fit_reference_shrinkage(train_p, train_freq, train_y)
        fit_info["freq_blend_global"] = fit["lam"]
        return shrink_to_reference(test_p, freq_p, fit["lam"])

    _safe("freq_blend_global", _freq_blend_global)

    # 生产概率向扩展频率先验收缩（按位置）
    def _freq_blend_position() -> np.ndarray:
        fits = fit_reference_shrinkage_per_position(train_p, train_freq, train_y)
        lams = [f["lam"] for f in fits]
        fit_info["freq_blend_position"] = lams
        return apply_reference_shrinkage_per_position(test_p, freq_p, lams)

    _safe("freq_blend_position", _freq_blend_position)

    out["uniform"] = np.full_like(test_p, 0.1)
    out["frequency_expanding"] = freq_p
    return out, {"fit": fit_info, "errors": errors}


def walk_forward(
    P: np.ndarray,
    Y: np.ndarray,
    P_freq: np.ndarray,
    min_train: int = 30,
) -> dict[str, Any]:
    """执行 walk-forward 校准评估。"""
    n = len(P)
    if n <= min_train:
        raise ValueError(f"样本数 {n} 必须大于 min_train={min_train}")
    collected: dict[str, list[np.ndarray]] = {m: [] for m in METHODS}
    fit_records: dict[str, list[Any]] = {m: [] for m in METHODS}
    error_counts: dict[str, int] = {m: 0 for m in METHODS}
    error_samples: dict[str, str] = {}

    for t in range(min_train, n):
        train_p = P[:t]
        train_y = Y[:t]
        test_p = P[t : t + 1]
        freq_p = P_freq[t : t + 1]
        out, info = _apply_methods(train_p, train_y, P_freq[:t], test_p, freq_p)
        for m in METHODS:
            collected[m].append(out[m])
        for m, value in info["fit"].items():
            if m in fit_records:
                fit_records[m].append(value)
        for m, err in (info.get("errors") or {}).items():
            error_counts[m] = error_counts.get(m, 0) + 1
            error_samples.setdefault(m, err)

    Y_test = Y[min_train:]
    results: dict[str, Any] = {}
    for m in METHODS:
        pred = np.concatenate(collected[m], axis=0)
        results[m] = {
            "metrics": metrics(pred, Y_test, k=8),
            "paired_vs_raw": paired_bootstrap(pred, np.concatenate(collected["raw"], axis=0), Y_test)
            if m != "raw"
            else None,
            "errors": int(error_counts.get(m, 0)),
            "error_sample": error_samples.get(m, ""),
        }

    fit_summary: dict[str, Any] = {}
    if fit_records["temp_global"]:
        fit_summary["temp_global"] = _summary([float(x) for x in fit_records["temp_global"]])
    if fit_records["shrink_global"]:
        fit_summary["shrink_global"] = _summary([float(x) for x in fit_records["shrink_global"]])
    if fit_records["freq_blend_global"]:
        fit_summary["freq_blend_global"] = _summary(
            [float(x) for x in fit_records["freq_blend_global"]]
        )
    for m in ("temp_position", "shrink_position", "freq_blend_position"):
        rows = fit_records[m]
        if rows:
            fit_summary[m] = {
                POSITIONS[i]: _summary([float(row[i]) for row in rows])
                for i in range(len(POSITIONS))
            }
    if fit_records["temp_shrink_position"]:
        rows = fit_records["temp_shrink_position"]
        fit_summary["temp_shrink_position"] = {
            "temperatures": {
                POSITIONS[i]: _summary([float(row["temperatures"][i]) for row in rows])
                for i in range(len(POSITIONS))
            },
            "lambdas": {
                POSITIONS[i]: _summary([float(row["lambdas"][i]) for row in rows])
                for i in range(len(POSITIONS))
            },
        }

    per_position = {
        m: summarize_by_position(np.concatenate(collected[m], axis=0), Y_test, POSITIONS, k=8)
        for m in (
            "raw",
            "temp_position",
            "shrink_position",
            "temp_shrink_position",
            "freq_blend_position",
        )
    }
    return {
        "protocol": {
            "type": "walk_forward",
            "min_train": int(min_train),
            "n_train_start": int(min_train),
            "n_test": int(n - min_train),
            "fit_on": "past_only",
        },
        "results": results,
        "fit_summary": fit_summary,
        "per_position": per_position,
    }


def _fmt(value: Any, digits: int = 6) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not np.isfinite(v):
        return "nan"
    return f"{v:.{digits}f}"


def _render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# PL5 校准 Walk-forward 评估",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 代码版本：`{report['code_commit']}`",
        f"- 数据源：`{report['source_archive']}`",
        f"- 记录数：{report['n_records']}（{report['period_start']}..{report['period_end']}）",
        f"- 协议：walk-forward，min_train={report['cv']['protocol']['min_train']}，"
        f"OOS 测试 {report['cv']['protocol']['n_test']} 期",
        "",
        "## 总体（OOS）",
        "",
        "| 方法 | log loss | Brier | ECE | Top-8 | Top-3 | Top-1 | 排除概率和 | margin | Δ log loss vs raw [95% CI] |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, item in report["cv"]["results"].items():
        m = item["metrics"]
        e = m["exclusion"]
        paired = item.get("paired_vs_raw")
        if paired:
            delta = (
                f"{_fmt(paired['mean_diff'])} "
                f"[{_fmt(paired['ci95_low'])}, {_fmt(paired['ci95_high'])}]"
            )
        else:
            delta = "-"
        lines.append(
            f"| {name} | {_fmt(m['log_loss'])} | {_fmt(m['brier'])} | {_fmt(m['ece'])} | "
            f"{_fmt(m['top8'], 4)} | {_fmt(m['top3'], 4)} | {_fmt(m['top1'], 4)} | "
            f"{_fmt(e['mean_excluded_mass'])} | {_fmt(e['mean_margin'])} | {delta} |"
        )
    lines += [
        "",
        "## 分位置（Top-8 / 排除概率和 / margin）",
        "",
        "| 方法 | 位置 | Top-8 | 排除概率和 | margin |",
        "|---|---|---:|---:|---:|",
    ]
    for method, positions in report["cv"]["per_position"].items():
        for pos, m in positions.items():
            lines.append(
                f"| {method} | {pos} | {_fmt(m['topk_hit_rate'], 4)} | "
                f"{_fmt(m['mean_excluded_mass'])} | {_fmt(m['mean_margin'])} |"
            )
    lines += [
        "",
        "## 拟合参数摘要",
        "",
        "```json",
        json.dumps(report["cv"]["fit_summary"], ensure_ascii=False, indent=2),
        "```",
        "",
        "## 说明",
        "",
        "- 这是**开发期验证**，不是最终 lockbox 验收；所有参数只使用 `period < t` 的历史拟合。",
        "- `Δ log loss vs raw` 为配对 bootstrap 95% CI；CI 上界 < 0 才说明该校准在该样本上更优。",
        "- 样本量小（79 期），结果需在独立 lockbox / 更大验证段复核。",
        "- 本脚本只读归档、只写 `results/`；不改变生产预测。",
        "",
    ]
    return "\n".join(lines)


def build_report(
    archive_path: Path,
    processed_path: Path,
    min_train: int = 30,
) -> dict[str, Any]:
    archive = load_archive(archive_path)
    periods, P, Y, skipped = extract_archive_records(archive, k=8)
    if len(periods) == 0:
        raise ValueError("没有可用记录")
    history_periods, history_digits = load_history(processed_path)
    P_freq = frequency_baseline(periods, history_periods, history_digits)
    cv = walk_forward(P, Y, P_freq, min_train=min_train)
    return {
        "schema": "pl5.calibration_cv/1.0",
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
        "n_records": len(periods),
        "skipped_records": int(skipped),
        "period_start": int(periods[0]),
        "period_end": int(periods[-1]),
        "cv": cv,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 校准 walk-forward 评估")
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
    parser.add_argument("--min-train", type=int, default=30)
    parser.add_argument("--tag", default="calibration_cv")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)

    report = build_report(args.archive, args.processed, min_train=args.min_train)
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
    print(f"\n[calibration] JSON: {json_path}")
    print(f"[calibration] MD:   {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
