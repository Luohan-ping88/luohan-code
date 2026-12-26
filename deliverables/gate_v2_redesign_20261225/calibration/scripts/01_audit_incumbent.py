"""审计现行门控的统计性质：功效、假阴性、多重检验、固定样本 vs 序贯。

产出 ``results/01_audit.json``。全部数字来自本脚本实测（真实归档 + 固定种子模拟）。
"""

from __future__ import annotations

import math

import numpy as np

import _lib as L

SIGMA = 0.218          # 真实归档 480 个位置-期实测（见 §1）
RNG = np.random.default_rng(20261225)


def mde(n: int, sigma: float = SIGMA, alpha: float = 0.05, power: float = 0.8) -> float:
    from scipy import stats

    return float((stats.norm.ppf(1 - alpha) + stats.norm.ppf(power)) * sigma / math.sqrt(n))


def power_fixed(n: int, effect: float, sigma: float = SIGMA, alpha: float = 0.05) -> float:
    from scipy import stats

    nc = -effect * math.sqrt(n) / sigma          # 效应是"改进量"，中心偏左
    return float(stats.nct.cdf(stats.norm.ppf(alpha), df=n - 1, nc=nc))


def audit_sigma() -> dict:
    rows = L.load_archive_rows()
    # ΔNLL = NLL(模型) − NLL(均匀) = −log p_y − log 10
    d = [-(math.log(max(p[y], 1e-12)) + math.log(10.0)) for p, y in rows]
    stats_ = L.describe(d)
    return {"n_rows": len(rows), **stats_, "note": "archive p_model 逐样本 ΔNLL"}


def audit_mde() -> list[dict]:
    ns = [100, 300, 625, 1250, 2500, 5000, 10000, 20000, 38970]
    out = []
    for n in ns:
        one = mde(n)
        two = float((1.959963984540054 + 0.8416212335729143) * SIGMA / math.sqrt(n))
        out.append({
            "n": n,
            "mde_one_sided": round(one, 6),
            "mde_two_sided": round(two, 6),
            "mde_equiv_prob_boost": round(boost_for_kl(one), 4),
        })
    return out


def boost_for_kl(kl: float) -> float:
    """把 KL 增益换算成"某数字概率抬高多少"(ε)：数值反演 digit_boost 曲线。"""
    lo, hi = 0.0, 0.95
    for _ in range(80):
        mid = (lo + hi) / 2
        hi_p = (1 + mid) / 10
        lo_p = (1 - mid / 9) / 10
        val = hi_p * math.log(hi_p / 0.1) + 9 * lo_p * math.log(lo_p / 0.1)
        if val < kl:
            lo = mid
        else:
            hi = mid
    return hi


def audit_fnr() -> list[dict]:
    """旧口径的假阴性率：真实效应存在但判不出显著。"""
    out = []
    for effect in (0.002, 0.005, 0.01, 0.02, 0.05):
        row = {"effect": effect}
        for n in (625, 2500, 10000, 38970):
            row[f"power_n{n}"] = round(power_fixed(n, effect), 4)
            row[f"fnr_n{n}"] = round(1 - power_fixed(n, effect), 4)
        out.append(row)
    return out


def audit_peeking(sim: int = 600, horizon: int = 300, sigma: float = SIGMA) -> dict:
    """固定样本 t 检验逐期查看的误报率 vs e 过程的 Ville 误报率。"""
    from scipy import stats

    from src.core.evaluation.gate_v2 import evalue as ev

    alpha = 0.05
    thr_t = stats.norm.ppf(1 - alpha)
    hits_t = hits_e = hits_t_fixed = 0
    for _ in range(sim):
        x = RNG.normal(0.0, sigma, size=horizon)
        cum = np.cumsum(x)
        k = np.arange(1, horizon + 1)
        mean = cum / k
        var = np.array([x[:i + 1].var(ddof=1) if i >= 1 else np.nan for i in range(horizon)])
        with np.errstate(divide="ignore", invalid="ignore"):
            t = mean / np.sqrt(var / k)
        hits_t += int(np.nanmin(t) <= -thr_t)
        hits_e += int(np.min(-cum) >= math.log(1 / alpha))
        hits_t_fixed += int(t[-1] <= -thr_t)
    return {
        "sim": sim, "horizon": horizon, "alpha": alpha,
        "fixed_t_single_look_fpr": round(hits_t_fixed / sim, 4),
        "fixed_t_peeking_fpr": round(hits_t / sim, 4),
        "eprocess_anytime_fpr": round(hits_e / sim, 4),
        "eprocess_ci": L.wilson(hits_e, sim),
        "inflation_factor": round((hits_t / sim) / alpha, 2),
    }


def audit_multiple_testing(sim: int = 400, m: int = 35, n: int = 625) -> dict:
    """BH 校正的代价：全零族里至少一个假发现；含真信号时的检出率。"""
    from scipy import stats

    from src.core.stats import bh_qvalues

    alpha = 0.05
    null_any = 0
    true_hits = 0
    global_null_any = 0
    effects = [0.0] * (m - 3) + [0.01, 0.02, 0.03]
    for _ in range(sim):
        pvals = []
        for eff in effects:
            d = RNG.normal(-eff, SIGMA, size=n)
            se = d.std(ddof=1) / math.sqrt(n)
            pvals.append(float(stats.norm.cdf(d.mean() / se)))   # 单侧 H1: 均值<0
        q = bh_qvalues(pvals)
        null_any += int(any(x <= alpha for x in q[: m - 3]))
        true_hits += int(any(x <= alpha for x in q[m - 3:]))
        # 纯全局零族：BH 的 FWER 应 ≈ α
        d_null = RNG.normal(0.0, SIGMA, size=(m, n))
        se_null = d_null.std(axis=1, ddof=1) / math.sqrt(n)
        p_null = stats.norm.cdf(d_null.mean(axis=1) / se_null)
        global_null_any += int(any(x <= alpha for x in bh_qvalues(p_null)))
    from src.core.evaluation.skill_identifiability import multiple_testing_tax

    return {
        "sim": sim, "m": m, "n": n, "alpha": alpha,
        "null_block_any_false_discovery": round(null_any / sim, 4),
        "global_null_any_rejection_fwer": round(global_null_any / sim, 4),
        "detect_any_true_of_3": round(true_hits / sim, 4),
        "when_true_effect_0.01_0.02_0.03": True,
        "bonferroni_sample_tax_m35": round(multiple_testing_tax(m, alpha), 3),
        "per_test_mde_at_n": round(mde(n) * math.sqrt(multiple_testing_tax(m, alpha)), 6),
    }


def audit_stream_alpha() -> dict:
    from src.core.evaluation.gate_v2 import evalue as ev

    alpha, m_t = 0.05, 30
    total = sum(ev.stream_alpha(t, m_t, alpha) for t in range(1, 100000))
    return {
        "alpha": alpha, "m_per_cycle": m_t,
        "per_hypothesis_budget": round(float(total), 8),
        "total_budget": round(float(total * m_t), 6),
        "first_cycle_log_threshold": round(ev.stream_threshold(1, m_t, alpha), 4),
        "note": "流级分配：整条流（含无穷多期）的 FWER ≤ α，无需假设期际独立",
    }


def main() -> None:
    payload = {
        "sigma_reference": audit_sigma(),
        "mde_table": audit_mde(),
        "fnr_table": audit_fnr(),
        "peeking": audit_peeking(),
        "multiple_testing": audit_multiple_testing(),
        "stream_alpha": audit_stream_alpha(),
    }
    L.dump("01_audit.json", payload)
    print("sigma:", payload["sigma_reference"])
    print("MDE@625:", payload["mde_table"][2])
    print("peeking:", payload["peeking"])
    print("multiplicity:", payload["multiple_testing"])


if __name__ == "__main__":
    main()
