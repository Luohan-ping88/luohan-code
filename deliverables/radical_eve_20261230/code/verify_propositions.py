"""命题复核脚本：把本轮四条命题变成可机检的断言。

覆盖：
  P25   —— 序保持定理的**直接**检查（不经数字化、不经统计量）：在同分支内取 y<y'，
           比较 12 步 itinerary 的扭序，任何一次违反即失败。
  P25.2 —— 扭序编码变换的双射性与保序性（M=2,3,4 × k=2..5 全枚举）。
  P25.3 —— M=10（块=单原子）时可比较对恒为 0。
  P26.5 —— 根分裂时 C_μ ≈ log 10，不分裂时 = 0（饱和性）。
  P27   —— 构造非确定性过程并使 INV=0（逆命题为假）。

产物：results/theory_checks_eve_20261230.json
"""

from __future__ import annotations

import itertools
import json
import math
import time

import numpy as np

import eve_common as C
import w2_multibranch as W2
import w3_adversarial as W3
import w4_causal_states as W4


# ------------------------------------------------------------------ P25 直接检查


def brute_twisted_cmp(s1, s2, signs) -> int:
    n = min(len(s1), len(s2))
    for i in range(n):
        if s1[i] != s2[i]:
            parity = int(np.prod([signs[x] for x in s1[:i]])) if i else 1
            a, b = s1[i], s2[i]
            return (-1 if a < b else 1) * (1 if parity > 0 else -1)
    return 0


def iterate_branches(n: int, knots: np.ndarray, v: np.ndarray, y0: float) -> list[int]:
    """返回 (y, f(y), f²(y), …) 每点所在的分支下标序列（长度 n）。"""
    M = len(knots) - 1
    out: list[int] = []
    y = float(y0)
    for _ in range(n):
        i = min(max(int(np.searchsorted(knots, y, side="right")) - 1, 0), M - 1)
        out.append(i)
        a, b = knots[i], knots[i + 1]
        frac = (y - a) / (b - a) if b > a else 0.0
        y = float(v[i] + min(max(frac, 0.0), 1.0) * (v[i + 1] - v[i]))
        y = min(max(y, 0.0), 1.0)
    return out


def check_p25(rng, trials: int = 400, steps: int = 12, M: int = 3) -> dict:
    knots = np.linspace(0.0, 1.0, M + 1)
    v = rng.permutation(np.linspace(0.02, 0.98, M + 1))
    signs = [1 if v[i + 1] > v[i] else -1 for i in range(M)]
    violations = 0
    checked = 0
    for _ in range(trials):
        j = int(rng.integers(0, M))
        lo, hi = knots[j], knots[j + 1]
        y1, y2 = sorted(rng.uniform(lo, hi, size=2))
        if y2 - y1 < 1e-9:
            continue
        s1 = iterate_branches(steps, knots, v, y1)
        s2 = iterate_branches(steps, knots, v, y2)
        if s1 == s2:
            continue
        checked += 1
        if brute_twisted_cmp(s1, s2, signs) > 0:  # 期望 s1 ⪯ s2
            violations += 1
    return {"M": M, "trials": trials, "checked": checked, "violations": violations,
            "signs": signs, "pass": violations == 0}


# ------------------------------------------------------------------ P25.2


def check_p252() -> dict:
    out = {}
    for M in (2, 3, 4):
        for k in (2, 3, 4, 5):
            words = list(itertools.product(range(M), repeat=k))
            signs = np.asarray([1 if i % 2 == 0 else -1 for i in range(M)], dtype=np.int64)
            codes = C.twisted_codes(np.asarray(words, dtype=np.int64), signs)
            bij = len(set(codes.tolist())) == len(words)
            bad = 0
            for i in range(len(words)):
                for j in range(i + 1, len(words)):
                    brute = brute_twisted_cmp(words[i], words[j], signs)
                    coded = -1 if codes[i] < codes[j] else (1 if codes[i] > codes[j] else 0)
                    if brute != coded:
                        bad += 1
            out[f"M{M}_k{k}"] = {"bijection": bool(bij), "order_mismatch": bad,
                                 "n_words": len(words)}
    return {"cases": out, "pass": all(v["bijection"] and v["order_mismatch"] == 0 for v in out.values())}


# ------------------------------------------------------------------ P25.3


def check_p253() -> dict:
    rng = np.random.default_rng(C.SEED)
    seq = C.iid_digits(2000, rng)
    r = W2.vacuity_check(seq)
    return {**r, "pass": r["comparable"] == 0}


# ------------------------------------------------------------------ P26.5


def check_p265() -> dict:
    rng = np.random.default_rng(C.SEED + 1)
    seq = W4.markov_lag1(4000, 0.3, rng)  # 根分裂被接受
    r_split = W4.pruned_context_states(seq, 2)
    seq_iid = C.iid_digits(4000, rng)  # 根不分裂
    r_plain = W4.pruned_context_states(seq_iid, 2)
    return {
        "split_case": {"C_mu": r_split["C_mu"], "n_states": r_split["n_states"],
                       "log10": math.log(10)},
        "no_split_case": {"C_mu": r_plain["C_mu"], "n_states": r_plain["n_states"]},
        "pass": bool(r_split["n_states"] == 10 and abs(r_split["C_mu"] - math.log(10)) < 0.02
                     and r_plain["n_states"] == 1 and r_plain["C_mu"] == 0.0),
    }


# ------------------------------------------------------------------ P27


def check_p27() -> dict:
    rng = np.random.default_rng(C.SEED + 2)
    res = []
    for _ in range(3):
        seq = W3.order_preserving_walk(4000, 0.02, rng)
        st = W3.A_at(seq, 2)
        res.append(None if st is None else st["inversions"])
    p2 = W3.period2_switch(4000, 2, rng)
    st2 = W3.A_at(p2, 2)
    return {
        "order_preserving_walk_inversions": res,
        "period2_switch_inversions": None if st2 is None else st2["inversions"],
        "pass": bool(any(v == 0 for v in res if v is not None)
                     or (st2 is not None and st2["inversions"] == 0)),
        "note": "存在非确定性过程使 INV=0 ⇒ A=1 不蕴含确定性",
    }


def main() -> None:
    t0 = time.time()
    payload = {"env": C.dump_env(), "checks": {}}
    payload["checks"]["P25_order_preservation"] = {
        str(M): check_p25(np.random.default_rng(C.SEED + 10 + M), M=M) for M in (2, 3, 4)
    }
    payload["checks"]["P25_pass"] = all(v["pass"] for v in
                                        payload["checks"]["P25_order_preservation"].values())
    payload["checks"]["P25.2_twist_coding"] = check_p252()
    payload["checks"]["P25.3_vacuity"] = check_p253()
    payload["checks"]["P26.5_saturation"] = check_p265()
    payload["checks"]["P27_converse_false"] = check_p27()
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("theory_checks_eve_20261230.json", payload)
    summary = {k: (v["pass"] if isinstance(v, dict) and "pass" in v else v)
               for k, v in payload["checks"].items()}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("elapsed", payload["elapsed_sec"])


if __name__ == "__main__":
    main()
