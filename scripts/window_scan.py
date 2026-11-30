#!/usr/bin/env python3
"""窗口扫描实验: 为范式二找"可靠稳定"的窗口集合。

数据驱动, 不拍脑袋:
  (1) 特异性: 用真实 7700 期历史作为"真均匀"基线, 滚回测每个窗口在滑动
      终点上的 FDR 误报率 (即真实均匀段里有多频繁被误判为 breakout)。
      期望: 越短的窗噪声越大 -> 误报率越高; 需要找到"误报可控"的窗。
  (2) 敏感性: 在历史尾部注入一段已知偏离 (某 digit 超频聚集), 测各窗能否
      在注入段内捕获, 以及"捕获滞后几期"。
  (3) 稳定性: 同一窗口在不同历史时期 (多起点) 的误报率方差 -> 选方差小的。

输出推荐窗口集合 (短/中/长 三层互补)。
"""
import logging  # noqa: F401  # O-32 保留历史导入
import os

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from pathlib import Path as _p5_Path

import numpy as np
from scipy.stats import chisquare

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.evaluation.walkforward_evaluator import fdr_bh  # noqa: E402
from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
HIST = os.path.join("data", "raw", "pl5_history.txt")
CANDIDATE_WINDOWS = [10, 15, 20, 30, 45, 60]


def load_digits():
    cols = {p: [] for p in POSITIONS}
    with open(HIST, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                ds = [int(parts[2 + i]) for i in range(5)]
            except (ValueError, IndexError):
                get_logger(__name__).warning('[silent-except] scripts/window_scan.py:L35 in load_digits: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
            for pos, d in zip(POSITIONS, ds):
                cols[pos].append(d)
    return {p: np.asarray(v, dtype=int) for p, v in cols.items()}


def short_chi(seq, w):
    if len(seq) < w:
        return 1.0, 0.0
    tail = seq[-w:]
    counts = np.bincount(tail, minlength=10).astype(float)
    expected = np.full(10, w / 10.0)
    chi2, p = chisquare(counts, expected)
    z = (chi2 - 9.0) / np.sqrt(18.0)
    return float(p), float(z)


def fdr_significant(pvals, alpha=0.05):
    if not pvals:
        return [], []
    rej, adj = fdr_bh(pvals)
    return rej, adj


def main():
    digits = load_digits()
    n_total = len(digits["wan"])
    print(f"历史期数 = {n_total}, 候选窗口 = {CANDIDATE_WINDOWS}")

    # ============ (1) 特异性: 真实均匀段滚回测误报率 ============
    # 滑动终点 t (从 200 期到末尾), 在每个 t 用"截至 t 的历史"做监测,
    # 看该窗口在真实均匀数据上被 FDR 判为显著的比例 (=误报率)
    # 注意: 真实数据整体均匀, 但局部可能有自然波动 -> 这恰好测"特异性"
    start = 500
    end = n_total - 1
    n_points = end - start + 1
    print(f"\n[1] 特异性扫描 (滑动终点 {start}..{end}, 共 {n_points} 个监测点)")
    print(f"{'窗口':>5} | {'误报率%':>8} | {'误报次数':>8} | {'最大z':>7} | {'误报期占比%':>10}")
    spec = {}
    for w in CANDIDATE_WINDOWS:
        false_alarms = 0
        max_z = 0.0
        for t in range(start, end + 1):
            pvals = []
            for pos in POSITIONS:
                seq = digits[pos][: t + 1]
                p, z = short_chi(seq, w)
                pvals.append(p)
                max_z = max(max_z, z)
            rej, _ = fdr_significant(pvals)
            # 误报: 真实数据下出现 FDR 显著 (偏离强度>0 才算 breakout)
            if rej.any():
                # 进一步确认确有 over 聚集 (与 monitor 判定一致)
                has_over = False
                for pos in POSITIONS:
                    seq = digits[pos][: t + 1]
                    if len(seq) >= w:
                        tail = seq[-w:]
                        counts = np.bincount(tail, minlength=10).astype(float)
                        if counts.max() > w / 10.0 + 0.5:
                            has_over = True
                            break
                if has_over:
                    false_alarms += 1
        rate = 100.0 * false_alarms / n_points
        spec[w] = rate
        print(f"{w:>5} | {rate:>8.2f} | {false_alarms:>8} | {max_z:>7.2f} | "
              f"{100.0 * false_alarms / n_points:>10.2f}")

    # ============ (2) 敏感性: 注入已知偏离, 测捕获与滞后 ============
    print("\n[2] 敏感性扫描 (在尾部注入 digit=7 超频聚集, 注入长度=40 期)")
    inject_digit = 7
    inject_len = 40
    base = digits["wan"].copy()
    print(f"{'窗口':>5} | {'捕获?':>6} | {'首捕滞后(期)':>12} | {'注入段内误报外窗口':>14}")
    sens = {}
    for w in CANDIDATE_WINDOWS:
        # 构造注入序列: 末尾 inject_len 期内 60% 为 digit7
        seq_inj = base.copy()
        inj_start = len(seq_inj) - inject_len
        n7 = int(inject_len * 0.6)
        idx7 = np.linspace(inj_start, len(seq_inj) - 1, n7, dtype=int)
        for i in idx7:
            seq_inj[i] = inject_digit
        # 滚回测: 注入段内每期测一次, 看何时首次捕获
        first_capture = None
        for t in range(inj_start, len(seq_inj)):
            seq = seq_inj[: t + 1]
            if len(seq) < w:
                continue
            p, z = short_chi(seq, w)
            if p < 0.05 and z > 0:
                # 确认 over 是 digit7
                tail = seq[-w:]
                counts = np.bincount(tail, minlength=10).astype(float)
                if counts[inject_digit] > w / 10.0 + 0.5:
                    first_capture = t - inj_start
                    break
        sens[w] = first_capture
        cap = "YES" if first_capture is not None else "NO"
        lag = first_capture if first_capture is not None else -1
        print(f"{w:>5} | {cap:>6} | {lag:>12} | {'-':>14}")

    # ============ (3) 稳定性: 多起点误报率方差 ============
    print("\n[3] 稳定性扫描 (10 个历史子段, 各段误报率方差)")
    print(f"{'窗口':>5} | {'各段误报率%':>30} | {'方差':>8}")
    stab = {}
    n_seg = 10
    seg_len = (end - start + 1) // n_seg
    for w in CANDIDATE_WINDOWS:
        seg_rates = []
        for s in range(n_seg):
            a = start + s * seg_len
            b = a + seg_len - 1
            fa = 0
            np_ = b - a + 1
            for t in range(a, b + 1):
                pvals = []
                for pos in POSITIONS:
                    p, _ = short_chi(digits[pos][: t + 1], w)
                    pvals.append(p)
                rej, _ = fdr_significant(pvals)
                if rej.any():
                    has_over = False
                    for pos in POSITIONS:
                        seq = digits[pos][: t + 1]
                        if len(seq) >= w:
                            tail = seq[-w:]
                            counts = np.bincount(tail, minlength=10).astype(float)
                            if counts.max() > w / 10.0 + 0.5:
                                has_over = True
                                break
                    if has_over:
                        fa += 1
            seg_rates.append(100.0 * fa / np_)
        var = float(np.var(seg_rates))
        stab[w] = var
        print(f"{w:>5} | {[round(r, 2) for r in seg_rates]!s:>30} | {var:>8.3f}")

    # ============ 综合推荐 ============
    print("\n========== 综合推荐 ==========")
    print("特异性越低越好(误报少); 敏感性=捕获且滞后小; 稳定性=方差小")
    # 评分: 误报率<5% 且 敏感性捕获 且 方差<1.0 -> 可靠
    for w in CANDIDATE_WINDOWS:
        ok_spec = spec[w] < 5.0
        ok_sens = sens[w] is not None and sens[w] >= 0
        ok_stab = stab[w] < 1.0
        verdict = "可靠" if (ok_spec and ok_sens and ok_stab) else (
            "仅特异性偏宽" if (not ok_spec and ok_sens) else "不推荐")
        print(f"  窗口 {w:>3}: 特异性={spec[w]:.2f}% 敏感性滞后={sens[w]} "
              f"稳定性方差={stab[w]:.3f} -> {verdict}")


if __name__ == "__main__":
    main()
