"""PL5 权重治理评审器（建议 ③）—— 多套权重方案的诚实比较。

背景（2026-10-19 六模型实测定论）：
- 18 项检验 BH-FDR(q=0.05) 后零显著偏离 → 6 模型全部与均匀不可区分；
- ensemble(fused) Brier 0.9101 / NLL 2.3454 **劣于均匀参考**（0.9000 / 2.3026）；
- 损害源是 itransformer：mean_max_p=0.301（期望0.1）、ECE=0.2354，
  却在 weights_used 里拿到 0.22~0.54。

因此「怎么加权」比「换什么模型」更值得评审。本模块：
1. 在历史逐模型分数上重放多套权重方案（当前 / 等权 / itransformer 限 0.10 /
   向均匀收缩 / 逐模型留一）；
2. 用 NLL / Brier / ECE 与均匀红线比较，并对「当前方案 vs 候选」做配对置换检验；
3. 多方案多重比较走 BH-FDR(q=0.05)；
4. 结果写 models/weight_set_recommendation.json，**applied=false**——
   是否落到 models/evaluation_feedback.json 必须由人工拍板（生产权重不动）。

数据源：data/archive/raw_model_scores.jsonl（逐模型 10 维概率）
        data/processed/pl5_processed.csv（实际开奖）
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from src.core.evaluation.optimization_gate import DEFAULT_Q, bh_fdr, paired_permutation_test
from src.core.models.base_model import N_DIGITS, POSITION_KEYS, ece_top1
from src.core.models.uniform_reference import UNIFORM_BRIER, UNIFORM_NLL, beats_uniform

PROJECT_ROOT = Path(__file__).resolve().parents[3]  # .../src/core/evaluation -> F:\PL5
SCORES_PATH = PROJECT_ROOT / "data" / "archive" / "raw_model_scores.jsonl"
PROCESSED_CSV_PATH = PROJECT_ROOT / "data" / "processed" / "pl5_processed.csv"
RECOMMENDATION_PATH = PROJECT_ROOT / "models" / "weight_set_recommendation.json"

MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
DEFAULT_ALPHA_CAP = 0.10      # itransformer 权重上限候选值
DEFAULT_SHRINK = 0.5          # 向均匀(等权)收缩系数: w' = (1-λ)w + λ·uniform


# ---------------------------------------------------------------- 数据结构


@dataclass
class SchemeResult:
    """单套权重方案的评估结果（越小越好的指标为主）。"""

    scheme: str
    n: int
    hit1: float
    hit3: float
    hit8: float
    ece: float
    brier: float
    nll: float
    mean_max_p: float
    per_period_nll: list[float] = field(default_factory=list)
    beats_uniform: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


# ---------------------------------------------------------------- 权重方案


def _normalize(w: dict[str, float]) -> dict[str, float]:
    used = {k: max(0.0, float(v)) for k, v in w.items() if k in MODELS}
    total = sum(used.values())
    if total <= 0:
        return {k: 1.0 / len(MODELS) for k in MODELS}
    return {k: v / total for k, v in used.items()}


def scheme_equal(_w: dict[str, float]) -> dict[str, float]:
    return {k: 1.0 / len(MODELS) for k in MODELS}


def scheme_current(w: dict[str, float]) -> dict[str, float]:
    return _normalize(w)


def scheme_cap_itransformer(w: dict[str, float], cap: float = DEFAULT_ALPHA_CAP) -> dict[str, float]:
    """itransformer 权重封顶，余量按原比例重分配给其余模型。"""
    w = _normalize(w)
    if w.get("itransformer", 0.0) <= cap:
        return w
    rest = {k: v for k, v in w.items() if k != "itransformer"}
    rest_total = sum(rest.values())
    if rest_total <= 0:
        return {k: 1.0 / len(MODELS) for k in MODELS}
    out = {k: v / rest_total * (1.0 - cap) for k, v in rest.items()}
    out["itransformer"] = cap
    return out


def scheme_shrink_uniform(w: dict[str, float], lam: float = DEFAULT_SHRINK) -> dict[str, float]:
    """向等权收缩 λ：λ=0 保持原方案，λ=1 退化为等权。"""
    w = _normalize(w)
    return {k: (1 - lam) * w.get(k, 0.0) + lam / len(MODELS) for k in MODELS}


def scheme_drop(model: str) -> Callable[[dict[str, float]], dict[str, float]]:
    """留一法：剔除某个模型后其余按原比例重分配。"""

    def _f(w: dict[str, float]) -> dict[str, float]:
        w = _normalize(w)
        rest = {k: v for k, v in w.items() if k != model}
        total = sum(rest.values())
        if total <= 0:
            return {k: 1.0 / len(MODELS) for k in MODELS}
        out = {k: v / total for k, v in rest.items()}
        out[model] = 0.0
        return out

    return _f


def default_schemes() -> dict[str, Callable[[dict[str, float]], dict[str, float]]]:
    return {
        "current": scheme_current,
        "equal": scheme_equal,
        f"cap_itransformer_{DEFAULT_ALPHA_CAP}": scheme_cap_itransformer,
        f"shrink_uniform_{DEFAULT_SHRINK}": scheme_shrink_uniform,
        **{f"drop_{m}": scheme_drop(m) for m in MODELS},
    }


# ---------------------------------------------------------------- 数据与评估


def load_records(scores_path: Path = SCORES_PATH, csv_path: Path = PROCESSED_CSV_PATH) -> list[dict]:
    """读逐模型分数并与开奖对齐；只保留 6 模型 10 维齐全且开奖已知的记录。"""
    actuals_df = pd.read_csv(csv_path, usecols=["period", *POSITION_KEYS],
                             dtype={c: int for c in POSITION_KEYS})
    actuals_df["period"] = actuals_df["period"].astype(str)
    actuals = {r.period: (r.wan, r.qian, r.bai, r.shi, r.ge) for r in actuals_df.itertuples()}

    out: list[dict] = []
    for line in Path(scores_path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        period = str(raw.get("period", ""))
        pos = raw.get("position")
        if period not in actuals or pos not in POSITION_KEYS:
            continue
        probas = {}
        ok = True
        for m in MODELS:
            pv = raw.get(f"p_{m}")
            pv = np.asarray(pv, dtype=float) if pv else np.array([])
            if pv.shape != (N_DIGITS,):
                ok = False
                break
            probas[m] = pv
        if not ok:
            continue
        out.append({
            "period": period,
            "position": pos,
            "probas": probas,
            "weights": dict(raw.get("weights_used") or {}),
            "digit": int(actuals[period][POSITION_KEYS.index(pos)]),
        })
    return out


def _fuse(probas: dict[str, np.ndarray], weights: dict[str, float]) -> np.ndarray:
    """加权融合后归一（与生产口径一致：线性加权 + 归一）。"""
    fused = np.zeros(N_DIGITS, dtype=float)
    total = 0.0
    for m, w in weights.items():
        if w > 0 and m in probas:
            fused += float(w) * probas[m]
            total += float(w)
    return (fused / total) if total > 0 else np.full(N_DIGITS, 1.0 / N_DIGITS)


def evaluate_scheme(name: str, scheme: Callable[[dict[str, float]], dict[str, float]],
                    records: list[dict]) -> SchemeResult:
    """在全部 k 图上重放某套权重方案，产出聚合指标 + 逐期 NLL（供配对检验）。"""
    fused_rows: list[np.ndarray] = []
    digits: list[int] = []
    by_period_nll: dict[str, list[float]] = {}
    for rec in records:
        w = scheme(rec["weights"])
        p = _fuse(rec["probas"], w)
        fused_rows.append(p)
        digits.append(rec["digit"])
        by_period_nll.setdefault(rec["period"], []).append(
            -math.log(max(p[rec["digit"]], 1e-12)))

    P = np.stack(fused_rows)                       # (n, 10)
    y = np.array(digits, dtype=int)
    onehot = np.eye(N_DIGITS)[y]
    order = np.argsort(-P, axis=1)
    per_period = [float(np.mean(v)) for _, v in sorted(by_period_nll.items())]

    verdict = beats_uniform(
        brier=float(np.mean(np.sum((P - onehot) ** 2, axis=1))),
        nll=float(-np.mean(np.log(np.clip(P[np.arange(len(y)), y], 1e-12, 1.0)))),
    )
    return SchemeResult(
        scheme=name,
        n=len(y),
        hit1=float(np.mean(order[:, 0] == y)),
        hit3=float(np.mean([y[i] in order[i, :3] for i in range(len(y))])),
        hit8=float(np.mean([y[i] in order[i, :8] for i in range(len(y))])),
        ece=float(ece_top1(P.reshape(-1, 1, N_DIGITS), y.reshape(-1, 1))),
        brier=verdict["checks"]["brier"]["value"],
        nll=verdict["checks"]["nll"]["value"],
        mean_max_p=float(np.mean(P.max(axis=1))),
        per_period_nll=per_period,
        beats_uniform=bool(verdict["beats_uniform"]),
    )


# ---------------------------------------------------------------- 评审主流程


def run(
    scores_path: Path = SCORES_PATH,
    csv_path: Path = PROCESSED_CSV_PATH,
    out_path: Path = RECOMMENDATION_PATH,
    q: float = DEFAULT_Q,
    n_perm: int = 2000,
    dry_run: bool = False,
) -> dict[str, Any]:
    """评审全部候选权重方案，产出推荐（applied=false）。"""
    records = load_records(scores_path, csv_path)
    if len(records) < 200:
        raise RuntimeError(f"对齐记录仅 {len(records)} 条（<200），不足以支撑权重评审")

    schemes = default_schemes()
    results = {name: evaluate_scheme(name, fn, records) for name, fn in schemes.items()}
    baseline = results["current"]

    # 每期 NLL 越小越好 → 取负做“越大越好”的分数，进入置换 + BH-FDR
    comparisons: dict[str, dict[str, Any]] = {}
    pvals: list[float] = []
    names: list[str] = []
    for name, r in results.items():
        if name == "current":
            continue
        perm = paired_permutation_test(
            [-v for v in baseline.per_period_nll],
            [-v for v in r.per_period_nll],
            n_perm=n_perm, seed=42,
        )
        comparisons[name] = perm
        pvals.append(perm["p_value"])
        names.append(name)
    rejects, qvals = bh_fdr(pvals, q=q) if pvals else ([], [])

    rows = []
    for name, rej, qv in zip(names, rejects, qvals):
        r = results[name]
        perm = comparisons[name]
        rows.append({
            "scheme": name,
            "brier": round(r.brier, 6),
            "nll": round(r.nll, 6),
            "ece": round(r.ece, 6),
            "hit1": round(r.hit1, 4),
            "hit8": round(r.hit8, 4),
            "mean_max_p": round(r.mean_max_p, 4),
            "delta_nll_vs_current": round(r.nll - baseline.nll, 6),
            "beats_uniform": r.beats_uniform,
            "perm_p": round(perm["p_value"], 6),
            "bh_q": round(qv, 6),
            "bh_reject": bool(rej),
        })
    rows.sort(key=lambda d: d["nll"])

    # 推荐：在“未越过均匀红线”的全员窘境下，退而取 NLL 最小且相对当前有改善者
    best = rows[0] if rows else None
    improved = [r for r in rows if r["delta_nll_vs_current"] < 0]
    recommendation = {
        "best_by_nll": best["scheme"] if best else None,
        "improves_over_current": [r["scheme"] for r in improved],
        "any_beats_uniform": [r["scheme"] for r in rows if r["beats_uniform"]],
        "bh_significant": [r["scheme"] for r in rows if r["bh_reject"]],
        "conclusion": (
            "没有任何权重方案越过均匀红线" if not any(r["beats_uniform"] for r in rows)
            else "存在越过均匀红线的方案，需复核是否为多重比较侥幸"
        ),
    }

    state: dict[str, Any] = {
        "schema": "weight_set_recommendation.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "n_records": len(records),
        "periods": len({r["period"] for r in records}),
        "uniform_redline": {"brier": UNIFORM_BRIER, "nll": round(UNIFORM_NLL, 6)},
        "baseline_current": {
            k: getattr(baseline, k) for k in ("n", "hit1", "hit3", "hit8", "ece", "brier", "nll", "mean_max_p")
        },
        "candidates": rows,
        "recommendation": recommendation,
        "applied": False,
        "note": "applied=false：是否写入 models/evaluation_feedback.json 需人工拍板",
    }
    if not dry_run:
        tmp = out_path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, out_path)
    return state


def main() -> int:
    ap = argparse.ArgumentParser(description="PL5 权重治理评审（旁路，不写生产权重）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--n-perm", type=int, default=2000)
    args = ap.parse_args()
    state = run(dry_run=args.dry_run, n_perm=args.n_perm)
    print(json.dumps({
        "n_records": state["n_records"],
        "periods": state["periods"],
        "uniform_redline": state["uniform_redline"],
        "current": state["baseline_current"],
        "top5_by_nll": [
            {k: r[k] for k in ("scheme", "nll", "brier", "ece", "delta_nll_vs_current", "bh_q", "beats_uniform")}
            for r in state["candidates"][:5]
        ],
        "recommendation": state["recommendation"],
        "written": not args.dry_run,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
