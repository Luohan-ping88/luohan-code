"""命题数值核对（`docs/PROPOSITION_eve_20261229.md` 的每个字面量断言）。

产物：results/theory_checks_eve.json
"""

from __future__ import annotations

import itertools
import json
import math

import numpy as np

import eve_common as C
import w2_context_mixing as W2

SEED = C.SEED


# ---------------------------------------------------------------- 命题 22 核对


def check_differential_transform(k: int = 6) -> dict:
    """差分变换是双射，且 parity-lex 序 = u 的字典序。"""
    words = np.array(list(itertools.product([0, 1], repeat=k)), dtype=np.int64)
    codes = C.parity_lex_codes(words)

    def ref(a, b):
        for j in range(k):
            if a[j] != b[j]:
                par = int(np.sum(a[:j])) % 2
                if par == 0:
                    return -1 if a[j] < b[j] else 1
                return -1 if a[j] > b[j] else 1
        return 0

    bad = 0
    for i in range(len(words)):
        for j in range(len(words)):
            if ref(words[i], words[j]) != int(np.sign(codes[i] - codes[j])):
                bad += 1
    return {"k": k, "n_words": len(words), "mismatches": bad,
            "bijective": bool(len(set(codes.tolist())) == len(words)),
            "injective_via_codes": len(set(codes.tolist())) == len(words)}


def itinerary(y: float, step, c: float, n: int) -> np.ndarray | None:
    v = y
    out = np.empty(n, dtype=np.int64)
    for j in range(n):
        if abs(v - c) < 1e-12:
            return None
        out[j] = 1 if v > c else 0
        v = step(v)
    return out


def check_order_preservation(n_pairs: int = 20000, n: int = 20) -> dict:
    """直接核对命题 22.1：y<y' ⇒ θ_n(y) ≤_pl θ_n(y')（不经数字化）。"""
    rng = np.random.default_rng(SEED)
    maps = {
        "logistic_3.6": (lambda v: 3.6 * v * (1 - v), 0.5),
        "logistic_3.9": (lambda v: 3.9 * v * (1 - v), 0.5),
        "logistic_4.0": (lambda v: 4.0 * v * (1 - v), 0.5),
        "sine": (lambda v: math.sin(math.pi * v), 0.5),
        "tent_c0.55": (lambda v: v / 0.55 if v < 0.55 else (1 - v) / (1 - 0.55), 0.55),
        "tent_c0.37": (lambda v: v / 0.37 if v < 0.37 else (1 - v) / (1 - 0.37), 0.37),
    }
    out = {}
    for name, (step, c) in maps.items():
        violations = 0
        tested = 0
        for _ in range(n_pairs):
            y1, y2 = sorted(rng.uniform(0.0, 1.0, size=2))
            t1 = itinerary(y1, step, c, n)
            t2 = itinerary(y2, step, c, n)
            if t1 is None or t2 is None:
                continue
            codes = C.parity_lex_codes(np.stack([t1, t2]))
            tested += 1
            if codes[0] > codes[1]:
                violations += 1
        out[name] = {"tested_pairs": tested, "violations": violations}
    out["all_zero"] = all(v["violations"] == 0 for k, v in out.items() if isinstance(v, dict))
    out["n"] = n
    return out


def check_shift_maximality(n_words: int = 100, n: int = 400, k: int = 60) -> dict:
    """命题 22(iii) 数值面：拟合出的 K = 全体平移的 parity-lex 最大，恒为 shift-极大。"""
    rng = np.random.default_rng(SEED)
    bad = 0
    for _ in range(n_words):
        w = rng.integers(0, 2, size=n).astype(np.int64)
        win = np.lib.stride_tricks.sliding_window_view(w, k)  # (n-k+1, k)
        codes = C.parity_lex_codes(win)
        best = int(np.argmax(codes))
        k_pref = win[best]
        c_k = C.parity_lex_codes(np.stack([k_pref]))[0]
        if int(np.sum(codes > c_k)) > 0:
            bad += 1
    return {"words": n_words, "k": k, "violations": bad,
            "note": "拟合 K 后禁止词恒为 0 ⇒ 朴素 kneading 检验零功效（定理级）"}


# ---------------------------------------------------------------- 命题 23 核对


def check_vanishing_ideal() -> dict:
    x = np.arange(10, dtype=np.int64)
    vanish = []
    for a, b, c in itertools.product(range(10), repeat=3):
        if np.all((a * x * x + b * x + c) % 10 == 0):
            vanish.append([a, b, c])
    return {"vanishing_polynomials": vanish, "count": len(vanish),
            "expected": [[0, 0, 0], [5, 5, 0]]}


def check_half_relation() -> dict:
    import w3_identifiability as W3

    cases = []
    for a, b, c in ((3, 7, 4), (7, 3, 1), (0, 1, 1), (9, 5, 2), (5, 5, 0)):
        for x0 in (0, 1, 3):
            seq = W3.orbit_of(a, b, c, x0, 120)
            bf = W3.solve_bruteforce(seq)
            cases.append({"true": [a, b, c], "x0": x0,
                          "param_fiber": bf["param_fiber"],
                          "function_fiber": bf["function_fiber"],
                          "half_ok": bf["function_fiber"] * 2 == bf["param_fiber"]})
    return {"cases": cases, "all_half_ok": bool(all(c["half_ok"] for c in cases))}


# ---------------------------------------------------------------- 命题 24 核对


def check_log_e_calibration(n: int = 300, reps: int = 200) -> dict:
    """e 值有效性：H0（iid 均匀）下 P(max log E ≥ log 20) ≤ 0.05（Ville）。"""
    rng = np.random.default_rng(SEED)
    out = {}
    for depth, pi, fn in ((3, 1.0, "ppm"), (6, 0.5, "ppm"), (12, 0.1, "backoff")):
        hits = 0
        for _ in range(reps):
            s = C.iid_digits(n, rng)
            log_e = (W2.ppm_log_evalue(s, depth, pi) if fn == "ppm"
                     else W2.backoff_log_evalue(s, depth, 1.0, pi))
            hits += int(np.max(log_e) >= C.LOG20)
        out[f"{fn}_L{depth}_pi{pi}"] = {"violations": hits, "reps": reps,
                                        "rate": hits / reps}
    out["ville_ok"] = all(v["rate"] <= 0.05 for k, v in out.items() if isinstance(v, dict))
    return out


def main() -> None:
    payload = {
        "env": C.dump_env(),
        "P22_differential_transform": check_differential_transform(6),
        "P22_order_preservation": check_order_preservation(),
        "P22_shift_maximality": check_shift_maximality(),
        "P23_vanishing_ideal": check_vanishing_ideal(),
        "P23_half_relation": check_half_relation(),
        "P24_normalization": {
            "backoff": {f"L{d}_lam{l}_pi{p}": W2.backoff_normalization(
                np.random.default_rng(SEED).integers(0, 10, 2000), d, l, p)
                for d, l, p in ((3, 1.0, 1.0), (8, 0.5, 0.5), (12, 5.0, 0.1))},
            "ppm": {f"L{d}_pi{p}": W2.ppm_normalization(
                np.random.default_rng(SEED).integers(0, 10, 2000), d, p)
                for d, p in ((2, 1.0), (4, 0.5), (8, 0.1))},
        },
        "P24_log_e_calibration": check_log_e_calibration(),
    }
    path = C.write_json("theory_checks_eve.json", payload)
    print(f"[verify] wrote {path}")
    print(json.dumps({k: v for k, v in payload.items() if k != "env"},
                     ensure_ascii=False, indent=2)[:4000])


if __name__ == "__main__":
    main()
