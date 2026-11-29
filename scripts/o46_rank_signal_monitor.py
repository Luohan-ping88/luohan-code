#!/usr/bin/env python
"""O-46 排序信号预注册监控（只读，不接生产主链）。

定位（2026-10-07 客户拍板「落实可靠方案」后的合法立项形态；2026-10-19 中性化）
------------------------------------------------------------
本监控是无方向性零假设（i.i.d.）下的排序信号**预注册检验**：零假设成立时预期
不达门；**达门 = 值得认真对待的发现**（触发预注册处置链，不预设其不可能）。
措辞用「未达准入门」，禁「证伪/伪信号」。预注册阈值禁止改后重跑翻案。

预注册（2026-10-07 09:00 冻结，先于任何本轮跑数；此后禁止改阈值重跑翻案）
------------------------------------------------------------
数据源：`data/archive/prediction_archive.json` 中 reconciled 且 fused_probs 完整的
(期号, 位置) 记录。每条记录取实际号在模型排序中的名次 rank∈{1..10}。

假设族（4 项，BH-FDR 校正）：
  T1 平均名次 < 5.5          （单侧，MC 均匀名次零分布，+1 校正）
  T2 Top-5 命中频率 > 0.5     （单侧，精确二项）
  T3 Top-8 命中频率 > 0.8     （单侧，精确二项）
  T4 p_actual − 该记录 fp 均值 > 0（单侧；H0 下实际号与 10 个数字可交换，MC +1 校正）
    注：2026-10-07 早前口径曾误用固定参照 0.10（得 z=+0.82）；正确 H0 参照 =
    该记录 fp 的均值（ΣP≈0.85 ⇒ ≈0.085），本脚本即为修正后的口径。

达门判据（两条独立门，任一触发即 exit 2）：
  G1: min(族内单侧 p) < 0.01 且 BH-q < 0.05
  G2: 累积 Top-5 z（按期累积）≥ 1.96 且 MC 置换复现 p < 0.05（+1 校正）

过门处置预案（预写，按序排查，任何一步命中即止）：
  ① Bonferroni 复核（族内 4 项 + 扫描管线同期假设族一并罚）
  ② 数据完整性断言（fused_probs 覆盖缺口 / 占位符 / 空档期混入）
  ③ 过拟合检查（选择偏差：E[max of M]·se 膨胀扣除后是否仍为正）
  ④ i.i.d. 前提漂移检验（均匀性/独立性复检——过门唯一值得认真对待的解释）

用法
----
    F:/PL5/venv/Scripts/python.exe F:/PL5/scripts/o46_rank_signal_monitor.py
退出码：0 = 未达准入门（正常） / 2 = 达门（触发处置预案） / 1 = 运行故障。
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy import stats

ARCHIVE = Path("F:/PL5/data/archive/prediction_archive.json")
OUT_JSON = Path("F:/PL5/logs/o46_rank_signal.json")
POSITIONS = ("wan", "qian", "bai", "shi", "ge")

MIN_ONE_SIDED_P = 0.01   # G1: 族内最小单侧 p
FDR_Q = 0.05             # G1: BH 门
TRAJ_Z = 1.96            # G2: 累积 z 线
MC_B = 50000             # MC 零分布次数
SEED = 20261007          # 冻结种子（可复现）

ZERO_MEAN_RANK = 5.5


def bh_qvalues(pvals: list[float]) -> list[float]:
    """Benjamini-Hochberg q 值（单调化）。"""
    n = len(pvals)
    order = np.argsort(pvals)
    ranked = np.asarray(pvals)[order]
    qs = ranked * n / (np.arange(n) + 1)
    qs = np.minimum.accumulate(qs[::-1])[::-1]
    out = np.empty(n, dtype=float)
    out[order] = np.clip(qs, 0.0, 1.0)
    return out.tolist()


def load_records() -> list[dict]:
    """提取 (period, pos, rank, p_actual, fp_mean) 记录，按期号排序。"""
    data = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    recs: list[dict] = []
    for period in sorted(data.keys()):
        e = data[period]
        act = e.get("actual")
        if not e.get("reconciled") or not isinstance(act, dict):
            continue
        preds = e.get("predictions") or {}
        for pos in POSITIONS:
            v = preds.get(pos) or {}
            fp = v.get("fused_probs")
            if not fp or len(fp) != 10:
                continue
            a = act.get(pos)
            if a is None:
                continue
            a = int(a)
            if not 0 <= a <= 9:
                continue
            fpv = np.asarray(fp, dtype=float)
            if not np.all(np.isfinite(fpv)):
                continue
            order = np.argsort(-fpv)
            rank = int(np.flatnonzero(order == a)[0]) + 1
            recs.append(
                {
                    "period": period,
                    "pos": pos,
                    "rank": rank,
                    "p_actual": float(fpv[a]),
                    "fp_mean": float(fpv.mean()),
                }
            )
    return recs


def main() -> int:
    try:
        recs = load_records()
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        print(f"[O-46] 运行故障: {e!r}")
        return 1

    if len(recs) < 30:
        print(f"[O-46] 样本不足（n={len(recs)} < 30），未达准入门判据无法评估；维持锁住态。")
        return 0

    rng = np.random.default_rng(SEED)
    ranks = np.array([r["rank"] for r in recs], dtype=float)
    n = len(ranks)
    periods = sorted({r["period"] for r in recs})
    n_periods = len(periods)

    # ---- T1 平均名次（单侧 less；MC 均匀名次零分布，+1 校正） ----
    obs_mean = float(ranks.mean())
    sim_mean = rng.integers(1, 11, size=(MC_B, n)).mean(axis=1)
    p_t1 = (1 + int(np.sum(sim_mean <= obs_mean))) / (1 + MC_B)

    # ---- T2 / T3 精确二项 ----
    k5 = int(np.sum(ranks <= 5))
    k8 = int(np.sum(ranks <= 8))
    p_t2 = float(stats.binom.sf(k5 - 1, n, 0.5))
    p_t3 = float(stats.binom.sf(k8 - 1, n, 0.8))

    # ---- T4 p_actual − fp_mean（单侧 greater；H0 下实际号与数字可交换，MC +1 校正） ----
    diffs = np.array([r["p_actual"] - r["fp_mean"] for r in recs])
    obs_diff = float(diffs.mean())
    # 为 MC 重建每条记录的 10 个 fp 值：H0 下实际号均匀 => 从该记录 10 个 fp 中均匀取
    data = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    fp_matrix: list[list[float]] = []
    for period in sorted(data.keys()):
        e = data[period]
        act = e.get("actual")
        if not e.get("reconciled") or not isinstance(act, dict):
            continue
        preds = e.get("predictions") or {}
        for pos in POSITIONS:
            v = preds.get(pos) or {}
            fp = v.get("fused_probs")
            a = act.get(pos)
            if not fp or len(fp) != 10 or a is None:
                continue
            fpv = np.asarray(fp, dtype=float)
            if not np.all(np.isfinite(fpv)):
                continue
            fp_matrix.append(fpv.tolist())
    fp_arr = np.asarray(fp_matrix, dtype=float)  # (n,10)
    pick = rng.integers(0, 10, size=(MC_B, n))   # 每次模拟：每条记录均匀抽一个数字
    sim_vals = fp_arr.T[pick, np.arange(n)[None, :]]  # (MC_B, n)
    sim_diff = (sim_vals - fp_arr.mean(axis=1)[None, :]).mean(axis=1)
    p_t4 = (1 + int(np.sum(sim_diff >= obs_diff))) / (1 + MC_B)

    pvals = [p_t1, p_t2, p_t3, p_t4]
    qs = bh_qvalues(pvals)

    # ---- G2: 累积 Top-5 z 轨迹（按期累积）+ MC 置换复现 ----
    by_period: dict[str, list[int]] = {}
    for r in recs:
        by_period.setdefault(r["period"], []).append(1 if r["rank"] <= 5 else 0)
    traj: list[tuple[str, float]] = []
    c = 0
    nn = 0
    for period in periods:
        for x in by_period[period]:
            c += x
            nn += 1
        if nn >= 30:
            z = (c / nn - 0.5) / math.sqrt(0.25 / nn)
            traj.append((period, round(z, 3)))
    final_z = traj[-1][1] if traj else 0.0
    peak_z = max((z for _, z in traj), default=0.0)
    # MC：Top-5 命中为 Bernoulli(0.5)（方差 0.25），非 U(0,1)（方差 1/12）——
    # 零分布形状必须与统计量一致（iid-gain-test-trap 陷阱③），并做矩对比自检。
    sim_hits = (rng.random((MC_B, n)) < 0.5).astype(float)
    sim_final = (sim_hits.mean(axis=1) - 0.5) / math.sqrt(0.25 / n)
    sim_sd = float(sim_final.std())
    if abs(sim_sd - 1.0) > 0.05:  # 矩对比自检：z 化后 sd 应≈1
        print(f"[O-46] ⚠ MC 零分布矩对比异常: sd={sim_sd:.4f} (期望≈1)，轨迹门停用本次读数")
        p_traj = float("nan")
    else:
        p_traj = (1 + int(np.sum(sim_final >= final_z))) / (1 + MC_B)

    # ---- 判定 ----
    g1 = (min(pvals) < MIN_ONE_SIDED_P) and (min(qs) < FDR_Q)
    g2 = (final_z >= TRAJ_Z) and (p_traj < 0.05)
    gate = "G1" if g1 else ("G2" if g2 else None)

    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "n_records": n,
        "n_periods": n_periods,
        "first_period": periods[0],
        "last_period": periods[-1],
        "mean_rank": round(obs_mean, 4),
        "zero_mean_rank": ZERO_MEAN_RANK,
        "top5_rate": round(k5 / n, 4),
        "top8_rate": round(k8 / n, 4),
        "p_actual_minus_fp_mean": round(obs_diff, 6),
        "fp_mean_overall": round(float(fp_arr.mean()), 6),
        "tests": {
            "T1_mean_rank_less": {"p_one_sided": round(p_t1, 5), "q_bh": round(qs[0], 5)},
            "T2_top5_binom_greater": {"p_one_sided": round(p_t2, 5), "q_bh": round(qs[1], 5)},
            "T3_top8_binom_greater": {"p_one_sided": round(p_t3, 5), "q_bh": round(qs[2], 5)},
            "T4_p_actual_paired_greater": {"p_one_sided": round(p_t4, 5), "q_bh": round(qs[3], 5)},
        },
        "trajectory": {"final_z": final_z, "peak_z": peak_z, "mc_p": round(p_traj, 5),
                        "curve_head": traj[:3], "curve_tail": traj[-3:]},
        "descriptive": {"p_actual_mean": round(float(diffs.mean() + fp_arr.mean()), 6)},
        "gate": gate,
        "verdict": ("预注册门通过（触发过门处置预案：Bonferroni→数据完整性→过拟合→i.i.d.漂移）"
                    if gate else "未达准入门（锁住 = 正确稳态，继续观察）"),
        "preregistered": "2026-10-07 09:00 冻结；MIN_P<0.01 且 BH-q<0.05 / 累积z≥1.96 且 MC p<0.05",
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[O-46] n={n} records / {n_periods} periods ({periods[0]}~{periods[-1]})")
    print(f"  平均名次 {obs_mean:.3f} (参照 5.5) | Top-5 {k5/n:.4f} | Top-8 {k8/n:.4f} | "
          f"p_actual−fp均值 {obs_diff:+.4f} (总体fp均值 {fp_arr.mean():.4f})")
    for name, p, q in zip(("T1", "T2", "T3", "T4"), pvals, qs):
        print(f"  {name}: 单侧 p={p:.5f}  BH-q={q:.5f}")
    print(f"  轨迹: final z={final_z:+.2f} peak={peak_z:+.2f} MC p={p_traj:.5f}")
    print(f"  判定: {result['verdict']}")
    print(f"  已写 {OUT_JSON}")
    return 2 if gate else 0


if __name__ == "__main__":
    sys.exit(main())
