"""Layer C 变化感知 —— 纯随机（i.i.d. 零假设）蒙特卡洛验伪脚本。

问题：structural_break_monitor._conditional_edge_test 用【样本自身分位数】
把当前值分为 high/mid/low 三层（q1,q2 = 样本 1/3、2/3 分位），
再以 cur_S >= q2 判 "high"。若序列可交换（i.i.d.），最后一个元素在样本中的
秩是均匀的 ⇒ P(cur_level == "high") ≈ 1/3，与数据内容无关（同义反复）。

系统级 breakout 判据 = 至少 2 个位置同时 high（position_consensus_min=2），
5 位置独立 ⇒ 纯随机下 P(breakout) ≈ 1-(2/3)^5-5*(1/3)*(2/3)^4 ≈ 53.9%
（而设计文档声称"跨位置共识把误报率压到 1.18%"——那个 1.18% 压的是
主窗卡方/FDR 误报，压不住 Layer C 这一层）。

本脚本直接调用【真实生产函数】跑蒙特卡洛，不做任何复刻实现。
只读、不写任何生产文件。
"""
import sys
import time as _time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from src.core.analysis.structural_break_monitor import (  # noqa: E402
    POSITIONS,
    StructuralBreakMonitor,
)

TRIALS = int(sys.argv[1]) if len(sys.argv) > 1 else 200
N = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
SEED = 20260830
CONSENSUS_MIN = 2

mon = StructuralBreakMonitor(short_window=10)
rng = np.random.default_rng(SEED)

t0 = _time.time()
breakout = 0
high_total = 0
level_total = 0
unavailable = 0

for trial in range(TRIALS):
    n_high = 0
    for _pos in POSITIONS:
        seq = rng.integers(0, 10, size=N).astype(int)  # 纯均匀随机，无任何结构
        ce = mon._conditional_edge_test(seq)
        if not ce.get("available"):
            unavailable += 1
            continue
        level_total += 1
        if ce.get("current_structure_level") == "high":
            n_high += 1
            high_total += 1
    if n_high >= CONSENSUS_MIN:
        breakout += 1

elapsed = _time.time() - t0
p_high = high_total / max(level_total, 1)
p_break = breakout / TRIALS

theory_pos = 1.0 / 3.0
theory_break = 1.0 - (2 / 3) ** 5 - 5 * (1 / 3) * (2 / 3) ** 4

print("=" * 62)
print("Layer C 纯随机(i.i.d.)蒙特卡洛 —— 零假设下误报率实测")
print("=" * 62)
print(f"  试验次数        : {TRIALS}")
print(f"  每位置序列长度  : {N}")
print(f"  共识阈值        : {CONSENSUS_MIN} 个位置同时 high")
print(f"  耗时            : {elapsed:.1f}s")
print("-" * 62)
print(f"  单位置 P(high) 实测 : {p_high:.3%}   理论(1/3): {theory_pos:.3%}")
print(f"  系统 P(breakout)实测: {p_break:.3%}   理论     : {theory_break:.3%}")
print("  设计文档声称误报率  : 1.18%")
print("-" * 62)
verdict = "❌ 伪信号确认：纯随机数据下高频误报，Layer C 同义反复成立" if p_break > 0.35 else "✅ 未见同义反复"
print(f"  判定: {verdict}")
if unavailable:
    print(f"  (注: {unavailable} 次调用返回 unavailable，未计入)")
print("=" * 62)
