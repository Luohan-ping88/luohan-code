"""方向 3（核心计算逻辑 / 训练策略）：B13 可识别性的秩条件与最小样本量 n*。

模型族（命题 21 已否证其相容性，本轮问「若相容，能被识别到什么程度」）：
    x_{t+1} = a·x_t² + b·x_t + c  (mod 10),   θ=(a,b,c) ∈ Z_10³

要点：Z_10 ≅ Z_2 × Z_5（CRT），线性化后的解集是仿射子空间，
     参数纤维 = 2^{d_2}·5^{d_5}，d_p = 3 − rank_p(M_p)。
     关键事实：F_2 上 x²=x ⇒ 列 2 = 列 1 ⇒ rank_2 ≤ 2 ⇒ **d_2 ≥ 1 恒成立**，
     故参数级永远不可识别（任何 n），而函数级可识别当且仅当轨道访问满 10 个数字。

产物：results/w3_identifiability.json
"""

from __future__ import annotations

import itertools
import json

import numpy as np

import eve_common as C

ALPHABET = 10


def poly_map(a: int, b: int, c: int, mod: int = ALPHABET) -> np.ndarray:
    x = np.arange(mod, dtype=np.int64)
    return (a * x * x + b * x + c) % mod


def orbit_of(a: int, b: int, c: int, x0: int, n: int) -> np.ndarray:
    x = np.empty(n, dtype=np.int64)
    v = int(x0)
    for t in range(n):
        x[t] = v
        v = (a * v * v + b * v + c) % ALPHABET
    return x


def rank_mod_p(rows: np.ndarray, p: int) -> int:
    """GF(p) 上的行阶梯秩。"""
    m = np.array(rows, dtype=np.int64) % p
    r = 0
    ncol = m.shape[1]
    for col in range(ncol):
        piv = None
        for i in range(r, m.shape[0]):
            if m[i, col] % p:
                piv = i
                break
        if piv is None:
            continue
        m[[r, piv]] = m[[piv, r]]
        inv = pow(int(m[r, col]), -1, p)
        m[r] = (m[r] * inv) % p
        for i in range(m.shape[0]):
            if i != r and m[i, col] % p:
                m[i] = (m[i] - m[i, col] * m[r]) % p
        r += 1
        if r == m.shape[0]:
            break
    return r


def solve_bruteforce(seq: np.ndarray) -> dict:
    """穷举 10³ 候选，返回相容集合、参数纤维与函数（10 值表）级去重结果。"""
    seq = np.asarray(seq, dtype=np.int64)
    if len(seq) < 2:
        raise ValueError("need >=2 samples")
    pairs = list(zip(seq[:-1].tolist(), seq[1:].tolist()))
    sols = []
    for a, b, c in itertools.product(range(10), repeat=3):
        if all((a * x * x + b * x + c) % 10 == y for x, y in pairs):
            sols.append((a, b, c))
    tables = {tuple(poly_map(a, b, c).tolist()) for a, b, c in sols}
    return {
        "n_samples": int(len(seq)),
        "param_fiber": int(len(sols)),
        "function_fiber": int(len(tables)),
        "solutions": sols,
        "functions": sorted(tables),
    }


def rank_analysis(seq: np.ndarray) -> dict:
    seq = np.asarray(seq, dtype=np.int64)
    xs = seq[:-1]
    rows = np.stack([(xs * xs) % 10, xs % 10, np.ones_like(xs)], axis=1)
    out = {"n_eq": int(len(xs)), "visited_all": int(len(set(seq.tolist()))),
           "visited_mod2": sorted({int(v) % 2 for v in seq.tolist()}),
           "visited_mod5": sorted({int(v) % 5 for v in seq.tolist()})}
    for p in (2, 5):
        r = rank_mod_p(rows % p, p)
        out[f"rank_{p}"] = int(r)
        out[f"d_{p}"] = int(3 - r)
    out["predicted_param_fiber"] = int(2 ** out["d_2"] * 5 ** out["d_5"])
    return out


def main() -> None:
    rng = np.random.default_rng(C.SEED)
    data = C.load_draws()
    payload: dict = {"env": C.dump_env(), "design": {
        "family": "x_{t+1}=a x_t^2+b x_t+c mod 10",
        "param_fiber": "2^{d_2} * 5^{d_5}, d_p = 3 - rank_p(M), M rows (x^2,x,1)",
    }}

    # ---------- 0. 恒等零多项式（说明参数不可识别的根源）
    vanishing = [(a, b, c) for a, b, c in itertools.product(range(10), repeat=3)
                 if all(poly_map(a, b, c)[x] == 0 for x in range(10))]
    payload["vanishing_polynomials"] = {
        "count": len(vanishing),
        "list": vanishing,
        "note": "5x^2+5x = 5x(x+1) 恒为 10 的倍数；非零零多项式 ⇒ 参数映射非单射",
    }

    # ---------- 1. 秩条件与精确计数的一致性（多种子）
    checks = []
    for a, b, c in ((3, 7, 4), (7, 3, 1), (1, 0, 1), (9, 5, 2), (2, 6, 8)):
        for x0 in (0, 1, 3, 5, 7):
            seq = orbit_of(a, b, c, x0, 400)
            ra = rank_analysis(seq)
            bf = solve_bruteforce(seq)
            checks.append({
                "true": [a, b, c], "x0": x0,
                "rank2": ra["rank_2"], "rank5": ra["rank_5"],
                "pred_param_fiber": ra["predicted_param_fiber"],
                "bf_param_fiber": bf["param_fiber"],
                "bf_function_fiber": bf["function_fiber"],
                "visited_mod2": ra["visited_mod2"], "visited_mod5": ra["visited_mod5"],
                "visited_all10": ra["visited_all"],
                "match": ra["predicted_param_fiber"] == bf["param_fiber"],
            })
    payload["rank_vs_bruteforce"] = {
        "cases": checks,
        "all_match": bool(all(c["match"] for c in checks)),
        "n_cases": len(checks),
    }

    # ---------- 2. n* 网格：固定种子，看计数是否随 n 变化
    a, b, c, x0 = 3, 7, 4, 0
    grid = []
    for n in (2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 60, 200, 1000, 3000):
        seq = orbit_of(a, b, c, x0, n)
        ra = rank_analysis(seq)
        bf = solve_bruteforce(seq)
        grid.append({
            "n": n, "visited_all10": ra["visited_all"],
            "rank2": ra["rank_2"], "rank5": ra["rank_5"],
            "pred": ra["predicted_param_fiber"],
            "bf_param": bf["param_fiber"], "bf_functions": bf["function_fiber"],
        })
    payload["n_star_grid"] = {
        "true": [a, b, c], "x0": x0, "grid": grid,
        "note": "固定种子下参数纤维在覆盖饱和后**不再随 n 变小**；n 不是约束条件，覆盖集 V 才是",
    }
    # 同一映射、奇偶种子对照（解释历史 10 vs 20 的差异来源）
    par = {}
    for seed in (0, 1):
        seq = orbit_of(a, b, c, seed, 3000)
        par[f"x0={seed}"] = rank_analysis(seq) | {"bf": solve_bruteforce(seq)["param_fiber"]}
    payload["seed_parity_contrast"] = par

    # ---------- 3. 函数级可识别：精确关系 function_fiber = param_fiber / 2
    ver = []
    for a2, b2, c2 in ((3, 7, 4), (7, 3, 1), (1, 0, 1), (9, 5, 2)):
        for seed in (0, 1, 2, 4):
            seq = orbit_of(a2, b2, c2, seed, 400)
            bf = solve_bruteforce(seq)
            ra = rank_analysis(seq)
            ver.append({
                "true": [a2, b2, c2], "x0": seed,
                "visited": int(len(set(seq.tolist()))),
                "rank2": ra["rank_2"], "rank5": ra["rank_5"],
                "param_fiber": bf["param_fiber"], "function_fiber": bf["function_fiber"],
                "half_ok": bf["function_fiber"] * 2 == bf["param_fiber"],
                "fiber1_iff_ranks": (bf["function_fiber"] == 1) == (ra["rank_2"] == 2 and ra["rank_5"] == 3),
            })
    all_cases = ver + [
        {"true": c["true"], "x0": c["x0"], "param_fiber": c["bf_param_fiber"],
         "function_fiber": c["bf_function_fiber"],
         "half_ok": c["bf_function_fiber"] * 2 == c["bf_param_fiber"],
         "fiber1_iff_ranks": (c["bf_function_fiber"] == 1) == (c["rank2"] == 2 and c["rank5"] == 3),
         "visited": c["visited_all10"], "rank2": c["rank2"], "rank5": c["rank5"]}
        for c in checks
    ] + [
        {"true": [a, b, c], "x0": x0, "param_fiber": g["bf_param"],
         "function_fiber": g["bf_functions"],
         "half_ok": g["bf_functions"] * 2 == g["bf_param"],
         "fiber1_iff_ranks": (g["bf_functions"] == 1) == (g["rank2"] == 2 and g["rank5"] == 3),
         "visited": g["visited_all10"], "rank2": g["rank2"], "rank5": g["rank5"]}
        for g in grid
    ]
    payload["function_level_identifiability"] = {
        "cases": all_cases,
        "all_half_relation_ok": bool(all(c["half_ok"] for c in all_cases)),
        "all_fiber1_iff_ranks_ok": bool(all(c["fiber1_iff_ranks"] for c in all_cases)),
        "n_cases": len(all_cases),
        "proposition": "函数纤维 = 参数纤维/2（零多项式 5x^2+5x 的阶恰为 2）；"
                       "函数级可识别 ⟺ rank_2=2 ∧ rank_5=3（覆盖条件，与 n 无关）",
    }

    # ---------- 3b. |V|=10 是否可达（决定性：多项式轨道在 Z_10 上必然最终周期）
    best_visited = 0
    reach10 = None
    for a3, b3, c3 in itertools.product(range(10), repeat=3):
        for seed in (0, 1, 2, 3, 4):
            seq = orbit_of(a3, b3, c3, seed, 200)
            v = len(set(seq.tolist()))
            if v > best_visited:
                best_visited = v
                reach10 = {"true": [a3, b3, c3], "x0": seed, "visited": v}
            if best_visited == 10:
                break
        if best_visited == 10:
            break
    payload["max_coverage_search"] = {
        "max_visited": best_visited, "example": reach10, "grid": "10^3 polys × 5 seeds, n=200",
    }

    # ---------- 3c. 覆盖阈值才是 n*：用满覆盖映射 f(x)=x+1 演示
    grid2 = []
    for n in range(2, 14):
        seq = orbit_of(0, 1, 1, 0, n)
        ra = rank_analysis(seq)
        bf = solve_bruteforce(seq)
        grid2.append({"n": n, "visited": ra["visited_all"],
                      "rank2": ra["rank_2"], "rank5": ra["rank_5"],
                      "param_fiber": bf["param_fiber"], "function_fiber": bf["function_fiber"]})
    payload["coverage_threshold_grid"] = {
        "true": [0, 1, 1], "x0": 0, "grid": grid2,
        "note": "f(x)=x+1 mod 10。两个不同阈值：(a) 函数级可识别 n*_fun = 首次 |Φ_fun|=1"
                "（秩条件满足）；(b) 全域覆盖 n*_cov = 首次访问满 10 个数字。二者不可混用。",
        "n_star_function": next((g["n"] for g in grid2 if g["function_fiber"] == 1), None),
        "n_star_coverage": next((g["n"] for g in grid2 if g["visited"] == 10), None),
    }

    # ---------- 4. 真实数据（5 位置）
    real = {}
    for i, pos in enumerate(C.POSITIONS):
        seq = data.digits[:, i]
        bf = solve_bruteforce(seq)
        # 冲突时刻：第一个使所有候选失效的 t
        alive = set(itertools.product(range(10), repeat=3))
        t_ref = None
        for t in range(len(seq) - 1):
            x, y = int(seq[t]), int(seq[t + 1])
            alive = {s for s in alive if (s[0] * x * x + s[1] * x + s[2]) % 10 == y}
            if not alive:
                t_ref = t + 1
                break
        real[pos] = {
            "param_fiber": bf["param_fiber"],
            "function_fiber": bf["function_fiber"],
            "t_refute": t_ref,
            "visited_all10": int(len(set(seq.tolist()))),
        }
    payload["real"] = real

    # ---------- 5. 判定（登记原文 vs 修正后命题，两者并列，不改登记）
    verdicts = {
        "P23-a_rank_formula_matches_bruteforce": payload["rank_vs_bruteforce"]["all_match"],
        "P23-b_registered_biconditional_visited10": bool(all(
            (v["function_fiber"] == 1) == (v["visited"] == 10)
            for v in payload["function_level_identifiability"]["cases"])),
        "P23-b_prime_half_relation": payload["function_level_identifiability"]["all_half_relation_ok"],
        "P23-b_prime2_fiber1_iff_ranks": payload["function_level_identifiability"]["all_fiber1_iff_ranks_ok"],
        "P23-c_param_fiber_ge_2_all_n": bool(all(c["bf_param_fiber"] >= 2 for c in checks)
                                             and all(g["bf_param"] >= 2 for g in grid)),
        "P23-d_registered_n_star_le_200": bool(any(g["visited_all10"] == 10 for g in grid
                                                   if g["n"] <= 200)),
        "P23-d_prime_fiber_constant_in_n": bool(len({g["bf_param"] for g in grid if g["n"] >= 3}) == 1),
        "P23-e_real_fiber_zero": bool(all(real[p]["param_fiber"] == 0 for p in C.POSITIONS)),
    }
    payload["verdicts"] = verdicts
    path = C.write_json("w3_identifiability.json", payload)
    print(f"[w3] wrote {path}")
    print(json.dumps({
        "vanishing": payload["vanishing_polynomials"]["list"],
        "rank_vs_bf_all_match": payload["rank_vs_bruteforce"]["all_match"],
        "rank_cases": [(c["true"], c["x0"], c["rank2"], c["rank5"], c["pred_param_fiber"],
                        c["bf_param_fiber"], c["bf_function_fiber"]) for c in checks],
        "n_star_grid": grid,
        "seed_parity": par,
        "function_id_all_half_ok": payload["function_level_identifiability"]["all_half_relation_ok"],
        "function_id_all_fiber1_ok": payload["function_level_identifiability"]["all_fiber1_iff_ranks_ok"],
        "function_cases": [(c["true"], c["x0"], c["visited"], c["param_fiber"], c["function_fiber"])
                           for c in payload["function_level_identifiability"]["cases"]],
        "max_coverage": payload["max_coverage_search"],
        "coverage_threshold_grid": payload["coverage_threshold_grid"],
        "real": real,
        "verdicts": verdicts,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
