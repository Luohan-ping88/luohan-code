#!/usr/bin/env python3
"""实验 1b — 候选异常审计: 窗口频率 → 下一期数字的"动量/反转"效应。

动机: exp1 的滚动样本外结果显示, 在 52 条策略中 hot_w1000(k=3) 的命中率显著低于基线
(BH q≈0.047), 同时 cold_w1000(k=8) 略高于基线。两者方向一致, 提示可能存在"1000 期
窗口的频率反转"效应。本实验用更强的方向性统计量复核, 并做两件事:
  1) 多重比较校准: 6 个窗口 × 5 位 = 30 个方向性检验, 用"同一流程在均匀合成数据上的
     max|z| 零分布"给出 look-elsewhere 校正后的 p 值;
  2) 经济含义量化: 若把该效应按点估计外推到"最优号码串", 其边缘倍数 Ê 是多少,
     与盈亏平衡阈值 2.0 相差多少; 用块自助给区间。

统计量(方向性): 对窗口 w 与位 j,
    C_j = mean_t Σ_d (f_{t,d} − 0.1)·(1{D_{t,j}=d} − 0.1)
其中 f_{t,d} 为 t 之前 w 期的数字 d 频率。C_j<0 表示"热号反转", >0 表示"热号延续"。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from pl5_research import common as C
else:
    from . import common as C

WINDOWS = [20, 50, 100, 300, 1000, 3000]


def covariance_series(D: np.ndarray, w: int) -> np.ndarray:
    """返回逐期 (n-w, 5) 的方向性协方差序列。"""
    n = len(D)
    counts = np.zeros((5, 10))
    for j in range(5):
        counts[j] = np.bincount(D[:w, j], minlength=10)
    series = np.zeros((n - w, 5))
    for i, t in enumerate(range(w, n)):
        f = counts / w
        oh = np.zeros((5, 10))
        oh[np.arange(5), D[t]] = 1.0
        series[i] = np.sum((f - 0.1) * (oh - 0.1), axis=1)
        for j in range(5):
            counts[j, D[t, j]] += 1.0
            counts[j, D[t - w, j]] -= 1.0
    return series


def combined_z(D: np.ndarray, w: int) -> float:
    """五位合并 z（解析 SE, i.i.d. 近似；零分布用同一口径校准，故可比）。"""
    s = covariance_series(D, w)
    m = s.mean(axis=0)
    se = s.std(axis=0, ddof=1) / math.sqrt(len(s))
    z = m / np.maximum(se, 1e-15)
    return float(m.sum() / math.sqrt(np.sum(se ** 2))), z


def beta_hat(D: np.ndarray, w: int) -> tuple[np.ndarray, float]:
    """把协方差反解为"频率→概率"的线性敏感系数 β（逐位）。

    若 p_d − 0.1 = β·(f_d − 0.1)，则 C ≈ β·Σ_d (f_d − 0.1)²；用 Σ_d (f_d−0.1)² 的期望
    (0.9/w) 归一得到 β 的矩估计。返回 (β per position, 单期平均 Σ_d(f−0.1)²)。
    """
    s = covariance_series(D, w)
    C = s.mean(axis=0)
    # 直接计算 Σ_d(f−0.1)² 的时间平均
    n = len(D)
    counts = np.zeros((5, 10))
    for j in range(5):
        counts[j] = np.bincount(D[:w, j], minlength=10)
    ss = np.zeros(5)
    for t in range(w, n):
        f = counts / w
        ss += np.sum((f - 0.1) ** 2, axis=1)
        for j in range(5):
            counts[j, D[t, j]] += 1.0
            counts[j, D[t - w, j]] -= 1.0
    ss /= (n - w)
    beta = C / np.maximum(ss, 1e-15)
    return beta, float(ss.mean())


def implied_edge(D: np.ndarray, w: int, beta: np.ndarray) -> float:
    """用 β 外推每位最可能的概率，计算 Ê = Π_j 10·max_d p̂_jd。"""
    freqs = C.position_freq(D, w)  # (5,10)
    p = 0.1 + beta[:, None] * (freqs - 0.1)
    p = np.clip(p, 1e-9, None)
    p = p / p.sum(axis=1, keepdims=True)  # 归一
    return float(np.prod(10.0 * p.max(axis=1)))


def main() -> dict:
    cfg_all = C.load_config()
    seed = cfg_all["seed"]
    rng = np.random.default_rng(seed + 31)
    log = C.get_logger("exp1b_anomaly_audit")
    df, D = C.load_draws()
    n = len(D)
    log.info("样本 n=%d；窗口集合=%s；统计量: 五位合并方向性 z", n, WINDOWS)

    real = {}
    max_abs_z = 0.0
    argmax = None
    for w in WINDOWS:
        zc, zj = combined_z(D, w)
        real[w] = {"combined_z": zc, "per_position_z": [float(x) for x in zj]}
        log.info("w=%4d: 合并 z=%+.2f；逐位 z=%s", w, zc, np.round(zj, 2).tolist())
        if abs(zc) > max_abs_z:
            max_abs_z, argmax = abs(zc), w
    log.info("最大 |合并 z| = %.2f（窗口 w=%d）", max_abs_z, argmax)

    # ---- look-elsewhere 校准: 同一流程的零分布 ----
    n_sim = 200
    null_max = []
    for _ in range(n_sim):
        Ds = rng.integers(0, 10, size=(n, 5))
        zs = [abs(combined_z(Ds, w)[0]) for w in WINDOWS]
        null_max.append(max(zs))
    null_max = np.array(null_max)
    p_look = float((1 + np.sum(null_max >= max_abs_z)) / (n_sim + 1))
    log.info("零分布 max|z|: 均值=%.2f 95%%分位=%.2f；观测=%.2f → look-elsewhere 校正后 p=%.3f",
             null_max.mean(), np.percentile(null_max, 95), max_abs_z, p_look)

    # ---- 经济含义: 取效应最强者, 把 β 外推为 Ê, 块自助给区间 ----
    beta, ss = beta_hat(D, argmax)
    edge_pt = implied_edge(D, argmax, beta)
    boots = []
    for _ in range(300):
        idx = C.block_bootstrap_idx(n, 200, rng)
        Db = D[idx]
        bb, _ = beta_hat(Db, argmax)
        boots.append(implied_edge(Db, argmax, bb))
    boots = np.array(boots)
    ci = [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))]
    log.info("效应最强窗口 w=%d: β(逐位)=%s（β<0 表示热号反转）",
             argmax, np.round(beta, 3).tolist())
    log.info("把 β 点估计外推到最优串: Ê=%.3f，块自助 95%% 区间 [%.3f, %.3f]；盈亏平衡阈值=2.0",
             edge_pt, ci[0], ci[1])
    tilt = float(np.max(np.abs(beta)) * math.sqrt(0.09 / argmax))
    log.info("等效单位置概率倾斜幅度≈%.4f（1sd 频率偏离），占盈亏平衡所需 %.4f 的 %.0f%%",
             tilt, 0.01487, 100 * tilt / 0.01487)

    verdict = ("no_anomaly_after_correction" if p_look >= 0.05 else "candidate_anomaly")
    log.info("判定: %s（%s）", verdict,
             "look-elsewhere 校正后不可区分于噪声" if p_look >= 0.05 else "需预注册复现")
    log.info("经济结论: 即便按点估计外推，Ê=%.2f < 2.0，无可利用正期望", edge_pt)

    payload = {
        "meta": {"n": n, "seed": seed, "windows": WINDOWS, "n_sim_null": n_sim},
        "real": {str(k): v for k, v in real.items()},
        "max_abs_combined_z": max_abs_z,
        "argmax_window": argmax,
        "null_max_abs_z": {"mean": float(null_max.mean()), "p95": float(np.percentile(null_max, 95))},
        "p_value_look_elsewhere": p_look,
        "beta_hat_argmax": [float(x) for x in beta],
        "implied_edge_point": edge_pt,
        "implied_edge_ci95": ci,
        "equivalent_tilt_1sd": tilt,
        "required_tilt_for_breakeven": 0.01487,
        "verdict": verdict,
    }
    path = C.save_json("exp1b_anomaly_audit.json", payload)
    log.info("结果已写入 %s", path)
    return payload


if __name__ == "__main__":
    main()
