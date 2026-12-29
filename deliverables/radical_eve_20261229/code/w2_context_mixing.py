"""方向 2（高风险高回报）：B12 上下文混合压缩 e 过程。

路线图 B12 事前登记（2026-12-29 轮，早于本轮）：**压缩器开销 < 0.05 bit/期** 才有资格
谈 δ=0.2 的检出。本轮把「开销」精确定义为 iid 均匀上 `mean_t log2(10·q_t(x_t))`
（= 每期超出 `log2 10` 的冗余），并给出「开销—功效」Pareto 前沿。

两个预测器（都可预测、都归一 ⇒ e_t = 10·q_t(x_t) 为鞅，任意时有效）：
  A. 朴素 Dirichlet 回退：q_d = (cnt_d + λ q_{d−1})/(n_d + λ)。深上下文会「饿死」
     escape 质量，导致 iid 上严重过度自信（负开销的反面：低概率事件上巨额损失）。
  B. PPM-C + exclusion：q_d(x) = cnt[x]/(n+D)（x 在上下文出现过），escape = D/(n+D)，
     逃逸时排除已解释符号，底层在剩余符号上均匀。工业标准压缩器形态。

收缩：q ← (1−π)/10 + π·q（π 越小越保守）。

产物：results/w2_context_mixing.json
"""

from __future__ import annotations

import json
import math

import numpy as np

import eve_common as C


# ------------------------------------------------------------------ 预测器 A


def backoff_log_evalue(seq: np.ndarray, depth: int, lam: float, pi: float,
                       alphabet: int = 10) -> np.ndarray:
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    counts: list[dict[tuple, np.ndarray]] = [dict() for _ in range(depth + 1)]
    log_e = np.zeros(n, dtype=np.float64)
    acc = 0.0
    for t in range(n):
        x = int(seq[t])
        q = 1.0 / alphabet
        ctxs: list[tuple] = []
        for d in range(1, min(depth, t) + 1):
            ctx = tuple(int(v) for v in seq[t - d:t])
            ctxs.append(ctx)
            cnt = counts[d].get(ctx)
            if cnt is None:
                continue
            q = (cnt[x] + lam * q) / (cnt.sum() + lam)
        q = (1.0 - pi) / alphabet + pi * q
        acc += math.log(alphabet * q)
        log_e[t] = acc
        for d, ctx in enumerate(ctxs, start=1):
            cnt = counts[d].get(ctx)
            if cnt is None:
                cnt = np.zeros(alphabet, dtype=np.float64)
                counts[d][ctx] = cnt
            cnt[x] += 1.0
    return log_e


def backoff_normalization(seq: np.ndarray, depth: int, lam: float, pi: float) -> float:
    seq = np.asarray(seq, dtype=np.int64)
    alphabet = 10
    counts: list[dict[tuple, np.ndarray]] = [dict() for _ in range(depth + 1)]
    worst = 0.0
    for t in range(len(seq)):
        q = np.full(alphabet, 1.0 / alphabet)
        ctxs: list[tuple] = []
        for d in range(1, min(depth, t) + 1):
            ctx = tuple(int(v) for v in seq[t - d:t])
            ctxs.append(ctx)
            cnt = counts[d].get(ctx)
            if cnt is None:
                continue
            q = (cnt + lam * q) / (cnt.sum() + lam)
        q = (1.0 - pi) / alphabet + pi * q
        worst = max(worst, abs(float(q.sum()) - 1.0))
        for d, ctx in enumerate(ctxs, start=1):
            cnt = counts[d].get(ctx)
            if cnt is None:
                cnt = np.zeros(alphabet, dtype=np.float64)
                counts[d][ctx] = cnt
            cnt[int(seq[t])] += 1.0
    return worst


# ------------------------------------------------------------------ 预测器 B


def _ppm_q(counts: dict, seq: np.ndarray, t: int, depth: int, pi: float,
           alphabet: int = 10) -> np.ndarray:
    """PPM-C + exclusion。质量守恒：每层把 total 全部下发（见 notes）。

    修正记录：第一版用「上下文的全部计数 n」作分母、只分发未被排除符号的计数，
    造成 escape 质量泄漏（实测 Σq−1 最大 0.204，且 iid 上出现 −1.25 bit/期的伪「负开销」）。
    正确做法是用被排除后仍可用符号的有效计数 n_eff，使 (n_eff + D)/(n_eff + D) = 1。
    """
    q = np.zeros(alphabet, dtype=np.float64)
    remaining = np.ones(alphabet, dtype=bool)
    total = 1.0
    for d in range(min(depth, t), -1, -1):
        ctx = tuple(int(v) for v in seq[t - d:t])
        cnt = counts[d].get(ctx)
        if cnt is None:
            continue
        mask = remaining & (cnt > 0)
        D = int(mask.sum())
        if D == 0:
            continue
        n_eff = float(cnt[mask].sum())
        q[mask] += total * cnt[mask] / (n_eff + D)
        total *= D / (n_eff + D)
        remaining &= ~mask
        if total <= 1e-15:
            break
    k = int(remaining.sum())
    if k > 0:
        q[remaining] += total / k
    else:
        q += total / alphabet
    if pi < 1.0:
        q = (1.0 - pi) / alphabet + pi * q
    return q


def ppm_log_evalue(seq: np.ndarray, depth: int, pi: float, alphabet: int = 10) -> np.ndarray:
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    counts: list[dict[tuple, np.ndarray]] = [dict() for _ in range(depth + 1)]
    log_e = np.zeros(n, dtype=np.float64)
    acc = 0.0
    for t in range(n):
        x = int(seq[t])
        q = _ppm_q(counts, seq, t, depth, pi, alphabet)
        acc += math.log(alphabet * max(q[x], 1e-300))
        log_e[t] = acc
        for d in range(0, min(depth, t) + 1):
            ctx = tuple(int(v) for v in seq[t - d:t])
            cnt = counts[d].get(ctx)
            if cnt is None:
                cnt = np.zeros(alphabet, dtype=np.float64)
                counts[d][ctx] = cnt
            cnt[x] += 1.0
    return log_e


def ppm_normalization(seq: np.ndarray, depth: int, pi: float) -> float:
    seq = np.asarray(seq, dtype=np.int64)
    counts: list[dict[tuple, np.ndarray]] = [dict() for _ in range(depth + 1)]
    worst = 0.0
    for t in range(len(seq)):
        q = _ppm_q(counts, seq, t, depth, pi)
        worst = max(worst, abs(float(q.sum()) - 1.0))
        for d in range(0, min(depth, t) + 1):
            ctx = tuple(int(v) for v in seq[t - d:t])
            cnt = counts[d].get(ctx)
            if cnt is None:
                cnt = np.zeros(10, dtype=np.float64)
                counts[d][ctx] = cnt
            cnt[int(seq[t])] += 1.0
    return worst


# ------------------------------------------------------------------ 工具


def overhead_bits_per_period(log_e: np.ndarray) -> float:
    """每期**超出** log2(10) 的位数（= 编码开销，正数代表比均匀差）。

    e 值为 log E_t = Σ log(10 q_t(x_t))；由 Jensen，iid 均匀下 E[log(10 q(X))] ≤ 0，
    故 Σ log(10 q) ≤ 0，开销 = −Σ log2(10 q)/n ≥ 0。
    （第一版把「累计和的均值」当作「每期均值」，且漏了负号，导致 −856 bit/期 这类伪读数；
    已在本轮修正，保留为真实实现失败记录。）
    """
    return float(-log_e[-1] / (len(log_e) * math.log(2.0)))


def power_at(log_e: np.ndarray, alpha_log: float = C.LOG20) -> int:
    return int(np.max(log_e) >= alpha_log)


def main() -> None:
    rng = np.random.default_rng(C.SEED)
    data = C.load_draws()
    n_real = len(data)
    payload: dict = {
        "env": C.dump_env(),
        "design": {
            "predictors": ["backoff_dirichlet", "ppm_c_exclusion"],
            "overhead_def": "log_e[n-1]/(n*ln2) on iid uniform, n=7823 (0 = 与均匀同长)",
            "advance_registration": "ROADMAP B12: 开销 < 0.05 bit/期 才可能检出 δ=0.2",
        },
    }
    iid_seqs = [C.iid_digits(n_real, rng) for _ in range(2)]

    # ---------------- 1. 开销表
    ov_backoff = {}
    for depth in (2, 3, 6, 12):
        for pi in (1.0, 0.5, 0.1):
            key = f"L{depth}_pi{pi}"
            ov_backoff[key] = float(np.mean(
                [overhead_bits_per_period(backoff_log_evalue(s, depth, 1.0, pi)) for s in iid_seqs]))
    ov_ppm = {}
    for depth in (2, 3, 4, 6):
        for pi in (1.0, 0.6, 0.3, 0.1):
            key = f"PPM_L{depth}_pi{pi}"
            ov_ppm[key] = float(np.mean(
                [overhead_bits_per_period(ppm_log_evalue(s, depth, pi)) for s in iid_seqs]))
    payload["overhead"] = {"backoff_dirichlet": ov_backoff, "ppm_c_exclusion": ov_ppm}
    best = min(ov_ppm.items(), key=lambda kv: kv[1])
    payload["best_overhead"] = {"key": best[0], "value": best[1]}

    # ---------------- 2. 功效（δ=0.2, n=1000 / δ=0.05, n=7823），lag=2
    REPS = 20
    power = {}
    for depth, pi in ((2, 1.0), (2, 0.6), (3, 1.0), (3, 0.6), (3, 0.3), (4, 0.6), (6, 1.0)):
        key = f"PPM_L{depth}_pi{pi}"
        row = {"overhead_bits": ov_ppm[key]}
        for delta, nn in ((0.2, 1000), (0.05, 7823)):
            hits = sum(power_at(ppm_log_evalue(C.synthetic_lag(nn, 2, delta, rng), depth, pi))
                       for _ in range(REPS))
            row[f"power_delta{delta}_n{nn}"] = hits / REPS
        h0 = sum(power_at(ppm_log_evalue(C.iid_digits(1000, rng), depth, pi)) for _ in range(REPS))
        row["h0_false_positive"] = h0 / REPS
        power[key] = row
    payload["power"] = power
    payload["power_reps"] = REPS

    # ---------------- 3. 参考：上一轮 ASM
    ref = {}
    for delta, nn in ((0.2, 1000), (0.05, 7823)):
        hits = sum(power_at(C.sparse_order_mixture_log_evalue(
            C.synthetic_lag(nn, 2, delta, rng), (0, 1, 2, 3), pi=0.5)) for _ in range(REPS))
        ref[f"asm_delta{delta}_n{nn}"] = hits / REPS
    ref["asm_overhead_bits"] = float(np.mean(
        [overhead_bits_per_period(C.sparse_order_mixture_log_evalue(s, (0, 1, 2, 3), pi=0.5))
         for s in iid_seqs]))
    payload["reference_asm"] = ref

    # ---------------- 4. 真实数据
    real = {}
    for key, depth, pi in ((f"PPM_L3_pi1.0", 3, 1.0), (f"PPM_L2_pi0.6", 2, 0.6)):
        row = {}
        for i, pos in enumerate(C.POSITIONS):
            seq = data.digits[:, i]
            log_e = ppm_log_evalue(seq, depth, pi)
            d_obs = overhead_bits_per_period(log_e)
            null = np.asarray([overhead_bits_per_period(ppm_log_evalue(rng.permutation(seq), depth, pi))
                               for _ in range(40)])
            row[pos] = {
                "overhead_bits_per_period": d_obs,
                "max_log_e": float(np.max(log_e)),
                "perm_mean": float(null.mean()),
                "perm_sd": float(null.std(ddof=1)),
                "z": float((d_obs - null.mean()) / null.std(ddof=1)) if null.std() > 0 else 0.0,
                "perm_p": C.mc_pvalue(null, d_obs),
            }
        real[key] = row
    payload["real"] = real

    # ---------------- 5. 解析对照（P24-d）
    qq = 0.2 + 0.8 / 10.0
    kl = 0.1 * math.log(0.1 / qq) + 9 * 0.1 * math.log(0.1 / 0.08)
    redundancy = 4.5 * 100 * math.log(7823)
    payload["analytic"] = {
        "kl_nats_per_period": kl,
        "n_times_kl_nat": kl * 7823,
        "kt_redundancy_order2_nat": redundancy,
        "ratio_redundancy_over_kl": redundancy / (kl * 7823),
        "note": "阶 2 共 100 个上下文、每上下文 9 个自由度；KT 冗余 ∝ (9/2)·100·ln n",
    }

    # ---------------- 6. 判定
    ok_cfgs = [k for k, v in ov_ppm.items() if v < 0.05]
    pass_a = [k for k in ok_cfgs
              if power.get(k, {}).get("power_delta0.2_n1000", 0.0) >= 0.90]
    best_real_p = min(real["PPM_L3_pi1.0"][p]["perm_p"] for p in C.POSITIONS)
    payload["verdicts"] = {
        "P24-a_configs_with_overhead_lt0.05": ok_cfgs,
        "P24-a_PASS(overhead<0.05 且 δ=0.2 功效≥0.9)": pass_a,
        "P24-b_predicted_overhead_gt_0.05": bool(best[1] > 0.05),
        "P24-c_real_min_perm_p": best_real_p,
        "P24-c_real_no_position_significant_bonferroni": bool(best_real_p > 0.05 / 5),
        "P24-d_redundancy_exceeds_kl": bool(payload["analytic"]["ratio_redundancy_over_kl"] > 1.0),
    }
    path = C.write_json("w2_context_mixing.json", payload)
    print(f"[w2] wrote {path}")
    print(json.dumps({k: v for k, v in payload.items() if k not in ("env", "design")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
