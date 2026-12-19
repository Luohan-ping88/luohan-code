"""多位置 Top-k 联合覆盖的相干性与偏差分解（2026-12-19 第三十六轮）

背景（真实缺陷）
----------------
``CalibrationMatrix.period_confidence`` 的 ``cal_top8_all5`` 用「五位置校准
Top-8 覆盖概率独立连乘」作为「五位置全中」的期级置信度。实测（2026-12-13 起
连续三日复检）该字段系统性高估：预测均值 0.39 而实际全中率 0.23（+16pp）。
此前只把它标注为「近似，改用 cal_top8_min_pos」，但**没有解释误差来自哪里、
能否被数学上分离并校正**。本模块给出可复核的分解与校正理论。

一、放大律（Amplification Law）
-------------------------------
记位置 p 的校准 Top-k 覆盖概率为 q_p（=min(1, Σ_{d∈S_p} q_{p,d})），连乘估计
Q = Π_{p=1..k} q_p。对 Q 取全微分：

    dQ/Q = Σ_p dq_p/q_p

即**联合的相对偏差 = 各位置相对偏差之和**；当 k 个位置校准水平相当时，
单位置的相对校准偏差被放大 **k 倍**（k=5）。绝对量形式：

    ΔQ = Σ_p δ_p · Π_{r≠p} q_r  ⇒  (等偏差 δ 时)  ΔQ = δ · k · q^{k-1}

q=0.8、k=5 时放大因子 k·q^{k-1} = 2.05：**每 1pp 的单位置校准偏差，会变成
约 2pp 的联合偏差；相对偏差则是 5pp**。这解释了为什么单位置 ECE 只有 ~2%
时联合口径能偏 16pp。

二、分解恒等式（三分解，可加）
------------------------------
设 p̂_p = 该位置 Top-k 实测命中率，Ȳ = 联合实测全中率，Ā = 逐期连乘的均值：

    Ā - Ȳ = (Ā - Π_p p̂_p) + (Π_p p̂_p - Ȳ)
            └── 边际校准项 ──┘   └── 依赖项 ──┘

- **边际校准项**：校准映射本身把 q_p 判高/判低（与位置相关性无关）；
- **依赖项**：位置间命中指示变量相关（连乘假设独立）。若五位置独立，
  该项期望为 0，抽样标准误 ≈ sqrt(Var(ΠX)/n)。
两项都把量纲放在「联合概率」上，可直接相加等于总过度自信。

三、边际指数校正（MEJ, Marginal-Exponent Joint recalibration）
-------------------------------------------------------------
对每个位置取指数 s_p = log(p̂_p) / log(q̄_p)（q̄_p 为平均校准覆盖），则

    Q^MEJ = Π_p q_p^{s_p}

在无依赖时使联合估计与实测边际一致（每个位置的几何均值被拉回 p̂_p），
同时**保持乘性（对数可加）结构**——与放大律同构，因此不会破坏位置间
相对量级。相较「直接在 96 个联合事件上拟合单一温度 s」，MEJ 只用各位置
的边际命中率（样本量 ×k），方差小得多；相较「直接经验频率」，它保留了
逐期模型信息（不同期 q 不同）。s_p 有界裁剪到 [0.5, 3.0]，防止小样本
极端值把置信度推到 0/1。

四、命中数分布（泊松二项）
--------------------------
K = Σ_p X_p。独立假设下 K 服从泊松二项分布，用 O(k²) DP 精确计算 PMF，
与实际 K 分布用 RPS（ranked probability score）对比：RPS 同时对「均值
偏移」和「分布形状错误」敏感，比单点 Brier 更有统计功效。

边界
----
纯函数、无 I/O、无副作用；**不改变任何预测数值、排序、权重与门控**，
只产出诊断/评估口径。接入点见 ``calibration_matrix._diagnostics``（只写
``meta.joint_coherence``），消费方是否采用由证据决定。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
_EPS = 1e-12


def coverage_from_probs(probs: Sequence[float], top_k: int = 8) -> float:
    """单位置 10 维概率 → Top-k 覆盖概率（降序取 top_k 求和，clamp ≤1）。

    与 ``CalibrationMatrix.period_confidence`` 的 ``top8_cal`` 同口径：
    校准概率之和是「该位置期望命中数」，Top-k 集合内近似等于命中概率。
    """
    p = np.clip(np.asarray(probs, dtype=float), 0.0, 1.0)
    if p.size < top_k or top_k <= 0:
        return 0.0
    top = np.sort(p)[-top_k:]
    return float(min(1.0, float(top.sum())))


def _as_matrix(rows: Sequence[Sequence[float]]) -> np.ndarray:
    arr = np.asarray(rows, dtype=float)
    if arr.ndim != 2:
        raise ValueError("rows 必须是二维序列（期数 × 位置数）")
    return arr


def amplification_factors(q_mean: Sequence[float]) -> dict[str, float]:
    """放大律的两个因子（见模块 docstring 第一节）。

    Args:
        q_mean: 各位置平均校准覆盖 q̄_p（长度 k）。
    Returns:
        ``{"abs": Σ_p Π_{r≠p} q̄_r, "rel": k}``
        - ``abs``：单位置绝对偏差 → 联合绝对偏差的乘数（等偏差近似）；
        - ``rel``：相对偏差放大倍数，恒等于维度 k（dlogQ = Σ dlog q_p）。
    """
    q = np.clip(np.asarray(q_mean, dtype=float), _EPS, 1.0)
    k = int(q.size)
    abs_factor = float(sum(float(np.prod(np.delete(q, i))) for i in range(k)))
    return {"abs": abs_factor, "rel": float(k)}


def amplification_decomposition(
    q_rows: Sequence[Sequence[float]],
    hit_rows: Sequence[Sequence[int | bool]],
) -> dict[str, float]:
    """过度自信的三分解：总偏差 = 边际校准项 + 依赖项。

    Args:
        q_rows: 每期各位置校准 Top-k 覆盖 q_{t,p}（n×k）。
        hit_rows: 每期各位置是否命中 Top-k（n×k，0/1）。
    Returns:
        dict（键缺失/样本不足返回 ``{}``）：
          - ``n`` / ``k``：样本期数、位置数
          - ``joint_q``：Ā = 逐期连乘均值（现行 cal_top8_all5 口径）
          - ``joint_indep``：Π_p p̂_p（用实测边际重算的独立基准）
          - ``joint_hit``：Ȳ 实测全中率
          - ``total_gap`` = Ā − Ȳ
          - ``marginal_gap`` = Ā − Π p̂
          - ``dependence_gap`` = Π p̂ − Ȳ
          - ``dependence_se``：依赖项的抽样标准误 sqrt(Var(ΠX)/n)
          - ``dependence_z``：dependence_gap / 合并标准误（含 p̂ 估计误差）
          - ``amp_abs`` / ``amp_rel``：放大因子（见 ``amplification_factors``）
          - ``q_mean`` / ``p_hat``：各位置的 q̄_p 与 p̂_p（list，长度 k）
    """
    q = _as_matrix(q_rows)
    x = _as_matrix(hit_rows)
    if q.shape != x.shape or q.shape[0] < 3:
        return {}
    n, k = q.shape
    q = np.clip(q, 0.0, 1.0)
    x = (x > 0.5).astype(float)

    prod_q = np.prod(q, axis=1)
    prod_x = np.prod(x, axis=1)
    q_mean = q.mean(axis=0)
    p_hat = x.mean(axis=0)

    joint_q = float(prod_q.mean())
    joint_indep = float(np.prod(p_hat))
    joint_hit = float(prod_x.mean())

    dep_gap = joint_indep - joint_hit
    # 依赖项方差：Var(ΠX)/n（联合事件是单变量伯努利）；
    # 另加 Πp̂ 的估计方差（delta 法：∂Πp̂/∂p̂_p = Π_{r≠p} p̂_r）
    var_joint = float(prod_x.var(ddof=1) / n) if n > 1 else 0.0
    grad = np.array(
        [float(np.prod(np.delete(p_hat, i))) for i in range(k)], dtype=float
    )
    var_indep = float(np.sum((grad**2) * (p_hat * (1.0 - p_hat)) / n))
    se = float(np.sqrt(max(var_joint + var_indep, _EPS)))
    factors = amplification_factors(q_mean)
    return {
        "n": float(n),
        "k": float(k),
        "joint_q": round(joint_q, 6),
        "joint_indep": round(joint_indep, 6),
        "joint_hit": round(joint_hit, 6),
        "total_gap": round(joint_q - joint_hit, 6),
        "marginal_gap": round(joint_q - joint_indep, 6),
        "dependence_gap": round(dep_gap, 6),
        "dependence_se": round(se, 6),
        "dependence_z": (round(dep_gap / se, 3) if se > 1e-6 else 0.0),
        "amp_abs": round(factors["abs"], 4),
        "amp_rel": round(factors["rel"], 2),
        "q_mean": [round(float(v), 4) for v in q_mean],
        "p_hat": [round(float(v), 4) for v in p_hat],
    }


def estimate_marginal_exponents(
    q_rows: Sequence[Sequence[float]],
    hit_rows: Sequence[Sequence[int | bool]],
    clip: tuple[float, float] = (0.5, 3.0),
) -> tuple[np.ndarray, dict[str, object]]:
    """估计 MEJ 指数 s_p = log(p̂_p)/log(q̄_p)（带守卫与裁剪）。

    Returns:
        (s, info)：s 为长度 k 的数组；info 含 ``n``、``raw``（未裁剪值）、
        ``clipped``（被裁剪的位置下标）、``degenerate``（无法估计、置 1 的位置）。
    """
    q = _as_matrix(q_rows)
    x = _as_matrix(hit_rows)
    if q.shape != x.shape or q.shape[0] < 3:
        return np.ones(q.shape[1] if q.ndim == 2 else 0), {"n": 0, "raw": [], "clipped": [], "degenerate": []}
    q_mean = np.clip(q.mean(axis=0), _EPS, 1.0)
    p_hat = np.clip((x > 0.5).astype(float).mean(axis=0), _EPS, 1.0)
    k = int(q_mean.size)
    s = np.ones(k, dtype=float)
    raw: list[float] = []
    clipped: list[int] = []
    degenerate: list[int] = []
    for i in range(k):
        qi, pi = float(q_mean[i]), float(p_hat[i])
        if qi <= _EPS or qi >= 1.0 - 1e-9:
            degenerate.append(i)
            raw.append(1.0)
            continue
        val = float(np.log(pi) / np.log(qi))
        raw.append(val)
        if not np.isfinite(val) or val <= 0:
            degenerate.append(i)
            s[i] = 1.0
            continue
        lo, hi = float(clip[0]), float(clip[1])
        if val < lo or val > hi:
            clipped.append(i)
            val = min(max(val, lo), hi)
        s[i] = val
    return s, {
        "n": int(q.shape[0]),
        "raw": [round(float(v), 4) for v in raw],
        "clipped": clipped,
        "degenerate": degenerate,
    }


def joint_probability_mej(
    q_row: Sequence[float], exponents: Sequence[float] | None = None
) -> float:
    """MEJ 联合覆盖估计 Q^MEJ = Π_p q_p^{s_p}（s=None 退化为普通连乘）。"""
    q = np.clip(np.asarray(q_row, dtype=float), _EPS, 1.0)
    s = np.ones_like(q) if exponents is None else np.asarray(exponents, dtype=float)
    if s.size != q.size:
        raise ValueError("exponents 长度必须等于位置数")
    return float(min(1.0, np.exp(float(np.sum(s * np.log(q))))))


def poisson_binomial_pmf(ps: Sequence[float]) -> np.ndarray:
    """独立伯努利之和的精确 PMF（O(k²) 卷积 DP）。"""
    p = np.clip(np.asarray(ps, dtype=float), 0.0, 1.0)
    dist = np.zeros(p.size + 1, dtype=float)
    dist[0] = 1.0
    for pi in p:
        nxt = np.zeros_like(dist)
        nxt[0] = dist[0] * (1.0 - pi)
        nxt[1:] = dist[1:] * (1.0 - pi) + dist[:-1] * pi
        dist = nxt
    return dist


def ranked_probability_score(pmf: Sequence[float], observed: int) -> float:
    """类别分布的 RPS（K∈0..k，越小越好；对均值偏移+形状同时敏感）。"""
    f = np.asarray(pmf, dtype=float)
    if f.ndim != 1 or f.size < 2:
        raise ValueError("pmf 必须是一维且长度 ≥2")
    if not (0 <= int(observed) < f.size):
        raise ValueError("observed 越界")
    cdf_f = np.cumsum(f)[:-1]
    obs = np.zeros(f.size, dtype=float)
    obs[int(observed)] = 1.0
    cdf_o = np.cumsum(obs)[:-1]
    return float(np.sum((cdf_f - cdf_o) ** 2) / (f.size - 1))


def hit_dependence(q_rows: Sequence[Sequence[float]], hit_rows: Sequence[Sequence[int | bool]]) -> dict[str, float]:
    """命中指示变量之间的经验相关（依赖项的直观诊断）。

    Returns:
        ``{"max_abs_phi": ..., "mean_abs_phi": ..., "n": ...}``；样本 <3 返回 {}。
        φ 为 0/1 变量的 Pearson 相关；``~1/sqrt(n)`` 是零假设下的噪声尺度。
    """
    x = _as_matrix(hit_rows)
    if x.ndim != 2 or x.shape[0] < 3:
        return {}
    x = (x > 0.5).astype(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        corr = np.corrcoef(x.T)
    k = corr.shape[0]
    off = corr[~np.eye(k, dtype=bool)]
    off = off[np.isfinite(off)]
    if off.size == 0:
        return {}
    return {
        "max_abs_phi": round(float(np.max(np.abs(off))), 4),
        "mean_abs_phi": round(float(np.mean(np.abs(off))), 4),
        "noise_scale": round(float(1.0 / np.sqrt(x.shape[0])), 4),
        "n": float(x.shape[0]),
    }


def summarize(
    q_rows: Sequence[Sequence[float]],
    hit_rows: Sequence[Sequence[int | bool]],
) -> dict[str, object]:
    """一次算全：三分解 + MEJ + 命中数分布 RPS + 命中相关。

    供 ``calibration_matrix._diagnostics`` 单点调用；任一分量不可算时该键
    省略（不产出半截结构，保持 fail-closed 的消费语义）。
    """
    q = _as_matrix(q_rows)
    x = _as_matrix(hit_rows)
    if q.shape != x.shape or q.shape[0] < 3:
        return {}
    q = np.clip(q, 0.0, 1.0)
    x = (x > 0.5).astype(float)

    out: dict[str, object] = {}
    dec = amplification_decomposition(q, x)
    if dec:
        out.update({k: v for k, v in dec.items() if k not in ("q_mean", "p_hat")})
        out["q_mean"] = dec["q_mean"]
        out["p_hat"] = dec["p_hat"]

    s, info = estimate_marginal_exponents(q, x)
    if s.size:
        mej = [joint_probability_mej(row, s) for row in q]
        out["mej_exponents"] = [round(float(v), 4) for v in s]
        out["mej_raw"] = info.get("raw", [])
        out["mej_clipped"] = info.get("clipped", [])
        out["mej_joint"] = round(float(np.mean(mej)), 6)

    # 命中数分布：独立泊松二项 vs 实测；用逐期 PMF 的平均 RPS
    k_pos = q.shape[1]
    rps_vals = []
    for row_q, row_x in zip(q, x, strict=False):
        pmf = poisson_binomial_pmf(row_q)
        rps_vals.append(ranked_probability_score(pmf, int(row_x.sum())))
    out["k_rps_indep"] = round(float(np.mean(rps_vals)), 6)
    emp = np.bincount(x.sum(axis=1).astype(int), minlength=k_pos + 1) / x.shape[0]
    pmf_avg = np.mean([poisson_binomial_pmf(row) for row in q], axis=0)
    out["k_dist_emp"] = [round(float(v), 4) for v in emp]
    out["k_dist_indep"] = [round(float(v), 4) for v in pmf_avg]
    out["k_rps_emp_vs_indep"] = round(
        float(sum((np.cumsum(emp) - np.cumsum(pmf_avg))[:k_pos] ** 2) / k_pos), 6
    )

    dep = hit_dependence(q, x)
    if dep:
        out["hit_phi"] = dep
    return out
