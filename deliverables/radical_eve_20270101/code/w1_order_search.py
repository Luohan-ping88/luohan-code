"""B33（范式挑战延续）：位置序 **全搜索**（5!=120）——把 12-31 轮「只覆盖前缀式联合量」的漏洞补成完备搜索。

本轮新增数学对象 / 命题（详见 docs/PROPOSITION_eve_20270101.md §P33）：

  P33  位置序覆盖定理：
       (a) 设微状态 x 的读数为 5 位十进制 `n = floor(10^5 x)`，位置序 σ 给出字典序整数
           `v_σ = Σ_i d_{σ(i)}·10^{4−i}`。`n ↦ v_σ` 是 {0..10^5−1} 上的**双射**；故
           `v_σ` 在 n 上单调 ⟺ `v_σ ≡ n` ⟺ σ = id。
           即 **120 个序中恰有 1 个**能让「单标量微状态 + 字典序读出」落进 P28 的覆盖类。
       (b) 因此 12-31 轮 A-a5 的失败（后缀式联合量 A≈0.1）不是缺陷，而是 (a) 的直接推论：
           真实位置序若为 τ，则只有 σ=τ 可被精确覆盖 ⇒ 判据族必须扫全 120 序，
           否则会把"序错配"误读成"系统不确定"。
       (c) 识别是**分辨率受限**的：要区分第 j 个显著性位置，块宽必须 ≤ 10^{j}（观测判据的
           有限分辨率 ⇒ 未否证序集 S 通常不是单点，而是 {首几位正确的序} 的子集）。

实验（事前判据见 PREREGISTRATION_eve_20270101.md §A）：
  A-a1/A-a2 真实数据 7826 期：120 序 × 76 配置（M=2,k=2,step=5000）+ 120 序 × 48 配置
            （M=3,k=2,step=20000）；全部 min INV>0；与配对 iid 零分布比。
  A-a3/A-a4 玩具：随机位置序 σ* 的单微状态系统（logistic r=4，非退化），检验 argmin 命中、
            真序的**可靠性**（不被否证）以及非否证集 |S|；序错配的失效对照。
  A-a5 理论机检（J=3 / J=5 的单调序唯一性）。
  附：继承缺陷审计（12-31 轮 tent 轨道塌陷）——见 ``inherited_bug_audit``。

运行：``/home/trae/venv-pl5-312/bin/python w1_order_search.py``（约 4 分钟）
"""

from __future__ import annotations

import itertools
import time

import numpy as np

import eve_common as C

N_TOY = 2000
TOY_REPS = 6
NULL_REPS = 8
STEP_M2 = 5000
STEP_M3 = 20000


# ---------------------------------------------------------------------------
# 理论机检（P33(a)）
# ---------------------------------------------------------------------------


def readout(levels: np.ndarray, order: tuple[int, ...], J: int = 5) -> np.ndarray:
    dig = np.empty((len(levels), J), dtype=np.int64)
    for i in range(J):
        dig[:, i] = (levels // (C.N_DIGITS ** (J - 1 - i))) % C.N_DIGITS
    out = np.zeros(len(levels), dtype=np.int64)
    for c in order:
        out = out * C.N_DIGITS + dig[:, c]
    return out


def monotone_orders(J: int) -> dict:
    """枚举 J! 个位置序，统计使 n ↦ v_σ 单调不减者（P33(a) 的机检）。"""
    levels = np.arange(C.N_DIGITS**J, dtype=np.int64)
    nondecr = []
    for order in itertools.permutations(range(J)):
        v = readout(levels, order, J)
        if np.all(np.diff(v) >= 0):
            nondecr.append(list(order))
    return {
        "J": J,
        "n_orders": int(len(list(itertools.permutations(range(J))))),
        "orders_nondecreasing": nondecr,
        "unique": len(nondecr) == 1 and nondecr[0] == list(range(J)),
    }


# ---------------------------------------------------------------------------
# 玩具：单微状态（logistic r=4，非退化）+ 任意位置序读出
# ---------------------------------------------------------------------------


def logistic_orbit(n: int, x0: float, r: float = 4.0) -> np.ndarray:
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        y = r * y * (1.0 - y)
    return x


def toy_levels(n: int, x0: float) -> np.ndarray:
    orbit = logistic_orbit(n, x0)
    return np.clip(np.floor(orbit * (C.N_DIGITS**5)).astype(np.int64), 0, C.N_DIGITS**5 - 1)


def digits_from_order(levels: np.ndarray, order: tuple[int, ...]) -> np.ndarray:
    """真实位置序为 order 时的 5 位数字表：d_{order(i)} = 第 i 位（高→低）。"""
    n = len(levels)
    base = np.empty((n, 5), dtype=np.int64)
    for i in range(5):
        base[:, i] = (levels // (C.N_DIGITS ** (4 - i))) % C.N_DIGITS
    digits = np.empty_like(base)
    for i, pos in enumerate(order):
        digits[:, pos] = base[:, i]
    return digits


def scan_orders(digits: np.ndarray, M: int, step: int, k: int = 2) -> list[dict]:
    out = []
    for order in C.POS_PERMS:
        b = C.config_grid(order, digits, M, k, step)
        out.append({
            "order": list(order),
            "inv_rate": b["inv_rate"],
            "inversions": b["inversions"],
            "comparable": b["comparable"],
            "A": b["determinism_A"],
            "cuts": b["cuts"],
            "signs": b["signs"],
            "n_configs": b["n_configs"],
        })
    return out


def audit_inherited_tent() -> dict:
    """12-31 轮 ``tent_orbit`` 的塌陷审计（对历史结论的影响）。"""
    legacy = C.tent_orbit_legacy(4000, 1.999, 0.3141592653589793)
    fixed = C.tent_orbit(4000, 0.3141592653589793)
    logistic = logistic_orbit(4000, 0.3141592653589793)
    return {
        "legacy_distinct_values": int(len(np.unique(np.round(legacy, 12)))),
        "fixed_tent_distinct_values": int(len(np.unique(np.round(fixed, 12)))),
        "logistic_distinct_values": int(len(np.unique(np.round(logistic, 12)))),
        "legacy_last_value": float(legacy[-1]),
        "verdict": (
            "旧实现把 y=peak 映到 slope>1 ⇒ clip 到 1 ⇒ 下一步 0 ⇒ 塌陷；且帐篷映射斜率由峰值唯一决定"
            "（peak=0.5 ⇒ 斜率 2），slope=1.999 本身不是帐篷映射。"
            "修正式在 float64 下仍因 53 位尾数在 ~53 步后落到 0（倍角映射的二进制耗竭），"
            "故 2027-01-01 轮起改用 logistic r=4 作为非退化混沌微状态对照。"
        ),
        "impact": "12-31 轮 E5 故障曲线（w3_fault_bound）与 E7 的 tent 基线实为 4 值退化轨道，其 A 读数不能作为'确定性基线=1'的证据，P31 的实测证伪需在新轮重做。",
    }


# ---------------------------------------------------------------------------


def main() -> None:
    t0 = time.time()
    data = C.load_draws()
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20270101.md §A",
               "design": {"step_M2": STEP_M2, "step_M3": STEP_M3, "k": 2,
                          "n_orders": len(C.POS_PERMS), "toy_system": "logistic r=4"}}

    payload["inherited_bug_audit"] = audit_inherited_tent()
    C.write_json("tent_bug_audit.json", payload["inherited_bug_audit"])
    payload["theory_unique_order"] = {"J3": monotone_orders(3), "J5": monotone_orders(5)}
    print(f"[A-a5] theory + audit done ({time.time()-t0:.0f}s)", flush=True)

    # ---------- 真实数据：120 序
    real_m2 = scan_orders(data.digits, 2, STEP_M2)
    print(f"[A-a1] real M2 done ({time.time()-t0:.0f}s)", flush=True)
    real_m3 = scan_orders(data.digits, 3, STEP_M3)
    print(f"[A-a1] real M3 done ({time.time()-t0:.0f}s)", flush=True)

    def summarize(rows: list[dict]) -> dict:
        inv = np.asarray([r["inversions"] for r in rows])
        A = np.asarray([r["A"] for r in rows])
        best = min(rows, key=lambda r: r["inv_rate"])
        return {
            "n_orders": len(rows),
            "min_inv_over_orders": int(inv.min()),
            "max_inv_over_orders": int(inv.max()),
            "A_min": float(A.min()),
            "A_max": float(A.max()),
            "A_mean": float(A.mean()),
            "best_order": best["order"],
            "best": best,
            "n_orders_with_inv_positive": int((inv > 0).sum()),
            "rows": rows,
        }

    payload["real_M2"] = summarize(real_m2)
    payload["real_M3"] = summarize(real_m3)
    print(f"[A-a1] real min_inv M2={payload['real_M2']['min_inv_over_orders']} "
          f"M3={payload['real_M3']['min_inv_over_orders']}", flush=True)

    # ---------- 玩具可识别性（分辨率曲线）
    rng = np.random.default_rng(C.SEED + 1)
    toy_rows = []
    hits = containment = 0
    for rep in range(TOY_REPS):
        sigma = tuple(range(5)) if rep == 0 else C.POS_PERMS[int(rng.integers(0, len(C.POS_PERMS)))]
        levels = toy_levels(N_TOY, float(rng.random()))
        digits = digits_from_order(levels, sigma)
        rows = scan_orders(digits, 2, STEP_M2)
        best = min(rows, key=lambda r: r["inv_rate"])
        zero_set = [tuple(r["order"]) for r in rows if r["inversions"] == 0]
        hit = tuple(best["order"]) == sigma
        hits += int(hit)
        containment += int(sigma in zero_set)
        wrong = tuple(reversed(range(5))) if sigma != tuple(reversed(range(5))) else (2, 1, 0, 4, 3)
        wrow = next(r for r in rows if tuple(r["order"]) == wrong)
        toy_rows.append({
            "rep": rep, "sigma": list(sigma), "best_order": best["order"], "hit": hit,
            "best_inversions": best["inversions"], "best_comparable": best["comparable"],
            "best_A": best["A"], "n_orders_not_falsified": len(zero_set),
            "true_in_not_falsified": bool(sigma in zero_set),
            "wrong_order": list(wrong), "wrong_inversions": wrow["inversions"], "wrong_A": wrow["A"],
        })
        print(f"[A-a3] rep{rep} sigma={sigma} best={tuple(best['order'])} hit={hit} "
              f"|S|={len(zero_set)} true_in_S={sigma in zero_set} ({time.time()-t0:.0f}s)", flush=True)

    # 分辨率对照：更细切点（step=1000）能否提高识别率
    levels = toy_levels(N_TOY, 0.2718281828459045)
    sigma_fine = (2, 0, 4, 1, 3)
    digits_fine = digits_from_order(levels, sigma_fine)
    fine = scan_orders(digits_fine, 2, 1000)
    fine_best = min(fine, key=lambda r: r["inv_rate"])
    fine_zero = [tuple(r["order"]) for r in fine if r["inversions"] == 0]
    payload["resolution_probe"] = {
        "sigma": list(sigma_fine), "step": 1000,
        "best_order": fine_best["order"], "hit": tuple(fine_best["order"]) == sigma_fine,
        "n_orders_not_falsified": len(fine_zero), "true_in_not_falsified": bool(sigma_fine in fine_zero),
    }
    print(f"[A-a3] resolution probe step=1000: best={tuple(fine_best['order'])} "
          f"|S|={len(fine_zero)} ({time.time()-t0:.0f}s)", flush=True)
    payload["toy_identifiability"] = {"n_toy": N_TOY, "hits": hits, "reps": TOY_REPS,
                                      "containment": containment, "detail": toy_rows}

    # ---------- iid 零分布（**严格同搜索空间**：与真实数据用同一 step=10000 网格）
    real_nullgrid = scan_orders(data.digits, 2, 10000)
    real_nullgrid_best = min(real_nullgrid, key=lambda r: r["inv_rate"])
    payload["real_M2_null_grid"] = {"A_min": real_nullgrid_best["A"],
                                    "inversions": real_nullgrid_best["inversions"],
                                    "comparable": real_nullgrid_best["comparable"],
                                    "best_order": real_nullgrid_best["order"], "step": 10000}
    print(f"[A-a2] real (step=10000) best A={real_nullgrid_best['A']:.4f} "
          f"inv={real_nullgrid_best['inversions']} ({time.time()-t0:.0f}s)", flush=True)
    nulls = []
    for _ in range(NULL_REPS):
        d = rng.integers(0, C.N_DIGITS, size=(len(data), 5)).astype(np.int64)
        rows = scan_orders(d, 2, 10000)
        best = min(rows, key=lambda r: r["inv_rate"])
        nulls.append({"best_order": best["order"], "best_A": best["A"],
                      "A_mean": float(np.mean([r["A"] for r in rows]))})
        print(f"[A-a2] null rep A_best={best['A']:.4f} ({time.time()-t0:.0f}s)", flush=True)
    payload["iid_null_same_search"] = {"reps": NULL_REPS, "detail": nulls}
    null_best = np.asarray([n["best_A"] for n in nulls])

    # ---------------- 判据
    a1 = (payload["real_M2"]["n_orders_with_inv_positive"] == len(C.POS_PERMS)
          and payload["real_M3"]["n_orders_with_inv_positive"] == len(C.POS_PERMS))
    real_best_A = payload["real_M2_null_grid"]["A_min"]
    band_hi = float(max(np.max(null_best), np.quantile(null_best, 0.975))) + 0.02
    band_lo = float(min(np.min(null_best), np.quantile(null_best, 0.025)))
    a2 = bool(band_lo <= real_best_A <= band_hi)
    a3 = bool(hits >= 5)
    a4 = bool(all(r["wrong_inversions"] > 0 for r in toy_rows))
    a5 = bool(payload["theory_unique_order"]["J3"]["unique"] and payload["theory_unique_order"]["J5"]["unique"])

    payload["verdicts"] = {
        "A-a1_real_120_orders_all_inv_positive": bool(a1),
        "A-a2_real_best_within_iid_null": a2,
        "A-a3_toy_identifiability_ge_5of6": a3,
        "A-a4_wrong_order_loses_falsification": a4,
        "A-a5_unique_monotone_order": a5,
    }
    payload["summary"] = {
        "real_M2_min_inv": payload["real_M2"]["min_inv_over_orders"],
        "real_M3_min_inv": payload["real_M3"]["min_inv_over_orders"],
        "real_M2_best_order": payload["real_M2"]["best_order"],
        "real_M2_best_A": payload["real_M2"]["A_min"],
        "real_M2_nullgrid_best_A": real_best_A,
        "real_M3_best_A": payload["real_M3"]["A_min"],
        "iid_null_best_A_mean": float(null_best.mean()),
        "iid_null_best_A_max": float(null_best.max()),
        "toy_argmin_hits": f"{hits}/{TOY_REPS}",
        "toy_containment": f"{containment}/{TOY_REPS}",
        "null_band": [band_lo, band_hi],
    }
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    path = C.write_json("w1_order_search.json", payload)
    print(f"[w1] wrote {path} ({payload['elapsed_sec']}s)")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
