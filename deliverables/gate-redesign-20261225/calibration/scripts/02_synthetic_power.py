"""合成真/伪信号的新旧门控对照：功效曲线与所需样本量。

信号族（可解释、可复现）：
* ``aligned``：真实分布 ``p_ε``（某位数字概率 ×(1+ε)），候选模型 ``q = p_ε``
  ——"模型恰好抓住了机制"的最好情形，效应 = ``KL(p_ε‖u)``；
* ``misaligned``：同一 ``p_ε``，但候选把概率加在**另一个**数字上
  ——方向错误，任何门控都不该放行；
* ``null_uniform``：``q = u``（完全校准的零假设）；
* ``null_noise``：``q = softmax(随机倾斜)`` 且与真值独立——**现实中的"噪声候选"**。

产出 ``results/02_power.json``。
"""

from __future__ import annotations

import math

import numpy as np

import _lib as L

RNG = np.random.default_rng(20261225)
SIGMA = 0.218
NS = (100, 300, 625, 1250, 2500, 5000, 10000, 20000, 38970)
EFFECTS = (0.002, 0.005, 0.01, 0.02, 0.05)
SIMS = 400
MME = 0.005
ALPHA_LAND, ALPHA_EXPLORE, ALPHA_HARM = 0.01, 0.10, 0.05


def p_boost(eps: float, digit: int = 0) -> np.ndarray:
    p = np.full(10, (1.0 - eps / 9.0) / 10.0)
    p[digit] = (1.0 + eps) / 10.0
    return p


def kl_to_uniform(p: np.ndarray) -> float:
    return float(np.sum(p * np.log(p / 0.1)))


def eps_for_effect(effect: float) -> float:
    lo, hi = 0.0, 0.95
    for _ in range(60):
        mid = (lo + hi) / 2
        if kl_to_uniform(p_boost(mid)) < effect:
            lo = mid
        else:
            hi = mid
    return hi


def simulate(effect: float, kind: str, sims: int = SIMS, max_n: int = max(NS)):
    """返回逐样本 ΔNLL 矩阵 (sims, max_n)。"""
    if kind in {"null_uniform", "null_noise"}:
        p_true = np.full(10, 0.1)
    else:
        p_true = p_boost(eps_for_effect(effect))
    ys = RNG.choice(10, size=(sims, max_n), p=p_true)
    if kind == "null_uniform":
        q = np.full((sims, max_n, 10), 0.1)
    elif kind == "null_noise":
        # 每条流一个固定的随机倾斜模型（与真值无关）
        logits = RNG.normal(0.0, 0.6, size=(sims, 10))
        q_one = np.exp(logits - logits.max(axis=1, keepdims=True))
        q_one /= q_one.sum(axis=1, keepdims=True)
        q = np.repeat(q_one[:, None, :], max_n, axis=1)
    else:
        qd = p_boost(eps_for_effect(effect))
        if kind == "misaligned":
            qd = np.roll(qd, 5)  # 把概率加到"错"的数字上
        q = np.repeat(qd[None, None, :], sims, axis=0).repeat(max_n, axis=1)
    qy = np.take_along_axis(q, ys[:, :, None], axis=2)[:, :, 0]
    return -np.log(np.clip(qy, 1e-12, None)) - math.log(10.0)


def rates(deltas: np.ndarray) -> dict:
    """在 NS 各检查点上统计旧/新门控的通过率（新口径直接调 gate_v2.evalue）。"""
    from src.core.evaluation.gate_v2 import evalue as ev

    csum = np.cumsum(deltas, axis=1)
    csq = np.cumsum(deltas ** 2, axis=1)
    grid = (0.001, 0.002, 0.005, 0.01, 0.02)
    out = {}
    for n in NS:
        s = csum[:, n - 1]
        mean = s / n
        var = np.maximum(csq[:, n - 1] / n - mean ** 2, 0.0) * n / (n - 1.0)
        se = np.sqrt(var / n)
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.where(se > 0, mean / np.where(se > 0, se, 1.0), 0.0)
        from scipy import stats

        p_old = stats.norm.cdf(t)
        old_pass = (mean < 0) & (p_old <= 0.05)

        s2 = SIGMA ** 2
        lams = np.array([g / s2 for g in grid])
        # H0: μ ≥ −MME（PASS 方向）与 H0: μ ≤ −MME（FAIL 方向）
        log_e_pass = np.array([-lam * (s + n * MME) - n * lam * lam * s2 / 2 for lam in lams])
        log_e_fail = np.array([lam * (s + n * MME) - n * lam * lam * s2 / 2 for lam in lams])

        def mix(mat):
            m = mat.max(axis=0)
            return m + np.log(np.exp(mat - m).mean(axis=0))

        log_e_main = -s
        new_land = (mix(log_e_pass) >= math.log(1 / ALPHA_LAND)) & (
            log_e_main >= math.log(1 / ALPHA_LAND))
        new_explore = (log_e_main >= math.log(1 / ALPHA_EXPLORE)) & (mean < 0)
        new_fail_absent = mix(log_e_fail) >= math.log(1 / ALPHA_LAND)
        harm = log_e_main <= -math.log(1 / ALPHA_HARM)
        out[str(n)] = {
            "old_accept": round(float(old_pass.mean()), 4),
            "new_land_pass": round(float(new_land.mean()), 4),
            "new_explore_pass": round(float(new_explore.mean()), 4),
            "new_fail_absent": round(float(new_fail_absent.mean()), 4),
            "new_harm_fail": round(float(harm.mean()), 4),
        }
    return out


def first_n_reaching(curve: dict, key: str, target: float = 0.8) -> int | None:
    for n in NS:
        if curve[str(n)][key] >= target:
            return n
    return None


def main() -> None:
    payload = {"config": {"sigma": SIGMA, "mme": MME, "sims": SIMS, "ns": list(NS)},
               "families": {}}

    for effect in EFFECTS:
        tag = f"aligned_effect_{effect}"
        payload["families"][tag] = {
            "kind": "aligned",
            "effect": effect,
            "eps": round(eps_for_effect(effect), 4),
            "curves": rates(simulate(effect, "aligned")),
        }
    payload["families"]["misaligned_effect_0.02"] = {
        "kind": "misaligned", "effect": 0.02,
        "curves": rates(simulate(0.02, "misaligned")),
    }
    payload["families"]["null_uniform"] = {
        "kind": "null_uniform", "effect": 0.0,
        "curves": rates(simulate(0.0, "null_uniform")),
    }
    payload["families"]["null_noise"] = {
        "kind": "null_noise", "effect": 0.0,
        "curves": rates(simulate(0.0, "null_noise")),
    }

    # 80% 功效所需样本量（经验 vs 解析）
    from src.core.evaluation.gate_v2 import power as pw

    need = []
    for effect in EFFECTS:
        fam = payload["families"][f"aligned_effect_{effect}"]["curves"]
        need.append({
            "effect": effect,
            "old_accept_n80": first_n_reaching(fam, "old_accept"),
            "new_land_n80": first_n_reaching(fam, "new_land_pass"),
            "analytic_old_n": pw.n_required_fixed(effect, SIGMA, 0.05, 0.8),
            "analytic_new_n": pw.n_required_eprocess(effect, SIGMA, ALPHA_LAND, 0.8),
            "analytic_absence_n": pw.n_required_eprocess(effect, SIGMA, 0.05, 0.8),
        })
    payload["required_n"] = need
    L.dump("02_power.json", payload)

    for tag, fam in payload["families"].items():
        row = {n: fam["curves"][str(n)]["old_accept"] for n in (625, 2500, 38970)}
        print(tag, "old", row)
    print("required_n:")
    for r in need:
        print(" ", r)


if __name__ == "__main__":
    main()
