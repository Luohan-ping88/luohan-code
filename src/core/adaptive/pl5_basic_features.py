"""
排列五基本模式特征组（PL5 Basic Pattern Features）

设计目标
--------
用户指出：奇偶 / 大小 / 连号(相邻) / 重复号 / 质合 是排列五**最底层**的数字结构特征，
系统必须在这些基本特征中学到可用信号。此前 `pl5_pattern_horizon` 只测了"这些特征是否
*边际自我复现*"（一种朴素假设），结论 BELOW_GATE 仅说明"不能靠裸 p 值启用"，**并不证明**
"这些特征作为机器学习模型的*输入*没有价值"。

本模块把五类基本特征工程化为**可训练的特征组**：
  1) 逐位(万/千/百/十/个) 5 个指示：奇偶、大小(0-4 小 / 5-9 大)、质合(2,3,5,7)、
     重复(同位 == 上期同位)、相邻(同位与上期同位差 == 1)；
  2) 每个指示的 短(30) / 中(150) / 长(500) 滚动均值 —— 刻画"当前处于何种基本模式状态"；
  3) 全号聚合：奇计数、大计数、质计数、跨度、和值、是否存在重复、内相邻计数(号内相邻位差1)；
     及其滚动均值；
  4) 少量交互(奇偶×大小 逐位)。

时序正确性（无泄漏）
--------------------
特征在第 i 期只用 ≤ i 期信息（重复/相邻基于 d_i 与 d_{i-1}，聚合基于 d_i）；
目标 y[i] = 第 i+1 期逐位数字。因此 X[i] → y[i] 严格因果，预测 X[-1] → 下一期。

判定纪律
--------
这些特征作为*模型输入*是否有用，须用 **walk-forward OOS 命中率** 检验：若模型用基本特征
能将逐位 top-8 命中率稳定推过 0.80(i.i.d. 检验基线) 且经 FDR + 置换门，才算真信号；
否则"无增益"，保持默认关闭，绝不强行塞进生产。
"""

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import os
import warnings
from typing import Any

import numpy as np
import pandas as pd

from src.core.utils.logger import get_logger

warnings.filterwarnings("ignore")

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
SHORT, MEDIUM, LONG = 30, 150, 500
PRIMES = {2, 3, 5, 7}


# ============================================================
# 1) 历史加载（复用 signal_gate 的解析，避免重复实现）
# ============================================================
def _load_history(path: str = "data/raw/pl5_history.txt") -> dict[int, dict[str, int]]:
    """解析 pl5_history.txt -> {period: {pos: digit}}。优先复用 signal_gate 实现。"""
    try:
        from src.core.adaptive.signal_gate import _load_history as _sg_load

        if path == "data/raw/pl5_history.txt":
            return _sg_load()
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[pl5_basic_features.py:L61] 静默异常已留痕: {e!r}")
    history: dict[int, dict[str, int]] = {}
    if not os.path.exists(path):
        return history
    # 真实格式: 期号 日期 万 千 百 十 个 (空格分隔)
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                period = int(parts[0])
                digits = [int(parts[2 + i]) for i in range(5)]
                if len(digits) >= 5:
                    history[period] = {POSITIONS[i]: digits[i] for i in range(5)}
            except Exception:
                logger.warning('[silent-except] src/core/adaptive/pl5_basic_features.py:L76 in _load_history: Exception 异常被静默吞掉，已留痕', exc_info=True)
                continue
    return history


# ============================================================
# 2) 基本特征构造（向量化，基于数字矩阵）
# ============================================================
def build_basic_feature_matrix(
    history: dict[int, dict[str, int]],
) -> pd.DataFrame:
    """构造【全量行】基本模式特征矩阵，行 i = 由 ≤ period_i 的信息算出的特征。

    与 build_basic_feature_frame 的区别：本函数**不丢弃最后一行**，
    因为行 i 的特征在 period_i 时刻已完全可得（滚动窗口仅含当前及之前、
    rep/cons 用 prev 滞后比较）——最后一行的特征正是预测下一期所需要的。

    供 FeatureEngineerV9 适配器使用（特征工程侧约定：行 i = period_i 可用特征）。
    训练侧的 X[i]→y[i+1] 对齐由 build_basic_feature_frame 负责（丢弃最后一行）。
    """
    periods = sorted(history.keys())
    n = len(periods)
    # 数字矩阵 (n, 5)
    D = np.zeros((n, 5), dtype="int64")
    for i, p in enumerate(periods):
        for j, pos in enumerate(POSITIONS):
            D[i, j] = history[p][pos]

    df_base = pd.DataFrame(index=periods)

    # ---- 逐位指示 ----
    odd = (D % 2).astype("float64")  # 奇=1
    big = (D >= 5).astype("float64")  # 大(5-9)=1
    prime = np.isin(D, list(PRIMES)).astype("float64")
    prev = np.roll(D, 1, axis=0)
    prev[0, :] = -1
    rep = (D == prev).astype("float64")  # 同位重复
    consec = (np.abs(D - prev) == 1).astype("float64")  # 同位相邻(差1)

    indicators = {"odd": odd, "big": big, "prime": prime, "rep": rep, "cons": consec}
    for j, pos in enumerate(POSITIONS):
        for name, mat in indicators.items():
            s = mat[:, j]
            df_base[f"{pos}_{name}"] = s
            # 滚动均值（短/中/长）—— 刻画该基本模式的"状态/regime"
            ser = pd.Series(s, index=periods)
            df_base[f"{pos}_{name}_r{SHORT}"] = ser.rolling(SHORT, min_periods=SHORT).mean().values
            df_base[f"{pos}_{name}_r{MEDIUM}"] = (
                ser.rolling(MEDIUM, min_periods=MEDIUM).mean().values
            )
            df_base[f"{pos}_{name}_r{LONG}"] = ser.rolling(LONG, min_periods=LONG).mean().values
        # 交互：奇偶 × 大小（逐位）
        df_base[f"{pos}_odd_x_big"] = odd[:, j] * big[:, j]

    # ---- 全号聚合 ----
    odd_count = odd.sum(axis=1)
    big_count = big.sum(axis=1)
    prime_count = prime.sum(axis=1)
    span = D.max(axis=1) - D.min(axis=1)
    sum_digits = D.sum(axis=1)
    has_repeat_any = rep.any(axis=1).astype("float64")
    # 号内相邻（相邻位差1）：4 对
    adj_pairs = np.abs(D[:, :-1] - D[:, 1:]) == 1
    adj_count = adj_pairs.sum(axis=1).astype("float64")
    has_adj_within = adj_pairs.any(axis=1).astype("float64")

    agg = {
        "agg_odd_count": odd_count,
        "agg_big_count": big_count,
        "agg_prime_count": prime_count,
        "agg_span": span.astype("float64"),
        "agg_sum": sum_digits.astype("float64"),
        "agg_has_repeat": has_repeat_any,
        "agg_adj_count": adj_count,
        "agg_has_adj": has_adj_within,
    }
    for name, arr in agg.items():
        ser = pd.Series(arr, index=periods)
        df_base[name] = arr
        df_base[f"{name}_r{SHORT}"] = ser.rolling(SHORT, min_periods=SHORT).mean().values
        df_base[f"{name}_r{MEDIUM}"] = ser.rolling(MEDIUM, min_periods=MEDIUM).mean().values
        df_base[f"{name}_r{LONG}"] = ser.rolling(LONG, min_periods=LONG).mean().values

    return df_base


def build_basic_feature_frame(
    history: dict[int, dict[str, int]],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回 (X_features, Y_next) 两个 DataFrame，索引为 period。

    X_features[i] 仅含 ≤ period_i 的信息；Y_next[i] = period_{i+1} 的逐位数字。
    因此 X[i] 预测 Y[i] 是因果合法的（预测下一期）。
    """
    periods = sorted(history.keys())
    n = len(periods)
    # 数字矩阵 (n, 5)
    D = np.zeros((n, 5), dtype="int64")
    for i, p in enumerate(periods):
        for j, pos in enumerate(POSITIONS):
            D[i, j] = history[p][pos]

    df_base = build_basic_feature_matrix(history)

    # ---- 目标：下一期逐位数字（y[i] = D[i+1]）----
    Y = pd.DataFrame(index=periods[:-1])
    for j, pos in enumerate(POSITIONS):
        Y[f"y_{pos}"] = D[1:, j]

    # X 与 Y 对齐：X 用 period_i 特征，Y 用 period_{i+1}，故 X 丢弃最后一行
    X = df_base.iloc[:-1].copy()
    X = X.reset_index().rename(columns={"index": "period"})  # 保留 period 列便于回溯
    Y = Y.reset_index(drop=True)
    return X, Y


# ============================================================
# 3) FeatureEngineerV9 适配器（作为可训练候选组，默认关闭）
# ============================================================
def add_pl5_basic_pattern_features(df: pd.DataFrame) -> pd.DataFrame:
    """供 FeatureEngineerV9._compute_feature_group 调用的适配器。

    输入 df 须含 wan/qian/bai/shi/ge 五列（即 pl5_processed.csv 的数字列）。
    返回带基本模式特征列的 df，行 i = 由 ≤ period_i 信息算出的特征（严格因果）。

    【2026-08-30 修复·V-basic 直启用阻断】
    原实现复用 build_basic_feature_frame 返回的 X，而 X 因训练对齐(X[i]→y[i+1])
    已丢弃最后一行 ⇒ 适配器把最后一行留成全 NaN。后果：预测只取最后一行，
    V-basic 全部 137 列在预测时刻为空，被下游 fillna(0) 填成全 0，
    与训练期真实取值不一致 —— 该组"已启用"却不产生任何作用，且引入训练/预测偏斜。
    现改用 build_basic_feature_matrix（全量行），最后一行照常有真实特征；
    训练侧的 X[i]→y[i+1] 对齐由模型训练代码负责（_fit_position_models 丢弃末行）。
    """
    required = set(POSITIONS)
    if not required.issubset(set(df.columns)):
        logger.warning("[pl5_basic] 缺少数字列，跳过基本模式特征")
        return df.copy()

    periods = list(range(len(df)))
    history: dict[int, dict[str, int]] = {}
    for i in periods:
        row = df.iloc[i]
        history[i] = {pos: int(row[pos]) for pos in POSITIONS}

    feat = build_basic_feature_matrix(history)  # 全量行，含最后一行
    out = df.copy()
    if len(feat) != len(df):
        # 防御：长度不符时按前 min 行对齐并告警，绝不静默产出错位特征
        logger.warning(
            f"[pl5_basic] 特征行数 {len(feat)} != df 行数 {len(df)}，按前 {min(len(feat), len(df))} 行对齐"
        )
        n = min(len(feat), len(df))
        for c in feat.columns:
            aligned = np.full(len(df), np.nan, dtype="float64")
            aligned[:n] = feat[c].values[:n]
            out[c] = aligned
        return out
    for c in feat.columns:
        out[c] = feat[c].values
    return out


# ============================================================
# 4) walk-forward OOS 增益实验
# ============================================================
def run_basic_feature_oos_experiment(
    history: dict[int, dict[str, int]] | None = None,
    warmup: int = 800,
    step: int = 150,
    block: int = 150,
    top_k: int = 8,
    max_train: int = 2500,
    seed: int = 20260814,
) -> dict[str, Any]:
    """walk-forward OOS 实验：用基本特征训练 LightGBM 预测逐位数字，测 top-k 命中率。

    对比：
      - model：LightGBM(每位置多分类) 用基本特征
      - naive：训练窗最常 top_k 数字（频率基线）
      - 0.80 理论基线（i.i.d. 均匀下 top-8 命中率期望）
    每位置对 0.80 做二项检验 → FDR-BH；EDGE 仅当 FDR 拒绝。

    返回结构化结果字典（供落盘）。
    """
    if history is None:
        history = _load_history()

    X, Y = build_basic_feature_frame(history)
    feat_cols = [c for c in X.columns if c != "period"]
    Xv = X[feat_cols].values.astype("float64")
    n_rows = len(Xv)

    try:
        from lightgbm import LGBMClassifier

        HAVE_LGBM = True
    except Exception:  # 边界统一捕获全部异常（兜底）
        HAVE_LGBM = False

    np.random.RandomState(seed)

    all_model_hits: dict[str, list[int]] = {p: [] for p in POSITIONS}
    all_naive_hits: dict[str, list[int]] = {p: [] for p in POSITIONS}
    all_n: dict[str, int] = {p: 0 for p in POSITIONS}

    origins = list(range(warmup, n_rows - block, step))
    if not origins:
        origins = [warmup]

    for o in origins:
        if o + block > n_rows:
            break
        tr_end = o
        te_start, te_end = o, min(o + block, n_rows)
        tr_start = max(0, tr_end - max_train)
        Xtr, Xte = Xv[tr_start:tr_end], Xv[te_start:te_end]
        if (tr_end - tr_start) < warmup or len(Xte) < 5:
            continue
        # 训练窗最常 top_k（朴素频率基线）
        ytr_freq: dict[str, np.ndarray] = {}
        for j, pos in enumerate(POSITIONS):
            ycol = Y[f"y_{pos}"].values[tr_start:tr_end].astype(int)
            vals, cnts = np.unique(ycol, return_counts=True)
            order = vals[np.argsort(-cnts)]
            ytr_freq[pos] = order[:top_k]

        for j, pos in enumerate(POSITIONS):
            ytr = Y[f"y_{pos}"].values[tr_start:tr_end].astype(int)
            yte = Y[f"y_{pos}"].values[te_start:te_end].astype(int)
            # 朴素命中
            topk = ytr_freq[pos]
            nh = int(np.isin(yte, topk).sum())
            all_naive_hits[pos].append(nh)
            all_n[pos] += len(yte)
            # 模型命中
            if HAVE_LGBM:
                clf = LGBMClassifier(
                    n_estimators=120,
                    num_leaves=15,
                    learning_rate=0.05,
                    min_child_samples=30,
                    subsample=0.9,
                    colsample_bytree=0.9,
                    n_jobs=1,
                    random_state=seed,
                    verbosity=-1,
                )
                try:
                    clf.fit(Xtr, ytr)
                    proba = clf.predict_proba(Xte)
                    # 每测试样本取 top_k 类
                    topk_idx = np.argsort(-proba, axis=1)[:, :top_k]
                    mh = int(np.array([yte[s] in topk_idx[s] for s in range(len(yte))]).sum())
                    all_model_hits[pos].append(mh)
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[pl5_basic] 位置 {pos} 训练失败: {e}")
                    all_model_hits[pos].append(0)
            else:
                all_model_hits[pos].append(0)

    # 汇总
    from src.core.evaluation.walkforward_evaluator import binomial_two_sided_p, fdr_bh

    results = {
        "have_lgbm": HAVE_LGBM,
        "top_k": top_k,
        "n_origins": len(origins),
        "per_position": {},
        "edge_detected": False,
    }
    pvals = []
    for j, pos in enumerate(POSITIONS):
        mh = int(np.sum(all_model_hits[pos]))
        nh = int(np.sum(all_naive_hits[pos]))
        nn = int(all_n[pos])
        model_rate = mh / nn if nn else 0.0
        naive_rate = nh / nn if nn else 0.0
        p = binomial_two_sided_p(mh, nn, 0.80) if nn else 1.0
        pvals.append(p)
        results["per_position"][pos] = {
            "n": nn,
            "model_hits": mh,
            "model_hit_rate": round(model_rate, 4),
            "naive_hits": nh,
            "naive_hit_rate": round(naive_rate, 4),
            "excess_vs_baseline": round(model_rate - 0.80, 4),
            "excess_vs_naive": round(model_rate - naive_rate, 4),
            "p_vs_080": round(float(p), 6),
        }
    rej, adj = fdr_bh(np.array(pvals))
    edge = bool(rej.any()) if len(pvals) else False
    for j, pos in enumerate(POSITIONS):
        results["per_position"][pos]["fdr_reject"] = bool(rej[j])
        results["per_position"][pos]["fdr_adj_p"] = round(float(adj[j]), 6)
    results["edge_detected"] = edge
    results["mean_model_rate"] = round(
        float(np.mean([results["per_position"][p]["model_hit_rate"] for p in POSITIONS])), 4
    )
    results["mean_naive_rate"] = round(
        float(np.mean([results["per_position"][p]["naive_hit_rate"] for p in POSITIONS])), 4
    )
    return results


# ============================================================
# 5) 入口（直接运行 = 跑实验 + 落盘）
# ============================================================
def main():
    out_dir = "models"
    log_dir = "logs"
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(log_dir, exist_ok=True)

    history = _load_history()
    res = run_basic_feature_oos_experiment(history=history)

    state_path = os.path.join(out_dir, "pl5_basic_features_oos_state.json")
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, ensure_ascii=False)

    print("=== PL5 基本模式特征 walk-forward OOS 实验 ===")
    print(f"LightGBM 可用: {res['have_lgbm']}  折数: {res['n_origins']}  top_k: {res['top_k']}")
    print(
        f"平均模型命中率: {res['mean_model_rate']}  平均朴素频率命中率: {res['mean_naive_rate']}  基线: 0.80"
    )
    print(f"EDGE_DETECTED: {res['edge_detected']}")
    for pos in POSITIONS:
        d = res["per_position"][pos]
        print(
            f"  {pos}: n={d['n']} model={d['model_hit_rate']} naive={d['naive_hit_rate']} "
            f"excess={d['excess_vs_baseline']} p={d['p_vs_080']} FDR_rej={d['fdr_reject']} adj_p={d['fdr_adj_p']}"
        )
    print(f"状态已落盘: {state_path}")


if __name__ == "__main__":
    main()
