"""命题机检（2026-12-31 夜间轮）：P28 / P28.1 / P29 / P30 / P31 / P32。

机检的作用：证明**实现忠实于证明前提**（枚举是否覆盖了真配置、判据是否按定义计算、
χ² 分位数实现是否正确）。它不替代证明本身。

运行：``python verify_propositions.py``，产出 ``results/theory_checks_eve_20261231.json``。
"""

from __future__ import annotations

import math
import time

import numpy as np

import eve_common as C
import w2_epower as W2

SEED = C.SEED


def _A_of(seq: np.ndarray, blocks, signs, k=2) -> dict:
    return C.inversions_within_blocks(seq, blocks, signs, k)


def check_p28(reps: int = 60) -> dict:
    """P28：块内单调（可跳变、可细化）⇒ INV=0，M=2,3,4 各若干随机成员。"""
    rng = np.random.default_rng(SEED + 101)
    n = 1200
    violations = []
    tested = 0
    for M in (2, 3, 4):
        for _ in range(reps):
            # 随机块边界（在 10 个原子上）与方向
            cuts = sorted(rng.choice(np.arange(1, 10), size=M - 1, replace=False).tolist())
            blocks = np.zeros(10, dtype=np.int64)
            for c in cuts:
                blocks[c:] += 1
            signs = rng.choice(np.array([1, -1]), size=M)
            # 构造一个「在每块上单调（方向 = signs）」的任意映射：块内随机累积分布 + 块间跳变
            edges = [0.0] + [c / 10.0 for c in cuts] + [1.0]
            pieces = [(edges[i], edges[i + 1], int(signs[i])) for i in range(M)]
            orbit = C.monotone_piece_map(n, pieces, float(rng.random()))
            seq = C.monotone_partition(orbit)
            st = _A_of(seq, blocks, signs, 2)
            tested += 1
            if st["inversions"] != 0:
                violations.append({"M": M, "cuts": cuts, "signs": signs.tolist(),
                                   "inversions": st["inversions"], "comparable": st["comparable"]})
    return {"tested": tested, "violations": violations, "pass": len(violations) == 0,
            "statement": "块内严格单调 + 块内同序 ⇒ inv_rate=0（无需连续、块可细化）"}


def check_p281_converse() -> dict:
    """P28.1 (⇒)：块内含非单调区段时，构造出显式反演。"""
    rng = np.random.default_rng(SEED + 102)
    # 块 {0..4}（M=2 的左块）内构造非单调：原子 0↗, 原子 1↘，使两端值序反转
    x = np.linspace(0.0, 0.0999, 400)
    x2 = np.linspace(0.1001, 0.1999, 400)
    # f 在原子 0 递增：0.0→0.9；原子 1 递减：0.9→0.0（在块内形成峰）
    y = np.concatenate([0.9 * (x / 0.1), 0.9 - 0.9 * ((x2 - 0.1) / 0.1)])
    vals = np.concatenate([x, x2])
    # 构造成 (值, 后继值) 对；后继值都用坐标表示，判定「块符号」用 10 原子分割
    sy = C.monotone_partition(y)
    sx = C.monotone_partition(vals)
    blocks = np.array([0] * 5 + [1] * 5, dtype=np.int64)
    signs = np.array([1, -1], dtype=np.int64)
    # 直接统计：同块（都在 0..4）、值不同、后继原子序与值序相反的对数
    inv = 0
    comp = 0
    for i in range(len(vals)):
        for j in range(i + 1, len(vals)):
            if sx[i] == sx[j]:
                continue
            comp += 1
            # 值序：vals[i] < vals[j]；扭序在 k=2 下由后继原子决定
            if (sy[i] - sy[j]) * (1 if vals[i] < vals[j] else -1) < 0:
                inv += 1
    return {"comparable": comp, "inversions": inv, "pass": comp > 0 and inv > 0,
            "statement": "块内含非单调区段 ⇒ 存在显式反演（覆盖条件的必要性方向）"}


def check_p29_nonmonotone_marginal(n: int = 3000) -> dict:
    """P29：单微状态系统下，ge（个位）单位置判据失效、联合判据精确 INV=0。"""
    rng = np.random.default_rng(SEED + 103)
    orbit = np.empty(n)
    y = 0.3141592653589793
    for t in range(n):
        orbit[t] = y
        y = 4.0 * y * (1.0 - y)
    levels = np.clip(np.floor(orbit * 100000).astype(np.int64), 0, 99999)
    digits = np.empty((n, 5), dtype=np.int64)
    for j in range(5):
        digits[:, 4 - j] = (levels // (10**j)) % 10

    out = {}
    for j, name in enumerate(C.POSITIONS):
        best = None
        for cuts, blocks, signs in C.block_configs(2, 10):
            st = _A_of(digits[:, j], blocks, signs, 2)
            if best is None or st["inv_rate"] < best["inv_rate"]:
                best = dict(st, cuts=list(cuts), signs=[int(s) for s in signs])
        out[name] = {"A": best["determinism_A"], "inversions": best["inversions"],
                     "comparable": best["comparable"], "cuts": best["cuts"]}
    # 前缀式联合可观测量才与 x 同序（高位数在前）；后缀（shi,ge）= level mod 100 非单调，
    # 只作为「不可覆盖」的边界对照，不参与 P29 的通过条件。
    joint = {}
    for name, cols in (("J2_wq", (0, 1)), ("J3_wqb", (0, 1, 2)), ("J2_sg_control", (3, 4))):
        seq = C.joint_values(digits, cols)
        L = 10 ** len(cols)
        best = None
        for cuts, blocks, signs in C.block_configs(2, L):
            st = _A_of(seq, blocks, signs, 2)
            if best is None or st["inv_rate"] < best["inv_rate"]:
                best = dict(st, cuts=list(cuts), signs=[int(s) for s in signs])
        joint[name] = {"A": best["determinism_A"], "inversions": best["inversions"],
                       "comparable": best["comparable"], "cuts": best["cuts"]}
    ok_marginal_fails = out["ge"]["A"] <= 0.3 and out["qian"]["A"] <= 0.3
    prefix = [joint["J2_wq"]["A"], joint["J3_wqb"]["A"]]
    ok_joint_exact = min(prefix) >= 0.999
    ok_suffix_not_covered = joint["J2_sg_control"]["A"] < 0.999
    return {"per_position": out, "joint": joint,
            "pass": bool(ok_marginal_fails and ok_joint_exact and ok_suffix_not_covered),
            "statement": ("单微状态：锯齿位（ge/qian）单位置失效；**前缀式**联合可观测量 A=1（精确覆盖）；"
                          "后缀式联合量 (shi,ge) 与 x 不同序 ⇒ 不可覆盖（判据边界的显式对照）")}


def check_p30_vacuity(reps: int = 6) -> dict:
    """P30：M<10 的任一配置都能被某个 H_10 成员击破；M=10 配置真空。"""
    rng = np.random.default_rng(SEED + 104)
    n = 2000
    broken = 0
    total = 0
    detail = []
    for M in (2, 3, 4):
        for _ in range(reps):
            cuts = sorted(rng.choice(np.arange(1, 10), size=M - 1, replace=False).tolist())
            blocks = np.zeros(10, dtype=np.int64)
            for c in cuts:
                blocks[c:] += 1
            signs = rng.choice(np.array([1, -1]), size=M)
            # 构造击破者：在被同一块覆盖的两个原子间制造方向反转
            edges = [0.0] + [c / 10.0 for c in cuts] + [1.0]
            pieces = [(edges[i], edges[i + 1], int(signs[i])) for i in range(M)]
            # 在最大块内把映射切成两半、方向相反 ⇒ 该块内非单调
            big = int(np.argmax(np.diff(edges)))
            mid = 0.5 * (edges[big] + edges[big + 1])
            pieces = [(edges[i], edges[i + 1], int(signs[i])) for i in range(M) if i != big]
            pieces += [(edges[big], mid, +1), (mid, edges[big + 1], -1)]
            pieces.sort()
            orbit = C.monotone_piece_map(n, pieces, float(rng.random()))
            seq = C.monotone_partition(orbit)  # 逐原子单调（H_10 成员）
            st = _A_of(seq, blocks, signs, 2)
            total += 1
            if st["inversions"] > 0:
                broken += 1
            detail.append({"M": M, "cuts": cuts, "inversions": st["inversions"]})
    # M=10 配置真空
    blocks10 = np.arange(10, dtype=np.int64)
    seq = rng.integers(0, 10, size=n)
    vac = _A_of(seq, blocks10, np.ones(10, dtype=np.int64), 2)
    return {"decoys": total, "broken": broken, "broken_rate": broken / total if total else 0.0,
            "M10_comparable": vac["comparable"],
            "pass": bool(broken == total and vac["comparable"] == 0),
            "statement": "M<10 配置均可被 H_10 成员击破；M=10 配置可比对为空 ⇒ 盲区结构性"}


def check_p31_bound(reps: int = 20) -> dict:
    """P31：故障比例下界 inv_rate ≤ 2ε_w（k=2，M=2）。"""
    rng = np.random.default_rng(SEED + 105)
    n = 2000
    rows = []
    ok = True
    for eps in (0.0, 0.05, 0.1, 0.2, 0.35):
        for _ in range(reps):
            orbit = C.tent_orbit(n, 1.999, float(rng.random()))
            seq = C.monotone_partition(orbit).copy()
            bad = rng.random(n) < eps
            seq[bad] = rng.integers(0, 10, size=int(bad.sum()))
            badwin = np.convolve(bad.astype(np.int64), np.ones(2, dtype=np.int64), mode="valid") > 0
            eps_w = float(badwin.mean())
            best = None
            for cuts, blocks, signs in C.block_configs(2, 10):
                st = _A_of(seq, blocks, signs, 2)
                if best is None or st["inv_rate"] < best["inv_rate"]:
                    best = st
            rows.append({"eps": eps, "eps_w": eps_w, "inv_rate": best["inv_rate"],
                         "bound": 2 * eps_w, "ok": best["inv_rate"] <= 2 * eps_w + 1e-12})
            ok = ok and rows[-1]["ok"]
    viol = [r for r in rows if not r["ok"]]
    return {"rows": len(rows), "violations": viol, "pass": bool(ok),
            "statement": "inv_rate ≤ 2ε_w（P31 的可行域检查）"}


def check_p32_null_df() -> dict:
    """P32：χ² 实现与已知分位数一致；MI(δ) 闭式在 δ=0 时为 0。"""
    from scipy.stats import chi2 as _chi2

    q95_81 = W2.chi2_quantile(0.95, 81)
    q95_1 = W2.chi2_quantile(0.95, 1)
    q95_4 = W2.chi2_quantile(0.95, 4)
    # 与 scipy 参考值逐项对齐（初版手写尾概率算错 3 个数量级，已删除并记录）
    ok = (abs(q95_1 - _chi2.ppf(0.95, 1)) < 1e-9 and abs(q95_1 - 3.8415) < 5e-3
          and abs(q95_4 - 9.4877) < 2e-2 and abs(q95_81 - _chi2.ppf(0.95, 81)) < 1e-9)
    mi0 = W2.analytic_mi(0.0)
    mi_mono = all(W2.analytic_mi(d) > W2.analytic_mi(d - 0.05) for d in (0.1, 0.15, 0.2))
    return {"q95_df1": q95_1, "q95_df4": q95_4, "q95_df81": q95_81,
            "mi_delta0": mi0, "mi_monotone_in_delta": bool(mi_mono),
            "pass": bool(ok and abs(mi0) < 1e-12 and mi_mono),
            "statement": "χ² 分位数实现正确；MI(δ) 在 δ=0 处为 0 且关于 δ 单调"}


def main() -> None:
    t0 = time.time()
    out = {}
    for name, fn in (
        ("P28", check_p28),
        ("P28.1", check_p281_converse),
        ("P29", check_p29_nonmonotone_marginal),
        ("P30", check_p30_vacuity),
        ("P31", check_p31_bound),
        ("P32", check_p32_null_df),
    ):
        r = fn()
        out[name] = r
        print(f"[verify] {name}: {'PASS' if r['pass'] else 'FAIL'} ({time.time()-t0:.0f}s)", flush=True)
    out["env"] = C.dump_env()
    out["elapsed_sec"] = round(time.time() - t0, 1)
    out["all_pass"] = all(v["pass"] for k, v in out.items() if isinstance(v, dict) and "pass" in v)
    path = C.write_json("theory_checks_eve_20261231.json", out)
    print(f"[verify] wrote {path}; all_pass={out['all_pass']}")


if __name__ == "__main__":
    main()
