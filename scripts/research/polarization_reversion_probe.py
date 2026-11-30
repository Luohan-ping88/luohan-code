"""
偏振→回归 假说探针 (Polarization -> Reversion Probe)
====================================================
【只读·离线·不进生产链】本脚本不写任何 models/ 或 latest.json，仅读
data/raw/pl5_history.txt，输出报告到 results/。可安全在日循环运行期间执行。

命题 (用户 2026-09-02 提出)：
    摇奖机是物理性质，短期会出现"出号偏振"——某些数字出得多、某些出得少
    (奇偶/大小同理)；而长期分布是均匀的，会把偏振拉回来。
    => 偏振被拉回的过程就是机会。

本探针把这个命题拆成 4 组可证伪的检验，全部走 walk-forward + 置换零分布 + FDR-BH：

  T1 数字级方向性下注：
     用窗口 W 的频数排序，分别做
       REVERT  = 押 8 个"最少出现"的数字 (赌偏振回归)
       MOMENT  = 押 8 个"最多出现"的数字 (赌偏振延续)
     看下一期命中率 vs 基线 0.80。零分布 = 循环平移(保留数据自身序列结构)。
     复现并复核 Layer B 的 "over_digits 下期命中≈0.2" 读数。

  T2 数字级频数向量自回归：
     非重叠块，corr(块b的居中频数, 块b+1的居中频数)。
     r<0 = 回归(上块多的下块少)，r>0 = 动量。置换零分布=打乱块序。

  T3 奇偶/大小偏振回归：
     非重叠块，f_b = 块内奇(大)占比。
     beta = (f_{b+1}-0.5) 对 (f_b-0.5) 的回归斜率；beta<0 = 回归。
     追加：偏振块之后，下一块的偏振是否"反号"(P(sign flip) 是否 > 0.5)。

  T4 ★决定性检验：累积偏离是否均值回归 (Hurst / 方差比)
     这区分两种截然不同的世界：
       H ≈ 0.5  -> 累积偏离是随机游走。长期"拉回"只是大数定律的【稀释效应】，
                   未来增量不会补偿过去偏离 => 没有机会 (赌徒谬误)。
       H < 0.5  -> 反持续(anti-persistent)，存在真实回复力 => 机会真实存在。
     用 方差比 VR(q) = Var(q期增量)/(q*Var(1期增量)) 与 R/S Hurst 双读。

判据 (沿用项目铁律)：
    显著性 = FDR-BH 通过 **且** 置换 p < 0.05 **且** 效应量有实际意义。
    未达准入门即不提权（仅作准入读数，不表示被判为噪声），绝不伪报。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # O-32 保留历史导入
import os
import sys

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
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
POS_CN = {"wan": "万", "qian": "千", "bai": "百", "shi": "十", "ge": "个"}

ALPHA = 0.05
N_PERM_BLOCK = 2000      # T2/T3 块置换次数
N_PERM_SHIFT = 1000      # T1 循环平移次数
BASELINE_TOP8 = 0.80


# ---------------------------------------------------------------- 数据
def load_series() -> dict[str, np.ndarray]:
    path = os.path.join(ROOT, "data", "raw", "pl5_history.txt")
    cols: dict[str, list[int]] = {p: [] for p in POSITIONS}
    periods: list[int] = []
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                per = int(parts[0])
                ds = [int(parts[2 + i]) for i in range(5)]
            except (ValueError, IndexError):
                get_logger(__name__).warning('[silent-except] scripts/research/polarization_reversion_probe.py:L79 in load_series: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
            periods.append(per)
            for p, d in zip(POSITIONS, ds):
                cols[p].append(d)
    order = np.argsort(np.asarray(periods))
    return {p: np.asarray(cols[p], dtype=int)[order] for p in POSITIONS}


# ---------------------------------------------------------------- 统计工具
def _norm_p(z: float) -> float:
    from math import erf, sqrt
    return 1.0 - erf(abs(z) / sqrt(2.0))  # 双侧 p


def _binom_z(k: int, n: int, p0: float) -> float:
    if n <= 0:
        return 0.0
    se = np.sqrt(p0 * (1.0 - p0) / n)
    if se <= 0:
        return 0.0
    return (k / n - p0) / se


def fdr_bh(pvals: list[float], alpha: float = ALPHA):
    p = np.asarray([x for x in pvals if x is not None], dtype=float)
    m = len(p)
    if m == 0:
        return np.array([], dtype=bool), np.array([])
    order = np.argsort(p)
    ranked = p[order]
    adj = ranked * m / (np.arange(m) + 1)
    adj = np.minimum.accumulate(adj[::-1])[::-1]
    adj = np.clip(adj, 0, 1)
    out = np.empty(m)
    out[order] = adj
    return out < alpha, out


def _rolling_counts(seq: np.ndarray, W: int) -> np.ndarray:
    """返回 counts[t] = seq[t-W:t] 的 10 维频数 (t 从 W 到 N)，严格无泄漏。"""
    n = len(seq)
    oh = np.zeros((n, 10), dtype=np.float64)
    oh[np.arange(n), seq.astype(int)] = 1.0
    cum = np.vstack([np.zeros((1, 10)), np.cumsum(oh, axis=0)])
    return cum[W:] - cum[:-W]  # 行 i 对应 t = W+i


# ---------------------------------------------------------------- T1
def t1_directional_bet(seq: np.ndarray, W: int, rng: np.random.Generator) -> dict:
    """押 8 个最冷/最热数字，看下一期命中率。零分布 = 循环平移。"""
    n = len(seq)
    if n < W + 200:
        return {"available": False}
    C = _rolling_counts(seq, W)              # 行 i -> 窗口 seq[i : W+i]
    target = seq[W:].astype(int)             # 目标 = seq[W+i], 严格在窗口之后(无泄漏)
    m = len(target)
    C = C[:m]                                # 对齐长度 (_rolling_counts 多出末行)
    if m < 200:
        return {"available": False}

    rows = np.arange(m)[:, None]
    flat = np.arange(m)                      # 一维索引 (配合 tt 做 [行, 列] 取值)
    order_asc = np.argsort(C, axis=1)        # 小 -> 大
    # 预计算两种 Top-8 掩码 (与 target 无关, 只依赖窗口 -> 全向量化)
    mask_rev = np.zeros((m, 10), dtype=bool)
    mask_rev[rows, order_asc[:, :8]] = True
    mask_mom = np.zeros((m, 10), dtype=bool)
    mask_mom[rows, order_asc[:, ::-1][:, :8]] = True

    def hit_rates(tt: np.ndarray) -> tuple:
        return float(mask_rev[flat, tt].mean()), float(mask_mom[flat, tt].mean())

    hr, hm = hit_rates(target)

    # 循环平移零分布: 保留数据序列结构, 仅破坏 (窗口 <-> 目标) 的对齐
    perm_rev = np.empty(N_PERM_SHIFT)
    perm_mom = np.empty(N_PERM_SHIFT)
    for it in range(N_PERM_SHIFT):
        s = int(rng.integers(1, n))          # 非零平移
        tt = np.roll(seq.astype(int), s)[W:]
        a, b = hit_rates(tt)
        perm_rev[it] = a
        perm_mom[it] = b
    p_rev = float(np.mean(np.abs(perm_rev - BASELINE_TOP8) >= abs(hr - BASELINE_TOP8)))
    p_mom = float(np.mean(np.abs(perm_mom - BASELINE_TOP8) >= abs(hm - BASELINE_TOP8)))

    # Layer B 复现: over_digits / under_digits 的"下期命中率"
    expected = W / 10.0
    over_mask = C > expected + 0.5
    under_mask = C < expected - 0.5
    hit_over = over_mask[flat, target].astype(float)
    hit_under = under_mask[flat, target].astype(float)
    base_over = float(over_mask.sum(axis=1).mean()) / 10.0
    base_under = float(under_mask.sum(axis=1).mean()) / 10.0

    return {
        "available": True,
        "W": W,
        "n_pred": int(m),
        "hit_revert": round(hr, 5),
        "hit_moment": round(hm, 5),
        "delta_revert": round(hr - BASELINE_TOP8, 5),
        "delta_moment": round(hm - BASELINE_TOP8, 5),
        "p_perm_revert": round(p_rev, 4),
        "p_perm_moment": round(p_mom, 4),
        "layerB_hit_over": round(float(hit_over.mean()), 5),
        "layerB_base_over": round(base_over, 5),
        "layerB_hit_under": round(float(hit_under.mean()), 5),
        "layerB_base_under": round(base_under, 5),
    }


# ---------------------------------------------------------------- T2
def t2_count_autocorr(seq: np.ndarray, W: int, rng: np.random.Generator) -> dict:
    """非重叠块频数向量的 lag-1 相关。r<0 = 回归。"""
    n = len(seq)
    nb = n // W
    if nb < 20:
        return {"available": False}
    blocks = seq[: nb * W].reshape(nb, W)
    C = np.zeros((nb, 10))
    for b in range(nb):
        C[b] = np.bincount(blocks[b], minlength=10)
    Cc = C - C.mean(axis=1, keepdims=True)      # 居中
    x = Cc[:-1].ravel()
    y = Cc[1:].ravel()
    r = float(np.corrcoef(x, y)[0, 1]) if np.std(x) > 0 and np.std(y) > 0 else 0.0

    perm = np.empty(N_PERM_BLOCK)
    idx = np.arange(nb)
    for it in range(N_PERM_BLOCK):
        Cp = C[rng.permutation(idx)]
        Cpc = Cp - Cp.mean(axis=1, keepdims=True)
        xp = Cpc[:-1].ravel()
        yp = Cpc[1:].ravel()
        perm[it] = np.corrcoef(xp, yp)[0, 1] if np.std(xp) > 0 and np.std(yp) > 0 else 0.0
    p_two = float(np.mean(np.abs(perm) >= abs(r)))
    p_rev = float(np.mean(perm <= r))            # 单侧: 更负
    return {
        "available": True, "W": W, "n_blocks": int(nb),
        "r_count_lag1": round(r, 5),
        "p_perm_two_sided": round(p_two, 4),
        "p_perm_reversion": round(p_rev, 4),
        "perm_r_mean": round(float(perm.mean()), 5),
        "perm_r_std": round(float(perm.std()), 5),
    }


# ---------------------------------------------------------------- T3
def t3_parity_bigsmall(seq: np.ndarray, W: int, kind: str, rng: np.random.Generator) -> dict:
    """块级奇偶/大小占比的 lag-1 回归斜率 + 偏振后反号率。"""
    if kind == "parity":
        b = (seq % 2 == 1).astype(float)
    else:
        b = (seq >= 5).astype(float)
    n = len(b)
    nb = n // W
    if nb < 20:
        return {"available": False}
    blocks = b[: nb * W].reshape(nb, W)
    f = blocks.mean(axis=1)                       # 块内占比
    d0 = f[:-1] - 0.5
    d1 = f[1:] - 0.5
    if np.var(d0) <= 0:
        return {"available": False}
    beta = float(np.cov(d0, d1)[0, 1] / np.var(d0))
    r = float(np.corrcoef(d0, d1)[0, 1])

    # 偏振块阈值 (置换零分布也用同一阈值, 保证可比)
    thr = 0.10

    perm_beta = np.empty(N_PERM_BLOCK)
    perm_r = np.empty(N_PERM_BLOCK)
    perm_flip = np.empty(N_PERM_BLOCK)
    idx = np.arange(nb)
    for it in range(N_PERM_BLOCK):
        fp = f[rng.permutation(idx)]
        a = fp[:-1] - 0.5
        c = fp[1:] - 0.5
        ssel = np.abs(a) >= thr
        perm_flip[it] = float(np.mean(np.sign(c[ssel]) != np.sign(a[ssel]))) if ssel.sum() >= 20 else np.nan
        if np.var(a) <= 0:
            perm_beta[it] = 0.0
            perm_r[it] = 0.0
            continue
        perm_beta[it] = float(np.cov(a, c)[0, 1] / np.var(a))
        perm_r[it] = float(np.corrcoef(a, c)[0, 1])
    p_two = float(np.mean(np.abs(perm_beta) >= abs(beta)))
    p_rev = float(np.mean(perm_beta <= beta))

    # 偏振后反号率: |d0| 超阈值时, 下一块是否反向
    sel = np.abs(d0) >= thr
    out = {"available": True, "W": W, "kind": kind, "n_blocks": int(nb),
           "beta": round(beta, 5), "r": round(r, 5),
           "p_perm_two_sided": round(p_two, 4), "p_perm_reversion": round(p_rev, 4),
           "perm_beta_std": round(float(perm_beta.std()), 5),
           "n_polarized": int(sel.sum())}
    if sel.sum() >= 20:
        flip = np.sign(d1[sel]) != np.sign(d0[sel])
        pr = float(flip.mean())
        k = int(flip.sum())
        nn = int(sel.sum())
        # 【2026-09-02 修正·严重】原用二项检验 vs p0=0.5 是【零分布设定错误】:
        # W=10 时 sign(d) 有大量 0 值(P(X=5)=0.246), "反号" 包含 "归零",
        # 理论无效概率 = P(X=5)+P(X<5) = 0.2461+0.3770 = 0.6230 (蒙特卡洛复核 0.6237),
        # 不是 0.5。用 0.5 做零分布会把纯 i.i.d. 数据判成 p<0.001 的"显著回归"
        # —— 即伪信号。现改为【块置换零分布】: 直接由置换得到 flip_rate 的零分布。
        pf = perm_flip[~np.isnan(perm_flip)]
        if len(pf) >= 100:
            p_flip_two = float(np.mean(np.abs(pf - pf.mean()) >= abs(pr - pf.mean())))
            p_flip_rev = float(np.mean(pf >= pr))     # 单侧: 回归更极端(更高反号率)
            out.update({
                "flip_rate": round(pr, 4), "n_flip": k, "n_polarized": nn,
                "null_flip_mean": round(float(pf.mean()), 4),
                "null_flip_std": round(float(pf.std()), 4),
                "p_flip_perm_two_sided": round(p_flip_two, 4),
                "p_flip_perm_reversion": round(p_flip_rev, 4),
            })
    return out


# ---------------------------------------------------------------- T5
def t5_polarization_memory(seq: np.ndarray, W: int, rng: np.random.Generator, max_lag: int = 5) -> dict:
    """★ 偏振记忆长度: 偏振状态本身有没有"记忆"? 有记忆才有可利用的时间窗。

    与 T2 的区别: T2 只看 lag-1; 本检验给出 lag=1..max_lag 的完整 ACF,
    直接读出"偏振能持续几个块" —— 这就是机会窗口的宽度。

    两个读数:
      dir_acf[τ]  = corr(居中频数向量_b, 居中频数向量_{b+τ})  方向性记忆
                    <0 -> 回归(上块多的下块少); >0 -> 动量(偏振延续)
      mag_acf[τ]  = corr(|z|_b, |z|_{b+τ})                    偏振强度的聚集性
                    >0 -> 偏振期会扎堆出现(波动聚集), 即使方向不可押,
                          "偏振期"本身也是可识别的状态(变化感知器的依据)
    零分布 = 打乱块序 (N_PERM_BLOCK 次)。
    """
    n = len(seq)
    nb = n // W
    if nb < max_lag + 20:
        return {"available": False}
    blocks = seq[: nb * W].reshape(nb, W)
    C = np.zeros((nb, 10))
    for b in range(nb):
        C[b] = np.bincount(blocks[b], minlength=10)
    expected = W / 10.0
    Cc = C - expected
    z = np.sqrt(np.sum((C - expected) ** 2, axis=1) / expected)   # 每个块的偏离强度

    def acf_dir(lag: int, Cx: np.ndarray) -> float:
        a = Cx[:-lag].ravel()
        b = Cx[lag:].ravel()
        if np.std(a) <= 0 or np.std(b) <= 0:
            return 0.0
        return float(np.corrcoef(a, b)[0, 1])

    def acf_mag(lag: int, zz: np.ndarray) -> float:
        a = zz[:-lag]
        b = zz[lag:]
        if np.std(a) <= 0 or np.std(b) <= 0:
            return 0.0
        return float(np.corrcoef(a, b)[0, 1])

    dir_acf = {str(t): round(acf_dir(t, Cc), 5) for t in range(1, max_lag + 1)}
    mag_acf = {str(t): round(acf_mag(t, z), 5) for t in range(1, max_lag + 1)}

    # 置换零分布
    idx = np.arange(nb)
    perm_dir = {str(t): [] for t in range(1, max_lag + 1)}
    perm_mag = {str(t): [] for t in range(1, max_lag + 1)}
    for _ in range(N_PERM_BLOCK):
        o = rng.permutation(idx)
        Cp = C[o] - expected
        zp = z[o]
        for t in range(1, max_lag + 1):
            perm_dir[str(t)].append(acf_dir(t, Cp))
            perm_mag[str(t)].append(acf_mag(t, zp))

    def p_two(vals, obs):
        arr = np.asarray(vals, dtype=float)
        return float(np.mean(np.abs(arr) >= abs(obs)))

    p_dir = {k: round(p_two(v, dir_acf[k]), 4) for k, v in perm_dir.items()}
    p_mag = {k: round(p_two(v, mag_acf[k]), 4) for k, v in perm_mag.items()}
    return {
        "available": True, "W": W, "n_blocks": int(nb),
        "dir_acf": dir_acf, "dir_p_perm": p_dir,
        "mag_acf": mag_acf, "mag_p_perm": p_mag,
        "mean_z": round(float(z.mean()), 4),
    }


# ---------------------------------------------------------------- T4 (决定性)
def t4_mean_reversion_strength(seq: np.ndarray, W_pol: int) -> dict:
    """★ 决定性: 累积偏离序列是随机游走(H≈0.5) 还是反持续(H<0.5)?

    构造 X_t = (截至 t 的窗口 W_pol 内, 该位置各 digit 的累积偏离向量) 的 L2 范数?
    不 —— 更直接: 取单个"代表性"标量偏离过程。

    做法: 对每个 digit d, 定义增量 u_t = 1{seq_t == d} - 0.1 (零均值, i.i.d. 下)。
    累积 S_t = sum_{s<=t} u_s (即该 digit 的累积超额次数)。
      · 若 i.i.d.        -> S_t 是随机游走, Var(S_t) = t * Var(u)  -> H = 0.5
      · 若存在回复力     -> S_t 反持续 (H < 0.5), 未来增量倾向抵消历史偏离
    对 10 个 digit 分别估计再汇总 (并做置换: 打乱 seq 顺序得 H 零分布)。

    读数:
      R/S Hurst (简化) + 方差比 VR(q) = Var(S_{t+q}-S_t) / (q * Var(S_{t+1}-S_t))
      VR(q) < 1 -> 反持续(回归); VR(q) = 1 -> 随机游走; VR(q) > 1 -> 趋势。
    """
    n = len(seq)
    if n < 1000:
        return {"available": False}
    rng = np.random.default_rng(20260902)

    def hurst_vr(sig: np.ndarray, qs=(2, 5, 10, 20, 50)) -> dict:
        S = np.cumsum(sig - sig.mean())
        d1 = np.diff(S)
        v1 = float(np.var(d1, ddof=1))
        if v1 <= 0:
            return {}
        vr = {}
        for q in qs:
            if len(S) <= q + 10:
                continue
            dq = S[q:] - S[:-q]
            vr[q] = float(np.var(dq, ddof=1) / (q * v1))
        # R/S 简化 Hurst: 用多尺度 std 的对数斜率
        scales = np.unique(np.logspace(0.7, np.log10(len(S) // 10), 12).astype(int))
        scales = scales[(scales >= 4) & (scales <= len(S) // 5)]
        if len(scales) < 4:
            hs = None
        else:
            rs = np.array([float(np.mean([np.std(S[j:j + s]) for j in range(0, len(S) - s, max(1, s))])) for s in scales])
            sl = np.polyfit(np.log(scales), np.log(np.maximum(rs, 1e-12)), 1)[0]
            hs = float(sl)
        return {"vr": {str(q): round(v, 4) for q, v in vr.items()}, "hurst_rs": None if hs is None else round(hs, 4)}

    # 真实数据: 对 10 个 digit 的偏离过程分别估计
    per_digit = []
    for d in range(10):
        u = (seq == d).astype(float)
        hd = hurst_vr(u)
        if hd:
            per_digit.append(hd)

    # 零分布: 打乱序列 (破坏一切时序结构 -> i.i.d. 基准)
    nperm = 200
    null_vr10 = []
    null_hurst = []
    for _ in range(nperm):
        sp = rng.permutation(seq)
        u = (sp == 5).astype(float)
        hd = hurst_vr(u)
        if hd and "10" in hd["vr"]:
            null_vr10.append(hd["vr"]["10"])
        if hd and hd["hurst_rs"] is not None:
            null_hurst.append(hd["hurst_rs"])

    def agg(key, sub=None):
        vals = []
        for h in per_digit:
            v = h.get(key)
            if v is None:
                continue
            if sub is not None:
                v = v.get(sub)
            if v is not None:
                vals.append(v)
        return vals

    vr10 = agg("vr", "10")
    hs = agg("hurst_rs")
    out = {
        "available": True,
        "n": int(n),
        "vr_q10_mean": round(float(np.mean(vr10)), 4) if vr10 else None,
        "vr_q10_by_digit": [round(v, 4) for v in vr10],
        "hurst_rs_mean": round(float(np.mean(hs)), 4) if hs else None,
        "hurst_rs_by_digit": [round(v, 4) for v in hs],
        "null_vr_q10_mean": round(float(np.mean(null_vr10)), 4) if null_vr10 else None,
        "null_vr_q10_p05": round(float(np.percentile(null_vr10, 5)), 4) if null_vr10 else None,
        "null_hurst_mean": round(float(np.mean(null_hurst)), 4) if null_hurst else None,
        "null_hurst_p05": round(float(np.percentile(null_hurst, 5)), 4) if null_hurst else None,
    }
    # 判读
    v = out["vr_q10_mean"]
    nv = out["null_vr_q10_mean"]
    if v is not None and nv is not None:
        out["verdict"] = (
            "反持续(存在回复力) -> 偏振会被主动拉回, 机会真实"
            if v < nv - 0.08 else
            ("趋势/持续 -> 偏振会延续" if v > nv + 0.08 else
             "与 i.i.d. 随机游走不可区分 -> 长期'拉回'仅是大数定律稀释, 无回复力, 无机会")
        )
    return out


# ---------------------------------------------------------------- 主流程
def main():
    t0 = time.time()
    rng = np.random.default_rng(20260902)
    series = load_series()
    n_periods = len(series["wan"])
    print(f"[probe] 载入 {n_periods} 期，位置 {POSITIONS}")

    out: dict = {"n_periods": n_periods, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}

    # ---- T1
    print("[probe] T1 数字级方向性下注 ...")
    t1 = {}
    for W in (10, 15, 20, 30):
        t1[W] = {pos: t1_directional_bet(series[pos], W, rng) for pos in POSITIONS}
    out["T1_directional_bet"] = t1

    # ---- T2
    print("[probe] T2 频数向量 lag-1 相关 ...")
    t2 = {}
    for W in (10, 15, 20, 30, 60):
        t2[W] = {pos: t2_count_autocorr(series[pos], W, rng) for pos in POSITIONS}
    out["T2_count_autocorr"] = t2

    # ---- T3
    print("[probe] T3 奇偶/大小偏振回归 ...")
    t3 = {}
    for W in (10, 15, 20, 30, 60, 150):
        t3[W] = {}
        for kind in ("parity", "bigsmall"):
            t3[W][kind] = {pos: t3_parity_bigsmall(series[pos], W, kind, rng) for pos in POSITIONS}
    out["T3_parity_bigsmall"] = t3

    # ---- T5
    print("[probe] T5 偏振记忆长度 (ACF lag 1..5) ...", flush=True)
    t5 = {}
    for W in (10, 20, 30):
        t5[W] = {pos: t5_polarization_memory(series[pos], W, rng) for pos in POSITIONS}
        print(f"         W={W} 完成", flush=True)
    out["T5_polarization_memory"] = t5

    # ---- T4
    print("[probe] T4 决定性: 累积偏离是否均值回归 ...", flush=True)
    out["T4_mean_reversion"] = {pos: t4_mean_reversion_strength(series[pos], 10) for pos in POSITIONS}

    # ---- FDR 汇总
    pvals, tags = [], []

    def add(tag, p):
        if p is not None:
            pvals.append(float(p))
            tags.append(tag)

    for W, d in t1.items():
        for pos, c in d.items():
            if c.get("available"):
                add(f"T1/W{W}/{pos}/revert", c["p_perm_revert"])
                add(f"T1/W{W}/{pos}/moment", c["p_perm_moment"])
    for W, d in t2.items():
        for pos, c in d.items():
            if c.get("available"):
                add(f"T2/W{W}/{pos}", c["p_perm_two_sided"])
    for W, d in t5.items():
        for pos, c in d.items():
            if c.get("available"):
                add(f"T5dir/W{W}/{pos}", c["dir_p_perm"]["1"])
                add(f"T5mag/W{W}/{pos}", c["mag_p_perm"]["1"])
    for W, d in t3.items():
        for kind, dd in d.items():
            for pos, c in dd.items():
                if c.get("available"):
                    add(f"T3/W{W}/{kind}/{pos}", c["p_perm_two_sided"])
                    if "p_flip_perm_two_sided" in c:
                        add(f"T3flip/W{W}/{kind}/{pos}", c["p_flip_perm_two_sided"])

    rej, adj = fdr_bh(pvals)
    out["fdr"] = {
        "n_tests": len(pvals),
        "n_reject": int(rej.sum()),
        "rejected": [{"tag": t, "p": p, "adj_p": float(a)} for t, p, a, r in zip(tags, pvals, adj, rej) if r],
    }
    out["elapsed_sec"] = round(time.time() - t0, 1)

    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    dst = os.path.join(ROOT, "results", "polarization_reversion_probe.json")
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
    print(f"[probe] 完成 {out['elapsed_sec']}s -> {dst}")
    print(f"[probe] FDR: {int(rej.sum())}/{len(pvals)} 通过")
    for r in out["fdr"]["rejected"]:
        print(f"        * {r['tag']}  p={r['p']}  adj_p={r['adj_p']:.4f}")
    return out


if __name__ == "__main__":
    main()
