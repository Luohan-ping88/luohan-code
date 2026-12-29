"""W5 · 证据驱动的阶选择（B11）：Hedge 加权的在线阶专家聚合。

背景：固定等权的阶混合（ASM，orders=(0,1,2,3)）与稀疏阶先验（order=2, pi=0.5）
在 lag=3、delta=0.2、n=1000 上均只有 0.03 检出率——等权把质量平摊给了「无信息
的深阶专家」，而 lag=3 的信息恰好需要深阶专家。B11 的猜想：让每个阶专家按自己的
**在线预测表现**争取权重（指数/Hedge 更新）即可把权重集中到正确阶上，从而恢复功效。

模型：
  专家 k ∈ {0,1,2,3}：q_k(x_t | 最近 k 个符号) 用与 common.sparse_order_mixture_log_evalue
  完全相同的 KT 计数规则（(n_x+0.5)/(n+ m/2)，未见上下文退回 1/m）。
  权重：w_{k,0}=1/K；观测 x_t 后 w_{k,t} ∝ w_{k,t-1}·exp(eta·log(q_k(x_t)/(1/m)))，再归一化。
  混合：q_t = Σ_k w_{k,t-1} q_k(x_t)；e_t = m·q_t；累计 log_e。
  hedge_pi50：q_t = (1-π)/m + π·Σ_k w_{k,t-1} q_k(x_t)，π=0.5。

有效性：w_{k,t-1} 只依赖 x_{<t}（可预测），q_t 是可预测的凸组合概率分布，
故 H0「x_t iid 均匀」下 E[m·q_t | F_{t-1}] = 1，e_t 为鞅；max_t e_t 由 Ville 不等式
随时有效（水平 α 的界为 1/α）。检测规则：max_t log_e_t ≥ log(20)（α=0.05）。

事前登记阈值（运行前写入，不因结果调整）：
  H0(delta=0) 检出率 ≤ 0.05；
  lag=1, delta=0.2 检出 ≥ 0.95；
  lag=2, delta=0.2 检出 ≥ 0.95；
  lag=3, delta=0.2 检出 ≥ 0.60（B11 判「解决」的门槛）。

事后诊断（``posthoc_small_eta``，不属于事前登记，不改变任何阈值与判定）：登记的两个
学习率 eta∈{0.5,1.0} 相对每步对数损失差（量级 1~2 nats）过大，权重会在阶专家之间剧烈
摆动（实测可达 order3→order2→order0）。故补一组更小 eta 的扫描以定位失败原因是「机制
无效」还是「步长过大」；结论仍以事前登记单元的判定为准。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C

THRESH = math.log(20.0)  # α=0.05

ORDERS = (0, 1, 2, 3)
HEDGE_METHODS = ("hedge_eta0.5", "hedge_eta1.0", "hedge_pi50")
BASE_METHODS = ("order_mix_0_3", "sparse2_pi50", "asm_pi50")
ALL_METHODS = HEDGE_METHODS + BASE_METHODS


def hedge_log_evalue(
    seq: np.ndarray,
    eta: float,
    orders: tuple[int, ...] = ORDERS,
    pi: float = 1.0,
    alphabet: int = C.N_DIGITS,
) -> np.ndarray:
    """Hedge 加权阶混合的累计 log e 路径。

    pi=1.0 为纯混合；pi<1 为 (1-π)/m + π·混合 的稀疏收缩变体。
    专家概率与 common.sparse_order_mixture_log_evalue 完全一致（同一 KT 规则）。
    """
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    k_n = len(orders)
    logw = np.full(k_n, -math.log(k_n), dtype=np.float64)  # 等权初值
    counts: list[dict[tuple, np.ndarray]] = [dict() for _ in orders]
    log_e = np.zeros(n, dtype=np.float64)
    for t in range(n):
        x = int(seq[t])
        probs = np.zeros(k_n, dtype=np.float64)
        ctxs: list[tuple | None] = []
        for oi, k in enumerate(orders):
            if k > 0 and t < k:
                ctxs.append(None)
                probs[oi] = 1.0 / alphabet
                continue
            ctx = tuple(int(v) for v in seq[t - k:t]) if k > 0 else ()
            ctxs.append(ctx)
            cnt = counts[oi].get(ctx)
            probs[oi] = (
                1.0 / alphabet if cnt is None else (cnt[x] + 0.5) / (cnt.sum() + alphabet / 2.0)
            )
        w = np.exp(logw - logw.max())
        w /= w.sum()
        qk = float(np.dot(w, probs))
        q = (1.0 - pi) / alphabet + pi * qk
        log_e[t] = math.log(alphabet * q) + (log_e[t - 1] if t > 0 else 0.0)
        for oi in range(k_n):
            ctx = ctxs[oi]
            if ctx is None:
                continue
            cnt = counts[oi].get(ctx)
            if cnt is None:
                cnt = np.zeros(alphabet, dtype=np.float64)
                counts[oi][ctx] = cnt
            cnt[x] += 1.0
        # Hedge 更新：w_k ∝ w_k · exp(eta·log(q_k/(1/m)))
        logw = logw + eta * np.log(probs * alphabet)
        logw -= logw.max()
    return log_e


def method_log_evalue(seq: np.ndarray, method: str) -> np.ndarray:
    if method == "hedge_eta0.5":
        return hedge_log_evalue(seq, eta=0.5)
    if method == "hedge_eta1.0":
        return hedge_log_evalue(seq, eta=1.0)
    if method == "hedge_pi50":
        return hedge_log_evalue(seq, eta=1.0, pi=0.5)
    if method.startswith("hedge_e"):  # 事后诊断命名：hedge_e0.05 / hedge_e0.05_pi50
        body = method[len("hedge_e"):]
        pi = 1.0
        if body.endswith("_pi50"):
            body = body[: -len("_pi50")]
            pi = 0.5
        return hedge_log_evalue(seq, eta=float(body), pi=pi)
    if method == "order_mix_0_3":
        return C.order_mixture_log_evalue(seq, ORDERS)
    if method == "sparse2_pi50":
        return C.sparse_prior_log_evalue(seq, order=2, pi=0.5)
    if method == "asm_pi50":
        return C.sparse_order_mixture_log_evalue(seq, ORDERS, pi=0.5)
    raise ValueError(method)


def norm_check(method: str, n: int = 300) -> float:
    """Σ_x exp(单步增量) 应 = m；校验每次预测是归一化分布。"""
    rng = np.random.default_rng(C.SEED + 3)
    seq = rng.integers(0, 10, size=n).astype(np.int64)
    base = 0.0 if len(seq) == 0 else float(method_log_evalue(seq, method)[-1])
    incs = []
    for cand in range(10):
        s2 = np.concatenate([seq, [cand]]).astype(np.int64)
        incs.append(float(method_log_evalue(s2, method)[-1]) - base)
    return abs(float(np.sum(np.exp(incs))) - 10.0)


def cell_task(lag: int, delta: float, reps: int, n: int, methods: tuple[str, ...] = ALL_METHODS):
    """单个 (lag, delta) 单元的蒙特卡洛；rng 由 (SEED, lag, delta) 独立派生。"""
    rng = np.random.default_rng([C.SEED, lag, int(round(delta * 1000))])
    acc = {m: {"det": 0, "max_log_e": 0.0} for m in methods}
    for _ in range(reps):
        seq = C.synthetic_lag(n, lag, delta, rng)
        for m in methods:
            v = float(np.max(method_log_evalue(seq, m)))
            acc[m]["det"] += int(v >= THRESH)
            acc[m]["max_log_e"] += v
    return {
        m: {
            "detect_rate": acc[m]["det"] / reps,
            "wilson_ci": list(C.wilson_ci(acc[m]["det"], reps)),
            "mean_max_log_e": acc[m]["max_log_e"] / reps,
            "detections": acc[m]["det"],
        }
        for m in methods
    }


def main() -> None:
    t0 = time.time()
    data = C.load_draws()
    n_real = len(data)
    reps = 60
    n_syn = 1000
    lags = (1, 2, 3)
    deltas = (0.0, 0.2)

    payload: dict = {
        "workflow": "W5 evidence-driven order selection (B11): Hedge-weighted per-order experts",
        "env": C.dump_env(),
        "threshold_log_e": THRESH,
        "methods": {
            "hedge_eta0.5": "Hedge 权重(eta=0.5) 聚合 4 个 KT 阶专家 0..3",
            "hedge_eta1.0": "Hedge 权重(eta=1.0)",
            "hedge_pi50": "Hedge(eta=1.0) + π=0.5 稀疏收缩",
            "order_mix_0_3": "固定等权阶混合（对照）",
            "sparse2_pi50": "稀疏阶先验 order=2, π=0.5（对照）",
            "asm_pi50": "固定等权混合 + π=0.5（对照）",
        },
        "preregistration": {},
        "self_checks": {"norm_err": {m: norm_check(m) for m in ALL_METHODS}},
        "power": {},
        "real_data": {},
    }

    print("W5: power cells (lags=%s, deltas=%s, reps=%d, n=%d)" % (lags, deltas, reps, n_syn))
    for delta in deltas:
        for lag in lags:
            key = f"lag_{lag}_delta_{delta}"
            payload["power"][key] = cell_task(lag, delta, reps, n_syn)
            print("  done", key, "in %.1fs" % (time.time() - t0))
    payload["power"]["_design"] = {
        "reps": reps,
        "n": n_syn,
        "rng": "np.random.default_rng([SEED, lag, round(delta*1000)])，每单元独立",
        "reps_note": "未缩减重复次数（全网格 60 rep，运行时间充裕）",
    }

    # 事前登记的四条阈值
    paid = payload["power"]
    h0_keys = [f"lag_{lag}_delta_0.0" for lag in lags]
    h0_per_lag = {k: paid[k]["hedge_eta1.0"]["detect_rate"] for k in h0_keys}
    h0_pooled = sum(paid[k]["hedge_eta1.0"]["detections"] for k in h0_keys) / (reps * len(h0_keys))
    bars = {
        "H0_delta_0_detect_rate_le_0.05": {
            "bar": "<= 0.05",
            "observed_per_lag_hedge_eta1.0": h0_per_lag,
            "observed_pooled_hedge_eta1.0": h0_pooled,
            "passed": bool(h0_pooled <= 0.05 and max(h0_per_lag.values()) <= 0.05),
        },
        "lag1_delta_0.2_detect_rate_ge_0.95": {
            "bar": ">= 0.95",
            "observed_hedge_eta1.0": paid["lag_1_delta_0.2"]["hedge_eta1.0"]["detect_rate"],
            "observed_hedge_eta0.5": paid["lag_1_delta_0.2"]["hedge_eta0.5"]["detect_rate"],
            "observed_hedge_pi50": paid["lag_1_delta_0.2"]["hedge_pi50"]["detect_rate"],
            "passed": bool(
                max(
                    paid["lag_1_delta_0.2"][m]["detect_rate"] for m in HEDGE_METHODS
                )
                >= 0.95
            ),
        },
        "lag2_delta_0.2_detect_rate_ge_0.95": {
            "bar": ">= 0.95",
            "observed_hedge_eta1.0": paid["lag_2_delta_0.2"]["hedge_eta1.0"]["detect_rate"],
            "observed_hedge_eta0.5": paid["lag_2_delta_0.2"]["hedge_eta0.5"]["detect_rate"],
            "observed_hedge_pi50": paid["lag_2_delta_0.2"]["hedge_pi50"]["detect_rate"],
            "passed": bool(
                max(
                    paid["lag_2_delta_0.2"][m]["detect_rate"] for m in HEDGE_METHODS
                )
                >= 0.95
            ),
        },
        "lag3_delta_0.2_detect_rate_ge_0.60__B11_solved": {
            "bar": ">= 0.60",
            "observed_hedge_eta1.0": paid["lag_3_delta_0.2"]["hedge_eta1.0"]["detect_rate"],
            "observed_hedge_eta0.5": paid["lag_3_delta_0.2"]["hedge_eta0.5"]["detect_rate"],
            "observed_hedge_pi50": paid["lag_3_delta_0.2"]["hedge_pi50"]["detect_rate"],
            "observed_baseline_order_mix_0_3": paid["lag_3_delta_0.2"]["order_mix_0_3"][
                "detect_rate"
            ],
            "observed_baseline_sparse2_pi50": paid["lag_3_delta_0.2"]["sparse2_pi50"]["detect_rate"],
            "passed": bool(
                max(
                    paid["lag_3_delta_0.2"][m]["detect_rate"] for m in HEDGE_METHODS
                )
                >= 0.60
            ),
        },
    }
    payload["preregistration"] = bars
    payload["preregistration_rule"] = (
        "四条阈值均在运行前登记（见模块 docstring），运行后不调整；H0 以 pooled(3 lag × 60 rep = 180 条零假设序列)"
        "与逐 lag 两种口径同时核对；功效阈值取三个 Hedge 变体中的最大值（任一形态达标即视为该变体解决问题，"
        "同时逐变体数字原样记录）。"
    )

    # 事后诊断：更小学习率扫描（不属于事前登记；阈值与判定不变）
    post_etas = (0.02, 0.05, 0.1, 0.2)
    post_methods = tuple(
        f"hedge_e{e}" for e in post_etas
    ) + tuple(f"hedge_e{e}_pi50" for e in post_etas)
    payload["posthoc_small_eta"] = {
        "_note": (
            "事后诊断，非事前登记；仅用于区分「Hedge 机制无效」与「登记步长过大」。"
            "检测阈值仍为 log(20)，网格与 rng 派生方式与事前单元完全一致。"
        ),
        "etas": list(post_etas),
        "cells": {},
    }
    print("W5: post-hoc small-eta scan")
    for delta in (0.0, 0.2):
        for lag in lags:
            key = f"lag_{lag}_delta_{delta}"
            payload["posthoc_small_eta"]["cells"][key] = cell_task(
                lag, delta, reps, n_syn, post_methods
            )
            print("  done", key, "in %.1fs" % (time.time() - t0))

    # 真实数据：5 个位置流
    print("W5: real data (%d draws)" % n_real)
    for pos_i, pos in enumerate(C.POSITIONS):
        seq = data.digits[:, pos_i].astype(np.int64)
        row = {}
        for m in ALL_METHODS:
            path = method_log_evalue(seq, m)
            row[m] = {
                "max_log_e": float(np.max(path)),
                "final_log_e": float(path[-1]),
                "detect": bool(np.max(path) >= THRESH),
            }
        payload["real_data"][pos] = row
        print("  ", pos, "max over methods =",
              round(max(v["max_log_e"] for v in row.values()), 3))
    payload["real_data"]["_max_log_e_over_all"] = float(
        max(v["max_log_e"] for p in C.POSITIONS for v in payload["real_data"][p].values())
    )
    payload["real_data"]["_any_detect"] = bool(
        any(v["detect"] for p in C.POSITIONS for v in payload["real_data"][p].values())
    )

    payload["elapsed_sec"] = round(time.time() - t0, 1)
    path = C.write_json("w5_evidence_order.json", payload)
    print("W5 done in %ss -> %s" % (payload["elapsed_sec"], path))
    for k, v in bars.items():
        print("  bar", k, "passed=", v["passed"])


if __name__ == "__main__":
    main()
