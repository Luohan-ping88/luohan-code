"""
机器偏振(持久/分段偏置) 针对性检验 —— 针对用户质疑「模型把局部窗口信号合并到全局、当正常波动排除」。

三把针对不同偏置形态的手术刀：
  A. CUSUM 累积偏差游走：检测「从某时点起持续存在的偏置」最有力。
     观测的累积(观测-期望)偏差 vs i.i.d. 随机游走包络(模拟零分布)对比。
  B. 变点检测(二元分割 + 置换零分布)：检测「频率在某时点跳变并保持」(=机器期切换偏振)。
  C. 功率声明：说清多小的偏置在当前 n=7691 下仍不可见(诚实边界)。

全部只读、可复跑。输出 results/machine_bias_detection.json。
"""

import json
from math import sqrt

import numpy as np
import pandas as pd
from scipy import stats

SEED = 20260815
rng = np.random.default_rng(SEED)

df = pd.read_csv("data/processed/pl5_processed.csv", encoding="utf-8")
digits = df[["wan", "qian", "bai", "shi", "ge"]].to_numpy(dtype=int)
n = len(digits)
P = 0.1
POS = ["wan", "qian", "bai", "shi", "ge"]
N_SIM = 3000  # CUSUM 零分布模拟
N_PERM = 2000  # 变点零分布置换
DIGITS = list(range(10))

t_arr = np.arange(1, n + 1)
sd_rw = np.sqrt(t_arr * P * (1 - P))  # 随机游走标准差


def best_split(y):
    """向量化二元分割：返回所有候选切点的 2-比例 t 统计量最大值与切分点(左段长度)。"""
    nn = len(y)
    if nn < 40:
        return 0.0, -1
    cum = np.cumsum(y.astype(float))  # cum[k] = sum y[:k+1]
    total = cum[-1]
    ks = np.arange(1, nn)  # 切分点 = 左段大小 k
    left_sum = cum[: nn - 1]
    left_mean = left_sum / ks
    right_mean = (total - left_sum) / (nn - ks)
    stat = np.sqrt(ks * (nn - ks) / nn) * np.abs(left_mean - right_mean)
    j = int(np.argmax(stat))
    return float(stat[j]), int(j + 1)


def cusum_metrics(y):
    cum = np.cumsum(y.astype(float) - P)
    norm = np.abs(cum / sd_rw)
    return float(np.max(norm)), float(cum[-1])  # 最大归一化游程, 末端净偏差


results = {
    "meta": {"n": n, "N_SIM": N_SIM, "N_PERM": N_PERM, "seed": SEED, "P": P, "positions": POS},
    "marginal": {},
    "cusum": {},
    "changepoint": {},
    "surviving_changepoints": [],
    "power": {},
}

# ── 边际频率 + 卡方均匀性(已知近似均匀, 这里留作基准) ──
for pi, p in enumerate(POS):
    x = digits[:, pi]
    cnt = np.bincount(x, minlength=10)
    marg = cnt / n
    chi2 = float(np.sum((cnt - n * P) ** 2 / (n * P)))
    results["marginal"][p] = {
        "freq": [round(float(v), 5) for v in marg],
        "chi2": chi2,
        "chi_p": float(stats.chi2.sf(chi2, 9)),
        "max_abs_dev_pp": round(float(np.max(np.abs(marg - P)) * 100), 3),
    }

# ── A. CUSUM + B. 变点 ──
for pi, p in enumerate(POS):
    x = digits[:, pi]
    for d in range(10):
        key = f"{p}_{d}"
        y = (x == d).astype(float)
        obs_norm, obs_end = cusum_metrics(y)
        # A: CUSUM 包络(模拟 i.i.d. 随机游走)
        sim = rng.integers(0, 10, size=(N_SIM, n), dtype=np.int8)
        ind = (sim == d).astype(float)
        cum = np.cumsum(ind - P, axis=1)
        sim_norm = np.max(np.abs(cum / sd_rw), axis=1)
        env99 = float(np.percentile(sim_norm, 99))
        env999 = float(np.percentile(sim_norm, 99.9))
        p_cusum = float(np.mean(sim_norm >= obs_norm))
        # B: 变点(置换零分布)
        obs_stat, obs_cp = best_split(y)
        null_stats = np.empty(N_PERM)
        for s in range(N_PERM):
            perm = rng.permutation(y)
            null_stats[s], _ = best_split(perm)
        p_cp = float(np.mean(null_stats >= obs_stat))
        # 偏置方向(切点前后频率差)
        if obs_cp > 0 and obs_cp < n:
            f_before = y[:obs_cp].mean()
            f_after = y[obs_cp:].mean()
        else:
            f_before = f_after = float(y.mean())
        results["cusum"][key] = {
            "obs_max_norm": round(obs_norm, 3),
            "env99": round(env99, 3),
            "env999": round(env999, 3),
            "p_vs_randomwalk": round(p_cusum, 4),
            "endpoint_excess": int(obs_end),
            "endpoint_z": round(obs_end / sqrt(n * P * (1 - P)), 3),
        }
        results["changepoint"][key] = {
            "obs_stat": round(obs_stat, 3),
            "null_mean": round(float(null_stats.mean()), 3),
            "null_p99": round(float(np.percentile(null_stats, 99)), 3),
            "p": round(p_cp, 4),
            "cp_index": obs_cp,
            "freq_before": round(float(f_before), 4),
            "freq_after": round(float(f_after), 4),
            "shift_pp": round(float((f_after - f_before) * 100), 3),
        }

# ── FDR-BH 校正(变点 50 个同时检验) ──
cp_keys = list(results["changepoint"].keys())
pvals = np.array([results["changepoint"][k]["p"] for k in cp_keys])
order = np.argsort(pvals)
m = len(pvals)
bh = np.ones(m)
prev = 1.0
for rank, idx in enumerate(order):
    val = min(prev, pvals[idx] * m / (rank + 1))
    bh[idx] = val
    prev = val
for i, k in enumerate(cp_keys):
    results["changepoint"][k]["fdr"] = round(float(bh[i]), 4)
    if bh[i] < 0.05 and pvals[i] < 0.05:
        results["surviving_changepoints"].append(
            {
                "key": k,
                "p": round(float(pvals[i]), 4),
                "fdr": round(float(bh[i]), 4),
                "cp_index": results["changepoint"][k]["cp_index"],
                "freq_before": results["changepoint"][k]["freq_before"],
                "freq_after": results["changepoint"][k]["freq_after"],
                "shift_pp": results["changepoint"][k]["shift_pp"],
            }
        )
# CUSUM 也做 FDR
cu_keys = list(results["cusum"].keys())
cpvals = np.array([results["cusum"][k]["p_vs_randomwalk"] for k in cu_keys])
order2 = np.argsort(cpvals)
bh2 = np.ones(m)
prev = 1.0
for rank, idx in enumerate(order2):
    val = min(prev, cpvals[idx] * m / (rank + 1))
    bh2[idx] = val
    prev = val
for i, k in enumerate(cu_keys):
    results["cusum"][k]["fdr"] = round(float(bh2[i]), 4)

# ── C. 功率声明(诚实边界) ──
za = 1.959963985
# 边际(持续偏置从开头): 单数字单位置 95%CI 半宽
moeb = za * sqrt(P * (1 - P) / n)
# 变点(偏置只在一半样本): 该半样本阈值更高
moecp = za * sqrt(P * (1 - P) / (n / 2))
min_cp = za * sqrt(P * (1 - P) / (n / 4))  # 偏置只在 1/4 样本(最坏)
results["power"] = {
    "marginal_min_detectable_bias_pp": round(float(moeb * 100), 3),
    "changepoint_half_sample_bias_pp": round(float(moecp * 100), 3),
    "changepoint_quarter_sample_bias_pp": round(float(min_cp * 100), 3),
    "note": (
        "低于上述阈值的持续/分段偏置在 n=%d 下统计上不可见。"
        "即：本检验能排除'偏置>阈值'的机器偏振，但无法排除'偏置<阈值'的细微波拉斯。"
        "这是样本量限制，不是数据均匀的证据。" % n
    ),
}

# ── 小结 ──
ncusum = sum(1 for k in cu_keys if results["cusum"][k]["fdr"] < 0.05)
ncp = len(results["surviving_changepoints"])
results["summary"] = {
    "cusum_fdr_significant": ncusum,
    "changepoint_fdr_significant": ncp,
    "max_cusum_excursion": round(max(results["cusum"][k]["obs_max_norm"] for k in cu_keys), 3),
    "max_cusum_env99": round(max(results["cusum"][k]["env99"] for k in cu_keys), 3),
    "max_changepoint_stat": round(max(results["changepoint"][k]["obs_stat"] for k in cp_keys), 3),
    "max_changepoint_null_p99": round(
        max(results["changepoint"][k]["null_p99"] for k in cp_keys), 3
    ),
    "verdict": (
        "未发现超过 i.i.d. 随机游走包络 / 置换零分布的持久或分段偏置"
        if (ncusum == 0 and ncp == 0)
        else "存在若干超过阈值的候选偏置，需进一步复核"
    ),
}

with open("results/machine_bias_detection.json", "w", encoding="utf-8") as f:
    json.dump(results, f, ensure_ascii=False, indent=2)

print("=== 机器偏振检验完成 ===")
print("CUSUM FDR 显著数:", ncusum, "/ 50")
print("变点 FDR 显著数:", ncp, "/ 50")
print(
    "最大 CUSUM 游程:",
    results["summary"]["max_cusum_excursion"],
    " vs 包络P99:",
    results["summary"]["max_cusum_env99"],
)
print(
    "最大变点 stat:",
    results["summary"]["max_changepoint_stat"],
    " vs 零分布P99:",
    results["summary"]["max_changepoint_null_p99"],
)
print("功率阈值(持续性偏置, pp):", results["power"]["marginal_min_detectable_bias_pp"])
print("功率阈值(半样本变点, pp):", results["power"]["changepoint_half_sample_bias_pp"])
print("存活变点:", results["surviving_changepoints"][:5])
print("判定:", results["summary"]["verdict"])
