"""A2: 高阶条件模型 OOS 检验 —— 测"给定前K期联合状态, 下期是否非均匀"(我之前只测了两两)。
方法: 用滞后 lag=1..5 期的5位数作特征, 目标=下期各数位(0-9),
      单模型(RandomForest) walk-forward 风格: 前80%训练, 后20% OOS 测 Top8 命中,
      二项检验 vs 80% 基线。若 OOS >> 80% 显著 => 真 edge。
"""


import logging  # noqa: F401  # O-32 保留历史导入

import numpy as np
from scipy import stats
from sklearn.ensemble import RandomForestClassifier

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

# 解析历史
rows = []
with open(r"F:\PL5\data\raw\pl5_history.txt", encoding="utf-8", errors="ignore") as f:
    for ln in f:
        p = ln.split()
        if len(p) < 7:
            continue
        try:
            digs = [int(x) for x in p[2:7]]
            rows.append(digs)
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/_a2_higher_order.py:L23 in <module>: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue
D = np.array(rows, dtype=int)  # (N,5)
N = D.shape[0]
print("样本:", N)

LAGS = 5
# 构造特征: 前 LAGS 期展平 (LAGS*5 维)
X = []
Y = []
for t in range(LAGS, N):
    feat = D[t - LAGS : t].flatten()
    X.append(feat)
    Y.append(D[t])
X = np.array(X)
Y = np.array(Y)
n = len(X)
tr = int(n * 0.8)
Xtr, Xte = X[:tr], X[tr:]
Ytr, Yte = Y[:tr], Y[tr:]
print(f"训练={tr} 测试={n-tr}")

POS = ["万位", "千位", "百位", "十位", "个位"]
overall_hit = 0
overall_n = 0
print("\n=== 各数位 OOS Top8 命中 (RF on lag特征) ===")
for pos in range(5):
    ytr = Ytr[:, pos]
    yte = Yte[:, pos]
    clf = RandomForestClassifier(n_estimators=120, max_depth=10, n_jobs=1, random_state=42)
    clf.fit(Xtr, ytr)
    proba = clf.predict_proba(Xte)
    classes = clf.classes_
    top8mask = np.zeros((len(yte), 10), dtype=bool)
    for i in range(len(yte)):
        order = np.argsort(-proba[i])
        for c in order[:8]:
            top8mask[i, classes[c]] = True
    hit = top8mask[np.arange(len(yte)), yte].mean()
    # 二项检验 vs 0.8
    k = int(top8mask[np.arange(len(yte)), yte].sum())
    m = len(yte)
    p_val = 1 - stats.binom.cdf(k - 1, m, 0.8) if k >= m * 0.8 else stats.binom.cdf(k, m, 0.8)
    print(f"  {POS[pos]}: Top8={hit*100:.2f}%  (基线80%)  k={k}/{m}  p(偏离80%)={p_val:.3f}")
    overall_hit += k
    overall_n += m
print(
    f"\n总体 OOS Top8: {overall_hit/overall_n*100:.2f}%  vs 基线 80%  (二项p={1-stats.binom.cdf(overall_hit-1,overall_n,0.8):.3f})"
)

# 对照: 纯频率基线(训练集各数位最常见8个)
print("\n=== 对照: 训练集最频繁8数 作 Top8 (无模型) ===")
for pos in range(5):
    cnt = np.bincount(Ytr[:, pos], minlength=10)
    top8 = set(np.argsort(-cnt)[:8])
    hit = np.mean([yte[i] in top8 for i in range(len(yte))])
    print(f"  {POS[pos]}: {hit*100:.2f}%")
