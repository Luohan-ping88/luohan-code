# -*- coding: utf-8 -*-
"""配套诊断：各零分布臂的「累计边际离散度」测量（<5s），用于定位 Δ_null 的偏倚来源

背景：p1-prereg-v2 的置换零分布均值 = +0.00318，而三组无时序结构的合成零分布
（uniform / empirical / boot_rows）全部更低。本脚本测量「评估窗内累计边际 phat 的
离散度」，检验假设：Δ 与该离散度单调反向（离散度越高 ⇒ 静态边际基准越强 ⇒ Δ 越低）。

结论（2026-10-01 实测，10 reps/臂）：
    permut 0.5098 < uniform 0.5147 < empirical 0.5720 < boot_rows 0.6126 pp
    真实序列 0.6017 pp
与 Δ_null 的排序（+0.00318 > +0.00093 > -0.00177 > -0.00453）完全反向单调 ⇒ 假设成立。
置换（无放回）的有限总体校正 FPC=(T-i)/(T-1) 系统性压低了累计前缀的方差，
从而削弱零分布下的静态边际基准、抬高 Δ_null ⇒ 置换零分布对本统计量**偏保守**。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"F:/PL5")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location(
    "p1_prereg_v2_multifold", ROOT / "scripts" / "p1_prereg_v2_multifold.py"
)
v2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v2)

EVAL_LO, EVAL_HI = 738, 7738  # 与 v2 折覆盖索引一致


def spread(Y: np.ndarray) -> tuple[float, float]:
    """返回 (全样本已实现边际离散度 pp, 评估窗内累计 phat 离散度均值 pp)"""
    T, NPOS = Y.shape
    c = np.bincount(Y.ravel(), minlength=10).astype(np.float64)
    full = float((c / c.sum()).std(ddof=0)) * 100
    acc = []
    for p in range(NPOS):
        o = np.zeros((T, 10))
        o[np.arange(T), Y[:, p]] = 1.0
        C = np.vstack([np.zeros((1, 10)), np.cumsum(o, axis=0)[:-1]])
        ph = C / np.maximum(np.arange(T, dtype=float), 1)[:, None]
        acc.append(ph[EVAL_LO:EVAL_HI].std(axis=1).mean())
    return full, float(np.mean(acc)) * 100


def main() -> int:
    _, digits = v2.load_history()
    T, NPOS = digits.shape
    counts = np.bincount(digits.ravel(), minlength=10).astype(np.float64)
    emp = counts / counts.sum()
    rng = np.random.default_rng(20261001)

    print("%-10s %14s %20s" % ("arm", "full_spread_pp", "window_phat_spread_pp"))
    fs, ws = spread(digits)
    print("%-10s %14.4f %20.4f  <- 真实序列（参照）" % ("real", fs, ws))
    arms = {
        "uniform": lambda: rng.choice(10, size=(T, NPOS), p=np.full(10, 0.1)).astype(np.int64),
        "empirical": lambda: rng.choice(10, size=(T, NPOS), p=emp).astype(np.int64),
        "boot_rows": lambda: digits[rng.integers(0, T, size=T)],
        "permut": lambda: digits[rng.permutation(T)],
    }
    for name, gen in arms.items():
        fs, ws = np.mean([spread(gen()) for _ in range(10)], axis=0)
        print("%-10s %14.4f %20.4f" % (name, fs, ws))
    print()
    print("Δ_null 对照（v2/诊断实测）：permut +0.00318 / uniform +0.00093 / "
          "empirical -0.00177 / boot_rows -0.00453")
    return 0


if __name__ == "__main__":
    sys.exit(main())
