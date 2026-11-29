"""短期状态条件检验核心（只读审计工具，**不接生产主链**）。

来历与治理缺口
--------------
原 ``src/core/adaptive/pl5_state_conditional.py`` 与
``pl5_local_window_predictive.py`` 在 2026-08-14 之后从仓库消失，且
``config/module_archive_overrides.yaml`` **无归档记录** —— 属治理缺口（已登记）。
本模块按 2026-08-14 原报告的**方法学口径**复原，保真度已用原报告数值逐位校验：

  - ``bai/odd/W=150``  r = -0.3571（原报告同值）
  - ``wan/odd``  max|C(k)-0.5| = 0.1415（k=7，原报告同值）
  - ``wan/big``  max|C(k)-0.5| = 0.1286（k=8，原报告同值）

改名说明：⛔ 不复用 ``pl5_state_conditional`` 旧名 —— 避免与"已退役模块"产生
复活歧义（D 类铁律：退役必须同步全部消费者；旧名无台账，重建同名文件会让
"是否被退役"无法从名字判断）。故取无前缀的 ``state_conditional``，与本包内
``drift_detector`` / ``marginal_shadow`` / ``signal_gate`` 命名风格一致。

口径定位（为什么必须与等价性检验并存）
--------------------------------------
等价性检验（TOST）问的是「全期边际分布是否落在 ±δ 带内」；本模块问的是
「给定最近 k 期同状态，下一期同状态的条件概率是否偏离 0.5」。
两者**不正交**：一个平稳的均匀马尔可夫链可以通过全部边际/等价检验，却完全可预测
——等价性通过 ⟺ 局部偏离在时间上互相抵消（如 30 期块在 13% / 7% 间交替，
池化后恰为 10%）。因此「等价」结论**不可**用于否定短期可预测性。

安全边界
--------
- 纯计算：无文件 I/O、无环境变量、无 logger、不写任何状态。
- 全部结论只作**描述 + 置换门控**，不产生生产权重、不改 171 列契约。
- ``min_events`` 过滤是**统计有效性前提**，非调参：高 k 层事件数常为 1~2，
  ``C(k)`` 必然取 0 或 1，统计量饱和为 0.5，与置换零分布同点退化 ⇒ 检验失效。

CLI 入口见 ``scripts/short_term_tv_audit.py``（``--mode s1``）。
"""

from __future__ import annotations

import math

import numpy as np

try:
    from scipy.stats import binomtest
    _HAS_SCIPY = True
except Exception:  # pragma: no cover
    _HAS_SCIPY = False


# ---------------------------------------------------------------- 基础工具


def binom_p_two_sided(k: int, n: int, p0: float = 0.5) -> float:
    if n <= 0:
        return 1.0
    if _HAS_SCIPY:
        return float(binomtest(k, n, p0).pvalue)
    # 兜底：正态近似
    from math import erfc, sqrt

    if n == 0:
        return 1.0
    mu = n * p0
    sd = sqrt(n * p0 * (1 - p0))
    if sd <= 0:
        return 1.0
    return float(erfc(abs(k - mu) / sd / sqrt(2)))


def bh_fdr(p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, dtype=float)
    m = p.size
    if m == 0:
        return p
    order = np.argsort(p)
    q = np.empty(m)
    prev = 1.0
    for i in range(m - 1, -1, -1):
        idx = order[i]
        prev = min(prev, p[idx] * m / (i + 1))
        q[idx] = prev
    return np.minimum(q, 1.0)


def weighted_trend(ks: np.ndarray, cs: np.ndarray, ws: np.ndarray) -> dict:
    """按事件数加权的 C(k)~k 线性斜率与 Pearson r（描述性，不参与判定）。"""
    keep = np.isfinite(cs) & (ws > 0)
    x, y, w = ks[keep].astype(float), cs[keep], ws[keep].astype(float)
    if x.size < 2:
        return {"slope": float("nan"), "r": float("nan")}
    sw, swx, swy = w.sum(), (w * x).sum(), (w * y).sum()
    swxx, swxy = (w * x * x).sum(), (w * x * y).sum()
    den = sw * swxx - swx * swx
    slope = (sw * swxy - swx * swy) / den if den != 0 else float("nan")
    mx, my = swx / sw, swy / sw
    cov = (w * (x - mx) * (y - my)).sum() / sw
    vx = (w * (x - mx) ** 2).sum() / sw
    vy = (w * (y - my) ** 2).sum() / sw
    r = cov / math.sqrt(vx * vy) if vx > 0 and vy > 0 else float("nan")
    return {"slope": float(slope), "r": float(r)}


# ---------------------------------------------------------------- C(k) 条件连长


def cond_curve(b: np.ndarray, kmax: int) -> tuple[np.ndarray, np.ndarray]:
    """C(k)=P(b[t+1]=1 | b[t-k+1..t] 全 1)，重叠窗口。返回 (C, 事件数)。"""
    n = b.size
    cs = np.concatenate([[0.0], np.cumsum(b.astype(np.float64))])
    c = np.full(kmax, np.nan)
    m = np.zeros(kmax, dtype=np.int64)
    for k in range(1, kmax + 1):
        ends = np.arange(k - 1, n - 1)
        if ends.size == 0:
            continue
        win = cs[ends + 1] - cs[ends + 1 - k]
        sel = ends[win == k]
        if sel.size == 0:
            continue
        c[k - 1] = float(b[sel + 1].mean())
        m[k - 1] = int(sel.size)
    return c, m


def cond_curve_test(
    b: np.ndarray, kmax: int, rng: np.random.Generator, n_perm: int = 2000,
    min_events: int = 30
) -> dict:
    """C(k) 曲线 + 二项检验 + 置换门 + 加权趋势。

    ``min_events``：仅对事件数 >= 该阈值的 k 计入 ``max|C(k)-0.5|``。
    必要性：高 k 层事件数常为 1~2，C(k) 必然取 0 或 1，统计量饱和为 0.5，
    与置换零分布同点退化 ⇒ 检验失效。阈值由 2026-08-14 原报告反推：
    `万/奇偶` k=8 仅 19 事件被排除、`万/大小` k=8 有 35 事件被纳入 ⇒ 阈值∈(19,35]。
    取 30 后 observed max 逐位复现原报告（0.1415 / 0.1286），k 亦一致。
    """
    c, m = cond_curve(b, kmax)
    valid = np.isfinite(c)
    ok = valid & (m >= min_events)
    ks = np.arange(1, kmax + 1)
    p_binom = np.array(
        [binom_p_two_sided(int(round(c[i] * m[i])), int(m[i]), 0.5) if valid[i] else np.nan
         for i in range(kmax)]
    )

    def _stat(cc: np.ndarray, mm: np.ndarray) -> float:
        sel = np.isfinite(cc) & (mm >= min_events)
        if not sel.any():
            return float("nan")
        return float(np.max(np.abs(cc[sel] - 0.5)))

    obs = _stat(c, m)
    null = np.empty(n_perm)
    for t in range(n_perm):
        cc, mm = cond_curve(rng.permutation(b), kmax)
        null[t] = _stat(cc, mm)
    finite = null[np.isfinite(null)]
    if not np.isfinite(obs) or finite.size == 0:
        return {"k": ks.tolist(), "C": None, "events": m.tolist(),
                "max_abs_dev": None, "null_p95": None, "p_perm": None,
                "note": f"无 k 满足 min_events={min_events}，本项不可判"}
    p_perm = (int((finite >= obs).sum()) + 1) / (finite.size + 1)
    trend = weighted_trend(ks[ok], c[ok], m[ok])
    q = bh_fdr(np.nan_to_num(p_binom, nan=1.0))
    peak = int(np.argmax(np.where(ok, np.abs(c - 0.5), -1))) + 1
    return {
        "k": ks.tolist(),
        "C": [None if not np.isfinite(v) else round(float(v), 4) for v in c],
        "events": m.tolist(),
        "p_binom": [None if not np.isfinite(v) else round(float(v), 4) for v in p_binom],
        "q_bh": [round(float(v), 4) for v in q],
        "max_abs_dev": round(obs, 4),
        "peak_k": peak,
        "null_p95": round(float(np.percentile(finite, 95)), 4),
        "p_perm": round(float(p_perm), 4),
        "min_events": min_events,
        "trend": {k: (None if not np.isfinite(v) else round(v, 5)) for k, v in trend.items()},
    }


# ---------------------------------------------------------------- 块级序列依赖


def _block_fractions(b: np.ndarray, w: int) -> np.ndarray:
    n = (b.size // w) * w
    if n == 0:
        return np.empty(0)
    return b[:n].reshape(-1, w).mean(axis=1)


def block_dependence(
    b: np.ndarray, w: int, rng: np.random.Generator, n_perm: int = 2000
) -> dict:
    """非重叠块的 lag-1 序列依赖 + 2x2 下注卡方，含置换零分布。"""
    f = _block_fractions(b, w)
    nb = f.size
    if nb < 6:
        return {"w": w, "n_blocks": int(nb), "insufficient": True}

    def _stats(fr: np.ndarray) -> tuple[float, float]:
        x, y = fr[:-1], fr[1:]
        if x.std() == 0 or y.std() == 0:
            r = 0.0
        else:
            r = float(np.corrcoef(x, y)[0, 1])
        hi_x, hi_y = x > 0.5, y > 0.5
        tab = np.array(
            [
                [(hi_x & hi_y).sum(), (hi_x & ~hi_y).sum()],
                [(~hi_x & hi_y).sum(), (~hi_x & ~hi_y).sum()],
            ],
            dtype=float,
        )
        a00, a01 = tab[0, 0], tab[0, 1]
        a10, a11 = tab[1, 0], tab[1, 1]
        tot = tab.sum()
        den = (a00 + a01) * (a10 + a11) * (a00 + a10) * (a01 + a11)
        if tot > 0 and den > 0:
            chi2 = tot * (a00 * a11 - a01 * a10) ** 2 / den
            p = math.erfc(math.sqrt(max(chi2, 0.0) / 2.0))
        else:
            chi2, p = 0.0, 1.0
        return r, float(p)

    r_obs, p_chi = _stats(f)
    ge_r = 0
    ge_chi = 0
    for _ in range(n_perm):
        rp, pp = _stats(rng.permutation(f))
        ge_r += int(abs(rp) >= abs(r_obs))
        ge_chi += int(pp <= p_chi)
    return {
        "w": w,
        "n_blocks": int(nb),
        "mean_frac": round(float(f.mean()), 4),
        "r_lag1": round(r_obs, 4),
        "p_perm_r": round((ge_r + 1) / (n_perm + 1), 4),
        "chi2_p": round(p_chi, 4),
        "p_perm_chi": round((ge_chi + 1) / (n_perm + 1), 4),
    }


# ---------------------------------------------------------------- 滞后互信息


def mi_lag(x: np.ndarray, lag: int) -> float:
    a, b = x[:-lag], x[lag:]
    tab = np.zeros((10, 10), dtype=np.float64)
    np.add.at(tab, (a, b), 1.0)
    n = tab.sum()
    if n <= 0:
        return 0.0
    px = tab.sum(axis=1, keepdims=True) / n
    py = tab.sum(axis=0, keepdims=True) / n
    exp = px * py * n
    mask = tab > 0
    return float((tab[mask] * np.log(tab[mask] / exp[mask])).sum() / n)


def mi_test(x: np.ndarray, lag: int, rng: np.random.Generator, n_perm: int = 2000) -> dict:
    obs = mi_lag(x, lag)
    null = np.empty(n_perm)
    for t in range(n_perm):
        null[t] = mi_lag(rng.permutation(x), lag)
    return {
        "lag": lag,
        "mi": round(obs, 6),
        "null_p95": round(float(np.percentile(null, 95)), 6),
        "p_perm": round((int((null >= obs).sum()) + 1) / (n_perm + 1), 4),
    }
