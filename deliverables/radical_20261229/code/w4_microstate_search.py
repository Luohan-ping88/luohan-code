"""W4 · 确定性微观状态穷举否证（高风险尝试）+ 有限记忆确定性判据。

命题 21（确定性记忆 m 的可数性上界）：
  设序列 x_1..x_n 由某确定性生成器生成，其状态为最近 m 个符号（字母表 10），
  转移为任意函数 f: 10^m → 10。则可能的长度 n 序列数 ≤ 10^{10^m} · (n+1)
  （每个转移表至多生成一条轨道，且轨道由初态与表唯一确定，至多 10^m 段前缀）。
  故在 iid 均匀零假设下
      P(∃ 记忆 m 确定性生成器与数据相容) ≤ 10^{10^m}(n+1) / 10^n。
  m=1 时上界 ~ 10^{10}·n/10^n，对 n≥40 已 < 10^{-20}。
  推论：只要观测到「同一状态出现两次而后继不同」，即可精确否证整个类（无需统计）。

实证：
  (1) 记忆 m=1,2,3 的冲突计数（单位置与 5 位联合）；
  (2) 一阶多项式微观状态 x_{t+1}=a x_t^2+b x_t+c (mod 10) 的 1000 条穷举；
  (3) 阳性对照：真二次映射可被唯一识别；真记忆 2 转移表零冲突；
  (4) 「否证长度」T_refute：类被完全排除所需的最短期数。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C


def determinism_conflicts(seq: np.ndarray, memory: int) -> dict:
    """统计「同状态不同后继」的冲突数；>0 即否证记忆 memory 的确定性生成器。"""
    seq = np.asarray(seq, dtype=np.int64)
    table: dict[tuple, set] = {}
    for t in range(memory, len(seq)):
        st = tuple(int(v) for v in seq[t - memory:t])
        table.setdefault(st, set()).add(int(seq[t]))
    conflicts = sum(len(s) - 1 for s in table.values())
    states = len(table)
    obs = len(seq) - memory
    return {
        "memory": memory,
        "observed_transitions": obs,
        "distinct_states": states,
        "state_coverage": states / (10 ** memory),
        "conflicting_successors": conflicts,
        "deterministic_consistent": bool(conflicts == 0),
        "expected_conflicts_under_iid": obs - _expected_effective_states(obs, 10 ** memory),
    }


def _expected_effective_states(n: int, s: int) -> float:
    """iid 均匀下，n 次抽样覆盖 s 个状态后「不同后继」的期望总数（近似）。"""
    # 每个状态被访问 k 次的概率 ~ Poisson(λ)，λ=n/s；不同后继数期望 ~ 10·(1-e^{-λ/10})
    lam = n / s
    per_state = s * 10.0 * (1.0 - math.exp(-lam / 10.0))
    return per_state


def poly_map_scan(seq: np.ndarray, degree: int = 2) -> dict:
    """穷举 x_{t+1}=a x_t^2+b x_t+c (mod 10)（degree=2）或线性（degree=1）。"""
    seq = np.asarray(seq, dtype=np.int64)
    x, y = seq[:-1], seq[1:]
    if degree == 2:
        coeffs = np.array([(a, b, c) for a in range(10) for b in range(10) for c in range(10)])
        pred = (
            coeffs[:, 0][:, None] * (x[None, :] ** 2)
            + coeffs[:, 1][:, None] * x[None, :]
            + coeffs[:, 2][:, None]
        ) % 10
        names = ["a", "b", "c"]
    else:
        coeffs = np.array([(0, b, c) for b in range(10) for c in range(10)])
        pred = (coeffs[:, 1][:, None] * x[None, :] + coeffs[:, 2][:, None]) % 10
        names = ["a=0", "b", "c"]
    bad = np.sum(pred != y[None, :], axis=1)
    consistent = np.nonzero(bad == 0)[0]
    # 逐期否证长度：第一次所有候选都被排除的期号（类级 T_refute）
    alive = np.ones(len(coeffs), dtype=bool)
    t_refute = None
    for t in range(len(y)):
        alive &= pred[:, t] == y[t]
        if not alive.any():
            t_refute = t + 1
            break
    return {
        "degree": degree,
        "candidates": int(len(coeffs)),
        "consistent_candidates": int(len(consistent)),
        "best_mismatch": int(bad.min()),
        "consistent_coeffs": [dict(zip(names, map(int, coeffs[i]))) for i in consistent[:10]],
        "t_refute_transitions": t_refute,
    }


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    payload: dict = {
        "workflow": "W4 deterministic microstate exhaustive refutation",
        "env": C.dump_env(),
        "n_draws": len(d),
        "period_range": [d.period[0], d.period[-1]],
        "countability_bound": {},
        "determinism": {},
        "polynomial_scan": {},
        "controls": {},
    }

    n = len(d)
    payload["countability_bound"] = {
        str(m): {
            "log10_upper_bound_consistency_prob": float(10 ** m * math.log10(10) + math.log10(n + 1) - n * math.log10(10))
            if 10 ** m < 1e9 else None,
            "n": n,
        }
        for m in (1, 2)
    }
    # m=3 状态空间 1000，直接给出指数规模
    payload["countability_bound"]["3"] = {
        "states": 1000,
        "log10_sequence_count_bound": float(1000 * math.log10(10) + math.log10(n + 1)),
        "log10_total_sequences": float(n * math.log10(10)),
        "log10_upper_bound_consistency_prob": float(1000 + math.log10(n + 1) - n),
    }

    for j, pos in enumerate(C.POSITIONS):
        seq = d.digits[:, j].astype(np.int64)
        payload["determinism"][pos] = {f"m{m}": determinism_conflicts(seq, m) for m in (1, 2, 3)}
        payload["polynomial_scan"][pos] = {
            "linear": poly_map_scan(seq, 1),
            "quadratic": poly_map_scan(seq, 2),
        }

    # 5 位联合：状态=上一期整期开奖（10^5 个状态），后继=本期
    joint = d.digits.astype(np.int64)
    table: dict[tuple, set] = {}
    for t in range(1, len(joint)):
        table.setdefault(tuple(int(v) for v in joint[t - 1]), set()).add(tuple(int(v) for v in joint[t]))
    payload["determinism"]["joint_5"] = {
        "memory": 1,
        "state_space": 100000,
        "distinct_states": len(table),
        "conflicting_successors": sum(len(s) - 1 for s in table.values()),
        "deterministic_consistent": bool(all(len(s) == 1 for s in table.values())),
    }

    # 对照
    rng = np.random.default_rng(C.SEED + 21)
    x = C.synthetic_quadratic(3000, 3, 7, 4, rng)
    ctrl = {"quadratic_true_map": poly_map_scan(x, 2)}
    # 记忆 2 确定性：随机转移表
    f = {tuple(int(v) for v in rng.integers(0, 10, size=2)): int(rng.integers(0, 10)) for _ in range(100)}
    y = np.empty(3000, dtype=np.int64)
    y[:2] = rng.integers(0, 10, size=2)
    for t in range(2, 3000):
        y[t] = f[(int(y[t - 2]), int(y[t - 1]))]
    ctrl["memory2_true_table"] = determinism_conflicts(y, 2)
    ctrl["iid_uniform_m1"] = determinism_conflicts(rng.integers(0, 10, size=n), 1)
    payload["controls"] = ctrl

    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("w4_microstate_search.json", payload)
    print("W4 done", payload["elapsed_sec"])


if __name__ == "__main__":
    main()
