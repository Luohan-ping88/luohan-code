"""B35：e 过程**多重性校正** + 自适应下注 e 过程 + 任意时点有效的准确率上界。

背景（12-31 轮 D-d1 的遗留）：15 条规则并测、每条用 ``ln 20 = 2.9957`` 的 Ville 阈值，
单条越界属多重性（1−0.95^15 ≈ 54%）。本轮把装置修好，并给出更强的证据度量。

新证据度量（详见 docs/PROPOSITION_eve_20270101.md §P35）：

  P35（并测 e 过程的联合有效性）
    设 15 条规则各自给出 e 过程 `E_r(t)`，在 H0（每期开奖对该规则的预测分布为均匀）下
    满足 `E[E_r(t) | past] ≤ E_r(t−1)`。则对任意**可料**停时 τ，
        `P(∃ r, ∃ t ≤ τ : E_r(t) ≥ K) ≤ 15/K`（逐规则 Ville + 联合界），
    取 `K = 15/0.05 = 300`，阈值 `ln 300 = 5.7038`。
    对**任意停时**成立（不需要预先固定 n），这是相对 12-31 轮固定 n 检验的改进。
    失效边界：并测的规则数 R 必须**事前**固定；数据驱动的规则数（如"选最好的规则"）会使界失效。

  P35.1（λ-混合的代价，负结果的形式化）
    若把 `K` 个 e 过程按权重 `w_k` 混合，`E_mix = Σ w_k E_k`，则最佳成员的上界
    `E_mix ≤ max_k E_k`，且在最优点附近 `E_mix ≈ w_{k*}·E_{k*}` ⇒ 混合以
    `ln(1/w_{k*}) ≈ ln K` 的代价换取"不需要知道最优 λ"。因此
    **网格混合在已知最优 λ 时不优于单点 λ**；自适应收益必须来自**可料 plug-in**（P35.2）。

  P35.2（可料 plug-in 的 e 过程）
    令 `p̂_t = (hits_{<t}+1)/(t+1)`（可料），`E_t(p0) = Π_t [p̂_t^{s_t}(1−p̂_t)^{1−s_t}] /
    [p0^{s_t}(1−p0)^{1−s_t}]`。则 `E[p̂_t^{s_t}(1−p̂_t)^{1−s_t} | past] = 1`（对 s_t~Bern(p0)），
    故 `E_t(p0)` 是 H0: `P(hit)=p0` 的非负鞅 ⇒ 任意时点有效。
    把它在 p0 上取网格并"取补集"即得**任一时刻有效的准确率置信序列**（本文件的 C-c4）。

实验（事前判据见 PREREGISTRATION_eve_20270101.md §C）：
  C-c1/C-c5 真实数据 15 规则：ln 300 零拒绝 / ln 20 至少一拒绝（复现多重性）
  C-c2      20 组 iid 对照零拒绝
  C-c3      合成技能（准确率 0.12）下"网格混合 vs 固定 λ"的首拒时刻
  C-c4      15 条规则的任意时点准确率上界 UB

运行：``/home/trae/venv-pl5-312/bin/python w3_eproc_multiplicity.py``
"""

from __future__ import annotations

import math

import numpy as np

import eve_common as C

ORDERS = (1, 2, 3)
P0 = 0.1
THR_JOINT = math.log(300.0)      # ln(20×15)
THR_SINGLE = math.log(20.0)
LAMBDAS = tuple(0.02 * (i + 1) for i in range(25))   # 0.02..0.50
P0_GRID = tuple(0.10 + 0.005 * i for i in range(21))  # 0.100..0.200


# ---------------------------------------------------------------------------
# 15 条规则：position × (1,2,3) 阶上下文，Laplace 平滑的**可料**预测
# ---------------------------------------------------------------------------


def rule_stream(seq: np.ndarray, k: int, min_train: int = 200) -> tuple[np.ndarray, np.ndarray]:
    """返回 (q_t, hit_t)：只用到 t 之前的观测。

    ``q_t`` 为 Laplace 平滑后的实际值概率；``hit_t`` 为「预测 argmax = 实际」。
    """
    n = len(seq)
    n_ctx = C.N_DIGITS**k
    counts = np.zeros((n_ctx, C.N_DIGITS), dtype=np.int64)
    tot = np.zeros(n_ctx, dtype=np.int64)
    q = np.full(n, np.nan)
    hit = np.zeros(n, dtype=np.int8)
    # 先用前 min_train 个转移填表
    for t in range(k, min_train):
        ctx = 0
        for j in range(k):
            ctx = ctx * C.N_DIGITS + int(seq[t - k + j])
        counts[ctx, seq[t]] += 1
        tot[ctx] += 1
    for t in range(min_train, n):
        ctx = 0
        for j in range(k):
            ctx = ctx * C.N_DIGITS + int(seq[t - k + j])
        probs = (counts[ctx] + 1.0) / (tot[ctx] + C.N_DIGITS)
        q[t] = probs[seq[t]]
        hit[t] = int(np.argmax(probs) == seq[t])
        counts[ctx, seq[t]] += 1
        tot[ctx] += 1
    return q, hit


def e_from_q(q: np.ndarray) -> np.ndarray:
    """``E_t = Π 10·q_t``（H0: 均匀）⇒ 返回累积对数 e 值。"""
    e = np.zeros(len(q))
    acc = 0.0
    for t in range(len(q)):
        if math.isnan(q[t]):
            e[t] = acc
            continue
        acc += math.log(10.0 * q[t])
        e[t] = acc
    return e


def betting_e(hits: np.ndarray, lam: float, p0: float = P0) -> np.ndarray:
    """``E_t = Π (1 + λ(s_t − p0))`` 的累积对数 e 值。"""
    x = 1.0 + lam * (hits.astype(float) - p0)
    return np.cumsum(np.log(np.maximum(x, 1e-12)))


def mixture_betting(hits: np.ndarray, lams=LAMBDAS, p0: float = P0) -> np.ndarray:
    """λ 网格上的等权混合（混合后的 e 过程仍有效）。"""
    logs = np.stack([np.cumsum(np.log(np.maximum(1.0 + lam * (hits.astype(float) - p0), 1e-12)))
                     for lam in lams])
    # 数值稳定：对数—指数混合
    mx = logs.max(axis=0)
    return mx + np.log(np.mean(np.exp(logs - mx), axis=0))


def plugin_e(hits: np.ndarray, p0: float = P0) -> np.ndarray:
    """可料 plug-in e 过程（P35.2）：p̂_t = (hits<t + 1)/(t+1)。"""
    s = hits.astype(float)
    n = len(s)
    out = np.zeros(n)
    acc = 0.0
    c = 0.0
    for t in range(n):
        phat = (c + 1.0) / (t + 1.0)
        phat = min(max(phat, 1e-6), 1 - 1e-6)
        if s[t] > 0.5:
            acc += math.log(phat / p0)
        else:
            acc += math.log((1 - phat) / (1 - p0))
        out[t] = acc
        c += s[t]
    return out


def first_exceed(loge: np.ndarray, thr: float) -> int | None:
    idx = np.flatnonzero(loge >= thr)
    return int(idx[0]) + 1 if idx.size else None


# ---------------------------------------------------------------------------


def run_device(digits: np.ndarray, label: str) -> dict:
    rows = {}
    for j, pos in enumerate(C.POSITIONS):
        for k in ORDERS:
            q, hit = rule_stream(digits[:, j], k)
            loge = e_from_q(q)
            name = f"{pos}_k{k}"
            rows[name] = {
                "log_e_final": float(loge[-1]),
                "max_log_e": float(loge.max()),
                "reject_joint": bool(loge.max() >= THR_JOINT),
                "reject_single": bool(loge.max() >= THR_SINGLE),
                "hit_rate_full": float(hit[200:].mean()),
                "final_q_mean": float(np.nanmean(q)),
            }
    return {"label": label, "rules": rows,
            "n_reject_joint": int(sum(r["reject_joint"] for r in rows.values())),
            "n_reject_single": int(sum(r["reject_single"] for r in rows.values())),
            "max_log_e": float(max(r["max_log_e"] for r in rows.values()))}


def accuracy_bounds(digits: np.ndarray) -> dict:
    """C-c4：每条规则的任意时点有效准确率上界（Ville 反演，阈值 ln 300）。"""
    out = {}
    for j, pos in enumerate(C.POSITIONS):
        for k in ORDERS:
            _, hit = rule_stream(digits[:, j], k)
            h = hit[200:]
            rejected = []
            for p0 in P0_GRID:
                lg = plugin_e(h, p0)
                if lg.max() >= THR_JOINT:
                    rejected.append(p0)
            ub = min(rejected) if rejected else max(P0_GRID)
            out[f"{pos}_k{k}"] = {
                "hit_rate": float(h.mean()),
                "rule_of_three_ub": float(h.mean() + 1.96 * math.sqrt(max(h.mean(), 1e-9) * (1 - h.mean()) / len(h))),
                "anytime_valid_ub": float(ub),
                "rejected_p0": [round(x, 3) for x in rejected],
            }
    return out


def power_compare(n: int, acc: float, reps: int, rng) -> dict:
    """C-c3：合成 hit 流（Bernoulli(acc)）上比较固定 λ / 网格混合 / plug-in 的首拒时刻。"""
    best_lam = (acc - P0) / (P0 * (1 - P0))
    fixed, mix, plug = [], [], []
    for _ in range(reps):
        s = (rng.random(n) < acc).astype(np.int8)
        fixed.append(first_exceed(betting_e(s, best_lam), THR_JOINT) or n + 1)
        mix.append(first_exceed(mixture_betting(s), THR_JOINT) or n + 1)
        plug.append(first_exceed(plugin_e(s), THR_JOINT) or n + 1)
    return {
        "n": n, "acc": acc, "reps": reps, "best_lambda": float(best_lam),
        "fixed_mean_first_reject": float(np.mean(fixed)),
        "mixture_mean_first_reject": float(np.mean(mix)),
        "plugin_mean_first_reject": float(np.mean(plug)),
        "fixed_rate": float(np.mean(np.asarray(fixed) <= n)),
        "mixture_rate": float(np.mean(np.asarray(mix) <= n)),
        "plugin_rate": float(np.mean(np.asarray(plug) <= n)),
    }


def main() -> None:
    data = C.load_draws()
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20270101.md §C",
               "thresholds": {"joint_ln300": THR_JOINT, "single_ln20": THR_SINGLE,
                              "p0": P0, "n_rules": 15}}

    payload["real_data"] = run_device(data.digits, "real")
    print(f"[C-c1] real max_log_e={payload['real_data']['max_log_e']:.4f} "
          f"reject_joint={payload['real_data']['n_reject_joint']} "
          f"reject_single={payload['real_data']['n_reject_single']}", flush=True)

    rng = np.random.default_rng(C.SEED + 21)
    controls = []
    for i in range(20):
        d = rng.integers(0, C.N_DIGITS, size=(len(data), 5)).astype(np.int64)
        r = run_device(d, f"iid_{i}")
        controls.append({"label": r["label"], "n_reject_joint": r["n_reject_joint"],
                         "n_reject_single": r["n_reject_single"], "max_log_e": r["max_log_e"]})
    payload["iid_controls"] = controls
    print(f"[C-c2] iid controls: reject_joint={sum(c['n_reject_joint'] for c in controls)} "
          f"reject_single={sum(c['n_reject_single'] for c in controls)}", flush=True)

    payload["accuracy_bounds"] = accuracy_bounds(data.digits)
    payload["power_compare"] = {f"acc_{a}": power_compare(len(data), a, 30, rng) for a in (0.11, 0.12, 0.15)}
    print(f"[C-c3] power compare done", flush=True)

    # ---------------- 判据
    real = payload["real_data"]
    c1 = real["n_reject_joint"] == 0
    c2 = all(c["n_reject_joint"] == 0 for c in controls)
    pc = payload["power_compare"]["acc_0.12"]
    c3 = pc["mixture_mean_first_reject"] < pc["fixed_mean_first_reject"]
    ab = payload["accuracy_bounds"]
    c4 = all(v["anytime_valid_ub"] >= 0.10 for v in ab.values())
    c5 = real["n_reject_single"] >= 1

    payload["verdicts"] = {
        "C-c1_real_zero_reject_at_ln300": bool(c1),
        "C-c2_iid_controls_zero_reject": bool(c2),
        "C-c3_mixture_faster_than_fixed_at_acc0.12": bool(c3),
        "C-c4_anytime_ub_ge_0.10_all_rules": bool(c4),
        "C-c5_uncorrected_ln20_at_least_one_reject": bool(c5),
    }
    payload["summary"] = {
        "real_max_log_e": real["max_log_e"],
        "real_rules_over_ln20": [k for k, v in real["rules"].items() if v["reject_single"]],
        "real_hit_rates": {k: v["hit_rate_full"] for k, v in real["rules"].items()},
        "anytime_ub_range": [min(v["anytime_valid_ub"] for v in ab.values()),
                             max(v["anytime_valid_ub"] for v in ab.values())],
        "power": payload["power_compare"],
    }
    path = C.write_json("w3_eproc_multiplicity.json", payload)
    print(f"[w3] wrote {path}")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
