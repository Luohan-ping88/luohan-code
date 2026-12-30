"""方向 D（新数学对象 / 非依赖型判据）：因果态 ε-机器与统计复杂度 C_μ。

为什么要换对象：2026-12-25..29 轮的所有 e 过程都是**依赖型**的——必须先指定替代假设
（lag、阶、上下文长度），每个替代族各消耗一次多重检验税；序判据（方向 A）则对
「块粗化的分支结构」有效、对原子级（M=10）确定性**真空**（命题 25.3）。
本方向引入**替代不可知**的单一标量：

  D1（因果态）对平稳过程 (X_t)，两个过去 w,w' 等价 ⟺ P(X_{t+1..}|w) = P(X_{t+1..}|w')；
     等价类 S 即因果态，C_μ = H[S]（统计复杂度），E = I(S; X_{t+1})（预测信息率）。
  D2（命题 26.1）平稳 ⇒ C_μ = 0 ⟺ iid。故「C_μ > 0」是任何有记忆结构的必要条件。
  D3（估计，本轮修正）第一版用「单对 χ² + 并查集」合并，发生**链式坍缩**：1 阶 Markov
     在 L=2 上被并成 1 个状态、C_μ=0（错误）。改为**显著性剪枝上下文树（VLMC 式）**：
     自深到浅对每个 (d−1) 后缀做「给定后 d−1 位，最早那位是否还有信息」的 χ² 检验，
     不显著则把 d 阶孩子并回父节点。该估计量在 d=真实阶处停止分裂，不会级联。
  D4（失效边界，命题 26.3/26.4）10^L 状态空间：n=7825、L=3 时每上下文期望计数 ≈7.9，
     χ² 功效不足；且 **L 超过真实记忆阶时 C_μ̂(L) 可以等于 0 而过程非 iid**，
     所以 C_μ̂ 必须对 L 取 max 才构成「无记忆」的双侧判据。

产物：results/w4_causal_states.json
"""

from __future__ import annotations

import json
import math
import time

import numpy as np
from scipy.stats import chi2 as chi2dist

import eve_common as C

ALPHA = 0.05
DF = C.N_DIGITS - 1


def context_counts(seq: np.ndarray, d: int) -> dict[tuple, np.ndarray]:
    """长度 d 的上下文 → 后继符号计数向量。"""
    seq = np.asarray(seq, dtype=np.int64)
    table: dict[tuple, np.ndarray] = {}
    for t in range(d, len(seq)):
        ctx = tuple(int(v) for v in seq[t - d:t])
        cnt = table.get(ctx)
        if cnt is None:
            cnt = np.zeros(C.N_DIGITS, dtype=np.float64)
            table[ctx] = cnt
        cnt[int(seq[t])] += 1.0
    return table


def _homogeneity_pvalue(rows: list[np.ndarray]) -> float:
    """多行计数的同质性 χ² 检验（rows × 10 列联表），返回 p 值。"""
    rows = [r for r in rows if r.sum() > 0]
    k = len(rows)
    if k < 2:
        return 1.0
    mat = np.vstack(rows)
    total = mat.sum()
    row_tot = mat.sum(axis=1, keepdims=True)
    col_tot = mat.sum(axis=0, keepdims=True)
    expected = row_tot @ col_tot / total
    with np.errstate(divide="ignore", invalid="ignore"):
        term = (mat - expected) ** 2 / expected
    term = np.where(np.isfinite(term), term, 0.0)
    stat = float(term.sum())
    df = (k - 1) * (C.N_DIGITS - 1)
    return float(chi2dist.sf(stat, df))


def pruned_context_states(seq: np.ndarray, L: int, alpha: float = ALPHA) -> dict:
    """显著性剪枝上下文树：返回状态划分（每个状态 = 一组 L 上下文）与 C_μ、E。"""
    tables = {d: context_counts(seq, d) for d in range(0, L + 1)}
    # 自深到浅：keep[d][suffix] = True 表示该 d 阶后缀的孩子们保持分裂
    keep: dict[int, dict[tuple, bool]] = {}
    for d in range(L, 0, -1):
        keep[d] = {}
        for suffix, _cnt in tables[d - 1].items():
            # suffix 是长度 d−1 的后缀；其 d 阶孩子 = 前缀可任意取值
            children = [c for c in tables[d] if c[-d + 1:] == suffix] if d > 1 else list(tables[1])
            if len(children) < 2:
                keep[d][suffix] = False
                continue
            p = _homogeneity_pvalue([tables[d][c] for c in children])
            keep[d][suffix] = bool(p < alpha)
    # 每个 L 上下文沿树向上回溯到最高「保持分裂」的层，作为状态 id
    # （修正：若无任何层保持分裂，状态必须是空后缀 = 单状态；第一版回退成
    #  ctx[-1:] 会强行造出 10 个状态，令 iid 的 C_μ 伪读数为 log 10）
    state_of: dict[tuple, tuple] = {}
    for ctx in tables[L]:
        chosen = ()
        for d in range(1, L + 1):
            suffix = ctx[-d:]
            parent = suffix[1:] if d > 1 else ()
            if keep.get(d, {}).get(parent, False):
                chosen = suffix
            else:
                break
        state_of[ctx] = chosen
    groups: dict[tuple, np.ndarray] = {}
    for ctx, st in state_of.items():
        groups.setdefault(st, np.zeros(C.N_DIGITS))
        groups[st] = groups[st] + tables[L][ctx]
    agg = np.vstack(list(groups.values()))
    tot = agg.sum()
    if tot <= 0:
        return {"L": L, "n_states": 0, "C_mu": 0.0, "E": 0.0}
    pi = agg.sum(axis=1) / tot
    c_mu = float(-np.sum(pi * np.log(np.where(pi > 0, pi, 1.0))))
    col = agg.sum(axis=0) / tot
    h_next = float(-np.sum(col * np.log(np.where(col > 0, col, 1.0))))
    cond = 0.0
    for g in range(len(agg)):
        p = agg[g] / agg[g].sum()
        cond += float(pi[g]) * float(-np.sum(p * np.log(np.where(p > 0, p, 1.0))))
    return {
        "L": L,
        "n_ctx": int(len(tables[L])),
        "n_states": int(len(groups)),
        "C_mu": c_mu,
        "E": float(h_next - cond),
        "H_next": h_next,
        "H_cond": cond,
        "mean_ctx_count": float(tot / max(len(tables[L]), 1)),
    }


# ---------------------------------------------------------------------------
# 对照过程
# ---------------------------------------------------------------------------


def markov_lag1(n: int, stick: float, rng) -> np.ndarray:
    x = np.empty(n, dtype=np.int64)
    x[0] = int(rng.integers(0, 10))
    for t in range(1, n):
        b = 1 if rng.random() < stick else int(rng.integers(0, 10))
        x[t] = (int(x[t - 1]) + b) % 10
    return x


def periodic3(n: int, rng) -> np.ndarray:
    t = np.arange(n)
    return ((3 * (t % 3) + rng.integers(0, 3, size=n)) % 10).astype(np.int64)


def hmm3(n: int, rng) -> np.ndarray:
    s = np.empty(n, dtype=np.int64)
    s[0] = 0
    trans = np.array([[0.9, 0.05, 0.05], [0.05, 0.9, 0.05], [0.05, 0.05, 0.9]])
    for t in range(1, n):
        s[t] = int(rng.choice(3, p=trans[s[t - 1]]))
    emit = (s[:, None] * 3 + rng.integers(0, 4, size=(n, 1))) % 10
    return emit.ravel().astype(np.int64)


def main() -> None:
    t0 = time.time()
    rng = np.random.default_rng(C.SEED)
    data = C.load_draws()
    n = len(data)
    payload: dict = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20261230.md §D",
                     "design": {"L_grid": [1, 2, 3], "alpha": ALPHA,
                                "estimator": "显著性剪枝上下文树（VLMC 式），本轮修正链式坍缩"}}

    LS = (1, 2, 3)

    # ---------------- 1. 正对照
    controls = {
        "markov_lag1_stick0.3": markov_lag1(n, 0.3, rng),
        "periodic3": periodic3(n, rng),
        "logistic_r3.9": C.monotone_partition(C.logistic_orbit(n, 3.9, 0.2718)),
        "hmm3": hmm3(n, rng),
    }
    ctrl = {k: {str(L): pruned_context_states(v, L) for L in LS} for k, v in controls.items()}
    payload["positive_controls"] = ctrl
    print(f"[w4] controls done {time.time()-t0:.0f}s")

    # ---------------- 2. 同边际 iid 零分布（估算一次，供各位置共用）
    NULL_REPS = 200
    null = {str(L): [] for L in LS}
    for _ in range(NULL_REPS):
        s = C.iid_digits(n, rng)
        for L in LS:
            r = pruned_context_states(s, L)
            null[str(L)].append([r["C_mu"], r["E"], r["n_states"]])
    payload["iid_null"] = {
        str(L): {
            "reps": NULL_REPS,
            "C_mu_mean": float(np.mean([x[0] for x in null[str(L)]])),
            "C_mu_q95": float(np.quantile([x[0] for x in null[str(L)]], 0.95)),
            "C_mu_q99": float(np.quantile([x[0] for x in null[str(L)]], 0.99)),
            "E_mean": float(np.mean([x[1] for x in null[str(L)]])),
            "E_q95": float(np.quantile([x[1] for x in null[str(L)]], 0.95)),
            "states_q95": float(np.quantile([x[2] for x in null[str(L)]], 0.95)),
        }
        for L in LS
    }
    print(f"[w4] null done {time.time()-t0:.0f}s")

    # ---------------- 3. 真实数据
    real = {}
    for i, pos in enumerate(C.POSITIONS):
        row = {}
        for L in LS:
            r = pruned_context_states(data.digits[:, i], L)
            nl = np.asarray([x[0] for x in null[str(L)]])
            ne = np.asarray([x[1] for x in null[str(L)]])
            row[str(L)] = dict(r)
            row[str(L)].update({
                "p_perm_C_mu": C.mc_pvalue(nl, r["C_mu"]),
                "p_perm_E": C.mc_pvalue(ne, r["E"]),
                "z_C_mu": float((r["C_mu"] - nl.mean()) / nl.std(ddof=1)) if nl.std() > 0 else 0.0,
                "z_E": float((r["E"] - ne.mean()) / ne.std(ddof=1)) if ne.std() > 0 else 0.0,
            })
        real[pos] = row
    payload["real"] = real
    print(f"[w4] real done {time.time()-t0:.0f}s")

    # ---------------- 4. 正对照 p 值
    pc = {}
    for k, row in ctrl.items():
        pc[k] = {}
        for L in LS:
            nl = np.asarray([x[0] for x in null[str(L)]])
            ne = np.asarray([x[1] for x in null[str(L)]])
            pc[k][str(L)] = {"C_mu": row[str(L)]["C_mu"],
                             "E": row[str(L)]["E"],
                             "n_states": row[str(L)]["n_states"],
                             "p_perm_C_mu": C.mc_pvalue(nl, row[str(L)]["C_mu"]),
                             "p_perm_E": C.mc_pvalue(ne, row[str(L)]["E"])}
    payload["control_pvalues"] = pc

    # ---------------- 5. 判定
    checks = {
        "D-c1_PREREG_controls_significant(C_mu, min over L <0.01)": bool(all(
            min(pc[k][str(L)]["p_perm_C_mu"] for L in LS) < 0.01 for k in pc)),
        "D-c1_actual": {k: min(pc[k][str(L)]["p_perm_C_mu"] for L in LS) for k in pc},
        "D-c1b_POSTHOC_controls_significant(E, min over L <0.01)": bool(all(
            min(pc[k][str(L)]["p_perm_E"] for L in LS) < 0.01 for k in pc)),
        "D-c1b_actual": {k: min(pc[k][str(L)]["p_perm_E"] for L in LS) for k in pc},
        "D-c5_C_mu_saturates": bool(
            abs(payload["iid_null"]["2"]["C_mu_q95"] - math.log(C.N_DIGITS)) < 1e-3),
        "D-c5_E_null_q95": payload["iid_null"]["2"]["E_q95"],
        "D-c2_real_not_significant(both stats, max over L)": bool(all(
            min(real[p][str(L)]["p_perm_C_mu"] for L in LS) > 0.05
            and min(real[p][str(L)]["p_perm_E"] for L in LS) > 0.05 for p in C.POSITIONS)),
        "D-c2_min_p": float(min(real[p][str(L)]["p_perm_C_mu"] for p in C.POSITIONS for L in LS)),
        "D-c2_real_E_all_zero": bool(all(real[p][str(L)]["E"] == 0.0
                                         for p in C.POSITIONS for L in LS)),
        "D-c3_L3_mean_counts_lt15": bool(all(
            real[p]["3"]["mean_ctx_count"] < 15 for p in C.POSITIONS)),
        "D-c3_mean_counts": {p: round(real[p]["3"]["mean_ctx_count"], 2) for p in C.POSITIONS},
        "D-c4_markov_recovers_order1": bool(
            ctrl["markov_lag1_stick0.3"]["2"]["n_states"] >= 8
            and ctrl["markov_lag1_stick0.3"]["3"]["n_states"] >= 8),
    }
    payload["verdicts"] = checks
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("w4_causal_states.json", payload)
    print(json.dumps({k: v for k, v in checks.items()}, ensure_ascii=False, indent=2))
    print(f"[w4] elapsed {payload['elapsed_sec']}s")


if __name__ == "__main__":
    main()
