"""死循环破除的只读审计（2026-12-20）。

只证明两件事，全部基于生产归档真实开奖：

1. **以 top8 命中率为目标没有梯度**：构造 6 个「零技能候选」（都只是确定性地排除
   一对数字、其余近均匀），它们在同一批真实开奖上的 8 码覆盖率会自然出现几个百分点
   的差距 —— 旧选择器会把这个差距当成「最佳策略」，但它与能力无关。
2. **恰当评分（ΔNLL vs 均匀）能在同一批样本上给出可检验的裁决**：零技能候选的
   ΔNLL ≈ 0（HOLD），生产融合分布 ΔNLL > 0（显著劣于均匀，同样 HOLD 但方向相反）。
   只有 ΔNLL 显著 < 0 才会 ACCEPT，从而允许切换策略/放开排序。

另外给出当前样本量下的最小可检出效应（MDE），说明「训练要打破死循环」需要的是
**积累恰当评分证据**，而不是继续在命中率噪声上挑赢家。

只读：不写 data/、models/、logs/。
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation import proper_scoring_gate as psg  # noqa: E402
from src.core.models import no_signal_gate as nsg  # noqa: E402

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"


def _reconciled_periods(limit: int = 200) -> list[tuple[str, dict, dict]]:
    """取最近 limit 个已对账期的 (期号, 逐位预测, 实际开奖)。"""
    try:
        arch = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    except Exception as exc:  # 只读脚本：归档不可读直接退出
        print(f"[审计] 归档不可读: {exc}")
        return []
    out = []
    for key in sorted(arch):
        rec = arch.get(key) or {}
        if not rec.get("reconciled"):
            continue
        if not (rec.get("reconciliation") or {}).get("valid", False):
            continue
        actual, preds = rec.get("actual") or {}, rec.get("predictions") or {}
        if actual and preds:
            out.append((str(key), preds, actual))
    return out[-limit:]


def _coverage(periods, pick_fn) -> tuple[float, int]:
    hit = total = 0
    for _period, _preds, actual in periods:
        for pos in POSITIONS:
            if actual.get(pos) is None:
                continue
            total += 1
            if int(actual[pos]) in pick_fn(pos):
                hit += 1
    return (hit / total if total else 0.0), total


def _two_prop_p(k1: int, n1: int, k2: int, n2: int) -> float:
    """两比例差的近似 z 检验（双侧），用于说明'差距是否只是噪声'。"""
    if n1 <= 0 or n2 <= 0:
        return 1.0
    p1, p2 = k1 / n1, k2 / n2
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(max(p * (1 - p) * (1 / n1 + 1 / n2), 1e-18))
    z = abs(p1 - p2) / se
    return float(2.0 * (1.0 - 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))))


def main() -> int:
    periods = _reconciled_periods()
    if not periods:
        print("[审计] 无已对账期，退出")
        return 1
    n_pos_samples = sum(len([p for p in POSITIONS if actual.get(p) is not None])
                        for _per, _pred, actual in periods)
    print("=" * 78)
    print(f"一、样本：已对账 {len(periods)} 期 / {n_pos_samples} 个位置-期")
    print("=" * 78)

    # ── 1) 生产融合分布的恰当评分裁决 ────────────────────────────────
    deltas: list[float] = []
    for _per, preds, actual in periods:
        for pos in POSITIONS:
            if actual.get(pos) is None:
                continue
            raw = (preds.get(pos) or {}).get("fused_probs")
            d = psg.delta_nll(raw, actual[pos])
            if d is not None:
                deltas.append(d)
    prod = psg.decision_from_deltas(deltas)
    print(f"生产融合分布 vs 均匀：ΔNLL={prod['delta_nll']:+.5f} "
          f"(se={prod['se']}, t={prod['t']:+.2f}, n={prod['n']}) → 裁决 {prod['verdict']}")
    print(f"  单侧 p(H1: ΔNLL<0)={prod['p_value']:.4f}"
          "（ΔNLL>0 时 p 必为 0.5：没有任何「优于均匀」的证据）")
    print("  ΔNLL>0 表示融合分布在对数损失上劣于「一律 10%」；换 8 码集合无法改善它。")

    # ── 2) 零技能候选：旧标准会挑出'赢家'，新标准只会 HOLD ────────────
    print()
    print("=" * 78)
    print("二、对照实验：6 个**零技能**候选（仅确定性排除一对数字 + 近均匀）")
    print("=" * 78)
    rows, hits = [], []
    for seed in range(6):
        pick_fn = lambda pos, seed=seed: [  # noqa: E731
            d for d in range(10)
            if d not in nsg.rotation_excluded("candidate", pos, 8, f"seed{seed}")
        ]
        probs_fn = lambda pos, seed=seed: _flat(  # noqa: E731
            nsg.rotation_excluded("candidate", pos, 8, f"seed{seed}")
        )
        cov, n = _coverage(periods, pick_fn)
        ds = []
        for _per, _preds, actual in periods:
            for pos in POSITIONS:
                if actual.get(pos) is None:
                    continue
                d = psg.delta_nll(probs_fn(pos), actual[pos])
                if d is not None:
                    ds.append(d)
        dec = psg.decision_from_deltas(ds)
        rows.append((f"candidate_{seed}", cov, dec))
        hits.append(cov)
    for name, cov, dec in rows:
        print(f"  {name}: top8={cov:.4f}  ΔNLL={dec['delta_nll']:+.6f} "
              f"(t={dec['t']:+.2f}, p={dec['p_value']:.3f}) → {dec['verdict']}")
    spread = max(hits) - min(hits)
    best_i, worst_i = int(np.argmax(hits)), int(np.argmin(hits))
    n_units = n_pos_samples
    k_best = round(hits[best_i] * n_units)
    k_worst = round(hits[worst_i] * n_units)
    p_gap = _two_prop_p(k_best, n_units, k_worst, n_units)
    print()
    print(f"  旧标准（取最高 top8）会选中 {rows[best_i][0]}，比最差者高 "
          f"{spread * 100:.2f}pp —— 但两比例差检验 p={p_gap:.3f}，"
          f"{'不显著（纯噪声）' if p_gap > 0.05 else '显著'}")
    print(f"  新标准：6 个候选全部 {rows[0][2]['verdict']}（ΔNLL≈0），"
          "不切换任何策略 —— 从构造上它们就没有技能，'赢家'只是抽样波动。")

    # ── 3) 当前样本量能检出多大的真实改进 ───────────────────────────
    print()
    print("=" * 78)
    print("三、样本量 vs 最小可检出效应（MDE, 双侧 α=0.05, power=0.8）")
    print("=" * 78)
    sd = float(np.std(deltas)) if deltas else 0.0
    for n in (n_pos_samples, 1000, 3000, 10000):
        mde = 2.8 * sd / math.sqrt(max(n, 1))
        print(f"  n={n:>6}: 只能检出 |ΔNLL| ≥ {mde:.4f} 的真实改进（逐样本 sd={sd:.3f}）")
    print("  → 当前样本只能检出'较大'的改进；小改进需要更长的恰当评分证据积累，")
    print("     这正是学习环应积累的量，而不是每期在命中率噪声上重选赢家。")

    print()
    print("=" * 78)
    print("四、门控证据（生产入口，最近窗口）")
    print("=" * 78)
    ev = nsg.collect_evidence()
    if ev:
        print(f"  collect_evidence: verdict={ev['verdict']} ΔNLL={ev['delta_nll']:+.5f} "
              f"t={ev['t']:+.2f} λ*={ev['lambda']} n={ev['n']}")
    we = nsg.window_evidence(window=30, min_periods=5)
    if we:
        print(f"  window_evidence(30): ΔNLL={we['delta_nll']:+.5f} t={we['t']:+.2f} n={we['n']}")
    return 0


def _flat(excluded: list[int]) -> list[float]:
    """与门控 BELOW_GATE 输出同口径的近均匀分布（入选 0.1003 / 排除 0.0988）。"""
    return [float(x) for x in nsg._flat_with_gap(8, excluded, 0.0012)]


if __name__ == "__main__":
    raise SystemExit(main())
