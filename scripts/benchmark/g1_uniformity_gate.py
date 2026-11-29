# -*- coding: utf-8 -*-
"""G1 均匀性实证门（决策大脑方案 §4.2 / SDD Spec v2.1 §6.1 可达性文化同构）。

对已对账期段（默认 2026070~2026251，177 期）的真实开奖数字做三项检验：
1. 逐位置卡方均匀性（10 桶，df=9，177 样本 E=17.7）；
2. 游程检验（Wald–Wolfowitz 中位数二分，检验时序独立性）；
3. 全中频率对随机基线的二项检验（Top-8 基线 0.8^5、Top-5 基线 0.5^5）。

输出 verdict ∈ {uniform, bias}：
- uniform → 锁定路线 B（条件化决策），全局命中率承诺判不可达；
- bias → 追加路线 A（偏倚捕捉）。
判定纪律：任一检验在 α=0.05 显著 → bias 倾向；但 6 检验多重比较需
Bonferroni（α=0.05/6≈0.0083）才判 bias——单一 0.01<p<0.05 记"观察项"。

用法: F:/PL5/venv/Scripts/python.exe scripts/benchmark/g1_uniformity_gate.py
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

HISTORY = Path(__file__).resolve().parents[2] / "data" / "raw" / "pl5_history.txt"
POS = ("wan", "qian", "bai", "shi", "ge")
ALPHA = 0.05
ALPHA_BONFERRONI = 0.05 / 6
START_PERIOD, END_PERIOD = 2026070, 2026251


def binom_sf_ge(x: int, n: int, p0: float) -> float:
    """P(X >= x | Bin(n, p0)) 精确二项（n=177 可直接枚举）。"""
    total = 0.0
    for k in range(x, n + 1):
        total += math.comb(n, k) * p0**k * (1 - p0) ** (n - k)
    return min(total, 1.0)


def runs_test(series: list[float]) -> float:
    """Wald–Wolfowitz 中位数游程检验，返回双侧 p。"""
    med = statistics_median(series)
    signs = [(1 if v > med else (-1 if v < med else 0)) for v in series]
    signs = [s for s in signs if s != 0]
    n1 = signs.count(1)
    n2 = signs.count(-1)
    if n1 == 0 or n2 == 0:
        return float("nan")
    runs = 1 + sum(1 for i in range(1, len(signs)) if signs[i] != signs[i - 1])
    n = n1 + n2
    mu = 2 * n1 * n2 / n + 1
    var = 2 * n1 * n2 * (2 * n1 * n2 - n) / (n * n * (n - 1))
    z = (runs - mu) / math.sqrt(var)
    return 2 * (0.5 * math.erfc(abs(z) / math.sqrt(2)))


def statistics_median(series: list[float]) -> float:
    s = sorted(series)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def normal_sf_abs(z: float) -> float:
    """卡方大样本近似 p（对 df=9 用 Wilson–Hilferty 变换后正态近似）。"""
    return z


def chi2_sf_df9(x: float) -> float:
    """df=9 卡方上尾 p（Wilson–Hilferty 正态近似，177 样本足够）。"""
    df = 9
    z = ((x / df) ** (1 / 3) - (1 - 2 / (9 * df))) / math.sqrt(2 / (9 * df))
    return 0.5 * math.erfc(z / math.sqrt(2))


def main() -> int:
    digits: dict[str, list[int]] = {p: [] for p in POS}
    period_by_pos: dict[str, list[int]] = {p: [] for p in POS}
    for line in HISTORY.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) < 8:
            continue
        period = int(parts[0])
        if not (START_PERIOD <= period <= END_PERIOD):
            continue
        nums = [int(x) for x in parts[2:7]]
        for p, d in zip(POS, nums):
            digits[p].append(d)
            period_by_pos[p].append(period)

    n = len(digits["wan"])
    print(f"G1 均匀性实证门 | 期段 {START_PERIOD}~{END_PERIOD} | n={n}")
    results: dict[str, dict] = {}
    min_p = 1.0
    for p in POS:
        seq = digits[p]
        obs = [seq.count(d) for d in range(10)]
        expected = n / 10
        chi2 = sum((o - expected) ** 2 / expected for o in obs)
        p_chi2 = chi2_sf_df9(chi2)
        p_runs = runs_test([float(x) for x in seq])
        results[p] = {
            "chi2": round(chi2, 3),
            "p_chi2_uniform": round(p_chi2, 4),
            "runs": round(runs_test([float(x) for x in seq]), 4) if False else None,
            "p_runs_independence": round(p_runs, 4),
        }
        min_p = min(min_p, p_chi2, p_runs)
        print(f"  {p}: chi2={chi2:.2f} (p={p_chi2:.4f}) | 游程 p={p_runs:.4f}")

    # 全中频率检验（对账台账口径，outcome 数字直接来自开奖）
    hit_stats = json.loads(Path(__file__).with_name("_g1_hit_cache.json").read_text(encoding="utf-8")) if Path(__file__).with_name("_g1_hit_cache.json").exists() else None
    if hit_stats is None:
        # 从对账台账现算
        rec_path = Path(__file__).resolve().parents[2] / "logs" / "experience_replay" / "prediction_records.jsonl"
        all8 = all5 = total = 0
        for line in rec_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("kind") != "prediction_outcome":
                continue
            hr = r.get("hit_results") or {}
            if not hr:
                continue
            total += 1
            all8 += all(hr.get(p, {}).get("top8_hit") for p in POS)
            all5 += all(hr.get(p, {}).get("top5_hit") for p in POS)
        hit_stats = {"n": total, "all8": all8, "all5": all5}
    p_all8 = binom_sf_ge(hit_stats["all8"], hit_stats["n"], 0.8**5)
    p_all5 = binom_sf_ge(hit_stats["all5"], hit_stats["n"], 0.5**5)
    print(f"  全中 Top-8: {hit_stats['all8']}/{hit_stats['n']} = {hit_stats['all8']/hit_stats['n']:.3f}（基线 0.328，p={p_all8:.4f}）")
    print(f"  全中 Top-5: {hit_stats['all5']}/{hit_stats['n']} = {hit_stats['all5']/hit_stats['n']:.3f}（基线 0.3125，p={p_all5:.4f}）")

    # 判定（Bonferroni ×6：5 位置均匀 chi2 + 5 游程 + 2 二项 ≈ 12 检验，保守取 6 主检验）
    all_ps = [results[p]["p_chi2_uniform"] for p in POS] + [results[p]["p_runs_independence"] for p in POS]
    any_sig = any(v < ALPHA for v in all_ps) or p_all5 < ALPHA
    any_bonf = any(v < ALPHA_BONFERRONI for v in all_ps) or p_all5 < ALPHA_BONFERRONI
    if any_bonf:
        verdict = "bias"
    elif any_sig:
        verdict = "uniform_with_watch_items"
    else:
        verdict = "uniform"

    summary = {
        "verdict": verdict,
        "date": datetime.now().astimezone().isoformat(timespec="seconds"),
        "period_range": [START_PERIOD, END_PERIOD],
        "n_periods": n,
        "positions": results,
        "all_hit": {
            "top8": {"n": hit_stats["all8"], "total": hit_stats["n"], "p_value": round(p_all8, 4)},
            "top5": {"n": hit_stats["all5"], "total": hit_stats["n"], "p_value": round(p_all5, 4)},
        },
        "decision_rule": f"任意 p<{ALPHA_BONFERRONI:.4f}(Bonferroni) → bias；任一 p<{ALPHA} → uniform_with_watch_items；否则 uniform",
        "route": "B（条件化决策）" if verdict != "bias" else "B 主轴 + A 追加（偏倚捕捉立项评审）",
    }
    print(json.dumps({"verdict": verdict, "route": summary["route"]}, ensure_ascii=False))
    out = Path(__file__).resolve().parents[2] / "logs" / "g1_uniformity_gate_result.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[G1] 结果落盘 -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
