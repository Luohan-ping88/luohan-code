"""频谱/周期候选特征生成器（确定性、无泄漏）。

背景：BSTS 频谱分解诊断（results/bsts_spectral_20260805.json）发现
  - wan 在周期 5 处 max_SNR=27.8
  - qian 在周期 2 处 max_SNR=29.3
越过白噪声蒙特卡洛 MC99 阈值，但功率占比≈0.000%（噪声本底疑似假阳性）。
本模块把这两个候选实现为**确定性周期特征**，供 OOS 增益门严格检验。

关键性质（无未来泄漏）：特征只依赖"开奖期序号 t"（t 在预测时已知，
等价于彩票机第 t 次摇号），绝不使用第 t 期或未来的 digit 值。
因此对 t 行而言，这些列是可观测的、可复现的，不构成前瞻泄漏。

默认候选（来自频谱诊断）：
  - ('wan', 5)   万位周期 5
  - ('qian', 2)  千位周期 2（交替/奇偶相位）
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

# 项目根目录：src/core/features/cyclic_features.py 上溯 4 级
# 修复 P1-1 同类问题：原为 3 级导致 ROOT=F:/PL5/src，demo 读错 data 路径
ROOT = Path(__file__).resolve().parent.parent.parent.parent

# 默认频谱候选（period 取自 BSTS 频谱诊断的显著峰值）
DEFAULT_CYCLIC_CANDIDATES = [
    ("wan", 5),
    ("qian", 2),
]

HARMONICS = [1, 2, 3]  # 基频 + 2 个谐波，覆盖非正弦周期形态


def add_cyclic_features(
    df: pd.DataFrame,
    candidates: list[tuple[str, int]] | None = None,
    harmonics: list[int] | None = None,
) -> pd.DataFrame:
    """在 df 上追加确定性周期谐波特征（就地返回新 DataFrame）。

    Args:
        df: 含行索引（即开奖期序号）的数据框；通常传入 pl5_processed.csv 读取后的 df。
        candidates: [(position, period), ...]，默认 DEFAULT_CYCLIC_CANDIDATES。
        harmonics: 谐波阶数，默认 [1,2,3]。
    Returns:
        追加了 `cyc_{pos}_p{period}_h{h}_sin/cos` 列的 DataFrame。
    """
    if candidates is None:
        candidates = DEFAULT_CYCLIC_CANDIDATES
    if harmonics is None:
        harmonics = HARMONICS
    out = df.copy()
    t = np.arange(len(out), dtype=float)  # 开奖期序号（0-based）
    for pos, period in candidates:
        if pos not in df.columns:
            # 仅当该位置列存在时才生成（否则跳过，保证健壮）
            continue
        for h in harmonics:
            w = 2.0 * np.pi * h / period
            out[f"cyc_{pos}_p{period}_h{h}_sin"] = np.sin(w * t)
            out[f"cyc_{pos}_p{period}_h{h}_cos"] = np.cos(w * t)
    return out


def cyclic_feature_columns(
    candidates: list[tuple[str, int]] | None = None,
    harmonics: list[int] | None = None,
) -> list[str]:
    """返回（不依赖数据）将生成的全部列名，便于特征选择/排除。"""
    if candidates is None:
        candidates = DEFAULT_CYCLIC_CANDIDATES
    if harmonics is None:
        harmonics = HARMONICS
    cols = []
    for pos, period in candidates:
        for h in harmonics:
            cols.append(f"cyc_{pos}_p{period}_h{h}_sin")
            cols.append(f"cyc_{pos}_p{period}_h{h}_cos")
    return cols


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(ROOT))
    d = pd.read_csv(ROOT / "data/processed/pl5_processed.csv")
    d2 = add_cyclic_features(d)
    print("原始列数:", d.shape[1], "-> 追加后:", d2.shape[1])
    print("新增列:", cyclic_feature_columns())
