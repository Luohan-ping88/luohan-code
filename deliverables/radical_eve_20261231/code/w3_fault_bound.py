"""方向 C（B20 结项）：序判据的**故障比例下界**（命题 P31）与 ε-确定性失效边界。

B20 原提案（12-30 路线图）为「把噪声阈值解析化为 ``A(ε) ≈ 1 − 2p_ε``，``p_ε ≈ 2ε·#块边界``」。
本轮不沿用该式，而给出**更弱但可证**的不等式：

  P31（故障比例下界）：设存在「好窗口」集合，其上的转移满足块内单调（P28 前提）；
  令 ``ε_w`` = 坏窗口（长度为 k 的窗口内至少一处转移破坏单调）的比例。
  则任意配置下 ``inv_rate ≤ 2·ε_w``，即 ``A ≥ 1 − 4·ε_w``。
  推论：观测量 ``A`` 给出下界 ``ε_w ≥ (1−A)/4``。

证明：反演对 (t,s) 要求可比（同块、值不同）且两窗口的扭序与值序相反。若两窗口都是
「好窗口」，则由 P28 该对不产生反演 ⇒ 反演对必有一端是坏窗口
⇒ ``inversions ≤ #{含坏窗口的可比对} ≤ 2·ε_w·comparable``。∎

实验：
  E5 7 点故障曲线：对 H_2^align 系统（tent，M=2）按比例 ε 破坏转移，检验 ``A ≥ 1−4·ε_w`` 是否
     对全部点成立（事前判据 C-c1），以及 ``|A − (1−4ε)| ≤ 0.1``（事前判据 C-c2，ε≤0.2）。
  E6 真实数据的反演：由 (1−A)/4 反推「若为确定性+故障，故障比例的**最小要求**」。
  E7 与 B20 原式对照：在状态空间加噪模型上，原式 ``A ≈ 1−4ε``（把 p_ε 取 2ε）偏差多大。

运行：``python w3_fault_bound.py``
"""

from __future__ import annotations

import time

import numpy as np

import eve_common as C

N = 4000
GRID = (0.0, 0.02, 0.05, 0.1, 0.2, 0.35, 0.5)
REPS = 5
K = 2
M = 2


def tent_system(n: int, rng) -> np.ndarray:
    """H_2^align 系统：tent 映射（斜率 1.999，避免浮点退化）+ 10 等宽原子。"""
    orbit = C.tent_orbit(n, 1.999, float(rng.random()))
    return C.monotone_partition(orbit)


def corrupt(seq: np.ndarray, eps: float, rng) -> np.ndarray:
    """按比例 ε 把**位置**替换为均匀随机数字（故障转移）。"""
    out = seq.copy()
    bad = rng.random(len(out)) < eps
    out[bad] = rng.integers(0, C.N_DIGITS, size=int(bad.sum()))
    return out, bad


def measure(seq: np.ndarray, bad: np.ndarray, floor_ratio: float = 0.05) -> dict:
    """在全部 M=2 配置上取最小反演率；**带可比对下限**（反退化）。

    2026-12-31 修正：初版直接取 `inv_rate` 最小者，会被「可比对极少」的退化配置
    骗到（实测：`cut=[1]` 时可比对仅 2–2271 对，`INV=0` 毫无信息量，把 A 抬到 1.0）。
    现在先求各配置可比对数的最大值，只保留 `comparable ≥ floor_ratio·max` 的配置。
    """
    stats = []
    for cuts, blocks, signs in C.block_configs(M, C.N_DIGITS):
        st = C.inversions_within_blocks(seq, blocks, signs, K)
        stats.append((dict(st, cuts=list(cuts), signs=[int(s) for s in signs]), st["comparable"]))
    max_comp = max(c for _, c in stats) if stats else 0
    floor = floor_ratio * max_comp
    kept = [s for s, c in stats if c >= floor]
    best = min(kept or [s for s, _ in stats], key=lambda s: s["inv_rate"])
    k = K
    badwin = np.convolve(bad.astype(np.int64), np.ones(k, dtype=np.int64), mode="valid") > 0
    return {
        "inv_rate": best["inv_rate"],
        "A": best["determinism_A"],
        "inversions": best["inversions"],
        "comparable": best["comparable"],
        "cuts": best["cuts"],
        "eps": None,
        "eps_w": float(badwin.mean()),
        "comp_floor": floor,
        "n_configs_kept": len(kept),
    }


def main() -> None:
    t0 = time.time()
    data = C.load_draws()
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20261231.md §C",
               "settings": {"n": N, "reps": REPS, "k": K, "M": M, "grid": list(GRID)}}

    # ---------- E5 故障曲线
    rng = np.random.default_rng(C.SEED + 21)
    curve = {}
    for eps in GRID:
        rows = []
        for _ in range(REPS):
            seq = tent_system(N, rng)
            if eps > 0:
                seq, bad = corrupt(seq, eps, rng)
            else:
                bad = np.zeros(N, dtype=bool)
            st = measure(seq, bad)
            st["eps"] = eps
            st["pred_bound_lo"] = 1.0 - 4.0 * st["eps_w"]
            st["pred_point"] = 1.0 - 4.0 * eps
            rows.append(st)
        A = np.asarray([r["A"] for r in rows])
        ew = np.asarray([r["eps_w"] for r in rows])
        curve[f"{eps:.2f}"] = {
            "A_mean": float(A.mean()),
            "A_min": float(A.min()),
            "A_sd": float(A.std(ddof=1)) if len(A) > 1 else 0.0,
            "eps_w_mean": float(ew.mean()),
            "bound_lo_mean": float((1.0 - 4.0 * ew).mean()),
            "violations": int(sum(1 for r in rows if r["A"] < r["pred_bound_lo"] - 1e-12)),
            "detail": rows,
        }
        print(f"[E5] eps={eps:.2f} A={A.mean():.4f} (min {A.min():.4f}) "
              f"eps_w={ew.mean():.4f} bound_lo={(1-4*ew).mean():.4f} "
              f"viol={curve[f'{eps:.2f}']['violations']} ({time.time()-t0:.0f}s)", flush=True)
    payload["fault_curve"] = curve

    # ---------- E6 真实数据
    real = {}
    for j, name in enumerate(C.POSITIONS):
        best = None
        for cuts, blocks, signs in C.block_configs(M, C.N_DIGITS):
            st = C.inversions_within_blocks(data.digits[:, j], blocks, signs, K)
            if best is None or st["inv_rate"] < best["inv_rate"]:
                best = dict(st, cuts=list(cuts))
        inv = best["inv_rate"]
        # inv_rate = (1−A)/2；由 inv_rate ≤ 2 ε_w ⇒ ε_w ≥ inv_rate/2
        real[name] = {
            "A": best["determinism_A"],
            "inv_rate": inv,
            "eps_w_lower_bound": inv / 2.0,
            "eps_position_lower_bound": inv / 2.0 / K,
            "cuts": best["cuts"],
        }
    payload["real_data"] = real

    # ---------- E7 B20 原式在状态空间加噪模型上的偏差
    rng = np.random.default_rng(C.SEED + 22)
    legacy = {}
    for eps in (0.05, 0.1, 0.2):
        A_list = []
        for _ in range(REPS):
            orbit = C.tent_orbit(N, 1.999, float(rng.random()))
            noise = rng.uniform(-eps, eps, size=N)
            seq = C.monotone_partition(np.clip(orbit + noise, 0.0, 1.0))
            st = measure(seq, np.zeros(N, dtype=bool))
            A_list.append(st["A"])
        legacy[f"{eps:.2f}"] = {
            "A_mean": float(np.mean(A_list)),
            "legacy_formula_pred": 1.0 - 4.0 * eps,
            "gap": float(np.mean(A_list) - (1.0 - 4.0 * eps)),
            "reps": REPS,
        }
    payload["legacy_b20_formula"] = legacy

    # ---------- 判据
    cv = payload["fault_curve"]
    all_bound_ok = all(cv[k]["violations"] == 0 for k in cv)
    tight_ok = all(abs(cv[f"{e:.2f}"]["A_mean"] - (1.0 - 4.0 * e)) <= 0.1 for e in (0.0, 0.02, 0.05, 0.1, 0.2))
    payload["verdicts"] = {
        "C-c1_bound_A_ge_1_minus_4eps_w_all_points": bool(all_bound_ok),
        "C-c2_point_prediction_within_0.1_for_eps_le_0.2": bool(tight_ok),
        "C-c3_real_data_needs_ge_10pct_faults": bool(
            min(real[p]["eps_position_lower_bound"] for p in C.POSITIONS) >= 0.10),
        "C-c4_legacy_formula_gap_le_0.1": bool(
            all(abs(legacy[k]["gap"]) <= 0.1 for k in legacy)),
    }
    payload["summary"] = {
        "eps_w_lb_real": {p: real[p]["eps_w_lower_bound"] for p in C.POSITIONS},
        "eps_pos_lb_real": {p: real[p]["eps_position_lower_bound"] for p in C.POSITIONS},
        "A_at_eps_0.2": cv["0.20"]["A_mean"],
        "A_at_eps_0.5": cv["0.50"]["A_mean"],
    }
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    path = C.write_json("w3_fault_bound.json", payload)
    print(f"[w3] wrote {path} ({payload['elapsed_sec']}s)")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
