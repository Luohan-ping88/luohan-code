#!/usr/bin/env python3
"""gate_v2 影子双写·真实数据对照（只读仓库数据，不启动日循环、不碰凭据）。

做的事情：

1. 用仓库真实归档 ``data/archive/prediction_archive.json`` 与
   ``data/archive/raw_model_scores.jsonl`` 还原「六个模型 + 融合分布 + 历史融合分布」
   在真实开奖上的逐样本 ΔNLL；
2. 用**生产同款**旧门控 ``proper_scoring_gate.summarize`` 生成 legacy 裁决块；
3. 组装与 ``StrategyEvaluator.evaluate_all_strategies`` 同形的 ``evaluation_result``；
4. 调**生产同款**接线方法 ``AutoSchedulerV8._emit_gate_v2_shadow`` 跑两遍：
   ``PL5_GATE_V2_SHADOW=off`` 与 ``shadow``；
5. 断言零漂移（入参 SHA256 不变、off 零写入）并输出分歧归因表。

用法：
    PL5_REPO=/path/to/repo python gate_v2_shadow_realdata.py --out <evidence-dir>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np

REPO = Path(os.environ.get("PL5_REPO", Path(__file__).resolve().parents[2])).resolve()
sys.path.insert(0, str(REPO))

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
MODELS = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
UNIFORM_NLL = math.log(10.0)


def sha(obj) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_processed():
    import pandas as pd

    return pd.read_csv(REPO / "data" / "processed" / "pl5_processed.csv")


def load_archive_rows():
    arch = json.loads((REPO / "data" / "archive" / "prediction_archive.json").read_text("utf-8"))
    rows, periods = [], set()
    for key in sorted(arch):
        rec = arch[key]
        if not rec.get("reconciled"):
            continue
        if not (rec.get("reconciliation") or {}).get("valid", False):
            continue
        actual = rec.get("actual") or {}
        preds = rec.get("predictions") or {}
        for pos in POSITIONS:
            p = preds.get(pos) or {}
            raw = (p.get("no_signal_gate") or {}).get("p_model") or p.get("fused_probs")
            a = actual.get(pos)
            if not raw or len(raw) != 10 or a is None:
                continue
            v = np.asarray(raw, dtype=float)
            total = float(v.sum())
            if not math.isfinite(total) or total <= 0:
                continue
            rows.append((list(v / total), int(a)))
            periods.add(key)
    return rows, len(periods)


def load_model_deltas():
    df = load_processed().set_index("period")
    out = {m: [] for m in MODELS}
    out["ensemble"] = []
    with (REPO / "data" / "archive" / "raw_model_scores.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if "p_stacking" not in rec:
                continue
            period = rec["period"]
            if period not in df.index:
                continue
            y = int(df.loc[period, rec["position"]])
            for m in MODELS:
                q = np.asarray(rec[f"p_{m}"], dtype=float)
                q = q / max(q.sum(), 1e-12)
                out[m].append(float(-math.log(max(q[y], 1e-12)) - UNIFORM_NLL))
            ws = rec.get("weights_used") or {}
            q = np.zeros(10)
            for m in MODELS:
                q += float(ws.get(m, 0.0)) * np.asarray(rec[f"p_{m}"], dtype=float)
            q = q / max(q.sum(), 1e-12)
            out["ensemble"].append(float(-math.log(max(q[y], 1e-12)) - UNIFORM_NLL))
    return out


def legacy_block(deltas) -> dict:
    from src.core.evaluation import proper_scoring_gate as psg

    d = [float(x) for x in deltas if x is not None and math.isfinite(float(x))]
    if not d:
        return psg.summarize(0, 0.0, 0.0)
    return psg.summarize(len(d), float(np.sum(d)), float(np.sum(np.square(d))))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "evidence"))
    args = ap.parse_args()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    from src.app.auto_scheduler_v8 import AutoSchedulerV8
    from src.core.evaluation.gate_v2 import shadow

    archive_rows, n_periods = load_archive_rows()
    d_arch = [
        -(math.log(max(p[y], 1e-12)) - UNIFORM_NLL) for p, y in archive_rows
    ]
    model_deltas = load_model_deltas()

    blocks = {}
    for name in list(MODELS) + ["ensemble"]:
        blocks[name] = legacy_block(model_deltas[name])
    blocks["archive_fused_p_model"] = legacy_block(d_arch)
    blocks["empty_evidence"] = legacy_block([])

    strategies = {name: {"overall": {"proper_scoring": blk}} for name, blk in blocks.items()}
    evaluation_result = {
        "test_window": n_periods,
        "best_strategy": {"name": "archive_fused_p_model"},
        "strategies": strategies,
    }

    result_sha_before = sha(evaluation_result)
    blocks_sha_before = sha(blocks)
    snapshot = json.loads(json.dumps(evaluation_result))

    # —— off：零写入 ——
    off_path = out_dir / "shadow_off.jsonl"
    off_path.unlink(missing_ok=True)
    os.environ["PL5_GATE_V2_SHADOW"] = "off"
    os.environ[shadow.ENV_OUT] = str(off_path)
    rows_off = AutoSchedulerV8._emit_gate_v2_shadow(
        None, evaluation_result, scope="evaluation", extra_context={"task": "evaluation"}
    )

    # —— shadow：真实双写 ——
    shadow_path = out_dir / "gate_v2_shadow_realdata.jsonl"
    shadow_path.unlink(missing_ok=True)
    os.environ["PL5_GATE_V2_SHADOW"] = "shadow"
    os.environ[shadow.ENV_OUT] = str(shadow_path)
    rows_eval = AutoSchedulerV8._emit_gate_v2_shadow(
        None, evaluation_result, scope="evaluation", extra_context={"task": "evaluation"}
    )
    rows_pred = AutoSchedulerV8._emit_gate_v2_shadow(
        None, evaluation_result, scope="prediction",
        extra_context={"round": "首次佐证", "task": "first_prediction_verification"},
    )
    os.environ.pop("PL5_GATE_V2_SHADOW", None)
    os.environ.pop(shadow.ENV_OUT, None)

    result_sha_after = sha(evaluation_result)
    blocks_sha_after = sha(blocks)
    drift_ok = (
        result_sha_before == result_sha_after
        and blocks_sha_before == blocks_sha_after
        and evaluation_result == snapshot
    )

    records = [json.loads(x) for x in shadow_path.read_text("utf-8").splitlines() if x.strip()]
    crosstab = Counter(
        f"{r['legacy']['verdict']} -> {r['gate_v2']['verdict']}" for r in records
    )
    reasons = Counter(r["divergence"]["code"] for r in records)

    summary = {
        "generated_at": "2026-12-26",
        "repo": str(REPO),
        "data_source": {
            "prediction_archive": "data/archive/prediction_archive.json",
            "raw_model_scores": "data/archive/raw_model_scores.jsonl",
            "periods": n_periods,
            "position_samples_archive": len(archive_rows),
            "position_samples_models": len(model_deltas["ensemble"]),
        },
        "zero_drift": {
            "ok": drift_ok,
            "evaluation_result_sha_before": result_sha_before,
            "evaluation_result_sha_after": result_sha_after,
            "legacy_blocks_sha_before": blocks_sha_before,
            "legacy_blocks_sha_after": blocks_sha_after,
            "off_mode_records": len(rows_off),
            "off_mode_file_written": off_path.exists(),
        },
        "shadow_writes": {
            "evaluation_records": len(rows_eval),
            "prediction_records": len(rows_pred),
            "jsonl_lines": len(records),
        },
        "legacy_vs_gate_v2": dict(sorted(crosstab.items())),
        "divergence_reasons": dict(sorted(reasons.items())),
        "traceability_sample": records[0] if records else None,
        "records": records,
    }
    (out_dir / "gate_v2_shadow_realdata.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "# gate_v2 影子双写·真实数据对照（2026-12-26）",
        "",
        f"- 仓库：`{REPO}`",
        f"- 数据：`prediction_archive.json` {n_periods} 期 / {len(archive_rows)} 个位置-期；"
        f"`raw_model_scores.jsonl` {len(model_deltas['ensemble'])} 个位置-期",
        f"- 生产同款接线方法：`AutoSchedulerV8._emit_gate_v2_shadow`（评估链 + 预测链各一次）",
        "",
        "## 1. 零漂移",
        "",
        "| 检查 | 结果 |",
        "|---|---|",
        f"| evaluation_result SHA256 前后一致 | {'PASS' if result_sha_before == result_sha_after else 'FAIL'} "
        f"|",
        f"| legacy 裁决块 SHA256 前后一致 | {'PASS' if blocks_sha_before == blocks_sha_after else 'FAIL'} |",
        f"| `off` 模式写入条数 | {len(rows_off)}（文件存在={off_path.exists()}）|",
        "",
        "## 2. 双写规模",
        "",
        f"- 评估链记录：{len(rows_eval)} 条；预测链记录：{len(rows_pred)} 条；"
        f"JSONL 共 {len(records)} 行",
        "",
        "## 3. 旧裁决 → gate_v2 裁决（同一输入）",
        "",
        "| 旧 → 新 | 条数 |",
        "|---|---|",
    ]
    for key, cnt in sorted(crosstab.items()):
        lines.append(f"| {key} | {cnt} |")
    lines += ["", "## 4. 分歧原因", "", "| 原因码 | 条数 |", "|---|---|"]
    for key, cnt in sorted(reasons.items()):
        lines.append(f"| `{key}` | {cnt} |")
    lines += [
        "",
        "## 5. 可追溯性",
        "",
        "每条记录均含：`legacy`（旧裁决原样）、`gate_v2`/`gate_v2_explore`（新三态）、",
        "`evidence`（n / delta_sum / sigma）、`divergence`（agree + 原因码 + 说明）、",
        "`decision_authority=legacy`、`applied=false`。样例见 JSON 的 `traceability_sample`。",
    ]
    (out_dir / "gate_v2_shadow_realdata.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({k: summary[k] for k in ("zero_drift", "shadow_writes", "legacy_vs_gate_v2")},
                     ensure_ascii=False, indent=2))
    return 0 if drift_ok and len(rows_off) == 0 and len(records) > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
