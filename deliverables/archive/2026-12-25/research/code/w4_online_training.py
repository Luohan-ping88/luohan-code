"""W4 · 训练策略：扩展窗在线多任务模型 vs 一阶马尔可夫收缩，样本外 e 值判定。

两个候选（都在 7794 期真实数据上做严格 walk-forward，无未来信息）：
M1  Markov-KT：用「上一期同位数字」的条件计数 + KT(1/2) 收缩预测下一期；
M2  Logit-1hot：以整期上一期 50 维 one-hot 为特征，5 个位置各自多项逻辑回归（多任务），
    每 500 期用扩展窗重训（固定随机种子）。

评价（与门控 v2 的 PREDICTION 主张口径一致）：
    ΔNLL_t = NLL_model,t − log 10（逐位置求和），S_n = Σ ΔNLL_t，
    e 值 = exp(−S_n)。S_n 越负证据越支持「有技能」；S_n 显著为正则是「伤害」。
另外做对抗式对照：把期序随机打乱后重跑（破坏任何时间依赖），比较 S_n 是否变化。

运行：
    /home/trae/venv-pl5/bin/python deliverables/radical_20261225/code/w4_online_training.py
"""

from __future__ import annotations

import csv
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

UNIFORM_NLL = math.log(10.0)
MIN_TRAIN = 2000
REFIT_EVERY = 500
LOG10 = math.log(10.0)


def walk_forward_markov(digits: np.ndarray) -> np.ndarray:
    """M1：一阶马尔可夫 + KT 收缩；返回每期 5 个位置的 NLL 之和（仅 MIN_TRAIN 之后计分）。"""
    n = len(digits)
    counts = np.zeros((10, 10, 5), dtype=np.float64)  # [prev][cur][pos]
    nll = np.full(n, np.nan)
    for t in range(1, n):
        prev = digits[t - 1]
        cur = digits[t]
        row = counts[prev, :, np.arange(5)]  # (5,10)
        q = (row[np.arange(5), cur] + 0.5) / (row.sum(axis=1) + 5.0)
        if t >= MIN_TRAIN:
            nll[t] = float(-np.sum(np.log(q)))
        for j in range(5):
            counts[prev[j], cur[j], j] += 1.0
    return nll


def _fit_logits(train_digits: np.ndarray):
    """M2：5 个位置的多项逻辑回归，特征为上一期整期 one-hot（共享特征、多任务）。"""
    from sklearn.linear_model import LogisticRegression

    X = np.zeros((len(train_digits) - 1, 50), dtype=np.float64)
    for k in range(5):
        X[np.arange(len(X)), k * 10 + train_digits[:-1, k]] = 1.0
    Y = train_digits[1:]
    models = []
    for j in range(5):
        clf = LogisticRegression(
            C=1.0, max_iter=500, solver="lbfgs", random_state=C.SEED
        )
        clf.fit(X, Y[:, j])
        models.append(clf)
    return models


def _predict_logits(models, prev_digit: np.ndarray) -> np.ndarray:
    x = np.zeros((1, 50), dtype=np.float64)
    for k in range(5):
        x[0, k * 10 + int(prev_digit[k])] = 1.0
    q = np.array([m.predict_proba(x)[0] for m in models])  # (5,10)
    return q


def walk_forward_logit(digits: np.ndarray) -> np.ndarray:
    n = len(digits)
    nll = np.full(n, np.nan)
    models = None
    for t in range(MIN_TRAIN, n):
        if models is None or (t - MIN_TRAIN) % REFIT_EVERY == 0:
            models = _fit_logits(digits[:t])
        q = _predict_logits(models, digits[t - 1])
        p = np.maximum(q[np.arange(5), digits[t]], 1e-12)
        nll[t] = float(-np.sum(np.log(p)))
    return nll


def summarize(nll: np.ndarray, name: str, alpha_pass: float = 0.01, alpha_harm: float = 0.05) -> dict:
    delta = nll - 5.0 * UNIFORM_NLL
    delta = delta[~np.isnan(delta)]
    n = len(delta)
    s = float(np.sum(delta))
    mean = float(np.mean(delta))
    sd = float(np.std(delta, ddof=1))
    se = sd / math.sqrt(n)
    log_e_main = -s
    log_e_harm = s
    return {
        "model": name,
        "n_oos": n,
        "sum_delta_nll": s,
        "mean_delta_nll": mean,
        "sd_delta_nll": sd,
        "ci95_mean": [mean - 1.959963984540054 * se, mean + 1.959963984540054 * se],
        "t_stat": mean / se,
        "log_e_main": log_e_main,
        "e_main": math.exp(min(log_e_main, 700)),
        "log_e_harm": log_e_harm,
        "e_harm": math.exp(min(log_e_harm, 700)),
        "verdict": (
            "PASS"
            if log_e_main >= math.log(1.0 / alpha_pass)
            else ("FAIL_HARM" if log_e_harm >= math.log(1.0 / alpha_harm) else "INCONCLUSIVE")
        ),
        "alpha_pass": alpha_pass,
        "alpha_harm": alpha_harm,
    }


def main() -> int:
    data = C.load_draws()
    digits = data.digits.astype(np.int64)
    print(f"[W4] n={len(data)} 期")

    nll_m1 = walk_forward_markov(digits)
    print("[W4] M1 done")
    nll_m2 = walk_forward_logit(digits)
    print("[W4] M2 done")

    # 对抗式对照：打乱期序，破坏任何时间依赖
    rng = np.random.default_rng(C.SEED)
    perm = rng.permutation(len(digits))
    shuffled = digits[perm]
    nll_m1_shuf = walk_forward_markov(shuffled)
    nll_m2_shuf = walk_forward_logit(shuffled)
    print("[W4] shuffled controls done")

    rows = [
        summarize(nll_m1, "M1_markov_kt"),
        summarize(nll_m2, "M2_logit_1hot"),
        summarize(nll_m1_shuf, "M1_shuffled_control"),
        summarize(nll_m2_shuf, "M2_shuffled_control"),
    ]
    payload = {
        "workstream": "W4_online_training",
        "env": C.dump_env(),
        "n": len(data),
        "protocol": {
            "min_train": MIN_TRAIN,
            "refit_every": REFIT_EVERY,
            "uniform_nll_per_position": UNIFORM_NLL,
            "shuffle_seed": C.SEED,
        },
        "results": rows,
        "conclusion": {
            "any_pass": any(r["verdict"] == "PASS" for r in rows[:2]),
            "any_harm_fail": any(r["verdict"] == "FAIL_HARM" for r in rows[:2]),
            "temporal_signal_evidence": False,
        },
    }
    C.write_json("w4_online_training.json", payload)

    csv_path = C.results_dir() / "w4_online_training.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "model",
                "n_oos",
                "sum_delta_nll",
                "mean_delta_nll",
                "ci95_low",
                "ci95_high",
                "t_stat",
                "log_e_main",
                "log_e_harm",
                "verdict",
            ]
        )
        for r in rows:
            w.writerow(
                [
                    r["model"],
                    r["n_oos"],
                    f"{r['sum_delta_nll']:.4f}",
                    f"{r['mean_delta_nll']:.6f}",
                    f"{r['ci95_mean'][0]:.6f}",
                    f"{r['ci95_mean'][1]:.6f}",
                    f"{r['t_stat']:.3f}",
                    f"{r['log_e_main']:.3f}",
                    f"{r['log_e_harm']:.3f}",
                    r["verdict"],
                ]
            )

    for r in rows:
        print(
            f"[W4] {r['model']}: mean ΔNLL={r['mean_delta_nll']:+.5f} "
            f"CI={r['ci95_mean'][0]:+.5f}..{r['ci95_mean'][1]:+.5f} "
            f"log e(harm)={r['log_e_harm']:.2f} -> {r['verdict']}"
        )
    print(f"[W4] 写出 {C.results_dir() / 'w4_online_training.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
