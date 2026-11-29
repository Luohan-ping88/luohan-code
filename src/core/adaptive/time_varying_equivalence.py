"""时变层（只读审计工具，**不接生产主链**）：把"是否等价"换成"是否存在某些段偏离超带"。

三处根本差别（针对"全期等价/恒定"检验的盲区）
--------------------------------------------
1. **判据对象换了**：不问「全期偏差是否落在 ±0.5pp 带内」，
   而问「分段后是否存在某段的偏离超出该段样本量下的抽样带」。
2. **时域平均被取消**：分段后段内估计，不再把 7771 期压成一个数。
3. **样本外复现做准入门**：探索集找候选、验证集独立复现，杀掉 winner's curse
   （2026-11-07 实证：探索集 4.255pp 的最大偏离在样本外**反号**，0/3 复现）。

同时量化一个结构性事实：``±0.5pp`` 档 TOST 需 **22,258 期/格**，
实际 7,771 期 ⇒ **无论数据长什么样都不可能通过**（缺 2.86 倍）。
三值口径的唯一真源在 ``src/core/ssl_pretrain/feasibility.py``：
``UNDECIDABLE_AT_THIS_N`` 的两种取值都不携带关于数据的信息。

安全边界
--------
- 纯计算：无文件 I/O、无环境变量、不写任何状态、不产生生产权重。
- 变点零分布用**参数自助**（H0 = 各格 i.i.d. 均匀 1/10）。该零分布偏**保守**
  （比真实 H0 产生更多虚假变点 ⇒ 零分布更宽 ⇒ 判 FAIL 更稳健）。
- ``n_perm`` / ``n_boot`` 是**预注册常量**，结果对种子敏感 ⇒ 报告必须写明两者。

CLI 入口见 ``scripts/short_term_tv_audit.py``（``--mode s2``）。
"""

from __future__ import annotations

import math

import numpy as np

try:
    from scipy.stats import norm
    _HAS_SCIPY = True
except Exception:  # pragma: no cover
    _HAS_SCIPY = False

Z_95 = 1.6448536269514722
Z_80 = 0.8416212335729143


# ---------------------------------------------------------------- TOST 可行性


def ci_halfwidth_pp(p: float, n: int, alpha: float = 0.05) -> float:
    z = Z_95 if not _HAS_SCIPY else float(norm.ppf(1 - alpha / 2))
    return 100.0 * z * math.sqrt(max(p * (1 - p), 0.0) / n)


def tost_n_required(margin_pp: float, p: float = 0.10, alpha: float = 0.05,
                    power: float = 0.80) -> int:
    """单样本比例 vs 固定参照 0.1 的 TOST 所需样本量（单格）。"""
    za = Z_95 if not _HAS_SCIPY else float(norm.ppf(1 - alpha))
    zb = Z_80 if not _HAS_SCIPY else float(norm.ppf(power))
    d = margin_pp / 100.0
    return int(math.ceil(((za + zb) ** 2) * p * (1 - p) / (d * d)))


def tost_pvalue(k: int, n: int, ref: float, margin: float) -> float:
    """TOST：等价与否由 max(两个单侧 p) < alpha 判定（正态近似）。"""
    if n <= 0:
        return 1.0
    phat = k / n
    se = math.sqrt(max(phat * (1 - phat), 1e-12) / n)
    z_lo = (phat - ref + margin) / se
    z_hi = (phat - ref - margin) / se
    p_lo = 1.0 - (0.5 * (1 + math.erf(z_lo / math.sqrt(2))))
    p_hi = 0.5 * (1 + math.erf(z_hi / math.sqrt(2)))
    return max(p_lo, p_hi)


def rolling_tost_feasibility(X: np.ndarray, windows=(30, 60, 120, 200, 500),
                             margins=(0.5, 1.0, 2.0), alpha: float = 0.05) -> dict:
    """各窗口 × 各 margin 下，50 格中判为"等价"的比例。"""
    n, npos = X.shape
    out = {}
    for w in windows:
        if w > n:
            continue
        counts = np.zeros((n - w + 1, npos, 10))
        for j in range(npos):
            oh = np.zeros((n, 10))
            oh[np.arange(n), X[:, j]] = 1.0
            cs = np.concatenate([np.zeros((1, 10)), np.cumsum(oh, axis=0)])
            ends = np.arange(w, n + 1)
            counts[:, j, :] = cs[ends] - cs[ends - w]
        rec = {"n_windows": int(counts.shape[0]),
               "ci_halfwidth_pp": round(ci_halfwidth_pp(0.10, w), 3)}
        for mg in margins:
            eq = 0
            tot = 0
            for i in range(0, counts.shape[0], max(1, counts.shape[0] // 400)):
                for j in range(npos):
                    for d in range(10):
                        k = int(counts[i, j, d])
                        eq += int(tost_pvalue(k, w, 0.10, mg / 100.0) < alpha)
                        tot += 1
            rec[f"tost_pass_ratio_pm{mg}pp"] = round(eq / tot, 5) if tot else None
        out[str(w)] = rec
    return out


# ---------------------------------------------------------------- 变点分段


def _binom_ll(k: float, n: float, p: float) -> float:
    if n <= 0:
        return 0.0
    p = min(max(p, 1e-9), 1 - 1e-9)
    k = min(max(k, 0.0), n)
    return k * math.log(p) + (n - k) * math.log(1 - p)


def best_split(ones: np.ndarray, min_seg: int) -> tuple[int | None, float]:
    n = ones.size
    if n < 2 * min_seg:
        return None, 0.0
    cs = np.concatenate([[0.0], np.cumsum(ones)])
    tot = float(cs[-1])
    ll0 = _binom_ll(tot, float(n), tot / n)
    ks = np.arange(min_seg, n - min_seg + 1)
    k1 = cs[ks]
    n1 = ks.astype(float)
    n2 = n - n1
    k2 = tot - k1
    p1 = np.clip(k1 / n1, 1e-9, 1 - 1e-9)
    p2 = np.clip(k2 / n2, 1e-9, 1 - 1e-9)
    ll1 = k1 * np.log(p1) + (n1 - k1) * np.log(1 - p1)
    ll2 = k2 * np.log(p2) + (n2 - k2) * np.log(1 - p2)
    g = 2.0 * (ll1 + ll2 - ll0)
    i = int(np.argmax(g))
    return int(ks[i]), float(g[i])


def segment_series(ones: np.ndarray, min_seg: int, max_cp: int = 4,
                   use_bic: bool = True) -> list[tuple[int, int]]:
    segs = [(0, int(ones.size))]
    for _ in range(max_cp):
        best = None
        for si, (a, b) in enumerate(segs):
            k, g = best_split(ones[a:b], min_seg)
            if k is None:
                continue
            thr = math.log(b - a) if use_bic else 3.8415
            if g > thr and (best is None or g > best[0]):
                best = (g, si, a + k)
        if best is None:
            break
        _, si, cp = best
        a, b = segs[si]
        segs[si:si + 1] = [(a, cp), (cp, b)]
    return segs


def segment_maxdev(X: np.ndarray, min_seg: int, max_cp: int = 4) -> tuple[float, list]:
    """对所有 (位,格) 分段，返回段长>=min_seg 的段中 |Δp| 最大值与明细。"""
    n, npos = X.shape
    best = 0.0
    detail = []
    for j in range(npos):
        for d in range(10):
            ones = (X[:, j] == d).astype(np.float64)
            for (a, b) in segment_series(ones, min_seg, max_cp):
                if b - a < min_seg:
                    continue
                phat = float(ones[a:b].mean())
                dev = phat - 0.10
                detail.append({"pos": j, "digit": d, "start": a, "end": b,
                               "len": b - a, "p": round(phat, 6),
                               "dev_pp": round(dev * 100, 4)})
                best = max(best, abs(dev))
    detail.sort(key=lambda r: -abs(r["dev_pp"]))
    return best * 100.0, detail


def bootstrap_maxdev(n: int, npos: int, min_seg: int, rng: np.random.Generator,
                     n_boot: int = 500, max_cp: int = 4) -> np.ndarray:
    """H0（各格 i.i.d. 均匀 1/10）下 max|Δp| 的零分布 —— 参数自助。"""
    out = np.empty(n_boot)
    for t in range(n_boot):
        Xs = rng.integers(0, 10, size=(n, npos)).astype(np.int8)
        out[t], _ = segment_maxdev(Xs, min_seg, max_cp)
    return out


# ---------------------------------------------------------------- 段内 vs 段外依赖


def inseg_vs_outseg_mi(X: np.ndarray, segs_by_series: dict, lag: int,
                       rng: np.random.Generator, n_perm: int = 1000) -> dict:
    """把「段内」与「段外」的 lag 互信息差与其置换零分布对比。"""
    n, npos = X.shape
    inside = np.zeros((n, npos), dtype=bool)
    for (j, d), segs in segs_by_series.items():
        for (a, b) in segs:
            inside[a:b, j] |= (X[a:b, j] == d)

    def _mi(mask_rows: np.ndarray) -> float:
        vals = []
        for j in range(npos):
            idx = np.where(mask_rows[:, j])[0]
            if idx.size <= lag + 50:
                continue
            x = X[idx, j].astype(np.int64)
            vals.append(_mi_series(x, lag))
        return float(np.mean(vals)) if vals else float("nan")

    def _mi_series(x: np.ndarray, lg: int) -> float:
        a, b = x[:-lg], x[lg:]
        tab = np.zeros((10, 10))
        np.add.at(tab, (a, b), 1.0)
        tot = tab.sum()
        if tot <= 0:
            return 0.0
        px = tab.sum(axis=1, keepdims=True) / tot
        py = tab.sum(axis=0, keepdims=True) / tot
        exp = px * py * tot
        m = tab > 0
        return float((tab[m] * np.log(tab[m] / exp[m])).sum() / tot)

    obs_in = _mi(inside)
    obs_out = _mi(~inside)
    gap = obs_in - obs_out
    if not np.isfinite(gap):
        return {"lag": lag, "mi_inside": None, "mi_outside": None, "gap": None,
                "null_p95": None, "p_perm": None,
                "note": "段内样本不足（<lag+50），本项不可判 —— 只作描述，不参与判定"}
    null = np.empty(n_perm)
    for t in range(n_perm):
        perm = rng.permutation(n)
        mi_ = inside[perm]
        null[t] = _mi(mi_) - _mi(~mi_)
    null = null[np.isfinite(null)]
    if null.size == 0:
        return {"lag": lag, "mi_inside": round(obs_in, 6),
                "mi_outside": round(obs_out, 6), "gap": round(gap, 6),
                "null_p95": None, "p_perm": None, "note": "置换零分布全 NaN"}
    return {
        "lag": lag,
        "mi_inside": round(obs_in, 6),
        "mi_outside": round(obs_out, 6),
        "gap": round(gap, 6),
        "null_p95": round(float(np.percentile(null, 95)), 6),
        "p_perm": round((int((null >= gap).sum()) + 1) / (null.size + 1), 4),
    }
