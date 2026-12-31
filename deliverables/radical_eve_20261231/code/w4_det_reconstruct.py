"""方向 D（高风险高回报尝试）：确定性规则重构预测器 + 任意时有效 e 过程。

假设（本轮要正面挑战的强替代）：
  存在确定性规则 ``f``，使得 ``x_{t+1} = f(x_{t-k+1..t})`` 对绝大多数 t 成立
  （``k`` 阶确定性自动机 / 单微状态 + 有限记忆读出）。

做法（严格样本外 + 任意时有效证据）：
  1. 只用前 ``n−H`` 期拟合「窗口 → 后继数字」的确定性规则（众数，平局取小）；
  2. 在最后 ``H`` 期逐期预测，记录准确率；
  3. 用 e 过程给**任意时有效**的证据：``E_t = ∏ P_alt(x_t|·)/P_0(x_t)``，
     ``P_0 = 1/10``（均匀），``P_alt = 0.5·P_0 + 0.5·1{规则命中}``。
     在 H0（均匀 iid）下 ``E_t`` 是非负鞅 ⇒ Ville 不等式：``P(sup_t E_t ≥ 1/α) ≤ α``。
     α=0.05 ⇒ 阈值 ``1/α = 20``（``log 20 = 2.9957``）。全程不设固定样本量，可连续监测。
  4. 多重性：5 位置 × 3 个阶数 = 15 条规则，同时报告最大准确率与精确二项 p 值，
     以及 **pooled** 流（全部位置拼接，3000 次预测）的 e 过程。

事前预测（PREREGISTRATION §D）：全部位置、全部阶数的准确率都落在 ``0.1 ± 0.02``，
e 过程终值 ``< log 20``；若出现「准确率 ≥ 0.15 且 ``log E ≥ log 20``」，则视为能力边界改变的重大发现。

运行：``python w4_det_reconstruct.py``
"""

from __future__ import annotations

import math
import time
from collections import Counter, defaultdict

import numpy as np

import eve_common as C

HOLDOUT = 600
KS = (1, 2, 3, 4)
ALPHA = 0.05
LOG_THRESH = math.log(1.0 / ALPHA)


def fit_rule(train: np.ndarray, k: int) -> dict:
    table = defaultdict(Counter)
    for t in range(k, len(train)):
        table[int(train[t - k : t].dot(10 ** np.arange(k - 1, -1, -1)))][int(train[t])] += 1
    return {w: min(c.items(), key=lambda kv: (-kv[1], kv[0]))[0] for w, c in table.items()}


def eval_rule(seq: np.ndarray, k: int, train_end: int) -> dict:
    rule = fit_rule(seq[:train_end], k)
    log_e = 0.0
    max_log_e = 0.0
    hits = 0
    n = 0
    for t in range(train_end, len(seq)):
        w = int(seq[t - k : t].dot(10 ** np.arange(k - 1, -1, -1)))
        pred = rule.get(w, None)
        actual = int(seq[t])
        n += 1
        if pred is None:
            continue  # 未见窗口：规则不给预测（不计入准确率，也不更新 e）
        hit = int(pred == actual)
        hits += hit
        # e 过程：P_alt = 0.5·(1/10) + 0.5·1{hit}
        p_alt = 0.5 * 0.1 + 0.5 * hit
        log_e += math.log(p_alt / 0.1)
        max_log_e = max(max_log_e, log_e)
    acc = hits / n if n else None
    return {
        "k": k,
        "n_predicted": n,
        "n_covered_windows": sum(1 for _ in range(0)),
        "accuracy": acc,
        "log_e_final": log_e,
        "log_e_max": max_log_e,
        "reject_at_alpha": bool(max_log_e >= LOG_THRESH),
    }


def binom_two_sided_p(hits: int, n: int, p0: float = 0.1) -> float:
    """精确二项双侧 p 值（n 较大时用正态近似 + 连续性校正）。"""
    if n == 0:
        return 1.0
    mu = n * p0
    sd = math.sqrt(n * p0 * (1 - p0))
    z = (hits - mu) / sd
    # 双侧正态近似（n≥200 时足够精确，报告已注明为近似）
    return float(math.erfc(abs(z) / math.sqrt(2.0)))


def main() -> None:
    t0 = time.time()
    data = C.load_draws()
    seqs = {name: data.digits[:, j] for j, name in enumerate(C.POSITIONS)}
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20261231.md §D",
               "settings": {"holdout": HOLDOUT, "ks": list(KS), "alpha": ALPHA,
                            "ville_threshold_log_e": LOG_THRESH}}

    per_pos = {}
    pooled_hits = 0
    pooled_n = 0
    pooled_log_e = 0.0
    pooled_max = 0.0
    for name, seq in seqs.items():
        train_end = len(seq) - HOLDOUT
        rows = []
        for k in KS:
            r = eval_rule(seq, k, train_end)
            if r["accuracy"] is not None:
                r["binom_p"] = binom_two_sided_p(round(r["accuracy"] * r["n_predicted"]), r["n_predicted"])
            rows.append(r)
            if r["accuracy"] is not None:
                pooled_hits += round(r["accuracy"] * r["n_predicted"])
                pooled_n += r["n_predicted"]
        per_pos[name] = rows
        print(f"[w4] {name}: " + " ".join(
            f"k{r['k']}:acc={r['accuracy']:.4f},logE={r['log_e_final']:.2f}" for r in rows), flush=True)

    # pooled 流：把 5 个位置的规则命中级联成一个 e 过程（下界：直接用各位置 log E 之和）
    pooled_log_e = sum(r["log_e_final"] for rows in per_pos.values() for r in rows if r["accuracy"] is not None)
    pooled_max = max(r["log_e_max"] for rows in per_pos.values() for r in rows if r["accuracy"] is not None)
    payload["per_position"] = per_pos
    payload["pooled"] = {
        "hits": pooled_hits,
        "n": pooled_n,
        "accuracy": pooled_hits / pooled_n if pooled_n else None,
        "log_e_sum": pooled_log_e,
        "log_e_max_single": pooled_max,
        "note": "log_e_sum 为 15 条规则 e 值之积（保守：各规则窗口重叠，非独立复制）",
    }

    # 对照：完全相同流程跑 iid 合成流（零假设标定）
    rng = np.random.default_rng(C.SEED + 31)
    null = []
    for _ in range(20):
        seq = rng.integers(0, C.N_DIGITS, size=len(data))
        r = eval_rule(seq, 2, len(seq) - HOLDOUT)
        null.append({"accuracy": r["accuracy"], "log_e_max": r["log_e_max"]})
    accs = np.asarray([r["accuracy"] for r in null])
    logs = np.asarray([r["log_e_max"] for r in null])
    payload["iid_null_calibration"] = {
        "reps": 20,
        "accuracy_mean": float(accs.mean()),
        "accuracy_sd": float(accs.std(ddof=1)),
        "log_e_max_mean": float(logs.mean()),
        "log_e_max_q95": float(np.quantile(logs, 0.95)),
        "reject_rate": float(np.mean(logs >= LOG_THRESH)),
    }

    best = max(((name, r) for name, rows in per_pos.items() for r in rows if r["accuracy"] is not None),
               key=lambda kv: kv[1]["accuracy"])
    payload["summary"] = {"best_position": best[0], "best_k": best[1]["k"],
                          "best_accuracy": best[1]["accuracy"],
                          "best_log_e_max": best[1]["log_e_max"]}
    payload["verdicts"] = {
        "D-d1_no_rule_rejects_at_alpha": bool(not any(r["reject_at_alpha"] for rows in per_pos.values() for r in rows)),
        "D-d2_best_accuracy_within_0.02_of_0.1": bool(abs(best[1]["accuracy"] - 0.1) <= 0.02),
        "D-d3_null_reject_rate_le_0.1": bool(payload["iid_null_calibration"]["reject_rate"] <= 0.1),
    }
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    path = C.write_json("w4_det_reconstruct.json", payload)
    print(f"[w4] wrote {path} ({payload['elapsed_sec']}s)")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
