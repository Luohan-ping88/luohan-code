#!/usr/bin/env python3
"""P2 表示层 walk-forward 对照实验（离线；不写生产模型）。

与生产契约特征（171 列）**解耦**：本脚本用因果、可复现的紧凑特征
（逐位置 lag one-hot + 30 期频率 + 跨位置和值/跨度），在最后 N 期上做时间顺序
扩窗对照，回答一个唯一问题：**这些候选能否优于均匀基线**。

结果写 ``experiments/deep_walkforward/<ts>.json`` 与
``models/shadow/deep_candidates/registry.json``（影子登记，不晋升）。

用法::

    python scripts/deep_walkforward_eval.py --max-periods 900 \
        --candidates logreg,extra_trees --json-out /tmp/deep_wf.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

POSITIONS = ("wan", "qian", "bai", "shi", "ge")


def load_processed(path: Path) -> dict[str, np.ndarray]:
    import pandas as pd

    df = pd.read_csv(path, usecols=["period", *POSITIONS])
    df = df.sort_values("period").reset_index(drop=True)
    return {pos: df[pos].to_numpy(dtype=int) for pos in POSITIONS}


def build_features(digits: dict[str, np.ndarray], max_periods: int) -> tuple[np.ndarray, np.ndarray]:
    """构造逐位置因果特征与标签（t 期特征只用 <t 的数据）。"""
    n = len(digits["wan"])
    start = max(11, n - int(max_periods))
    feats: list[list[float]] = []
    labels: list[int] = []
    mat = np.stack([digits[p] for p in POSITIONS], axis=1)  # (n,5)
    for t in range(start, n):
        row: list[float] = []
        for pi, _pos in enumerate(POSITIONS):
            hist = mat[:t, pi]
            for lag in range(1, 11):
                onehot = [0.0] * 10
                onehot[int(hist[-lag])] = 1.0
                row.extend(onehot)
            win = hist[-30:]
            for d in range(10):
                row.append(float(np.mean(win == d)))
            # 遗漏值（最近一次出现距今期数，截断 30）
            for d in range(10):
                idx = np.where(hist[-30:] == d)[0]
                row.append(float(30 - idx[-1]) / 30.0 if idx.size else 1.0)
        # 跨位置：和值/跨度/重复数（用 t-1 期）
        prev = mat[t - 1]
        row.append(float(prev.sum()) / 45.0)
        row.append(float(prev.max() - prev.min()) / 9.0)
        row.append(float(len(set(prev.tolist()))) / 5.0)
        feats.append(row)
        labels.append(int(mat[t, 0]))  # 位置由 evaluate_position 替换
    return np.asarray(feats, dtype=float), np.asarray(labels, dtype=int)


def evaluate_position(
    X: np.ndarray,
    y: np.ndarray,
    *,
    candidates: list[str],
    min_train: int,
    test_block: int,
    max_folds: int,
) -> list[dict]:
    from src.core.models import deep_candidates as dc

    out = []
    for name in candidates:
        res = dc.walk_forward_eval(
            X,
            y,
            dc.CANDIDATE_FACTORIES[name],
            candidate=name,
            min_train=min_train,
            test_block=test_block,
            max_folds=max_folds,
        )
        res.gate = dc.gate_candidate(res)
        out.append(res.as_dict())
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="P2 walk-forward 候选对照（离线）")
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--max-periods", type=int, default=1200)
    ap.add_argument("--candidates", default="logreg,extra_trees,hist_gb,mlp")
    ap.add_argument("--positions", default="wan,ge")
    ap.add_argument("--min-train", type=int, default=500)
    ap.add_argument("--test-block", type=int, default=60)
    ap.add_argument("--max-folds", type=int, default=6)
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)

    root = Path(args.repo)
    processed = root / "data" / "processed" / "pl5_processed.csv"
    if not processed.exists():
        print(f"processed 不存在: {processed}", file=sys.stderr)
        return 2
    digits = load_processed(processed)
    X, _ = build_features(digits, args.max_periods)

    candidates = [c.strip() for c in args.candidates.split(",") if c.strip()]
    positions = [p.strip() for p in args.positions.split(",") if p.strip()]
    results: dict[str, list[dict]] = {}
    for pos in positions:
        y = digits[pos][-len(X):]
        results[pos] = evaluate_position(
            X,
            y,
            candidates=candidates,
            min_train=args.min_train,
            test_block=args.test_block,
            max_folds=args.max_folds,
        )

    verdicts = {}
    for pos, rows in results.items():
        for r in rows:
            verdicts[f"{pos}/{r['candidate']}"] = r["gate"]
    any_edge = any(v == "EDGE" for v in verdicts.values())
    payload = {
        "schema": "pl5.deep_walkforward/1.0",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "dataset": {
            "processed": str(processed),
            "max_periods": int(args.max_periods),
            "feature_note": "紧凑因果特征（lag one-hot/频率/遗漏/跨位置），非 171 契约特征",
            "n_rows": int(len(X)),
        },
        "protocol": {
            "min_train": args.min_train,
            "test_block": args.test_block,
            "max_folds": args.max_folds,
            "purge": 1,
            "split": "time_ordered_expanding_window",
        },
        "results": results,
        "verdicts": verdicts,
        "any_edge": any_edge,
        "no_skill_if_all_below_gate": not any_edge,
    }
    print(json.dumps({"verdicts": verdicts, "any_edge": any_edge}, ensure_ascii=False))

    out_dir = root / "experiments" / "deep_walkforward"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    (out_dir / f"{stamp}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # 影子登记（不晋升）：把评测结论写入影子目录，供 60 期影子流程消费
    try:
        from src.core.models import shadow_registry as sr

        models_dir = root / "models"
        for pos, rows in results.items():
            for r in rows:
                name = f"deep_{r['candidate']}_{pos}"
                sr.register_candidate(
                    name,
                    {"walkforward": r, "features": "compact_causal"},
                    models_dir=models_dir,
                )
    except Exception as e:  # 登记失败不影响实验产物
        print(f"[warn] 影子登记失败: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
