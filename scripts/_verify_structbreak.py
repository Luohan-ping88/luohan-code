"""范式二(修正版): 短窗口均匀性监测 — 纯净单样本卡方 + FDR校正
正确方法学: 不跟"理论卡方参数"比, 而是对短窗本身做单样本均匀性卡方检验。
- 短窗w期内各数字是否均匀 => 卡方 gof, p<alpha 即"该窗非均匀"
- 扫描所有滑窗会产生多重比较 -> 用 BH-FDR 校正, 只有 q<alpha 才报
验证:
  (a) 特异性: 真实i.i.d.数据, FDR校正后误报应≈0
  (b) 敏感性: 注入偏斜窗口应被检出且定位准确
"""
import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

df = pd.read_csv("data/processed/pl5_processed.csv")
positions = ["wan","qian","bai","shi","ge"]
N = len(df)
WIN = 120
ALPHA = 0.05

def sliding_window_pvalues(series, w):
    """返回每个滑窗起点的均匀性卡方 p 值"""
    pvals = []
    for s in range(N - w + 1):
        obs = series.iloc[s:s+w].value_counts().reindex(range(10), fill_value=0).values
        chi2, p = stats.chisquare(obs, np.full(10, w/10))
        pvals.append(p)
    return np.array(pvals)

print(f"=== 范式二(修正) 短窗{WIN}期单样本卡方 + FDR ===\n")

# (a) 特异性
print("[a] 特异性 (FDR校正后误报应≈0):")
fa = {}
for p in positions:
    pv = sliding_window_pvalues(df[p], WIN)
    rej, q, _, _ = multipletests(pv, alpha=ALPHA, method='fdr_bh')
    fa[p] = rej.sum()
    print(f"  {p}: 原始p<{ALPHA}窗={ (pv<ALPHA).sum() }  FDR后报出={rej.sum()} (总窗{len(pv)})")

# (b) 敏感性
print("\n[b] 敏感性 (注入偏斜应被检出并定位):")
df_inj = df.copy()
INJ_START = N - 250
df_inj.loc[INJ_START:INJ_START+119, 'ge'] = 3  # 强非均匀窗口
pv = sliding_window_pvalues(df_inj['ge'], WIN)
rej, q, _, _ = multipletests(pv, alpha=ALPHA, method='fdr_bh')
detected_starts = np.where(rej)[0]
hits_injection = [s for s in detected_starts if s+WIN > INJ_START]
print(f"  注入区={INJ_START}~{INJ_START+119}")
print(f"  FDR报出窗数={rej.sum()}  其中命中注入区={len(hits_injection)}")
print(f"  敏感性: {'PASS' if hits_injection else 'FAIL'}")

# 汇总判定
fa_total = sum(fa.values())
fa_rate = fa_total / ((N-WIN+1)*5) * 100
ok = (fa_rate < 0.5) and bool(hits_injection)
print(f"\n=== 总结 ===\n特异性误报率(校正后): {fa_rate:.3f}%  (应<0.5)\n敏感性: {'通过' if hits_injection else '失败'}\n检测器整体: {'可靠, 可落地' if ok else '仍需修'}")
