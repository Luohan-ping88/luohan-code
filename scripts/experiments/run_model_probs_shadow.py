#!/usr/bin/env python
"""逐模型概率台账的 shadow 权重评估（M1-06 离线部分）。

读取 ``logs/model_probs_ledger/*.jsonl``，对每个 ``(period, position)`` 取最后一条，
用台账中的逐模型概率重算不同权重方案，并与实际开奖比较：

* ``ledger_final``：台账里的最终生产分布（含 consensus/反饥饿/SWB 等，非纯加权）；
* ``current_recomputed``：用 ``weights_effective`` 对 6 模型做纯加权融合；
* ``zero_mamba`` / ``zero_itransformer`` / ``zero_both``：把对应模型权重置 0 后重归一；
* ``no_copula``：去掉 copula；
* ``stacking_only``：只用 stacking；
* ``uniform_models``：6 模型等权。

注意：除 ``ledger_final`` 外，其余方案都是**纯加权融合**，不包含 consensus/反饥饿/SWB/
人工校正。因此差异只能解释为「模型权重/组合」的方向性证据，不能直接等同于生产最终口径。

本脚本只读台账/开奖数据、只写 ``results/``；不改变生产预测。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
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
    git_commit,
    load_archive,
    load_history,
    metrics,
    paired_bootstrap,
)
from src.core.evaluation.exclusion_metrics import summarize_by_position  # noqa: E402
from src.core.models.model_probs_ledger import ledger_dir  # noqa: E402
from src.core.models.probability_calibration import apply_temperature  # noqa: E402

MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
# 台账目录与写入端共用同一解析（含 PL5_MODEL_PROBS_LEDGER_DIR 重定向），
# 避免 env 重定向后读写错位。
DEFAULT_LEDGER_DIR = ledger_dir()
DEFAULT_ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
DEFAULT_PROCESSED = ROOT / "data" / "processed" / "pl5_processed.csv"


def _fmt(value: Any, digits: int = 6) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not np.isfinite(v):
        return "nan"
    return f"{v:.{digits}f}"


def load_ledger(directory: Path) -> list[dict[str, Any]]:
    """读取台账 JSONL；按 timestamp 升序，缺失时保持文件顺序。"""
    records: list[dict[str, Any]] = []
    for path in sorted(Path(directory).glob("model_probs_*.jsonl")):
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            rec["_file"] = path.name
            rec["_line"] = line_no
            records.append(rec)
    records.sort(key=lambda r: (str(r.get("timestamp") or ""), r.get("_file", ""), r.get("_line", 0)))
    return records


def dedup_last(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """每个 (period, position) 保留最后一条。"""
    latest: dict[tuple[int, str], dict[str, Any]] = {}
    for rec in records:
        period = rec.get("period")
        pos = rec.get("position")
        if period is None or pos not in POSITIONS:
            continue
        latest[(int(period), str(pos))] = rec
    return [latest[k] for k in sorted(latest)]


def _model_probs(rec: dict[str, Any]) -> np.ndarray:
    """返回 (6,10)；缺失/非法模型填均匀。"""
    out = np.full((len(MODELS), 10), 0.1, dtype=np.float64)
    for i, name in enumerate(MODELS):
        raw = (rec.get("model_probs") or {}).get(name)
        if isinstance(raw, (list, tuple)) and len(raw) == 10:
            arr = np.asarray(raw, dtype=np.float64)
            if np.all(np.isfinite(arr)) and arr.min() >= 0:
                s = arr.sum()
                if s > 0:
                    out[i] = arr / s
    return out


def _weights(rec: dict[str, Any], key: str) -> np.ndarray:
    raw = rec.get(key) or {}
    out = np.zeros(len(MODELS), dtype=np.float64)
    for i, name in enumerate(MODELS):
        try:
            out[i] = float(raw.get(name, 0.0))
        except (TypeError, ValueError):
            out[i] = 0.0
    if not np.all(np.isfinite(out)) or out.min() < 0 or out.sum() <= 0:
        return np.full(len(MODELS), 1.0 / len(MODELS))
    return out


def _fuse(model_probs: np.ndarray, weights: np.ndarray, temperature: float) -> np.ndarray:
    w = np.asarray(weights, dtype=np.float64)
    if w.sum() <= 0:
        w = np.full(len(MODELS), 1.0 / len(MODELS))
    w = w / w.sum()
    p = (w[:, None] * model_probs).sum(axis=0)
    p = p / (p.sum() + 1e-12)
    try:
        return apply_temperature(p, float(temperature))
    except (TypeError, ValueError):
        return p


def _schemes(rec: dict[str, Any]) -> dict[str, np.ndarray]:
    """返回各方案的权重向量。"""
    eff = _weights(rec, "weights_effective")
    used = _weights(rec, "weights_used")
    schemes: dict[str, np.ndarray] = {
        "current_effective": eff,
        "current_used": used,
    }
    for name, idx, base in (
        ("zero_mamba", 4, eff),
        ("zero_itransformer", 5, eff),
        ("zero_both", None, eff),
        ("no_copula", 2, eff),
    ):
        w = base.copy()
        if name == "zero_both":
            w[4] = 0.0
            w[5] = 0.0
        else:
            w[idx] = 0.0
        if w.sum() > 0:
            schemes[name] = w
    only_stack = np.zeros(len(MODELS))
    only_stack[0] = 1.0
    schemes["stacking_only"] = only_stack
    schemes["uniform_models"] = np.full(len(MODELS), 1.0 / len(MODELS))
    return schemes


def _actual_map(archive_path: Path, processed_path: Path) -> dict[int, np.ndarray]:
    """period -> (5,) 实际数字；archive 优先，processed 兜底。"""
    out: dict[int, np.ndarray] = {}
    try:
        hist_periods, hist_digits = load_history(processed_path)
        for i, p in enumerate(hist_periods):
            out[int(p)] = hist_digits[i]
    except Exception:
        pass
    try:
        archive = load_archive(archive_path)
        ap, _, AY, _ = extract_archive_records(archive, k=8)
        for i, p in enumerate(ap):
            out[int(p)] = AY[i]
    except Exception:
        pass
    return out


def build_report(
    ledger_dir: Path,
    archive_path: Path,
    processed_path: Path,
    min_periods: int = 30,
    max_periods: int | None = None,
) -> dict[str, Any]:
    base = {
        "schema": "pl5.model_probs_shadow/1.0",
        "generated_at": datetime.now().astimezone().isoformat(),
        "code_commit": git_commit(ROOT),
        "ledger_dir": str(ledger_dir.relative_to(ROOT))
        if ledger_dir.is_relative_to(ROOT)
        else str(ledger_dir),
        "min_periods": int(min_periods),
    }
    records = dedup_last(load_ledger(ledger_dir))
    if max_periods is not None:
        keep = sorted({int(r["period"]) for r in records})[-int(max_periods):]
        records = [r for r in records if int(r["period"]) in set(keep)]
    actuals = _actual_map(archive_path, processed_path)
    records = [r for r in records if int(r["period"]) in actuals]
    periods = sorted({int(r["period"]) for r in records})
    base.update(
        {
            "n_records": len(records),
            "n_periods": len(periods),
            "period_start": periods[0] if periods else None,
            "period_end": periods[-1] if periods else None,
        }
    )
    if len(periods) < min_periods:
        base.update(
            {
                "status": "NOT_READY",
                "reason": f"可用期数 {len(periods)} < min_periods={min_periods}",
            }
        )
        return base

    # 按 (period,pos) 组织，保证各方案对齐
    rec_map = {(int(r["period"]), str(r["position"])): r for r in records}
    P_ledger = np.empty((len(periods), len(POSITIONS), 10))
    Y = np.empty((len(periods), len(POSITIONS)), dtype=np.int64)
    scheme_preds: dict[str, np.ndarray] = defaultdict(
        lambda: np.empty((len(periods), len(POSITIONS), 10))
    )
    for pi, period in enumerate(periods):
        for si, pos in enumerate(POSITIONS):
            rec = rec_map.get((period, pos))
            if rec is None:
                raise ValueError(f"台账缺少 ({period},{pos})，无法对齐")
            Y[pi, si] = int(actuals[period][si])
            P_ledger[pi, si] = np.asarray(rec.get("final_probs", [0.1] * 10), dtype=np.float64)
            mp = _model_probs(rec)
            temp = float(rec.get("temperature", 1.0) or 1.0)
            for name, w in _schemes(rec).items():
                scheme_preds[name][pi, si] = _fuse(mp, w, temp)

    baselines = {"ledger_final": metrics(P_ledger, Y, k=8)}
    for name, pred in scheme_preds.items():
        baselines[name] = metrics(pred, Y, k=8)
    paired = {}
    for name, pred in scheme_preds.items():
        paired[f"{name}_vs_ledger"] = paired_bootstrap(pred, P_ledger, Y)
        if name != "current_effective":
            paired[f"{name}_vs_current"] = paired_bootstrap(
                pred, scheme_preds["current_effective"], Y
            )

    candidates = []
    for name, item in baselines.items():
        if name == "ledger_final":
            continue
        d = paired.get(f"{name}_vs_ledger")
        if not d:
            continue
        win = np.isfinite(d["ci95_high"]) and d["ci95_high"] < 0
        noninferior = (item["top8"] - baselines["ledger_final"]["top8"]) >= -0.01
        if win and noninferior:
            candidates.append(name)
    decision = {
        "verdict": "CANDIDATE" if candidates else "HOLD",
        "candidates": candidates,
        "note": (
            "candidates 为纯加权融合下 log loss 显著优于 ledger_final 且 Top-8 非劣的方案；"
            "不含 consensus/反饥饿/SWB，需在独立样本上复核后才能进入生产。"
        ),
    }
    base.update(
        {
            "status": "READY",
            "baselines": baselines,
            "paired": paired,
            "per_position_ledger": summarize_by_position(P_ledger, Y, POSITIONS, k=8),
            "decision": decision,
        }
    )
    return base


def _render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# PL5 逐模型概率 Shadow 评估",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 代码版本：`{report['code_commit']}`",
        f"- 台账目录：`{report['ledger_dir']}`",
        f"- 状态：`{report['status']}`",
        f"- 记录/期数：{report.get('n_records', 0)} / {report.get('n_periods', 0)}",
    ]
    if report["status"] != "READY":
        lines += ["", f"原因：{report.get('reason')}", ""]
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
        "## 配对 log loss 差值（方案 - ledger_final）",
        "",
        "| 方案 | 平均差 | 95% CI 下限 | 95% CI 上限 | N |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, d in report["paired"].items():
        if not name.endswith("_vs_ledger"):
            continue
        lines.append(
            f"| {name[:-10]} | {_fmt(d['mean_diff'])} | {_fmt(d['ci95_low'])} | "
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
        "## 说明",
        "",
        "- 每个 `(period, position)` 取台账最后一条；只使用 `period is not None` 的生产调用。",
        "- 除 `ledger_final` 外，方案均为 6 模型纯加权融合，不含 consensus/反饥饿/SWB/人工校正。",
        "- 结果只作方向性证据；进入生产前需在独立样本上复核并过学习契约门控。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 逐模型概率 Shadow 评估")
    parser.add_argument("--ledger-dir", type=Path, default=DEFAULT_LEDGER_DIR)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--processed", type=Path, default=DEFAULT_PROCESSED)
    parser.add_argument("--min-periods", type=int, default=30)
    parser.add_argument("--max-periods", type=int, default=None)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--tag", default="model_probs_shadow")
    args = parser.parse_args(argv)

    report = build_report(
        args.ledger_dir,
        args.archive,
        args.processed,
        min_periods=args.min_periods,
        max_periods=args.max_periods,
    )
    markdown = _render_markdown(report)
    print(markdown)
    if report.get("status") != "READY":
        # 未就绪时不落盘：避免每周期向 results/ 堆积 NOT_READY 报告。
        # 状态行走 stdout，调度器日志会捕获作为观测。
        print(f"[{args.tag}] status={report.get('status')}，未写产物文件")
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = args.out_dir / f"{args.tag}_{stamp}.json"
    md_path = args.out_dir / f"{args.tag}_{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")
    print(f"\n[shadow] JSON: {json_path}")
    print(f"[shadow] MD:   {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
