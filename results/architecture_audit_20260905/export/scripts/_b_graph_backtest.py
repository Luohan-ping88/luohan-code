"""B: 图谱学习机制真实增益离线度量（不动生产）。
数据约束: 归档只存 融合后 top_k + weights_used + hits，无原始逐模型分数。
故 B 测两类可证伪信号:
  (1) 现有动态权重是否有 skill: 权重向量能否预测命中(超出偶然)?
  (2) 系统 weights_used 是否与图谱归因/推荐对齐(图谱是否被消费)?
并定位权重来源代码。
"""

import importlib.util
import json
import sqlite3
from collections import defaultdict

import numpy as np
from scipy import stats

POS = ["wan", "qian", "bai", "shi", "ge"]
MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]

with open(r"F:\PL5\data\archive\prediction_archive.json", encoding="utf-8") as _f:
    d = json.load(_f)

rows = []
for per, v in d.items():
    h = v.get("hits")
    pr = v.get("predictions")
    if not h or not pr:
        continue
    if any(h.get(p) is None for p in POS):
        continue
    for pos in POS:
        wu = pr[pos].get("weights_used")
        if not wu:
            continue
        rows.append(
            {
                "period": int(per),
                "pos": pos,
                "w": np.array([wu.get(m, 0.0) for m in MODELS]),
                "top8": h[pos]["top8"],
                "top5": h[pos]["top5"],
                "top3": h[pos]["top3"],
            }
        )
rows.sort(key=lambda r: r["period"])
N = len(rows)
print(f"可用 (期×位) 样本: {N}  (来自 {len(set(r['period'] for r in rows))} 期)")
W = np.stack([r["w"] for r in rows])  # (N,6)
H8 = np.array([r["top8"] for r in rows])
print("各模型权重均值:", dict(zip(MODELS, W.mean(0).round(3))))
print("Top8 总体命中率: %.1f%%  (基线80%%, n=%d)" % (H8.mean() * 100, N))

# ---- (1) 权重是否有 skill ----
# a. itransformer 占比高 vs 低 两组的 Top8 命中
it = W[:, MODELS.index("itransformer")]
med = np.median(it)
hi = H8[it >= med]
lo = H8[it < med]
print(
    f"\n[skill-A] itransformer权重 高(>=中位{med:.3f}) vs 低: Top8 {hi.mean()*100:.1f}% vs {lo.mean()*100:.1f}%"
)
# 两比例 z 检验
from scipy.stats import norm


def two_prop(z1, n1, z2, n2):
    p1, p2 = z1 / n1, z2 / n2
    p = (z1 + z2) / (n1 + n2)
    se = ((p * (1 - p)) * (1 / n1 + 1 / n2)) ** 0.5
    return (p1 - p2) / se


z = two_prop(hi.sum(), len(hi), lo.sum(), len(lo))
print(f"  z={z:.2f} p={2*(1-norm.cdf(abs(z))):.3f}")

# b. 权重熵(集中度) 高 vs 低
ent = -np.sum(W * np.log(W + 1e-9), axis=1) / np.log(len(MODELS))  # 0=均匀 1=集中
eh = ent >= np.median(ent)
hi2 = H8[eh]
lo2 = H8[~eh]
z2 = two_prop(hi2.sum(), len(hi2), lo2.sum(), len(lo2))
print(
    f"[skill-B] 权重集中度 高 vs 低: Top8 {hi2.mean()*100:.1f}% vs {lo2.mean()*100:.1f}%  z={z2:.2f} p={2*(1-norm.cdf(abs(z2))):.3f}"
)

# c. 逐模型权重 vs 命中 点二列相关
print("\n[skill-C] 逐模型权重 与 Top8命中 点二列相关:")
for i, m in enumerate(MODELS):
    r, p = stats.pointbiserialr(W[:, i], H8)
    print(f"  {m:12s} r={r:+.3f} p={p:.3f}")

# ---- (2) 图谱归因/推荐 是否被消费 ----
print("\n=== 图谱 capability2/3 提取 ===")
try:
    spec = importlib.util.spec_from_file_location("kg", r"F:\PL5\src\core\knowledge_graph.py")
    kgm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kgm)
    kg = kgm.KnowledgeGraph()
    attr = kg.capability2_attribution()
    rec = kg.capability3_recommend()
    print("attr 类型:", type(attr).__name__)
    if isinstance(attr, dict):
        print("  attr keys:", list(attr.keys())[:10])
    print("rec 类型:", type(rec).__name__)
    if isinstance(rec, dict):
        print("  rec keys:", list(rec.keys())[:10])
        # 若有按位置推荐权重, 与归档对比
        for k in list(rec.keys())[:3]:
            print("   rec[%s]:" % k, str(rec[k])[:160])
except Exception as e:
    print("  capability 调用失败:", repr(e)[:200])
    attr = rec = None

# 直接查 DB: 最近 USED 边权重分布(模型×位置)
try:
    con = sqlite3.connect(r"F:\PL5\knowledge_graph\graph.db")
    cur = con.cursor()
    cur.execute("SELECT properties FROM edges WHERE type='USED' LIMIT 5")
    print("\nDB USED 边样本:")
    for (p,) in cur.fetchall():
        print("  ", str(p)[:160])
    con.close()
except Exception as e:
    print("  DB查询失败:", repr(e)[:120])
