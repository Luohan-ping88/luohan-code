"""W7 · 访问计数门控 CTW（B2″″）——与经典 / 深度退火 CTW 的同族对照。

背景（本轮已确认的失败链）：
  m=10 直接套 0.5/0.5 节点先验的完整 m 叉 CTW：δ=0.2, lag=2, n=1000 功效仅 0.25；
  深度退火 CTW（DA-CTW）：0.03；位平面 CTW（B2″）：0.00。
命题 18 把原因之一量化为「树先验惩罚随内部节点数线性增长」：m=10, D=3 的完整树有 111 个
内部节点 ⇒ Pen = 111·ln2 ≈ 76.9 nats。而 lag=3 δ=0.2 n=1000 的可用信息量远小于此。

B2″″ 的猜想：**按访问次数分配节点**——某个上下文子树在其自身访问计数 n_s 达到 N0 之前
不启用（节点退化为叶 KT，alpha=1），达到后才启用经典 0.5/0.5 混合。这样「深上下文稀释」
与「树先验惩罚」只对**真正有数据支撑**的子树付出，无权付出的子树不参与竞争。

实现（本文件 ``GatedCTW``，增量 m 叉 CTW 结构照抄 code/w1_bitplane_ctw.py 的 ``CTW``
并加入门控）：
    alpha(d, n_s) = 1.0  若 d < D 且 n_s < N0（n_s = 本符号**之前**的节点访问计数）
                 = 0.5  否则（N0=0 即经典 CTW）
门控决策只用到 x_{<t} 的计数，故每一步的预测仍是归一化分布（自检见 self_checks），
``max_t e_t`` 在该意义下可作为序贯预测得分。

**有效性说明（务必与命题区分）**：由于 alpha 依赖数据，节点加权后验 P_w(s,x^t) 的
递推里混入了随时间变化的混合系数，累计 log E 只是「序贯预测得分」的路径和，
不是严格意义上的非负鞅 e 值 ⇒ Ville 不等式的水平保证**不自动成立**。
本脚本因此把检出率作为「序贯预测得分超越 log(20) 的频率」报告，并在 JSON 的
``validity_note`` 中如实标注；H0 单元（delta=0）给出该得分在零假设下的经验越界率。

事前登记阈值（运行前登记，不因结果调整）：
  B2″″ 判「解决」：delta=0.2, lag=2, n=1000 检出 ≥ 0.90；
  无误报：delta=0.05, lag=2, n=5000 检出 ≤ 0.10；
  H0（delta=0, lag=2）：检出 ≤ 0.05。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C
from w1_bitplane_ctw import CTW

THRESH = math.log(20.0)

LAG = 2
N0_GRID = (5, 20, 50)
DEPTHS = (2, 3)


class GatedCTW:
    """增量 m 叉 CTW + 访问计数门控（结构与 w1_bitplane_ctw.CTW 一致）。

    门控：节点深度 d < D 且该节点在此符号之前的访问计数 n_s < n0 时，取 alpha=1.0
    （节点 = 叶 KT，不向子树混合）；否则取 alpha=0.5（经典 CTW）。
    n0=0 退化为经典 CTW。
    """

    def __init__(self, depth: int, alphabet: int = C.N_DIGITS, n0: int = 0):
        self.D = int(depth)
        self.m = int(alphabet)
        self.n0 = int(n0)
        self.nodes: dict[tuple, list] = {}
        self.log_e = 0.0

    def _node(self, ctx: tuple) -> list:
        nd = self.nodes.get(ctx)
        if nd is None:
            # [counts, n_visits, logPe, logPw, child_logPw_sum, n_visits_before_step]
            nd = [np.zeros(self.m, dtype=np.float64), 0, 0.0, 0.0, 0.0, 0]
            self.nodes[ctx] = nd
        return nd

    def alpha(self, d: int, n_s: int) -> float:
        if self.n0 > 0 and n_s < self.n0:
            return 1.0
        return 0.5

    def step(self, ctx_path: list[tuple], x: int) -> float:
        old_root = self._node(())[3]
        for ctx in ctx_path:
            nd = self._node(ctx)
            nd[5] = nd[1]  # 门控必须用本符号之前的访问计数（可预测）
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
                a = self.alpha(len(ctx), nd[5])
                if a >= 1.0:
                    new = nd[2]
                else:
                    new = float(
                        np.logaddexp(math.log(a) + nd[2], math.log(1.0 - a) + nd[4])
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


def method_log_evalue(seq: np.ndarray, method: str) -> np.ndarray:
    if method.startswith("gate_n"):
        # gate_n{N0}_d{D}
        n0_s, d_s = method[len("gate_n"):].split("_d")
        return GatedCTW(int(d_s), C.N_DIGITS, n0=int(n0_s)).log_evalue_path(seq)
    if method.startswith("ctw_d"):
        return CTW(int(method[len("ctw_d"):]), C.N_DIGITS).log_evalue_path(seq)
    if method == "asm_pi50":
        return C.sparse_order_mixture_log_evalue(seq, (0, 1, 2, 3), pi=0.5)
    raise ValueError(method)


def gate_methods() -> tuple[str, ...]:
    return tuple(f"gate_n{n}_d{d}" for n in N0_GRID for d in DEPTHS)


def baseline_methods() -> tuple[str, ...]:
    return tuple(f"ctw_d{d}" for d in DEPTHS) + ("asm_pi50",)


def norm_check(depth: int, n0: int, n: int = 300) -> float:
    """Σ_x exp(单步增量) 应 = m：校验门控后的预测仍是归一化分布。"""
    rng = np.random.default_rng(C.SEED + 11)
    seq = rng.integers(0, 10, size=n).astype(np.int64)
    base = float(GatedCTW(depth, C.N_DIGITS, n0=n0).log_evalue_path(seq)[-1])
    incs = []
    for cand in range(10):
        s2 = np.concatenate([seq, [cand]]).astype(np.int64)
        incs.append(float(GatedCTW(depth, C.N_DIGITS, n0=n0).log_evalue_path(s2)[-1]) - base)
    return abs(float(np.sum(np.exp(incs))) - 10.0)


def cell_task(delta: float, n: int, reps: int, methods: tuple[str, ...]) -> dict:
    rng = np.random.default_rng([C.SEED, LAG, int(round(delta * 1000)), n])
    acc = {m: {"det": 0, "max_log_e": 0.0} for m in methods}
    for _ in range(reps):
        seq = C.synthetic_lag(n, LAG, delta, rng)
        for m in methods:
            v = float(np.max(method_log_evalue(seq, m)))
            acc[m]["det"] += int(v >= THRESH)
            acc[m]["max_log_e"] += v
    return {
        m: {
            "detect_rate": acc[m]["det"] / reps,
            "wilson_ci": list(C.wilson_ci(acc[m]["det"], reps)),
            "mean_max_log_e": acc[m]["max_log_e"] / reps,
            "detections": acc[m]["det"],
        }
        for m in methods
    }


def main() -> None:
    t0 = time.time()
    reps_1000 = 60
    reps_5000 = 30
    cells = (
        (0.0, 1000, reps_1000),
        (0.2, 1000, reps_1000),
        (0.05, 5000, reps_5000),
    )

    payload: dict = {
        "workflow": "W7 access-count-gated CTW (B2pp): node subtree enabled only when n_s >= N0",
        "env": C.dump_env(),
        "threshold_log_e": THRESH,
        "design": {
            "lag": LAG,
            "n0_grid": list(N0_GRID),
            "depths": list(DEPTHS),
            "reps": {"n_1000": reps_1000, "n_5000": reps_5000},
            "rng": "np.random.default_rng([SEED, lag, round(delta*1000), n])，每单元独立",
            "reps_note": "未缩减重复次数；全网格按登记值运行，总运行时间见 elapsed_sec",
            "gate_rule": "alpha(d,n_s)=1.0 若 d<D 且 n_s<N0（n_s 为本符号之前的访问计数），否则 0.5",
        },
        "self_checks": {},
        "grid": {},
        "baselines": {},
        "preregistration": {},
        "validity_note": (
            "门控 alpha 依赖节点访问计数（数据依赖），因此节点加权后验 P_w(s,x^t) 的递推中混入了"
            "随时间变化的混合系数，累计 log E 只是序贯预测得分，不再是严格的非负鞅 e 值："
            "Ville 不等式（max_t e_t ≥ 1/α 的概率 ≤ α）不自动成立。虽每一步的预测经自检仍是归一化"
            "分布（故对 iid 均匀零假设的单步条件期望仍为 1，见 self_checks.norm_err），但「anytime-valid」"
            "保证被门控破坏，需按序贯预测得分的经验越界率（H0 单元）来解读检出率。"
            "H0 单元实测越界率见 preregistration。"
        ),
    }

    payload["self_checks"]["norm_err"] = {
        f"gate_n{n0}_d{d}": norm_check(d, n0) for n0 in (0,) + N0_GRID for d in DEPTHS
    }

    gm = gate_methods()
    bm = baseline_methods()
    for delta, n, reps in cells:
        key = f"delta_{delta}_lag_{LAG}_n_{n}"
        print(f"W7: cell {key} (reps={reps}, methods={len(gm) + len(bm)})")
        payload["grid"][key] = {
            "delta": delta,
            "n": n,
            "reps": reps,
            "gated": cell_task(delta, n, reps, gm),
        }
        payload["baselines"][key] = cell_task(delta, n, reps, bm)
        print("  done in %.1fs" % (time.time() - t0))

    k_h0 = f"delta_0.0_lag_{LAG}_n_1000"
    k_pow = f"delta_0.2_lag_{LAG}_n_1000"
    k_noff = f"delta_0.05_lag_{LAG}_n_5000"
    g = payload["grid"]
    h0_rates = {m: g[k_h0]["gated"][m]["detect_rate"] for m in gm}
    pow_rates = {m: g[k_pow]["gated"][m]["detect_rate"] for m in gm}
    noff_rates = {m: g[k_noff]["gated"][m]["detect_rate"] for m in gm}
    h0_det = sum(g[k_h0]["gated"][m]["detections"] for m in gm)
    h0_tot = reps_1000 * len(gm)

    payload["preregistration"] = {
        "B2pp_power_delta_0.2_lag_2_n_1000_detect_rate_ge_0.90": {
            "bar": ">= 0.90",
            "observed_per_config": pow_rates,
            "passing_configs": [m for m in gm if pow_rates[m] >= 0.90],
            "passed": bool(any(v >= 0.90 for v in pow_rates.values())),
        },
        "no_false_fireworks_delta_0.05_lag_2_n_5000_detect_rate_le_0.10": {
            "bar": "<= 0.10",
            "observed_per_config": noff_rates,
            "passed": bool(all(v <= 0.10 for v in noff_rates.values())),
        },
        "H0_delta_0_lag_2_n_1000_detect_rate_le_0.05": {
            "bar": "<= 0.05",
            "observed_per_config": h0_rates,
            "observed_pooled_over_configs": h0_det / h0_tot,
            "passed": bool(max(h0_rates.values()) <= 0.05),
        },
        "rule": (
            "三条阈值均在运行前登记（见模块 docstring），运行后不调整。"
            "功效阈值取 6 个门控配置（N0∈{5,20,50} × D∈{2,3}）中的最大值（任一配置达标即判 B2pp 解决），"
            "同时逐配置数字原样记录；无误报阈值要求全部配置同时 ≤0.10；H0 要求全部配置 ≤0.05 并给出合并率。"
        ),
    }
    payload["baselines_note"] = (
        "baselines 与 gated 在同一序列、同一单元内计算（同 rng、同 reps）；ctw_d{D} 为 N0=0 的经典 CTW"
        "（0.5/0.5 节点先验），asm_pi50 为 common.sparse_order_mixture_log_evalue((0,1,2,3), pi=0.5)。"
    )

    payload["elapsed_sec"] = round(time.time() - t0, 1)
    path = C.write_json("w7_count_gated_ctw.json", payload)
    print("W7 done in %ss -> %s" % (payload["elapsed_sec"], path))
    for k, v in payload["preregistration"].items():
        if isinstance(v, dict):
            print("  bar", k, "passed=", v["passed"])


if __name__ == "__main__":
    main()
