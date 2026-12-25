"""W2 · 高风险高回报：把开奖序列当作确定性微观状态机的输出，尝试复原其生成规则。

被检验的假说族（每个都可精确证伪）：
H-LCG   : 存在 a, c, m 使 x_{n+1} = a x_n + c (mod m)，x 为 5 位数值；
H-AFF10 : 存在 A ∈ Z_10^{5×5}, b ∈ Z_10^5 使 d_{n+1} = A d_n + b (mod 10)，d 为 5 维数字向量；
H-AFF2  : 同上但在 GF(2) 上，状态取 20 位（5 位数字 × 4 bit）；
H-COLL  : 生成器周期 < 1e5 时，历史 5 位数应出现超额碰撞。

每个假说都配阳性对照（用已知生成规则合成数据），确保检测器不是「永远返回失败」。
运行：
    /home/trae/venv-pl5/bin/python deliverables/radical_20261225/code/w2_microstate.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

MOD = 100_000


# --------------------------------------------------------------- GF(p) 线性求解


def _solve_one_output(features: np.ndarray, rhs: np.ndarray, p: int) -> np.ndarray | None:
    """单个输出维的 GF(p) 线性方程组求解；无解返回 None。"""
    take, d = features.shape
    aug = np.concatenate(
        [np.asarray(features, dtype=np.int64) % p, (np.asarray(rhs, dtype=np.int64) % p).reshape(-1, 1)],
        axis=1,
    )
    row = 0
    pivot_cols: list[int] = []
    for col in range(d):
        piv = None
        for r in range(row, take):
            if aug[r, col] % p:
                piv = r
                break
        if piv is None:
            continue
        aug[[row, piv]] = aug[[piv, row]]
        inv = pow(int(aug[row, col]) % p, p - 2, p) if p > 2 else 1
        aug[row] = (aug[row] * inv) % p
        for r in range(row + 1, take):
            if aug[r, col] % p:
                aug[r] = (aug[r] - aug[r, col] * aug[row]) % p
        pivot_cols.append(col)
        row += 1
        if row == take:
            break
    for r in range(row, take):
        if np.all(aug[r, :d] % p == 0) and aug[r, d] % p != 0:
            return None
    theta = np.zeros(d, dtype=np.int64)
    for i in range(len(pivot_cols) - 1, -1, -1):
        col = pivot_cols[i]
        s = int(aug[i, d])
        for c2 in range(col + 1, d):
            s = (s - int(aug[i, c2]) * int(theta[c2])) % p
        theta[col] = s % p
    return theta


def solve_affine_gf(features: np.ndarray, targets: np.ndarray, p: int) -> np.ndarray | None:
    """求 θ（d × K）使 features @ θ ≡ targets (mod p)；任一输出维无解返回 None。

    关键：5 个输出维各自有独立的系数列，不能把所有输出摊平成一个共享向量来解。
    """
    n_eq, d = features.shape
    take = min(n_eq, d + 10)
    theta = np.zeros((d, targets.shape[1]), dtype=np.int64)
    for k in range(targets.shape[1]):
        th = _solve_one_output(features[:take], targets[:take, k], p)
        if th is None:
            return None
        theta[:, k] = th
    return theta


def verify_affine_gf(features: np.ndarray, targets: np.ndarray, theta: np.ndarray, p: int) -> int:
    """返回不匹配的方程个数（0 表示全部满足）。"""
    pred = (features @ theta) % p
    return int(np.sum((pred - (targets % p)) % p != 0))


def build_affine_features(digits: np.ndarray, order: int) -> tuple[np.ndarray, np.ndarray]:
    """构造 d_{n+1} = A[d_n;...;d_{n-order};1] 的特征/目标（数字向量版）。"""
    n = len(digits)
    rows = []
    ys = []
    for t in range(order, n):
        parts = [digits[t - k].astype(np.int64) for k in range(1, order + 1)]
        rows.append(np.concatenate(parts + [np.ones(1, dtype=np.int64)]))
        ys.append(digits[t].astype(np.int64))
    return np.asarray(rows), np.asarray(ys)


def build_bit_features(digits: np.ndarray, order: int) -> tuple[np.ndarray, np.ndarray]:
    """把每个数字展开为 4 bit，状态 20 位，构造 GF(2) 仿射特征。"""
    bits = np.concatenate([C.digit_to_bits(digits[:, j]) for j in range(5)], axis=1)  # (n,20)
    n = len(bits)
    rows = []
    ys = []
    for t in range(order, n):
        parts = [bits[t - k].astype(np.int64) for k in range(1, order + 1)]
        rows.append(np.concatenate(parts + [np.ones(1, dtype=np.int64)]))
        ys.append(bits[t].astype(np.int64))
    return np.asarray(rows, dtype=np.int64), np.asarray(ys, dtype=np.int64)


def test_affine_family(digits: np.ndarray, p: int, order: int, kind: str) -> dict:
    if kind == "digit":
        X, Y = build_affine_features(digits, order)
    else:
        X, Y = build_bit_features(digits, order)
    theta = solve_affine_gf(X, Y, p)
    base = {
        "kind": kind,
        "field": f"GF({p})",
        "order": order,
        "n_equations": int(X.shape[0] * Y.shape[1]),
        "n_unknowns": int(X.shape[1] * Y.shape[1]),
    }
    if theta is None:
        base.update(
            {
                "solvable": False,
                "verified": False,
                "mismatch_equations": int(X.shape[0] * Y.shape[1]),
                "reason": f"前 {X.shape[1] + 10} 条方程已矛盾，不存在该域上的仿射映射",
            }
        )
        return base
    mism = verify_affine_gf(X, Y, theta, p)
    base.update(
        {
            "solvable": True,
            "verified": mism == 0,
            "mismatch_equations": mism,
            "theta": theta.tolist(),
        }
    )
    return base


# ------------------------------------------------------------------ LCG 复原


def lcg_gcd_candidate(values: np.ndarray) -> dict:
    """用恒等式 t_{i+2} t_i ≡ t_{i+1}^2 (mod m) 估计候选模数。

    任一模数为 m 的 LCG 都满足该式；因此 m | g，g 为所有 i 的表达式最大公约数。
    若 g 没有大于 1 的因子，则不存在任何模数 > 1 的 LCG 解释该序列。
    """
    t = np.diff(values.astype(np.int64))
    t = t[t != 0]
    if len(t) < 3:
        return {"candidate_modulus": 0, "reason": "差分过短"}
    exprs = [abs(int(t[i + 2]) * int(t[i]) - int(t[i + 1]) ** 2) for i in range(len(t) - 2)]
    g = 0
    for e in exprs:
        g = math.gcd(g, e)
        if g == 1:
            break
    return {
        "candidate_modulus": int(g),
        "n_terms": len(exprs),
        "has_nontrivial_divisor": bool(g > 1),
        "contains_1e5": bool(g % MOD == 0) if g else False,
        "gcd_first_terms": exprs[:5],
    }


def lcg_recover_and_verify(values: np.ndarray, m: int = MOD) -> dict:
    """在给定模数下恢复 (a, c) 并用全部转移复核。"""
    x = values.astype(np.int64) % m
    a_votes: dict[int, int] = {}
    for i in range(len(x) - 2):
        t0 = int((x[i + 1] - x[i]) % m)
        t1 = int((x[i + 2] - x[i + 1]) % m)
        if math.gcd(t0, m) != 1:
            continue
        a = (t1 * pow(t0, -1, m)) % m
        a_votes[a] = a_votes.get(a, 0) + 1
    if not a_votes:
        return {"m": m, "recoverable": False, "reason": "无可用互素差分对"}
    a = max(a_votes, key=a_votes.get)
    c = int((x[1] - a * x[0]) % m)
    pred = (a * x[:-1] + c) % m
    mism = int(np.sum(pred != x[1:]))
    return {
        "m": m,
        "recoverable": True,
        "a": int(a),
        "c": int(c),
        "votes": int(a_votes[a]),
        "n_distinct_a_votes": len(a_votes),
        "n_transitions": int(len(x) - 1),
        "mismatches": mism,
        "verified": mism == 0,
    }


def collision_test(values: np.ndarray, reps: int = 1000, seed: int = C.SEED) -> dict:
    """考察 5 位数重复碰撞数是否偏离 iid 均匀（周期 < 周期空间的信号）。"""
    n = len(values)
    _, counts = np.unique(values, return_counts=True)
    observed = int(np.sum(counts * (counts - 1) // 2))
    rng = np.random.default_rng(seed)
    null = np.empty(reps, dtype=np.int64)
    for r in range(reps):
        sim = rng.integers(0, MOD, size=n)
        _, cc = np.unique(sim, return_counts=True)
        null[r] = int(np.sum(cc * (cc - 1) // 2))
    mean = float(np.mean(null))
    sd = float(np.std(null))
    return {
        "observed_collisions": observed,
        "expected_collisions": mean,
        "sd": sd,
        "z": (observed - mean) / max(sd, 1e-12),
        "p_upper": C.mc_pvalue(null, observed),
        "p_lower": C.mc_pvalue(-null, -observed),
        "n": n,
        "reps": reps,
    }


# ------------------------------------------------------------------ 阳性对照


def positive_controls(n: int = 4000, seed: int = 7) -> dict:
    rng = np.random.default_rng(seed)
    out: dict[str, dict] = {}

    # LCG 对照
    x = np.empty(n, dtype=np.int64)
    x[0] = 12345
    a_true, c_true = 1664525, 1013904223
    for i in range(1, n):
        x[i] = (a_true * x[i - 1] + c_true) % MOD
    out["lcg"] = {
        "gcd": lcg_gcd_candidate(x),
        "recover": lcg_recover_and_verify(x, MOD),
        "expected_verified": True,
    }

    # GF(2) 数字仿射对照：d_{n+1} = d_n + [1,0,1,1,0] (mod 2)
    d2 = rng.integers(0, 2, size=(n, 5))
    for i in range(1, n):
        d2[i] = (d2[i - 1] + np.array([1, 0, 1, 1, 0])) % 2
    out["affine_digit_gf2"] = test_affine_family(d2, 2, 1, "digit")

    # GF(5) 数字仿射对照：d_{n+1} = d_n + [1,2,3,4,0] (mod 5)
    d5 = rng.integers(0, 5, size=(n, 5))
    for i in range(1, n):
        d5[i] = (d5[i - 1] + np.array([1, 2, 3, 4, 0])) % 5
    out["affine_digit_gf5"] = test_affine_family(d5, 5, 1, "digit")

    # GF(2) 位级对照：状态 s_{n+1} = roll(s_n, 1) xor const
    bits = rng.integers(0, 2, size=(n, 20)).astype(np.int64)
    for i in range(1, n):
        bits[i] = np.roll(bits[i - 1], 1) ^ np.array([1] + [0] * 19)
    packed = np.zeros((n, 5), dtype=np.int64)
    for j in range(5):
        for b in range(4):
            packed[:, j] |= bits[:, j * 4 + b] << (3 - b)
    out["affine_bit_gf2"] = test_affine_family(packed, 2, 1, "bit")
    out["_seeds"] = {"n": n, "seed": seed, "lcg_a": a_true, "lcg_c": c_true}
    return out


def main() -> int:
    data = C.load_draws()
    print(f"[W2] n={len(data)} 期")

    lcg_gcd = lcg_gcd_candidate(data.values)
    lcg_verify = lcg_recover_and_verify(data.values, MOD)
    aff10 = [test_affine_family(data.digits, p, order, "digit") for p in (2, 5) for order in (1, 2)]
    aff2 = [test_affine_family(data.digits, 2, order, "bit") for order in (1, 2)]
    coll = collision_test(data.values)
    controls = positive_controls()

    payload = {
        "workstream": "W2_microstate",
        "env": C.dump_env(),
        "n": len(data),
        "hypotheses": {
            "H-LCG": {"gcd_candidate": lcg_gcd, "verify_m1e5": lcg_verify},
            "H-AFF10": aff10,
            "H-AFF2": aff2,
            "H-COLL": coll,
        },
        "positive_controls": controls,
        "verdict": {
            "lcg_rejected": not lcg_verify.get("verified", False),
            "affine10_rejected": all(not r.get("verified", False) for r in aff10),
            "affine2_rejected": all(not r.get("verified", False) for r in aff2),
            "collision_anomaly": bool(coll["p_upper"] < 0.01 or coll["p_lower"] < 0.01),
            "controls_all_verified": all(
                (
                    controls["lcg"]["recover"].get("verified", False)
                    if k == "lcg"
                    else controls[k].get("verified", False)
                )
                for k in ("lcg", "affine_digit_gf2", "affine_digit_gf5", "affine_bit_gf2")
            ),
        },
    }
    C.write_json("w2_microstate.json", payload)

    print("[W2] LCG gcd candidate:", lcg_gcd["candidate_modulus"], "verify:", lcg_verify.get("verified"))
    print("[W2] AFF10:", [(r["field"], r["order"], r["solvable"], r.get("verified")) for r in aff10])
    print("[W2] AFF2:", [(r["order"], r["solvable"], r.get("verified")) for r in aff2])
    print("[W2] collisions:", coll["observed_collisions"], "vs", round(coll["expected_collisions"], 1), "z=", round(coll["z"], 3))
    print("[W2] controls:", payload["verdict"]["controls_all_verified"])
    print(f"[W2] 写出 {C.results_dir() / 'w2_microstate.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
