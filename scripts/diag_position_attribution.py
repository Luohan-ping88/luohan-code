"""位置×模型 Top-8 命中归因诊断（只读）

目的：定位「千位后30期 top-8 覆盖 0.600」是哪个模型拖累。
数据源：
  - data/archive/raw_model_scores.jsonl  逐期逐位置×6模型的原始概率向量（final_prediction 落盘）
  - data/raw/pl5_history.txt             实际开奖
输出：模型×位置 命中矩阵 + 二项检验（H0: p=0.80 随机基线）。

用法：
  venv/Scripts/python.exe scripts/diag_position_attribution.py          # 全部样本
  venv/Scripts/python.exe scripts/diag_position_attribution.py --focus qian
"""

import json
import logging  # noqa: F401  # O-32 保留历史导入
import os
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from collections import defaultdict
from math import comb
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def load_draws():
    """期号 -> {位置: 数字}"""
    draws = {}
    p = os.path.join(ROOT, "data", "raw", "pl5_history.txt")
    for line in open(p, encoding="utf-8", errors="replace"):
        parts = line.strip().split()
        if len(parts) < 7:
            continue
        try:
            period = int(parts[0])
            digits = [int(c) for c in parts[2:7]]
        except (ValueError, IndexError):
            get_logger(__name__).warning('[silent-except] scripts/diag_position_attribution.py:L40 in load_draws: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
            continue
        if len(digits) == 5:
            draws[period] = dict(zip(POSITIONS, digits))
    return draws


def main():
    focus = None
    if "--focus" in sys.argv:
        focus = sys.argv[sys.argv.index("--focus") + 1]

    draws = load_draws()
    scores_path = os.path.join(ROOT, "data", "archive", "raw_model_scores.jsonl")
    if not os.path.exists(scores_path):
        print("缺 data/archive/raw_model_scores.jsonl")
        return 1

    recs = []
    with open(scores_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                recs.append(json.loads(line))
            except json.JSONDecodeError:
                get_logger(__name__).warning('[silent-except] scripts/diag_position_attribution.py:L66 in main: json.JSONDecodeError 异常被静默吞掉，已留痕', exc_info=True)
                continue

    periods = sorted({r["period"] for r in recs})
    print(f"归因样本: {len(recs)} 条记录, 期号 {periods[0]}~{periods[-1]} (共{len(periods)}期)")
    print("(注意: raw_model_scores 仅近期落盘, 样本窗小于 verified_predictions 的60期)\n")

    # 命中矩阵: model -> pos -> [hits, total]
    stats = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    flat_dist = defaultdict(int)  # 退化模型检测（概率向量完全均匀）
    for r in recs:
        pos, period = r["position"], r["period"]
        actual = draws.get(period, {}).get(pos)
        if actual is None:
            continue
        for m in MODELS:
            probs = r.get(f"p_{m}")
            if not probs or len(probs) != 10:
                continue
            stats[m][pos][1] += 1
            top8 = sorted(range(10), key=lambda d: -probs[d])[:8]
            if actual in top8:
                stats[m][pos][0] += 1
            if max(probs) - min(probs) < 1e-9:
                flat_dist[m] += 1

    def binom_p(h, n, p=0.8):
        if n <= 0:
            return 1.0
        return sum(comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(h + 1))

    header = f"{'模型':<14}" + "".join(f"{p:>12}" for p in POSITIONS) + f"{'全位置':>12}"
    print(header)
    print("-" * len(header))
    for m in MODELS:
        row = f"{m:<14}"
        tot_h = tot_n = 0
        for pos in POSITIONS:
            h, n = stats[m][pos]
            tot_h += h
            tot_n += n
            rate = h / n if n else 0
            flag = ""
            if n >= 10:
                pv = binom_p(h, n)
                if pv < 0.05:
                    flag = "*"  # 显著低于随机基线
            row += f"{h}/{n}={rate:.2f}{flag:>1}".rjust(12)
        row += f"{tot_h}/{tot_n}={tot_h/tot_n:.2f}".rjust(12) if tot_n else "N/A"
        print(row)
    print("\n* = 二项检验 P(X≤命中数|p=0.8) < 0.05（显著低于随机基线）")

    if flat_dist:
        print("\n⚠ 退化检测（概率向量完全均匀=无信息模型）:")
        for m, c in sorted(flat_dist.items(), key=lambda kv: -kv[1]):
            if c > 0:
                print(f"  {m}: {c}/{len(recs)} 条记录输出均匀分布")

    if focus:
        print(f"\n=== 聚焦 {focus} ===")
        actuals = [(p, draws[p][focus]) for p in periods if p in draws]
        print(f"开奖数字: {' '.join(f'{p}:{d}' for p, d in actuals[-10:])}")
        for m in MODELS:
            h, n = stats[m][focus]
            if n:
                print(f"  {m:<14} {h}/{n} = {h/n:.3f}  P(X≤{h}|p=0.8,n={n}) = {binom_p(h,n):.4f}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
