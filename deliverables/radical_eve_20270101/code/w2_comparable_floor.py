"""B34：可比对下限理论 + 可靠率曲线 + **选择-验证分离**装置（把 12-31 轮 C.2 缺陷升级为理论）。

本轮新增数学对象 / 命题（详见 docs/PROPOSITION_eve_20270101.md §P34/P34.1）：

  P34（可比对下限与分辨率）
    (i)  交换性精确性：给定窗口多重集，序反演统计的零分布是**有限总体置换分布**，
         故置换/MC 检验的条件水平精确（不依赖渐近）。
    (ii) 分辨率律：非退化配置下 `sd(A) ≈ c·n^{-1/2}`（U 统计量的投影阶），与"可比对 m"无直接关系；
         退化配置（m ≪ n）下 `sd(A) ≈ 2·sqrt(p(1−p)/m)`。统一写法：
         `sd(A) ≈ 2·sqrt(p(1−p)/m_eff)`，`m_eff = min(m, κ·n)`。
    (iii) 选择膨胀：在 C 个配置上取 max 的零分布约 `μ + sd·sqrt(2 ln C)`（Gumbel/泊松近似），
         故"min 类"读数必须减掉该膨胀或改用 (P34.1)。
  P34.1（选择-验证分离的**无偏性**）：把序列切成两个独立段（或按奇偶期分层），
    在第一段上选配置、在第二段上算 `A`。零假设下
    `E[A_eval | 选择] ≤ μ_null + o(1)`（选择与评估独立 ⇒ 无膨胀），
    而 `A_inplace = min_c A_c` 的期望被抬高约 `sd·sqrt(2 ln C)`。
    代价只是"选错配置"导致的功效损失；在确定性系统上评估段仍给出 `A ≈ 1`。

实验（事前判据见 PREREGISTRATION_eve_20270101.md §B）：
  B-b1/B-b2 零分布分辨率律（n∈{1000,2000,4000,8000} × 3 个配置族，各 40 次）
  B-b3      选择膨胀（C=36 / 196 / 4320）
  B-b6      可靠率曲线（按可比对 m 分箱的 A 的 95% 区间宽度）
  B-b4/B-b5 选择-验证分离：iid（偏置消除）与 logistic 确定性玩具（功效保持）
  附：**故障曲线重做**（12-31 E5/P31 的 tent 基线是退化轨道，本轮用 logistic r=4 重测）

运行：``/home/trae/venv-pl5-312/bin/python w2_comparable_floor.py``（约 3 分钟）
"""

from __future__ import annotations

import time

import numpy as np

import eve_common as C

REPS = 40
N_GRID = (1000, 2000, 4000, 8000)
FAMILIES = {
    "J1_M2k2": {"cols": (0,), "alphabet": 10, "cuts": (5,), "signs": (1, 1)},
    "J2_M2k2": {"cols": (0, 1), "alphabet": 100, "cuts": (30,), "signs": (1, 1)},
    "J2_M3k2": {"cols": (0, 1), "alphabet": 100, "cuts": (30, 70), "signs": (1, 1, 1)},
}


def logistic_orbit(n: int, x0: float, r: float = 4.0) -> np.ndarray:
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        y = r * y * (1.0 - y)
    return x


def logistic_digits(n: int, x0: float) -> np.ndarray:
    orbit = logistic_orbit(n, x0)
    levels = np.clip(np.floor(orbit * (C.N_DIGITS**5)).astype(np.int64), 0, C.N_DIGITS**5 - 1)
    dig = np.empty((n, 5), dtype=np.int64)
    for i in range(5):
        dig[:, i] = (levels // (C.N_DIGITS ** (4 - i))) % C.N_DIGITS
    return dig


def iid_digits(n: int, rng) -> np.ndarray:
    return rng.integers(0, C.N_DIGITS, size=(n, 5)).astype(np.int64)


# ---------------------------------------------------------------------------
# B-b1/B-b2 分辨率律
# ---------------------------------------------------------------------------


def resolution_law(rng) -> dict:
    out = {}
    for name, fam in FAMILIES.items():
        rows = []
        for n in N_GRID:
            A = []
            m = []
            pinv = []
            for _ in range(REPS):
                d = iid_digits(n, rng)
                seq = C.joint_values(d, fam["cols"])
                st = C.measure_fixed(seq, fam["cuts"], fam["signs"], 2, fam["alphabet"])
                A.append(st["determinism_A"])
                m.append(st["comparable"])
                pinv.append(st["inv_rate"])
            A = np.asarray(A)
            m_arr = np.asarray(m, dtype=float)
            p = float(np.mean(pinv))
            sd = float(A.std(ddof=1))
            rows.append({
                "n": n, "A_mean": float(A.mean()), "A_sd": sd,
                "inv_rate_mean": p, "comparable_mean": float(m_arr.mean()),
                "m_eff_fit": float(C.effective_comparable(p, sd)) if sd > 0 else None,
            })
        # 拟合 log sd = log c − 0.5 log n
        ns = np.asarray([r["n"] for r in rows], dtype=float)
        sds = np.asarray([r["A_sd"] for r in rows])
        slope, intercept = np.polyfit(np.log(ns), np.log(sds), 1)
        pred = np.exp(intercept) * ns**slope
        ss_res = float(np.sum((sds - pred) ** 2))
        ss_tot = float(np.sum((sds - sds.mean()) ** 2))
        out[name] = {
            "rows": rows,
            "fit": {"c": float(np.exp(intercept)), "exponent": float(slope),
                    "r2": float(1 - ss_res / ss_tot) if ss_tot > 0 else None},
            "m_eff_over_n": [r["m_eff_fit"] / r["n"] if r["m_eff_fit"] else None for r in rows],
        }
    return out


# ---------------------------------------------------------------------------
# B-b3 选择膨胀
# ---------------------------------------------------------------------------


def min_over_class(seq: np.ndarray, alphabet: int, M: int, k: int = 2, floor_ratio: float = 0.05) -> float:
    rows = []
    for cuts, blocks, signs in C.block_configs(M, alphabet):
        sym = blocks[seq]
        codes = C.twisted_codes(np.lib.stride_tricks.sliding_window_view(sym, k), signs)
        st = C.inv_stats_fast(seq[: len(codes)], codes, sym[: len(codes)])
        rows.append(st)
    max_comp = max(r["comparable"] for r in rows)
    kept = [r for r in rows if r["comparable"] >= floor_ratio * max_comp] or rows
    return float(max(r["determinism_A"] for r in kept))


def selection_inflation(rng) -> dict:
    out = {}
    # C=36（J1）与 C=196（J2）两类精确枚举
    for tag, cols, alphabet, n, reps in (("J1_M2k2_C36", (0,), 10, 4000, 30),
                                         ("J2_M2k2_C196", (0, 1), 100, 4000, 30)):
        A_best = []
        for _ in range(reps):
            d = iid_digits(n, rng)
            seq = C.joint_values(d, cols)
            A_best.append(min_over_class(seq, alphabet, 2))
        A_best = np.asarray(A_best)
        C_cnt = C.config_count(2, alphabet)
        sd = float(A_best.std(ddof=1))
        pred = float(A_best.mean() + sd * np.sqrt(2 * np.log(C_cnt)))
        out[tag] = {
            "n": n, "reps": reps, "C": int(C_cnt),
            "A_max_mean": float(A_best.mean()), "A_max_sd": sd,
            "q975_observed": float(np.quantile(A_best, 0.975)),
            "pred_mu_plus_sd_sqrt2lnC": pred,
            "rel_err_q975": float(abs(pred - np.quantile(A_best, 0.975)) / max(pred, 1e-9)),
        }
    return out


# ---------------------------------------------------------------------------
# B-b6 可靠率曲线
# ---------------------------------------------------------------------------


def reliability_curve(rng) -> dict:
    n = 4000
    reps = 30
    configs = [(cuts, signs) for cuts, _, signs in C.block_configs(2, 100)]
    stats = {i: [] for i in range(len(configs))}
    for _ in range(reps):
        d = iid_digits(n, rng)
        seq = C.joint_values(d, (0, 1))
        for i, (cuts, signs) in enumerate(configs):
            st = C.measure_fixed(seq, cuts, signs, 2, 100)
            stats[i].append((st["determinism_A"], st["comparable"]))
    bins = [(0, 1e3), (1e3, 1e4), (1e4, 1e5), (1e5, 1e6), (1e6, np.inf)]
    rows = []
    for lo, hi in bins:
        vals = []
        ms = []
        for i in range(len(configs)):
            arr = np.asarray(stats[i])
            m = float(np.mean(arr[:, 1]))
            if lo <= m < hi:
                vals.extend(arr[:, 0].tolist())
                ms.append(m)
        if not vals:
            rows.append({"m_bin": [lo, hi], "n_configs": 0})
            continue
        v = np.asarray(vals)
        q = np.quantile(v, [0.025, 0.975])
        rows.append({
            "m_bin": [lo, hi], "n_configs": len(ms), "n_values": len(v),
            "A_q025": float(q[0]), "A_q975": float(q[1]),
            "width95": float(q[1] - q[0]), "A_mean": float(v.mean()),
        })
    return {"n": n, "reps": reps, "rows": rows}


# ---------------------------------------------------------------------------
# B-b4/B-b5 选择-验证分离
# ---------------------------------------------------------------------------


def split_half_rng(seq_h1: np.ndarray, seq_h2: np.ndarray, alphabet: int, M: int, k: int = 2) -> dict:
    rows = []
    for cuts, blocks, signs in C.block_configs(M, alphabet):
        sym = blocks[seq_h1]
        codes = C.twisted_codes(np.lib.stride_tricks.sliding_window_view(sym, k), signs)
        st = C.inv_stats_fast(seq_h1[: len(codes)], codes, sym[: len(codes)])
        rows.append((cuts, signs, st, blocks))
    max_comp = max(r[2]["comparable"] for r in rows)
    kept = [r for r in rows if r[2]["comparable"] >= 0.05 * max_comp] or rows
    best = min(kept, key=lambda r: r[2]["inv_rate"])
    cuts, signs, st1, blocks = best
    # 在第二段上评估同一配置
    sym2 = blocks[seq_h2]
    codes2 = C.twisted_codes(np.lib.stride_tricks.sliding_window_view(sym2, k), signs)
    st2 = C.inv_stats_fast(seq_h2[: len(codes2)], codes2, sym2[: len(codes2)])
    # 就地最优（同一段内选择+评估）
    inplace = min(kept, key=lambda r: r[2]["inv_rate"])[2]["determinism_A"]
    return {"cuts": [int(x) for x in cuts], "signs": [int(s) for s in signs],
            "select_A": st1["determinism_A"], "select_m": st1["comparable"],
            "eval_A": st2["determinism_A"], "eval_m": st2["comparable"],
            "inplace_A": inplace}


def split_half_experiment(rng) -> dict:
    n = 8000
    reps = 25
    iid_rows = []
    for _ in range(reps):
        d = iid_digits(n, rng)
        seq = C.joint_values(d, (0, 1))
        iid_rows.append(split_half_rng(seq[: n // 2], seq[n // 2:], 100, 2))
    det_rows = []
    for _ in range(5):
        d = logistic_digits(n, float(rng.random()))
        seq = C.joint_values(d, (0, 1))
        det_rows.append(split_half_rng(seq[: n // 2], seq[n // 2:], 100, 2))
    ia = np.asarray([r["eval_A"] for r in iid_rows])
    ip = np.asarray([r["inplace_A"] for r in iid_rows])
    da = np.asarray([r["eval_A"] for r in det_rows])
    return {
        "n": n, "reps_iid": reps, "reps_det": len(det_rows),
        "iid_eval_A_mean": float(ia.mean()), "iid_eval_A_sd": float(ia.std(ddof=1)),
        "iid_inplace_A_mean": float(ip.mean()), "iid_inplace_A_sd": float(ip.std(ddof=1)),
        "bias_removed": float(ip.mean() - ia.mean()),
        "det_eval_A_mean": float(da.mean()), "det_eval_A_min": float(da.min()),
        "iid_detail": iid_rows, "det_detail": det_rows,
    }


# ---------------------------------------------------------------------------
# 附：故障曲线重做（P31 复测）
# ---------------------------------------------------------------------------


def fault_curve_revised(rng) -> dict:
    n = 4000
    reps = 5
    out = {}
    for eps in (0.0, 0.02, 0.05, 0.1, 0.2, 0.5):
        rows = []
        for _ in range(reps):
            d = logistic_digits(n, float(rng.random()))
            bad = rng.random(n) < eps
            d2 = d.copy()
            if eps > 0:
                d2[bad, :] = rng.integers(0, C.N_DIGITS, size=(int(bad.sum()), 5))
            seq = C.joint_values(d2, (0, 1))
            A = min_over_class(seq, 100, 2)
            badwin = np.convolve(bad.astype(np.int64), np.ones(2, dtype=np.int64), mode="valid") > 0
            rows.append({"A": A, "eps_w": float(badwin.mean()), "bound_lo": float(1 - 4 * badwin.mean())})
        A = np.asarray([r["A"] for r in rows])
        ew = np.asarray([r["eps_w"] for r in rows])
        out[f"{eps:.2f}"] = {
            "A_mean": float(A.mean()), "A_min": float(A.min()), "A_sd": float(A.std(ddof=1)),
            "eps_w_mean": float(ew.mean()), "bound_lo_mean": float((1 - 4 * ew).mean()),
            "violations": int(np.sum(A < (1 - 4 * ew) - 1e-12)),
            "detail": rows,
        }
        print(f"[fault] eps={eps:.2f} A={A.mean():.4f} bound_lo={(1-4*ew).mean():.4f} "
              f"viol={out[f'{eps:.2f}']['violations']}", flush=True)
    return out


# ---------------------------------------------------------------------------


def main() -> None:
    t0 = time.time()
    data = C.load_draws()
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20270101.md §B",
               "design": {"reps": REPS, "n_grid": list(N_GRID), "families": list(FAMILIES)}}

    rng = np.random.default_rng(C.SEED + 11)
    payload["resolution_law"] = resolution_law(rng)
    print(f"[B-b1] resolution law done ({time.time()-t0:.0f}s)", flush=True)

    payload["selection_inflation"] = selection_inflation(rng)
    print(f"[B-b3] selection inflation done ({time.time()-t0:.0f}s)", flush=True)

    payload["reliability_curve"] = reliability_curve(rng)
    print(f"[B-b6] reliability curve done ({time.time()-t0:.0f}s)", flush=True)

    payload["split_half"] = split_half_experiment(rng)
    print(f"[B-b4] split-half done ({time.time()-t0:.0f}s)", flush=True)

    payload["fault_curve_revised"] = fault_curve_revised(rng)
    print(f"[fault] revised fault curve done ({time.time()-t0:.0f}s)", flush=True)

    # 真实数据：选择-验证分离读数（把"就地最优 A"换成"跨半验证 A"）
    seq_all = C.joint_values(data.digits, (0, 1))
    half = len(seq_all) // 2
    payload["real_data_split_half"] = {
        "forward": split_half_rng(seq_all[:half], seq_all[half:], 100, 2),
        "backward": split_half_rng(seq_all[half:], seq_all[:half], 100, 2),
    }

    # ---------------- 判据
    rl = payload["resolution_law"]
    b1 = all(v["fit"]["r2"] is not None and v["fit"]["r2"] >= 0.9 for v in rl.values())
    b2 = True
    for v in rl.values():
        ratios = [r for r in v["m_eff_over_n"] if r]
        if ratios and max(ratios) > 2 * min(ratios):
            b2 = False
    si = payload["selection_inflation"]
    b3 = all(v["rel_err_q975"] <= 0.30 for v in si.values())
    sh = payload["split_half"]
    b4 = bool(sh["bias_removed"] >= 0.02)
    b5 = bool(sh["det_eval_A_mean"] >= 0.99)
    rc = payload["reliability_curve"]["rows"]
    small = [r for r in rc if r.get("n_configs") and r["m_bin"][1] <= 1e4]
    b6 = bool(small and all(r["width95"] > 0.2 for r in small))

    payload["verdicts"] = {
        "B-b1_sd_law_r2_ge_0.9": bool(b1),
        "B-b2_m_eff_over_n_same_order": bool(b2),
        "B-b3_selection_inflation_err_le_30pct": bool(b3),
        "B-b4_split_half_removes_bias_ge_0.02": b4,
        "B-b5_split_half_det_power_ge_0.99": b5,
        "B-b6_comparable_lt_1e4_width_gt_0.2": b6,
    }
    payload["summary"] = {
        "fits": {k: v["fit"] for k, v in rl.items()},
        "m_eff_over_n": {k: v["m_eff_over_n"] for k, v in rl.items()},
        "selection_inflation": {k: {"q975": v["q975_observed"], "pred": v["pred_mu_plus_sd_sqrt2lnC"]}
                                for k, v in si.items()},
        "split_half_iid": {"eval": sh["iid_eval_A_mean"], "inplace": sh["iid_inplace_A_mean"],
                           "bias_removed": sh["bias_removed"]},
        "split_half_det_eval_A": sh["det_eval_A_mean"],
        "real_split_half": payload["real_data_split_half"],
    }
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    path = C.write_json("w2_comparable_floor.json", payload)
    print(f"[w2] wrote {path} ({payload['elapsed_sec']}s)")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
