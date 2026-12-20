"""拟合条件与切换时机的只读实测（2026-12-20）。

回答两个问题，全部用真实开奖（7794 期）：

1. **什么时候"值得拟合"**：滚动 300 期窗口里，逐位数字频率相对均匀的卡方检验
   （5 位做 BH 校正）在历史上有多少比例显著？这些"看起来有结构"的窗口，用窗口内
   频率去拟合，能不能在**之后 60 期**（样本外）兑现成 ΔNLL < 0？
2. **什么时候该切换/退场**：显著窗口的持续性有多高（30 期后仍显著的比例 vs 基准
   发生率）？如果持续性接近基准，就说明"拟合到期"必须由样本外证据触发，而不是
   窗口内显著性。

只读：不写 data/、models/、logs/。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.data.collector import PL5DataCollector  # noqa: E402
from src.core.evaluation import proper_scoring_gate as psg  # noqa: E402
from src.core.stats import bh_qvalues  # noqa: E402

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
WINDOW = 300      # 拟合窗口（期）
STEP = 30         # 滚动步长
HORIZON = 60      # 样本外检验窗口（期）
ALPHA = 0.05


def _chi2_p(counts: np.ndarray) -> float:
    """多项分布 vs 均匀的单侧卡方 p 值。"""
    from scipy import stats

    n = counts.sum()
    if n <= 0:
        return 1.0
    expected = np.full(10, n / 10.0)
    stat = float(((counts - expected) ** 2 / expected).sum())
    return float(stats.chi2.sf(stat, 9))


def _fit_probs(counts: np.ndarray) -> np.ndarray:
    """窗口内频率 + Dirichlet(0.5) 平滑 → 拟合分布（供 top8 与 NLL 使用）。"""
    return (counts + 0.5) / (counts.sum() + 5.0)


def main() -> int:
    df = PL5DataCollector().load_processed_data()
    if df is None or len(df) < WINDOW + HORIZON + STEP:
        print("[审计] 数据不足，退出")
        return 1
    df = df.sort_values("period").reset_index(drop=True)
    n = len(df)
    digits = {p: df[p].to_numpy(dtype=int) for p in POSITIONS}
    print("=" * 78)
    print(f"数据：{n} 期；拟合窗口 W={WINDOW} 期、步长 {STEP}、样本外 H={HORIZON} 期")
    print("=" * 78)

    flagged = []          # (start_idx, in_sample_delta, oos_delta, oos_top8)
    base_rate = []
    all_starts = list(range(0, n - WINDOW - HORIZON, STEP))
    for start in all_starts:
        pvals, counts_by_pos = [], {}
        for pos in POSITIONS:
            seg = digits[pos][start : start + WINDOW]
            counts = np.bincount(seg, minlength=10).astype(float)
            counts_by_pos[pos] = counts
            pvals.append(_chi2_p(counts))
        q = np.asarray(bh_qvalues(pvals), dtype=float)
        is_flagged = bool((q <= ALPHA).any())
        base_rate.append(is_flagged)
        if not is_flagged:
            continue

        # 样本内：用窗口自身频率拟合，评估同一窗口（必然"很好"，这是过拟合幻觉）
        in_deltas, oos_deltas, oos_hits = [], [], []
        for pos in POSITIONS:
            probs = _fit_probs(counts_by_pos[pos])
            for t in range(start, start + WINDOW):
                d = psg.delta_nll(probs, digits[pos][t])
                if d is not None:
                    in_deltas.append(d)
            for t in range(start + WINDOW, start + WINDOW + HORIZON):
                d = psg.delta_nll(probs, digits[pos][t])
                if d is not None:
                    oos_deltas.append(d)
                    top8 = set(np.argsort(-probs)[:8].tolist())
                    oos_hits.append(1.0 if digits[pos][t] in top8 else 0.0)
        if in_deltas and oos_deltas:
            flagged.append(
                (
                    start,
                    float(np.mean(in_deltas)),
                    float(np.mean(oos_deltas)),
                    float(np.mean(oos_hits)),
                )
            )

    n_win = len(all_starts)
    print(f"一、历史上「窗口内显著」的比例：{len(flagged)}/{n_win} = "
          f"{len(flagged) / max(n_win, 1):.1%}（多重校正 BH q≤{ALPHA}）")
    if not flagged:
        print("  没有任何窗口通过，说明该数据上不存在可兑现的频率结构。")
        return 0

    in_mean = float(np.mean([x[1] for x in flagged]))
    oos_mean = float(np.mean([x[2] for x in flagged]))
    oos_top8 = float(np.mean([x[3] for x in flagged]))
    win_rate = float(np.mean([x[2] < 0 for x in flagged]))
    oos_dec = psg.decision_from_deltas(
        [x[2] for x in flagged for _ in range(1)], min_samples=30
    )
    # 每个窗口的样本外 ΔNLL 视为一次观测（窗口间不独立，仅作量级参考）
    print("二、这些窗口的样本内 vs 样本外（按窗口平均）")
    print(f"  样本内 ΔNLL = {in_mean:+.4f}（必然为负：用同一批数据拟合）")
    print(f"  样本外 ΔNLL = {oos_mean:+.4f}；样本外 top8 覆盖 = {oos_top8:.4f}（基线 0.80）")
    print(f"  样本外跑赢均匀的窗口占比 = {win_rate:.1%}（50% 即抛硬币）")
    print(f"  窗口级裁决（n={len(flagged)}，仅供参考）：{oos_dec['verdict']}，"
          f"ΔNLL={oos_dec['delta_nll']:+.4f}, t={oos_dec['t']:+.2f}")

    # 持续性：显著窗口在 30 期后仍然显著的比例 vs 全样本基准发生率
    starts = set(all_starts)
    persist = 0
    for start, *_ in flagged:
        nxt = start + STEP
        if nxt in starts:
            persist += 1 if base_rate[all_starts.index(nxt)] else 0
    print()
    print("三、拟合的持续性（决定「什么时候切换」）")
    print(f"  {STEP} 期后仍显著的比例 = {persist / max(len(flagged), 1):.1%}；"
          f"全样本基准发生率 = {np.mean(base_rate):.1%}")
    print("  → 若两者接近，说明窗口内显著≠可持续结构，切换必须由**样本外 ΔNLL** 触发，")
    print("     而不是由「窗口内看起来有规律」触发。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
