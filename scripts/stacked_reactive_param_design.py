"""叠套检验反应点参数设计分析（window_drift 叠套层，客户指令：最低 5 期及以上叠套）。

对 (叠套步长 s, 差值阈值 t, 确认步数 r) 组合做 Bin(s,0.1) 精确枚举：
  - p_single  = P(|n_in − n_out| ≥ t)，单步过线零假设概率（精确枚举）
  - p_confirm = p_single^r —— 独立性定理（W ≥ 3s 时相邻步消费数据段互不相交）
  - 期望反应点数 = 50 组 × 全历史步数 × p_confirm（零假设误报校准锚点）
  - 单次阶跃检出概率 = 1 − (1 − pw^r)^(W/s − 1)：滑动差分在阶跃后转折期
    （仅 W/s 步，出入窗分属新旧两态）有信号，之后差分均值归零——检出力
    上界受转折步数约束，这是本层的诚实能力边界（非"全历史每步都有信号"）。

只读计算；复跑：venv/Scripts/python.exe scripts/stacked_reactive_param_design.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

P0 = 0.1
N_HISTORY = 7739
WINDOW = 30
N_PAIRS = 50
STRIDES = (5, 10)
DIFF_TS = {5: (2, 3, 4, 5), 10: (3, 4, 5, 6)}
CONFIRM_R = (2, 3)
DRIFT_DELTAS = (0.10, 0.20, 0.40)  # 阶跃幅度：+10pp / +20pp / +40pp（结构性突变）


def bin_pmf(s: int, p: float) -> np.ndarray:
    k = np.arange(s + 1)
    logc = np.array([math.log(math.comb(s, i)) for i in range(s + 1)], dtype=float)
    return np.exp(logc + k * math.log(p) + (s - k) * math.log(1 - p))


def diff_tail(s: int, t: int, p_in: float, p_out: float) -> float:
    """P(|Bin(s,p_in) − Bin(s,p_out)| ≥ t) 精确枚举。"""
    a, b = bin_pmf(s, p_in), bin_pmf(s, p_out)
    d = np.convolve(a, b[::-1])  # 下标 j → 值 j−s
    idx = np.arange(-s, s + 1)
    return float(d[np.abs(idx) >= t].sum())


def main() -> None:
    print(f"history n={N_HISTORY}, window W={WINDOW}（独立性前提 W≥3s 需 s≤{WINDOW // 3}）\n")
    hdr = (
        f"{'s':>3} {'t':>2} {'r':>2} {'p_single':>10} {'p_confirm':>10} "
        f"{'步数L':>6} {'零假设期望反应点':>9} {'阶跃+10pp检出':>12} {'+20pp':>8} {'+40pp':>8}"
    )
    print(hdr)
    print("-" * len(hdr))
    for s in STRIDES:
        if s > WINDOW // 3:
            continue
        n_steps = (N_HISTORY - WINDOW) // s  # L = 全历史可滑步数
        n_trans = WINDOW // s - 1  # 单次阶跃的转折相邻步对数（信号窗口）
        for t in DIFF_TS[s]:
            p_single = diff_tail(s, t, P0, P0)
            for r in CONFIRM_R:
                p_confirm = p_single**r
                exp_react = N_PAIRS * n_steps * p_confirm
                dets = []
                for delta in DRIFT_DELTAS:
                    pw = diff_tail(s, t, P0 + delta, P0)
                    det = 1.0 - (1.0 - pw**r) ** max(n_trans, 1)
                    dets.append(det)
                print(
                    f"{s:>3} {t:>2} {r:>2} {p_single:>10.3e} {p_confirm:>10.3e} "
                    f"{n_steps:>6} {exp_react:>9.3f} {dets[0]:>12.4f} {dets[1]:>8.4f} {dets[2]:>8.4f}"
                )


if __name__ == "__main__":
    main()
