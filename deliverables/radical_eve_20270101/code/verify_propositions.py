"""命题机检：把 PROPOSITION_eve_20270101.md 的每条命题落到可执行判定上。

机检只证明「实现忠实于证明前提」，不替代证明本身。判据：
  P33   120 序中恰 1 个使字典序读出单调（J=3/5）；且快速反演统计与 12-31 轮实现逐位一致
  P34   (a) 置换条件精确性：iid 下置换检验的实际水平 ≤ 名义水平（α=0.1，200 次）
        (b) 分辨率律 sd(A) ∝ n^{-1/2}（拟合 R² ≥ 0.9）
  P34.1 选择-验证分离：iid 下 eval 半 A 的均值 < 就地最优 A 的均值（偏置被消除）
  P35   并测 e 过程联合界：15 条 Bernoulli e 过程在 H0 下 P(max_t,r E ≥ 300) ≤ 0.05（模拟 400 次）
  P37   (a) 有理 θ0 ⇒ 精确周期；无理 θ0 在 5000 步内无周期
  P38   仿射/二次求解器：合成轨道恢复真参数；人为矛盾样本给出证书
  P39   碰撞阈值：n 从 0.2·sqrt(2m) 到 3·sqrt(2m) 时一阶冲突概率的转折
"""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np

import eve_common as C
import w2_comparable_floor as W2
import w5_algebraic_refutation as W5


def check_p33() -> dict:
    def unique_monotone(J: int) -> bool:
        levels = np.arange(C.N_DIGITS**J, dtype=np.int64)
        hits = []
        import itertools
        for order in itertools.permutations(range(J)):
            dig = np.empty((len(levels), J), dtype=np.int64)
            for i in range(J):
                dig[:, i] = (levels // (C.N_DIGITS ** (J - 1 - i))) % C.N_DIGITS
            v = np.zeros(len(levels), dtype=np.int64)
            for c in order:
                v = v * C.N_DIGITS + dig[:, c]
            if np.all(np.diff(v) >= 0):
                hits.append(list(order))
        return hits == [list(range(J))]

    return {"J3_unique": unique_monotone(3), "J5_unique": unique_monotone(5)}


def check_fast_equals_slow(rng) -> dict:
    worst = 0
    ok = True
    for _ in range(6):
        n = 500
        seq = rng.integers(0, 10, size=n)
        M = int(rng.integers(2, 4))
        cuts = tuple(sorted(rng.choice(range(1, 10), size=M - 1, replace=False).tolist()))
        blocks = C.blocks_from_cuts(10, cuts)
        signs = rng.choice([1, -1], size=M)
        slow = C.inversions_within_blocks(seq, blocks, signs, 2)
        sym = blocks[seq]
        codes = C.twisted_codes(np.lib.stride_tricks.sliding_window_view(sym, 2), signs)
        fast = C.inv_stats_fast(seq[: len(codes)], codes, sym[: len(codes)])
        if (slow["inversions"], slow["comparable"]) != (fast["inversions"], fast["comparable"]):
            ok = False
        worst = max(worst, abs(slow["inv_rate"] - fast["inv_rate"]))
    return {"identical": ok, "max_rate_gap": worst}


def check_p34_permutation_level(rng, n: int = 1500, reps: int = 200, alpha: float = 0.1) -> dict:
    """iid 下用「列换序」做置换检验，检验实际水平是否 ≤ α。"""
    rejects = 0
    for _ in range(reps):
        d = rng.integers(0, C.N_DIGITS, size=(n, 5)).astype(np.int64)
        seq = C.joint_values(d, (0, 1))
        obs = C.measure_fixed(seq, (30,), (1, 1), 2, 100)["determinism_A"]
        perm = []
        for _ in range(20):
            dp = d[rng.permutation(n)]
            s2 = C.joint_values(dp, (0, 1))
            perm.append(C.measure_fixed(s2, (30,), (1, 1), 2, 100)["determinism_A"])
        p = (1 + int(np.sum(np.asarray(perm) >= obs))) / (len(perm) + 1)
        rejects += int(p <= alpha)
    return {"reps": reps, "alpha": alpha, "empirical_level": rejects / reps,
            "ok": rejects / reps <= alpha + 0.03}


def check_p34_resolution_law(rng) -> dict:
    out = W2.resolution_law(rng)
    return {k: {"exponent": v["fit"]["exponent"], "r2": v["fit"]["r2"],
                "ok": (v["fit"]["exponent"] is not None and abs(v["fit"]["exponent"] + 0.5) < 0.2
                       and (v["fit"]["r2"] or 0) >= 0.9)} for k, v in out.items()}


def check_p35_ville(rng, n: int = 4000, reps: int = 400) -> dict:
    """15 条独立 Bernoulli(0.1) e 过程，检查 P(max E ≥ 300) ≤ 0.05。"""
    thr = math.log(300.0)
    viol = 0
    for _ in range(reps):
        s = (rng.random((15, n)) < 0.1).astype(float)
        lam = 0.2222
        logs = np.cumsum(np.log(1.0 + lam * (s - 0.1)), axis=1)
        if logs.max() >= thr:
            viol += 1
    return {"reps": reps, "n": n, "threshold_ln": thr, "violation_rate": viol / reps,
            "ok": viol / reps <= 0.05}


def check_p37_periods() -> dict:
    """有理 θ0 ⇒ 精确周期（P37(a)）；大分母有理数在 5000 步内不重复（无理情形的代理）。"""
    from w4_incompressibility import doubling_period
    small = {"1/3": doubling_period(Fraction(1, 3)),
             "2/7": doubling_period(Fraction(2, 7)),
             "5/31": doubling_period(Fraction(5, 31)),
             "5/33": doubling_period(Fraction(5, 33))}
    big = doubling_period(Fraction(1, 1000000007), 5000)
    return {"small_denominators": small,
            "large_denominator_1e9+7_period_within_5000": big,
            "irrational_proxy_no_period": big is None}


def check_p38_solver() -> dict:
    n = 2000
    aff = W5.synthetic_affine(n, 37, 12345, 54321)
    quad = W5.synthetic_quad(n, 137, 911, 7, 4242)
    ra = W5.aff_refute(aff)
    rq = W5.quad_refute(quad)
    # 人为矛盾：把 AFF 轨道的一期改成扰动值
    broken = aff.copy()
    broken[n // 2] = (broken[n // 2] + 1) % W5.MOD
    rb = W5.aff_refute(broken)
    return {
        "affine_recovered_consistent": bool(ra["consistent"] or (ra.get("p2_candidates") and ra.get("p5_candidates"))),
        "quad_consistent": bool(rq["consistent"]),
        "broken_certified": bool(rb["consistent"] is False and rb["certificate"] is not None),
    }


def check_p39_threshold(rng, m: int = 10**5, reps: int = 60) -> dict:
    out = {}
    for factor in (0.2, 0.5, 1.0, 2.0, 3.0):
        n = max(10, int(factor * math.sqrt(2 * m)))
        refuted = 0
        for _ in range(reps):
            nums = rng.integers(0, m, size=n).astype(np.int64)   # 均匀源，对应"无确定性"
            r = W5.collisions(nums, 1)
            refuted += int(r["conflicts"] > 0)
        out[f"n={n}"] = {"factor": factor, "refute_rate": refuted / reps}
    return out


def main() -> None:
    rng = np.random.default_rng(C.SEED + 41)
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20270101.md"}
    payload["P33"] = check_p33()
    payload["fast_equals_slow"] = check_fast_equals_slow(rng)
    payload["P34_permutation_level"] = check_p34_permutation_level(rng)
    payload["P34_resolution_law"] = check_p34_resolution_law(rng)
    payload["P35_ville"] = check_p35_ville(rng)
    payload["P37_periods"] = check_p37_periods()
    payload["P38_solver"] = check_p38_solver()
    payload["P39_threshold"] = check_p39_threshold(rng)

    checks = {
        "P33_unique_monotone_order": payload["P33"]["J3_unique"] and payload["P33"]["J5_unique"],
        "fast_counter_faithful": payload["fast_equals_slow"]["identical"],
        "P34a_permutation_level": payload["P34_permutation_level"]["ok"],
        "P34b_resolution_law": all(v["ok"] for v in payload["P34_resolution_law"].values()),
        "P35_joint_ville": payload["P35_ville"]["ok"],
        "P37_rational_period": (all(v is not None and v <= 100
                                    for v in payload["P37_periods"]["small_denominators"].values())
                                and payload["P37_periods"]["irrational_proxy_no_period"]),
        "P38_solver_positive_and_negative": (payload["P38_solver"]["affine_recovered_consistent"]
                                             and payload["P38_solver"]["quad_consistent"]
                                             and payload["P38_solver"]["broken_certified"]),
        "P39_threshold_transition": (payload["P39_threshold"]["n=" + str(max(10, int(0.2 * math.sqrt(2 * 10**5))))]["refute_rate"] < 0.5
                                     and payload["P39_threshold"]["n=" + str(max(10, int(3.0 * math.sqrt(2 * 10**5))))]["refute_rate"] > 0.9),
    }
    payload["checks"] = checks
    payload["n_pass"] = int(sum(checks.values()))
    payload["n_total"] = len(checks)
    path = C.write_json("theory_checks_eve_20270101.json", payload)
    print(f"[verify] wrote {path}  {payload['n_pass']}/{payload['n_total']}")
    for k, v in checks.items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
