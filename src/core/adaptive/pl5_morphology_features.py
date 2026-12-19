"""
排列五形态特征组（PL5 Morphology Features）

背景
----
第七轮（2026-11-30）用户要求：依据排列五开奖的**特殊性形态模式**，自主深入解析
模型与特征应用，对模型和特征**大胆做增减**。本轮审计确认 `pl5_basic_patterns`
已覆盖 奇偶 / 大小 / 质合 / 同位重复 / 号内相邻 / 和值 / 跨度，但排列五经典形态
中仍有若干**缺失**项，本模块把它们工程化为可训练候选特征组：

  1) 012 路（digit mod 3）：逐位路数(0/1/2) + 全号 0/1/2 路计数 + 滚动均值；
  2) 和尾（和值 mod 10）：和尾值、和尾奇偶 + 滚动均值；
  3) 对子/组三形态：5 位数中重复数字的对数(pair_count)、是否有对子、最大频次；
  4) 升降凸凹形态：万→个序列的 升/降/凹(单谷)/凸(单峰)/平/无序 六态 one-hot + 滚动；
  5) 跨期重号：当期 5 位与上期 5 位的重合数字个数（仅用上期，无泄漏）+ 滚动；
  6) AC 值：两两绝对差值的不同值个数 − 4（排列五 AC∈[0,6]）+ 滚动。

与 pl5_basic_patterns 的关系：本模块**不重复**已有的奇偶/大小/质合/和值/跨度/相邻，
专注补全缺失形态，两者可叠加使用（decorrelate 会去冗余）。

时序正确性（无泄漏）
--------------------
所有特征在第 i 期只用 ≤ i 期信息：route/和尾/对子/形态/AC 基于 D_i；跨期重号基于
D_i 与 D_{i-1}（滞后）；滚动窗口仅含当前及之前。X[i]→y[i+1] 严格因果。

判定纪律（三门）
----------------
特征作为模型输入是否有价值，须同时通过：
  (FDR)   逐位 top-8 命中率对 0.80(i.i.d. 基线) 做二项检验 → FDR-BH 控制假阳性；
  (置换)  top-1 命中率做标签置换检验（B=500），排除"命中是偶然"；
  (OOS)   模型 top-k 命中率 > 朴素频率基线（walk-forward，零泄漏）。
三门全过才算 edge_detected=True；否则默认关闭，绝不强行塞进生产。
"""

import json
import os
import warnings
from typing import Any

import numpy as np
import pandas as pd

from src.core.utils.logger import get_logger

warnings.filterwarnings("ignore")

logger = get_logger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
SHORT, MEDIUM, LONG = 30, 150, 500
# 升降凸凹六态编码
SHAPE_CODES = ["asc", "desc", "concave", "convex", "flat", "mixed"]


def _load_history(path: str = "data/raw/pl5_history.txt") -> dict[int, dict[str, int]]:
    """解析 pl5_history.txt -> {period: {pos: digit}}。优先复用 signal_gate。

    走 gate_api 而非直连 signal_gate：后者扇入有上限（gate_api 单点收口），
    直连会让扇入 +1 触发 test_gate_api_surface 的 fan-in 门禁。
    """
    try:
        from src.core.adaptive.gate_api import _load_history as _sg_load

        if path == "data/raw/pl5_history.txt":
            return _sg_load()
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[pl5_morphology] 复用 signal_gate 加载失败: {e!r}")
    history: dict[int, dict[str, int]] = {}
    if not os.path.exists(path):
        return history
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                period = int(parts[0])
                digits = [int(parts[2 + i]) for i in range(5)]
                history[period] = {POSITIONS[i]: digits[i] for i in range(5)}
            except Exception:
                continue
    return history


def _digit_matrix(history: dict[int, dict[str, int]]) -> tuple[list[int], np.ndarray]:
    periods = sorted(history.keys())
    n = len(periods)
    D = np.zeros((n, 5), dtype="int64")
    for i, p in enumerate(periods):
        for j, pos in enumerate(POSITIONS):
            D[i, j] = history[p][pos]
    return periods, D


def _rolling(cols: dict[str, np.ndarray], name: str, arr: np.ndarray, periods: list[int]) -> None:
    """写入原值 + 短/中/长滚动均值（min_periods=窗口，前若干行为 NaN，无泄漏）。

    结果先收集进 dict，由调用方一次性建表 —— 逐列 ``df[c] = ...`` 会让宽表
    反复 realloc（pandas 实测 PerformanceWarning: highly fragmented），
    在 ~160 列规模上成为特征工程的热点开销。
    """
    vals = arr.astype("float64")
    cols[name] = vals
    ser = pd.Series(vals, index=periods)
    for w in (SHORT, MEDIUM, LONG):
        cols[f"{name}_r{w}"] = ser.rolling(w, min_periods=w).mean().to_numpy()


def build_morphology_feature_matrix(
    history: dict[int, dict[str, int]],
) -> pd.DataFrame:
    """构造【全量行】形态特征矩阵，行 i = 由 ≤ period_i 信息算出的特征。

    最后一行特征在 period_i 时刻已可得（跨期重号仅用 D_{i-1}），故保留末行供预测下一期。
    """
    periods, D = _digit_matrix(history)
    n = len(periods)
    cols: dict[str, np.ndarray] = {}

    # ── 1) 012 路：逐位路数 + 全号各路计数 ──
    route = D % 3  # (n,5)
    for j, pos in enumerate(POSITIONS):
        r = route[:, j]
        _rolling(cols, f"{pos}_route012", r, periods)
        for v in (0, 1, 2):
            _rolling(cols, f"{pos}_r{v}", (r == v).astype("int64"), periods)
    cnt0 = (route == 0).sum(axis=1)
    cnt1 = (route == 1).sum(axis=1)
    cnt2 = (route == 2).sum(axis=1)
    _rolling(cols, "agg_route0_cnt", cnt0, periods)
    _rolling(cols, "agg_route1_cnt", cnt1, periods)
    _rolling(cols, "agg_route2_cnt", cnt2, periods)
    _rolling(cols, "agg_route_max_cnt", np.maximum.reduce([cnt0, cnt1, cnt2]), periods)

    # ── 2) 和尾 ──
    sum_digits = D.sum(axis=1)
    sum_tail = sum_digits % 10
    _rolling(cols, "agg_sum_tail", sum_tail, periods)
    _rolling(cols, "agg_sum_tail_odd", sum_tail % 2, periods)

    # ── 3) 对子/组三形态 ──
    pair_count = np.zeros(n, dtype="int64")
    max_freq = np.zeros(n, dtype="int64")
    for i in range(n):
        vals, cnts = np.unique(D[i], return_counts=True)
        pair_count[i] = int((cnts >= 2).sum())
        max_freq[i] = int(cnts.max())
    _rolling(cols, "agg_pair_count", pair_count, periods)
    _rolling(cols, "agg_has_pair", (pair_count >= 1).astype("int64"), periods)
    _rolling(cols, "agg_max_freq", max_freq, periods)

    # ── 4) 升降凸凹形态（六态 one-hot）──
    diffs = D[:, 1:] - D[:, :-1]  # (n,4) 相邻位差
    shape = np.full(n, "mixed", dtype=object)
    for i in range(n):
        d = diffs[i]
        pos = (d > 0).astype("int64")
        neg = (d < 0).astype("int64")
        if pos.sum() == 4:
            shape[i] = "asc"
        elif neg.sum() == 4:
            shape[i] = "desc"
        elif (d == 0).all():
            shape[i] = "flat"
        else:
            # 检测单峰(凸): +…+ −…−；单谷(凹): −…− +…+
            sign = np.sign(d)
            nonzero = sign[sign != 0]
            is_convex = False
            is_concave = False
            if len(nonzero) >= 2:
                # 凸：第一个非零为正，最后一个非零为负，且中间无再次翻正
                runs = nonzero[np.where(np.diff(nonzero) != 0)[0] + 1]
                if nonzero[0] > 0 and nonzero[-1] < 0 and len(runs) == 1:
                    is_convex = True
                elif nonzero[0] < 0 and nonzero[-1] > 0 and len(runs) == 1:
                    is_concave = True
            if is_convex:
                shape[i] = "convex"
            elif is_concave:
                shape[i] = "concave"
            else:
                shape[i] = "mixed"
    for code in SHAPE_CODES:
        _rolling(cols, f"shape_{code}", (shape == code).astype("int64"), periods)

    # ── 5) 跨期重号（仅用 D_{i-1}，无泄漏）──
    if n >= 2:
        repeat_prev = np.zeros(n, dtype="int64")
        for i in range(1, n):
            repeat_prev[i] = int(len(set(D[i].tolist()) & set(D[i - 1].tolist())))
        # 第 0 期无上期，置 NaN（与滚动缺失一致，不强行填 0 避免偏斜）
        _rolling(cols, "agg_repeat_prev", repeat_prev, periods)
        cols["agg_repeat_prev"][0] = np.nan

    # ── 6) AC 值：两两绝对差的不同值个数 − 4 ──
    ac = np.zeros(n, dtype="int64")
    for i in range(n):
        diffs_set = set()
        for a in range(5):
            for b in range(a + 1, 5):
                diffs_set.add(abs(int(D[i, a]) - int(D[i, b])))
        ac[i] = len(diffs_set) - 4
    _rolling(cols, "agg_ac", ac, periods)

    return pd.DataFrame(cols, index=periods)


def build_morphology_feature_frame(
    history: dict[int, dict[str, int]],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回 (X_features, Y_next)，X[i] 仅含 ≤ period_i 信息，Y_next[i] = period_{i+1}。"""
    periods, _ = _digit_matrix(history)
    n = len(periods)
    D = np.zeros((n, 5), dtype="int64")
    for i, p in enumerate(periods):
        for j, pos in enumerate(POSITIONS):
            D[i, j] = history[p][pos]

    feat = build_morphology_feature_matrix(history)
    Y = pd.DataFrame(index=periods[:-1])
    for j, pos in enumerate(POSITIONS):
        Y[f"y_{pos}"] = D[1:, j]
    X = feat.iloc[:-1].copy().reset_index().rename(columns={"index": "period"})
    Y = Y.reset_index(drop=True)
    return X, Y


def add_pl5_morphology_features(df: pd.DataFrame) -> pd.DataFrame:
    """供 FeatureEngineer._compute_feature_group 调用的适配器。

    输入须含 wan/qian/bai/shi/ge；行 i = 由 ≤ 行 i 信息算出的特征（严格因果）。
    任何异常 fail-open 返回原 df 副本。
    """
    required = set(POSITIONS)
    if not required.issubset(set(df.columns)):
        logger.warning("[pl5_morphology] 缺少数字列，跳过形态特征")
        return df.copy()
    try:
        n = len(df)
        history: dict[int, dict[str, int]] = {}
        for i in range(n):
            row = df.iloc[i]
            history[i] = {pos: int(row[pos]) for pos in POSITIONS}
        feat = build_morphology_feature_matrix(history)
        out = df.copy()
        if len(feat) != n:
            logger.warning(
                f"[pl5_morphology] 特征行 {len(feat)} != df 行 {n}，按前 {min(len(feat), n)} 对齐"
            )
            m = min(len(feat), n)
            for c in feat.columns:
                aligned = np.full(n, np.nan, dtype="float64")
                aligned[:m] = feat[c].values[:m]
                out[c] = aligned
            return out
        # 一次性 concat 合并（~160 列）；逐列 `out[c] = ...` 会触发 pandas
        # highly-fragmented 告警并带来 O(列数²) 的 realloc 开销。
        # 仅在无重名列时走 concat，保证与「逐列覆盖」完全相同的列顺序/取值语义。
        if any(c in out.columns for c in feat.columns):
            for c in feat.columns:
                out[c] = feat[c].to_numpy()
            return out
        feat.index = out.index
        return pd.concat([out, feat], axis=1)
    except Exception as e:  # 边界统一捕获全部异常（fail-open）
        logger.warning(f"[pl5_morphology] 形态特征计算失败，降级返回原 df: {e!r}")
        return df.copy()


def _permutation_top1_p(
    observed_rate: float, model_topk_idx: list[np.ndarray], yte_list: list[np.ndarray],
    B: int = 500, seed: int = 20261130,
) -> float:
    """top-1 标签置换检验：固定模型预测排序，置换测试标签，得到零分布。"""
    rng = np.random.RandomState(seed)
    total = 0
    hits_obs = 0
    for idx, yte in zip(model_topk_idx, yte_list):
        total += len(yte)
        hits_obs += int(np.sum(yte == idx[:, 0]))
    if total == 0:
        return 1.0
    obs = hits_obs / total
    # 合并所有 (pred_argmax, label) 对后置换标签，单侧 p = Pr(null >= obs)
    all_pred = np.concatenate([idx[:, 0] for idx in model_topk_idx])
    all_y = np.concatenate(yte_list)
    cnt = 0
    for _ in range(B):
        perm = rng.permutation(all_y)
        if np.sum(perm == all_pred) / total >= obs:
            cnt += 1
    return (cnt + 1) / (B + 1)


def run_morphology_oos_experiment(
    history: dict[int, dict[str, int]] | None = None,
    warmup: int = 800,
    step: int = 150,
    block: int = 150,
    top_k: int = 8,
    max_train: int = 2500,
    seed: int = 20261130,
    perm_B: int = 500,
) -> dict[str, Any]:
    """walk-forward 三门 OOS 实验：形态特征训练 LightGBM 预测逐位数字。

    三门：(1) top-8 对 0.80 FDR-BH；(2) top-1 标签置换；(3) 模型 > 朴素频率基线。
    edge_detected 仅当三门全过。
    """
    if history is None:
        history = _load_history()

    X, Y = build_morphology_feature_frame(history)
    feat_cols = [c for c in X.columns if c != "period"]
    Xv = X[feat_cols].values.astype("float64")
    # 填训练期 NaN（滚动缺失头部）为列中位数——仅用训练窗统计，无泄漏
    n_rows = len(Xv)

    try:
        from lightgbm import LGBMClassifier

        HAVE_LGBM = True
    except Exception:
        HAVE_LGBM = False

    np.random.RandomState(seed)

    origins = list(range(warmup, n_rows - block, step)) or [warmup]

    model_hits_k = {p: {k: [] for k in (1, 3, 5, 8)} for p in POSITIONS}
    naive_hits_k = {p: {k: [] for k in (1, 3, 5, 8)} for p in POSITIONS}
    all_n = {p: 0 for p in POSITIONS}
    # 收集 top-1 预测用于置换检验
    model_top1_pred: dict[str, list[np.ndarray]] = {p: [] for p in POSITIONS}
    model_yte: dict[str, list[np.ndarray]] = {p: [] for p in POSITIONS}

    for o in origins:
        if o + block > n_rows:
            break
        tr_end = o
        te_start, te_end = o, min(o + block, n_rows)
        tr_start = max(0, tr_end - max_train)
        Xtr, Xte = Xv[tr_start:tr_end].copy(), Xv[te_start:te_end].copy()
        if (tr_end - tr_start) < warmup or len(Xte) < 5:
            continue
        # 仅用训练窗列中位数填补（无泄漏）
        med = np.nanmedian(Xtr, axis=0)
        med = np.where(np.isnan(med), 0.0, med)
        Xtr = np.where(np.isnan(Xtr), med, Xtr)
        Xte = np.where(np.isnan(Xte), med, Xte)

        for j, pos in enumerate(POSITIONS):
            ytr = Y[f"y_{pos}"].values[tr_start:tr_end].astype(int)
            yte = Y[f"y_{pos}"].values[te_start:te_end].astype(int)
            all_n[pos] += len(yte)
            # 朴素频率基线（训练窗最常 top-k）
            vals, cnts = np.unique(ytr, return_counts=True)
            order = vals[np.argsort(-cnts)]
            for k in (1, 3, 5, 8):
                topk = order[:k]
                naive_hits_k[pos][k].append(int(np.isin(yte, topk).sum()))
            if HAVE_LGBM:
                try:
                    clf = LGBMClassifier(
                        n_estimators=120, num_leaves=15, learning_rate=0.05,
                        min_child_samples=30, subsample=0.9, colsample_bytree=0.9,
                        n_jobs=1, random_state=seed, verbosity=-1,
                    )
                    clf.fit(Xtr, ytr)
                    proba = clf.predict_proba(Xte)
                    classes = clf.classes_
                    # 对齐到 0..9 全类
                    full = np.full((len(yte), 10), 1e-9)
                    for ci, c in enumerate(classes):
                        full[:, c] = proba[:, ci]
                    topk_idx = np.argsort(-full, axis=1)
                    for k in (1, 3, 5, 8):
                        mh = int(np.array([yte[s] in topk_idx[s, :k] for s in range(len(yte))]).sum())
                        model_hits_k[pos][k].append(mh)
                    model_top1_pred[pos].append(topk_idx)
                    model_yte[pos].append(yte)
                except Exception as e:
                    logger.warning(f"[pl5_morphology] 位置 {pos} 训练失败: {e}")
                    for k in (1, 3, 5, 8):
                        model_hits_k[pos][k].append(0)
            else:
                for k in (1, 3, 5, 8):
                    model_hits_k[pos][k].append(0)

    from src.core.evaluation.walkforward_evaluator import binomial_two_sided_p, fdr_bh

    results = {
        "have_lgbm": HAVE_LGBM, "top_k": top_k, "n_origins": len(origins),
        "per_position": {}, "edge_detected": False, "gates": {},
    }
    pvals_top8 = []
    top1_pooled_obs = 0.0
    top1_pooled_n = 0
    for pos in POSITIONS:
        nn = all_n[pos]
        per = {"n": nn}
        for k in (1, 3, 5, 8):
            mh = int(np.sum(model_hits_k[pos][k]))
            nh = int(np.sum(naive_hits_k[pos][k]))
            mr = mh / nn if nn else 0.0
            nr = nh / nn if nn else 0.0
            per[f"model_top{k}"] = round(mr, 4)
            per[f"naive_top{k}"] = round(nr, 4)
            per[f"excess_top{k}_vs_naive"] = round(mr - nr, 4)
            if k == 1:
                top1_pooled_obs += mh
                top1_pooled_n += nn
        p8 = binomial_two_sided_p(int(np.sum(model_hits_k[pos][8])), nn, 0.80) if nn else 1.0
        per["p_top8_vs_080"] = round(float(p8), 6)
        pvals_top8.append(p8)
        results["per_position"][pos] = per

    rej, adj = fdr_bh(np.array(pvals_top8))
    for j, pos in enumerate(POSITIONS):
        results["per_position"][pos]["fdr_top8_reject"] = bool(rej[j])
        results["per_position"][pos]["fdr_top8_adj_p"] = round(float(adj[j]), 6)

    # 置换检验：top-1 逐位
    perm_p = {}
    for pos in POSITIONS:
        if model_top1_pred[pos]:
            pp = _permutation_top1_p(0.0, model_top1_pred[pos], model_yte[pos], B=perm_B, seed=seed)
        else:
            pp = 1.0
        perm_p[pos] = pp
        results["per_position"][pos]["perm_top1_p"] = round(float(pp), 6)

    # 汇总三门判定
    any_fdr = bool(np.any(rej))
    any_perm = any(p < 0.01 for p in perm_p.values())
    # OOS lift：模型 top-8 均值 > 朴素 top-8 均值 且 > 0.80
    mean_model_top8 = float(np.mean([results["per_position"][p]["model_top8"] for p in POSITIONS]))
    mean_naive_top8 = float(np.mean([results["per_position"][p]["naive_top8"] for p in POSITIONS]))
    oos_lift = mean_model_top8 > mean_naive_top8 and mean_model_top8 > 0.80

    results["gates"] = {
        "fdr_top8_any_reject": any_fdr,
        "permutation_top1_any_pass": any_perm,
        "oos_lift_top8": bool(oos_lift),
        "mean_model_top8": round(mean_model_top8, 4),
        "mean_naive_top8": round(mean_naive_top8, 4),
        "top1_pooled_rate": round(top1_pooled_obs / top1_pooled_n, 4) if top1_pooled_n else 0.0,
    }
    results["edge_detected"] = bool(any_fdr and any_perm and oos_lift)
    results["mean_model_top1"] = round(
        float(np.mean([results["per_position"][p]["model_top1"] for p in POSITIONS])), 4
    )
    return results


def main():
    os.makedirs("models", exist_ok=True)
    history = _load_history()
    res = run_morphology_oos_experiment(history=history)
    state_path = os.path.join("models", "pl5_morphology_features_oos_state.json")
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, ensure_ascii=False)
    print("=== PL5 形态特征 walk-forward 三门 OOS 实验 ===")
    print(f"LightGBM 可用: {res['have_lgbm']}  折数: {res['n_origins']}  top_k: {res['top_k']}")
    g = res["gates"]
    print(
        f"mean model top8={g['mean_model_top8']}  naive top8={g['mean_naive_top8']}  "
        f"top1 pooled={g['top1_pooled_rate']}"
    )
    print(
        f"GATES: FDR_top8={g['fdr_top8_any_reject']}  perm_top1={g['permutation_top1_any_pass']}  "
        f"oos_lift={g['oos_lift_top8']}  => EDGE_DETECTED={res['edge_detected']}"
    )
    for pos in POSITIONS:
        d = res["per_position"][pos]
        print(
            f"  {pos}: n={d['n']} top1={d['model_top1']}(n{d['naive_top1']}) "
            f"top8={d['model_top8']}(n{d['naive_top8']}) p8={d['p_top8_vs_080']} "
            f"FDR={d['fdr_top8_reject']} perm={d['perm_top1_p']}"
        )
    print(f"状态已落盘: {state_path}")


if __name__ == "__main__":
    main()
