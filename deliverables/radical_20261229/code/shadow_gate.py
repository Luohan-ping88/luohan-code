"""B14 · ASM 影子决策闸门（可复用的纯函数）。

设计意图：把 ASM（自适应稀疏阶混合 e 过程，``common.sparse_order_mixture_log_evalue``）
从「报告用的统计量」升级为「可操作的决策闸门」——只有证据强度真的越过固定阈值时才
允许触动生产策略；否则闸门必须保持关闭。

闸门定义（预注册，先定后用）：
  * e 值：e_t = 10 · q_t，q_t 为 ASM 预测（orders=(0,1,2,3), π=0.5），log_e 为累计对数；
  * 阈值：threshold = ln(20)（即 e ≥ 20，Ville 界 ⟹ 均匀零假设下误报率 ≤ 5%）；
  * 触发：log_e 首次越过阈值记一次；越过之后必须先回落到阈值以下「重新武装」，
    才会再次触发（避免连续多期山顶重复计数）；
  * hit_rate_top8：对每个 t ≥ 3，取 ASM 预测概率最大的 8 个数字，统计真值落在其中的比例
    （ASM 10 个数字都有正概率，故取前 8；均匀基线为 0.8）。

本模块只做计算，不写文件、不读数据，便于被其它脚本/生产代码复用。
"""

from __future__ import annotations

import math

import numpy as np

import common as C

ORDERS = (0, 1, 2, 3)
PI = 0.5
TOP_K = 8


def asm_predictive(
    seq: np.ndarray, orders: tuple[int, ...] = ORDERS, pi: float = PI, alphabet: int = C.N_DIGITS
) -> tuple[np.ndarray, np.ndarray]:
    """返回 (预测概率矩阵 (n, alphabet), 累计 log_e)。

    预测与 ``common.sparse_order_mixture_log_evalue`` 完全同构：q_t = (1-π)/m + π·Σ_k w_k q_k，
    w_k 等权；t<k 的阶回落到均匀。``run_shadow_gate`` 里用 common 的 log_e 做一致性校验。
    """
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    w = np.full(len(orders), 1.0 / len(orders))
    counts: list[dict[tuple, np.ndarray]] = [dict() for _ in orders]
    probs = np.zeros((n, alphabet), dtype=np.float64)
    log_e = np.zeros(n, dtype=np.float64)
    for t in range(n):
        x = int(seq[t])
        ps = np.zeros(len(orders), dtype=np.float64)
        ctxs: list[tuple | None] = []
        for oi, k in enumerate(orders):
            if k > 0 and t < k:
                ctxs.append(None)
                ps[oi] = 1.0 / alphabet
                continue
            ctx = tuple(int(v) for v in seq[t - k:t]) if k > 0 else ()
            ctxs.append(ctx)
            cnt = counts[oi].get(ctx)
            ps[oi] = 1.0 / alphabet if cnt is None else (cnt[x] + 0.5) / (cnt.sum() + alphabet / 2.0)
        q = (1.0 - pi) / alphabet + pi * float(np.dot(w, ps))
        # 记录 t 时刻对 10 个数字的完整预测（用于 top-8）
        full = np.zeros(alphabet, dtype=np.float64)
        for oi, k in enumerate(orders):
            ctx = ctxs[oi]
            if ctx is None:
                full += w[oi] * (1.0 / alphabet)
                continue
            cnt = counts[oi].get(ctx)
            if cnt is None:
                full += w[oi] * (1.0 / alphabet)
            else:
                full += w[oi] * (cnt + 0.5) / (cnt.sum() + alphabet / 2.0)
        probs[t] = (1.0 - pi) / alphabet + pi * full
        log_e[t] = math.log(alphabet * q) + (log_e[t - 1] if t > 0 else 0.0)
        for oi in range(len(orders)):
            ctx = ctxs[oi]
            if ctx is None:
                continue
            cnt = counts[oi].get(ctx)
            if cnt is None:
                cnt = np.zeros(alphabet, dtype=np.float64)
                counts[oi][ctx] = cnt
            cnt[x] += 1.0
    return probs, log_e


def run_shadow_gate(
    seq, threshold: float = math.log(20), top_k: int = TOP_K
) -> dict:
    """纯函数闸门：给定一条数字序列，返回触发记录与诊断量。

    Args:
        seq: 数字序列（0..9）。
        threshold: 触发阈值，作用在累计 log_e 上，默认 ln(20)。
        top_k: hit_rate_top8 里的 top-k（默认 8）。

    Returns:
        {"triggers": [{"t": int, "log_e": float}, ...], "n_triggers": int,
         "max_log_e": float, "final_log_e": float, "hit_rate_top8": float,
         "n_topk_evaluated": int, "crossings_total": int}
    """
    seq = np.asarray(seq, dtype=np.int64)
    probs, log_e = asm_predictive(seq)
    ref = C.sparse_order_mixture_log_evalue(seq, ORDERS, pi=PI)
    consistency = float(np.max(np.abs(log_e - ref))) if len(seq) else 0.0

    triggers: list[dict] = []
    armed = True
    crossings = 0
    for t in range(len(seq)):
        if log_e[t] >= threshold:
            crossings += 1
            if armed:
                triggers.append({"t": int(t), "log_e": float(log_e[t])})
                armed = False
        else:
            armed = True

    hits = 0
    evaluated = 0
    for t in range(3, len(seq)):
        top = set(np.argsort(probs[t])[-top_k:].tolist())
        evaluated += 1
        if int(seq[t]) in top:
            hits += 1

    return {
        "triggers": triggers,
        "n_triggers": len(triggers),
        "max_log_e": float(log_e.max()) if len(seq) else 0.0,
        "final_log_e": float(log_e[-1]) if len(seq) else 0.0,
        "hit_rate_top8": (hits / evaluated) if evaluated else 0.0,
        "hit_rate_n_hits": hits,
        "n_topk_evaluated": evaluated,
        "crossings_total": crossings,
        "threshold": float(threshold),
        "log_e_vs_common_max_abs_diff": consistency,
    }
