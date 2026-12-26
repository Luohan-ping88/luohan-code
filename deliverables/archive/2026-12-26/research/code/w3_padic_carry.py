"""W3 · 10-adic 赋值 / 进位链确定性转导判据（特征工程 + 数学理论交叉）。

新数学对象：把一期开奖视为 Z/10^5 的元素 X_t，考察其 **10-adic 赋值过程**
    V_t = v_10(X_t − X_{t−1}) ∈ {0,1,…,5}
与 **进位链长度**
    C_t = #{末尾连续 9 的数字}(X_t) ∈ {0,…,5}
在 H0（X_t iid Uniform{0..99999}）下两者都有精确分布：
    P(V_t ≥ k) = 10^{−k},  P(C_t ≥ k) = 10^{−k}   (1 ≤ k ≤ 5)
这不是"相关性检验"，而是对**十进制进位/截断结构**的代数判据：任何"确定性进位链生成器"
（如 X_{t+1}=X_t+s, s 固定或取自小集合）都会让差分取值集合坍缩、V_t 集中到 s 的 10-adic 赋值。

三个层次：
1. 分布层：V_t、C_t 的多项式分箱卡方 + 逐 k 二项 z；
2. 序贯层：对「Δ≡0 (mod 10^k)」「X 末尾 k 个 9」下注的 anytime-valid e 过程（Ville）；
3. 否证层：差分取值支撑集 + 在线 mode 鞅（对"小数集增量转导"定向功效），配阳性对照。
"""

from __future__ import annotations

import math
import time

import numpy as np
from scipy import stats

import common as C

M = C.N_VALUES  # 1e5
BET_EPS = 0.5
MODE_EPS = 0.005
B_NULL = 200


def trailing_zeros_mod(x: np.ndarray, max_k: int = 5) -> np.ndarray:
    """v_10(x)：末尾 0 的个数；x=0 记为 max_k。"""
    out = np.zeros(len(x), dtype=np.int64)
    arr = np.asarray(x, dtype=np.int64).copy()
    nonzero = arr != 0
    for k in range(1, max_k + 1):
        hit = nonzero & (arr % 10 == 0)
        out[hit] += 1
        arr[hit] //= 10
    out[(np.asarray(x) % (10 ** max_k)) == 0] = max_k
    return out


def trailing_nines(x: np.ndarray, max_k: int = 5) -> np.ndarray:
    """末尾连续 9 的个数（0–5）。"""
    out = np.zeros(len(x), dtype=np.int64)
    arr = np.asarray(x, dtype=np.int64).copy()
    for _ in range(max_k):
        hit = arr % 10 == 9
        out[hit] += 1
        arr[hit] //= 10
    return out


def binomial_z(obs: int, n: int, p: float) -> dict:
    mu = n * p
    sd = math.sqrt(n * p * (1 - p))
    return {
        "observed": int(obs),
        "expected": round(mu, 3),
        "z": round((obs - mu) / sd, 3) if sd > 0 else None,
        "p_two_sided": float(2 * min(stats.binom.cdf(obs, n, p), stats.binom.sf(obs - 1, n, p))),
    }


def chisquare_bins(counts: list[int], probs: list[float]) -> dict:
    counts_arr = np.asarray(counts, dtype=np.float64)
    probs_arr = np.asarray(probs, dtype=np.float64)
    probs_arr = probs_arr / probs_arr.sum()
    exp = probs_arr * counts_arr.sum()
    stat = float(np.sum((counts_arr - exp) ** 2 / exp))
    dof = len(counts) - 1
    return {
        "counts": [int(c) for c in counts],
        "expected": [round(float(e), 2) for e in exp],
        "chi2": round(stat, 3),
        "dof": dof,
        "p": float(stats.chi2.sf(stat, dof)),
    }


def evalue_bet_modk(values: np.ndarray, k: int, eps: float = BET_EPS) -> np.ndarray:
    """对「X_t ≡ X_{t−1} (mod 10^k)」下注的 e 过程（H0 下鞅）。"""
    d = np.diff(values) % M
    hit = (d % (10 ** k)) == 0
    e = (1.0 - eps) + eps * (10 ** k) * hit.astype(np.float64)
    out = np.zeros(len(values))
    out[1:] = np.cumsum(np.log(e))
    return out


def evalue_bet_nines(values: np.ndarray, k: int, eps: float = BET_EPS) -> np.ndarray:
    """对「X_t 末尾 k 个 9」下注的 e 过程（H0 下鞅）。"""
    hit = trailing_nines(values) >= k
    e = (1.0 - eps) + eps * (10 ** k) * hit.astype(np.float64)
    out = np.cumsum(np.log(e))
    return out


def mode_martingale(values: np.ndarray, eps: float = MODE_EPS) -> tuple[np.ndarray, int, float]:
    """在线 mode 鞅：对「差分取当前历史众数」下注。

    q_t(a) = (1-eps)/M + eps·1{a = mode_{t-1}}  ⇒  e_t = (1-eps) + eps·M·1{命中}
    命中概率在 H0 下为 1/M，条件期望为 1。返回 (累计 log E, 命中次数, 最大单步 log e)。
    """
    d = np.diff(values) % M
    log_e = np.zeros(len(values))
    cnt: dict[int, int] = {}
    mode = -1
    best = 0
    hits = 0
    max_step = 0.0
    for t in range(1, len(values)):
        dv = int(d[t - 1])
        hit = dv == mode
        e = (1.0 - eps) + (eps * M if hit else 0.0)
        step = math.log(e)
        max_step = max(max_step, step)
        log_e[t] = log_e[t - 1] + step
        if hit:
            hits += 1
        c = cnt.get(dv, 0) + 1
        cnt[dv] = c
        if c > best or (c == best and (mode < 0 or dv < mode)):
            best = c
            mode = dv
    return log_e, hits, max_step


def main() -> None:
    t_start = time.time()
    d = C.load_draws()
    X = d.values
    n = len(X)
    diff = np.diff(X) % M
    payload: dict = {
        "workflow": "W3 10-adic valuation / carry-chain transducer",
        "env": C.dump_env(),
        "n_draws": n,
        "period_range": [d.period[0], d.period[-1]],
    }

    # ---------- 1. 分布层
    v10 = trailing_zeros_mod(diff)
    v10_bins = [int(np.sum(v10 == k)) for k in range(4)]
    v10_bins[3] = int(np.sum(v10 >= 3))  # 合并 k>=3，避免期望频数 <5
    probs = [0.9, 0.09, 0.009, 0.001]
    payload["v10_differences"] = {
        "support": [int(np.sum(v10 == k)) for k in range(6)],
        "merged_chisquare": chisquare_bins(v10_bins, probs),
        "cumulative": {f"P(V>={k})": binomial_z(int(np.sum(v10 >= k)), len(diff), 10 ** -k) for k in range(1, 6)},
    }

    v9 = trailing_nines(X)
    v9_bins = [int(np.sum(v9 == k)) for k in range(4)]
    v9_bins[3] = int(np.sum(v9 >= 3))
    payload["trailing_nines_draws"] = {
        "support": [int(np.sum(v9 == k)) for k in range(6)],
        "merged_chisquare": chisquare_bins(v9_bins, probs),
        "cumulative": {f"P(C>={k})": binomial_z(int(np.sum(v9 >= k)), n, 10 ** -k) for k in range(1, 6)},
    }

    # ---------- 2. 序贯层（任意时有效）
    rng = np.random.default_rng(C.SEED + 51)
    null_values = [rng.integers(0, M, size=n) for _ in range(B_NULL)]
    seq: dict = {}
    for k in range(1, 6):
        obs_log = float(np.max(evalue_bet_modk(X, k)))
        nul = np.array([float(np.max(evalue_bet_modk(v, k))) for v in null_values])
        seq[f"mod10^{k}"] = {
            "max_log_e": round(obs_log, 3),
            "max_e": round(float(np.exp(obs_log)), 3),
            "mc_p": C.mc_pvalue(nul, obs_log),
            "reject_log20": bool(obs_log >= np.log(20.0)),
        }
    for k in range(1, 6):
        obs_log = float(np.max(evalue_bet_nines(X, k)))
        nul = np.array([float(np.max(evalue_bet_nines(v, k))) for v in null_values])
        seq[f"nines_{k}"] = {
            "max_log_e": round(obs_log, 3),
            "max_e": round(float(np.exp(obs_log)), 3),
            "mc_p": C.mc_pvalue(nul, obs_log),
            "reject_log20": bool(obs_log >= np.log(20.0)),
        }
    payload["sequential_bets"] = seq

    # ---------- 3. 否证层：差分支撑集 + mode 鞅
    uniq, counts = np.unique(diff, return_counts=True)
    top = np.argsort(-counts)[:5]
    payload["difference_support"] = {
        "n_diffs": len(diff),
        "distinct": int(len(uniq)),
        "expected_distinct_null": round(M * (1 - (1 - 1 / M) ** len(diff)), 1),
        "max_frequency": int(counts.max()),
        "max_frequency_value": int(uniq[top[0]]),
        "top5": [[int(uniq[i]), int(counts[i])] for i in top],
        "coverage": {
            "distinct_needed_for_50pct": int(np.searchsorted(np.cumsum(np.sort(counts)[::-1]) / len(diff), 0.5) + 1),
            "distinct_needed_for_90pct": int(np.searchsorted(np.cumsum(np.sort(counts)[::-1]) / len(diff), 0.9) + 1),
        },
    }

    obs_log, hits, max_step = mode_martingale(X)
    nul_mode = np.array([float(np.max(mode_martingale(v)[0])) for v in null_values])
    payload["mode_martingale"] = {
        "eps": MODE_EPS,
        "max_log_e": round(float(np.max(obs_log)), 3),
        "mc_p": C.mc_pvalue(nul_mode, float(np.max(obs_log))),
        "hits": int(hits),
        "max_single_step_log_e": round(max_step, 3),
        "reject_log20": bool(np.max(obs_log) >= np.log(20.0)),
    }

    # ---------- 阳性对照：检测器必须能抓住确定性进位链转导
    rng = np.random.default_rng(C.SEED + 52)
    x = 12345
    fixed_inc = np.empty(n, dtype=np.int64)
    for i in range(n):
        fixed_inc[i] = x = (x + 12345) % M
    small_set = np.empty(n, dtype=np.int64)
    x = 777
    pattern = (7, 13, 7, 13, 7)
    for i in range(n):
        small_set[i] = x = (x + pattern[i % 5]) % M
    carry_gen = np.empty(n, dtype=np.int64)
    x = 1
    for i in range(n):
        # 确定性进位链：加 1 后做十进制数字反转（稳定的进位结构）
        x = (x + 1) % M
        s = f"{x:05d}"
        carry_gen[i] = int(s[::-1])
    controls = {}
    for name, arr in (("fixed_increment_12345", fixed_inc), ("small_set_{7,13}", small_set), ("increment_plus_digit_reversal", carry_gen)):
        lg, h, ms = mode_martingale(arr)
        controls[name] = {
            "mode_max_log_e": round(float(np.max(lg)), 3),
            "mode_hits": int(h),
            "distinct_diffs": int(len(np.unique(np.diff(arr) % M))),
            "v10_of_constant_diff": int(trailing_zeros_mod(np.array([12345]))[0]) if name.startswith("fixed") else None,
            "detected": bool(np.max(lg) >= np.log(20.0)),
        }
    payload["positive_controls"] = controls

    # 负例：iid 均匀不应被抓住
    payload["negative_control_uniform"] = {
        "mode_max_log_e": round(float(np.max(mode_martingale(null_values[0])[0])), 3),
        "detected": bool(np.max(mode_martingale(null_values[0])[0]) >= np.log(20.0)),
    }

    payload["elapsed_seconds"] = round(time.time() - t_start, 1)
    C.write_json("w3_padic_carry.json", payload)

    print("[v10 diff] ", payload["v10_differences"]["merged_chisquare"])
    print("[v9 draw] ", payload["trailing_nines_draws"]["merged_chisquare"])
    print("[seq bets]", {k: (v["max_log_e"], v["mc_p"]) for k, v in seq.items()})
    print("[support] ", payload["difference_support"])
    print("[mode]    ", payload["mode_martingale"])
    print("[controls]", controls)
    print("[neg]     ", payload["negative_control_uniform"])
    print("elapsed", payload["elapsed_seconds"])


if __name__ == "__main__":
    main()
