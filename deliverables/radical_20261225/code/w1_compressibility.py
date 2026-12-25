"""W1 · 数学理论/范式挑战：把开奖数字流当作「算法对象」而非「随机变量」。

实验三件事（固定种子 20261225，真实 7794 期）：
1. KT 混合 e 值（任意时有效）检验每个位置的边际均匀性，并与 MC 零分布对照；
2. 赌注 e 过程（重复/转移）检验序列依赖，说明相对固定样本检验的改进；
3. LZ76 复杂度与 GF(2)/GF(5) 线性复杂度（非概率型判据）对照 iid 均匀零分布；
4. 多重查看实验：固定样本卡方「每天都看」的误报率 vs e 过程（Ville 界）。

运行：
    /home/trae/venv-pl5/bin/python deliverables/radical_20261225/code/w1_compressibility.py
"""

from __future__ import annotations

import csv
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

ALPHA = 0.05
LOG_THRESHOLD = math.log(1.0 / ALPHA)


def per_position_evalues(data: C.DrawData, reps: int = 1000) -> list[dict]:
    rows = []
    for j, name in enumerate(C.POSITIONS):
        seq = data.digits[:, j].astype(np.int64)
        le = C.kt_log_evalue(seq, C.N_DIGITS)
        null = C.mc_max_log_evalue(len(seq), C.N_DIGITS, reps=reps, kind="kt")
        observed = float(np.max(le))
        rows.append(
            {
                "position": name,
                "n": int(len(seq)),
                "max_log_e": observed,
                "max_e": math.exp(observed),
                "argmax_t": int(np.argmax(le) + 1),
                "final_log_e": float(le[-1]),
                "mc_max_mean": float(np.mean(null)),
                "mc_max_p95": float(np.quantile(null, 0.95)),
                "mc_p_value": C.mc_pvalue(null, observed),
                "ville_pass_alpha05": bool(observed >= LOG_THRESHOLD),
                "final_digit_counts": np.bincount(seq, minlength=10).tolist(),
            }
        )
    return rows


def per_position_betting(data: C.DrawData, kind: str, eps: float, reps: int = 1000) -> list[dict]:
    rows = []
    for j, name in enumerate(C.POSITIONS):
        seq = data.digits[:, j].astype(np.int64)
        if kind == "repeat":
            le = C.betting_repeat_log_evalue(seq, eps=eps)
        else:
            le = C.betting_transition_log_evalue(seq, eps=eps)
        null = C.mc_max_log_evalue(len(seq), C.N_DIGITS, reps=reps, kind=kind, eps=eps)
        observed = float(np.max(le))
        rows.append(
            {
                "position": name,
                "bet": kind,
                "eps": eps,
                "max_log_e": observed,
                "max_e": math.exp(observed),
                "argmax_t": int(np.argmax(le) + 1),
                "final_log_e": float(le[-1]),
                "mc_max_mean": float(np.mean(null)),
                "mc_max_p95": float(np.quantile(null, 0.95)),
                "mc_p_value": C.mc_pvalue(null, observed),
                "ville_pass_alpha05": bool(observed >= LOG_THRESHOLD),
            }
        )
    return rows


def algorithmic_tests(
    data: C.DrawData,
    reps_lz: int = 40,
    lz_prefix: int = 2000,
    bm_prefix: int = 1200,
    reps_bm: int = 20,
) -> list[dict]:
    """LZ76 与 BM 线性复杂度。

    说明：教科书 LZ76 实现的最坏复杂度为 O(n²/log n)，全史 7794 期 × 数百次 MC 不可行；
    这里统一取前 2000 期（真实与零分布同口径），并在路线图记录「全史 LZ76 待用后缀自动机加速」。
    """
    rows = []
    n_lz = min(lz_prefix, len(data))
    # 逐位置：字母表 10
    for j, name in enumerate(C.POSITIONS):
        seq = data.digits[:n_lz, j].astype(np.int64)
        lz = C.lz76_complexity(seq)
        null = C.mc_lz_and_bm(n_lz, 10, reps=reps_lz, bm_p=2)
        z_lz = (lz - float(np.mean(null["lz"]))) / max(float(np.std(null["lz"])), 1e-12)
        # 线性复杂度只在固定前缀上算（BM 为 O(L·n)，全史会超时；前缀口径对 MC 一致）
        prefix_bits = C.digit_to_bits(data.digits[:bm_prefix, j].astype(np.int64))
        bm2 = [C.berlekamp_massey_gf(prefix_bits[:, b], 2) for b in range(4)]
        bm5 = C.berlekamp_massey_gf(data.digits[:bm_prefix, j].astype(np.int64) % 5, 5)
        bm_null = C.mc_bm_prefix_max(bm_prefix, planes=4, reps=reps_bm)
        rows.append(
            {
                "stream": f"pos:{name}",
                "alphabet": 10,
                "n_lz": int(n_lz),
                "lz76": int(lz),
                "lz76_normalized": float(lz * math.log2(max(n_lz, 2)) / n_lz),
                "lz_mc_mean": float(np.mean(null["lz"])),
                "lz_mc_sd": float(np.std(null["lz"])),
                "lz_z": float(z_lz),
                "lz_lower_tail_p": C.mc_pvalue(-null["lz"], -float(lz)),
                "bm_prefix_n": bm_prefix,
                "bm_gf2_per_bitplane": [int(x) for x in bm2],
                "bm_gf2_max": int(max(bm2)),
                "bm_gf2_expected": bm_prefix / 2.0,
                "bm_gf5": int(bm5),
                "bm_gf5_expected": bm_prefix / 2.0,
                "bm_prefix_mc_mean": float(np.mean(bm_null)),
                "bm_prefix_mc_sd": float(np.std(bm_null)),
                "bm_prefix_z": float(
                    (max(bm2) - float(np.mean(bm_null))) / max(float(np.std(bm_null)), 1e-12)
                ),
            }
        )
    # 整期数值流：字母表 100000
    vals = data.values[:n_lz].astype(np.int64)
    lz = C.lz76_complexity(vals)
    null = C.mc_lz_and_bm(n_lz, 100000, reps=min(reps_lz, 20), bm_p=2)
    bm_prefix_l = C.berlekamp_massey_gf(data.values[:bm_prefix] & 1, 2)
    bm_null = C.mc_bm_prefix(bm_prefix, 2, reps=reps_bm)
    rows.append(
        {
            "stream": "whole:value",
            "alphabet": 100000,
            "n_lz": int(n_lz),
            "lz76": int(lz),
            "lz76_normalized": float(lz * math.log2(max(n_lz, 2)) / n_lz),
            "lz_mc_mean": float(np.mean(null["lz"])),
            "lz_mc_sd": float(np.std(null["lz"])),
            "lz_z": float((lz - float(np.mean(null["lz"]))) / max(float(np.std(null["lz"])), 1e-12)),
            "lz_lower_tail_p": C.mc_pvalue(-null["lz"], -float(lz)),
            "bm_prefix_n": bm_prefix,
            "bm_gf2_per_bitplane": [],
            "bm_gf2_max": int(bm_prefix_l),
            "bm_gf2_expected": bm_prefix / 2.0,
            "bm_gf5": int(C.berlekamp_massey_gf((data.values[:bm_prefix]) % 5, 5)),
            "bm_gf5_expected": bm_prefix / 2.0,
            "bm_prefix_mc_mean": float(np.mean(bm_null)),
            "bm_prefix_mc_sd": float(np.std(bm_null)),
            "bm_prefix_z": float(
                (bm_prefix_l - float(np.mean(bm_null))) / max(float(np.std(bm_null)), 1e-12)
            ),
        }
    )
    return rows


def multiple_look_experiment(
    data: C.DrawData, reps: int = 300, look_every: int = 200, seed: int = C.SEED
) -> dict:
    """固定样本卡方逐期查看的误报率 vs e 过程（Ville 界）。

    只要任一次查看、任一位置 p<0.05 就计「误报」；e 过程同口径（任一位置 e 值越界）。
    真实数据也给出一行观测值，避免只用模拟。
    """
    from scipy.stats import chi2

    n = len(data)
    look_idx = np.array(list(range(look_every, n + 1, look_every)), dtype=np.int64) - 1

    def onehot(seqs: np.ndarray) -> np.ndarray:
        # (n, 5, 10) 的累计计数
        oh = np.zeros((n, len(C.POSITIONS), 10), dtype=np.float64)
        for j in range(len(C.POSITIONS)):
            oh[np.arange(n), j, seqs[:, j]] = 1.0
        return np.cumsum(oh, axis=0)

    def fixed_sample_rejects(seqs: np.ndarray) -> bool:
        cum = onehot(seqs)[look_idx]  # (L,5,10)
        t = (look_idx + 1).astype(np.float64)[:, None, None]
        expected = t / 10.0
        stat = np.sum((cum - expected) ** 2 / expected, axis=2)  # (L,5)
        pvals = chi2.sf(stat, df=9)
        return bool(np.any(pvals < ALPHA))

    def evalue_rejects(seqs: np.ndarray, alpha: float) -> bool:
        thresh = math.log(1.0 / alpha)
        for j in range(len(C.POSITIONS)):
            if float(np.max(C.kt_log_evalue(seqs[:, j], 10))) >= thresh:
                return True
        return False

    rng = np.random.default_rng(seed)
    fixed_fp = 0
    evalue_fp_naive = 0
    evalue_fp_fw = 0
    alpha_fw = ALPHA / len(C.POSITIONS)  # 5 个位置同时检验：Bonferroni/Ville 联合界
    for _ in range(reps):
        seqs = rng.integers(0, 10, size=(n, 5))
        if fixed_sample_rejects(seqs):
            fixed_fp += 1
        if evalue_rejects(seqs, ALPHA):
            evalue_fp_naive += 1
        if evalue_rejects(seqs, alpha_fw):
            evalue_fp_fw += 1

    real = data.digits.astype(np.int64)
    return {
        "reps": reps,
        "look_every": look_every,
        "n_looks": len(look_idx),
        "positions_tested": len(C.POSITIONS),
        "fixed_sample_any_fp_rate": fixed_fp / reps,
        "evalue_any_fp_rate_per_position_alpha05": evalue_fp_naive / reps,
        "evalue_any_fp_rate_familywise": evalue_fp_fw / reps,
        "per_stream_alpha": alpha_fw,
        "familywise_ville_bound": ALPHA,
        "naive_union_bound": ALPHA * len(C.POSITIONS),
        "real_data_fixed_sample_rejects": fixed_sample_rejects(real),
        "real_data_evalue_rejects_familywise": evalue_rejects(real, alpha_fw),
    }


def main() -> int:
    data = C.load_draws()
    print(f"[W1] n={len(data)} 期, {data.date[0]} .. {data.date[-1]}")

    kt_rows = per_position_evalues(data, reps=1000)
    repeat_rows = per_position_betting(data, "repeat", eps=0.5, reps=1000)
    transition_rows = per_position_betting(data, "transition", eps=0.25, reps=1000)
    algo_rows = algorithmic_tests(data)
    multi = multiple_look_experiment(data, reps=300)

    payload = {
        "workstream": "W1_compressibility",
        "env": C.dump_env(),
        "n": len(data),
        "date_range": [data.date[0], data.date[-1]],
        "alpha": ALPHA,
        "log_threshold": LOG_THRESHOLD,
        "kt_marginal": kt_rows,
        "betting_repeat": repeat_rows,
        "betting_transition": transition_rows,
        "algorithmic_randomness": algo_rows,
        "multiple_look": multi,
        "verdict": {
            "any_kt_rejects": any(r["ville_pass_alpha05"] for r in kt_rows),
            "any_repeat_rejects": any(r["ville_pass_alpha05"] for r in repeat_rows),
            "any_transition_rejects": any(r["ville_pass_alpha05"] for r in transition_rows),
            "any_lz_lower_tail_p_lt_005": any(r["lz_lower_tail_p"] < 0.05 for r in algo_rows),
        },
    }
    C.write_json("w1_compressibility.json", payload)

    csv_path = C.results_dir() / "w1_compressibility.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["stream", "n", "max_log_e", "max_e", "mc_p", "ville_pass"])
        for r in kt_rows:
            w.writerow(["kt:" + r["position"], r["n"], f"{r['max_log_e']:.6f}", f"{r['max_e']:.6f}", f"{r['mc_p_value']:.4f}", r["ville_pass_alpha05"]])
        for r in repeat_rows:
            w.writerow(["repeat:" + r["position"], "-", f"{r['max_log_e']:.6f}", f"{r['max_e']:.6f}", f"{r['mc_p_value']:.4f}", r["ville_pass_alpha05"]])
        for r in transition_rows:
            w.writerow(["transition:" + r["position"], "-", f"{r['max_log_e']:.6f}", f"{r['max_e']:.6f}", f"{r['mc_p_value']:.4f}", r["ville_pass_alpha05"]])
        for r in algo_rows:
            w.writerow(["lz:" + r["stream"], r["n_lz"], f"{r['lz_z']:.4f}", "-", f"{r['lz_lower_tail_p']:.4f}", "-"])

    print("[W1] KT max log e:", [round(r["max_log_e"], 3) for r in kt_rows])
    print("[W1] repeat max log e:", [round(r["max_log_e"], 3) for r in repeat_rows])
    print("[W1] multiple-look:", multi)
    print(f"[W1] 写出 {C.results_dir() / 'w1_compressibility.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
