"""W1 · 位平面二进制 CTW（B2″）与深度退火 CTW（DA-CTW）。

命题 18（树先验惩罚的分解不变性 / 位分解不改善惩罚）：
  对完整 m 叉深度 D 上下文树，节点先验 w_s=1/2 时，「全访问」树的先验惩罚为
      Pen(m,D) = ((m^D - 1)/(m-1)) · ln 2   （nats）
  若把字母表按 b=⌈log2 m⌉ 位二进制分解、保持同样的符号记忆 D，则需深度 bD 的二叉
  树，全访问惩罚为 Pen(2,bD) = (2^{bD} - 1)·ln 2 ≥ Pen(m,D)，等号仅当 m=2。
  证明见 docs/PROPOSITION_20261229.md（命题 18）。故「位平面分解」在固定样本下不
  可能降低树先验惩罚；它只能改变上下文的分片方式。

本脚本实测四类模型（同一 H0 校准、同一替代）：
  kt_marginal / order_mix_0_3 / ctw_m10_dD / da_ctw_m10_dD / bitplane_ctw_dD
"""

from __future__ import annotations

import math
import time

import numpy as np
from scipy.special import gammaln

import common as C

THRESH = math.log(20.0)  # α=0.05，e ≥ 1/α


class CTW:
    """增量 m 叉 CTW；alpha_d 允许按树深退火（默认恒 0.5 即经典 CTW）。"""

    def __init__(self, depth: int, alphabet: int, alpha_of_depth=None):
        self.D = int(depth)
        self.m = int(alphabet)
        self.alpha = alpha_of_depth or (lambda d: 0.5)
        self.g = gammaln(np.arange(0, 20000) + 0.5)
        self.h = gammaln(self.m / 2.0) - gammaln(np.arange(0, 20000) + self.m / 2.0)
        self.nodes: dict[tuple, list] = {}
        self.log_e = 0.0

    def _node(self, ctx: tuple) -> list:
        nd = self.nodes.get(ctx)
        if nd is None:
            nd = [np.zeros(self.m, dtype=np.float64), 0, 0.0, 0.0, 0.0]
            self.nodes[ctx] = nd
        return nd

    def step(self, ctx_path: list[tuple], x: int) -> float:
        old_root = self._node(())[3]
        for ctx in ctx_path:
            nd = self._node(ctx)
            cnt = nd[0]
            nd[2] += math.log((cnt[x] + 0.5) / (nd[1] + self.m / 2.0))
            cnt[x] += 1.0
            nd[1] += 1
        for idx in range(len(ctx_path) - 1, -1, -1):
            ctx = ctx_path[idx]
            nd = self._node(ctx)
            old = nd[3]
            if len(ctx) >= self.D:
                new = nd[2]
            else:
                a = self.alpha(len(ctx))
                new = float(
                    np.logaddexp(
                        math.log(a) + nd[2], math.log(1.0 - a) + nd[4]
                    )
                )
            nd[3] = new
            if idx > 0:
                parent = self._node(ctx_path[idx - 1])
                parent[4] += new - old
        new_root = self._node(())[3]
        log_e = math.log(self.m) + (new_root - old_root)
        self.log_e += log_e
        return log_e

    def log_evalue_path(self, seq: np.ndarray) -> np.ndarray:
        seq = np.asarray(seq, dtype=np.int64)
        out = np.full(len(seq), -np.inf, dtype=np.float64)
        hist: list[int] = []
        D = self.D
        for t, x in enumerate(seq.tolist()):
            if t < D:
                hist.append(int(x))
                continue
            ctx_path = [tuple(hist[len(hist) - l:][::-1]) for l in range(D + 1)]
            self.step(ctx_path, int(x))
            hist.append(int(x))
            out[t] = self.log_e
        return out


class PlaneCTW:
    """单个 bit-plane 上的二进制 CTW + 已知零假设 Bernoulli(p0) 的似然比。"""

    def __init__(self, p0: float, depth: int = 3):
        self.p0 = float(p0)
        self.D = int(depth)
        self.nodes: dict[tuple, list] = {}
        self.log_e = 0.0
        self.hist: list[int] = []

    def _node(self, ctx: tuple) -> list:
        nd = self.nodes.get(ctx)
        if nd is None:
            nd = [0.0, 0.0, 0.0, 0.0, 0.0]  # n0, n1, logPe, logPw, child_logPw_sum
            self.nodes[ctx] = nd
        return nd

    def push(self, x: int) -> float:
        D = self.D
        if len(self.hist) < D:
            self.hist.append(int(x))
            return 0.0
        ctx_path = [tuple(self.hist[len(self.hist) - l:][::-1]) for l in range(D + 1)]
        old_root = self._node(())[3]
        for ctx in ctx_path:
            nd = self._node(ctx)
            n0, n1 = nd[0], nd[1]
            n = n0 + n1
            if x == 0:
                nd[2] += math.log((n0 + 0.5) / (n + 1.0))
                nd[0] += 1.0
            else:
                nd[2] += math.log((n1 + 0.5) / (n + 1.0))
                nd[1] += 1.0
        for idx in range(len(ctx_path) - 1, -1, -1):
            ctx = ctx_path[idx]
            nd = self._node(ctx)
            old = nd[3]
            new = nd[2] if len(ctx) >= D else float(
                np.logaddexp(math.log(0.5) + nd[2], math.log(0.5) + nd[4])
            )
            nd[3] = new
            if idx > 0:
                self._node(ctx_path[idx - 1])[4] += new - old
        new_root = self._node(())[3]
        p = self.p0 if x == 1 else 1.0 - self.p0
        log_e = (new_root - old_root) - math.log(p)
        self.log_e += log_e
        self.hist.append(int(x))
        return log_e


def bitplanes(digits: np.ndarray) -> np.ndarray:
    """(n,) 数字 → (n,4) 位平面（MSB→LSB，4 位二进制，10..15 不出现）。"""
    d = np.asarray(digits, dtype=np.int64)
    return np.stack([(d >> k) & 1 for k in (3, 2, 1, 0)], axis=1)


def plane_marginal_p0(alphabet: int = 10) -> list[float]:
    """均匀 0..9 下每个 bit-plane 的 P(bit=1)。"""
    return [sum(1 for v in range(alphabet) if (v >> k) & 1) / alphabet for k in (3, 2, 1, 0)]


def bitplane_log_evalue(digits: np.ndarray, depth: int = 3) -> np.ndarray:
    """4 个 bit-plane 独立 CTW 的 log 似然比之和（相对 iid Bernoulli(p0) 零假设）。

    该 e 值检验 H0' =「每个位平面是 iid Bernoulli(p0_j)」。H0' 弱于「数字 iid 均匀」，
    故拒绝 H0' ⇒ 拒绝「数字 iid 均匀」（保守方向正确）。
    """
    bp = bitplanes(digits)
    n = bp.shape[0]
    p0s = plane_marginal_p0()
    planes = [PlaneCTW(p0s[j], depth=depth) for j in range(4)]
    out = np.zeros(n, dtype=np.float64)
    for t in range(n):
        s = 0.0
        for j in range(4):
            s += planes[j].push(int(bp[t, j]))
        out[t] = s
    return out


def method_log_evalue(seq: np.ndarray, method: str) -> np.ndarray:
    seq = np.asarray(seq, dtype=np.int64)
    if method == "kt_marginal":
        return C.kt_log_evalue(seq)
    if method == "order_mix_0_3":
        return C.order_mixture_log_evalue(seq, (0, 1, 2, 3))
    if method == "order_mix_0_2":
        return C.order_mixture_log_evalue(seq, (0, 1, 2))
    if method.startswith("ctw_m10_d"):
        d = int(method.split("_d")[-1])
        return CTW(d, 10).log_evalue_path(seq)
    if method.startswith("da_ctw_m10_d"):
        d = int(method.split("_d")[-1])
        # 深度退火：越深越偏向叶模型（抑制深上下文的树先验惩罚）
        return CTW(d, 10, alpha_of_depth=lambda dep: 1.0 - 0.5 ** (dep + 1)).log_evalue_path(seq)
    if method.startswith("fa_ctw_m10_d"):
        d = int(method.split("_d")[-1])
        # 反向退火（对照：越深越偏向子树），用于说明方向性
        return CTW(d, 10, alpha_of_depth=lambda dep: 0.5 ** (dep + 1)).log_evalue_path(seq)
    if method.startswith("bitplane_d"):
        d = int(method.split("_d")[-1])
        return bitplane_log_evalue(seq, depth=d)
    if method == "sparse2_pi50":
        return C.sparse_prior_log_evalue(seq, order=2, pi=0.5)
    if method == "asm_pi50":
        return C.sparse_order_mixture_log_evalue(seq, (0, 1, 2, 3), pi=0.5)
    if method == "asm_pi70":
        return C.sparse_order_mixture_log_evalue(seq, (0, 1, 2, 3), pi=0.7)
    raise ValueError(method)


def normalize_check(method: str = "bitplane_d3", n: int = 400) -> float:
    """Σ_x q_t(x)=1 校验：e_t=m·q_t ⇒ Σ_x exp(增量) 应 = m（对数字分布）。"""
    rng = np.random.default_rng(C.SEED + 7)
    seq = rng.integers(0, 10, size=n).astype(np.int64)
    prefix = seq[:-1]
    base = float(method_log_evalue(prefix, method)[-1]) if len(prefix) else 0.0
    incs = []
    for cand in range(10):
        s2 = np.concatenate([prefix, [cand]])
        incs.append(float(method_log_evalue(s2, method)[-1]) - base)
    return abs(float(np.sum(np.exp(incs))) - 10.0)


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    n = len(d)
    payload: dict = {
        "workflow": "W1 bit-plane CTW (B2'') + depth-annealed CTW",
        "env": C.dump_env(),
        "n_draws": n,
        "period_range": [d.period[0], d.period[-1]],
        "threshold_log_e": THRESH,
        "self_checks": {},
        "theory": {},
        "real_data": {},
        "power": {},
    }

    # 1) 归一化自检（数字层）
    payload["self_checks"]["norm_err"] = {
        m: normalize_check(m) for m in ("order_mix_0_3", "bitplane_d3", "da_ctw_m10_d2")
    }

    # 2) 命题 18 数值核对：节点数与惩罚
    rows = []
    for m in (2, 10):
        for D in (1, 2, 3, 4):
            nodes = (m ** D - 1) // (m - 1) if m > 1 else D
            rows.append({"m": m, "D": D, "internal_nodes": nodes,
                         "penalty_nats": nodes * math.log(2)})
    payload["theory"]["tree_penalty_table"] = rows
    payload["theory"]["penalty_decomposition_ratio_d3"] = float(
        ((2 ** 12 - 1) * math.log(2)) / (((10 ** 3 - 1) / 9) * math.log(2))
    )

    # 3) 真实数据
    methods = [
        "kt_marginal",
        "order_mix_0_3",
        "ctw_m10_d2",
        "ctw_m10_d3",
        "da_ctw_m10_d3",
        "bitplane_d3",
        "sparse2_pi50",
        "asm_pi50",
    ]
    for pos_i, pos in enumerate(C.POSITIONS):
        seq = d.digits[:, pos_i].astype(np.int64)
        for m in methods:
            path = method_log_evalue(seq, m)
            payload["real_data"].setdefault(pos, {})[m] = {
                "max_log_e": float(np.max(path)),
                "final_log_e": float(path[-1]),
                "detect": bool(np.max(path) >= THRESH),
            }
        payload["real_data"][pos]["kt_k0_nll_nats"] = {
            "value": -C.context_kt_loglik(seq, 0),
            "uniform": n * math.log(10.0),
        }

    # 4) 功效与校准（同一零假设校准 + 同一替代族）
    reps = 60
    deltas = [0.0, 0.1, 0.2, 0.5]
    power_methods = [
        "kt_marginal",
        "order_mix_0_3",
        "ctw_m10_d3",
        "da_ctw_m10_d3",
        "bitplane_d3",
        "sparse2_pi50",
        "asm_pi50",
        "asm_pi70",
    ]
    for delta in deltas:
        cells = {m: {"det": 0, "max_log_e": 0.0} for m in power_methods}
        rng = np.random.default_rng(C.SEED + int(delta * 1000))
        for _ in range(reps):
            seq = C.synthetic_lag(1000, 2, delta, rng)
            for m in power_methods:
                v = float(np.nanmax(method_log_evalue(seq, m)))
                cells[m]["max_log_e"] += v
                cells[m]["det"] += int(v >= THRESH)
        payload["power"][f"delta_{delta}"] = {
            m: {
                "detect_rate": cells[m]["det"] / reps,
                "mean_max_log_e": cells[m]["max_log_e"] / reps,
                "wilson_ci": C.wilson_ci(cells[m]["det"], reps),
            }
            for m in power_methods
        }
    payload["power"]["reps"] = reps
    payload["power"]["n"] = 1000

    # 5) 阶错配稳健性（事前登记：固定阶 2 稀疏先验在 lag 1/3 上失功效，ASM 保持）
    robust = {}
    for lag in (1, 3):
        cells = {m: {"det": 0} for m in ("order_mix_0_3", "sparse2_pi50", "asm_pi50")}
        rng = np.random.default_rng(C.SEED + 100 + lag)
        for _ in range(reps):
            seq = C.synthetic_lag(1000, lag, 0.2, rng)
            for m in cells:
                cells[m]["det"] += int(
                    float(np.nanmax(method_log_evalue(seq, m))) >= THRESH
                )
        robust[f"lag_{lag}_delta_0.2"] = {
            m: {"detect_rate": cells[m]["det"] / reps,
                "wilson_ci": C.wilson_ci(cells[m]["det"], reps)}
            for m in cells
        }
    payload["power"]["order_mismatch"] = robust

    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("w1_bitplane_ctw.json", payload)
    print(f"W1 done in {payload['elapsed_sec']}s")


if __name__ == "__main__":
    main()
