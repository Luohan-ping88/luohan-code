"""方向 1（范式挑战）：符号动力学 / kneading 序 —— 顺序反演判据。

待检验范式：PL5 每期数字是某个确定性系统的观测，具体地
  H_det := 存在连续**严格单峰**映射 f:[0,1]→[0,1]（f|[0,c] 严格增，f|[c,1] 严格减）
           与**单调** 10 原子分割 π:[0,1]→{0..9}，使 x_t = π(y_t)、y_{t+1}=f(y_t)。

新数学对象（本轮增量）：把「数字大小序」与「{L,R} 未来的 parity-lex（kneading）序」
耦合为确定性系数 A(j,k) = 1 − 2·inv_rate。只做 L/R 的经典禁止词检验功效恒为 0
（命题 22(iii)），故必须把**数字的序**与**未来符号的序**绑在一起。

两个变体：
  full      —— 全部可比较对（首符号由 x_t 自身决定，iid 下有正基线）；
  same_side —— 只比较阈值同侧的两位（去掉首符号自耦合，iid 基线 ≈ 0）。

产物：results/w1_kneading.json
"""

from __future__ import annotations

import json
import math

import numpy as np

import eve_common as C

THRESHOLDS = tuple(range(1, 10))  # L = (digit < j)
KS = (3, 4, 5, 6, 7, 8, 10, 12)
THRESHOLDS_CURVE = (4, 5, 6)
VARIANTS = C.KNEADING_VARIANTS


def _tent_peak(n: int, c: float, x0: float) -> np.ndarray:
    """峰在 c 的帐篷映射（c ≠ 0.1 的整数倍时，转向点落在原子内部）。"""
    out = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        out[t] = y
        y = y / c if y < c else (1.0 - y) / (1.0 - c)
        y = min(max(y, 0.0), 1.0)
    return out


def _unimodal_controls(n: int = 7823) -> list[tuple[str, np.ndarray]]:
    out: list[tuple[str, np.ndarray]] = []
    for r, x0 in ((3.6, 0.3141), (3.9, 0.2718), (4.0, 0.1414)):
        out.append((f"logistic_r{r}", C.monotone_partition(C.logistic_orbit(n, r, x0))))
    out.append(("tent_slope1.6", C.monotone_partition(C.tent_orbit(n, 1.6, 0.2718))))
    out.append(("tent_slope1.999", C.monotone_partition(C.tent_orbit(n, 1.999, 0.1234))))
    # 正弦映射 sin(pi y)：严格单峰，与二次映射不共轭
    orbit = np.empty(n, dtype=np.float64)
    v = 0.3141
    for t in range(n):
        orbit[t] = v
        v = math.sin(math.pi * v)
    out.append(("sine_map", C.monotone_partition(orbit)))
    # 幂次帐篷（p=1.7）：严格单峰、非线性
    orbit = np.empty(n, dtype=np.float64)
    v = 0.2718
    for t in range(n):
        orbit[t] = v
        v = (2.0 * v) ** 1.7 / 2.0 if v < 0.5 else (2.0 * (1.0 - v)) ** 1.7 / 2.0
    out.append(("power_tent_p1.7", C.monotone_partition(orbit)))
    # 转向点不在原子边界（c=0.55）：只有 drop_atom 口径才应给出 0 反演
    out.append(("tent_peak_c0.55", C.monotone_partition(_tent_peak(n, 0.55, 0.2718))))
    out.append(("tent_peak_c0.37", C.monotone_partition(_tent_peak(n, 0.37, 0.6180))))
    return out


def naive_forbidden_word_demo(rng: np.random.Generator, n: int = 4000, k: int = 12) -> dict:
    """演示：kneading/禁止词的「朴素版」对 iid 完全无功效（命题 22(iii)）。"""
    B = 200
    fitted_reject = 0
    for _ in range(B):
        s = C.iid_digits(n, rng)
        codes = C.parity_lex_codes(C.symbol_matrix(s, 5, k))
        k_max = int(codes.max())
        fitted_reject += int(int(np.sum(codes > k_max)) > 0)
    orb = C.monotone_partition(C.logistic_orbit(n, 3.9, 0.2718))
    k_fixed = int(C.parity_lex_codes(C.symbol_matrix(orb, 5, k)).max())
    fixed_reject = 0
    for _ in range(B):
        s = C.iid_digits(n, rng)
        codes = C.parity_lex_codes(C.symbol_matrix(s, 5, k))
        fixed_reject += int(int(codes.max()) > k_fixed)
    return {
        "k": k,
        "n": n,
        "reps": B,
        "fitted_K_reject_rate": fitted_reject / B,
        "fixed_K_reject_rate": fixed_reject / B,
        "fixed_K_code": k_fixed,
        "note": "fitted_K 拒绝率恒为 0 是定理级事实：任何二元串都是某个单峰映射的容许轨道",
    }


def main() -> None:
    payload: dict = {
        "env": C.dump_env(),
        "design": {
            "thresholds": list(THRESHOLDS),
            "ks": list(KS),
            "stat": "A(j,k)=1-2*inv_rate, inv: x_t<x_s 且 parity_lex(t)>parity_lex(s)",
            "class": "continuous strictly unimodal f + monotone 10-atom partition",
        },
    }
    rng = np.random.default_rng(C.SEED)

    # ---------------- 1. 正对照（定理必须给出 0 反演）
    controls = {}
    for name, digits in _unimodal_controls():
        st = C.kneading_stat(digits, THRESHOLDS, KS)
        controls[name] = {
            v: {"min_inversions": st["best"][v]["inversions"],
                "determinism_A": st["best"][v]["determinism_A"],
                "threshold": st["best"][v]["threshold"],
                "k": st["best"][v]["k"]}
            for v in VARIANTS
        }
    payload["positive_controls"] = controls

    # ---------------- 2. 真实数据
    data = C.load_draws()
    real = {pos: C.kneading_stat(data.digits[:, i], THRESHOLDS, KS)
            for i, pos in enumerate(C.POSITIONS)}
    payload["real"] = real

    # ---------------- 3. iid 零分布
    NULL_REPS = 60
    null_A = {v: [] for v in VARIANTS}
    for _ in range(NULL_REPS):
        s = C.iid_digits(len(data), rng)
        st = C.kneading_stat(s, THRESHOLDS, KS)
        for v in VARIANTS:
            null_A[v].append(st["best"][v]["determinism_A"])
    payload["iid_null"] = {
        v: {
            "reps": NULL_REPS,
            "mean": float(np.mean(null_A[v])),
            "sd": float(np.std(null_A[v], ddof=1)),
            "q025": float(np.quantile(null_A[v], 0.025)),
            "q975": float(np.quantile(null_A[v], 0.975)),
        }
        for v in VARIANTS
    }
    payload["iid_null"]["note"] = (
        "取 min_j(min over thresholds×k) 后的 A 零分布；选择效应已吸收进零分布。"
        "full 变体的基线 ≈0.74 来自首符号由 x_t 自身决定的自耦合，same_side 变体已去除。"
    )

    # ---------------- 4. 污染曲线
    base = C.monotone_partition(C.logistic_orbit(len(data), 3.9, 0.2718))
    eps_grid = (0.0, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0)
    curve = {}
    for eps in eps_grid:
        acc = {v: [] for v in VARIANTS}
        for _ in range(12):
            s = C.contaminate(base, eps, rng) if eps > 0 else base
            st = C.kneading_stat(s, THRESHOLDS_CURVE, (8,))
            for v in VARIANTS:
                acc[v].append(st["best"][v]["determinism_A"])
        curve[f"{eps:.2f}"] = {
            v: {"A_mean": float(np.mean(acc[v])), "A_sd": float(np.std(acc[v], ddof=1))}
            for v in VARIANTS
        }
    payload["contamination_curve"] = {
        "source": "logistic r=3.9 数字化（单调十分位）",
        "reps_per_point": 12,
        "thresholds": list(THRESHOLDS_CURVE),
        "k": 8,
        "curve": curve,
    }

    # 反解 ε*：真实数据的 A 需要多少替换噪声才被单峰轨道解释
    eps_star = {}
    for v in VARIANTS:
        real_A = float(np.mean([real[p]["best"][v]["determinism_A"] for p in C.POSITIONS]))
        hit = None
        for eps in eps_grid:
            if curve[f"{eps:.2f}"][v]["A_mean"] <= real_A + 0.01:
                hit = eps
                break
        eps_star[v] = {"real_mean_A": real_A, "eps_star": hit,
                       "rule": "最小 ε 使 A(ε) ≤ A_real + 0.01"}
    payload["eps_star"] = eps_star

    # ---------------- 5. 朴素禁止词检验的功效演示
    payload["naive_forbidden_words"] = naive_forbidden_word_demo(rng)

    # ---------------- z 分数（对 iid 零分布）
    z = {}
    for v in VARIANTS:
        mu = payload["iid_null"][v]["mean"]
        sd = payload["iid_null"][v]["sd"]
        z[v] = {p: float((real[p]["best"][v]["determinism_A"] - mu) / sd) for p in C.POSITIONS}
    payload["z_vs_iid"] = z

    # ---------------- 判定
    # 主统计量取 same_side（其 iid 基线 = 0，与登记预言一致）；full 变体的基线来自
    # 「首位符号由 x_t 自身决定」的机械自耦合，drop_atom 变体额外剔除转向点所在原子，
    # 只在转向点落在原子内部时必须使用。三者并列报告。
    PV = "same_side"
    checks = {
        "P22-a_positive_controls_zero[same_side]": bool(all(
            controls[c]["same_side"]["min_inversions"] == 0 for c in controls)),
        "P22-a2_positive_controls_zero[drop_atom]": bool(all(
            controls[c]["drop_atom"]["min_inversions"] == 0 for c in controls)),
        "P22-a3_offboundary_turn_needs_drop_atom": bool(
            controls["tent_peak_c0.55"]["same_side"]["min_inversions"] > 0
            and controls["tent_peak_c0.55"]["drop_atom"]["min_inversions"] == 0),
        "P22-b_real_abs_A_lt_0.05[same_side]": bool(all(
            abs(real[p]["best"][PV]["determinism_A"]) < 0.05 for p in C.POSITIONS)),
        "P22-b_real_within_iid_null[same_side]": bool(all(
            abs(z[PV][p]) < 2.0 for p in C.POSITIONS)),
        "P22-b_real_min_inversions_gt0[drop_atom]": bool(all(
            real[p]["best"]["drop_atom"]["inversions"] > 0 for p in C.POSITIONS)),
        "P22-b_full_variant (次级, 有机械基线)": bool(all(
            abs(real[p]["best"]["full"]["determinism_A"]) < 0.05 for p in C.POSITIONS)),
        "P22-c_iid_null_sd_lt_0.02[same_side]": bool(payload["iid_null"][PV]["sd"] < 0.02),
        "P22-d_eps_star_ge_0.4[same_side]": bool(
            eps_star[PV]["eps_star"] is not None and eps_star[PV]["eps_star"] >= 0.4),
        "P22-e_fitted_K_zero_power": bool(
            payload["naive_forbidden_words"]["fitted_K_reject_rate"] == 0.0
            and payload["naive_forbidden_words"]["fixed_K_reject_rate"] > 0.3),
    }
    payload["verdicts"] = checks
    payload["primary_variant"] = PV
    path = C.write_json("w1_kneading.json", payload)
    print(f"[w1] wrote {path}")
    summary = {
        "controls_min_inv": {c: {v: controls[c][v]["min_inversions"] for v in VARIANTS} for c in controls},
        "real_best": {p: {v: {"inv": real[p]["best"][v]["inversions"],
                              "A": round(real[p]["best"][v]["determinism_A"], 4),
                              "j": real[p]["best"][v]["threshold"],
                              "k": real[p]["best"][v]["k"],
                              "cmp": real[p]["best"][v]["comparable"]} for v in VARIANTS}
                      for p in C.POSITIONS},
        "iid_null": payload["iid_null"],
        "z_vs_iid": z,
        "eps_star": eps_star,
        "naive": payload["naive_forbidden_words"],
        "verdicts": checks,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
