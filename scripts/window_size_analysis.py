"""窗口宽度 W 选择分析（window_drift_30 检测器设计参数验证）。

客户问：30 期只是举例，最佳窗口宽度是多少？本脚本用三类证据回答：
  A. 解析/精确枚举：sd、z 分辨率、tie 率、|z|>2 误报期望、漂移检出功效（双侧）、
     趋势同号率零假设——全部随 W 变化，Bin(W,0.1) 精确枚举（非拟合非拍脑袋）。
  B. 真实历史校准验证：7739 期 × 300 个随机端点，逐 W 验证聚合读数是否贴合
     该 W 自己的零假设（检测器无偏性体检；任何 W 都不应系统性偏离）。
  C. 权衡结论：在「近期性-分辨率-tie失真-功效」间找平衡带（非预测增益——
     i.i.d. 下任何 W 的期望命中增益恒为 0，W 只是检测器设计参数）。

只读计算，不写任何生产文件；可复跑：venv/Scripts/python.exe scripts/window_size_analysis.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.analysis.window_drift import compute_window_drift, load_history_digits

P0 = 0.1
WINDOW_CANDIDATES = (10, 15, 20, 30, 40, 50, 60, 90, 120)
DELTAS = (0.02, 0.03, 0.05)  # 真实频率漂移幅度假设（+2pp/+3pp/+5pp）
N_ENDPOINTS = 300
SEED = 20261006


def bin_pmf(w: int, p: float) -> np.ndarray:
    k = np.arange(w + 1)
    logc = np.array(
        [math.log(math.comb(w, i)) for i in range(w + 1)], dtype=float
    )
    logpmf = logc + k * np.log(p) + (w - k) * np.log(1 - p)
    return np.exp(logpmf)


def diff_pmf(w: int, p_new: float, p_old: float) -> np.ndarray:
    """两独立 Bin(w,·) 之差的精确分布，值域 -w..w → 下标 0..2w。"""
    a, b = bin_pmf(w, p_new), bin_pmf(w, p_old)
    out = np.convolve(a, b[::-1])
    return out  # out[j] = P(new - old = j - w)


def exact_metrics(w: int) -> dict:
    sd = float(np.sqrt(2 * w * P0 * (1 - P0)))
    d0 = diff_pmf(w, P0, P0)
    idx = np.arange(-w, w + 1)
    tie = float(d0[idx == 0].sum())
    p_exceed2 = float(d0[np.abs(idx) / sd > 2.0].sum())
    # 趋势同号率零假设（3 窗，条件于两段差均非零）：numpy 三重外积精确枚举
    pm = bin_pmf(w, P0)
    A, B, C = pm[:, None, None], pm[None, :, None], pm[None, None, :]
    D1 = B - A  # c2-c1
    D2 = C - B  # c3-c2
    nz = (D1 != 0) & (D2 != 0)
    same = nz & (np.sign(D1) == np.sign(D2))
    p_nz = float((A * B * C)[nz].sum())
    p_same = float((A * B * C)[same].sum())
    trend_null = p_same / p_nz if p_nz > 0 else float("nan")
    # 漂移检出功效（双侧 |z|>2）：c_new~Bin(w,p0+δ), c_old~Bin(w,p0)
    powers = {}
    for delta in DELTAS:
        dd = diff_pmf(w, P0 + delta, P0)
        powers[delta] = float(dd[np.abs(idx) / sd > 2.0].sum())
    return {
        "w": w,
        "sd": sd,
        "z_res": 1.0 / sd,
        "tie_rate": tie,
        "p_exceed2": p_exceed2,
        "e_exceed2_50": 50 * p_exceed2,
        "trend_null": trend_null,
        "powers": powers,
        "delay_avg": w / 2.0,
        "delay_max": w,
    }


def real_history_calibration(w: int, digits: np.ndarray, periods: list[str]) -> dict:
    """300 个随机端点：聚合读数 vs 该 W 自身零假设（无偏性体检）。"""
    rng = np.random.default_rng(SEED + w)
    n = len(digits)
    lo, hi = 3 * w, n
    ends = rng.choice(np.arange(lo, hi), size=min(N_ENDPOINTS, hi - lo), replace=False)
    m = exact_metrics(w)
    ex2s, trs = [], []
    for e in ends:
        ins = compute_window_drift(digits[e - 3 * w : e], periods[e - 3 * w : e], window=w)
        if not ins.get("available"):
            continue
        agg = ins["aggregate"]
        ex2s.append(agg["n_exceed2"])
        if agg["trend_consistent_rate"] is not None:
            trs.append(agg["trend_consistent_rate"])
    return {
        "mean_ex2": float(np.mean(ex2s)),
        "exp_ex2": m["e_exceed2_50"],
        "se_ex2": float(np.std(ex2s) / np.sqrt(len(ex2s))),
        "mean_trend": float(np.mean(trs)),
        "exp_trend": m["trend_null"],
        "se_trend": float(np.std(trs) / np.sqrt(len(trs))),
        "n_endpoints": len(ex2s),
    }


def main() -> None:
    periods, digits = load_history_digits()
    n = len(digits)
    print(f"history n={n} last={periods[-1]}\n")

    hdr = (
        f"{'W':>4} {'sd':>6} {'z分辨率':>7} {'tie率':>6} {'E[|z|>2|50]':>11} "
        f"{'趋势零假设':>9} {'功效δ=2pp':>9} {'δ=3pp':>7} {'δ=5pp':>7} {'延迟均值':>7}"
    )
    print(hdr)
    print("-" * len(hdr))
    rows = []
    for w in WINDOW_CANDIDATES:
        m = exact_metrics(w)
        rows.append(m)
        print(
            f"{w:>4} {m['sd']:>6.3f} {m['z_res']:>7.3f} {m['tie_rate']:>6.3f} "
            f"{m['e_exceed2_50']:>11.2f} {m['trend_null']:>9.4f} "
            f"{m['powers'][0.02]:>9.4f} {m['powers'][0.03]:>7.4f} "
            f"{m['powers'][0.05]:>7.4f} {m['delay_avg']:>6.1f}期"
        )

    print("\n── 真实历史校准验证（300 随机端点 × 逐 W，读数 vs 该 W 自身零假设）──")
    print(f"{'W':>4} {'实测E[ex2]':>10} {'零假设':>7} {'偏离(se)':>10} {'实测趋势率':>10} {'零假设':>7} {'偏离(se)':>10} {'端点数':>6}")
    for w in WINDOW_CANDIDATES:
        c = real_history_calibration(w, digits, periods)
        d_ex = (c["mean_ex2"] - c["exp_ex2"]) / c["se_ex2"] if c["se_ex2"] > 0 else 0.0
        d_tr = (c["mean_trend"] - c["exp_trend"]) / c["se_trend"] if c["se_trend"] > 0 else 0.0
        print(
            f"{w:>4} {c['mean_ex2']:>10.2f} {c['exp_ex2']:>7.2f} {d_ex:>+9.1f}σ "
            f"{c['mean_trend']:>10.4f} {c['exp_trend']:>7.4f} {d_tr:>+9.1f}σ {c['n_endpoints']:>6}"
        )


if __name__ == "__main__":
    main()
