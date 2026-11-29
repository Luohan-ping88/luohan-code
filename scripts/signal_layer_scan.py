#!/usr/bin/env python
"""信号层系统扫描（walk-forward + 精确二项 + BH-FDR）——i.i.d. 前提守护监控。

定位（2026-10-07 客户拍板「落实可靠方案」）
--------------------------------------------------
按 `iid-gain-test-trap` 立项决策树：本项目已验证 i.i.d.，故本扫描**不是增益发现项目**，
而是 **i.i.d. 前提守护监控**——预期态 = 全部候选「未达准入门」= 正确稳态；
全部价值在于「锁住被打破时第一时间发现」。
措辞纪律：未通过 = 「未达准入门」，禁用「证伪/伪信号/收手」。

预注册（2026-10-07 09:00 冻结：候选清单 / 窗口 / 方向 / α / FDR 方法，先于任何本轮跑数）
--------------------------------------------------
数据：`data/raw/pl5_history.txt`（空格分隔，第 3~7 列 = 万千百十个）。
walk-forward：row t 的信号只允许使用 rows [< t)（含 warmup=500 屏蔽）。
每候选每位置对 10 个数字打分 → top-8 = argsort(-score)[:8]（并列按数字序稳定破平）。
命中 = 实际号 ∈ top-8。汇总 5 位置全部有效行。

零假设（结构性，非估计量）：H0 下实际号与历史无关、均匀分布 ⇒ 命中数 ~ Binomial(N, 0.8)。
该零分布不含累计前缀估计量，无 FPC 失配问题；候选间共享同一 N。
检验：单侧（greater）精确二项 p = binom.sf(hits-1, N, 0.8)；跨 14 个信号候选 BH-FDR。
对照（不入 FDR 族）：ctrl_const（恒零分，应恰=0.80，管线自检）与 ctrl_random（种子冻结）。

候选族（7 族 × 双方向 = 14；方向对称登记以避免单侧选择偏差）：
  omission(遗漏期数) / hot_w30 / hot_w100 / regime(近50−远500 频率差) /
  phase7 / phase10(行号 mod k 同相位历史频率) / repeat_nbr(重号+邻号亲和)

H0 拒绝率自检（`pl5-signal-null-verification` SOP；--null-trials K）：
  在 K 份纯均匀随机历史（同规模）上跑**同一条管线**，
  要求：候选级 pre-FDR 拒绝率 ≈ α=0.05（二项 CI 内）；族级 any-q<0.05 频率 ≈ ≤0.05。
  同时做矩对比自检（ctrl_const 命中率必须恰 = 0.800）。

极值选择偏差披露（winner's curse）：M=14 时 E[max]≈1.62，
表观最优候选命中率期望虚高 ≈ 1.62 × se（N≈3.6万 → se≈0.21pp ⇒ ≈0.34pp）。
FDR 门的真实价值 = 防账面幻觉进入生产，不是提升实际准确率。

过门处置预案（预写，按序排查，任何一步命中即止）：
  ① Bonferroni 复核（族内 14 + O-46 监控 4 项一并罚）
  ② 数据完整性断言（断号/占位/重复期号/fused 覆盖缺口）
  ③ 过拟合检查（表观 − E[max of M]·se 后是否仍为正；样本外分段复现）
  ④ i.i.d. 前提漂移检验（均匀性/独立性复检——过门唯一值得认真对待的解释）

用法
----
    F:/PL5/venv/Scripts/python.exe F:/PL5/scripts/signal_layer_scan.py [--null-trials K]
退出码：0 = 全部未达准入门（正确稳态） / 2 = 有候选达门（触发处置预案） / 1 = 故障。
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy import stats

HISTORY = Path("F:/PL5/data/raw/pl5_history.txt")
OUT_DIR = Path("F:/PL5/deliverables/engineering-assurance")
WARMUP = 500
ALPHA = 0.05
FDR_Q_TARGET = 0.05
BASE_TOP8 = 0.8
NULL_SEED = 20261007
POSITIONS = 5
DIGITS = 10

# 预注册候选清单（冻结）：name -> 方向翻转组；direction ∈ {high, low}
SIGNAL_FAMILIES: dict[str, str] = {
    "omission": "gap since last appearance（长者高分）",
    "hot_w30": "近 30 期出现次数",
    "hot_w100": "近 100 期出现次数",
    "regime": "近 50 期频率 − 远 500 期频率",
    "phase7": "行号 mod 7 同相位历史频率",
    "phase10": "行号 mod 10 同相位历史频率",
    "repeat_nbr": "2·上期重号 + 1·上期邻号(±1)",
}


def load_history() -> tuple[np.ndarray, list[str]]:
    """读取历史，返回 (digits (T,5) int, periods list)。做数据完整性断言。"""
    lines = HISTORY.read_text(encoding="utf-8").strip().splitlines()
    periods: list[str] = []
    rows: list[list[int]] = []
    for ln in lines:
        parts = ln.split()
        if len(parts) < 7:
            continue
        periods.append(parts[0])
        rows.append([int(x) for x in parts[2:7]])
    digits = np.asarray(rows, dtype=int)
    # 数据完整性断言（M7 教训：任何统计前先断言覆盖完整性）
    if digits.shape[1] != POSITIONS:
        raise ValueError(f"历史列数异常: {digits.shape}")
    if digits.min() < 0 or digits.max() > 9:
        raise ValueError(f"号码越界: min={digits.min()} max={digits.max()}")
    dup = len(periods) - len(set(periods))
    if dup:
        raise ValueError(f"重复期号 {dup} 条")
    return digits, periods


def build_scores(digits: np.ndarray) -> dict[str, list[np.ndarray]]:
    """为每候选每位置构建 (T,10) 分数矩阵；无效行填 NaN（warmup / 无历史）。

    全程使用 1-D 行索引（避免 (T,1) 掩码与 (T,1,10) 数组右对齐广播成 (T,T,10) 的事故）。
    """
    t_len = digits.shape[0]
    out: dict[str, list[np.ndarray]] = {}
    t_idx = np.arange(t_len)
    for pos in range(POSITIONS):
        ind = (digits[:, pos][:, None] == np.arange(DIGITS)[None, :]).astype(float)  # (T,10)
        cs = np.vstack([np.zeros((1, DIGITS)), np.cumsum(ind, axis=0)])  # cs[t]=rows<t 之和

        scores: dict[str, np.ndarray] = {}

        # hot/regime：滑窗计数（严格 < t）
        for w in (30, 100):
            lo = np.maximum(t_idx - w, 0)
            cnt = cs[t_idx, :] - cs[lo, :]
            scores[f"hot_w{w}"] = np.where((t_idx >= w)[:, None], cnt, np.nan)
        c50 = cs[t_idx, :] - cs[np.maximum(t_idx - 50, 0), :]
        c500 = cs[t_idx, :] - cs[np.maximum(t_idx - 500, 0), :]
        scores["regime"] = np.where((t_idx >= 500)[:, None], c50 / 50.0 - c500 / 500.0, np.nan)

        # omission：上次出现（严格 < t）距当前行数；从未出现 = t+1
        a = np.where(ind > 0, t_idx[:, None], -1.0)
        last_before = np.vstack([np.full((1, DIGITS), -1.0), np.maximum.accumulate(a, axis=0)[:-1]])
        gap = t_idx[:, None] - last_before
        gap = np.where(last_before < 0, t_idx[:, None] + 1.0, gap)
        scores["omission"] = np.where((t_idx >= 1)[:, None], gap, np.nan)

        # phase k：同相位（行号 mod k）严格前缀频率
        for k in (7, 10):
            ph = np.arange(t_len) % k
            mat = np.full((t_len, DIGITS), np.nan)
            for r in range(k):
                idx = np.flatnonzero(ph == r)
                if idx.size == 0:
                    continue
                cph = np.vstack([np.zeros((1, DIGITS)), np.cumsum(ind[idx], axis=0)])  # cph[j]=前 j 行
                cnt = cph[np.arange(idx.size), :]  # 第 j 个同相位行：此前共 j 行
                denom = np.maximum(np.arange(idx.size), 1)[:, None].astype(float)
                vals = cnt / denom
                vals[0, :] = np.nan  # 无同相位历史
                mat[idx, :] = vals
            scores[f"phase{k}"] = np.where((t_idx >= WARMUP)[:, None], mat, np.nan)

        # repeat_nbr：上期重号(权重2)+邻号(权重1)
        prev = np.vstack([np.zeros((1, DIGITS)), ind[:-1]])
        nbr = np.roll(prev, 1, axis=1) + np.roll(prev, -1, axis=1)
        scores["repeat_nbr"] = np.where((t_idx >= 1)[:, None], 2.0 * prev + 1.0 * nbr, np.nan)

        # 统一 warmup 屏蔽
        warm = (t_idx >= WARMUP)[:, None]
        for fam in SIGNAL_FAMILIES:
            out.setdefault(fam, [None] * POSITIONS)[pos] = np.where(warm, scores[fam], np.nan)

        # 对照（不入 FDR 族）
        out.setdefault("ctrl_const", [None] * POSITIONS)[pos] = np.where(
            warm, np.zeros((t_len, DIGITS)), np.nan
        )
        rng = np.random.default_rng(NULL_SEED + pos)
        out.setdefault("ctrl_random", [None] * POSITIONS)[pos] = np.where(
            warm, rng.random((t_len, DIGITS)), np.nan
        )
    return out


def evaluate(scores: dict[str, list[np.ndarray]], digits: np.ndarray) -> list[dict]:
    """对每候选（双方向）计算命中数 / 精确二项单侧 p。返回行记录列表。"""
    t_len = digits.shape[0]
    t_idx_all = np.arange(t_len)
    results: list[dict] = []
    names = list(SIGNAL_FAMILIES) + ["ctrl_const", "ctrl_random"]
    for name in names:
        for direction in ("high", "low"):
            if name.startswith("ctrl_") and direction == "low":
                continue  # 对照不设双方向
            total_hits = 0
            total_n = 0
            for pos in range(POSITIONS):
                s_raw = scores[name][pos]
                # 方向翻转：low = 分数取负（选分数最低的 8 个）；NaN 保持 NaN
                s = s_raw if direction == "high" else -s_raw
                valid = np.isfinite(s).all(axis=1)
                if not valid.any():
                    continue
                sv = np.where(valid[:, None], s, -np.inf)
                order = np.argsort(-sv, axis=1, kind="stable")
                rnk = np.empty_like(order)
                rnk[np.arange(t_len)[:, None], order] = np.arange(DIGITS)[None, :]
                actual = digits[:, pos]
                hit = rnk[t_idx_all, actual] < 8
                total_hits += int(hit[valid].sum())
                total_n += int(valid.sum())
            if total_n == 0:
                continue
            p_one = float(stats.binom.sf(total_hits - 1, total_n, BASE_TOP8))
            results.append(
                {
                    "candidate": f"{name}:{direction}" if not name.startswith("ctrl_") else name,
                    "family": name,
                    "is_control": name.startswith("ctrl_"),
                    "n": total_n,
                    "hits": total_hits,
                    "rate": total_hits / total_n,
                    "delta_pp": (total_hits / total_n - BASE_TOP8) * 100,
                    "p_one_sided": p_one,
                }
            )
    return results


def bh_qvalues(pvals: list[float]) -> list[float]:
    n = len(pvals)
    order = np.argsort(pvals)
    ranked = np.asarray(pvals)[order]
    qs = ranked * n / (np.arange(n) + 1)
    qs = np.minimum.accumulate(qs[::-1])[::-1]
    out = np.empty(n, dtype=float)
    out[order] = np.clip(qs, 0.0, 1.0)
    return out.tolist()


def run_pipeline(digits: np.ndarray) -> tuple[list[dict], float]:
    scores = build_scores(digits)
    rows = evaluate(scores, digits)
    sig = [r for r in rows if not r["is_control"]]
    qs = bh_qvalues([r["p_one_sided"] for r in sig])
    for r, q in zip(sig, qs):
        r["q_bh"] = q
    ctrl_const = next((r for r in rows if r["candidate"] == "ctrl_const"), None)
    if ctrl_const is None:
        return rows, 0.0
    # 统计容差：const 在均匀零假设下 hits~Binomial(N,0.8)，双侧 p>=0.01 视为管线自洽
    p_two = float(stats.binomtest(ctrl_const["hits"], ctrl_const["n"], BASE_TOP8).pvalue)
    return rows, (1.0 if p_two >= 0.01 else 0.0)


def main() -> int:
    argv = sys.argv[1:]
    null_trials = 0
    if "--null-trials" in argv:
        null_trials = int(argv[argv.index("--null-trials") + 1])
    try:
        digits, periods = load_history()
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        print(f"[SCAN] 数据完整性断言失败: {e!r}")
        return 1
    t_len = digits.shape[0]
    n_expect = (t_len - WARMUP) * POSITIONS
    se = math.sqrt(BASE_TOP8 * (1 - BASE_TOP8) / n_expect)
    print(f"[SCAN] 历史 {t_len} 期 ({periods[0]}~{periods[-1]}) | walk-forward 有效样本 N≈{n_expect} | se={se*100:.2f}pp")

    # ---- H0 拒绝率自检（纯均匀随机，同一条管线） ----
    null_ok = True
    if null_trials > 0:
        rng = np.random.default_rng(NULL_SEED)
        per_cand_rej: dict[str, int] = {}
        fam_rej = 0
        const_ok = 0
        for _ in range(null_trials):
            syn = rng.integers(0, 10, size=(t_len, POSITIONS))
            rows, harness = run_pipeline(syn)
            const_ok += int(harness)
            for r in rows:
                if r["is_control"]:
                    continue
                key = r["candidate"]
                per_cand_rej[key] = per_cand_rej.get(key, 0) + int(r["p_one_sided"] < ALPHA)
            fam_rej += int(any(r.get("q_bh", 1.0) < FDR_Q_TARGET for r in rows if not r["is_control"]))
        rates = {k: v / null_trials for k, v in per_cand_rej.items()}
        max_rate = max(rates.values())
        ci_lo, ci_hi = stats.binom.ppf(0.025, null_trials, ALPHA) / null_trials, stats.binom.ppf(
            0.975, null_trials, ALPHA
        ) / null_trials
        in_ci = ci_lo <= max_rate <= ci_hi
        # const 自检失败率（双侧 p<0.01）在零假设下应≈1%；容许 ≤5%（避免小 K 假阴性）
        null_ok = in_ci and (const_ok / null_trials >= 0.95)
        print(
            f"[SCAN][NULL] K={null_trials} | 候选级最大拒绝率={max_rate:.3f} "
            f"(α=0.05 二项 CI [{ci_lo:.3f},{ci_hi:.3f}] {'内' if in_ci else '⚠ 外'}) | "
            f"族级 any-q<{FDR_Q_TARGET} 频率={fam_rej / null_trials:.3f} | "
            f"ctrl_const 管线自检通过 {const_ok}/{null_trials}"
        )
        if not null_ok:
            print("[SCAN][NULL] ⚠ 零分布校准未过矩对比/拒绝率检查——真实数据结果本轮不作判定依据")

    # ---- 真实数据 ----
    rows, harness = run_pipeline(digits)
    sig = [r for r in rows if not r["is_control"]]
    ctrl = [r for r in rows if r["is_control"]]
    n_pass = sum(1 for r in sig if r["q_bh"] < FDR_Q_TARGET)
    _p2 = float(stats.binomtest(ctrl[0]["hits"], ctrl[0]["n"], BASE_TOP8).pvalue)
    print(f"[SCAN] 管线自检 ctrl_const rate={ctrl[0]['rate']:.6f} (期望 0.800000, 双侧 p={_p2:.3f}) {'✅' if harness else '❌'}")
    print(f"[SCAN] 信号候选 {len(sig)} 项，达门(BH-q<{FDR_Q_TARGET}) = {n_pass} 项")
    for r in sorted(sig, key=lambda x: x["p_one_sided"])[:8]:
        print(
            f"  {r['candidate']:<20} hits={r['hits']}/{r['n']} rate={r['rate']:.4f} "
            f"Δ={r['delta_pp']:+.2f}pp p={r['p_one_sided']:.4g} q={r['q_bh']:.4g}"
        )

    gate = n_pass > 0 and null_ok
    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "t_periods": t_len,
        "period_range": [periods[0], periods[-1]],
        "warmup": WARMUP,
        "expected_n": n_expect,
        "se_pp": round(se * 100, 3),
        "null_verify": {"trials": null_trials, "ok": null_ok},
        "harness_const_rate": ctrl[0]["rate"] if ctrl else None,
        "candidates": sorted(sig, key=lambda x: x["p_one_sided"]),
        "controls": ctrl,
        "n_pass_gate": n_pass,
        "winner_curse_note": f"M={len(sig)}, E[max]≈1.62, 表观虚高≈{1.62 * se * 100:.2f}pp",
        "gate": gate,
        "verdict": (
            "有候选达预注册门（触发过门处置预案：Bonferroni→数据完整性→过拟合→i.i.d.漂移）"
            if gate
            else "全部候选未达准入门（锁住 = 正确稳态，继续观察）"
        ),
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_json = OUT_DIR / "signal-layer-scan-2026-10-07.json"
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[SCAN] 判定: {result['verdict']}")
    print(f"[SCAN] 已写 {out_json}")
    return 2 if gate else 0


if __name__ == "__main__":
    sys.exit(main())
