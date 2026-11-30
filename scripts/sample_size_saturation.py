"""样本量-准确率饱和曲线分析（因果特征版，无泄漏）。

回答："现有样本是否足够逼近可达准确率上限？再加数据还有用吗？"

【关键修正】初版使用生产特征工程在**全序列**上算特征，导致未来信息泄漏进训练/测试，
得到 0.996 的虚假高值。本版改用**严格因果特征**：每个样本 t 的特征只由 t-1 及更早的
滞后/滚动量构成，绝不触碰第 t 期或未来，从而与生产的 walkforward OOS 协议一致。

方法：train_n ∈ {1000..7000} 多档，用因果 LightGBM 多分类，对紧接其后的 200 期做
纯样本外 Top-8 命中率，跨 3 种子取均值 → 学习曲线。

判读：若曲线在任意 train_n 都贴近 0.80（10 类数字取 8 类的随机基线）→ 早已饱和，
约束在 DGP（数据生成过程）而非样本量；加数据无助。

输出：results/sample_size_saturation_<date>.json + 控制台摘要。
"""

import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

from lightgbm import LGBMClassifier  # noqa: E402

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
TRAIN_NS = [1000, 2000, 3000, 4000, 5000, 6000, 7000]
SEEDS = [0, 1, 2]
TEST_LEN = 200
TOP_K = 8


def build_causal_features(df, pos):
    """严格因果特征：仅用 t-1 及更早信息，绝不触碰第 t 期或未来。"""
    d = df[pos].astype(int)
    feats = pd.DataFrame(index=df.index)
    for L in [1, 2, 3, 5, 8, 12]:
        feats[f"{pos}_lag{L}"] = d.shift(L)
    for W in [5, 10, 20]:
        feats[f"{pos}_rmean{W}"] = d.shift(1).rolling(W).mean()
        feats[f"{pos}_rstd{W}"] = d.shift(1).rolling(W).std()
    for op in POSITIONS:
        if op != pos:
            feats[f"{op}_lag1"] = df[op].astype(int).shift(1)
    return feats.fillna(0.0).astype(float)


def topk_hit(y_true, proba, k=TOP_K):
    order = np.argsort(-proba, axis=1)[:, :k]
    return sum(1 for i, t in enumerate(y_true) if t in order[i]) / len(y_true)


def main():
    t0 = time.time()
    print("[1/4] 构建因果特征矩阵 ...")
    df = pd.read_csv(ROOT / "data/processed/pl5_processed.csv")
    feat_by_pos = {pos: build_causal_features(df, pos) for pos in POSITIONS}
    print(f'      每位置特征维度: {feat_by_pos["wan"].shape[1]}')

    curves = {pos: [] for pos in POSITIONS}
    print(
        f"[2/4] 因果 LightGBM 学习曲线 ({len(TRAIN_NS)}档 × {len(SEEDS)}种子 × {len(POSITIONS)}位置) ..."
    )
    for pi, pos in enumerate(POSITIONS, 1):
        X = feat_by_pos[pos].values
        y = df[pos].values.astype(int)
        for tn in TRAIN_NS:
            te_end = tn + TEST_LEN
            if te_end > len(y):
                continue
            scores = []
            for seed in SEEDS:
                Xtr, ytr = X[:tn], y[:tn]
                Xte, yte = X[tn:te_end], y[tn:te_end]
                clf = LGBMClassifier(
                    n_estimators=300,
                    max_depth=6,
                    num_leaves=31,
                    learning_rate=0.05,
                    n_jobs=1,
                    random_state=seed,
                    verbose=-1,
                )
                clf.fit(Xtr, ytr)
                proba = clf.predict_proba(Xte)
                scores.append(topk_hit(yte, proba))
            mean, std = float(np.mean(scores)), float(np.std(scores))
            curves[pos].append({"train_n": tn, "top8_hit": mean, "std": std})
            print(
                f"       [{pi}/{len(POSITIONS)} {pos}] train_n={tn:5d}  Top-8={mean:.4f}±{std:.3f}"
            )

    avg = []
    for i, tn in enumerate(TRAIN_NS):
        vals = [curves[pos][i]["top8_hit"] for pos in POSITIONS if i < len(curves[pos])]
        if vals:
            avg.append(
                {
                    "train_n": tn,
                    "top8_hit": float(np.mean(vals)),
                    "min": float(np.min(vals)),
                    "max": float(np.max(vals)),
                }
            )
    saturation_n = None
    for i in range(1, len(avg)):
        if avg[i]["top8_hit"] - avg[i - 1]["top8_hit"] < 0.005:
            saturation_n = avg[i]["train_n"]
            break
    final_gain = avg[-1]["top8_hit"] - avg[0]["top8_hit"]

    result = {
        "method": "causal_lag_features_lightgbm",
        "note": "严格因果特征，无未来泄漏；与生产 walkforward OOS 协议一致",
        "leakage_warn": "初版全序列特征工程导致 0.996 虚假值，已废弃改用因果特征",
        "train_n_points": TRAIN_NS,
        "per_position": curves,
        "average_curve": avg,
        "saturation_train_n": saturation_n,
        "gain_from_1000_to_max": round(final_gain, 4),
        "baseline_random_top8": 0.80,
        "final_top8_hit_avg": round(avg[-1]["top8_hit"], 4) if avg else None,
    }
    out = ROOT / "results" / f'sample_size_saturation_{time.strftime("%Y%m%d")}.json'
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n================ 样本量-准确率饱和曲线（因果版） ================")
    print(f'{"train_n":>8} | {"avg Top-8":>9} | {"min":>7} | {"max":>7}')
    for r in avg:
        print(f'{r["train_n"]:>8} | {r["top8_hit"]:>9.4f} | {r["min"]:>7.4f} | {r["max"]:>7.4f}')
    print(f"\n从 train_n=1000 到最大档的 Top-8 增益: {final_gain:+.4f}")
    print(f'饱和点(train_n=): {saturation_n if saturation_n else "未饱和（仍在上升）"}')
    final = avg[-1]["top8_hit"] if avg else 0
    print(
        f"最大档平均 Top-8 = {final:.4f}  vs 0.80 随机基线 -> "
        f'{"≈基线(无额外信号，已饱和于DGP)" if abs(final-0.80) < 0.02 else "高于基线"}'
    )
    print(f"\n结果已写入: {out}")
    print(f"耗时 {time.time()-t0:.1f}s")
    return result


if __name__ == "__main__":
    main()
