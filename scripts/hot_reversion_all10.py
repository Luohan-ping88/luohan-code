"""
全 10 数字「热后回调」分析（客户要求补全）
================================================
检验问题：
  某数字在窗口 t 变热（频率高于 i.i.d. 期望 0.1）后，
  在下一窗口 t+1 是否以高于 i.i.d. 基准的概率"回调"（频率下降/回归正常）？

关键统计框架（避免把 RTM 误判为信号）：
  - 在 i.i.d. 均匀(0.1) 下，热号天然高概率回调 —— 这叫"回归均值(RTM)"，纯偶然。
  - 真正的反持续(contrarian)结构 = 实测回调概率 **显著高于** i.i.d. RTM 基准。
  - 零分布由同长度 i.i.d. 蒙特卡洛模拟得到；10 个数字同时检验 → FDR-BH 校正。

输出：results/hot_reversion_all10.json
"""

import json

import numpy as np
import pandas as pd
from scipy import stats

np.random.seed(20260815)
POS = ["wan", "qian", "bai", "shi", "ge"]
DATA = pd.read_csv("data/processed/pl5_processed.csv", encoding="utf-8")
DIGITS = np.arange(10)
P = 0.1  # 单数字 i.i.d. 期望频率
N_MC = 20000  # 蒙特卡洛零分布样本数


def window_freq(series, W):
    """非重叠窗口的频率矩阵 [n_win, 10]"""
    n = len(series)
    m = n // W
    arr = series.values[: m * W].reshape(m, W)
    cnt = np.zeros((m, 10), dtype=int)
    for d in range(10):
        cnt[:, d] = (arr == d).sum(axis=1)
    return cnt  # 每行一窗口，每列一数字出现次数


def reversal_prob(freq, hot_mask, defn):
    """
    freq: [n_win, 10] 计数
    hot_mask: bool [n_win, 10]，标记该(窗口,数字)在 t 是否热
    返回每数字的 (n_hot, 观测回调概率)
    """
    n_win = freq.shape[0]
    rev = {d: [] for d in DIGITS}
    for t in range(n_win - 1):
        for d in DIGITS:
            if not hot_mask[t, d]:
                continue
            f_t = freq[t, d]
            f_next = freq[t + 1, d]
            if defn == "drop":
                rev[d].append(1 if f_next < f_t else 0)
            elif defn == "normal":
                rev[d].append(1 if f_next <= W * P else 0)
    out = {}
    for d in DIGITS:
        v = rev[d]
        out[d] = (len(v), (np.mean(v) if v else np.nan))
    return out


def iid_baseline_reversal(freq, hot_mask, W, defn):
    """
    解析 i.i.d. 基准：conditioned on freq_t=f,
      P(revert) = P(Bin(W,0.1) < f)  (defn=drop) 或 P(Bin(W,0.1) <= W*P) (defn=normal)
    对观测到的 hot 窗口频率做平均（=RTM 期望）。
    """
    base = {d: [] for d in DIGITS}
    for t in range(freq.shape[0] - 1):
        for d in DIGITS:
            if not hot_mask[t, d]:
                continue
            f = freq[t, d]
            if defn == "drop":
                p = stats.binom.cdf(f - 1, W, P)
            else:
                p = stats.binom.cdf(int(W * P), W, P)
            base[d].append(p)
    return {d: (len(v), float(np.mean(v)) if v else np.nan) for d, v in base.items()}


def _counts_matrix(n_win, W):
    """向量化：一条 i.i.d. 序列 → 窗口×数字 计数矩阵 [n_win,10]"""
    sim = np.random.randint(0, 10, size=(n_win, W))
    cnt = np.empty((n_win, 10), dtype=int)
    for d in range(10):
        cnt[:, d] = (sim == d).sum(axis=1)
    return cnt


def mc_null(freq_shape, W, hot_mask, defn):
    """
    蒙特卡洛（向量化）：模拟 N_MC 条同长度 i.i.d. 序列，
    对每条计算每数字的热后回调概率，得到零分布 [N_MC,10]。
    """
    n_win, _ = freq_shape
    expected = W * P
    totals = np.zeros((N_MC, 10))
    counts = np.zeros((N_MC, 10))
    for s in range(N_MC):
        cnt = _counts_matrix(n_win, W)
        hot = cnt > expected
        hot_prev = hot[:-1]  # [n_win-1, 10]
        if defn == "drop":
            revert = cnt[1:] < cnt[:-1]  # 下一窗口计数下降
        else:
            revert = cnt[1:] <= expected
        sel = hot_prev  # 仅在 t 热的(窗口,数字)上统计
        for d in range(10):
            m = sel[:, d]
            counts[s, d] += int(m.sum())
            totals[s, d] += int(revert[m, d].sum())
    prob = np.where(counts > 0, totals / np.maximum(counts, 1), np.nan)
    return prob  # [N_MC, 10]


def analyze_position(pos, W, defn):
    series = DATA[pos]
    freq = window_freq(series, W)
    expected = W * P
    hot_mask = freq > expected  # 严格高于期望 = 热
    obs = reversal_prob(freq, hot_mask, defn)
    base = iid_baseline_reversal(freq, hot_mask, W, defn)
    null = mc_null(freq.shape, W, hot_mask, defn)
    rows = []
    np.array([obs[d][1] for d in DIGITS])
    null_mean = np.nanmean(null, axis=0)
    null_std = np.nanstd(null, axis=0)
    # 经验 p 值（双侧 |obs-baseline|）：基于零分布
    for d in DIGITS:
        n_hot, o = obs[d]
        _, b = base[d]
        nm = null_mean[d]
        ns = null_std[d]
        # 经验两尾 p：null 中 |x-nm| >= |o-nm| 的比例
        diff = np.abs(null[:, d] - nm)
        p_emp = float(np.mean(diff >= abs(o - nm))) if n_hot > 0 else np.nan
        z = (o - nm) / ns if (ns and not np.isnan(ns)) else 0.0
        rows.append(
            {
                "digit": int(d),
                "n_hot": int(n_hot),
                "obs_reversal": round(float(o), 4) if not np.isnan(o) else None,
                "iid_rtm_baseline": round(float(b), 4) if not np.isnan(b) else None,
                "excess": round(float(o - b), 4) if (not np.isnan(o) and not np.isnan(b)) else None,
                "mc_null_mean": round(float(nm), 4) if not np.isnan(nm) else None,
                "z": round(float(z), 3),
                "p_value": round(p_emp, 4) if not np.isnan(p_emp) else None,
            }
        )
    # FDR-BH 校正（仅对有效 p）
    pvals = np.array([r["p_value"] for r in rows], dtype=float)
    valid = ~np.isnan(pvals)
    adj = np.full_like(pvals, np.nan)
    if valid.sum() > 0:
        adj[valid] = stats.false_discovery_control(pvals[valid], method="bh")
    for i, r in enumerate(rows):
        r["fdr"] = round(float(adj[i]), 4) if valid[i] else None
    return rows


def pooled_analyze(W, defn):
    """跨 5 位置合并（把每个位置的窗口视为独立观测）"""
    freqs = [window_freq(DATA[p], W) for p in POS]
    # 合并所有窗口×数字（按位置分别判定 hot，再合并计数）
    all_obs_hot = []
    all_base = []
    all_obs_rev = []
    for freq in freqs:
        exp = W * P
        hot = freq > exp
        n_win = freq.shape[0]
        for t in range(n_win - 1):
            for d in DIGITS:
                if not hot[t, d]:
                    continue
                f_t = freq[t, d]
                f_next = freq[t + 1, d]
                o = (1 if (f_next < f_t) else 0) if defn == "drop" else (1 if f_next <= exp else 0)
                b = (
                    stats.binom.cdf(f_t - 1, W, P)
                    if defn == "drop"
                    else stats.binom.cdf(int(exp), W, P)
                )
                all_obs_rev.append(o)
                all_base.append(b)
                all_obs_hot.append(1)
    obs_pool = float(np.mean(all_obs_rev)) if all_obs_rev else np.nan
    base_pool = float(np.mean(all_base)) if all_base else np.nan
    # 蒙特卡洛 pooled 零分布（向量化，逐位置逐模拟）
    null_probs = []
    for _ in range(N_MC):
        tot = 0
        cnt_n = 0
        for freq in freqs:
            n_win = freq.shape[0]
            cnt = _counts_matrix(n_win, W)
            exp = W * P
            hot = cnt > exp
            hot_prev = hot[:-1]
            if defn == "drop":
                revert = cnt[1:] < cnt[:-1]
            else:
                revert = cnt[1:] <= exp
            m = hot_prev  # [n_win-1,10] 全数字合并
            cnt_n += int(m.sum())
            tot += int(revert[m].sum())
        null_probs.append(tot / cnt_n if cnt_n else np.nan)
    null_probs = np.array(null_probs)
    nm = float(np.nanmean(null_probs))
    ns = float(np.nanstd(null_probs))
    p_emp = (
        float(np.mean(np.abs(null_probs - nm) >= abs(obs_pool - nm)))
        if not np.isnan(obs_pool)
        else np.nan
    )
    return {
        "n_hot": len(all_obs_hot),
        "obs_reversal": round(obs_pool, 4) if not np.isnan(obs_pool) else None,
        "iid_rtm_baseline": round(base_pool, 4) if not np.isnan(base_pool) else None,
        "excess": (
            round(obs_pool - base_pool, 4)
            if (not np.isnan(obs_pool) and not np.isnan(base_pool))
            else None
        ),
        "mc_null_mean": round(nm, 4),
        "z": round((obs_pool - nm) / ns, 3) if ns else 0.0,
        "p_value": round(p_emp, 4) if not np.isnan(p_emp) else None,
    }


result = {
    "meta": {
        "N": len(DATA),
        "positions": POS,
        "P_expect": P,
        "note": "hot=count>W*0.1; drop=下一窗口计数下降; normal=下一窗口计数<=期望",
    },
    "per_position": {},
    "pooled": {},
}

for W in (10, 15):
    result["per_position"][W] = {}
    for defn in ("drop", "normal"):
        key = f"{W}_{defn}"
        result["per_position"][W][defn] = {p: analyze_position(p, W, defn) for p in POS}
    result["pooled"][W] = {defn: pooled_analyze(W, defn) for defn in ("drop", "normal")}

with open("results/hot_reversion_all10.json", "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)

# 控制台摘要
print("=" * 70)
print(f"全 10 数字热后回调分析  N={len(DATA)}  热定义=count>W*0.1")
print("=" * 70)
for W in (10, 15):
    print(f"\n##### 窗口 W={W} #####")
    for defn in ("drop", "normal"):
        pool = result["pooled"][W][defn]
        print(
            f"  [{defn}] 跨位置合并: 热窗口数={pool['n_hot']}  实测回调={pool['obs_reversal']}  "
            f"i.i.d.RTM基准={pool['iid_rtm_baseline']}  超额={pool['excess']}  "
            f"z={pool['z']}  p={pool['p_value']}"
        )
        print("     逐数字(实测 | 基准 | 超额 | FDR):")
        for p in POS:
            print(
                f"       {p:5s}:",
                "  ".join(
                    f"{r['digit']}:{r['obs_reversal']}/{r['iid_rtm_baseline']}/{r['excess']}/fdr={r['fdr']}"
                    for r in result["per_position"][W][defn][p]
                ),
            )
print("\nDONE")
