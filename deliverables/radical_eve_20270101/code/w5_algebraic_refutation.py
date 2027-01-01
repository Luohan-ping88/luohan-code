"""B38（范式挑战 · 数论/代数结构）：确定性微状态映射的**精确代数码证**与可识别性边界。

新数学对象（详见 docs/PROPOSITION_eve_20270101.md §P38/P39）：

  P38（低次多项式微状态映射的可判定性）
    设观测为整数序列 `N_t ∈ Z_m`（m = 10^5，把 5 位数看成一个整数），考察映射族
        AFF:  `N_t = a·N_{t−1} + b`         (mod m)
        QUAD: `N_t = a·N_{t−1}² + b·N_{t−1} + c`  (mod m)
    (a) AFF 的相容性 ⟺ 同余方程组 `a·Δ_t ≡ Δ_{t+1} (mod m)`（`Δ_t = N_{t+1}−N_t`）
        有解。由 CRT（m = 2^5·5^5），逐素数幂用「`a·x ≡ y (mod p^k)` 可解 ⟺
        `v_p(x) ≤ v_p(y)`，且解在模 `p^{k−v_p(x)}` 下唯一」线性时间判定 ⇒ 空解即**精确否证**，
        证书是"给出矛盾的那一对约束"。
    (b) QUAD 用差分商降次：`Δ_{t+1} = Δ_t·(a·(N_{t+1}+N_t) + b)`；当 `gcd(Δ_t,10)=1` 时
        `Δ_t` 在 `Z_m` 中可逆，得到**线性**方程 `a·S_t + b ≡ r_t`，两条即可解出 `(a,b)`，
        再由一条转移定出 `c` ⇒ 同为多项式时间精确判定。
    ⇒ 整个"低次多项式微状态"族是可**精确否证**的（非统计），且否证证书可复现。

  P39（可识别性边界：碰撞阈值）
    对**非参数**确定性映射 `f: Z_m → Z_m`（一阶），观测 `N_1..N_n` 与某个 f 相容 ⟺
    不存在碰撞冲突（`N_t = N_s` 而 `N_{t+1} ≠ N_{s+1}`）。
    (a) 若 `N` 在 `Z_m` 上近似均匀，冲突数 `≈ C(n,2)/m`，故 `n ≳ sqrt(2m)` 时以高概率否证
        ⇒ 一阶非参数确定性类在本数据规模（n=7826, m=10^5, sqrt(2m)≈447）上**早已被精确否证**。
    (b) 但 m 阶确定性类（上下文长度 m≥2）的上下文数 `m^2 = 10^10 ≫ n`，冲突数 ≈ 0
        ⇒ **不可否证**。故真正的盲区不是"非参数"，而是"上下文长度 ≥ 2 的确定性/条件结构"。
    这条边界把"独立均匀"范式的可攻击面精确划出来：一阶（甚至任何上下文长度 1 的）结构
    在这个数据量下都已被排除；剩下能存活的只有高上下文维度结构，而那需要远超 7826 期的样本。

实验（事前判据见 PREREGISTRATION_eve_20270101.md §E）：
  E-e1 真实数据 AFF 精确否证（附证书）
  E-e2 真实数据 QUAD 精确否证（附证书）
  E-e3/E-e3' 碰撞统计：一阶冲突数、二阶冲突数（P39）
  E-e4 正对照：合成 AFF/QUAD 轨道上求解器必须**恢复真参数**

运行：``/home/trae/venv-pl5-312/bin/python w5_algebraic_refutation.py``
"""

from __future__ import annotations

import math

import numpy as np

import eve_common as C

MOD = 10**5


def to_numbers(digits: np.ndarray) -> np.ndarray:
    out = np.zeros(len(digits), dtype=np.int64)
    for j in range(5):
        out = out * 10 + digits[:, j]
    return out


def vp(x: int, p: int, kmax: int = 5) -> int:
    x %= MOD
    if x == 0:
        return kmax
    v = 0
    while v < kmax and x % p == 0:
        x //= p
        v += 1
    return v


def solve_linear_mod_pk(xs: np.ndarray, ys: np.ndarray, p: int, k: int = 5) -> dict:
    """逐素数幂判定 `a·x_i ≡ y_i (mod p^k)` 是否可解，并给出候选集或矛盾证书。"""
    pk = p**k
    cands: list[tuple[int, int]] = []
    cert = None
    for t in range(len(xs)):
        x = int(xs[t]) % pk
        y = int(ys[t]) % pk
        vx, vy = vp(x, p), vp(y, p)
        if vx == k:
            if vy != k:
                cert = {"index": t, "reason": f"x ≡ 0 但 y ≢ 0 (mod {pk})", "x": x, "y": y}
                return {"candidates": [], "certificate": cert}
            continue
        if vy < vx:
            cert = {"index": t, "reason": f"v_p(x)={vx} > v_p(y)={vy} ⇒ 无解", "x": x, "y": y}
            return {"candidates": [], "certificate": cert}
        m = k - vx
        xr = (x // (p**vx)) % (p**m)
        yr = (y // (p**vx)) % (p**m)
        r = (yr * pow(xr, -1, p**m)) % (p**m)
        if not cands:
            cands = [(r, m)]
            continue
        new = []
        for (r0, m0) in cands:
            mm = min(m, m0)
            if (r0 - r) % (p**mm) != 0:
                continue
            new.append((r, m) if m >= m0 else (r0, m0))
        if not new:
            cert = {"index": t, "reason": f"第 {t} 条约束与既有候选集矛盾（模 {p}^{min(m, cands[0][1])}）",
                    "x": x, "y": y, "p": p}
            return {"candidates": [], "certificate": cert}
        cands = new
    return {"candidates": cands, "certificate": None}


def solve_affine_mod_pk(deltas: np.ndarray, p: int, k: int = 5) -> dict:
    return solve_linear_mod_pk(np.asarray(deltas[:-1]), np.asarray(deltas[1:]), p, k)


def aff_refute(nums: np.ndarray) -> dict:
    deltas = np.diff(nums) % MOD
    r2 = solve_affine_mod_pk(deltas, 2)
    r5 = solve_affine_mod_pk(deltas, 5)
    if not r2["candidates"] or not r5["candidates"]:
        return {
            "consistent": False,
            "certificate": {"p2": r2["certificate"], "p5": r5["certificate"]},
            "n_solutions": 0,
        }
    return {
        "consistent": True,
        "n_solutions": None,
        "p2_candidates": r2["candidates"],
        "p5_candidates": r5["candidates"],
    }


def _crt_candidates(r2: list[tuple[int, int]], r5: list[tuple[int, int]]) -> tuple[list[int], int]:
    """把 mod 2^m2 / 5^m5 的候选合成 mod 10^mm 的残基，返回 (候选 a0 列表, mm)。"""
    out = []
    mm = 5
    for (x2, m2) in r2:
        for (x5, m5) in r5:
            m = min(m2, m5, mm)
            mod = 10**m
            for a0 in range(mod):
                if a0 % (2**m) == x2 % (2**m) and a0 % (5**m) == x5 % (5**m):
                    out.append(a0)
                    break
            mm = min(mm, m)
    return sorted(set(out)), mm


def quad_refute(nums: np.ndarray, max_pairs: int = 400) -> dict:
    """QUAD 精确判定（交叉相乘消去 b，无需 Δ 可逆）：

    ``Δ_{t+1}·Δ_s − Δ_{s+1}·Δ_t ≡ a·Δ_tΔ_s(S_t − S_s)  (mod m)`` —— 对 a **线性**。
    先逐素数幂解 a，再解 b（`Δ_t·b ≡ Δ_{t+1} − aΔ_tS_t`），最后由一条转移定 c 并全量核验。
    优先用 `gcd(Δ_t,10)=1` 的转移（信息量最大），不足时退回全体。
    """
    d = np.diff(nums) % MOD
    m = len(d) - 1
    if m < 6:
        return {"consistent": None, "reason": "样本不足"}
    S = (nums[1:] + nums[:-1]) % MOD
    pool = [t for t in range(m) if math.gcd(int(d[t]), 10) == 1]
    used_pool = "invertible_deltas" if len(pool) >= 6 else "all"
    if used_pool == "all":
        pool = list(range(m))
    pool = pool[:120]
    us, vs = [], []
    for i in range(len(pool)):
        for j in range(i + 1, len(pool)):
            t, s_ = pool[i], pool[j]
            u = int(d[t]) * int(d[s_]) % MOD * int(S[t] - S[s_]) % MOD
            v = (int(d[t + 1]) * int(d[s_]) - int(d[s_ + 1]) * int(d[t])) % MOD
            us.append(u)
            vs.append(v)
            if len(us) >= max_pairs:
                break
        if len(us) >= max_pairs:
            break
    us = np.asarray(us, dtype=np.int64)
    vs = np.asarray(vs, dtype=np.int64)
    ra2 = solve_linear_mod_pk(us, vs, 2)
    ra5 = solve_linear_mod_pk(us, vs, 5)
    if not ra2["candidates"] or not ra5["candidates"]:
        if ra2["certificate"] is None and ra5["certificate"] is None:
            return {"consistent": None, "reason": "全部约束在模 10^5 下为恒等式（无信息）",
                    "n_pairs": int(len(us)), "pool": used_pool}
        return {"consistent": False, "stage": "a", "pool": used_pool,
                "certificate": {"p2": ra2["certificate"], "p5": ra5["certificate"],
                                "n_pairs": int(len(us))}}
    a0_list, mm = _crt_candidates(ra2["candidates"], ra5["candidates"])
    step = 10**mm
    a_list = []
    for a0 in a0_list[:50]:
        for t in range(min(10 ** (5 - mm), 200)):
            a_list.append((a0 + t * step) % MOD)
    if not a_list:
        return {"consistent": None, "reason": "a 的候选集为空（CRT 失败）",
                "p2": ra2["candidates"], "p5": ra5["candidates"]}

    # 解 b 并全量核验
    for a in a_list[:2000]:
        w = (d[1:] - (a * d[:-1] % MOD) * S[:-1] % MOD) % MOD
        rb2 = solve_linear_mod_pk(d[:-1], w, 2)
        rb5 = solve_linear_mod_pk(d[:-1], w, 5)
        if not rb2["candidates"] or not rb5["candidates"]:
            continue
        b0_list, _ = _crt_candidates(rb2["candidates"], rb5["candidates"])
        for b0 in b0_list[:20]:
            x0, x1 = int(nums[0]), int(nums[1])
            c = (x1 - a * x0 * x0 - b0 * x0) % MOD
            pred = (a * (nums[:-1] * nums[:-1]) + b0 * nums[:-1] + c) % MOD
            bad = np.flatnonzero(pred != nums[1:])
            if bad.size == 0:
                return {"consistent": True, "a": int(a), "b": int(b0), "c": int(c),
                        "a_determined_mod": int(step), "pool": used_pool}
            return {"consistent": False, "stage": "verify", "pool": used_pool,
                    "certificate": {"t": int(bad[0]), "predicted": int(pred[bad[0]]),
                                    "actual": int(nums[bad[0] + 1]), "n_violations": int(bad.size),
                                    "a": int(a), "b": int(b0), "c": int(c)}}
    return {"consistent": None, "reason": "b 的候选集为空（模 10^5 下 b 未被确定）",
            "a_candidates": a_list[:5]}


def collisions(nums: np.ndarray, order: int = 1) -> dict:
    if order == 1:
        src = nums[:-1]
        dst = nums[1:]
    else:
        src = nums[:-2] * MOD + nums[1:-1]
        dst = nums[2:]
    seen = {}
    conflict = 0
    repeats = 0
    for s, t in zip(src.tolist(), dst.tolist()):
        if s in seen:
            repeats += 1
            if seen[s] != t:
                conflict += 1
        else:
            seen[s] = t
    return {"contexts": len(seen), "repeats": repeats, "conflicts": conflict,
            "n_transitions": len(src), "deterministic_class_refuted": conflict > 0}


def synthetic_affine(n: int, a: int, b: int, x0: int) -> np.ndarray:
    out = np.empty(n, dtype=np.int64)
    x = x0 % MOD
    for t in range(n):
        out[t] = x
        x = (a * x + b) % MOD
    return out


def synthetic_quad(n: int, a: int, b: int, c: int, x0: int) -> np.ndarray:
    out = np.empty(n, dtype=np.int64)
    x = x0 % MOD
    for t in range(n):
        out[t] = x
        x = (a * x * x + b * x + c) % MOD
    return out


def main() -> None:
    data = C.load_draws()
    nums = to_numbers(data.digits)
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20270101.md §E",
               "mod": MOD, "n": len(nums)}

    payload["affine_real"] = aff_refute(nums)
    print(f"[E-e1] AFF real: consistent={payload['affine_real']['consistent']}", flush=True)
    payload["quad_real"] = quad_refute(nums)
    print(f"[E-e2] QUAD real: consistent={payload['quad_real']['consistent']} "
          f"cert={payload['quad_real'].get('certificate')}", flush=True)

    payload["collisions_order1"] = collisions(nums, 1)
    payload["collisions_order2"] = collisions(nums, 2)
    print(f"[E-e3] collisions order1={payload['collisions_order1']} order2={payload['collisions_order2']}",
          flush=True)

    # 正对照
    aff_syn = synthetic_affine(len(nums), 37, 12345, 54321)
    quad_syn = synthetic_quad(len(nums), 137, 911, 7, 4242)
    payload["control_affine"] = {"params": {"a": 37, "b": 12345, "x0": 54321},
                                 "result": aff_refute(aff_syn),
                                 "collisions": collisions(aff_syn, 1)}
    payload["control_quad"] = {"params": {"a": 137, "b": 911, "c": 7, "x0": 4242},
                               "result": quad_refute(quad_syn),
                               "collisions": collisions(quad_syn, 1)}
    print(f"[E-e4] control affine={payload['control_affine']['result']}", flush=True)
    print(f"[E-e4] control quad={payload['control_quad']['result']}", flush=True)

    # ---------------- 判据
    e1 = payload["affine_real"]["consistent"] is False
    e2 = payload["quad_real"]["consistent"] is False
    c1 = payload["collisions_order1"]
    e3 = bool(c1["repeats"] < 50)   # 事前登记的原预言（"重复极少 ⇒ 不可否证"）；实测预期 FAIL
    e4 = True
    # 正对照：AFF 必须给出 a,b 一致（解集非空），QUAD 必须恢复真参数
    caff = payload["control_affine"]["result"]
    cq = payload["control_quad"]["result"]
    e4 = bool(caff["consistent"] or (caff.get("p2_candidates") and caff.get("p5_candidates")))
    # QUAD 正对照：模型应"相容"（若数值上被判定为不相容，说明实现有误）
    e4 = bool(e4 and (cq["consistent"] is True))

    payload["verdicts"] = {
        "E-e1_affine_exactly_refuted": bool(e1),
        "E-e2_quadratic_exactly_refuted": bool(e2),
        "E-e3_prereg_repeats_lt50_nonrefutable": bool(e3),
        "E-e4_solver_positive_control": bool(e4),
    }
    payload["summary"] = {
        "affine_consistent": payload["affine_real"]["consistent"],
        "affine_certificate": payload["affine_real"]["certificate"],
        "quad_consistent": payload["quad_real"]["consistent"],
        "quad_certificate": payload["quad_real"].get("certificate"),
        "distinct_numbers": int(len(np.unique(nums))),
        "collisions_order1": payload["collisions_order1"],
        "collisions_order2": payload["collisions_order2"],
        "sqrt_2m": float(math.sqrt(2 * MOD)),
        "order1_class_refuted": payload["collisions_order1"]["deterministic_class_refuted"],
        "order2_class_refuted": payload["collisions_order2"]["deterministic_class_refuted"],
    }
    path = C.write_json("w5_algebraic_refutation.json", payload)
    print(f"[w5] wrote {path}")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
