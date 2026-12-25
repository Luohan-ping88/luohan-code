"""校准脚本共用工具：真实数据装载 + 旧/新门控调用封装。

约定：
* ``PL5_REPO`` 指向**只读**仓库副本（默认 /tmp/verify，由 run_all.sh 创建）；
* 本目录所有脚本只读仓库、只写 ``calibration/results`` 与 ``calibration/figures``；
* 不导入 ``src.app``、不启动日循环、不触碰凭据。
"""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(os.environ.get("PL5_REPO", "/tmp/verify")).resolve()
OUT = Path(os.environ.get("CALIB_OUT", Path(__file__).resolve().parents[1] / "results")).resolve()
FIG = (OUT.parent / "figures").resolve()
OUT.mkdir(parents=True, exist_ok=True)
FIG.mkdir(parents=True, exist_ok=True)

if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
MODELS = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
UNIFORM_NLL = math.log(10.0)


# ──────────────────────────────────────────────────────────────
#  数据
# ──────────────────────────────────────────────────────────────
def load_processed() -> pd.DataFrame:
    return pd.read_csv(REPO / "data" / "processed" / "pl5_processed.csv")


def load_raw_model_scores() -> list[dict]:
    path = REPO / "data" / "archive" / "raw_model_scores.jsonl"
    rows = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if "p_stacking" in rec:
                rows.append(rec)
    return rows


def load_archive_rows() -> list[tuple[list[float], int]]:
    """与 ``no_signal_gate._archive_rows`` 同口径（优先 p_model，回退 fused_probs）。"""
    arch = json.loads((REPO / "data" / "archive" / "prediction_archive.json").read_text("utf-8"))
    out = []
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
            out.append((list(v / total), int(a)))
    return out


def model_deltas() -> dict[str, dict]:
    """六个模型候选在真实归档上的逐样本 ΔNLL（n≈530）。"""
    df = load_processed().set_index("period")
    rows = load_raw_model_scores()
    out = {m: [] for m in MODELS}
    out["ensemble"] = []
    n_used = 0
    for rec in rows:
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
        n_used += 1
    out["_n_rows"] = n_used
    return out


# ──────────────────────────────────────────────────────────────
#  统计
# ──────────────────────────────────────────────────────────────
def describe(deltas) -> dict:
    d = np.asarray([x for x in deltas if x is not None and math.isfinite(x)], dtype=float)
    n = int(d.size)
    if n == 0:
        return {"n": 0}
    mean = float(d.mean())
    sd = float(d.std(ddof=1)) if n > 1 else float("nan")
    t = mean / (sd / math.sqrt(n)) if sd > 0 else float("inf")
    return {
        "n": n,
        "mean": round(mean, 6),
        "sd": round(sd, 6),
        "t": round(t, 4),
        "sum": round(float(d.sum()), 6),
        "min": round(float(d.min()), 4),
        "max": round(float(d.max()), 4),
        "q999": round(float(np.quantile(d, 0.999)), 4),
        "kurtosis": round(float(pd.Series(d).kurt()), 3) if n > 3 else None,
    }


def old_verdict(deltas) -> dict:
    """旧口径：``proper_scoring_gate.summarize``（固定样本、单侧 t、α=0.05）。"""
    from src.core.evaluation import proper_scoring_gate as psg

    d = [float(x) for x in deltas if x is not None]
    return psg.decision_from_deltas(d)


def old_regime(deltas, policy=None) -> dict:
    """旧口径的拟合政策状态（FIT/HOLD/SHED/COLLECT）。"""
    from src.core.evaluation import proper_scoring_gate as psg
    from src.core.evaluation import regime_policy as rp

    d = [float(x) for x in deltas if x is not None]
    summary = psg.decision_from_deltas(d)
    return rp.decide(summary, policy=policy or {"min_samples": 100})


def new_verdict(deltas, track: str = "land", mme: float = 0.005, claim_id: str = "c") -> dict:
    """新口径：gate_v2 预测边际判据（σ 由样本估计，不用固定常数）。"""
    from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Track, evaluate

    d = [float(x) for x in deltas if x is not None]
    if not d:
        return {"verdict": "INCONCLUSIVE", "reasons": ["evidence_insufficient"]}
    ev = {"n": len(d), "delta_sum": float(np.sum(d)),
          "delta_sq_sum": float(np.sum(np.square(d))), "deltas": d}
    claim = ClaimSpec(claim_id=claim_id, claim_type=ClaimType.PREDICTION,
                      track=Track(track), mme=mme, reproducible=True, rollback_ready=True)
    return evaluate(claim, ev).to_dict()


def dump(name: str, payload) -> Path:
    path = OUT / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def wilson(k: int, n: int, z: float = 1.96) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(centre - half, 4), round(centre + half, 4)]
