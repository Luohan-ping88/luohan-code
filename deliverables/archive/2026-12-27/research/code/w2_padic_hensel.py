"""W2 · p 进线性递推否证：模 2^5 / 5^5 的 Hensel 提升（承路线图 B6）。

数学对象：对序列 x_0..x_{n-1} ∈ Z，问是否存在阶 k≤3 的仿射线性递推
    x_t ≡ b + Σ_{i=1}^k a_i x_{t-i}  (mod p^e),  p∈{2,5}, e=5
等价于线性同余系统 A θ ≡ y (mod p^e)，θ=(b,a_1..a_k) ∈ (Z/p^e)^{k+1}。

命题 14（Hensel 可解性判定）：
  (i)  若系统 mod p^e 有解，则必有解 mod p；
  (ii) 若解集 S_e mod p^e 非空，则 S_{e+1} = {θ + p^e v : θ∈S_e, A v ≡ (y-Aθ)/p^e (mod p)}
       且 |S_{e+1}| = |S_e| · p^{d-r}，d=k+1，r=rank(A mod p)；
  (iii) 只要在某一层 e 解集为空，则一切更高层与一切整数解均不存在（否证一整类仿射递推微状态）。
"""

from __future__ import annotations

import itertools
import time

import numpy as np

import common as C

MAX_K = 3


def build_system(seq: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """A 行 = [1, x_{t-1},...,x_{t-k}]，y_t = x_t，t=k..n-1。"""
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    rows = []
    for t in range(k, n):
        rows.append([1] + [int(seq[t - i]) for i in range(1, k + 1)])
    A = np.asarray(rows, dtype=np.int64)
    y = seq[k:].astype(np.int64)
    return A, y


def solve_mod_p_enum(A: np.ndarray, y: np.ndarray, p: int, k: int) -> list[tuple[int, ...]]:
    """枚举 mod p 的全部解（d=k+1≤4，p≤5 ⇒ 至多 5^4=625 个候选）。"""
    d = k + 1
    A_mod = A % p
    y_mod = y % p
    # 先用前 min(rows, 64) 行筛选，再全量校验
    m = min(len(y), 64)
    A_sub, y_sub = A_mod[:m], y_mod[:m]
    sols: list[tuple[int, ...]] = []
    for theta in itertools.product(range(p), repeat=d):
        th = np.asarray(theta, dtype=np.int64)
        if np.array_equal((A_sub @ th) % p, y_sub):
            if np.array_equal((A_mod @ th) % p, y_mod):
                sols.append(theta)
    return sols


def rank_mod_p(A: np.ndarray, p: int) -> int:
    M = (A % p).astype(np.int64).copy()
    rows, cols = M.shape
    r = 0
    for c in range(cols):
        piv = None
        for i in range(r, rows):
            if M[i, c] % p != 0:
                piv = i
                break
        if piv is None:
            continue
        M[[r, piv]] = M[[piv, r]]
        inv = pow(int(M[r, c]), -1, p)
        M[r] = (M[r] * inv) % p
        for i in range(rows):
            if i != r and M[i, c] % p != 0:
                M[i] = (M[i] - M[i, c] * M[r]) % p
        r += 1
        if r == rows:
            break
    return r


def hensel_lift(A: np.ndarray, y: np.ndarray, p: int, k: int, e_max: int = 5) -> dict:
    """逐层 Hensel 提升，返回每层解集大小与是否可解。"""
    d = k + 1
    sols = solve_mod_p_enum(A, y, p, k)
    levels = [{"e": 1, "mod": p, "n_solutions": len(sols)}]
    if not sols:
        for e in range(2, e_max + 1):
            levels.append({"e": e, "mod": p**e, "n_solutions": 0})
        return {"solvable_mod_p": False, "solvable_mod_pe": False, "levels": levels, "solutions": []}
    cur_mod = p
    r = rank_mod_p(A, p)
    for e in range(2, e_max + 1):
        new_mod = p**e
        nxt: list[tuple[int, ...]] = []
        # 用前若干行做残差约束，再全量校验
        m_check = min(len(y), 32)
        A_red = A[:m_check]
        y_red = y[:m_check]
        for theta in sols:
            th = np.asarray(theta, dtype=np.int64)
            res = (y_red - A_red @ th) // cur_mod
            res_mod = res % p
            # 枚举 v ∈ {0..p-1}^d，要求 A_red v ≡ res_mod (mod p)
            for v in itertools.product(range(p), repeat=d):
                vv = np.asarray(v, dtype=np.int64)
                if np.array_equal((A_red @ vv) % p, res_mod):
                    cand = tuple(int(t + cur_mod * vv[i]) for i, t in enumerate(theta))
                    cc = np.asarray(cand, dtype=np.int64)
                    if np.array_equal((A % new_mod @ cc) % new_mod, y % new_mod):
                        nxt.append(cand)
        sols = nxt
        cur_mod = new_mod
        levels.append({"e": e, "mod": cur_mod, "n_solutions": len(sols)})
        if not sols:
            break
    return {
        "solvable_mod_p": True,
        "solvable_mod_pe": len(sols) > 0,
        "rank_mod_p": r,
        "expected_lift_factor": int(p ** (d - r)),
        "levels": levels,
        "solutions": [list(s) for s in sols[:8]],
    }


def check_recurrence(seq: np.ndarray, k: int, theta: tuple[int, ...], mod: int) -> bool:
    A, y = build_system(seq, k)
    th = np.asarray(theta, dtype=np.int64)
    return bool(np.array_equal((A @ th) % mod, y % mod))


def make_affine_sequence(n: int, k: int, coeffs: tuple[int, ...], b: int, mod: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = [int(v) for v in rng.integers(0, mod, size=k)]
    for t in range(k, n):
        val = b + sum(coeffs[i] * x[t - 1 - i] for i in range(k))
        x.append(int(val % mod))
    return np.asarray(x, dtype=np.int64)


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    n = len(d)
    payload: dict = {
        "workflow": "W2 p-adic Hensel linear-recurrence refutation (B6)",
        "env": C.dump_env(),
        "n_draws": n,
        "period_range": [d.period[0], d.period[-1]],
        "targets": {"p": [2, 5], "e": 5, "mod": [32, 3125], "max_order": MAX_K},
    }

    def refute_stream(seq: np.ndarray) -> dict:
        out = {}
        for p in (2, 5):
            rows = {}
            for k in range(0, MAX_K + 1):
                A, y = build_system(seq, k)
                res = hensel_lift(A, y, p, k, 5)
                rows[f"k={k}"] = {
                    "solvable_mod_p": res["solvable_mod_p"],
                    "solvable_mod_pe": res["solvable_mod_pe"],
                    "levels": res["levels"],
                    "n_solutions_final": res["levels"][-1]["n_solutions"],
                    "rank_mod_p": res.get("rank_mod_p"),
                }
            out[f"mod_{p}^5"] = rows
        return out

    # 1) 真实数据：5 个位置的数字流 + 整期 5 位整数流
    real: dict = {"positions": {}, "integer_value": {}}
    for j, pos in enumerate(C.POSITIONS):
        real["positions"][pos] = refute_stream(d.digits[:, j].astype(np.int64))
    real["integer_value"] = refute_stream(d.values)
    payload["real"] = real

    # 2) 阳性对照：已知仿射递推（应可解且含真系数）；阶数超界（应不可解）
    controls: dict = {}
    cases = [
        ("affine_order2_mod32", 2, (3, 5), 7, 32, 11),
        ("affine_order3_mod32", 3, (3, 5, 1), 7, 32, 12),
        ("affine_order2_mod3125", 2, (17, 23), 41, 3125, 13),
        ("affine_order3_mod3125", 3, (17, 23, 5), 41, 3125, 14),
    ]
    for name, k, coeffs, b, mod, seed in cases:
        seq = make_affine_sequence(600, k, coeffs, b, mod, seed)
        p = 2 if mod == 32 else 5
        A, y = build_system(seq, k)
        res = hensel_lift(A, y, p, k, 5)
        true_theta = (b, *coeffs)
        controls[name] = {
            "true_theta": list(true_theta),
            "true_theta_in_solution_set": bool(
                res["solvable_mod_pe"]
                and check_recurrence(seq, k, true_theta, mod)
                and any(all((s[i] - true_theta[i]) % mod == 0 for i in range(k + 1)) for s in res["solutions"])
            ),
            "solvable_mod_pe": res["solvable_mod_pe"],
            "n_solutions_final": res["levels"][-1]["n_solutions"],
            "levels": res["levels"],
        }
    # 阳性对照 2：用真解在更低阶尝试应不可解（阶数不足的否证能力）
    seq_o3 = make_affine_sequence(600, 3, (3, 5, 1), 7, 32, 12)
    A2, y2 = build_system(seq_o3, 2)
    low = hensel_lift(A2, y2, 2, 2, 5)
    controls["order3_seq_tested_at_order2"] = {
        "solvable_mod_pe": low["solvable_mod_pe"],
        "levels": low["levels"],
    }
    # 阴性对照：阶 4 递推在阶 ≤3 下应被否证
    seq_o4 = make_affine_sequence(600, 4, (3, 5, 1, 7), 9, 32, 15)
    A3, y3 = build_system(seq_o4, 3)
    neg = hensel_lift(A3, y3, 2, 3, 5)
    controls["order4_seq_tested_at_order3"] = {
        "solvable_mod_pe": neg["solvable_mod_pe"],
        "levels": neg["levels"],
    }
    payload["controls"] = controls

    # 3) 汇总：真实数据是否在 k≤3 任一阶/任一 p 可解
    any_solvable = False
    for stream in list(real["positions"].values()) + [real["integer_value"]]:
        for p_key, rows in stream.items():
            for k_key, row in rows.items():
                if row["solvable_mod_pe"]:
                    any_solvable = True
    payload["summary"] = {
        "any_affine_recurrence_k_le_3_mod_32_or_3125": any_solvable,
        "verdict": "REFUTED_ALL_k_le_3" if not any_solvable else "SOLVABLE_FOUND",
        "note": "不可解在 mod p 层即已否证（无需提升到 p^5）；阳性对照证明求解器可识别真递推",
    }
    payload["elapsed_s"] = round(time.time() - t0, 2)
    C.write_json("w2_padic_hensel.json", payload)
    print(f"[W2] done in {payload['elapsed_s']}s; summary={payload['summary']}")
    for name, row in controls.items():
        print(f"[W2] control {name}: solvable={row['solvable_mod_pe']} levels={[l['n_solutions'] for l in row['levels']]}")


if __name__ == "__main__":
    main()
