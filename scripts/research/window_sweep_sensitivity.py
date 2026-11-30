"""
窗口切片灵敏度/稳定性扫描 (Window-Slice Sensitivity & Stability Sweep)
=============================================================
【只读·离线·不进生产链】客户 2026-09-02 要求：对开奖数据做窗口切片检测，
范围从 5 期到 60 期 (5,6,7,...,60)，确认"更稳定和灵敏度更优"的数据窗口是哪些。

本脚本对每一个窗口 W∈[5,60] 计算两类读数，逐窗口横向对照：

  A. 数字级偏离 (digit-level, 对齐 StructuralBreakMonitor 的 10 期卡方)
     - mean_z(W): 每窗口单样本卡方偏离强度 z 的均值 = 该窗口"看得见多少偏振"
     - std_z(W) : z 的跨窗口标准差 = 该窗口偏离读数的【稳定性】(越小越稳定)

  B. 奇偶/大小块级 (parity / bigsmall, 对齐 pl5_local_window_predictive)
     - dev(W): 块内占比偏离 0.5 的均值 = 该窗口"看得见多少奇偶/大小失衡"
     - |r|(W): 块间 lag-1 相关(方向性)
     - p_best(W): 5 位置×2 特征中最小的置换 p(灵敏度: 越小越灵敏)

读数用途(诚实说明)：
  - 全部窗口在 FDR 下均不显著(未达准入门，未显出"可利用边缘")，所以本表**不是**找"能下注的窗口"。
  - 但不同窗口的【可检测偏振幅度】和【读数稳定性】不同：系统作为"变化感知器"
    应优先盯住"偏振幅度大 + 读数稳"的窗口 —— 那里一旦真出现物理漂移，最容易被看见。
  - 这是把"观察尺度选择"从拍脑袋变成数据驱动。

方法：无泄漏(窗口严格在目标期之前)；奇偶/大小块级相关走块置换零分布(与
pl5_local_window_predictive.py 一致，但本脚本只取灵敏度/稳定性摘要，不重复 FDR)。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # O-32 保留历史导入
import os

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
import time
from pathlib import Path as _p5_Path

import numpy as np

_p5_root = _p5_Path(__file__).resolve().parents[2]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
WS = list(range(5, 61))          # 5..60
N_PERM = 1500


def load_series() -> dict[str, np.ndarray]:
    path = os.path.join(ROOT, "data", "raw", "pl5_history.txt")
    cols: dict[str, list[int]] = {p: [] for p in POSITIONS}
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                int(parts[0])
                ds = [int(parts[2 + i]) for i in range(5)]
            except (ValueError, IndexError):
                get_logger(__name__).warning('[silent-except] scripts/research/window_sweep_sensitivity.py:L55 in load_series: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
            for p, d in zip(POSITIONS, ds):
                cols[p].append(d)
    return {p: np.asarray(cols[p], dtype=int) for p in POSITIONS}


def rolling_counts(seq: np.ndarray, W: int) -> np.ndarray:
    n = len(seq)
    oh = np.zeros((n, 10), dtype=np.float64)
    oh[np.arange(n), seq] = 1.0
    cum = np.vstack([np.zeros((1, 10)), np.cumsum(oh, axis=0)])
    C = cum[W:] - cum[:-W]            # 行 i -> 窗口 seq[i:W+i]
    m = len(seq) - W
    return C[:m]


def digit_z_stats(seq: np.ndarray, W: int) -> tuple:
    """返回该窗口逐块的偏离强度 z 序列 (mean, std)。"""
    C = rolling_counts(seq, W)       # (m, 10)
    expected = W / 10.0
    chi2 = np.sum((C - expected) ** 2 / expected, axis=1)
    z = (chi2 - 9.0) / np.sqrt(18.0)     # df=9, 近似正态
    return float(z.mean()), float(z.std())


def block_stats(seq: np.ndarray, W: int, kind: str, rng: np.random.Generator) -> dict:
    b = (seq % 2 == 1) if kind == "parity" else (seq >= 5)
    b = b.astype(float)
    nb = len(b) // W
    if nb < 6:
        return {"dev": 0.0, "r": 0.0, "p": 1.0}
    blocks = b[: nb * W].reshape(nb, W)
    f = blocks.mean(axis=1)
    dev = float(np.mean(np.abs(f - 0.5)))
    x, y = f[:-1], f[1:]
    r = float(np.corrcoef(x, y)[0, 1]) if np.std(x) > 0 and np.std(y) > 0 else 0.0
    # 块置换零分布
    np.arange(nb)
    perm = np.argsort(rng.random((N_PERM, nb)), axis=1)
    fp = f[perm].T
    xp, yp = fp[:-1], fp[1:]
    mx, my = xp.mean(0), yp.mean(0)
    cov = (xp * yp).mean(0) - mx * my
    sx, sy = xp.std(0), yp.std(0)
    denom = sx * sy
    perm_r = np.where(denom > 0, cov / denom, 0.0)
    p = float(np.mean(np.abs(perm_r) >= abs(r)))
    return {"dev": dev, "r": r, "p": p}


def main():
    t0 = time.time()
    rng = np.random.default_rng(20260902)
    series = load_series()
    n = len(series["wan"])
    print(f"[sweep] 载入 {n} 期, 窗口 5..60, {len(WS)} 个窗口")

    rows: list[dict] = []
    for Wi in WS:
        z_means, z_stds = [], []
        devs, rs, ps = [], [], []
        for pos in POSITIONS:
            zm, zs = digit_z_stats(series[pos], Wi)
            z_means.append(zm)
            z_stds.append(zs)
            for kind in ("parity", "bigsmall"):
                s = block_stats(series[pos], Wi, kind, rng)
                devs.append(s["dev"])
                rs.append(abs(s["r"]))
                ps.append(s["p"])
        row = {
            "W": Wi,
            "n_blocks": len(series["wan"]) // Wi,
            "digit_mean_z": round(float(np.mean(z_means)), 5),
            "digit_std_z": round(float(np.mean(z_stds)), 5),     # 稳定性: 越小越稳
            "parity_bigsmall_dev": round(float(np.mean(devs)), 5),  # 可见偏振幅度
            "abs_r_mean": round(float(np.mean(rs)), 5),
            "p_best": round(float(np.min(ps)), 4),               # 灵敏度: 越小越灵敏
        }
        rows.append(row)
        if Wi % 10 == 0:
            print(f"  W={Wi:2d} done  mean_z={row['digit_mean_z']:.3f} std_z={row['digit_std_z']:.3f} "
                  f"dev={row['parity_bigsmall_dev']:.3f} p_best={row['p_best']:.3f}", flush=True)

    # 稳定性/灵敏度综合秩(描述性, 不宣称显著)
    np.array([r['digit_mean_z'] for r in rows])
    sz_arr = np.array([r["digit_std_z"] for r in rows])
    dev_arr = np.array([r["parity_bigsmall_dev"] for r in rows])
    # 归一化: 观察幅度↑好, 读数波动↓好
    mag = (dev_arr - dev_arr.min()) / (dev_arr.max() - dev_arr.min() + 1e-9)
    stab = 1.0 - (sz_arr - sz_arr.min()) / (sz_arr.max() - sz_arr.min() + 1e-9)
    for r, m, s in zip(rows, mag, stab):
        r["monitor_score"] = round(float(0.6 * m + 0.4 * s), 4)

    out = {"n_periods": n, "windows": WS, "rows": rows,
           "elapsed_sec": round(time.time() - t0, 1)}
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    dst = os.path.join(ROOT, "results", "window_sweep_sensitivity_20260902.json")
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)

    # 最佳窗口(按 monitor_score)
    best = sorted(rows, key=lambda r: -r["monitor_score"])[:5]
    print(f"[sweep] 完成 {out['elapsed_sec']}s -> {dst}")
    print("  最佳监测窗口 (monitor_score 前5):",
          [(r["W"], r["monitor_score"]) for r in best])
    print("  p_best<0.05 的窗口数:", sum(1 for r in rows if r["p_best"] < 0.05))


if __name__ == "__main__":
    main()
