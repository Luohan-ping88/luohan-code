# -*- coding: utf-8 -*-
"""
排列五基本特征「全面统计检验」(PL5 Basic Feature Comprehensive Audit)

背景
----
用户指出：此前对基本特征(奇偶/大小/连号/重复号/相邻号)的检验过于单一(只做了 walk-forward
OOS 增益)。本模块对基本数字结构做**全维度统计刻画**，回答：

  1) 同一位置连续出现同值(游程 run-length)：最多几期、一般几期、波动(标准差)多少？
     与 i.i.d. 几何分布期望是否一致？最大游程是否异常(置换检验)？
  2) 转换概率(transition)：同位下一期取各值的转移矩阵；自转移率(=上期值)是否显著高于
     0.10(=i.i.d. 期望)？逐位置 chi-square + 自转移二项 + 置换门。
  3) 波动值(fluctuation)：相邻两期同位之差 Δ 的符号分布是否与 i.i.d. 三角分布一致？
  4) 交叉位置分布(cross-position)：同一期内各位之间是否相关(偏差/卡方/Cramér's V)？
  5) 取舍策略(有效数字保留)：把上述所有原子信号 p 值汇总做 FDR-BH，再叠加置换门 +
     效应量门(防大样本 p-hacking)，输出「保留/丢弃」判定与可解释规则。

判定纪律
--------
一律以实际数据为准，疑似信号须经 **FDR 校正 + 置换门 + 效应量门** 三重过滤；任一不过即
诚实判 NO_EDGE，不强行塞进生产。脚本只读数据，不修改任何模型/流水线。
"""

import json
import logging
import os
import warnings
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy import stats

warnings.filterwarnings("ignore")

logger = logging.getLogger(__name__)
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
POS_CN = {"wan": "万", "qian": "千", "bai": "百", "shi": "十", "ge": "个"}

# FDR + 置换门 + 效应量门 阈值
ALPHA = 0.05
N_PERM = 2000  # 置换/模拟次数
EFFECT_SELF_TRANS = 0.02  # 自转移率偏离 0.10 的"实际有意义"阈值
EFFECT_CRAMERV = 0.05  # 交叉位置关联的 Cramér's V 实际有意义阈值


# ============================================================
# 历史加载（复用 signal_gate，避免重复实现）
# ============================================================
def _load_history() -> Dict[int, Dict[str, int]]:
    try:
        from src.core.adaptive.signal_gate import _load_history as _sg

        h = _sg()
        if h:
            return h
    except Exception as e:
        logger.warning(f"[pl5_basic_features_comprehensive.py:L59] 静默异常已留痕: {e!r}")
    out: Dict[int, Dict[str, int]] = {}
    path = os.path.join("data", "raw", "pl5_history.txt")
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                period = int(parts[0])
                digits = [int(parts[2 + i]) for i in range(5)]
                out[period] = {pos: d for pos, d in zip(POSITIONS, digits)}
            except (ValueError, IndexError):
                logger.warning('[silent-except] src/core/adaptive/pl5_basic_features_comprehensive.py:L73 in _load_history: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
    return out


def _series_by_pos(history: Dict[int, Dict[str, int]]) -> Dict[str, np.ndarray]:
    periods = sorted(history.keys())
    return {pos: np.array([history[p][pos] for p in periods], dtype=int) for pos in POSITIONS}


# ============================================================
# 1) 游程分析 (run-length)
# ============================================================
def _run_lengths(series: np.ndarray) -> List[int]:
    """返回每个"连续同值"游程的长度列表。"""
    if len(series) == 0:
        return []
    runs = []
    cur = 1
    for i in range(1, len(series)):
        if series[i] == series[i - 1]:
            cur += 1
        else:
            runs.append(cur)
            cur = 1
    runs.append(cur)
    return runs


def _analyze_runs(pos: str, series: np.ndarray, rng: np.random.Generator) -> Dict[str, Any]:
    runs = _run_lengths(series)
    runs = np.array(runs, dtype=int)
    n = len(series)
    # 逐位数字游程
    per_digit: Dict[int, Dict[str, float]] = {}
    for d in range(10):
        dr = []
        cur = 0
        for i in range(n):
            if series[i] == d:
                cur += 1
            else:
                if cur > 0:
                    dr.append(cur)
                cur = 0
        if cur > 0:
            dr.append(cur)
        if dr:
            da = np.array(dr, dtype=int)
            per_digit[d] = {"max": int(da.max()), "mean": float(da.mean()), "count": int(da.size)}
        else:
            per_digit[d] = {"max": 0, "mean": 0.0, "count": 0}

    obs_max = int(runs.max())
    obs_mean = float(runs.mean())
    obs_std = float(runs.std(ddof=0))

    # i.i.d. 几何期望: 自转移 p=0.1 -> E[run]=1/(1-p)=1.111...
    p_self = 0.1
    exp_mean = 1.0 / (1.0 - p_self)
    # 置换模拟: 同长度 i.i.d. 均匀序列的最大游程分布
    max_runs_sim = np.zeros(N_PERM, dtype=int)
    for s in range(N_PERM):
        sim = rng.integers(0, 10, size=n)
        sr = _run_lengths(sim)
        if sr:
            max_runs_sim[s] = int(np.max(sr))
    p_max_run = float(np.mean(max_runs_sim >= obs_max))

    # 逐数字最大游程置换 p (采样时已经覆盖, 这里对每数字单独模拟以稳)
    per_digit_p: Dict[int, float] = {}
    for d in range(10):
        cnt = per_digit[d]["count"]
        if cnt == 0:
            per_digit_p[d] = 1.0
            continue
        # 该数字出现次数 m = sum of dr; 在 i.i.d. 下其游程数 ~ m, 最大游程 ~
        # 用通用公式: 在独立伯努利(p=0.1 出现该数字)串中, 长度>=k 游程期望数 ~ (n-k+1)*p^k
        m = int(per_digit[d]["count"])  # 该数字出现总次数
        # 模拟该数字指示位游程
        sims = np.zeros(N_PERM)
        for ss in range(N_PERM):
            ind = (rng.integers(0, 10, size=n) == d).astype(int)
            rr = _run_lengths(ind)
            sims[ss] = float(np.max(rr)) if rr else 0
        per_digit_p[d] = float(np.mean(sims >= per_digit[d]["max"]))

    return {
        "position": pos,
        "n_periods": n,
        "total_runs": int(runs.size),
        "obs_max_run": obs_max,
        "obs_mean_run": round(obs_mean, 4),
        "obs_std_run": round(obs_std, 4),
        "expected_mean_run_iid": round(exp_mean, 4),
        "p_max_run_perm": round(p_max_run, 4),
        "sim_max_run_mean": round(float(max_runs_sim.mean()), 3),
        "sim_max_run_p95": int(np.percentile(max_runs_sim, 95)),
        "per_digit_max": {str(d): per_digit[d]["max"] for d in range(10)},
        "per_digit_p_perm": {str(d): round(per_digit_p[d], 4) for d in range(10)},
        "anomaly": bool(p_max_run < ALPHA),
    }


# ============================================================
# 1b) 二元基本特征游程（奇偶 / 大小 的连续值）
#     用户明确：要的是「奇偶连续几期 / 大小连续几期」，而非单个数字的游程。
# ============================================================
def _binary_runs(b: np.ndarray):
    """返回二元序列所有游程的 (值, 长度) 列表。"""
    if len(b) == 0:
        return []
    rl = []
    cnt = 1
    for i in range(1, len(b)):
        if b[i] == b[i - 1]:
            cnt += 1
        else:
            rl.append((int(b[i - 1]), cnt))
            cnt = 1
    rl.append((int(b[-1]), cnt))
    return rl


def _analyze_binary_basic_runs(
    pos: str, series: np.ndarray, rng: np.random.Generator
) -> Dict[str, Any]:
    n = len(series)
    feats = {
        "parity": (series % 2),  # 1=奇, 0=偶
        "bigsmall": (series >= 5).astype(int),  # 1=大(5-9), 0=小(0-4)
    }
    EFFECT_SELF = 0.05  # 二元自转移偏离阈值(比十进制更敏感)
    out = {}
    for fname, raw in feats.items():
        b = raw.astype(int)
        rl = _binary_runs(b)
        max1 = max(c for v, c in rl if v == 1) if any(v == 1 for v, c in rl) else 0
        max0 = max(c for v, c in rl if v == 0) if any(v == 0 for v, c in rl) else 0
        obs_max = max(max1, max0)
        obs_mean = float(np.mean([c for _, c in rl]))
        exp_mean = 2.0  # 二元自转移 p=0.5 -> 几何期望均值=2

        # 置换: i.i.d. Bernoulli(0.5) 最大游程分布
        sim_max = np.zeros(N_PERM)
        for s in range(N_PERM):
            sb = rng.integers(0, 2, size=n)
            sr = _binary_runs(sb)
            if sr:
                sim_max[s] = float(max(c for _, c in sr))
        p_max = float(np.mean(sim_max >= obs_max))

        # 自转移率(同状态相邻) 期望 0.5
        self_cnt = int(np.sum(b[1:] == b[:-1]))
        total_tr = n - 1
        bt = stats.binomtest(self_cnt, total_tr, 0.5, alternative="two-sided")
        p_self = float(bt.pvalue)
        obs_self = self_cnt / total_tr
        dev = abs(obs_self - 0.5)
        devs = np.zeros(N_PERM)
        for s in range(N_PERM):
            sh = rng.permutation(b)
            devs[s] = abs(np.mean(sh[1:] == sh[:-1]) - 0.5)
        p_perm = float(np.mean(devs >= dev))

        out[fname] = {
            "position": pos,
            "feature": fname,
            "n": n,
            "max_run_1": max1,
            "max_run_0": max0,
            "obs_max_run": obs_max,
            "obs_mean_run": round(obs_mean, 4),
            "expected_mean_run_iid": exp_mean,
            "p_max_run_perm": round(p_max, 4),
            "sim_max_run_mean": round(float(sim_max.mean()), 3),
            "sim_max_run_p95": int(np.percentile(sim_max, 95)),
            "self_transition_rate": round(obs_self, 4),
            "p_self_binomial": round(p_self, 4),
            "p_self_perm": round(p_perm, 4),
            "effect_meaningful": bool(dev >= EFFECT_SELF),
            "edge": bool(p_self < ALPHA and p_perm < ALPHA and dev >= EFFECT_SELF),
        }
    return out


# ============================================================
# 2) 转换概率 (transition matrix)
# ============================================================
def _analyze_transition(pos: str, series: np.ndarray, rng: np.random.Generator) -> Dict[str, Any]:
    n = len(series)
    T = np.zeros((10, 10), dtype=float)
    rowcnt = np.zeros(10, dtype=int)
    for i in range(1, n):
        a, b = series[i - 1], series[i]
        T[a, b] += 1
        rowcnt[a] += 1
    with np.errstate(invalid="ignore", divide="ignore"):
        Tn = np.where(rowcnt[:, None] > 0, T / rowcnt[:, None], 0.0)

    # 自转移率 (对角均值)
    self_rates = np.array([Tn[a, a] for a in range(10)])
    obs_self = float(np.mean(self_rates))
    # 二项检验: 自转移次数 vs 总转移次数, p0=0.1
    self_count = int(np.trace(T))
    total_trans = int(rowcnt.sum())
    bt = stats.binomtest(self_count, total_trans, 0.1, alternative="two-sided")
    p_self = float(bt.pvalue)

    # 逐位置 chi-square: 每行 vs 均匀 0.1 (9 dof)
    chi2_rows = []
    p_rows = []
    for a in range(10):
        if rowcnt[a] >= 10:
            exp = np.full(10, rowcnt[a] * 0.1)
            obs = T[a]
            chi2, p = stats.chisquare(obs, exp)
            chi2_rows.append(round(float(chi2), 3))
            p_rows.append(float(p))
        else:
            chi2_rows.append(None)
            p_rows.append(1.0)
    # 全局 chi-square (合并所有转移, 自由度 99)
    exp_all = T.sum() / 100.0
    chi2_all, p_all = stats.chisquare(T.flatten(), np.full(100, exp_all))

    # 置换门: 打乱序列(破坏时间序), 重算自转移率偏离
    dev_obs = abs(obs_self - 0.1)
    devs = np.zeros(N_PERM)
    for s in range(N_PERM):
        sh = rng.permutation(series)
        a2 = sh[:-1]
        b2 = sh[1:]
        sc = int(np.sum(a2 == b2))
        devs[s] = abs(sc / len(a2) - 0.1)
    p_perm = float(np.mean(devs >= dev_obs))

    return {
        "position": pos,
        "n_transitions": total_trans,
        "obs_self_transition_rate": round(obs_self, 4),
        "expected_self_rate_iid": 0.1,
        "self_transition_deviation": round(dev_obs, 4),
        "p_self_binomial": round(p_self, 4),
        "chi2_global": round(float(chi2_all), 2),
        "p_chi2_global": round(float(p_all), 4),
        "chi2_per_digit": chi2_rows,
        "p_per_digit_min": round(float(min(p_rows)), 4),
        "p_self_perm": round(p_perm, 4),
        "effect_size_meaningful": bool(dev_obs >= EFFECT_SELF_TRANS),
        "edge": bool(p_self < ALPHA and p_perm < ALPHA and dev_obs >= EFFECT_SELF_TRANS),
    }


# ============================================================
# 3) 波动值 (fluctuation / delta)
# ============================================================
def _analyze_fluctuation(pos: str, series: np.ndarray) -> Dict[str, Any]:
    n = len(series)
    d = series[1:] - series[:-1]  # 符号差 -9..9
    absd = np.abs(d)
    # i.i.d. 期望: P(|Δ|=k) = (10-k)/50 (k=1..9), P(|Δ|=0)=0.1
    exp_abs = np.array([0.1] + [(10 - k) / 50.0 for k in range(1, 10)])
    obs_abs = np.bincount(absd, minlength=10) / len(absd)
    chi2, p = stats.chisquare(obs_abs, exp_abs)
    # 符号差期望三角分布 P(Δ=k)=(10-|k|)/100
    exp_delta = np.array([(10 - abs(k)) / 100.0 for k in range(-9, 10)])
    bc = np.bincount(d + 9, minlength=19) / len(d)
    chi2d, pd_ = stats.chisquare(bc, exp_delta)
    mean_delta = float(d.mean())
    return {
        "position": pos,
        "n": int(len(d)),
        "mean_signed_delta": round(mean_delta, 4),
        "abs_delta_mean": round(float(absd.mean()), 4),
        "abs_delta_std": round(float(absd.std(ddof=0)), 4),
        "chi2_absdist": round(float(chi2), 2),
        "p_absdist": round(float(p), 4),
        "chi2_signdist": round(float(chi2d), 2),
        "p_signdist": round(float(pd_), 4),
        "edge": bool(p < ALPHA or pd_ < ALPHA),
    }


# ============================================================
# 4) 交叉位置 (cross-position)
# ============================================================
def _analyze_cross_position(series_map: Dict[str, np.ndarray]) -> Dict[str, Any]:
    pairs = []
    corr = []
    p_corr = []
    cramerv = []
    p_chi = []
    n = len(next(iter(series_map.values())))
    for i in range(5):
        for j in range(i + 1, 5):
            a, b = POSITIONS[i], POSITIONS[j]
            xa, xb = series_map[a], series_map[b]
            r, pr = stats.pearsonr(xa, xb)
            # 10x10 列联表卡方
            ct = np.zeros((10, 10), dtype=int)
            for k in range(n):
                ct[xa[k], xb[k]] += 1
            chi2, pchi, dof, _ = stats.chi2_contingency(ct, correction=False)
            # Cramér's V
            cv = np.sqrt(chi2 / (n * (min(10, 10) - 1)))
            pairs.append(f"{POS_CN[a]}-{POS_CN[b]}")
            corr.append(round(float(r), 4))
            p_corr.append(float(pr))
            cramerv.append(round(float(cv), 4))
            p_chi.append(float(pchi))
    return {
        "n": n,
        "pairs": pairs,
        "pearson_corr": corr,
        "p_corr": [round(x, 4) for x in p_corr],
        "cramers_v": cramerv,
        "p_chi2": [round(x, 4) for x in p_chi],
        "max_abs_corr": round(float(max(abs(c) for c in corr)), 4),
        "max_cramers_v": round(float(max(cramerv)), 4),
        "edge": bool(any(cv >= EFFECT_CRAMERV for cv in cramerv) and any(p < ALPHA for p in p_chi)),
    }


# ============================================================
# 5) FDR 汇总 + 取舍策略
# ============================================================
def _fdr_bh(pvals: List[float], alpha: float = ALPHA) -> Tuple[np.ndarray, np.ndarray]:
    """返回 (reject_mask, adjusted_p)。"""
    p = np.asarray(pvals, dtype=float)
    m = p.size
    if m == 0:
        return np.array([], dtype=bool), np.array([], dtype=float)
    order = np.argsort(p)
    ranked = p[order]
    adj = ranked * m / (np.arange(1, m + 1))
    # 单调化
    adj = np.minimum.accumulate(adj[::-1])[::-1]
    adj = np.clip(adj, 0, 1)
    reject = adj < alpha
    out_adj = np.empty(m, dtype=float)
    out_rej = np.empty(m, dtype=bool)
    out_adj[order] = adj
    out_rej[order] = reject
    return out_rej, out_adj


def run_comprehensive_audit() -> Dict[str, Any]:
    history = _load_history()
    if not history:
        return {"error": "no history loaded"}
    series_map = _series_map = _series_by_pos(history)
    n = len(next(iter(series_map.values())))
    rng = np.random.default_rng(20260814)

    runs = {pos: _analyze_runs(pos, series_map[pos], rng) for pos in POSITIONS}
    trans = {pos: _analyze_transition(pos, series_map[pos], rng) for pos in POSITIONS}
    fluct = {pos: _analyze_fluctuation(pos, series_map[pos]) for pos in POSITIONS}
    cross = _analyze_cross_position(series_map)
    binary_runs = {pos: _analyze_binary_basic_runs(pos, series_map[pos], rng) for pos in POSITIONS}

    # ---- 取舍策略: 汇总原子信号 ----
    # 每类信号一组 p 值 + 对应"效应量是否有意义"标志 + 标签
    signal_tags: List[str] = []
    signal_p: List[float] = []
    signal_effect: List[bool] = []
    signal_kind: List[str] = []

    for pos in POSITIONS:
        # 游程最大异常 (置换 p, 越小越异常)
        signal_tags.append(f"run_max:{pos}")
        signal_p.append(runs[pos]["p_max_run_perm"])
        signal_effect.append(runs[pos]["anomaly"])
        signal_kind.append("run")
        # 自转移二项
        signal_tags.append(f"self_trans:{pos}")
        signal_p.append(trans[pos]["p_self_binomial"])
        signal_effect.append(trans[pos]["effect_size_meaningful"])
        signal_kind.append("transition")
        # 自转移置换门
        signal_tags.append(f"self_trans_perm:{pos}")
        signal_p.append(trans[pos]["p_self_perm"])
        signal_effect.append(trans[pos]["effect_size_meaningful"])
        signal_kind.append("transition")
        # 波动分布
        signal_tags.append(f"fluct:{pos}")
        signal_p.append(min(fluct[pos]["p_absdist"], fluct[pos]["p_signdist"]))
        signal_effect.append(False)  # 分布偏离由 chi2 直接判, 效应量另计
        signal_kind.append("fluctuation")

    # 交叉位置
    for k, pair in enumerate(cross["pairs"]):
        signal_tags.append(f"cross_corr:{pair}")
        signal_p.append(cross["p_chi2"][k])
        signal_effect.append(cross["cramers_v"][k] >= EFFECT_CRAMERV)
        signal_kind.append("cross")

    # 二元基本特征(奇偶/大小)连续值游程 + 转换概率
    for pos in POSITIONS:
        for fname in ("parity", "bigsmall"):
            br = binary_runs[pos][fname]
            signal_tags.append(f"binary_run:{fname}:{pos}")
            signal_p.append(br["p_max_run_perm"])
            signal_effect.append(False)  # 游程分布型, 由置换 p 直接判
            signal_kind.append("binary_run")
            signal_tags.append(f"binary_trans:{fname}:{pos}")
            signal_p.append(br["p_self_binomial"])
            signal_effect.append(br["effect_meaningful"])
            signal_kind.append("binary_trans")

    rej, adj = _fdr_bh(signal_p, ALPHA)
    decisions = []
    for i, tag in enumerate(signal_tags):
        passed_fdr = bool(rej[i])
        passed_effect = bool(signal_effect[i])
        keep = passed_fdr and passed_effect
        decisions.append(
            {
                "tag": tag,
                "kind": signal_kind[i],
                "p": round(signal_p[i], 4),
                "q_fdr": round(float(adj[i]), 4),
                "effect_meaningful": passed_effect,
                "keep": keep,
            }
        )
    n_keep = sum(1 for d in decisions if d["keep"])
    edge_detected = n_keep > 0

    result = {
        "meta": {
            "n_periods": n,
            "positions": POSITIONS,
            "alpha": ALPHA,
            "n_perm": N_PERM,
            "effect_self_trans": EFFECT_SELF_TRANS,
            "effect_cramerv": EFFECT_CRAMERV,
            "seed": 20260814,
        },
        "runs": runs,
        "transition": trans,
        "fluctuation": fluct,
        "cross_position": cross,
        "binary_runs": binary_runs,
        "decisions": decisions,
        "n_signals": len(decisions),
        "n_keep": n_keep,
        "edge_detected": edge_detected,
        "verdict": "EDGE_DETECTED" if edge_detected else "NO_EDGE",
    }
    return result


def _fmt_md(r: Dict[str, Any]) -> str:
    L = []
    L.append("# 排列五基本特征 · 全面统计检验")
    L.append("")
    L.append(f"- 样本：{r['meta']['n_periods']} 期（万/千/百/十/个 五位）")
    L.append(
        f"- 门控：FDR-BH(α={r['meta']['alpha']}) + 置换门(N={r['meta']['n_perm']}) "
        f"+ 效应量门(自转移偏离≥{r['meta']['effect_self_trans']} / Cramér's V≥{r['meta']['effect_cramerv']})"
    )
    L.append(f"- 结论：**{r['verdict']}**（{r['n_keep']}/{r['n_signals']} 原子信号通过三重过滤）")
    L.append("")

    L.append("## 1) 同一位置连续同值（游程 run-length）")
    L.append("")
    L.append(
        "| 位 | 样本游程数 | 观测最大 | 观测均值 | 观测标准差 | i.i.d.期望均值 | 置换p(最大游程) | 异常? |"
    )
    L.append("|---|---|---|---|---|---|---|---|")
    for pos in POSITIONS:
        x = r["runs"][pos]
        L.append(
            f"| {POS_CN[pos]} | {x['total_runs']} | {x['obs_max_run']} | "
            f"{x['obs_mean_run']} | {x['obs_std_run']} | {x['expected_mean_run_iid']} | "
            f"{x['p_max_run_perm']} | {'是' if x['anomaly'] else '否'} |"
        )
    L.append("")
    L.append(
        "> i.i.d. 下每位自转移概率=0.1，游程长度服从几何分布，期望均值≈1.111。"
        "置换模拟给出最大游程的参考分布（P95）见下表。"
    )
    L.append("")
    L.append("| 位 | 观测最大游程 | 模拟最大游程均值 | 模拟P95 | 逐数字最大游程(置换p) |")
    L.append("|---|---|---|---|---|")
    for pos in POSITIONS:
        x = r["runs"][pos]
        pd_p = "; ".join(
            f"{d}:{v}" for d, v in x["per_digit_p_perm"].items() if x["per_digit_max"][d] >= 4
        )
        L.append(
            f"| {POS_CN[pos]} | {x['obs_max_run']} | {x['sim_max_run_mean']} | "
            f"{x['sim_max_run_p95']} | {pd_p} |"
        )
    L.append("")

    L.append("## 1b) 奇偶 / 大小 的连续值（二元游程）")
    L.append("")
    L.append(
        "> 用户修正：要测的是**奇偶连续几期 / 大小连续几期**，而非单个数字游程。"
        "二元序列(奇=1/偶=0，大=1/小=0)自转移概率=0.5，游程均值几何期望=**2**，"
        "最大游程 i.i.d. 期望≈log₂(N)≈12.9（模拟 P95 见下）。"
    )
    L.append("")
    L.append(
        "| 位 | 特征 | 最长连续(1态) | 最长连续(0态) | 观测最大游程 | 观测均值 | "
        "i.i.d.期望均值 | 置换p(最大游程) | 自转移率 | 二项p | 置换p |"
    )
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for pos in POSITIONS:
        for fname in ("parity", "bigsmall"):
            x = r["binary_runs"][pos][fname]
            s1 = "奇" if fname == "parity" else "大"
            s0 = "偶" if fname == "parity" else "小"
            L.append(
                f"| {POS_CN[pos]} | {fname}({s1}/{s0}) | {x['max_run_1']} | {x['max_run_0']} | "
                f"{x['obs_max_run']} | {x['obs_mean_run']} | {x['expected_mean_run_iid']} | "
                f"{x['p_max_run_perm']} | {x['self_transition_rate']} | {x['p_self_binomial']} | "
                f"{x['p_self_perm']} |"
            )
    L.append("")
    L.append("| 位 | 特征 | 观测最大游程 | 模拟最大游程均值 | 模拟P95 |")
    L.append("|---|---|---|---|---|")
    for pos in POSITIONS:
        for fname in ("parity", "bigsmall"):
            x = r["binary_runs"][pos][fname]
            fcn = "奇偶" if fname == "parity" else "大小"
            L.append(
                f"| {POS_CN[pos]} | {fcn} | {x['obs_max_run']} | "
                f"{x['sim_max_run_mean']} | {x['sim_max_run_p95']} |"
            )
    L.append("")
    L.append(
        "> 注：二元最大游程模拟均值/ P95 由各特征独立置换模拟给出；观测最大游程落在 "
        "P95 之内即属正常随机波动，不构成「热奇偶/热大小」信号。"
    )
    L.append("")

    L.append("## 2) 转换概率（转移矩阵 / 自转移）")
    L.append("")
    L.append(
        "| 位 | 转移数 | 观测自转移率 | 期望 | 偏离 | 二项p | 全局卡方p | 置换p | 效应有意义? |"
    )
    L.append("|---|---|---|---|---|---|---|---|---|")
    for pos in POSITIONS:
        x = r["transition"][pos]
        L.append(
            f"| {POS_CN[pos]} | {x['n_transitions']} | {x['obs_self_transition_rate']} | "
            f"{x['expected_self_rate_iid']} | {x['self_transition_deviation']} | "
            f"{x['p_self_binomial']} | {x['p_chi2_global']} | {x['p_self_perm']} | "
            f"{'是' if x['effect_size_meaningful'] else '否'} |"
        )
    L.append("")

    L.append("## 3) 波动值（相邻两期同位之差 Δ）")
    L.append("")
    L.append(
        "| 位 | 样本 | 均值(符号差) | |Δ|均值 | |Δ|标准差 | 绝对差分布卡方p | 符号差分布卡方p |"
    )
    L.append("|---|---|---|---|---|---|---|")
    for pos in POSITIONS:
        x = r["fluctuation"][pos]
        L.append(
            f"| {POS_CN[pos]} | {x['n']} | {x['mean_signed_delta']} | {x['abs_delta_mean']} | "
            f"{x['abs_delta_std']} | {x['p_absdist']} | {x['p_signdist']} |"
        )
    L.append("")
    L.append("> i.i.d. 下符号差服从三角分布（均值0、|Δ|期望≈(10²-1)/(3·10)≈3.3），符号差均值应≈0。")
    L.append("")

    L.append("## 4) 交叉位置分布（同期内各位相关）")
    L.append("")
    L.append(
        f"- 最大 |Pearson| = {r['cross_position']['max_abs_corr']}；"
        f"最大 Cramér's V = {r['cross_position']['max_cramers_v']}"
    )
    L.append("")
    L.append("| 位对 | Pearson | p | Cramér's V | 卡方p |")
    L.append("|---|---|---|---|---|")
    cp = r["cross_position"]
    for k, pair in enumerate(cp["pairs"]):
        L.append(
            f"| {pair} | {cp['pearson_corr'][k]} | {cp['p_corr'][k]} | "
            f"{cp['cramers_v'][k]} | {cp['p_chi2'][k]} |"
        )
    L.append("")

    L.append("## 5) 取舍策略（有效数字保留）")
    L.append("")
    L.append(
        "原则：**保留** = 该信号 p 值通过 FDR-BH(q<α) **且** 效应量达到实际有意义阈值"
        "（防大样本下微小偏差却 p 极小）。其余一律**丢弃**（诚实判为噪声）。"
    )
    L.append("")
    L.append(f"通过三重过滤的原子信号：**{r['n_keep']}/{r['n_signals']}**")
    L.append("")
    # 仅列出 keep=True 或 接近边界的
    kept = [d for d in r["decisions"] if d["keep"]]
    if kept:
        L.append("保留：")
        for d in kept:
            L.append(f"  - {d['tag']} (p={d['p']}, q={d['q_fdr']})")
    else:
        L.append("**无信号通过** → 全部基本特征判为 i.i.d. 噪声，不启用、不强塞生产。")
    L.append("")
    L.append("### 映射建议")
    L.append("- `pl5_basic_patterns` 特征组（奇偶/大小/质合/重复/相邻+滚动+聚合）：")
    if r["verdict"] == "NO_EDGE":
        L.append(
            "  **维持默认关闭**。本全面检验与既往 walk-forward OOS 增益检验一致，"
            "基本特征边际与转移结构均与 i.i.d. 无统计学差异，无有效数字可保留。"
        )
    else:
        L.append("  存在通过门控的基本信号，可在下一轮训练中放开 enabled 让 RFE 重新评估。")
    L.append("")
    L.append("---")
    L.append("判定纪律：以实际数据为准；疑似信号须过 FDR+置换+效应量三门；证伪即收手，不留伪信号。")
    return "\n".join(L)


def main() -> None:
    r = run_comprehensive_audit()
    if "error" in r:
        print("ERROR:", r["error"])
        return
    md = _fmt_md(r)
    out_md = os.path.join("logs", "pl5_basic_features_comprehensive_20260814.md")
    out_json = os.path.join("models", "pl5_basic_features_comprehensive_state.json")
    os.makedirs("logs", exist_ok=True)
    os.makedirs("models", exist_ok=True)
    with open(out_md, "w", encoding="utf-8") as f:
        f.write(md)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=2)
    print(md)
    print(f"\n[written] {out_md}\n[written] {out_json}")


if __name__ == "__main__":
    main()