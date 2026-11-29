"""范式一: 覆盖优化 + 成本最优 (i.i.d. 下唯一诚实杠杆)
命中率检验基线 = 每位置选号占比 (选k/10 -> 命中率k/10)。
真实杠杆 = 注数成本 vs 覆盖。验证:
  - 单位置选 k 个 -> 命中率 = k/10 (理论), 实测应≈
  - 直选(5位全中)概率 = prod(k_i/10) -> 注数成本 = prod(k_i)
  - 给出帕累托前沿: 不同(k配置)->成本/期望命中
"""
import numpy as np
import pandas as pd

df = pd.read_csv("data/processed/pl5_processed.csv")
positions = ["wan","qian","bai","shi","ge"]
N = len(df)

print("=== 范式一: 覆盖 vs 成本 (i.i.d. 理论验证) ===\n")
# 验证单位置命中率 = k/10
print("[1] 单位置选k个的实测命中率 vs 理论k/10:")
for p in positions:
    true = df[p].values
    for k in [3,5,8]:
        cand = list(range(k))
        rate = np.isin(true, cand).mean()
        print(f"  {p} k={k}: 实测={rate:.4f} 理论={k/10:.4f} 差={rate-k/10:+.4f}")

# 直选成本-覆盖帕累托前沿
print("\n[2] 直选(5位)帕累托前沿 (均匀假设下期望命中=prod(k_i/10), 成本=prod(k_i)注):")
print(f"  {'配置':<18} {'成本(注)':>10} {'期望直选命中':>14} {'期望组选命中':>14}")
configs = {
    "各选3 (3^5)": [3,3,3,3,3],
    "各选5 (5^5)": [5,5,5,5,5],
    "各选8 (8^5)": [8,8,8,8,8],
    "前密后疏8/8/8/5/3": [8,8,8,5,3],
    "前密后疏8/8/5/3/3": [8,8,5,3,3],
}
for name, ks in configs.items():
    cost = np.prod(ks)
    exp_direct = np.prod([k/10 for k in ks])  # 5位全中
    # 组选(任一位命中即算覆盖该位, 这里用"至少命中1位"作宽松覆盖)
    exp_any = 1 - np.prod([1-k/10 for k in ks])
    print(f"  {name:<18} {cost:>10} {exp_direct:>14.4%} {exp_any:>14.4%}")

print("\n[3] 结论: 命中率上限由 k/10 锁定, 系统无法通过'更聪明选号'超越;")
print("    唯一可靠优化 = 在预算约束下选帕累托最优(k配置), 而非训练更深模型。")
print("    实证: 固定[0-7]单位置实测0.79~0.80 = 理论0.8, 证明无超额信号。")
