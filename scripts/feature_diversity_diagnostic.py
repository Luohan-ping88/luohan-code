"""特征空间覆盖度 / 多样性诊断（PCA 主成分覆盖率 + 有效秩）。

以真实生产特征矩阵为对象，量化：
  1. PCA 解释方差曲线 —— 需要多少主成分才能解释 90/95/99% 方差
  2. 有效秩（participation ratio）—— 特征真实"信息维度" vs 名义维度数
  3. 相关矩阵条件数 / 数值秩 —— 共线/冗余程度
  4. 频谱平坦度（特征值谱）—— 越平越接近白噪声式无结构
  5. i.i.d. 高斯基线对照 —— 同等维度下"应有"的有效秩，比率说明冗余是否为真。

输出：results/feature_diversity_<date>.json + 控制台摘要。
本脚本只读诊断，不改任何生产文件。内存安全（n_jobs=1，无并行）。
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

from sklearn.decomposition import PCA  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402

from src.core.features.engineer import FeatureEngineerV9  # noqa: E402

EXCLUDE = {"date", "period", "full_number", "parse_line", "wan", "qian", "bai", "shi", "ge"}


def load_feature_matrix(select_top=200, method="rfe"):
    df = pd.read_csv(ROOT / "data/processed/pl5_processed.csv")
    eng = FeatureEngineerV9(enable_parallel=False)
    df_features = eng.extract_all_features(
        df, select_top=select_top, feature_selection_method=method
    )
    feature_cols = [c for c in df_features.columns if c not in EXCLUDE]
    X = df_features[feature_cols].fillna(0).astype(float).values
    return X, feature_cols, len(df_features)


def effective_rank(eigvals):
    """participation ratio: (sum λ)^2 / sum(λ^2)"""
    s = eigvals.sum()
    if s <= 0:
        return 0.0
    return float((s**2) / (np.sum(eigvals**2) + 1e-12))


def corr_condition(Xs):
    p = Xs.shape[1]
    if p > 1:
        c = np.corrcoef(Xs, rowvar=False)
        c = np.nan_to_num(c, nan=0.0)
        # 数值秩（容差自适应）
        rank = int(
            np.linalg.matrix_rank(c, tol=max(c.shape) * np.finfo(float).eps * np.max(np.abs(c)))
        )
        try:
            cond = float(np.linalg.cond(c))
        except Exception:
            cond = float("inf")
    else:
        rank, cond = 1, 1.0
    return rank, cond


def iid_baseline(n, p, trials=8, seed=0):
    rng = np.random.default_rng(seed)
    ers = []
    for t in range(trials):
        g = rng.standard_normal((min(n, 4000), p))
        g = StandardScaler().fit_transform(g)
        cov = np.cov(g, rowvar=False)
        eig = np.linalg.eigvalsh(cov)
        eig = np.clip(eig, 1e-12, None)
        ers.append(effective_rank(eig))
    return float(np.mean(ers))


def main():
    t0 = time.time()
    print("[1/5] 重建生产特征矩阵 ...")
    X, cols, nraw = load_feature_matrix()
    n, p = X.shape
    print(f"      样本 n={n}  特征 p={p}  (原始列 {nraw})")

    print("[2/5] 标准化 + PCA ...")
    Xs = StandardScaler().fit_transform(X)
    pca = PCA().fit(Xs)
    evr = pca.explained_variance_ratio_
    cum = np.cumsum(evr)
    eig = pca.explained_variance_

    def ncomp(thr):
        idx = np.searchsorted(cum, thr)
        return int(min(idx + 1, p))

    n90, n95, n99 = ncomp(0.90), ncomp(0.95), ncomp(0.99)

    print("[3/5] 有效秩 / 相关条件数 ...")
    er = effective_rank(eig)
    rank, cond = corr_condition(Xs)

    print("[4/5] i.i.d. 高斯基线对照 ...")
    er_base = iid_baseline(n, p)

    # 特征值谱平坦度
    eig_pos = eig[eig > 0]
    geo = float(np.exp(np.mean(np.log(eig_pos))))
    flat = geo / (float(np.mean(eig_pos)) + 1e-12)

    redundancy = 1.0 - er / p
    coverage_ratio = er / er_base if er_base > 0 else float("nan")

    result = {
        "n_samples": n,
        "n_features": p,
        "pca": {
            "explained_variance_ratio_top10": [round(float(x), 5) for x in evr[:10]],
            "cum_explained_top10": [round(float(x), 5) for x in cum[:10]],
            "n_components_for_90pct": n90,
            "n_components_for_95pct": n95,
            "n_components_for_99pct": n99,
            "pct_features_for_90pct": round(100 * n90 / p, 1),
        },
        "effective_rank": round(er, 2),
        "effective_rank_ratio": round(er / p, 4),
        "corr_numerical_rank": rank,
        "corr_condition_number": round(cond, 1) if cond != float("inf") else None,
        "eigenvalue_spectral_flatness": round(flat, 4),
        "iid_baseline_effective_rank": round(er_base, 2),
        "coverage_vs_iid_ratio": round(coverage_ratio, 4),
        "feature_redundancy": round(redundancy, 4),
    }

    out = ROOT / "results" / f'feature_diversity_{time.strftime("%Y%m%d")}.json'
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n================ 特征多样性诊断 ================")
    print(f"样本 n={n}  特征 p={p}")
    print(
        f"PCA: 解释90%/95%/99%方差需 {n90}/{n95}/{n99} 个主成分 "
        f"(占特征 {100*n90//p}%/{100*n95//p}%/{100*n99//p}%)"
    )
    print(f"有效秩(参与比): {er:.1f} / {p}  = {er/p*100:.1f}%  (i.i.d.基线 {er_base:.1f})")
    print(f"覆盖度对比 i.i.d.: {coverage_ratio:.3f}  (≈1 表示与纯随机同等多样，<1 表示更冗余)")
    print(f"特征冗余度: {redundancy*100:.1f}%")
    print(f"相关矩阵数值秩: {rank} / {p}   条件数: {cond}")
    print(f"特征值谱平坦度: {flat:.4f}  (→1 越平，结构越弱)")
    print(f"\n结果已写入: {out}")
    print(f"耗时 {time.time()-t0:.1f}s")
    return result


if __name__ == "__main__":
    main()
