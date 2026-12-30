"""方向 A（数学理论 + 范式挑战）：M 支分段单调映射的序判据。

待检验范式（比 2026-12-29 轮更强/更广的确定性类）：

  H_M := 存在连续映射 f:[0,1]→[0,1]，把 [0,1] 分成 M 个连续区间 J_1<…<J_M，
         f 在每个 J_i 上严格单调（方向 σ_i ∈ {+1,−1}），
         且 10 原子分割 {a_0..a_9}（a_d = [d/10,(d+1)/10)）**细化**分支分割
         （即每个块边界落在原子边界上），观测 x_t = atom(y_t)，y_{t+1} = f(y_t)。

观测与判据：
  同块内两个时刻 t<s 满足 x_t < x_s ⇒ 状态序已知；命题 25 断言其**未来块词**
  必须满足 twisted 字典序 θ(x_t) ⪯ θ(x_s)。故对任一配置 (blocks, σ)，
    INV(config) = #{ (t,s) : x_t<x_s, 同块, code_t > code_s }
  在 H_M 下必须为 0。取 min over 配置 作为检验统计量（选择效应由零分布吸收）。

为什么必须「同块」：不同块之间的序约束在 M 支下不成立（分支方向不同），
2026-12-29 轮的 same_side 正是 M=2 的特例。

产物：results/w2_multibranch.json
"""

from __future__ import annotations

import json
import time

import numpy as np

import eve_common as C

KS = (6, 8)


def best_config(seq: np.ndarray, M: int, ks=KS) -> dict:
    """在 M 支对齐配置族上取 min 反演（= max A），返回最优配置明细。"""
    best = None
    n_configs = 0
    for cuts, blocks, signs in C.block_configs(M):
        n_configs += 1
        for k in ks:
            if k >= len(seq):
                continue
            st = C.inversions_within_blocks(seq, blocks, signs, k)
            if st["comparable"] < 100:
                continue
            row = {
                "cuts": list(cuts),
                "signs": [int(x) for x in signs],
                "k": k,
                "inversions": st["inversions"],
                "comparable": st["comparable"],
                "determinism_A": st["determinism_A"],
            }
            if best is None or row["inversions"] < best["inversions"]:
                best = row
    return {"M": M, "n_configs": n_configs, "best": best}


def max_A_over_M(seq: np.ndarray, Ms, ks=KS) -> dict:
    return {int(M): best_config(seq, M, ks) for M in Ms}


# ---------------------------------------------------------------------------
# 合成对照（分支边界与原子边界对齐 ⇒ 属于 H_M 的对齐子类）
# ---------------------------------------------------------------------------


def controls(n: int) -> list[tuple[str, int, np.ndarray]]:
    """(名称, 真实 M, 数字化轨道)。"""
    out: list[tuple[str, int, np.ndarray]] = []
    # M=2：峰在 0.5，恰在原子边界
    out.append(("logistic_r3.9", 2, C.monotone_partition(C.logistic_orbit(n, 3.9, 0.2718))))
    out.append(("logistic_r4.0", 2, C.monotone_partition(C.logistic_orbit(n, 4.0, 0.1414))))
    out.append(("tent_s1.999", 2, C.monotone_partition(C.tent_orbit(n, 1.999, 0.1234))))
    # M=3：边界 0.3 / 0.6（对齐），方向 +,−,+
    out.append(("pwl3_aligned", 3, C.monotone_partition(
        C.piecewise_linear_orbit(n, [0.0, 0.3, 0.6, 1.0], [1, -1, 1], 0.2718))))
    # M=4：边界 0.2/0.4/0.8（对齐；块原子数 2,2,4,2），方向 +,−,+,−
    out.append(("pwl4_aligned", 4, C.monotone_partition(
        C.piecewise_linear_orbit(n, [0.0, 0.2, 0.4, 0.8, 1.0], [1, -1, 1, -1], 0.3141))))
    # 边界**不对齐**的 M=3（1/3、2/3 落在原子内部）——用于量化对齐子类的失效边界
    out.append(("pwl3_misaligned", 3, C.monotone_partition(
        C.piecewise_linear_orbit(n, [0.0, 1 / 3, 2 / 3, 1.0], [1, -1, 1], 0.2718))))
    return out


def vacuity_check(seq: np.ndarray) -> dict:
    """M=10（原子级分支）时判据为空：每块只有一个原子 ⇒ 块内无可比较对。"""
    blocks = np.arange(C.N_DIGITS, dtype=np.int64)
    signs = np.asarray([1, -1] * 5, dtype=np.int64)
    st = C.inversions_within_blocks(seq, blocks, signs, 6)
    return {"M": 10, "comparable": st["comparable"], "inversions": st["inversions"],
            "note": "块=单原子 ⇒ 同块对必同数字 ⇒ 无严格序可比较"}


def main() -> None:
    t0 = time.time()
    rng = np.random.default_rng(C.SEED)
    data = C.load_draws()
    n = len(data)
    payload: dict = {
        "env": C.dump_env(),
        "design": {
            "class": "H_M = 连续 + M 支严格单调 + 10 原子分割细化分支 (对齐)",
            "stat": "min over configs INVs; A = 1 - 2*inv_rate（同块内比较）",
            "ks": list(KS),
            "Ms": [2, 3, 4],
            "prereg": "PREREGISTRATION_eve_20261230.md §A",
        },
    }

    # ---------------- 1. 正对照
    ctrl = {}
    for name, M_true, seq in controls(n):
        res = max_A_over_M(seq, (2, 3, 4))
        ctrl[name] = {
            "M_true": M_true,
            "by_M": {str(M): {"inversions": res[M]["best"]["inversions"],
                              "A": res[M]["best"]["determinism_A"],
                              "cuts": res[M]["best"]["cuts"],
                              "k": res[M]["best"]["k"],
                              "comparable": res[M]["best"]["comparable"]}
                     for M in res},
        }
    payload["controls"] = ctrl
    print(f"[w2] controls done {time.time()-t0:.1f}s")

    # ---------------- 2. 真空性（M=10）
    payload["vacuity_M10"] = {p: vacuity_check(data.digits[:, i]) for i, p in enumerate(C.POSITIONS)}

    # ---------------- 3. 真实数据
    real = {}
    for i, pos in enumerate(C.POSITIONS):
        res = max_A_over_M(data.digits[:, i], (2, 3, 4))
        real[pos] = {str(M): {"inversions": res[M]["best"]["inversions"],
                              "A": res[M]["best"]["determinism_A"],
                              "cuts": res[M]["best"]["cuts"],
                              "signs": res[M]["best"]["signs"],
                              "k": res[M]["best"]["k"],
                              "comparable": res[M]["best"]["comparable"]}
                     for M in res}
    payload["real"] = real
    print(f"[w2] real done {time.time()-t0:.1f}s")

    # ---------------- 4. iid 零分布（同一 min-over-configs 选择口径）
    REPS = {2: 60, 3: 60, 4: 40}
    null = {}
    null_samples = {}
    for M, reps in REPS.items():
        acc = []
        for _ in range(reps):
            s = C.iid_digits(n, rng)
            r = best_config(s, M)
            acc.append(r["best"]["determinism_A"])
        acc = np.asarray(acc)
        null_samples[str(M)] = acc
        null[str(M)] = {
            "reps": reps,
            "mean": float(acc.mean()),
            "sd": float(acc.std(ddof=1)),
            "min": float(acc.min()),
            "max": float(acc.max()),
        }
        print(f"[w2] null M={M} done {time.time()-t0:.1f}s")
    payload["iid_null"] = null

    # ---------------- 5. z / p（置换零分布，单侧：真实 A 是否高于 iid 上限）
    z = {}
    for M in (2, 3, 4):
        mu, sd = null[str(M)]["mean"], null[str(M)]["sd"]
        z[str(M)] = {
            p: {
                "z": float((real[p][str(M)]["A"] - mu) / sd) if sd > 0 else 0.0,
                "p_upper": C.mc_pvalue(null_samples[str(M)], real[p][str(M)]["A"]),
                "p_lower": C.mc_pvalue(-null_samples[str(M)], -real[p][str(M)]["A"]),
            }
            for p in C.POSITIONS
        }
    payload["z_vs_iid"] = z

    # ---------------- 6. 判定
    exact_zero_controls = {
        name: bool(ctrl[name]["by_M"][str(ctrl[name]["M_true"])]["inversions"] == 0
                   and ctrl[name]["by_M"][str(ctrl[name]["M_true"])]["A"] == 1.0)
        for name in ctrl
    }
    checks = {
        "P25-a_controls_true_M_zero_inversions": exact_zero_controls,
        "P25-a_all_true_M_zero": all(exact_zero_controls.values()),
        "P25-b_real_inversions_gt0_all_M": bool(all(
            real[p][str(M)]["inversions"] > 0 for p in C.POSITIONS for M in (2, 3, 4))),
        "P25-c_real_abs_A_lt_0.05": bool(all(
            abs(real[p][str(M)]["A"]) < 0.05 for p in C.POSITIONS for M in (2, 3, 4))),
        "P25-d_real_within_iid_null_sd2": bool(all(
            abs(z[str(M)][p]["z"]) < 2.0 for p in C.POSITIONS for M in (2, 3, 4))),
        "P25-e_M10_vacuous": bool(all(v["comparable"] == 0 for v in payload["vacuity_M10"].values())),
        "P25-f_misaligned_control_loses_exactness": bool(
            ctrl["pwl3_misaligned"]["by_M"]["3"]["inversions"] > 0),
        "P25-g_aligned_pwl3_exact": bool(
            ctrl["pwl3_aligned"]["by_M"]["3"]["inversions"] == 0),
        "P25-h_aligned_pwl4_exact": bool(
            ctrl["pwl4_aligned"]["by_M"]["4"]["inversions"] == 0),
    }
    payload["verdicts"] = checks
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    path = C.write_json("w2_multibranch.json", payload)
    print(f"[w2] wrote {path} elapsed={payload['elapsed_sec']}s")
    print(json.dumps(checks, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
