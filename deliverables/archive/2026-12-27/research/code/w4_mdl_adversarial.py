"""W4 · MDL/NML 充分统计量判据 + 对抗式验证（承路线图 B8）。

两个非传统验证对象：
1. 描述长度（MDL/KT 混合码长）：
   对每个阶 k=0..3，码长 L_k = -log P_KT^{(k)}(x^n) + penalty_k，
   penalty_k = (#contexts_k)·(m-1)/2·log n（BIC/MDL 惩罚）。
   命题 15（KT 码长的零假设标度）：iid 均匀下
       E[-log P_KT^{(0)}(x^n)] = n log m + ((m-1)/2) log n + O(1)
   可用 MC 零分布对真实数据码长做 z 检验（非概率型「不可压缩性」判据）。
2. 对抗式验证：训练梯度提升分类器区分「真实开奖序列」与「iid 均匀合成序列」，
   用 5 折交叉验证 AUC；以「合成 vs 合成」的 AUC 分布作零校准（置换检验），
   并用「前半段 vs 后半段」做漂移对抗检验。AUC≈0.5 即无可判别结构。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C

ORDERS = (0, 1, 2, 3)


def code_lengths(seq: np.ndarray, n_train: int | None = None) -> dict:
    """返回各阶 KT 混合负对数似然（自然对数）与 BIC 惩罚后 MDL 分数。"""
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    out = {}
    for k in ORDERS:
        ll = -C.context_kt_loglik(seq, k)
        n_ctx = 1 if k == 0 else min(10**k, n)
        penalty = n_ctx * 9 / 2.0 * math.log(n)
        out[f"k={k}"] = {
            "neg_log_lik_nats": round(ll, 4),
            "bic_penalty": round(penalty, 4),
            "mdl_score": round(ll + penalty, 4),
            "nll_per_draw": round(ll / n, 6),
        }
    best = min(out, key=lambda key: out[key]["mdl_score"])
    out["selected_order"] = best
    out["uniform_nll_per_draw"] = round(math.log(10), 6)
    return out


def holdout_nll(seq: np.ndarray, k: int, train_frac: float = 0.7) -> dict:
    """前 train_frac 训练 order-k KT，后段评估样本外 ΔNLL（相对均匀，负值=更好）。"""
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    cut = int(n * train_frac)
    train = seq[:cut]
    test = seq[cut:]
    counts: dict[tuple, np.ndarray] = {}
    # 训练段计数（含上下文）
    for t in range(k, cut):
        ctx = tuple(int(v) for v in train[t - k:t]) if k > 0 else ()
        cnt = counts.get(ctx)
        if cnt is None:
            cnt = np.zeros(10, dtype=np.float64)
            counts[ctx] = cnt
        cnt[int(train[t])] += 1.0
    # 测试段评估（用训练段统计，冻结）
    ll_model = 0.0
    ll_uniform = 0.0
    per_draw = []
    hist = list(train[-k:]) if k > 0 else []
    for x in test.tolist():
        ctx = tuple(hist[-k:]) if k > 0 else ()
        cnt = counts.get(ctx)
        q = 1.0 / 10.0 if cnt is None else (cnt[x] + 0.5) / (cnt.sum() + 5.0)
        ll_model += math.log(q)
        ll_uniform += math.log(1.0 / 10.0)
        per_draw.append(math.log(q) - math.log(1.0 / 10.0))
        if k > 0:
            hist.append(x)
            hist = hist[-k:]
    d = np.asarray(per_draw)
    n_test = len(d)
    mean = float(d.mean())
    se = float(d.std(ddof=1) / math.sqrt(n_test)) if n_test > 1 else 0.0
    return {
        "order": k,
        "n_test": n_test,
        "delta_nll_per_draw": round(mean, 6),
        "se": round(se, 6),
        "t_stat": round(mean / se, 4) if se > 0 else 0.0,
    }


def make_features(digits: np.ndarray, window: int = 4) -> np.ndarray:
    """对抗验证特征：每个位置滞后 1..window 的 one-hot（10 维）。"""
    n = len(digits)
    feats = []
    for j in range(digits.shape[1]):
        col = digits[:, j].astype(np.int64)
        for lag in range(1, window + 1):
            oh = np.zeros((n, 10), dtype=np.float32)
            idx = np.arange(n - lag)
            oh[idx + lag, col[idx]] = 1.0
            # lag 越界处填 0
            feats.append(oh)
    return np.concatenate(feats, axis=1)


def adversarial_auc(real: np.ndarray, synth: np.ndarray, seed: int) -> dict:
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import StratifiedKFold
    import lightgbm as lgb

    n = min(len(real), len(synth))
    # 丢弃前 4 行（滞后特征缺省）
    Xr = make_features(real[-n:])[4:]
    Xs = make_features(synth[-n:])[4:]
    X = np.vstack([Xr, Xs])
    y = np.concatenate([np.ones(len(Xr)), np.zeros(len(Xs))])
    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    oof = np.zeros(len(y))
    for tr, te in skf.split(X, y):
        clf = lgb.LGBMClassifier(
            n_estimators=120,
            learning_rate=0.05,
            num_leaves=15,
            min_child_samples=20,
            subsample=0.8,
            colsample_bytree=0.8,
            random_state=seed,
            verbose=-1,
        )
        clf.fit(X[tr], y[tr])
        oof[te] = clf.predict_proba(X[te])[:, 1]
    auc = float(roc_auc_score(y, oof))
    return {"auc": round(auc, 4), "n_real": int(len(Xr)), "n_synth": int(len(Xs))}


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    n = len(d)
    payload: dict = {
        "workflow": "W4 MDL/KT code-length + adversarial validation (B8)",
        "env": C.dump_env(),
        "n_draws": n,
        "period_range": [d.period[0], d.period[-1]],
    }

    # 1) 真实数据：各位置码长/MDL 选择 + 样本外 ΔNLL
    real: dict = {}
    for j, pos in enumerate(C.POSITIONS):
        seq = d.digits[:, j].astype(np.int64)
        real[pos] = {
            "code_lengths": code_lengths(seq),
            "holdout": [holdout_nll(seq, k) for k in ORDERS],
        }
    payload["real"] = real

    # 2) 零分布：iid 均匀（n=len(d)）下 k=0 码长与 MDL 选阶
    rng = np.random.default_rng(C.SEED + 51)
    B = 60
    null_nll0 = []
    null_sel = {f"k={k}": 0 for k in ORDERS}
    for _ in range(B):
        sim = rng.integers(0, 10, size=n)
        cl = code_lengths(sim)
        null_nll0.append(cl["k=0"]["neg_log_lik_nats"])
        null_sel[cl["selected_order"]] += 1
    null_nll0 = np.asarray(null_nll0)
    payload["null_code_length"] = {
        "reps": B,
        "k0_neg_log_lik_mean": round(float(null_nll0.mean()), 3),
        "k0_neg_log_lik_sd": round(float(null_nll0.std(ddof=1)), 3),
        "mdl_selected_order_counts": null_sel,
    }
    for j, pos in enumerate(C.POSITIONS):
        obs = real[pos]["code_lengths"]["k=0"]["neg_log_lik_nats"]
        z = (obs - float(null_nll0.mean())) / float(null_nll0.std(ddof=1))
        real[pos]["k0_neg_log_lik_z_vs_iid"] = round(float(z), 3)
    payload["real"] = real

    # 3) 对抗式验证：真实 vs iid 合成（每位置一维流 + 整期 5 位置联合）
    rng = np.random.default_rng(C.SEED + 52)
    synth = rng.integers(0, 10, size=(n, 5)).astype(np.int8)
    adv = {}
    for j, pos in enumerate(C.POSITIONS):
        adv[pos] = adversarial_auc(d.digits[:, j:j + 1], synth[:, j:j + 1], C.SEED + 60 + j)
    adv["joint_5pos"] = adversarial_auc(d.digits, synth, C.SEED + 70)
    payload["adversarial"] = adv

    # 4) 零校准：合成 vs 合成 5 次（同流程，应 AUC≈0.5）
    rng = np.random.default_rng(C.SEED + 53)
    null_aucs = []
    for r in range(5):
        s1 = rng.integers(0, 10, size=(n, 5)).astype(np.int8)
        s2 = rng.integers(0, 10, size=(n, 5)).astype(np.int8)
        null_aucs.append(adversarial_auc(s1, s2, C.SEED + 80 + r)["auc"])
    payload["adversarial_null"] = {
        "aucs": null_aucs,
        "mean": round(float(np.mean(null_aucs)), 4),
        "sd": round(float(np.std(null_aucs, ddof=1)), 4),
        "max": round(float(np.max(null_aucs)), 4),
    }

    # 5) 漂移对抗：前半 vs 后半（真实数据内部）
    half = n // 2
    payload["drift_adversarial"] = adversarial_auc(d.digits[:half], d.digits[half:], C.SEED + 90)

    # 6) 事前登记预言（路线图 B8）：MDL 选出的阶数（各位置均为 k=0）在样本外无显著正增益
    #    注意：对均匀真值，任何非均匀 q 的 E_uniform[log q] ≤ log(1/10)（Jensen 负偏），
    #    所以「增益」应看正方向显著；负值只是过拟合/尖峰预测的必然代价。
    sel = [real[pos]["code_lengths"]["selected_order"] for pos in C.POSITIONS]
    sel_t = []
    for pos in C.POSITIONS:
        k_sel = int(real[pos]["code_lengths"]["selected_order"].split("=")[1])
        sel_t.append(real[pos]["holdout"][k_sel]["t_stat"])
    payload["preregistered_B8"] = {
        "prediction": "MDL-selected order (k=0) shows no significant positive OOS gain (t <= 2)",
        "selected_orders": sel,
        "selected_holdout_t": sel_t,
        "max_t": max(sel_t),
        "jensen_note": "均匀真值下 E[log q(X)] ≤ log(1/10)，ΔNLL 的负值表示比均匀更差，不是增益",
        "verdict": "CONFIRMED" if max(sel_t) <= 2.0 else "REFUTED",
    }
    payload["elapsed_s"] = round(time.time() - t0, 2)
    C.write_json("w4_mdl_adversarial.json", payload)
    print(f"[W4] done in {payload['elapsed_s']}s")
    print("[W4] adversarial:", adv)
    print("[W4] adversarial_null:", payload["adversarial_null"])
    print("[W4] drift:", payload["drift_adversarial"])
    print("[W4] prereg:", payload["preregistered_B8"])


if __name__ == "__main__":
    main()
