import numpy as np
import pandas as pd
from scipy import stats

df = pd.read_csv("data/processed/pl5_processed.csv")
positions = ["wan","qian","bai","shi","ge"]

# ---- A. 模型预测 vs 均匀随机: 模型是否真学到东西 ----
# 取系统输出: data/processed 下若有预测存档则读, 否则用"上一期值"作naive baseline对比
# 这里用两种朴素基线证明"任何方法都≈0.80":
#   baseline1: 固定选 [0..7] (Top-8固定)
#   baseline2: 随机Top-8
print("=== A. 朴素基线 vs 系统实测 Top-8 ===")
rng = np.random.default_rng(7)
for pos in positions:
    true = df[pos].values
    # 固定Top-8
    hit_fixed = np.isin(true, list(range(8))).mean()
    # 随机Top-8(平均)
    hit_rand = 0
    for i in range(len(true)):
        hit_rand += true[i] in rng.choice(10,8,replace=False)
    hit_rand /= len(true)
    print(f"  {pos}: 固定[0-7]={hit_fixed:.4f}  随机Top8={hit_rand:.4f}")

# ---- B. 游程检验: 是否真的独立(连号/反连号) ----
print("\n=== B. 游程检验 (Wald-Wolfowitz, 奇偶序列) ===")
for pos in positions:
    s = (df[pos].values % 2)  # 0/1
    n1 = s.sum()
    n2 = len(s)-n1
    runs = 1 + np.sum(s[1:] != s[:-1])
    # 期望游程
    er = 2*n1*n2/(n1+n2) + 1
    # 标准差
    denom = n1+n2
    sr = np.sqrt((2*n1*n2*(2*n1*n2-denom))/(denom**2*(denom-1)))
    z = (runs - er)/sr
    p = 2*(1-stats.norm.cdf(abs(z)))
    print(f"  {pos}: runs={runs} 期望={er:.1f} z={z:.2f} p={p:.3f} -> {'独立' if p>0.05 else '非独立!'}")

# ---- C. 相邻期自相关 (lag-1) 数字本身 ----
print("\n=== C. 相邻期数字自相关 (lag-1) ===")
for pos in positions:
    x = df[pos].values.astype(float)
    r = np.corrcoef(x[:-1], x[1:])[0,1]
    print(f"  {pos}: lag-1 r={r:.4f}")

# ---- D. 时间维度聚集: 某些时段(小时/星期)是否偏斜 ----
print("\n=== D. 按星期几的数字均匀性(找时间结构) ===")
if 'date' in df.columns:
    df['dow'] = pd.to_datetime(df['date']).dt.dayofweek
    for d in range(7):
        sub = df[df['dow']==d]
        if len(sub)>200:
            obs = sub['ge'].value_counts().reindex(range(10),fill_value=0).values
            chi2,p = stats.chisquare(obs, np.full(10,len(sub)/10))
            if p<0.05:
                print(f"  dow={d}: ge p={p:.3f} 异常!")
    print("  (无异常=星期维度也均匀)")
else:
    print("  数据无 date 列, 跳过")
