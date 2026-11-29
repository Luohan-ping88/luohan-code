#!/usr/bin/env python3
"""
analyze_round_diversity.py — 跨窗口(三轮佐证)10维分布多样性测量 + 共识融合影子预览

背景（2026-09-01 客户设想第二部分）:
  客户诉求「每个窗口都排出十个数字的概率, 最终据此把控每位置筛选的 8 个号码」。
  第一步(6模型/每轮完整10维 fused_probs + 融合分量 top_k=10)已落地;
  第二步 = 三轮佐证分布 → 共识 10 维分布 → 裁 Top-8。

  前置条件: 2026-09-01 P0 确定性修复(ce53576)后, 三轮差异才首次代表
  「窗口/策略分化」而非模型噪声。本脚本即用来回答:
    Q1 修复后三轮两两 L1 还剩多少真实多样性?(若≈0 → 融合退化为恒等, 如实告知客户)
    Q2 每轮 Top-8 裁剪线(rank8-rank9 margin)有多窄?(把控空间的定量刻画)
    Q3 共识融合 Top-8 与各轮 / 与现行 final_prediction 的集合重合度(影子预览)

只读: 不写任何生产文件; 默认读 logs/ 下最近周期的四份产物。
可选 --save <path> 把测量结果落盘为 JSON(仅测量产物, 非生产路径)。

用法:
  venv/Scripts/python.exe scripts/analyze_round_diversity.py
  venv/Scripts/python.exe scripts/analyze_round_diversity.py --save results/round_diversity_20260901.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"
POS_NAMES = ["wan", "qian", "bai", "shi", "ge"]
ROUND_FILES = {
    "standard": "first_prediction_verification.json",
    "conservative": "second_prediction_verification.json",
    "ensemble": "third_prediction_verification.json",
}
FINAL_FILE = "final_prediction.json"


def load_fused(path: Path) -> dict:
    """读一份预测产物, 返回 {pos: 归一化10维np数组}; 无有效 fused_probs 的位置跳过。"""
    if not path.exists():
        return {}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[warn] {path.name} 读取失败: {e}")
        return {}
    out = {}
    for pos in POS_NAMES:
        p = (d.get("predictions") or {}).get(pos)
        if isinstance(p, dict):
            fp = p.get("fused_probs")
            if isinstance(fp, list) and len(fp) == 10:
                arr = np.asarray(fp, dtype=float)
                s = arr.sum()
                if s > 0:
                    out[pos] = arr / s
    return out


def top8(arr: np.ndarray) -> list:
    return [int(x) for x in np.argsort(arr)[::-1][:8]]


def jaccard(a: list, b: list) -> float:
    sa, sb = set(a), set(b)
    return len(sa & sb) / len(sa | sb) if sa | sb else 1.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", default=None, help="测量结果 JSON 落盘路径(可选)")
    args = ap.parse_args()

    rounds = {name: load_fused(LOGS / f) for name, f in ROUND_FILES.items()}
    final = load_fused(LOGS / FINAL_FILE)
    have = {k: v for k, v in rounds.items() if v}
    if not have:
        print("无任何含 fused_probs 的三轮佐证产物, 退出。")
        return 1

    period = None
    d0 = json.loads((LOGS / next(iter(ROUND_FILES.values()))).read_text(encoding="utf-8"))
    period = d0.get("next_period")
    print(f"=== 跨窗口 10 维分布多样性测量 (目标期号 {period}) ===")
    print(f"参与轮次: {list(have)} | final_prediction: {'有' if final else '缺'}\n")

    report = {"period": period, "measured_at": datetime.now().isoformat(timespec="seconds"), "positions": {}}

    for pos in POS_NAMES:
        if not all(pos in v for v in have.values()):
            print(f"[{pos}] 缺某轮 fused_probs, 跳过")
            continue
        print(f"--- [{pos}] ---")
        entry = {}
        # Q1: 两两 L1
        names = list(have)
        l1s = {}
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                l1 = float(np.abs(have[names[i]][pos] - have[names[j]][pos]).sum())
                l1s[f"{names[i]}~{names[j]}"] = round(l1, 4)
        print(f"  Q1 两两L1: {l1s}")
        entry["pairwise_l1"] = l1s
        entry["mean_pairwise_l1"] = round(float(np.mean(list(l1s.values()))), 4)
        # Q2: 每轮裁剪线 margin (rank8 - rank9) 与第9/10名
        margins = {}
        for n, v in have.items():
            srt = np.sort(v[pos])[::-1]
            margins[n] = round(float(srt[7] - srt[8]), 4)
        print(f"  Q2 裁剪线margin(rank8-rank9): {margins}")
        entry["cut_margins"] = margins
        # Q3: 共识(等权平均)Top-8 与各轮/final 的 Jaccard
        consensus = np.mean([have[n][pos] for n in names], axis=0)
        consensus = consensus / consensus.sum()
        c8 = top8(consensus)
        entry["consensus_top8"] = c8
        entry["consensus_probs"] = [float(x) for x in np.sort(consensus)[::-1]]
        ov = {n: round(jaccard(c8, top8(have[n][pos])), 3) for n in names}
        if pos in final:
            ov["vs_final"] = round(jaccard(c8, top8(final[pos])), 3)
            entry["final_top8"] = top8(final[pos])
        print(f"  Q3 共识Top8: {c8} | Jaccard: {ov}")
        report["positions"][pos] = entry
        print()

    # 汇总
    if report["positions"]:
        mean_l1 = float(np.mean([e["mean_pairwise_l1"] for e in report["positions"].values()]))
        mean_m = float(np.mean([np.mean(list(e["cut_margins"].values())) for e in report["positions"].values()]))
        report["summary"] = {"mean_pairwise_l1": round(mean_l1, 4), "mean_cut_margin": round(mean_m, 4)}
        print(f"=== 汇总: 平均两两L1={mean_l1:.4f} | 平均裁剪线margin={mean_m:.4f} ===")
        print("判读: L1≈0 → 三轮趋同, 跨窗口融合退化为恒等(应如实告知客户);")
        print("      L1 明显>0 → 存在真实窗口/策略分化, 共识融合有意义, 须再过经验回放 Wilson 门。")

    if args.save:
        out = Path(args.save)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n测量结果已落盘: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
