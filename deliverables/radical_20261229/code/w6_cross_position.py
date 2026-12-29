"""W6 · 同期跨位「非线性」依赖检验（B9）。

上一轮只否证了跨位「线性」耦合（相关/卡方/单一线性映射）。本轮换成判别式模型：
用 LightGBM 多分类（10 类）在「同期已知 4 位 + 同期联合统计量 + 上期全部信息」上
预测某一位，若同期 5 位之间存在任意（含高阶交互）依赖，则 OOS 对数损失应显著优于
均匀基线 log(10)。

零假设校准（关键，避免把模型自身的过拟合/拟合噪声当成信号）：
  只随机置换目标位那一列（保持其余 4 位与边际不变），重建特征、重训、重算 OOS NLL。
  置换破坏了同期依赖，但保留了特征分布与模型容量 —— 得到 delta_nll 的真实零分布。

统计量统一为
    delta_nll = log(10) - mean_log_loss(真值)       (正值 = 优于均匀)
    z = (obs - mean(null)) / sd(null)
    perm_p = common.mc_pvalue(null_deltas, obs)     (上尾)

预注册判定（「无可检出的非线性跨位依赖」）：
    |z| < 2  且  perm_p > 0.05  → PASS
    （预注册在前，阈值不看结果调整；若 FAIL 则如实记录为「检出依赖」，不做事后改口。）

防泄漏：时间切分（前 5300 期训练 / 其余测试），不用测试集做早停或选择；
        特征不含目标位当期值；「上期」特征只取 t-1 期。
"""

from __future__ import annotations

import math
import time

import lightgbm as lgb
import numpy as np

import common as C

N_TRAIN = 5300
N_PERM = 20
TARGETS = ("ge", "wan")
LGB_PARAMS = dict(
    objective="multiclass",
    num_class=C.N_DIGITS,
    n_estimators=120,
    learning_rate=0.08,
    num_leaves=15,
    min_child_samples=40,
    n_jobs=1,
    verbose=-1,
    force_col_wise=True,
)


def _joint_stats(dig: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """对 (n,k) 的一组已知数字算「不使用目标位」的联合统计量。"""
    n, k = dig.shape
    s = dig.sum(axis=1)
    span = dig.max(axis=1) - dig.min(axis=1)
    even = (dig % 2 == 0).sum(axis=1)
    distinct = np.array([len(set(row)) for row in dig.tolist()], dtype=np.int64)
    gaps = np.diff(np.sort(dig, axis=1), axis=1)
    parity = ((dig % 2 == 0) * (1 << np.arange(k))).sum(axis=1)
    cols = [s, span, even, distinct, *[gaps[:, i] for i in range(gaps.shape[1])],
            s % 3, s % 5, parity]
    names = ["sum", "span", "n_even", "n_distinct"] + [
        f"gap{i}" for i in range(gaps.shape[1])
    ] + ["sum_mod3", "sum_mod5", "parity_bits"]
    return np.column_stack(cols).astype(np.float64), names


def build_design(digits: np.ndarray, target_idx: int) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """构造 (X, y, 特征名)。

    同期特征只用 target_idx 以外的 4 位；上期特征用 t-1 期 5 位 + 联合统计 + 期序。
    t=0 没有上期，用 -1 占位（仅 1 行，落在训练集）。
    """
    n = len(digits)
    known = [j for j in range(5) if j != target_idx]
    cur = digits[:, known].astype(np.int64)
    cols: list[np.ndarray] = []
    names: list[str] = []
    for c, j in enumerate(known):
        oh = np.zeros((n, C.N_DIGITS), dtype=np.float64)
        oh[np.arange(n), cur[:, c]] = 1.0
        cols.append(oh)
        names += [f"cur_{C.POSITIONS[j]}_{d}" for d in range(C.N_DIGITS)]
    st, st_names = _joint_stats(cur)
    cols.append(st)
    names += [f"cur_{nm}" for nm in st_names]

    prev = np.full((n, 5), -1.0)
    prev[1:] = digits[:-1].astype(np.float64)
    cols.append(prev)
    names += [f"prev_{p}" for p in C.POSITIONS]
    prev_valid = np.where((prev[:, 0] < 0)[:, None], 0.0, prev)
    pst, pst_names = _joint_stats(prev_valid.astype(np.int64))
    pst[0] = -1.0
    cols.append(np.column_stack([pst[:, 0], pst[:, 1], pst[:, 3]]))
    names += ["prev_sum", "prev_span", "prev_n_distinct"]
    idx = (np.arange(n, dtype=np.float64) / 10000.0)[:, None]
    cols.append(idx)
    names += ["draw_index_scaled"]

    X = np.column_stack(cols)
    y = digits[:, target_idx].astype(np.int64)
    return X, y, names


def fit_eval(X: np.ndarray, y: np.ndarray, seed: int) -> dict:
    """时间切分训练/测试，返回 OOS 准确率与真值平均对数损失（未做早停选择）。"""
    n = len(y)
    tr, te = np.arange(N_TRAIN), np.arange(N_TRAIN, n)
    model = lgb.LGBMClassifier(random_state=seed, **LGB_PARAMS)
    model.fit(X[tr], y[tr])
    proba = model.predict_proba(X[te])
    pred = proba.argmax(axis=1)
    yt = y[te]
    ll = -np.mean(np.log(np.clip(proba[np.arange(len(yt)), yt], 1e-12, None)))
    return {
        "oos_accuracy": float(np.mean(pred == yt)),
        "oos_mean_log_loss": float(ll),
        "n_train": int(len(tr)),
        "n_test": int(len(te)),
    }


def run_endpoint(digits: np.ndarray, target: str, seed: int) -> dict:
    ti = C.POSITIONS.index(target)
    X, y, names = build_design(digits, ti)
    obs = fit_eval(X, y, seed)
    delta_obs = math.log(C.N_DIGITS) - obs["oos_mean_log_loss"]

    rng = np.random.default_rng(seed)
    null: list[float] = []
    null_acc: list[float] = []
    for _ in range(N_PERM):
        perm = digits.copy()
        perm[:, ti] = rng.permutation(perm[:, ti])
        Xp, yp, _ = build_design(perm, ti)
        r = fit_eval(Xp, yp, seed)
        null.append(math.log(C.N_DIGITS) - r["oos_mean_log_loss"])
        null_acc.append(r["oos_accuracy"])
    null_arr = np.asarray(null, dtype=np.float64)
    mean, sd = float(null_arr.mean()), float(null_arr.std(ddof=1))
    z = (delta_obs - mean) / sd if sd > 0 else float("nan")
    p = C.mc_pvalue(null_arr, delta_obs)
    no_dependence = bool(abs(z) < 2.0 and p > 0.05)
    return {
        "n_features": int(X.shape[1]),
        "features": names,
        "n_train": obs["n_train"],
        "n_test": obs["n_test"],
        "oos_accuracy": round(obs["oos_accuracy"], 6),
        "uniform_accuracy": 0.1,
        "oos_mean_log_loss": round(obs["oos_mean_log_loss"], 6),
        "delta_nll_obs": round(delta_obs, 6),
        "null_mean": round(mean, 6),
        "null_sd": round(sd, 6),
        "null_nll_mean_log_loss": round(math.log(C.N_DIGITS) - mean, 6),
        "null_accuracy_mean": round(float(np.mean(null_acc)), 6),
        "null_accuracy_max": round(float(np.max(null_acc)), 6),
        "null_delta_nll": [round(v, 6) for v in null],
        "n_perm": N_PERM,
        "z": round(z, 6),
        "perm_p": round(p, 6),
        "verdict_no_detectable_nonlinear_dependence": "PASS" if no_dependence else "FAIL",
    }


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    digits = d.digits.astype(np.int64)
    payload: dict = {
        "workflow": "W6 nonlinear cross-position dependence (discriminative model + permutation null)",
        "env": C.dump_env(),
        "design": {
            "target_spec": "predict one position from the other 4 of the SAME draw + joint stats + previous draw (t-1)",
            "model": "LightGBM multiclass(10)",
            "params": {k: v for k, v in LGB_PARAMS.items()},
            "split": f"time split: first {N_TRAIN} train / rest test (no early stopping on test)",
            "split_actual": (
                f"n_train={N_TRAIN}, n_test=7823-{N_TRAIN}=2523 "
                "(任务书写的 2533 与总量 7823 不自洽：5300+2533=7833>7823，故测试集取剩余全部)"
            ),
            "null": f"permute only the target column (marginals & other positions untouched), {N_PERM} reps, refit",
            "statistic": "delta_nll = ln(10) - OOS mean log-loss of the true digit (positive = better than uniform)",
            "preregistered_bar": "PASS 'no detectable nonlinear cross-position dependence' iff |z|<2 AND perm_p>0.05",
            "note": "dependence direction is not preselected; |z| is used as the two-sided criterion",
        },
        "n_draws": len(d),
        "period_range": [d.period[0], d.period[-1]],
        "endpoints": {},
        "elapsed_sec": None,
    }

    summary = {}
    for i, target in enumerate(TARGETS):
        res = run_endpoint(digits, target, C.SEED + 100 + i)
        payload["endpoints"][target] = res
        summary[target] = {
            "delta_nll_obs": res["delta_nll_obs"],
            "null_mean": res["null_mean"],
            "null_sd": res["null_sd"],
            "z": res["z"],
            "perm_p": res["perm_p"],
            "oos_accuracy": res["oos_accuracy"],
            "verdict": res["verdict_no_detectable_nonlinear_dependence"],
        }
        print(f"[{target}] delta_nll={res['delta_nll_obs']} null={res['null_mean']}"
              f"±{res['null_sd']} z={res['z']} p={res['perm_p']}"
              f" acc={res['oos_accuracy']} -> {res['verdict_no_detectable_nonlinear_dependence']}",
              flush=True)

    payload["summary"] = summary
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("w6_cross_position.json", payload)
    print("W6 done", payload["elapsed_sec"], "sec")


if __name__ == "__main__":
    main()
