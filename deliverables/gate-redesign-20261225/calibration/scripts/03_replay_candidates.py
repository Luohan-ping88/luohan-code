"""历史候选回放：旧门控 vs 新门控，逐个给出判定与理由。

候选清单（全部来自仓库/历史轮次，含 1 个"产物缺失"对照组）：

| 候选 | 主张类型 | 期望 |
|---|---|---|
| 6 个零技能模型（stacking/hmm/copula/bsts/mamba/itransformer） | PREDICTION | 不 PASS；更差者 FAIL（伤害） |
| 生产融合分布（archive p_model） | PREDICTION | 不 PASS |
| 覆盖优化器（预算-覆盖） | DECISION | PASS（精确可验，与 ΔNLL 无关） |
| 开奖过程监测（e 过程 + CUSUM） | THEORY | PASS（任意时有效 + 蒙特卡洛界） |
| RME 重启混合变点检测 | THEORY | PASS（递推恒等式 + 检出优势） |
| SAVCE（仓库内无产物） | STRUCTURAL | INCONCLUSIVE（证据缺失，不得判否） |
"""

from __future__ import annotations

import json
import math

import numpy as np

import _lib as L

RNG = np.random.default_rng(20261225)


# ──────────────────────────────────────────────────────────────
#  1. 六个零技能模型 + 融合分布
# ──────────────────────────────────────────────────────────────
def replay_prediction_candidates() -> dict:
    deltas = L.model_deltas()
    rows = []
    for name in list(L.MODELS) + ["ensemble"]:
        d = deltas[name]
        old = L.old_verdict(d)
        new_land = L.new_verdict(d, track="land", claim_id=name)
        new_exp = L.new_verdict(d, track="explore", claim_id=name)
        regime = L.old_regime(d)
        rows.append({
            "candidate": name,
            "n": len(d),
            "delta_nll_mean": round(float(np.mean(d)), 6),
            "t": round(float(np.mean(d) / (np.std(d, ddof=1) / math.sqrt(len(d)))), 3),
            "old_verdict": old["verdict"],
            "old_p_value": old["p_value"],
            "old_p_worse": old["p_worse"],
            "old_regime_state": regime["state"],
            "new_land_verdict": new_land["verdict"],
            "new_land_reasons": new_land["reasons"],
            "new_explore_verdict": new_exp["verdict"],
            "new_log_e_main": new_land["stats"].get("log_e_main"),
            "new_n_required_decision": new_land["stats"].get("n_required_decision"),
        })
    # 生产融合分布（archive 480 个位置-期）
    arch_rows = L.load_archive_rows()
    d_arch = [-(math.log(max(p[y], 1e-12)) + math.log(10.0)) for p, y in arch_rows]
    old = L.old_verdict(d_arch)
    new = L.new_verdict(d_arch, track="land", claim_id="archive_fused")
    rows.append({
        "candidate": "archive_fused_p_model",
        "n": len(d_arch),
        "delta_nll_mean": round(float(np.mean(d_arch)), 6),
        "old_verdict": old["verdict"],
        "old_p_value": old["p_value"],
        "new_land_verdict": new["verdict"],
        "new_land_reasons": new["reasons"],
        "new_explore_verdict": L.new_verdict(d_arch, track="explore")["verdict"],
        "new_log_e_main": new["stats"].get("log_e_main"),
    })
    return {"rows": rows}


# ──────────────────────────────────────────────────────────────
#  2. 覆盖优化器（DECISION 主张）
# ──────────────────────────────────────────────────────────────
def replay_coverage() -> dict:
    from src.core.evaluation import coverage_optimizer as cov
    from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Track, evaluate

    best = cov.optimize(50000, primary_m=4)
    flat = cov.describe([8] * 5)
    ks = best["optimal"]["k"]
    claim = ClaimSpec(
        claim_id="coverage_opt_50k", claim_type=ClaimType.DECISION, track=Track.LAND,
        reproducible=True, rollback_ready=True,
    )
    ev = {
        "exact": [
            {"name": "p_ge4_optimal", "claimed": best["optimal"]["p_ge4"],
             "computed": cov.coverage_at_least(ks, 4)},
            {"name": "p_all5_optimal", "claimed": best["optimal"]["p_all5"],
             "computed": cov.coverage_at_least(ks, 5)},
            {"name": "p_all5_baseline_8s", "claimed": flat["p_all5"],
             "computed": float((0.8) ** 5)},
        ],
        "budget": {"limit": 50000, "used": best["optimal"]["combos"]},
        "utility": {
            # 同期配对：同等预算下"至少中 4 位"的概率差（确定性量，故方差为 0）
            "baseline": [flat["p_ge3"]] * 40,
            "candidate": [best["optimal"]["p_ge4"]] * 40,
        },
    }
    decision = evaluate(claim, ev)
    return {
        "claim": claim.to_dict(),
        "evidence": ev,
        "decision": decision.to_dict(),
        "old_gate_equivalent": {
            "verdict": "INSUFFICIENT/HOLD",
            "why": "旧门控只有 ΔNLL 口径；覆盖优化不改变预测分布 ⇒ ΔNLL=0 ⇒ 永远 HOLD",
        },
        "allocation": best["optimal"],
        "baseline_8s": flat,
    }


# ──────────────────────────────────────────────────────────────
#  3. 开奖过程监测（THEORY 主张）
# ──────────────────────────────────────────────────────────────
def _betting_log_e(stream: np.ndarray, alpha: float, sigma: float) -> float:
    """单数字边际 e 过程（可预测 betting，λ 网格 = gap/σ²）。"""
    from src.core.evaluation.gate_v2 import evalue as ev

    log_ms = []
    for gap in (0.001, 0.002, 0.005, 0.01, 0.02):
        log_ms.append(ev.log_evalue_mu_at_least(0.0, float(-stream.sum()), len(stream), 1.0))
    # 这里用简化的独立同分布增量：stream = 逐期 ΔNLL
    return float(max(log_ms))


def replay_process_monitor(sim: int = 2000, horizon: int = 1200) -> dict:
    """验证"任意时有效的探测器"：H0 报警率 ≤ α；变点后检出率与延迟。"""
    from src.core.evaluation.gate_v2 import evalue as ev

    alpha = 0.05
    # H0：均匀流，q_t = Dirichlet 预测器（KT 混合）⇒ ΔNLL 的负值构成 e 过程
    alarms = 0
    log_m_values = []
    for _ in range(sim):
        counts = np.zeros(10)
        log_m = 0.0
        for _t in range(horizon):
            digit = int(RNG.integers(0, 10))
            log_m += ev.kt_log_increment(counts, digit)
            counts[digit] += 1
        log_m_values.append(log_m)
        alarms += int(log_m >= ev.log_ville_threshold(alpha))
    fpr = alarms / sim

    # 备择：第 400 期起某数字概率 0.2（δ=0.1），统计变点后 1200 期内的检出与延迟
    def alt_run(rng: np.random.Generator, n_streams: int = 400):
        p1 = np.full(10, 0.1)
        p1[0] = 0.2
        p1[1:] = 0.8 / 9
        change = 400
        hits, delays = 0, []
        for _ in range(n_streams):
            counts = np.zeros(10)
            log_m = 0.0
            detected_at = None
            for t in range(change + horizon):
                digit = int(rng.choice(10, p=(p1 if t >= change else np.full(10, 0.1))))
                log_m += ev.kt_log_increment(counts, digit)
                counts[digit] += 1
                if detected_at is None and t >= change and log_m >= ev.log_ville_threshold(alpha):
                    detected_at = t - change + 1
            if detected_at is not None:
                hits += 1
                delays.append(detected_at)
        return hits / n_streams, (float(np.median(delays)) if delays else None)

    detect_rate, median_delay = alt_run(RNG)
    detect_rate_2, median_delay_2 = alt_run(np.random.default_rng(777))

    claim_payload = {
        "identities": [
            {"name": "Ville_threshold_log20", "claimed": round(math.log(20.0), 9),
             "computed": round(ev.log_ville_threshold(0.05), 9), "tol": 1e-9},
        ],
        "mc_bounds": [
            {"name": "fpr<=alpha", "observed": round(fpr, 5), "bound": alpha,
             "direction": "<=", "se": round(math.sqrt(max(fpr * (1 - fpr), 1e-9) / sim), 6)},
            {"name": "detect_rate>=0.5", "observed": round(detect_rate, 4), "bound": 0.5,
             "direction": ">=", "se": round(math.sqrt(max(detect_rate * (1 - detect_rate), 1e-9)
                                                       / 400), 6)},
        ],
        "independent_replication": [
            {"name": "detect_rate_second_seed", "reported": round(detect_rate, 4),
             "reproduced": round(detect_rate_2, 4), "rel_tol": 0.25},
        ],
    }
    from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Track, evaluate

    claim = ClaimSpec(claim_id="draw_process_monitor", claim_type=ClaimType.THEORY,
                      track=Track.EXPLORE, reproducible=True, rollback_ready=True,
                      payload={"require_prediction": False})
    decision = evaluate(claim, claim_payload)
    return {
        "replication": {"detect_rate_seed_a": round(detect_rate, 4),
                        "detect_rate_seed_b": round(detect_rate_2, 4)},
        "sim": {"streams_h0": sim, "horizon": horizon, "h0_alarm_rate": round(fpr, 5),
                "wilson_ci": L.wilson(alarms, sim),
                "alt_streams": 400, "delta": 0.1, "change_at": 400,
                "detect_rate": round(detect_rate, 4),
                "median_delay": median_delay,
                "detect_rate_seed_b": round(detect_rate_2, 4),
                "median_delay_seed_b": median_delay_2},
        "decision": decision.to_dict(),
        "old_gate_equivalent": {
            "verdict": "HOLD",
            "why": "探测器不产生预测分布 ⇒ ΔNLL≈0 ⇒ 旧门控无话可说；"
                   "而它的真实主张是'误报率 ≤ α 且能检出'，属于理论/工程口径",
        },
    }


# ──────────────────────────────────────────────────────────────
#  4. RME 重启混合变点检测（THEORY 主张）
# ──────────────────────────────────────────────────────────────
def replay_rme(sim: int = 300, T: int = 1000, horizon: int = 1200) -> dict:
    from src.core.evaluation.gate_v2 import evalue as ev

    alpha = 0.05
    p1 = np.full(10, 0.1)
    p1[0] = 0.2
    p1[1:] = 0.8 / 9

    def run(detector: str) -> tuple[float, float | None, list[float]]:
        hits, delays, fprs = 0, [], []
        for _ in range(sim):
            counts = np.zeros(10)
            log_plain = 0.0
            log_rme = -math.inf
            detected = None
            for t in range(1, T + horizon + 1):
                digit = int(RNG.choice(10, p=(p1 if t > T else np.full(10, 0.1))))
                inc = ev.kt_log_increment(counts, digit)
                counts[digit] += 1
                log_plain += inc
                log_rme = ev.log_rme_update(log_rme, inc, t)
                stat = log_plain if detector == "plain" else log_rme
                if t > T and detected is None and stat >= ev.log_ville_threshold(alpha):
                    detected = t - T
            if detected is not None:
                hits += 1
                delays.append(detected)
        return hits / sim, (float(np.median(delays)) if delays else None), fprs

    def null_fpr(detector: str, n_streams: int = 3000) -> float:
        hits = 0
        for _ in range(n_streams):
            counts = np.zeros(10)
            log_plain = 0.0
            log_rme = -math.inf
            for t in range(1, 3001):
                digit = int(RNG.integers(0, 10))
                inc = ev.kt_log_increment(counts, digit)
                counts[digit] += 1
                log_plain += inc
                log_rme = ev.log_rme_update(log_rme, inc, t)
                stat = log_plain if detector == "plain" else log_rme
                if stat >= ev.log_ville_threshold(alpha):
                    hits += 1
                    break
        return hits / n_streams

    rate_plain, delay_plain, _ = run("plain")
    rate_rme, delay_rme, _ = run("rme")
    rate_rme_2, delay_rme_2, _ = run("rme")   # 同参数、新随机流：复现性检查
    fpr_plain = null_fpr("plain")
    fpr_rme = null_fpr("rme")

    # 递推 vs 定义式（独立复现的恒等式检查）
    logs = [float(RNG.normal(0.02, 0.3)) for _ in range(50)]
    log_m = -math.inf
    for t, ll in enumerate(logs, start=1):
        log_m = ev.log_rme_update(log_m, ll, t)
    comps = [ev.restart_prior_log(s) + sum(logs[s - 1:]) for s in range(1, len(logs) + 1)]
    arr = np.array(comps)
    m = float(arr.max())
    definition = m + math.log(float(np.exp(arr - m).sum()))

    from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Track, evaluate

    payload = {
        "identities": [
            {"name": "rme_recurrence_equals_definition", "claimed": definition,
             "computed": log_m, "tol": 1e-9},
            {"name": "prior_total_mass", "claimed": 1.0,
             "computed": sum(math.exp(ev.restart_prior_log(t)) for t in range(1, 200001)),
             "tol": 1e-4},
        ],
        "mc_bounds": [
            {"name": "rme_fpr<=alpha", "observed": round(fpr_rme, 5), "bound": alpha,
             "direction": "<=", "se": round(math.sqrt(max(fpr_rme * (1 - fpr_rme), 1e-9) / 3000), 6)},
            {"name": "rme_detect_ge_plain", "observed": round(rate_rme, 4),
             "bound": round(rate_plain, 4), "direction": ">=",
             "se": round(math.sqrt(max(rate_rme * (1 - rate_rme), 1e-9) / sim), 6)},
        ],
        "independent_replication": [
            {"name": "rme_detect_rate_second_seed", "reported": round(rate_rme, 4),
             "reproduced": round(rate_rme_2, 4), "rel_tol": 0.25},
        ],
    }
    claim = ClaimSpec(claim_id="rme_restart_mixture", claim_type=ClaimType.THEORY,
                      track=Track.EXPLORE, reproducible=True, rollback_ready=True,
                      payload={"require_prediction": False})
    decision = evaluate(claim, payload)
    return {
        "replication": {"detect_rate_seed_a": round(rate_rme, 4),
                        "detect_rate_seed_b": round(rate_rme_2, 4)},
        "sim": {"T": T, "delta": 0.1, "streams": sim, "horizon": horizon,
                "plain": {"detect_rate": round(rate_plain, 4), "median_delay": delay_plain,
                          "null_fpr": round(fpr_plain, 5)},
                "rme": {"detect_rate": round(rate_rme, 4), "median_delay": delay_rme,
                        "null_fpr": round(fpr_rme, 5)},
                "rme_seed_b": {"detect_rate": round(rate_rme_2, 4),
                               "median_delay": delay_rme_2}},
        "identity_abs_diff": abs(definition - log_m),
        "decision": decision.to_dict(),
        "old_gate_equivalent": {
            "verdict": "INSUFFICIENT/HOLD",
            "why": "RME 是停止时刻口径的探测器，不产出预测分布；旧门控只有 ACCEPT/HOLD 两态，"
                   "无法表达'误报率达标 + 检出更快'这类结论",
        },
    }


# ──────────────────────────────────────────────────────────────
#  5. SAVCE（产物缺失对照组）
# ──────────────────────────────────────────────────────────────
def replay_savce() -> dict:
    from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Track, evaluate

    claim = ClaimSpec(claim_id="savce", claim_type=ClaimType.STRUCTURAL,
                      track=Track.EXPLORE, declared_effect=0.01,
                      payload={"artifact_required": True})
    decision = evaluate(claim, {"evidence_artifact": False})
    return {
        "decision": decision.to_dict(),
        "artifact_search": {
            "grep": ["SAVCE", "savce"],
            "scope": "仓库全树 + /home/trae 历史轮次目录",
            "hits": 0,
            "conclusion": "本轮任务环境内不存在 SAVCE 的任何代码/文档/台账产物",
        },
        "old_gate_equivalent": {
            "verdict": "HOLD",
            "why": "旧门控把'无足够 ΔNLL 证据'记为 HOLD；新口径区分'证据缺失(产物不存在)'"
                   "与'证据不支持'，前者只能是 INCONCLUSIVE",
        },
    }


def main() -> None:
    payload = {
        "prediction_candidates": replay_prediction_candidates(),
        "coverage_optimizer": replay_coverage(),
        "process_monitor": replay_process_monitor(),
        "rme": replay_rme(),
        "savce": replay_savce(),
    }
    L.dump("03_candidates.json", payload)

    print("== prediction candidates ==")
    for r in payload["prediction_candidates"]["rows"]:
        print(f"  {r['candidate']:22s} n={r['n']:4d} mean={r['delta_nll_mean']:+.4f} "
              f"old={r['old_verdict']:12s} new_land={r['new_land_verdict']:12s} "
              f"{r['new_land_reasons']}")
    for key in ("coverage_optimizer", "process_monitor", "rme", "savce"):
        d = payload[key]["decision"]
        print(f"== {key}: {d['verdict']} {d['reasons']}")
    print("process sim:", payload["process_monitor"]["sim"])
    print("rme sim:", payload["rme"]["sim"], "identity_abs_diff",
          payload["rme"]["identity_abs_diff"])


if __name__ == "__main__":
    main()
