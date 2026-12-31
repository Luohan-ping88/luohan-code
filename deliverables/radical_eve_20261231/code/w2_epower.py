"""方向 B（B19 结项）：预测信息率 ``E`` 判据的零分布理论 + 功效曲线 + 公平对照。

``E`` 的定义（承接 12-30 轮命题 26）：以 1 阶过去 ``X_t`` 为因果态（``L=1``，10 个状态），
``E = I(X_t; X_{t+1})``；检验用**置换检验**（条件精确，B=200，p = (1+#{E* ≥ E})/(B+1)）。
``L=2`` 时状态空间为 100，作为「更多状态 ⇒ 更多自由度」的对照。

解析侧（本轮新增命题 P32）：在 iid 零假设下 ``2n·Î → χ²_{(a−1)²}``；
在「混合替换」替代 ``P(j|i) = δ[i=j] + (1−δ)/a`` 下 ``MI(δ) = (1/a)[p_s ln(a p_s) + (a−1)p_o ln(a p_o)]``，
其中 ``p_s = δ + (1−δ)/a``、``p_o = (1−δ)/a``；非中心参数 ``λ = 2n·MI(δ)``（自由度 81）。
由此给出**事前**功效预测，再与实测检出率比较。

运行：``python w2_epower.py``
"""

from __future__ import annotations

import math
import time

import numpy as np

import eve_common as C

N = 7825
REPS = 200
B_PERM = 200
ALPHA = 0.05
DELTAS = (0.02, 0.05, 0.1, 0.2)
POS = C.N_DIGITS


def mi_plugin(x: np.ndarray, y: np.ndarray, a: int) -> float:
    """离散互信息（IPS 插件估计，nats）。"""
    n = len(x)
    idx = x.astype(np.int64) * a + y.astype(np.int64)
    cnt = np.bincount(idx, minlength=a * a).reshape(a, a).astype(np.float64)
    tot = cnt.sum()
    if tot <= 0:
        return 0.0
    pxy = cnt / tot
    px = pxy.sum(axis=1, keepdims=True)
    py = pxy.sum(axis=0, keepdims=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        term = pxy * (np.log(pxy) - np.log(px) - np.log(py))
    return float(np.nansum(term))


def states(seq: np.ndarray, L: int) -> tuple[np.ndarray, np.ndarray]:
    """把序列切成 (状态, 下一步) 对；状态 = 长度 L 的窗口的 base-a 编码。"""
    n = len(seq) - L
    s = np.zeros(n, dtype=np.int64)
    for j in range(L):
        s = s * POS + seq[j : j + n]
    return s, seq[L:]


def e_stat(seq: np.ndarray, L: int, rng: np.random.Generator) -> dict:
    s, nxt = states(seq, L)
    a = POS**L
    e = mi_plugin(s, nxt, a)
    null = np.empty(B_PERM)
    for b in range(B_PERM):
        null[b] = mi_plugin(s, rng.permutation(nxt), a)
    p = float((1 + int(np.sum(null >= e))) / (B_PERM + 1))
    return {"E": e, "p_value": p, "null_q95": float(np.quantile(null, 0.95))}


def lag_mix(n: int, delta: float, rng: np.random.Generator) -> np.ndarray:
    """混合替换替代：P(j|i)=δ[i=j]+(1−δ)/10（δ 为「复制上一期」的概率）。"""
    out = np.empty(n, dtype=np.int64)
    out[0] = int(rng.integers(0, POS))
    copy = rng.random(n) < delta
    fresh = rng.integers(0, POS, size=n)
    for t in range(1, n):
        out[t] = out[t - 1] if copy[t] else fresh[t]
    return out


def analytic_mi(delta: float, a: int = POS) -> float:
    """混合替换替代下的两期互信息（**联合**分布形式）。

    ``p_ij = (δ[i=j] + (1−δ)/a)/a``（边缘均匀），故
    ``MI = a·p_diag·ln(a²·p_diag) + a(a−1)·p_off·ln(a²·p_off)``。
    2026-12-31 修正：初版误用**条件**概率（`p_s = δ+(1−δ)/a`）代入联合位置，
    使 MI 被低估 a=10 倍，导致事前功效预言系统性偏低；见 EXPERIMENT_LOG §B 的自证伪记录。
    """
    p_diag = (delta + (1.0 - delta) / a) / a
    p_off = (1.0 - delta) / (a * a)
    return a * p_diag * math.log(p_diag * a * a) + a * (a - 1) * p_off * math.log(p_off * a * a)


def chi2_sf_df(x: float, df: int) -> float:
    """χ² 生存函数。

    【2026-12-31 自证伪】初版为手写级数/连分式实现，实测 `q95(df=1)=0.0039`（正确 3.8415）
    ——尾概率算错 3 个数量级，导致 `power_theory` 全部失真（λ=0 时给出 0.95，而正确值是 0.05）。
    现改为 scipy 实现（环境已有 scipy 1.18），手写版删除，避免再次误用。
    """
    from scipy.stats import chi2

    return float(chi2.sf(x, df))


def chi2_quantile(p: float, df: int) -> float:
    from scipy.stats import chi2

    return float(chi2.ppf(p, df))


def main() -> None:
    t0 = time.time()
    rng = np.random.default_rng(C.SEED + 11)
    data = C.load_draws()
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20261231.md §B",
               "settings": {"n": N, "reps": REPS, "B_perm": B_PERM, "alpha": ALPHA, "L": [1, 2]}}

    # ---------- 1. 真实数据
    real = {}
    for j, name in enumerate(C.POSITIONS):
        seq = data.digits[:, j]
        real[name] = {f"L{L}": e_stat(seq, L, rng) for L in (1, 2)}
    payload["real_data"] = real
    print(f"[w2] real data done ({time.time()-t0:.0f}s)", flush=True)

    # ---------- 2. 零分布理论检查 + 功效曲线
    theory = {}
    power = {}
    for delta in (0.0,) + DELTAS:
        mi = analytic_mi(delta)
        lam = 2.0 * N * mi
        q95 = chi2_quantile(0.95, 81)
        power_theory = chi2_sf_df(max(q95 - lam, 0.0), 81)  # 位移近似：χ²_81 + λ 的 5% 上侧功效
        from scipy.stats import ncx2
        power_exact = float(ncx2.sf(q95, 81, lam)) if lam > 0 else 0.05
        power_theory_ncx2 = power_exact
        rejects = {f"L{L}": 0 for L in (1, 2)}
        es = {f"L{L}": [] for L in (1, 2)}
        for _ in range(REPS if delta > 0 else 40):
            seq = lag_mix(N, delta, rng) if delta > 0 else rng.integers(0, POS, size=N)
            for L in (1, 2):
                st = e_stat(seq, L, rng)
                es[f"L{L}"].append(st["E"])
                rejects[f"L{L}"] += int(st["p_value"] <= ALPHA)
        reps_used = REPS if delta > 0 else 40
        key = f"{delta:.2f}"
        theory[key] = {"MI_nats": mi, "noncentrality": lam, "chi2_df": 81,
                       "chi2_upper_tail_at_lambda": power_theory,
                       "power_ncx2_exact": power_theory_ncx2}
        power[key] = {
            "reps": reps_used,
            **{f"L{L}_reject_rate": rejects[f"L{L}"] / reps_used for L in (1, 2)},
            **{f"L{L}_E_mean": float(np.mean(es[f"L{L}"])) for L in (1, 2)},
        }
        print(f"[w2] delta={delta} Mi={mi:.5f} power_theory={power_theory:.3f} "
              f"measured L1={power[key]['L1_reject_rate']:.3f} L2={power[key]['L2_reject_rate']:.3f} "
              f"({time.time()-t0:.0f}s)", flush=True)
    payload["theory"] = theory
    payload["power_curve"] = power

    # ---------- 3. 公平对照：渐近 χ² 检验（同一数据、同一统计量）
    comp = {}
    for delta in (0.0,) + DELTAS:
        seq = lag_mix(N, delta, rng) if delta > 0 else rng.integers(0, POS, size=N)
        s, nxt = states(seq, 1)
        e = mi_plugin(s, nxt, POS)
        chi2 = 2.0 * N * e
        p_chi2 = chi2_sf_df(chi2, 81)
        st = e_stat(seq, 1, rng)
        comp[f"{delta:.2f}"] = {"E": e, "chi2_stat": chi2, "p_chi2": p_chi2,
                               "p_perm": st["p_value"], "agree": bool((p_chi2 <= ALPHA) == (st["p_value"] <= ALPHA))}
    payload["comparator"] = comp

    # ---------- 4. 事前判据
    th = payload["theory"]
    pc = payload["power_curve"]
    payload["verdicts"] = {
        "B-b1_power_delta0.2_L1_ge_0.9": bool(pc["0.20"]["L1_reject_rate"] >= 0.9),
        "B-b2_power_delta0.05_L1_le_0.2": bool(pc["0.05"]["L1_reject_rate"] <= 0.2),
        "B-b3_level_under_iid_le_0.1": bool(pc["0.00"]["L1_reject_rate"] <= 0.1),
        "B-b4_theory_vs_measured_gap_le_0.15": bool(
            abs(th["0.20"]["chi2_upper_tail_at_lambda"] - pc["0.20"]["L1_reject_rate"]) <= 0.15),
        "B-b5_real_data_all_p_gt_0.05": bool(
            all(real[p][f"L{L}"]["p_value"] > ALPHA for p in C.POSITIONS for L in (1, 2))),
    }
    payload["summary"] = {
        "real_E_max": max(real[p][f"L{L}"]["E"] for p in C.POSITIONS for L in (1, 2)),
        "real_p_min": min(real[p][f"L{L}"]["p_value"] for p in C.POSITIONS for L in (1, 2)),
    }
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    path = C.write_json("w2_epower.json", payload)
    print(f"[w2] wrote {path} ({payload['elapsed_sec']}s)")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
