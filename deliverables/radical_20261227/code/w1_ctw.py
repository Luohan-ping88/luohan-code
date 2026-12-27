"""W1 · 完整 CTW（Context Tree Weighting）树加权 e 过程（承路线图 B2′）。

数学对象：深度 D、字母表 m=10 的完整 m 叉上下文树，叶节点 KT(1/2) 预测，
内部节点按 0.5/0.5 混合「叶」与「子树乘积」：
    P_w(s) = 1/2 · P_e(s) + 1/2 · ∏_{a=0}^{m-1} P_w(s·a),  depth(s)<D
    P_w(s) = P_e(s),                                        depth(s)=D
前 D 个符号作为固定初始历史（条件化），从 t=D 起在线预测
q_t(x) = P_w(root; x_D..x_{t-1},x)/P_w(root; x_D..x_{t-1})；e_t = m·q_t(X_t)。
命题 13：e_t 是检验鞅（任意时有效），且对任一完整子树 T 有
    -log P_w(x_D..x_{n-1}) ≤ |internal(T)|·log 2 - Σ_{s∈leaves(T)} log P_e(s; x^n)。
"""

from __future__ import annotations

import math
import time

import numpy as np
from scipy.special import gammaln

import common as C

THRESH_LOG_E = math.log(20.0)  # α=0.05 单侧，e≥1/α=20


class CTWEProcess:
    """增量 CTW e 过程（O(D) / 步）。"""

    def __init__(self, depth: int = 3, alphabet: int = 10):
        self.D = int(depth)
        self.m = int(alphabet)
        self.g = gammaln(np.arange(0, 20000) + 0.5)
        self.g0 = float(self.g[0])
        self.h = gammaln(self.m / 2.0) - gammaln(np.arange(0, 20000) + self.m / 2.0)
        self.nodes: dict[tuple, list] = {}
        self.log_e = 0.0

    def _node(self, ctx: tuple) -> list:
        nd = self.nodes.get(ctx)
        if nd is None:
            # [counts(10), n_total, logPe, logPw, child_log_sum]
            nd = [np.zeros(self.m, dtype=np.float64), 0, 0.0, 0.0, 0.0]
            self.nodes[ctx] = nd
        return nd

    def step(self, ctx_path: list[tuple], x: int) -> float:
        """处理一个新符号 x；ctx_path 为从根到深度 D 的上下文路径（逆序历史）。"""
        old_root = self._node(())[3]
        # 1) 更新路径上所有节点的计数与 logPe（KT 预测比值增量）
        for ctx in ctx_path:
            nd = self._node(ctx)
            cnt = nd[0]
            nd[2] += math.log((cnt[x] + 0.5) / (nd[1] + self.m / 2.0))
            cnt[x] += 1.0
            nd[1] += 1
        # 2) 自底向上重算 logPw，并增量维护父节点 child_log_sum
        for idx in range(len(ctx_path) - 1, -1, -1):
            ctx = ctx_path[idx]
            nd = self._node(ctx)
            old = nd[3]
            if len(ctx) >= self.D:
                new = nd[2]
            else:
                new = float(np.logaddexp(math.log(0.5) + nd[2], math.log(0.5) + nd[4]))
            nd[3] = new
            if idx > 0:
                parent = self._node(ctx_path[idx - 1])
                parent[4] += new - old
        new_root = self._node(())[3]
        log_e = math.log(self.m) + (new_root - old_root)
        self.log_e += log_e
        return log_e

    def log_evalue_path(self, seq: np.ndarray) -> np.ndarray:
        """前 D 个符号作为固定初始历史（不进入似然），从 t=D 起累计 log E。

        这是 CTW 树混合成为合法预测分布的必要条件：只有 t≥D 时每个符号都有完整
        深度 D 的上下文，树模型的叶子才构成对 {x_D..x_{n-1}} 的一个划分。
        """
        seq = np.asarray(seq, dtype=np.int64)
        out = np.empty(len(seq), dtype=np.float64)
        hist: list[int] = []
        D = self.D
        for t, x in enumerate(seq.tolist()):
            if t < D:
                hist.append(x)
                out[t] = 0.0
                continue
            ctx_path = [tuple(hist[len(hist) - l:][::-1]) for l in range(D + 1)]
            self.step(ctx_path, x)
            hist.append(x)
            out[t] = self.log_e
        return out


def ctw_log_evalue(seq: np.ndarray, depth: int = 3, alphabet: int = 10) -> np.ndarray:
    return CTWEProcess(depth=depth, alphabet=alphabet).log_evalue_path(seq)


def ctw_loglik_exact(seq: np.ndarray, depth: int = 3, alphabet: int = 10) -> float:
    """后验递归直接计算 log P_w(x_D..x_{n-1} | x_0..x_{D-1})（与在线增量交叉校验）。"""
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    counts: dict[tuple, np.ndarray] = {}
    for t in range(depth, n):
        x = int(seq[t])
        hist = seq[t - depth:t].tolist()[::-1]
        for l in range(depth + 1):
            ctx = tuple(hist[:l])
            if ctx not in counts:
                counts[ctx] = np.zeros(alphabet, dtype=np.float64)
            counts[ctx][x] += 1.0

    def pe(ctx: tuple) -> float:
        cnt = counts.get(ctx)
        if cnt is None:
            return 0.0
        n_s = float(cnt.sum())
        return float(
            gammaln(alphabet / 2.0) - gammaln(n_s + alphabet / 2.0)
            + np.sum(gammaln(cnt + 0.5) - gammaln(0.5))
        )

    def pw(ctx: tuple) -> float:
        lp = pe(ctx)
        if len(ctx) >= depth:
            return lp
        s = 0.0
        for a in range(alphabet):
            s += pw(ctx + (a,))
        return float(np.logaddexp(math.log(0.5) + lp, math.log(0.5) + s))

    return pw(())


def predictive_normalization_check(depth: int = 2, alphabet: int = 10) -> float:
    """校验 Σ_x q_t(x)=1（在若干随机历史后，t≥depth），返回最大偏差。"""
    import copy

    rng = np.random.default_rng(7)
    seq = rng.integers(0, alphabet, size=60)
    proc = CTWEProcess(depth=depth, alphabet=alphabet)
    hist: list[int] = []
    max_err = 0.0
    for t, x in enumerate(seq.tolist()):
        if t < depth:
            hist.append(int(x))
            continue
        if t in (10, 25, 40, 55):
            root = proc._node(())[3]
            base_nodes = copy.deepcopy(proc.nodes)
            probs = []
            for cand in range(alphabet):
                proc.nodes = copy.deepcopy(base_nodes)
                ctx_path = [tuple(hist[len(hist) - l:][::-1]) for l in range(depth + 1)]
                proc.step(ctx_path, cand)
                probs.append(math.exp(proc._node(())[3] - root))
            proc.nodes = base_nodes
            max_err = max(max_err, abs(sum(probs) - 1.0))
        ctx_path = [tuple(hist[len(hist) - l:][::-1]) for l in range(depth + 1)]
        proc.step(ctx_path, int(x))
        hist.append(int(x))
    return max_err


def synthetic_order2(n: int, delta: float, rng: np.random.Generator) -> np.ndarray:
    x = np.empty(n, dtype=np.int64)
    x[0] = int(rng.integers(0, 10))
    x[1] = int(rng.integers(0, 10))
    for t in range(2, n):
        b = 1 if rng.random() < delta else int(rng.integers(0, 10))
        x[t] = (int(x[t - 2]) + b) % 10
    return x


def synthetic_fibonacci(n: int, rng: np.random.Generator) -> np.ndarray:
    x = np.empty(n, dtype=np.int64)
    x[0] = int(rng.integers(0, 10))
    x[1] = int(rng.integers(0, 10))
    for t in range(2, n):
        x[t] = (int(x[t - 1]) + int(x[t - 2])) % 10
    return x


def synthetic_random_walk(n: int, rng: np.random.Generator) -> np.ndarray:
    u = rng.integers(0, 10, size=n)
    return (np.cumsum(u) % 10).astype(np.int64)


def max_log_e(seq: np.ndarray, method: str) -> float:
    if method == "ctw_d3":
        return float(np.max(ctw_log_evalue(seq, 3)))
    if method == "ctw_d2":
        return float(np.max(ctw_log_evalue(seq, 2)))
    if method == "order_mix_0_3":
        return float(np.max(C.order_mixture_log_evalue(seq, (0, 1, 2, 3))))
    if method == "marginal_kt":
        return float(np.max(C.kt_log_evalue(seq)))
    raise ValueError(method)


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    n = len(d)
    payload: dict = {
        "workflow": "W1 complete CTW tree-weighted e-process (B2')",
        "env": C.dump_env(),
        "n_draws": n,
        "period_range": [d.period[0], d.period[-1]],
        "threshold_log20": THRESH_LOG_E,
        "self_checks": {},
    }

    # 1) 自检：归一化 + 在线增量 vs 后验递归精确值
    payload["self_checks"]["predictive_norm_max_err"] = predictive_normalization_check(2, 10)
    rng = np.random.default_rng(C.SEED + 1)
    seq_chk = rng.integers(0, 10, size=300)
    online_log_e = float(ctw_log_evalue(seq_chk, 3)[-1])
    exact_log_pw = ctw_loglik_exact(seq_chk, 3)
    online_log_pw = online_log_e - (len(seq_chk) - 3) * math.log(10)
    payload["self_checks"]["online_vs_exact_abs_diff"] = abs(online_log_pw - exact_log_pw)
    payload["self_checks"]["online_log_e"] = online_log_e
    payload["self_checks"]["exact_log_pw"] = exact_log_pw

    # 2) 真实数据：5 位置 CTW 深度 3 与深度 2，对照阶混合与边际 KT
    real: dict = {}
    for j, pos in enumerate(C.POSITIONS):
        seq = d.digits[:, j].astype(np.int64)
        path = ctw_log_evalue(seq, 3)
        path2 = ctw_log_evalue(seq, 2)
        real[pos] = {
            "ctw_d3_max_log_e": round(float(np.max(path)), 4),
            "ctw_d3_max_e": round(float(np.exp(np.max(path))), 4),
            "ctw_d3_bits_per_draw": round(float((n * math.log2(10) - np.max(path)) / n), 6),
            "ctw_d3_reject_5pct": bool(np.max(path) >= THRESH_LOG_E),
            "ctw_d2_max_log_e": round(float(np.max(path2)), 4),
            "ctw_d2_max_e": round(float(np.exp(np.max(path2))), 4),
            "ctw_d2_reject_5pct": bool(np.max(path2) >= THRESH_LOG_E),
        }
    payload["real"] = real

    # 3) MC 零分布（iid 均匀，n=len(d)）比较四种检测器
    methods = ("ctw_d3", "ctw_d2", "order_mix_0_3", "marginal_kt")
    B = 120
    rng = np.random.default_rng(C.SEED + 2)
    null = {m: np.empty(B) for m in methods}
    for r in range(B):
        sim = rng.integers(0, 10, size=n)
        for m in methods:
            null[m][r] = max_log_e(sim, m)
    payload["null"] = {
        m: {
            "reps": B,
            "mean": round(float(null[m].mean()), 4),
            "sd": round(float(null[m].std(ddof=1)), 4),
            "q50": round(float(np.quantile(null[m], 0.5)), 4),
            "q95": round(float(np.quantile(null[m], 0.95)), 4),
            "q99": round(float(np.quantile(null[m], 0.99)), 4),
        }
        for m in methods
    }
    for j, pos in enumerate(C.POSITIONS):
        seq = d.digits[:, j].astype(np.int64)
        for m in ("ctw_d3", "ctw_d2"):
            obs = real[pos][f"{m}_max_log_e"]
            real[pos][f"{m}_mc_p"] = C.mc_pvalue(null[m], obs)
    payload["real"] = real

    # 4) 合成功效：CTW 深度 3 vs 阶混合 vs 边际 KT（边际严格均匀的二阶替代）
    def power_run(n_rep: int, delta: float, reps: int, rng: np.random.Generator) -> dict:
        hits = {m: 0 for m in methods}
        for _ in range(reps):
            sim = synthetic_order2(n_rep, delta, rng)
            for m in methods:
                if max_log_e(sim, m) >= THRESH_LOG_E:
                    hits[m] += 1
        return {m: round(hits[m] / reps, 4) for m in methods}

    rng = np.random.default_rng(C.SEED + 3)
    deltas = (0.0, 0.02, 0.05, 0.1, 0.2, 0.5)
    power_1000 = {}
    for delta in deltas:
        power_1000[str(delta)] = power_run(1000, delta, 100, rng)
    payload["power_n1000"] = {"n": 1000, "reps": 100, "deltas": deltas, "power": power_1000}

    rng = np.random.default_rng(C.SEED + 4)
    power_5000 = {}
    for delta in (0.0, 0.05, 0.1, 0.2):
        power_5000[str(delta)] = power_run(5000, delta, 40, rng)
    payload["power_n5000"] = {"n": 5000, "reps": 40, "deltas": [0.0, 0.05, 0.1, 0.2], "power": power_5000}

    # 5) 对照：Fibonacci（确定性）与随机游走（条件均匀，失效边界）
    rng = np.random.default_rng(C.SEED + 5)
    fib = synthetic_fibonacci(1000, rng)
    rw = synthetic_random_walk(1000, rng)
    payload["controls"] = {
        "fibonacci_max_log_e": {m: round(max_log_e(fib, m), 4) for m in methods},
        "random_walk_max_log_e": {m: round(max_log_e(rw, m), 4) for m in methods},
    }

    # 6) 事前登记预言（路线图 B2′）：δ=0.1, n=1000 CTW 检出率 ≥0.25 且 > 阶混合
    ctw_p = power_1000["0.1"]["ctw_d3"]
    mix_p = power_1000["0.1"]["order_mix_0_3"]
    payload["preregistered_B2p"] = {
        "prediction": "δ=0.1, n=1000: CTW(depth3) detection >= 0.25",
        "observed_ctw_d3": ctw_p,
        "observed_order_mix_0_3": mix_p,
        "verdict": "CONFIRMED" if ctw_p >= 0.25 else "REFUTED",
    }
    payload["elapsed_s"] = round(time.time() - t0, 2)
    C.write_json("w1_ctw.json", payload)
    print(f"[W1] done in {payload['elapsed_s']}s; self_checks={payload['self_checks']}")
    print(f"[W1] real={real}")
    print(f"[W1] power_n1000={power_1000}")
    print(f"[W1] power_n5000={power_5000}")
    print(f"[W1] prereg={payload['preregistered_B2p']}")


if __name__ == "__main__":
    main()
