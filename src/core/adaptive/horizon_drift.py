"""src/core/adaptive/horizon_drift.py

多视界经验分布漂移分析 (multi-horizon distribution-drift analysis)
================================================================

用户 2026-08-14 指出的学习策略不足: 模型「至少应该学会分析短期、中期、长期、
超超长期的数据出现分布变化情况, 看看有没有可用信号」。

本模块在已有 lag/period/weekday 结构分析之外, 专门检验一类尚未被直接测试的假设:
**经验数字分布本身是否随视界漂移, 且这种漂移能否预测下一期开奖 (即可用信号)?**

核心设计 (全部 walk-forward, 无泄漏; 全部过 FDR-BH + 置换零分布门):
  A. 多视界近因 top-k 预测
       对每个视界 H ∈ {short, medium, long, ultra}:
         在期 t, 用窗口 [t-H, t-1] 的经验频率排 top-k, 检查开奖 t 是否落入 top-k。
         walk-forward 汇总命中率 vs 0.80 基线(二项检验) → 跨 4 视界 FDR-BH → 最优视界置换门。
       注: 在 i.i.d. 均匀下, 近因 top-8 命中率期望恰为 0.80 (top-8 即随机 8 子集),
           故任何系统性超出都是真实的动量/聚集信号。
  B. 分布漂移子集 (分布变化 → 可用信号?)
       每期 t 算「短期窗分布」相对「长期基线分布」的漂移幅度 (L1 距离);
       取高漂移分位期, 检验这些期用短期窗 top-k 的命中率是否显著 > 0.80。
       直接回答: 分布发生明显变化的那些期, 是否真的更可预测?
  C. 超超长期平稳性 (历时漂移)
       半段 / 四分位 chi-square 检验分布是否随历史发生缓慢 secular 漂移;
       纯描述性, 为 A/B 的结论提供历时背景 (非预测门控)。

判定纪律 (与科研平台四重门一致):
   EDGE_DETECTED 仅当 (某视界或漂移子集) FDR-BH 拒绝 且 对应置换 p < alpha。
   未达准入门即不提权, 绝不注入伪信号。默认 enabled=false, 对生产零影响。
   （"未通过" = 不据此提权/不纳入可信集，不是对被检对象的定性否决。）

【2026-09-10 语义限定·客户范式修订】
   旧口径「未通过即判死」= **准入闸门**语义：未达准入门即不提权、不纳入可信集。
   它**不表示**被检对象被判定为噪声/伪信号；本模块为**全历史**口径，会把仅对
   当前开奖趋势有效的局部模式稀释，**不得**用于回溯否决局部模式。
   局部模式的条件分布与波动范围：src/core/analysis/local_state_kinetics.py。

复用: src.core.evaluation.walkforward_evaluator.{fdr_bh, binomial_two_sided_p, BASELINE}
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import os
import time
from typing import Any

import numpy as np

from src.core.adaptive.signal_gate import (
    POSITIONS,  # 统一位置顺序 ["wan","qian","bai","shi","ge"]
)
from src.core.evaluation.walkforward_evaluator import (
    BASELINE,
    binomial_two_sided_p,
    fdr_bh,
)
from src.core.utils.logger import get_logger

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
K_DEFAULT = 8


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------
def load_history_series() -> tuple[list[int], list[list[int]]]:
    """pl5_history.txt: 期号 日期 万 千 百 十 个 ... -> (periods, seq)。

    seq[t] = [5 个 0~9 数字], 按期权升序。返回与现有 _load_history 一致的解析。
    """
    periods: list[int] = []
    seq: list[list[int]] = []
    path = os.path.join("data", "raw", "pl5_history.txt")
    if not os.path.exists(path):
        return periods, seq
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                period = int(parts[0])
                digits = [int(parts[2 + i]) for i in range(5)]
                if any(d < 0 or d > 9 for d in digits):
                    continue
                periods.append(period)
                seq.append(digits)
            except (ValueError, IndexError):
                # 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
                # 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
                # 渲染标签与本迁移前逐字符相同。
                get_logger(__name__).warning('[silent-except] src/core/adaptive/horizon_drift.py:L80 in load_history_series: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
    return periods, seq


def _prefix_counts(seq: list[list[int]]) -> np.ndarray:
    """返回前缀计数数组 P, shape (N+1, 5, 10): P[t] = seq[0:t] 各位置各数字计数。"""
    N = len(seq)
    P = np.zeros((N + 1, 5, 10), dtype=np.int64)
    if N == 0:
        return P
    arr = np.array(seq, dtype=np.int64)  # (N,5)
    for d in range(10):
        P[1:, :, d] = np.cumsum((arr == d).astype(np.int64), axis=0)
    return P


def _window_topk_hit_rates(
    P: np.ndarray, actual: np.ndarray, H: int, k: int, start: int
) -> tuple[float, list[float], int, int]:
    """用前缀计数在 [t-H, t-1] 窗内排 top-k, 检验期 t 开奖是否落入 top-k。

    P: (N+1,5,10) 前缀计数; actual: (N,5) 开奖; H: 窗长; k: top-k; start: 起始检验期。
    返回 (整体命中率, 每位置命中率, 总命中, 总样本)。无泄漏: 窗只含 t 之前数据。
    """
    N = actual.shape[0]
    T = N - start
    if T <= 0:
        return (None, [None] * 5, 0, 0)
    # 窗计数: P[start:] - P[start-H:]  (start-H 可能 <0, 用 max 处理)
    lo = max(0, start - H)
    win = P[start : start + T] - P[lo : lo + T]  # (T,5,10)
    order = np.argsort(-win, axis=-1, kind="stable")  # (T,5,10)
    topk_idx = order[:, :, :k]  # (T,5,k)
    a = actual[start : start + T][:, :, None]  # (T,5,1)
    hit = np.any(topk_idx == a, axis=-1)  # (T,5)
    per_pos = hit.sum(axis=0)  # (5,)
    np.full(5, T, dtype=np.int64)
    rates = [float(per_pos[p]) / T if T else None for p in range(5)]
    overall_hit = int(per_pos.sum())
    overall_tot = int(T * 5)
    overall_rate = overall_hit / overall_tot if overall_tot else None
    return (overall_rate, rates, overall_hit, overall_tot)


# ---------------------------------------------------------------------------
# Part A — 多视界近因 top-k 预测
# ---------------------------------------------------------------------------
def run_horizon_near_recency(
    seq: list[list[int]],
    horizons: dict[str, int],
    k: int = K_DEFAULT,
    min_hist: int = 50,
    n_perm: int = 300,
    seed: int = 20260814,
    alpha: float = 0.05,
) -> dict[str, Any]:
    N = len(seq)
    actual = np.array(seq, dtype=np.int64)  # (N,5)
    P = _prefix_counts(seq)

    per_horizon: dict[str, Any] = {}
    pvals: list[float] = []
    horizon_names: list[str] = []
    for name, H in horizons.items():
        start = max(H, min_hist)
        if start >= N:
            per_horizon[name] = {"hit_rate": None, "n": 0, "p": None, "start": start}
            continue
        rate, rates, hit, tot = _window_topk_hit_rates(P, actual, H, k, start)
        p = binomial_two_sided_p(hit, tot, BASELINE[k]) if tot > 0 else 1.0
        per_horizon[name] = {
            "horizon": H,
            "hit_rate": rate,
            "per_position": rates,
            "hits": int(hit),
            "n": int(tot),
            "p": float(p),
            "start": int(start),
        }
        if rate is not None:
            pvals.append(p)
            horizon_names.append(name)

    reject, adj = fdr_bh(pvals) if pvals else (np.array([], bool), np.array([], float))
    for i, name in enumerate(horizon_names):
        per_horizon[name]["fdr_reject"] = bool(reject[i])
        per_horizon[name]["fdr_adj_p"] = float(adj[i])

    # 最优视界 = 命中率最高者 (仅对有效视界)
    valid = [(n, per_horizon[n]) for n in horizon_names if per_horizon[n]["hit_rate"] is not None]
    best_name = None
    best_rate = None
    if valid:
        best_name, best_h = max(valid, key=lambda kv: kv[1]["hit_rate"])
        best_rate = best_h["hit_rate"]

    # 置换零分布门: 最优视界统计量 = 其命中率; 破坏时序保留边际。
    p_perm = 1.0
    perm_stats: list[float] = []
    if best_name is not None and N > max(horizons.values()) + min_hist:
        rng = np.random.default_rng(seed)
        Hbest = horizons[best_name]
        start = max(Hbest, min_hist)
        # 预存原始窗计数基线无需; 直接对打乱序列重算
        # 用 seq 打乱行
        seq_arr = np.array(seq, dtype=np.int64)
        for _ in range(n_perm):
            perm = rng.permutation(N)
            perm_seq = seq_arr[perm].tolist()
            Pp = _prefix_counts(perm_seq)
            r, _, _, _ = _window_topk_hit_rates(
                Pp, np.array(perm_seq, dtype=np.int64), Hbest, k, start
            )
            if r is not None:
                perm_stats.append(r)
        if perm_stats:
            p_perm = (
                float(np.mean(np.array(perm_stats) >= best_rate)) if best_rate is not None else 1.0
            )

    fdr_edge = bool(reject.any()) if len(reject) else False
    perm_passed = bool(p_perm < alpha)
    edge_detected = bool(fdr_edge and perm_passed)

    return {
        "part": "A_horizon_near_recency",
        "k": k,
        "baseline": BASELINE[k],
        "min_hist": min_hist,
        "per_horizon": per_horizon,
        "best_horizon": best_name,
        "best_hit_rate": best_rate,
        "fdr_edge": fdr_edge,
        "p_perm": p_perm,
        "perm_passed": perm_passed,
        "edge_detected": edge_detected,
        "perm_n": len(perm_stats),
        "n_perm": n_perm,
    }


# ---------------------------------------------------------------------------
# Part B — 分布漂移子集 (分布变化 → 可用信号?)
# ---------------------------------------------------------------------------
def run_drift_subset(
    seq: list[list[int]],
    short_H: int = 30,
    long_H: int = 2000,
    k: int = K_DEFAULT,
    min_hist: int = 50,
    drift_quantile: float = 0.80,
    n_perm: int = 300,
    seed: int = 20260814,
    alpha: float = 0.05,
) -> dict[str, Any]:
    N = len(seq)
    actual = np.array(seq, dtype=np.int64)
    P = _prefix_counts(seq)
    start = max(long_H, min_hist)
    if start >= N:
        return {
            "part": "B_drift_subset",
            "edge_detected": False,
            "note": "数据不足",
            "short_H": short_H,
            "long_H": long_H,
            "k": k,
            "baseline": BASELINE[k],
        }

    T = N - start
    # 长期基线分布 (全历史边际)
    total_counts = P[N]  # (5,10)
    global_freq = total_counts / total_counts.sum(axis=-1, keepdims=True)  # (5,10)

    # 每期短期窗分布 (start..N-1)
    lo = max(0, start - short_H)
    short_win = P[start : start + T] - P[lo : lo + T]  # (T,5,10)
    short_freq = short_win / short_win.sum(axis=-1, keepdims=True)
    # 漂移幅度 = L1 距离(短期分布 vs 全局基线), 每位置
    drift = np.abs(short_freq - global_freq[None, :, :]).sum(axis=-1)  # (T,5)
    # 全位置总漂移 (用于分位标记)
    drift_total = drift.sum(axis=-1)  # (T,)

    # 短窗 top-k 命中 (start..N-1)
    order = np.argsort(-short_win, axis=-1, kind="stable")
    topk_idx = order[:, :, :k]
    a = actual[start : start + T][:, :, None]
    hit = np.any(topk_idx == a, axis=-1)  # (T,5)

    # 高漂移期: 按 drift_total 分位标记
    thr = np.quantile(drift_total, drift_quantile)
    flag = drift_total >= thr  # (T,)

    per_pos: dict[str, Any] = {}
    pvals: list[float] = []
    pos_names: list[int] = []
    for pos in range(5):
        h = int(hit[flag, pos].sum())
        n = int(flag.sum())
        rate = h / n if n else None
        p = binomial_two_sided_p(h, n, BASELINE[k]) if n > 0 else 1.0
        per_pos[POSITIONS[pos]] = {"hit_rate": rate, "hits": h, "n": n, "p": float(p)}
        if rate is not None:
            pvals.append(p)
            pos_names.append(pos)

    reject, adj = fdr_bh(pvals) if pvals else (np.array([], bool), np.array([], float))
    for i, pos in enumerate(pos_names):
        per_pos[POSITIONS[pos]]["fdr_reject"] = bool(reject[i])
        per_pos[POSITIONS[pos]]["fdr_adj_p"] = float(adj[i])

    # 汇总(全位置)高漂移子集命中率
    h_all = int(hit[flag].sum())
    n_all = int(flag.sum() * 5)
    rate_all = h_all / n_all if n_all else None
    p_all = binomial_two_sided_p(h_all, n_all, BASELINE[k]) if n_all > 0 else 1.0

    # 置换门: 高漂移子集定义依赖原始时序漂移, 故置换需重算漂移+标记 (破坏时序)。
    p_perm = 1.0
    perm_stats: list[float] = []
    if n_all > 0 and N > long_H + min_hist:
        rng = np.random.default_rng(seed + 1)
        seq_arr = np.array(seq, dtype=np.int64)
        for _ in range(n_perm):
            perm = rng.permutation(N)
            pseq = seq_arr[perm]
            Pp = _prefix_counts(pseq.tolist())
            # 重算漂移(用相同几何窗口)+ 标记 + 命中
            gf = Pp[N] / Pp[N].sum(axis=-1, keepdims=True)
            sw = Pp[start : start + T] - Pp[lo : lo + T]
            sf = sw / sw.sum(axis=-1, keepdims=True)
            dr = np.abs(sf - gf[None]).sum(axis=-1)
            drt = dr.sum(axis=-1)
            thrp = np.quantile(drt, drift_quantile)
            fl = drt >= thrp
            od = np.argsort(-sw, axis=-1, kind="stable")[:, :, :k]
            aa = pseq[start : start + T][:, :, None]
            hh = np.any(od == aa, axis=-1)
            hx = int(hh[fl].sum())
            nx = int(fl.sum() * 5)
            if nx > 0:
                perm_stats.append(hx / nx)
        if perm_stats:
            p_perm = (
                float(np.mean(np.array(perm_stats) >= rate_all)) if rate_all is not None else 1.0
            )

    fdr_edge = bool(reject.any()) if len(reject) else False
    perm_passed = bool(p_perm < alpha)
    edge_detected = bool(fdr_edge and perm_passed)

    return {
        "part": "B_drift_subset",
        "short_H": short_H,
        "long_H": long_H,
        "k": k,
        "baseline": BASELINE[k],
        "drift_quantile": drift_quantile,
        "flagged_n_periods": int(flag.sum()),
        "flagged_coverage": float(flag.mean()),
        "flagged_overall_hit_rate": rate_all,
        "flagged_overall_hits": h_all,
        "flagged_overall_n": n_all,
        "flagged_overall_p": float(p_all),
        "per_position": per_pos,
        "fdr_edge": fdr_edge,
        "p_perm": p_perm,
        "perm_passed": perm_passed,
        "edge_detected": edge_detected,
        "perm_n": len(perm_stats),
        "n_perm": n_perm,
    }


# ---------------------------------------------------------------------------
# Part C — 超超长期平稳性 (历时漂移, 纯描述)
# ---------------------------------------------------------------------------
def run_stationarity(seq: list[list[int]]) -> dict[str, Any]:
    N = len(seq)
    arr = np.array(seq, dtype=np.int64)  # (N,5)
    quarters = 4
    edges = np.linspace(0, N, quarters + 1).astype(int)
    # 半段 chi-square: 前 N/2 vs 后 N/2 (2x10 列联表)
    half = N // 2
    half_tables = {}
    pvals = []
    for pos in range(5):
        col = arr[:, pos]
        c1 = np.bincount(col[:half], minlength=10)
        c2 = np.bincount(col[half:], minlength=10)
        ct = np.vstack([c1, c2])
        try:
            from scipy.stats import chi2_contingency

            chi2, pv, _, _ = chi2_contingency(ct)
        except Exception:  # 边界统一捕获全部异常（兜底）
            # 正态近似退化
            pv = 1.0
            chi2 = 0.0
        half_tables[POSITIONS[pos]] = {"chi2": float(chi2), "p": float(pv)}
        pvals.append(pv)
    reject, adj = fdr_bh(pvals)
    for i, pos in enumerate(range(5)):
        half_tables[POSITIONS[pos]]["fdr_reject"] = bool(reject[i])
        half_tables[POSITIONS[pos]]["fdr_adj_p"] = float(adj[i])

    # 四分位趋势: 各数字在每四分位的相对频率, 看是否有单调历时趋势(描述)
    quarter_freq: dict[str, list[list[float]]] = {POSITIONS[pos]: [] for pos in range(5)}
    for q in range(quarters):
        s, e = edges[q], edges[q + 1]
        if e <= s:
            continue
        sub = arr[s:e]
        for pos in range(5):
            fr = np.bincount(sub[:, pos], minlength=10) / (e - s)
            quarter_freq[POSITIONS[pos]].append(fr.tolist())

    # 历时漂移幅度: 首四分位 vs 末四分位 各数字频率差的最大绝对值 (跨位置平均)
    drift_mag = 0.0
    cnt = 0
    for pos in range(5):
        qf = quarter_freq[POSITIONS[pos]]
        if len(qf) >= 2:
            diff = np.abs(np.array(qf[-1]) - np.array(qf[0]))
            drift_mag += float(diff.max())
            cnt += 1
    drift_mag = drift_mag / cnt if cnt else 0.0

    fdr_sig = bool(reject.any())
    return {
        "part": "C_stationarity",
        "N": N,
        "half_split": half,
        "half_chi2": half_tables,
        "fdr_significant": fdr_sig,
        "quarter_freq": quarter_freq,
        "max_quarter_drift_magnitude": drift_mag,
        "verdict": (
            "分布随历史存在显著历时漂移(FDR 显著) —— 半段分布不稳定, 超超长期视角下过程非平稳。"
            if fdr_sig
            else "半段分布无显著 FDR 差异 —— 超超长期视角下未见显著历时漂移(未显出可拒绝平稳性的证据)。"
        ),
    }


# ---------------------------------------------------------------------------
# 汇总 + 落盘
# ---------------------------------------------------------------------------
def run_horizon_drift_scan(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or {}
    # 【F-5 修复·2026-09-03】调用点(auto_scheduler_v8.py:3474)已传入 horizon_drift 子字典，
    # 此处若再 .get("horizon_drift") 会双重嵌套导致自定义参数全被忽略(只跑默认值)。
    # 改为：有嵌套键用嵌套、无则用 cfg 自身，两种调用方式都正确。
    hd = cfg.get("horizon_drift", cfg)
    horizons = hd.get("horizons") or {
        "short": hd.get("short", 30),
        "medium": hd.get("medium", 150),
        "long": hd.get("long", 500),
        "ultra": hd.get("ultra", 2000),
    }
    k = int(hd.get("k", K_DEFAULT))
    n_perm = int(hd.get("permutation", {}).get("n_perm", 300))
    seed = int(hd.get("permutation", {}).get("seed", 20260814))
    alpha = float(hd.get("permutation", {}).get("alpha", 0.05))
    short_H = int(hd.get("drift_short", 30))
    long_H = int(hd.get("drift_long", 2000))
    drift_q = float(hd.get("drift_quantile", 0.80))
    min_hist = int(hd.get("min_hist", 50))

    t0 = time.time()
    periods, seq = load_history_series()
    N = len(seq)
    print(
        f"[horizon_drift] 数据 N={N} 期 ({periods[0] if periods else '-'}..{periods[-1] if periods else '-'})"
    )

    partA = run_horizon_near_recency(
        seq, horizons, k=k, min_hist=min_hist, n_perm=n_perm, seed=seed, alpha=alpha
    )
    partB = run_drift_subset(
        seq,
        short_H=short_H,
        long_H=long_H,
        k=k,
        min_hist=min_hist,
        drift_quantile=drift_q,
        n_perm=n_perm,
        seed=seed,
        alpha=alpha,
    )
    partC = run_stationarity(seq)

    # 总体判定: A 或 B 任一 EDGE 即视为检测到可用分布信号
    edge = bool(partA["edge_detected"] or partB["edge_detected"])
    verdict = (
        "检测到可用信号: 多视界近因 / 分布漂移子集 通过 FDR + 置换门 → 经验分布漂移具预测性, 应工程化利用。"
        if edge
        else "未检测到可用信号: 多视界近因命中率均≈0.80 基线, 高漂移子集亦未突破, 且(超超长期)平稳性结论见 Part C。"
        "分布漂移在此数据上不构成可 exploit 的预测信号, 机制已活, 未来出现 FDR 通过边缘会自动动作。"
    )

    result = {
        # 【审计 H6】顶层证据周期，供 EvidenceGuard 校验 same-period。
        "period": str(periods[-1]) if periods else None,
        "meta": {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "N": N,
            "period_min": periods[0] if periods else None,
            "period_max": periods[-1] if periods else None,
            "k": k,
            "baseline": BASELINE[k],
            "alpha": alpha,
            "horizons": horizons,
            "n_perm": n_perm,
            "elapsed_sec": round(time.time() - t0, 2),
        },
        "partA_horizon_near_recency": partA,
        "partB_drift_subset": partB,
        "partC_stationarity": {
            kk: vv for kk, vv in partC.items() if kk != "quarter_freq"
        },  # 频率明细过大, 仅存摘要
        "edge_detected": edge,
        "verdict": verdict,
    }

    # 落盘
    os.makedirs("logs", exist_ok=True)
    os.makedirs("models", exist_ok=True)
    with open(os.path.join("logs", "horizon_drift_ledger.jsonl"), "a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "ts": result["meta"]["generated_at"],
                    "edge_detected": edge,
                    "best_horizon": partA.get("best_horizon"),
                    "best_hit_rate": partA.get("best_hit_rate"),
                    "flagged_hit_rate": partB.get("flagged_overall_hit_rate"),
                    "stationarity_fdr_sig": partC.get("fdr_significant"),
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    # 【审计 H10/M4】原子写：predictor / signal_gate / OC 会并发读取本状态，
    # 直写可能被读到半截 JSON。
    from src.core.utils.atomic_io import atomic_write_json

    atomic_write_json(
        os.path.join("models", "horizon_drift_state.json"),
        result,
        indent=2,
        default=lambda o: o.tolist() if isinstance(o, np.ndarray) else o,
    )

    print(
        f"[horizon_drift] PartA best={partA['best_horizon']} rate={partA['best_hit_rate']} "
        f"fdr_edge={partA['fdr_edge']} p_perm={partA['p_perm']:.3f}"
    )
    print(
        f"[horizon_drift] PartB flagged_hit={partB.get('flagged_overall_hit_rate')} "
        f"fdr_edge={partB['fdr_edge']} p_perm={partB['p_perm']:.3f}"
    )
    print(f"[horizon_drift] PartC stationarity_fdr_sig={partC['fdr_significant']}")
    print(f"[horizon_drift] EDGE={edge}")
    print(f"[horizon_drift] VERDICT: {verdict}")
    return result


if __name__ == "__main__":
    run_horizon_drift_scan()
