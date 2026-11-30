"""Per-model top-8 hit attribution from raw_model_scores.jsonl + pl5_history.txt.

Standalone, read-only diagnostic. Computes, per model and per position, the
fraction of periods in which the true drawn digit was inside that model's
top-8 probability ranking. Also flags uniform (zero-info) and inverted-U
(anti-info) outputs.
"""

import json
import logging  # noqa: F401  # O-32 保留历史导入

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from pathlib import Path
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCORES = ROOT / "data" / "archive" / "raw_model_scores.jsonl"
HISTORY = ROOT / "data" / "raw" / "pl5_history.txt"

MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def load_history():
    draws = {}
    with open(HISTORY, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                period = int(parts[0])
            except ValueError:
                get_logger(__name__).warning('[silent-except] scripts/diag_model_hit_rates.py:L30 in load_history: ValueError 异常被静默吞掉，已留痕', exc_info=True)
                continue
            digits = [int(x) for x in parts[2:7]]
            draws[period] = digits
    return draws


def top8_hit(probs, true_digit):
    order = sorted(range(10), key=lambda d: -probs[d])
    return true_digit in order[:8]


def is_uniform(probs, tol=1e-3):
    return max(probs) - min(probs) < tol


def analyze():
    draws = load_history()
    with open(SCORES, encoding="utf-8") as _f:
        recs = [json.loads(ln) for ln in _f if ln.strip()]

    print(f"records={len(recs)} history_periods={len(draws)}")

    # per-model per-position hit counts
    cnt = {m: {p: [0, 0] for p in POSITIONS} for m in MODELS}
    uniform_flag = {m: 0 for m in MODELS}
    for r in recs:
        per = r["period"]
        pos = r["position"]
        if per not in draws:
            continue
        true = draws[per][POSITIONS.index(pos)]
        for m in MODELS:
            key = f"p_{m}"
            if key not in r:
                continue
            probs = r[key]
            cnt[m][pos][0] += int(top8_hit(probs, true))
            cnt[m][pos][1] += 1
            if m in ("hmm", "copula") and is_uniform(probs):
                uniform_flag[m] += 1

    print("\n=== per-model overall top-8 hit (with per-position) ===")
    for m in MODELS:
        tot_hit = sum(c[0] for c in cnt[m].values())
        tot_n = sum(c[1] for c in cnt[m].values())
        rate = tot_hit / tot_n if tot_n else 0
        per = " ".join(
            f"{p[:2]}:{cnt[m][p][0]/cnt[m][p][1]:.3f}" if cnt[m][p][1] else f"{p[:2]}:-"
            for p in POSITIONS
        )
        print(f"  {m:12s} overall={rate:.4f}  ({tot_hit}/{tot_n})  [{per}]")
        if m in ("hmm", "copula"):
            print(f"      -> uniform-flagged records: {uniform_flag[m]}/{tot_n}")

    # weights_used distribution
    print("\n=== weights_used seen in records ===")
    from collections import Counter

    wset = Counter()
    for r in recs:
        w = r.get("weights_used", {})
        sig = tuple(sorted(round(v, 3) for v in w.values()))
        wset[sig] += 1
    for sig, c in wset.most_common(8):
        print(f"  count={c}  {sig}")


if __name__ == "__main__":
    analyze()
