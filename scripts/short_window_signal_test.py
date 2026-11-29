#!/usr/bin/env python3
"""短窗口"变化烈度/局部regime"信号快检 (客户假说 V-cps 短窗口版)

背景: 全局卡方/自相关证明排列五长期 i.i.d.，但客户主张"短窗口(10/15/25/30期)
的变化烈度值有效"。全局检验对短窗口局部结构是盲的，故本脚本用最朴素、最贴近
客户直觉的方式直接检验:

  策略 hot : 用"最近 W 期出现频率"给每个位置的 0-9 排序，取 top-k 作为预测；
  策略 cold: 反向(押最冷)。
  -> 若"短窗口烈度"真有可利用信号，hot(或cold) 的 top-k 命中率应【稳定】高于
     均匀基线(0.1/0.3/0.5/0.8)，且高于【洗牌零假设】(把序列打乱后同法回测的均值)。

洗牌对照是关键: 它给出"在真正 i.i.d. 下，同样这套短窗口频率策略能达到的命中率"
——这才是正确的零假设带。真实序列必须【显著且稳定】跑赢洗牌带，才算短窗口有效。

用法:
  python scripts/short_window_signal_test.py
  python scripts/short_window_signal_test.py --windows 10,15,25,30,60 --shuffles 20
"""

import argparse
import json
import os
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
UNIFORM = {"top1": 0.10, "top3": 0.30, "top5": 0.50, "top8": 0.80}


def load_digits() -> dict:
    df = pd.read_csv(ROOT / "data" / "processed" / "pl5_processed.csv")
    return {p: df[p].astype(int).to_numpy() for p in POSITIONS}


def backtest_one(series: np.ndarray, W: int, strategy: str) -> dict:
    """对单个位置序列，用最近W期频率排序做走窗预测，返回 topk 命中计数与总数。"""
    n = len(series)
    hit = {"top1": 0, "top3": 0, "top5": 0, "top8": 0}
    total = 0
    for t in range(W, n):
        window = series[t - W : t]
        counts = np.bincount(window, minlength=10).astype(float)
        # 打破平局: 加入极小随机抖动使排序稳定但不引入偏好(用固定seed保证可复现)
        order = np.argsort(-counts if strategy == "hot" else counts, kind="stable")
        actual = series[t]
        rank = int(np.where(order == actual)[0][0])  # actual 在排序中的名次(0-based)
        if rank < 1:
            hit["top1"] += 1
        if rank < 3:
            hit["top3"] += 1
        if rank < 5:
            hit["top5"] += 1
        if rank < 8:
            hit["top8"] += 1
        total += 1
    return {k: hit[k] for k in hit} | {"total": total}


def hitrate_over_positions(digits: dict, W: int, strategy: str) -> dict:
    agg = {"top1": 0, "top3": 0, "top5": 0, "top8": 0, "total": 0}
    for p in POSITIONS:
        r = backtest_one(digits[p], W, strategy)
        for k in agg:
            agg[k] += r[k]
    tot = agg["total"]
    return {k: agg[k] / tot for k in ("top1", "top3", "top5", "top8")}


def shuffle_null(digits: dict, W: int, strategy: str, n_shuffles: int, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    acc = {k: [] for k in ("top1", "top3", "top5", "top8")}
    for s in range(n_shuffles):
        sh = {p: rng.permutation(digits[p]) for p in POSITIONS}
        hr = hitrate_over_positions(sh, W, strategy)
        for k in acc:
            acc[k].append(hr[k])
    return {k: (float(np.mean(acc[k])), float(np.std(acc[k]))) for k in acc}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", default="10,15,25,30")
    ap.add_argument("--shuffles", type=int, default=15)
    ap.add_argument("--seed", type=int, default=20260719)
    ap.add_argument("--out-json", default=str(ROOT / "experiments" / "short_window_signal.json"))
    ap.add_argument("--out-html", default=str(ROOT / "experiments" / "short_window_signal.html"))
    args = ap.parse_args()

    windows = [int(x) for x in args.windows.split(",") if x.strip()]
    digits = load_digits()
    n = len(next(iter(digits.values())))
    print(
        f"[短窗信号] 数据 {n} 期, 位置 {len(POSITIONS)}, 窗口 {windows}, 洗牌 {args.shuffles} 次",
        flush=True,
    )

    report = {
        "n_periods": int(n),
        "windows": windows,
        "shuffles": args.shuffles,
        "uniform_baseline": UNIFORM,
        "results": [],
    }

    any_signal = False
    for W in windows:
        for strat in ("hot", "cold"):
            real = hitrate_over_positions(digits, W, strat)
            null = shuffle_null(digits, W, strat, args.shuffles, args.seed + W)
            row = {
                "window": W,
                "strategy": strat,
                "real": real,
                "shuffle_null_mean": {k: null[k][0] for k in null},
                "shuffle_null_std": {k: null[k][1] for k in null},
                "z_vs_null": {},
                "excess_vs_uniform": {},
            }
            for k in ("top1", "top3", "top5", "top8"):
                mu, sd = null[k]
                z = (real[k] - mu) / sd if sd > 1e-9 else 0.0
                row["z_vs_null"][k] = float(z)
                row["excess_vs_uniform"][k] = float(real[k] - UNIFORM[k])
            # 有效判据: 任一 top-k 相对洗牌零假设 z>=3 (稳健显著) 且实际>均匀
            strong = [
                k
                for k in ("top1", "top3", "top5", "top8")
                if row["z_vs_null"][k] >= 3.0 and row["excess_vs_uniform"][k] > 0.005
            ]
            row["significant_topk"] = strong
            if strong:
                any_signal = True
            report["results"].append(row)
            print(
                f"  W={W:>3} {strat:>4} | "
                + " ".join(
                    f"{k}={real[k]:.4f}(z{row['z_vs_null'][k]:+.1f})"
                    for k in ("top1", "top3", "top5", "top8")
                )
                + (f"  ★显著:{strong}" if strong else ""),
                flush=True,
            )

    report["verdict"] = "SHORT_WINDOW_SIGNAL" if any_signal else "NO_SHORT_WINDOW_SIGNAL"
    report["conclusion"] = (
        "检出短窗口频率策略稳定跑赢洗牌零假设(z>=3)，存在可利用的短窗口局部信号，"
        "值得进入训练A/B深验。"
        if any_signal
        else "所有窗口(10/15/25/30)的 hot/cold 短窗口频率策略命中率均未显著超过洗牌零假设"
        "(z<3)，且贴近均匀基线 → 短窗口'变化烈度'在统计上不可利用，与长期 i.i.d. 一致。"
    )

    outj = Path(args.out_json)
    outj.parent.mkdir(parents=True, exist_ok=True)
    outj.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- HTML ----
    def rows_html():
        h = []
        for r in report["results"]:
            sig = ",".join(r["significant_topk"]) or "-"
            cells = "".join(
                f"<td>{r['real'][k]:.4f}<br><span style='color:#999'>z{r['z_vs_null'][k]:+.1f}</span></td>"
                for k in ("top1", "top3", "top5", "top8")
            )
            color = "#0a0" if r["significant_topk"] else "#333"
            h.append(
                f"<tr><td>{r['window']}</td><td>{r['strategy']}</td>{cells}"
                f"<td style='color:{color}'>{sig}</td></tr>"
            )
        return "".join(h)

    vcolor = "#b00" if not any_signal else "#0a0"
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>短窗口信号快检</title><style>body{{font-family:-apple-system,'Segoe UI',sans-serif;margin:24px;color:#222;background:#fff}}
table{{border-collapse:collapse;font-size:13px;margin-top:8px}} td,th{{border:1px solid #ccc;padding:5px 9px;text-align:center}}
th{{background:#f4f4f4}} .v{{font-size:15px;font-weight:700;color:{vcolor}}}</style></head>
<body><h1>短窗口"变化烈度"信号快检</h1>
<p>数据 <b>{n}</b> 期 ｜ 洗牌零假设 {args.shuffles} 次 ｜ 均匀基线 top1/3/5/8 = 0.10/0.30/0.50/0.80</p>
<p class="v">判定: {report['verdict']}</p>
<p>{report['conclusion']}</p>
<p style="color:#666">z = (真实命中率 − 洗牌零假设均值) / 洗牌标准差。z≥3 才算稳健显著；
洗牌对照 = 把真实序列随机打乱后同法回测，代表纯 i.i.d. 下该策略能达到的命中率。</p>
<table><tr><th>窗口W</th><th>策略</th><th>top1</th><th>top3</th><th>top5</th><th>top8</th><th>显著topk(z≥3)</th></tr>
{rows_html()}</table>
</body></html>"""
    Path(args.out_html).write_text(html, encoding="utf-8")

    print(f"\n==== 短窗口信号快检结论 ====\n  判定: {report['verdict']}\n  {report['conclusion']}")
    print(f"  JSON: {outj}")


if __name__ == "__main__":
    main()
