"""方向 A（范式挑战）：单微状态确定性模型的**联合序判据** + 覆盖等价刻画。

本轮新增数学对象 / 命题（详见 docs/PROPOSITION_eve_20261231.md）：

  P28   块内单调覆盖定理：f 在每个「块」上严格单调（**不要求连续、块不必是极大分支**），
        可观测量 φ 在块内与状态同序 ⇒ 同块可比对的反演数 INV = 0。
        推论：覆盖 ⇔ 块划分细化 f 的单调段（解释 12-30 轮 U2「不对齐仍成立」）。
  P29   联合字母表扩张：单一标量微状态 + 单调字典序读出的系统，即使**某个位置**的
        读出在 x 上非单调（如个位数字），联合判据仍精确覆盖（INV=0），而逐位置判据失效。
  P30   H_10 真空不可能性：覆盖全部 H_10（逐原子单调、符号任意）的唯一块划分是离散划分，
        而离散划分没有可比对（P25.3 真空）⇒ H_10 盲区是**结构性**的，不是实现缺陷。

实验：
  E1 真实数据：联合可观测量（J=1/2/3 位置）在 M∈{2,3,4}、k∈{2,3} 下的最小反演率
  E2 正对照（单微状态玩具系统）：逐位置 vs 联合判据的检出能力对比
  E3 盲区复核：H_10 随机成员（逐原子随机方向）在 M≤4 精确枚举下的最小值
  E4 iid 零分布标定

运行：``/home/trae/venv-pl5-312/bin/python w1_joint_microstate.py``
"""

from __future__ import annotations

import itertools
import time
from pathlib import Path

import numpy as np

import eve_common as C

N_ADV = 4000
SAMPLE_BUDGET = 2000  # 配置数超过该值时改为抽样（并标注 sampled=True）
MAX_EXACT = 60000


def best_config(seq: np.ndarray, M: int, alphabet: int, rng, k: int) -> dict:
    """在全部（或格点/抽样的）块配置上求最小反演率。

    alphabet>10 时把切点限制到 ``step`` 的整数倍（格点精确枚举），保证可行性；
    报告 ``grid_step``，否证结论只覆盖落在该格点上的块边界。
    """
    step = 1 if alphabet <= 10 else max(1, alphabet // 50)
    n_grid = len(range(step, alphabet, step))
    n_exact_grid = len(list(itertools.combinations(range(n_grid), M - 1))) * (2**M)
    if n_exact_grid <= MAX_EXACT:
        it = C.block_configs_grid(M, alphabet, step)
        exact = True
    else:
        it = C.sample_block_configs(M, alphabet, rng, SAMPLE_BUDGET)
        exact = False
    grid_step = step if exact else None
    best = None
    n_cfg = 0
    inv_total_at_best = None
    for cuts, blocks, signs in it:
        n_cfg += 1
        st = C.inversions_within_blocks(seq, blocks, signs, k)
        if best is None or st["inv_rate"] < best["inv_rate"]:
            best = {
                "cuts": [int(c) for c in cuts],
                "signs": [int(s) for s in signs],
                "inv_rate": st["inv_rate"],
                "inversions": st["inversions"],
                "comparable": st["comparable"],
                "determinism_A": st["determinism_A"],
            }
    best["n_configs"] = n_cfg
    best["sampled"] = not exact
    best["grid_step"] = grid_step
    return best


def config_of(seq: np.ndarray, blocks: np.ndarray, signs: np.ndarray, k: int) -> dict:
    st = C.inversions_within_blocks(seq, blocks, signs, k)
    return {
        "inv_rate": st["inv_rate"],
        "inversions": st["inversions"],
        "comparable": st["comparable"],
        "determinism_A": st["determinism_A"],
    }


# ---------------------------------------------------------------------------
# E1：真实数据的联合判据
# ---------------------------------------------------------------------------


def real_data_joint(data: C.DrawData) -> dict:
    out = {}
    plans = [
        ("J1", (0,)),
        ("J1_ge", (4,)),
        ("J2_wq", (0, 1)),
        ("J2_bs", (2, 3)),
        ("J3_wqb", (0, 1, 2)),
        ("J5_all", (0, 1, 2, 3, 4)),
    ]
    rng = np.random.default_rng(C.SEED + 1)
    for name, cols in plans:
        alphabet = C.N_DIGITS ** len(cols)
        seq = C.joint_values(data.digits, cols)
        for M in (2, 3, 4):
            if C.config_count(M, alphabet) > 5_000_000:
                continue
            for k in (2, 3):
                t0 = time.time()
                b = best_config(seq, M, alphabet, rng, k)
                key = f"{name}_M{M}_k{k}"
                b["elapsed_sec"] = round(time.time() - t0, 2)
                b["alphabet"] = alphabet
                out[key] = b
                print(
                    f"[E1] {key}: min_inv={b['inversions']}/{b['comparable']} "
                    f"rate={b['inv_rate']:.5f} A={b['determinism_A']:.4f} "
                    f"cfg={b['cuts']}/{'sampled' if b['sampled'] else 'exact'} "
                    f"({b['elapsed_sec']}s)",
                    flush=True,
                )
    return out


# ---------------------------------------------------------------------------
# E2：单微状态玩具系统（正对照 / 能力扩张证明）
# ---------------------------------------------------------------------------


def logistic_orbit(n: int, r: float = 4.0, x0: float = 0.3141592653589793) -> np.ndarray:
    x = np.empty(n, dtype=np.float64)
    y = x0
    for t in range(n):
        x[t] = y
        y = r * y * (1.0 - y)
    return x


def microstate_digits(orbit: np.ndarray, n_pos: int = 5) -> np.ndarray:
    """单一标量微状态 + 单调字典序读出：x ↦ floor(10^J x) 的十进制各位。

    高位（wan）在 x 上单调；低位（ge）在 x 上**非单调**（锯齿）。
    """
    levels = np.floor(np.asarray(orbit) * (C.N_DIGITS**n_pos)).astype(np.int64)
    levels = np.clip(levels, 0, C.N_DIGITS**n_pos - 1)
    digits = np.empty((len(levels), n_pos), dtype=np.int64)
    for j in range(n_pos):
        digits[:, n_pos - 1 - j] = (levels // (C.N_DIGITS**j)) % C.N_DIGITS
    return digits


def toy_controls(n: int, rng) -> dict:
    orbit = logistic_orbit(n)
    digits = microstate_digits(orbit)
    per_pos = {}
    for j, name in enumerate(C.POSITIONS):
        for M in (2, 3):
            b = best_config(digits[:, j], M, C.N_DIGITS, rng, 2)
            per_pos[f"{name}_M{M}"] = {
                "inv_rate": b["inv_rate"],
                "determinism_A": b["determinism_A"],
                "inversions": b["inversions"],
                "comparable": b["comparable"],
                "cuts": b["cuts"],
            }
    joint = {}
    for name, cols in (("J2_wq", (0, 1)), ("J2_bs", (2, 3)), ("J2_sg", (3, 4)), ("J3_wqb", (0, 1, 2))):
        seq = C.joint_values(digits, cols)
        L = C.N_DIGITS ** len(cols)
        for M in (2, 3):
            for k in (2, 3):
                b = best_config(seq, M, L, rng, k)
                joint[f"{name}_M{M}_k{k}"] = {
                    "inv_rate": b["inv_rate"],
                    "determinism_A": b["determinism_A"],
                    "inversions": b["inversions"],
                    "comparable": b["comparable"],
                    "cuts": b["cuts"],
                    "sampled": b["sampled"],
                }
    return {
        "system": "x_{t+1}=4x_t(1−x_t), x0=0.3141592653589793, 读出=floor(10^5 x) 的十进制各位",
        "per_position": per_pos,
        "joint": joint,
        "note": "逐位置判据在 ge（个位，x 上非单调）应失效；联合判据应精确 INV=0",
    }


# ---------------------------------------------------------------------------
# E3：H_10 盲区复核（P30）
# ---------------------------------------------------------------------------


def random_atom_system(n: int, rng) -> np.ndarray:
    """H_10 随机成员：10 个等宽原子，每个原子内单调，方向随机。"""
    values = rng.random(11)  # 10 段的端点值（相邻共享 ⇒ 连续但方向随机）
    x = np.empty(n, dtype=np.float64)
    y = float(rng.random())
    for t in range(n):
        x[t] = y
        i = min(int(y * 10.0), 9)
        frac = y * 10.0 - i
        y = values[i] + frac * (values[i + 1] - values[i])
        y = min(max(y, 0.0), 1.0 - 1e-12)
    return C.monotone_partition(x)


def blind_spot_check(n: int, reps: int, rng) -> dict:
    res = {}
    for M in (2, 3, 4):
        vals = []
        for _ in range(reps):
            seq = random_atom_system(n, rng)
            b = best_config(seq, M, C.N_DIGITS, rng, 2)
            vals.append({"A": b["determinism_A"], "min_inv": b["inversions"], "cfg": b["cuts"]})
        res[f"M{M}"] = {
            "A_mean": float(np.mean([v["A"] for v in vals])),
            "A_max": float(np.max([v["A"] for v in vals])),
            "exact_inv0_count": int(sum(1 for v in vals if v["min_inv"] == 0)),
            "reps": reps,
            "detail": vals,
        }
    res["note"] = (
        "若 M<10 的配置下有 reps 条轨道出现 min_inv=0，则 H_10 的该成员落入覆盖类（P28）；"
        "exact_inv0_count<reps 说明覆盖不是全称——与 P30「盲区结构性」一致"
    )
    return res


# ---------------------------------------------------------------------------
# E4：iid 零分布
# ---------------------------------------------------------------------------


def iid_null(n: int, reps: int, rng, plans=(("J1", (0,), 2, 2), ("J2_wq", (0, 1), 2, 2), ("J2_wq", (0, 1), 3, 2))) -> dict:
    out = {}
    for name, cols, M, k in plans:
        L = C.N_DIGITS ** len(cols)
        vals = []
        for _ in range(reps):
            d = rng.integers(0, C.N_DIGITS, size=(n, 5))
            seq = C.joint_values(d, cols)
            b = best_config(seq, M, L, rng, k)
            vals.append(b["determinism_A"])
        a = np.asarray(vals)
        out[f"{name}_M{M}_k{k}"] = {
            "reps": reps,
            "A_mean": float(a.mean()),
            "A_sd": float(a.std(ddof=1)),
            "A_q025": float(np.quantile(a, 0.025)),
            "A_q975": float(np.quantile(a, 0.975)),
            "A_max": float(a.max()),
        }
    return out


def main() -> None:
    t0 = time.time()
    data = C.load_draws()
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20261231.md §A"}
    payload["real_data"] = real_data_joint(data)
    print(f"[w1] real data done ({time.time()-t0:.0f}s)", flush=True)

    rng = np.random.default_rng(C.SEED + 2)
    payload["toy_single_microstate"] = toy_controls(N_ADV, rng)
    print(f"[w1] toy controls done ({time.time()-t0:.0f}s)", flush=True)

    rng = np.random.default_rng(C.SEED + 3)
    payload["blind_spot_H10"] = blind_spot_check(N_ADV, 5, rng)
    print(f"[w1] blind spot done ({time.time()-t0:.0f}s)", flush=True)

    rng = np.random.default_rng(C.SEED + 4)
    payload["iid_null"] = iid_null(N_ADV, 6, rng)
    print(f"[w1] iid null done ({time.time()-t0:.0f}s)", flush=True)

    # ---------------- 事前判据（PREREGISTRATION §A）
    rd = payload["real_data"]
    toy = payload["toy_single_microstate"]
    bs = payload["blind_spot_H10"]

    joint_keys = [k for k in rd if k.startswith(("J2", "J3", "J5"))]
    min_inv_all_positive = all(rd[k]["inversions"] > 0 for k in joint_keys)
    max_abs_A = max(abs(rd[k]["determinism_A"]) for k in rd)

    toy_ge = [toy["per_position"][f"ge_M{M}"]["determinism_A"] for M in (2, 3)]
    toy_wan = [toy["per_position"][f"wan_M{M}"]["determinism_A"] for M in (2, 3)]
    toy_joint = {k: v["determinism_A"] for k, v in toy["joint"].items()}

    payload["verdicts"] = {
        "A-a1_real_data_joint_all_inv_positive": bool(min_inv_all_positive),
        "A-a2_real_data_abs_A_le_0.05": bool(max_abs_A <= 0.05),
        "A-a3_toy_ge_per_position_no_power(A<=0.3)": bool(max(toy_ge) <= 0.3),
        "A-a4_toy_wan_per_position_power(A>=0.99)": bool(min(toy_wan) >= 0.99),
        "A-a5_toy_joint_exact_inv0(A>=0.999)": bool(min(toy_joint.values()) >= 0.999),
        "A-a6_H10_not_fully_covered": bool(
            any(bs[f"M{M}"]["exact_inv0_count"] < bs[f"M{M}"]["reps"] for M in (2, 3, 4))
        ),
    }
    payload["summary"] = {
        "max_abs_A_real": max_abs_A,
        "toy_ge_A": toy_ge,
        "toy_wan_A": toy_wan,
        "toy_joint_A": toy_joint,
        "n_joint_configs_exact_inv_positive": sum(1 for k in joint_keys if rd[k]["inversions"] > 0),
        "n_joint_configs": len(joint_keys),
    }
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    path = C.write_json("w1_joint_microstate.json", payload)
    print(f"[w1] wrote {path} ({payload['elapsed_sec']}s)")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
