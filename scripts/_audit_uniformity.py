import numpy as np
import pandas as pd
from scipy import stats

df = pd.read_csv("data/processed/pl5_processed.csv")
print("总期数:", len(df))
positions = ["wan","qian","bai","shi","ge"]

print("\n=== 1) 单数字均匀性 (chi-square gof, df=9) ===")
for p in positions:
    obs = df[p].value_counts().reindex(range(10), fill_value=0).values
    exp = np.full(10, len(df)/10)
    chi2, pval = stats.chisquare(obs, exp)
    print(f"  {p}: chi2={chi2:.2f} p={pval:.3f}  -> {'均匀(无信号)' if pval>0.05 else '异常!'}")

print("\n=== 2) 奇偶/大小 均匀性 (df=1) ===")
for p in positions:
    odd=(df[p]%2==1).sum()
    even=len(df)-odd
    c1,p1=stats.chisquare([odd,even],[len(df)/2,len(df)/2])
    big=(df[p]>=5).sum()
    small=len(df)-big
    c2,p2=stats.chisquare([big,small],[len(df)/2,len(df)/2])
    print(f"  {p}: 奇偶 p={p1:.3f}  大小 p={p2:.3f}")

print("\n=== 3) 跨位相关性 (Pearson r, |r|>0.03 才打印) ===")
found=False
for i,a in enumerate(positions):
    for b in positions[i+1:]:
        r,p=stats.pearsonr(df[a],df[b])
        if abs(r)>0.03:
            print(f"  {a}-{b}: r={r:.4f} p={p:.3f}")
            found=True
if not found:
    print("  所有 |r|<0.03 -> 各位独立")

print("\n=== 4) 前四位 -> 末位 预测结构 ===")
for w in range(10):
    sub=df[df['wan']==w]['ge']
    if len(sub)>50:
        obs=sub.value_counts().reindex(range(10),fill_value=0).values
        chi2,p=stats.chisquare(obs,np.full(10,len(sub)/10))
        if p<0.05:
            print(f"  wan={w}: ge p={p:.3f} 异常!")
            found=True
if not found:
    print("  前四位无法预测末位 (无交叉结构)")
