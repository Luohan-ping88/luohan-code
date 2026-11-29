"""PL5 Conformal Prediction（建议 ⑤）—— 保边际覆盖的不确定性量化。

理论地位与前提（2026-10-19 中性化，解除 i.i.d. 决定论预设）：
排列五无方向性零假设（i.i.d.）是一个**可证伪的零假设**，由 iid_breakout_monitor
6 透镜持续检验（FDR），截至当前未显出可拒绝该零假设的证据。conformal prediction
的核心前提是 **exchangeability（可交换性）**——在零假设成立时天然满足；即使未来
监测链检出可拒绝证据（数据转非交换），conformal 结论的适用范围随之收缩，
由监测链（而非本模块）负责声张。因此它能给出「预测集合覆盖真值的边际概率
≥ 1-α」这种**有限样本、分布无关**的硬保证，不需要任何模型假设。

诚实边界（必须先讲清楚）：conformal 给的是**诚实的集合大小**，不是更高的命中率。
在模型无信息的排列五上（2026-10-19 实测：18 项 BH-FDR 后零显著偏离），
要实现 90% 边际覆盖，集合必然要覆盖约 9 个数字——这正是它诚实的地方：
把"我不确定"用数学表达出来，而不是编一个信号。

两种方法：
- Rank-based：非一致性得分 = 真值数字在降序概率中的名次 → 固定大小集合 top-k
- APS（Adaptive Prediction Sets）：得分 = 到真值为止的累计概率质量 → 逐期自适应大小

参考：Vovk et al. (2005) 保一致性预测；Angelopoulos & Bates (2023) 综述。
"""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from src.core.models.base_model import N_DIGITS

_PROB_EPS = 1e-12


# ---------------------------------------------------------------- 非一致性得分


def rank_score(proba: np.ndarray, y: np.ndarray) -> np.ndarray:
    """真值在降序概率中的 1-based 名次：越小越好（1=排第一）。"""
    p = np.asarray(proba, dtype=float)
    y_arr = np.asarray(y, dtype=int)
    if p.ndim != 2 or p.shape[1] != N_DIGITS:
        raise ValueError(f"proba 期望 (n,{N_DIGITS}), 实际 {p.shape}")
    if len(y_arr) != len(p):
        raise ValueError("proba 与 y 长度不一致")
    ranks = np.argsort(np.argsort(-p, axis=1), axis=1)          # 降序名次 0-based
    return (ranks[np.arange(len(y_arr)), y_arr] + 1).astype(float)


def aps_score(proba: np.ndarray, y: np.ndarray) -> np.ndarray:
    """到真值为止的累计概率质量（降序累加，含真值本身）：越小越好。"""
    p = np.asarray(proba, dtype=float)
    y_arr = np.asarray(y, dtype=int)
    if p.ndim != 2 or p.shape[1] != N_DIGITS:
        raise ValueError(f"proba 期望 (n,{N_DIGITS}), 实际 {p.shape}")
    order = np.argsort(-p, axis=1)
    sorted_p = np.take_along_axis(p, order, axis=1)
    cumsum = np.cumsum(sorted_p, axis=1)
    pos_of_y = np.argmax(order == y_arr[:, None], axis=1)
    return cumsum[np.arange(len(y_arr)), pos_of_y]


# ---------------------------------------------------------------- 校准


def _conformal_level(n: int, alpha: float) -> float:
    """有限样本校正的分位水平 ⌈(n+1)(1-α)⌉/n。"""
    return float(min(1.0, np.ceil((n + 1) * (1.0 - alpha)) / n))


def calibrate_rank(cal_scores: np.ndarray, alpha: float = 0.1) -> int:
    """rank 法阈值 k̂：⌈(n+1)(1-α)⌉/n 分位的上取整。"""
    s = np.asarray(cal_scores, dtype=float)
    if not (0 < alpha < 1):
        raise ValueError("alpha 必须在 (0,1)")
    if len(s) < 20:
        raise ValueError(f"校准集仅 {len(s)} 个样本（<20），保覆盖结论不成立")
    level = _conformal_level(len(s), alpha)
    return int(np.quantile(s, level, method="higher"))


def calibrate_aps(cal_scores: np.ndarray, alpha: float = 0.1) -> float:
    """APS 阈值 τ̂：同分位水平的累计质量阈值。"""
    s = np.asarray(cal_scores, dtype=float)
    if not (0 < alpha < 1):
        raise ValueError("alpha 必须在 (0,1)")
    if len(s) < 20:
        raise ValueError(f"校准集仅 {len(s)} 个样本（<20），保覆盖结论不成立")
    level = _conformal_level(len(s), alpha)
    return float(np.quantile(s, level, method="higher"))


# ---------------------------------------------------------------- 预测集


def predict_set_rank(proba_row: np.ndarray, k: int) -> np.ndarray:
    """rank 法预测集：概率最大的 k 个数字索引（降序）。"""
    p = np.asarray(proba_row, dtype=float).ravel()
    return np.argsort(-p)[:int(k)]


def predict_set_aps(proba_row: np.ndarray, tau: float) -> np.ndarray:
    """APS 预测集：累计质量首次达到 τ 之前的全部数字（降序）。"""
    p = np.asarray(proba_row, dtype=float).ravel()
    order = np.argsort(-p)
    cum = np.cumsum(p[order])
    k = int(np.searchsorted(cum, tau) + 1)
    return order[:max(1, min(len(order), k))]


def empirical_coverage(proba: np.ndarray, y: np.ndarray, *, k: int | None = None,
                       tau: float | None = None) -> dict[str, Any]:
    """在集合上算实际覆盖率与平均集合大小。"""
    if (k is None) == (tau is None):
        raise ValueError("必须且只能提供 k 或 tau 之一")
    sizes, hits = [], []
    for i in range(len(y)):
        s = predict_set_rank(proba[i], k) if k is not None else predict_set_aps(proba[i], tau)
        sizes.append(len(s))
        hits.append(bool(int(y[i]) in set(int(x) for x in s)))
    return {
        "coverage": float(np.mean(hits)) if hits else 0.0,
        "mean_set_size": float(np.mean(sizes)) if sizes else 0.0,
        "n": int(len(y)),
    }


# ---------------------------------------------------------------- 一键核验


@dataclass
class ConformalResult:
    method: str
    alpha: float
    target_coverage: float
    threshold: float
    calibration_size: int
    test_coverage: float
    mean_set_size: float
    meets_guarantee: bool
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_and_validate(
    p_cal: np.ndarray, y_cal: np.ndarray,
    p_test: np.ndarray, y_test: np.ndarray,
    alpha: float = 0.1, method: str = "rank",
    sigma_scale: float = 3.0,
) -> ConformalResult:
    """校准 + 在留出集上核验保覆盖结论。

    关于核验口径（重要）：conformal 给出的是**边际**覆盖保证
    P(y ∈ C(x)) ≥ 1-α，期望成立于所有可交换样本；单次有限样本上的实测覆盖率
    必然在其附近波动（二项标准误 √(α(1-α)/n)）。因此 `meets_guarantee` 以
    `sigma_scale`（默认 3σ）二项容差判定，避免把抽样噪声误当成覆盖失效。
    """
    if method not in ("rank", "aps"):
        raise ValueError("method 只支持 rank / aps")
    if method == "rank":
        k = calibrate_rank(rank_score(p_cal, y_cal), alpha)
        ev = empirical_coverage(p_test, y_test, k=k)
        thresh, kind = float(k), "k(集合大小)"
    else:
        tau = calibrate_aps(aps_score(p_cal, y_cal), alpha)
        ev = empirical_coverage(p_test, y_test, tau=tau)
        thresh, kind = float(tau), "tau(累计质量)"
    target = 1.0 - alpha
    n_test = max(int(ev["n"]), 1)
    se = float(np.sqrt(target * (1.0 - target) / n_test))
    tol = sigma_scale * se
    return ConformalResult(
        method=method, alpha=alpha, target_coverage=target,
        threshold=thresh, calibration_size=len(y_cal),
        test_coverage=ev["coverage"], mean_set_size=ev["mean_set_size"],
        meets_guarantee=bool(ev["coverage"] >= target - tol),
        note=(f"{kind}={thresh:.4f}；i.i.d. 下该集合对真值有 ≥{target:.0%} 的边际覆盖保证 "
              f"（有限样本、分布无关）。核验容差 {tol:.4f}（{sigma_scale:g}σ，n={n_test}）"),
    )


def sweep_alpha(p_cal: np.ndarray, y_cal: np.ndarray, p_test: np.ndarray, y_test: np.ndarray,
                alphas: list[float] | None = None, method: str = "rank") -> list[dict[str, Any]]:
    """扫一遍 α：诚实展示「想要的覆盖越高，集合必须越大」的代价曲线。"""
    alphas = alphas or [0.5, 0.3, 0.2, 0.1, 0.05]
    rows = []
    for a in alphas:
        rows.append(build_and_validate(p_cal, y_cal, p_test, y_test, alpha=a, method=method).to_dict())
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="PL5 conformal 保覆盖检查（需自备 scores jsonl）")
    ap.add_argument("--scores", default="data/archive/raw_model_scores.jsonl")
    ap.add_argument("--alpha", type=float, default=0.1)
    ap.add_argument("--method", default="rank", choices=["rank", "aps"])
    ap.add_argument("--cal-frac", type=float, default=0.5, help="前若干比例期号做校准集")
    args = ap.parse_args()


    from src.core.evaluation.weight_set_evaluator import MODELS, load_records

    records = load_records(Path(args.scores))
    periods = sorted({r["period"] for r in records})
    split = int(len(periods) * args.cal_frac)
    cal_p = set(periods[:split])
    rows = [(r, r["period"] in cal_p) for r in records]

    def stack(is_cal: bool):
        lp, ly = [], []
        for r, flag in rows:
            if flag != is_cal:
                continue
            w = {m: r["weights"].get(m, 0.0) for m in MODELS}
            tot = sum(w.values()) or 1.0
            fused = np.zeros(N_DIGITS, dtype=float)
            for m in MODELS:
                fused = fused + r["probas"][m] * (w[m] / tot)
            lp.append(fused / fused.sum())
            ly.append(r["digit"])
        return np.stack(lp), np.array(ly, dtype=int)

    p_cal, y_cal = stack(True)
    p_test, y_test = stack(False)
    res = build_and_validate(p_cal, y_cal, p_test, y_test, alpha=args.alpha, method=args.method)
    out = {
        "cal_periods": len(cal_p), "test_periods": len(periods) - len(cal_p),
        "cal_draws": int(len(y_cal)), "test_draws": int(len(y_test)),
        "result": res.to_dict(),
        "sweep": {r["alpha"]: {"threshold": r["threshold"],
                               "coverage": round(r["test_coverage"], 4),
                               "size": round(r["mean_set_size"], 2)}
                  for r in sweep_alpha(p_cal, y_cal, p_test, y_test, method=args.method)},
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
