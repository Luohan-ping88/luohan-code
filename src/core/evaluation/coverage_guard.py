"""覆盖门 · 顺序监控（coverage guard）—— **纯测量**判定器。

为什么需要它
------------
生产模型每期每位置输出 8 个候选号（Top-8），排除 2 个号。若开奖为 i.i.d.
均匀，则**任何一个固定的 8 号集合**的覆盖率期望恰为 0.80（8/10）。因此「命中数」
在 i.i.d. 下严格服从 Binomial(n, 0.80)：**不存在任何策略能更接近 0.80**。

2026191–2026296 共 101 期真实盘前预测：覆盖 384/505 = 0.7604，比 0.80 低
3.96pp（期级聚类稳健 p=0.0243，未校正）。但四项机制性诊断——被排除号的
``fused_prob`` 分布、按模型自信度分半、同位 lag-1 重复率、旧/新归档管线——
**全部排除机制性原因**。统计上，检出 4pp 真实亏空需要 ≈785 期
（见 :func:`n_required_to_detect`）；101 期「看起来显著」只是噪声。

所以本模块的职责只有一个：**判断当前证据够不够下结论**，而不是下结论。

三条铁律
--------
1. ⛔ **只测量**：本模块不产生任何生产权重，不改任何特征、契约、门控阈值；
   不读文件、不写文件、不读环境变量、无 logger、无全局可变状态。纯 stdlib
   纯函数，可任意次重跑（幂等）。
2. ⛔ 样本量不足时**必须**返回 :data:`VERDICT_INSUFFICIENT`——即使 SPRT 已经
   越过边界也一样。理由：``n < n_required`` 时「判为亏空」与「判为一致」的
   检出力都远低于名义值，两种结论都不携带关于数据的信息。
3. ⛔ :data:`VERDICT_INSUFFICIENT` **不等于「没有问题」**。它只表示
   **「当前样本不足以判断」**。把它读成「覆盖率没问题」是最危险的误读。

判定三值
--------
* ``DEFICIT_CONFIRMED``      —— 样本量够 **且** SPRT 越过上界：亏空已超出噪声；
* ``CONSISTENT_WITH_BASELINE`` —— 样本量够 **且** SPRT 低于下界：与 0.80 一致；
* ``INSUFFICIENT_EVIDENCE``  —— 其余一切情况（样本量不足 / SPRT 未越界）。

纯度约定
--------
只允许 ``import math`` 与 ``from __future__ import annotations``。
⛔ 禁 numpy / scipy / io / logging / pathlib / json / os / sys。
（``tests/unit/test_coverage_guard.py`` 用 ``ast`` 锁住这一点。）

口径一致性
----------
``shortfall_ratio = n_required / n``（``n == 0`` 时为 ``None``），与
``src/core/ssl_pretrain/feasibility.py::feasibility`` 的 ``shortfall_ratio``
保持同一约定（同类量纲不要出现两套写法）。
"""

from __future__ import annotations

import math

# ---------------------------------------------------------------- 公开常量

#: 三值判定：证据不足（⛔ 不等于「没有问题」，只表示「样本不足以判断」）
VERDICT_INSUFFICIENT = "INSUFFICIENT_EVIDENCE"
#: 三值判定：亏空已被确认（样本量够 + SPRT 越过上界）
VERDICT_DEFICIT = "DEFICIT_CONFIRMED"
#: 三值判定：与等概率基线一致（样本量够 + SPRT 低于下界）
VERDICT_BASELINE = "CONSISTENT_WITH_BASELINE"

#: i.i.d. 均匀下「固定 8 号集合」的覆盖率期望（8/10）
P0 = 0.80
#: 双侧显著性水平
ALPHA = 0.05
#: 目标检出力
POWER = 0.80

#: SPRT 内部状态：未越界
SPRT_CONTINUE = "CONTINUE"
#: SPRT 内部状态：LLR 越过上界（在本参数化下上界 = 亏空方向）
SPRT_DEFICIT = "DEFICIT"
#: SPRT 内部状态：LLR 低于下界（与基线一致方向）
SPRT_BASELINE = "BASELINE"

#: 二分求逆的初始区间（|z| 超过 40 时正态尾概率 < 1e-300，double 已无法分辨）
_Z_BOUND = 40.0
#: 二分迭代次数：区间宽度 80 经 120 次减半后远小于 double 机器精度（收敛到相邻浮点）
_Z_ITER = 120


# ---------------------------------------------------------------- 统计基元


def _std_normal_cdf(x: float) -> float:
    """标准正态分布函数 Φ(x)，用 ``math.erfc`` 精确求值（误差 ~1e-16）。"""
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def _z(p: float) -> float:
    """标准正态分位数 z_p（满足 Φ(z_p) = p）。

    ⛔ 库里最省事的写法是 ``statistics.NormalDist().inv_cdf(p)``，但本模块的
    import 根被纯度锁限定为 ``{__future__, math}``（见模块 docstring），
    因此改为对 Φ 做二分求逆：Φ 单调，二分必收敛，且结果精确到 double 机器精度
    （``_z(0.975) == 1.959963984540054``，与 ``NormalDist`` 结果逐位一致）。

    Args:
        p: 概率，必须严格落在开区间 (0, 1) 内。

    Returns:
        标准正态分位数。

    Raises:
        ValueError: ``p`` 不在 (0, 1) 内。
    """
    if not 0.0 < p < 1.0:
        raise ValueError(f"p 必须严格落在 (0, 1) 内，收到 {p!r}")
    lo, hi = -_Z_BOUND, _Z_BOUND
    for _ in range(_Z_ITER):
        mid = 0.5 * (lo + hi)
        if _std_normal_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


# ---------------------------------------------------------------- 样本量


def n_required_to_detect(delta_pp: float, p0: float = P0, alpha: float = ALPHA,
                         power: float = POWER) -> int:
    """检出 ``delta_pp``（百分点）亏空所需的样本量（单位：期×位观测数）。

    单样本比例 vs **固定**参照 p0 的双侧检验所需样本量：

    .. code-block:: text

        n = (z_{1-alpha/2} + z_power)^2 * p0 * (1 - p0) / (delta_pp / 100)^2

    取整口径：**四舍五入**（round-half-up）。三档验收数值 4pp→785、
    2pp→3140、1pp→12558 与四舍五入一致（严格 ``ceil`` 在 1pp 档会得到 12559，
    因为解析值为 12558.2076）。差异至多 1 期，而本模块所有判定只用
    ``n >= n_required`` 做比较，不受这 1 期影响。

    Args:
        delta_pp: 要检出的亏空幅度，单位百分点（如 4.0 表示 4pp）。
        p0: 零假设比例（等概率基线 0.80）。
        alpha: 双侧显著性水平。
        power: 目标检出力。

    Returns:
        所需样本量（正整数，**取整口径见上：四舍五入**，不是向上取整）。

    Raises:
        ValueError: ``delta_pp <= 0``（「检出 0pp」无意义，样本量发散），
            或 ``p0`` / ``alpha`` / ``power`` 越界。
    """
    if delta_pp <= 0:
        raise ValueError(f"delta_pp 必须 > 0（待检出的亏空幅度），收到 {delta_pp!r}")
    if not 0.0 < p0 < 1.0:
        raise ValueError(f"p0 必须在 (0, 1) 内，收到 {p0!r}")
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha 必须在 (0, 1) 内，收到 {alpha!r}")
    if not 0.0 < power < 1.0:
        raise ValueError(f"power 必须在 (0, 1) 内，收到 {power!r}")

    z_alpha = _z(1.0 - alpha / 2.0)
    z_power = _z(power)
    delta = delta_pp / 100.0
    raw = (z_alpha + z_power) ** 2 * p0 * (1.0 - p0) / (delta * delta)
    return int(math.floor(raw + 0.5))


# ---------------------------------------------------------------- SPRT


def sprt_binomial(hits: int, n: int, p0: float = P0, p1: float = 0.76,
                  alpha: float = ALPHA, beta: float = 0.20) -> dict:
    """Wald 序贯概率比检验（H0: p = p0；H1: p = p1）。

    .. code-block:: text

        LLR = hits * log(p1/p0) + (n - hits) * log((1-p1)/(1-p0))
        A   = log((1 - beta) / alpha)      # 上界
        B   = log(beta / (1 - alpha))      # 下界

    由于本场景 ``p1 < p0``（默认 0.76 < 0.80），「亏空方向」的每观测 LLR 增量为正，
    所以 **越过上界 A ⇒ 亏空成立**（:data:`SPRT_DEFICIT`），越过下界 B ⇒ 与基线
    一致（:data:`SPRT_BASELINE`），落在 (B, A) 内 ⇒ 继续观测
    （:data:`SPRT_CONTINUE`）。

    Args:
        hits: 命中数（0 <= hits <= n）。
        n: 观测数（期×位）。``n <= 0`` 时直接返回「继续观测」，不抛异常。
        p0: H0 比例。
        p1: H1 比例（待检出的亏空方向）。
        alpha: 第一类错误上限。
        beta: 第二类错误上限（= 1 - power）。

    Returns:
        ``{"llr", "boundary_upper", "boundary_lower", "decision"}``，
        ``decision`` ∈ {:data:`SPRT_CONTINUE`, :data:`SPRT_DEFICIT`,
        :data:`SPRT_BASELINE`}。

    Raises:
        ValueError: ``alpha`` / ``beta`` 越界，或 ``n > 0`` 时 ``p0`` / ``p1``
            越界、``p1 == p0``、``hits`` 不在 ``[0, n]`` 内。
    """
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha 必须在 (0, 1) 内，收到 {alpha!r}")
    if not 0.0 < beta < 1.0:
        raise ValueError(f"beta 必须在 (0, 1) 内，收到 {beta!r}")

    boundary_upper = math.log((1.0 - beta) / alpha)
    boundary_lower = math.log(beta / (1.0 - alpha))

    if n <= 0:
        # 空样本：无信息，一律「继续观测」。⛔ 不抛异常（对账脚本可能遇到 0 期）。
        return {"llr": 0.0, "boundary_upper": boundary_upper,
                "boundary_lower": boundary_lower, "decision": SPRT_CONTINUE}

    if not 0.0 < p0 < 1.0:
        raise ValueError(f"p0 必须在 (0, 1) 内，收到 {p0!r}")
    if not 0.0 < p1 < 1.0:
        raise ValueError(f"p1 必须在 (0, 1) 内，收到 {p1!r}")
    if p1 == p0:
        raise ValueError(f"p1 必须不同于 p0（LLR 分母退化），两者都是 {p0!r}")
    if not 0 <= hits <= n:
        raise ValueError(f"hits 必须落在 [0, n] 内，收到 hits={hits!r} n={n!r}")

    llr = hits * math.log(p1 / p0) + (n - hits) * math.log((1.0 - p1) / (1.0 - p0))
    if llr >= boundary_upper:
        decision = SPRT_DEFICIT
    elif llr <= boundary_lower:
        decision = SPRT_BASELINE
    else:
        decision = SPRT_CONTINUE
    return {"llr": llr, "boundary_upper": boundary_upper,
            "boundary_lower": boundary_lower, "decision": decision}


# ---------------------------------------------------------------- 三值判定


def guard_verdict(hits: int, n: int, delta_pp: float = 4.0, p0: float = P0,
                  alpha: float = ALPHA, power: float = POWER,
                  p1: float | None = None) -> dict:
    """覆盖门三值判定（核心语义，⛔ 调用方必须严格遵守）。

    ⛔⛔ 当 ``n < n_required_to_detect(delta_pp)`` 时，**无论 SPRT 的 decision
    是什么**，一律返回 :data:`VERDICT_INSUFFICIENT`——因为该样本量下的两种结论
    都不携带关于数据的信息（检出力远低于名义 0.80）。

    语义举例（真实数据）：``guard_verdict(384, 505)`` ⇒ 实测 0.7604、差 -3.96pp，
    但 505 < 785，故判决 **INSUFFICIENT_EVIDENCE**，而不是「亏空确认」。

    Args:
        hits: 命中数。
        n: 观测数（期×位）。
        delta_pp: 关心的亏空幅度（百分点），同时决定所需样本量与默认 p1。
        p0: 等概率基线比例。
        alpha: 双侧显著性水平。
        power: 目标检出力。
        p1: 对立假设比例；``None`` ⇒ ``p0 - delta_pp/100``。

    Returns:
        dict，键为 ``verdict`` / ``observed_rate`` / ``expected_rate`` /
        ``diff_pp`` / ``n`` / ``hits`` / ``n_required`` / ``shortfall_ratio`` /
        ``llr`` / ``boundary_upper`` / ``boundary_lower`` / ``sprt_decision`` /
        ``note``（``note`` 是一句可读中文说明）。

    Raises:
        ValueError: ``n < 0``、``hits`` 不在 ``[0, n]`` 内，或 ``delta_pp`` /
            ``p0`` / ``alpha`` / ``power`` 越界。
    """
    if n < 0:
        raise ValueError(f"n 不能为负，收到 {n!r}")
    if not 0 <= hits <= n:
        raise ValueError(f"hits 必须落在 [0, n] 内，收到 hits={hits!r} n={n!r}")

    n_required = n_required_to_detect(delta_pp, p0=p0, alpha=alpha, power=power)
    target = (p0 - delta_pp / 100.0) if p1 is None else float(p1)
    sprt = sprt_binomial(hits, n, p0=p0, p1=target, alpha=alpha, beta=1.0 - power)

    observed = (hits / n) if n > 0 else 0.0
    diff_pp = (observed - p0) * 100.0
    shortfall_ratio = (n_required / n) if n > 0 else None
    llr = sprt["llr"]
    upper = sprt["boundary_upper"]
    lower = sprt["boundary_lower"]
    sprt_decision = sprt["decision"]

    if n < n_required:
        # ⛔ 语义核心：样本不足时 SPRT 的任何结论都无信息，一律「证据不足」。
        gap = f"缺 {shortfall_ratio:.2f} 倍" if shortfall_ratio is not None else "样本为 0"
        verdict = VERDICT_INSUFFICIENT
        note = (f"样本 n={n} < 检出 {delta_pp:.1f}pp 亏空所需的 {n_required} 期"
                f"（{gap}）；结论：证据不足，不得判为缺陷")
    elif sprt_decision == SPRT_DEFICIT:
        verdict = VERDICT_DEFICIT
        note = (f"n={n} >= {n_required}，SPRT LLR={llr:.1f} 越过上界 {upper:.2f}："
                f"亏空已超出噪声")
    elif sprt_decision == SPRT_BASELINE:
        verdict = VERDICT_BASELINE
        note = (f"n={n} >= {n_required}，SPRT LLR={llr:.1f} 低于下界 {lower:.2f}："
                f"与基线 {p0:.2f} 一致")
    else:
        # 样本量够但两侧边界都没越过：仅凭这次观测仍不足以区分基线与亏空。
        verdict = VERDICT_INSUFFICIENT
        note = (f"n={n} >= {n_required}，但 SPRT LLR={llr:.2f} 落在 "
                f"[{lower:.2f}, {upper:.2f}] 内未越界：证据仍不足以区分基线 "
                f"{p0:.2f} 与亏空 {target:.2f}")

    return {
        "verdict": verdict,
        "observed_rate": observed,
        "expected_rate": p0,
        "diff_pp": diff_pp,
        "n": n,
        "hits": hits,
        "n_required": n_required,
        "shortfall_ratio": shortfall_ratio,
        "llr": llr,
        "boundary_upper": upper,
        "boundary_lower": lower,
        "sprt_decision": sprt_decision,
        "note": note,
    }


def explain(result: dict) -> str:
    """把 :func:`guard_verdict` 的结果渲染成**一行**中文结论（供 CLI 打印）。

    Args:
        result: :func:`guard_verdict` 的返回字典（缺键时按保守默认值渲染）。

    Returns:
        单行字符串，形如::

            [覆盖门] INSUFFICIENT_EVIDENCE · 实测 Top-8 0.7604 vs 等概率基线
            0.8000（-3.96pp，384/505 观测） · 样本 n=505 < ...（实际无换行）

    Raises:
        TypeError: ``result`` 不是字典。
    """
    if not isinstance(result, dict):
        raise TypeError(f"result 必须是 dict，收到 {type(result).__name__}")
    verdict = str(result.get("verdict", VERDICT_INSUFFICIENT))
    hits = int(result.get("hits", 0))
    n = int(result.get("n", 0))
    observed = float(result.get("observed_rate", 0.0))
    expected = float(result.get("expected_rate", P0))
    diff_pp = float(result.get("diff_pp", 0.0))
    note = str(result.get("note", ""))
    return (f"[覆盖门] {verdict} · 实测 Top-8 {observed:.4f} vs 等概率基线 "
            f"{expected:.4f}（{diff_pp:+.2f}pp，{hits}/{n} 观测） · {note}")
