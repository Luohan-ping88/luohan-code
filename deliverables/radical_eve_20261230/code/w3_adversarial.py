"""方向 C（验证逻辑创新 / 对抗式验证）：序判据的可靠性扫描与失效边界（B18）。

上一轮（12-29e）用「污染噪声」做了单点对抗，路线图 B18 要求更硬的对抗：
构造「能骗过判据」或「能让判据失真」的对手。本模块按事前登记（§C）做四件事：

  1. **可靠性扫描**：随机抽样 200 个 H_M^align 成员（连续分段线性映射，
     分支边界落在原子边界上，端点值随机 ⇒ 方向与形状随机），验证 INV = 0。
     这是否证逻辑的**假否证**检查：只要有 1 个成员给出 INV > 0，则
     「真实 INV > 0 ⇒ 否证 H_M^align」不成立。
  2. **非成员对抗**：(a) 周期 2 时变映射；(b) 10 支原子级映射（H_10，判据理论上无功效）；
     (c) 保序随机过程（模 1 单调随机游走）。
  3. **近似确定性失效边界**：在数字化**之前**叠加 ε·U(0,1) 观测噪声，给出 A(ε) 曲线与 ε_c。
  4. 判据单向性：汇总「A=1 但不在 H_M^align」的实例，明确 A 不能反推确定性。

产物：results/w3_adversarial.json
"""

from __future__ import annotations

import json
import time

import numpy as np

import eve_common as C
import w2_multibranch as W2

NOISE_GRID = (0.0, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2)
SOUNDNESS_N = 2000
SOUNDNESS_REPS = 200


def random_pwl_map(M: int, rng: np.random.Generator):
    """随机连续分段线性映射：knots 等分 [0,1] 的 M 段，端点值 v_0..v_M 随机。"""
    knots = np.linspace(0.0, 1.0, M + 1)
    v = rng.permutation(np.linspace(0.05, 0.95, M + 1)) if rng.random() < 0.5 else rng.random(M + 1)
    return knots, v


def iterate_map(n: int, knots: np.ndarray, v: np.ndarray, x0: float) -> np.ndarray:
    M = len(knots) - 1
    out = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        out[t] = y
        i = min(int(np.searchsorted(knots, y, side="right")) - 1, M - 1)
        i = max(i, 0)
        a, b = knots[i], knots[i + 1]
        frac = (y - a) / (b - a) if b > a else 0.0
        frac = min(max(frac, 0.0), 1.0)
        y = float(v[i] + frac * (v[i + 1] - v[i]))
        y = min(max(y, 0.0), 1.0)
    return out


def random_aligned_system(n: int, M: int, rng) -> tuple[np.ndarray, dict]:
    """随机 H_M^align 成员（块边界落在原子边界上 ⇒ 数字化后属于对齐子类）。"""
    M_eff = M
    if M_eff == 10:
        knots = np.linspace(0.0, 1.0, 11)
    else:
        cuts = sorted(rng.choice(np.arange(1, 10), size=M_eff - 1, replace=False))
        knots = np.asarray([0.0] + [c / 10.0 for c in cuts] + [1.0])
    _, v = random_pwl_map(M_eff, rng)
    orbit = iterate_map(n, knots, v, float(rng.random()))
    digits = C.monotone_partition(orbit)
    return digits, {"knots": [float(x) for x in knots], "values": [float(x) for x in v]}


def period2_switch(n: int, M: int, rng) -> np.ndarray:
    """(a) 时变：每期交替两个随机 H_M 映射（违反时不变 ⇒ 非确定性）。"""
    k1, v1 = np.linspace(0, 1, M + 1), random_pwl_map(M, rng)[1]
    _, v2 = random_pwl_map(M, rng)
    y = float(rng.random())
    out = np.empty(n, dtype=np.float64)
    M_ = M
    for t in range(n):
        out[t] = y
        knots, v = (k1, v1) if t % 2 == 0 else (k1, v2)
        i = min(int(np.searchsorted(knots, y, side="right")) - 1, M_ - 1)
        i = max(i, 0)
        a, b = knots[i], knots[i + 1]
        frac = (y - a) / (b - a) if b > a else 0.0
        y = float(v[i] + min(max(frac, 0.0), 1.0) * (v[i + 1] - v[i]))
        y = min(max(y, 0.0), 1.0)
    return C.monotone_partition(out)


def order_preserving_walk(n: int, step: float, rng) -> np.ndarray:
    """(c) 保序随机过程：x_{t+1} = (x_t + s_t) mod 1，s_t ~ U(0, step)。非确定性。"""
    inc = rng.uniform(0.0, step, size=n)
    x = np.empty(n, dtype=np.float64)
    y = float(rng.random())
    for t in range(n):
        x[t] = y
        y = (y + inc[t]) % 1.0
    return C.monotone_partition(x)


def noisy_orbit(n: int, eps: float, rng, r: float = 3.9, x0: float = 0.2718) -> np.ndarray:
    """(d) 真实 H_2 轨道 + 数字化前观测噪声。"""
    base = C.logistic_orbit(n, r, x0)
    noisy = np.clip(base + eps * rng.random(n), 0.0, 0.999999)
    return C.monotone_partition(noisy)


def A_at(seq: np.ndarray, M: int) -> dict | None:
    """在给定 M 上取 min-over-configs 的 A；若全部配置的可比较对 <100（退化系统）返回 None。"""
    r = W2.best_config(seq, M)
    if r["best"] is None:
        return None
    return {"inversions": r["best"]["inversions"], "A": r["best"]["determinism_A"],
            "comparables": r["best"]["comparable"], "cuts": r["best"]["cuts"],
            "signs": r["best"]["signs"], "k": r["best"]["k"]}


def main() -> None:
    t0 = time.time()
    rng = np.random.default_rng(C.SEED)
    payload: dict = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20261230.md §C"}

    # ---------------- 1. 可靠性扫描（假否证检查）
    sound = []
    degenerate = 0
    for i in range(SOUNDNESS_REPS):
        M = (2, 3, 4)[i % 3]
        seq, meta = random_aligned_system(SOUNDNESS_N, M, rng)
        st = A_at(seq, M)
        if st is None:
            degenerate += 1
            continue
        sound.append({"i": i, "M": M, "inversions": st["inversions"], "A": st["A"],
                      "distinct_digits": int(len(np.unique(seq))),
                      "knots": meta["knots"]})
    bad = [s for s in sound if s["inversions"] > 0]
    payload["soundness"] = {
        "reps": SOUNDNESS_REPS, "n": SOUNDNESS_N, "degenerate_excluded": degenerate,
        "zero_inversion_rate": float(1.0 - len(bad) / len(sound)),
        "violations": bad[:10],
        "by_M": {str(M): {
            "reps": sum(1 for s in sound if s["M"] == M),
            "violations": sum(1 for s in sound if s["M"] == M and s["inversions"] > 0),
        } for M in (2, 3, 4)},
    }
    print(f"[w3] soundness {payload['soundness']['zero_inversion_rate']:.3f} ({time.time()-t0:.0f}s)")

    # ---------------- 2. 非成员对抗
    N_ADV = 4000

    def _A(seq, M):
        st = A_at(seq, M)
        return None if st is None else st["A"]

    adv = {}
    p2 = [a for a in (_A(period2_switch(N_ADV, 2, rng), 2) for _ in range(5)) if a is not None]
    adv["period2_switch_M2"] = {"A_mean": float(np.mean(p2)) if p2 else None,
                                "A_list": p2,
                                "note": "时变映射：每期交替两个 H_2 成员 ⇒ 非确定性"}
    atom_seq = {(M, j): random_aligned_system(N_ADV, 10, rng)[0] for M in (2, 3, 4) for j in range(3)}
    adv["atom_level_M10"] = {
        "A_by_M": {str(M): float(np.mean([v for v in (_A(atom_seq[(M, j)], M) for j in range(3))
                                            if v is not None]))
                   for M in (2, 3, 4)},
        "note": "H_10 成员在 M≤4 判据下的 A：接近 0 即判据对原子级确定性无功效（命题 25.3）",
    }
    walk = []
    for step in (0.02, 0.05, 0.1):
        vals = [v for v in (_A(order_preserving_walk(N_ADV, step, rng), 2) for _ in range(3))
                if v is not None]
        walk.append({"step": step,
                     "A_mean": float(np.mean(vals)) if vals else None,
                     "A_list": vals})
    adv["order_preserving_walk_M2"] = walk
    payload["adversaries"] = adv
    print(f"[w3] adversaries done ({time.time()-t0:.0f}s)")

    # ---------------- 3. 近似确定性失效边界
    curve = {}
    for eps in NOISE_GRID:
        vals = [v for v in (_A(noisy_orbit(4000, eps, rng), 2) for _ in range(6)) if v is not None]
        curve[f"{eps:.3f}"] = {"A_mean": float(np.mean(vals)) if vals else None,
                               "A_sd": float(np.std(vals, ddof=1)) if len(vals) > 1 else None}
    payload["noise_curve"] = {"grid": list(NOISE_GRID), "reps": 6, "curve": curve,
                              "note": "噪声加在数字化之前（状态空间），比数字化后替换更温和"}
    eps_c = None
    for eps in NOISE_GRID:
        v = curve[f"{eps:.3f}"]["A_mean"]
        if v is not None and v < 0.5:
            eps_c = eps
            break
    payload["eps_c"] = {"eps_c": eps_c, "rule": "最小 ε 使 A(ε) < 0.5"}

    # ---------------- 4. 判定
    atom_vals = [v for v in adv["atom_level_M10"]["A_by_M"].values() if v is not None]
    checks = {
        "C-c1_soundness_rate_1.0": bool(payload["soundness"]["zero_inversion_rate"] == 1.0),
        "C-c2_exists_one_directional_evidence": bool(
            (p2 and max(p2) > 0.5) or payload["soundness"]["violations"] != []),
        "C-c3_noise_eps_c_le_0.05": bool(eps_c is not None and eps_c <= 0.05),
        "C-c4_atom_level_no_power": bool(atom_vals and all(v <= 0.05 for v in atom_vals)),
    }
    payload["verdicts"] = checks
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("w3_adversarial.json", payload)
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    print(f"[w3] elapsed {payload['elapsed_sec']}s")


if __name__ == "__main__":
    main()
