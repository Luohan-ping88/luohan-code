#!/usr/bin/env python3
"""偏差轨迹监控（只读）：窗口缩进推演 —— 偏差是漂移、稳态偏置还是噪声？（O-118）

为什么需要它（2026-10-29 客户指令）
----------------------------------
等价性审计（iid-equivalence-audit-2026-10-29）得出两个未过 FDR 门的偏差点：
bai 位数字 4 = 11.028%（全期 z=3.019）、wan lag-8 r=+0.0383。但**全期汇总数
无法区分三种情形**，而这三种情形的处置完全不同：

  · DRIFT         近期才出现/正在增强 ⇒ 前提漂移信号，监控升级
  · STABLE_OFFSET 全期一直存在的稳态偏置 ⇒ 持续监控，仍不动手
  · NOISE         随窗口缩短振幅按 1/√n 膨胀、无方向 ⇒ 与 i.i.d. 不可区分

方法（预注册，跑之前冻结）
--------------------------
1. **嵌套窗口轨迹**（尾对齐，n 从全期 7762 缩到 100 —— MIN_PERIODS_FOR_VERDICT=100 铁律）：
   每窗口算 50 格频率 z 与 5 位×lag1..10 自相关 r。
   ⛔ 嵌套窗口高度相关，**只用于观察轨迹形态，不用于推断**——推断用下面的分段齐性。
2. **分段齐性检验**（推断主力）：全期切 K=4 段（各 ~1940 期），
   频率格 = 2×K 齐性卡方（该数字 vs 其余 9 个合并，df=3）；
   自相关 = 各段 r 经 Fisher z 变换后做段间齐性 Q（df=K-1）。
3. **双重 BH**：频率 50 格一族、自相关 50 个一族，各自 BH(q=0.05)。
   ⛔ 全量扫描而非只盯 bai4/wan lag-8 —— 只盯"碰巧最大的格"是选择偏差
   （winner's curse，iid-gain-test-trap）。
4. **头尾差硬检验**：前半 vs 后半二比例 z（附注，仅焦点格）。

三态判定（每格）：
  DRIFT         齐性 BH q<0.05
  STABLE_OFFSET 齐性不拒绝 且 全期 |z|>2
  NOISE         其余

只读：输入 data/raw/pl5_history.txt，输出 JSON 落 .tmp/。不写 models/、logs/。
用法：python scripts/_deviation_trajectory_monitor.py [--json-out ...]
"""

from __future__ import annotations

import argparse
import json
import math
import os
from datetime import datetime

import numpy as np
from scipy import stats

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "raw", "pl5_history.txt")
POS = ("wan", "qian", "bai", "shi", "ge")
WINDOWS = [7762, 6000, 5000, 4000, 3000, 2500, 2000, 1500, 1250,
           1000, 800, 600, 500, 400, 300, 250, 200, 150, 100]
K_SEG = 4
MIN_N = 100  # MIN_PERIODS_FOR_VERDICT 铁律


def bh_reject(pvals, q=0.05):
    p = np.asarray(pvals, dtype=float)
    m = p.size
    order = np.argsort(p)
    qs = p[order] * m / np.arange(1, m + 1)
    qs = np.minimum.accumulate(qs[::-1])[::-1]
    qv = np.empty(m)
    qv[order] = np.minimum(qs, 1.0)
    return qv


def load():
    rows = []
    with open(DATA, encoding="utf-8") as fh:
        for line in fh:
            t = line.split()
            if len(t) < 7 or not t[0].isdigit():
                continue
            rows.append([int(x) for x in t[2:7]])
    return np.array(rows)


def seg_bounds(n, k=K_SEG):
    """切 k 段（首段最大含余数），返回 [(start,end), ...]。"""
    base, rem = divmod(n, k)
    bounds, s = [], 0
    for i in range(k):
        e = s + base + (1 if i < rem else 0)
        bounds.append((s, e))
        s = e
    return bounds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-out", default=os.path.join(ROOT, ".tmp",
                                                       "deviation_trajectory.json"))
    args = ap.parse_args()
    arr = load()
    n_full = arr.shape[0]
    print(f"n={n_full} 期；K={K_SEG} 段齐性；窗口 {WINDOWS[0]}→{WINDOWS[-1]}（尾对齐）")

    # ── 1. 嵌套窗口轨迹（观察用）──────────────────────────────
    def freq_z(x, j, d):
        """(频率, z, ci_half)。x: (n,5) 窗口数组。"""
        n = x.shape[0]
        ph = float((x[:, j] == d).mean())
        se = math.sqrt(0.1 * 0.9 / n)
        return ph, (ph - 0.1) / se, 1.96 * se

    def ac(x, j, lag):
        xx = x[:, j].astype(float)
        if xx.std() == 0:
            return 0.0
        return float(np.corrcoef(xx[:-lag], xx[lag:])[0, 1])

    traj = {"freq": {}, "ac": {}}
    for n in WINDOWS:
        if n > n_full:
            continue
        w = arr[-n:]
        for j in range(5):
            for d in range(10):
                ph, z, _ = freq_z(w, j, d)
                traj["freq"].setdefault(f"{POS[j]}{d}", []).append(
                    {"n": n, "freq": round(ph, 5), "z": round(z, 3)})
            for lag in range(1, 11):
                traj["ac"].setdefault(f"{POS[j]}L{lag}", []).append(
                    {"n": n, "r": round(ac(w, j, lag), 5)})

    # ── 2. 分段齐性（推断用）─────────────────────────────────
    bounds = seg_bounds(n_full)
    segs = [arr[s:e] for s, e in bounds]
    seg_ns = [s.shape[0] for s in segs]

    freq_hom, ac_hom = [], []
    for j in range(5):
        for d in range(10):
            k_i = [int((s[:, j] == d).sum()) for s in segs]
            n_i = seg_ns
            # 2×K 齐性卡方（该数字 vs 其余合并）
            tbl = np.array([[k_i[i], n_i[i] - k_i[i]] for i in range(K_SEG)])
            c2 = float(stats.chi2_contingency(tbl)[0])
            freq_hom.append({"cell": f"{POS[j]}{d}", "counts": k_i,
                             "chi2": round(c2, 2), "df": K_SEG - 1,
                             "p": float(stats.chi2.sf(c2, K_SEG - 1))})
        for lag in range(1, 11):
            z_i = []
            for s in segs:
                r = ac(s, j, lag)
                r = max(min(r, 0.999), -0.999)
                z_i.append(0.5 * math.log((1 + r) / (1 - r)) * math.sqrt(s.shape[0] - lag - 3))
            # 段间齐性 Q = Σz_i² - (Σz_i)²/K ~ χ²(K-1)（Fisher z 加权近似）
            z_arr = np.array(z_i)
            q = float((z_arr ** 2).sum() - z_arr.sum() ** 2 / K_SEG)
            ac_hom.append({"key": f"{POS[j]}L{lag}", "r_per_seg":
                           [round(ac(s, j, lag), 4) for s in segs],
                           "Q": round(q, 2), "df": K_SEG - 1,
                           "p": float(stats.chi2.sf(q, K_SEG - 1))})

    qf = bh_reject([h["p"] for h in freq_hom])
    qa = bh_reject([h["p"] for h in ac_hom])
    for h, q in zip(freq_hom, qf):
        h["q_bh"] = round(float(q), 4)
    for h, q in zip(ac_hom, qa):
        h["q_bh"] = round(float(q), 4)

    # ── 3. 三态判定 ──────────────────────────────────────────
    verdicts = []
    for h in freq_hom:
        cell = h["cell"]
        full = traj["freq"][cell][0]
        if h["q_bh"] < 0.05:
            v = "DRIFT"
        elif abs(full["z"]) > 2:
            v = "STABLE_OFFSET"
        else:
            v = "NOISE"
        verdicts.append({"kind": "freq", "key": cell, "verdict": v,
                         "full_z": full["z"], "hom_q": h["q_bh"],
                         "seg_counts": h["counts"]})
    for h in ac_hom:
        key = h["key"]
        full_r = traj["ac"][key][0]["r"]
        z_full = full_r * math.sqrt(n_full - int(key.split("L")[1]))
        if h["q_bh"] < 0.05:
            v = "DRIFT"
        elif abs(z_full) > 2:
            v = "STABLE_OFFSET"
        else:
            v = "NOISE"
        verdicts.append({"kind": "ac", "key": key, "verdict": v,
                         "full_r": full_r, "hom_q": h["q_bh"],
                         "r_per_seg": h["r_per_seg"]})

    from collections import Counter
    cnt = Counter(v["verdict"] for v in verdicts)
    drifts = [v for v in verdicts if v["verdict"] == "DRIFT"]

    print(f"\n[齐性检验] 频率 50 格 BH 拒绝 {sum(1 for h in freq_hom if h['q_bh']<0.05)}；"
          f"自相关 50 个 BH 拒绝 {sum(1 for h in ac_hom if h['q_bh']<0.05)}")
    print(f"[三态判定] {dict(cnt)}")

    if drifts:
        print("\n[DRIFT 格明细（时间结构存在）]")
        for v in drifts:
            print(f"  {v['key']}: hom_q={v['hom_q']} 分段={v.get('seg_counts') or v.get('r_per_seg')}")
    else:
        print("\n[DRIFT] 无 —— 两个焦点偏差点均无时间结构")

    # ── 4. 焦点格轨迹打印（bai4 / wan lag-8 / 全期 z 最高的格）──
    focus = ["bai4", "wanL8"]
    zmax_cell = max(traj["freq"], key=lambda c: abs(traj["freq"][c][0]["z"]))
    if zmax_cell not in focus:
        focus.append(zmax_cell)
    for cell in focus:
        series = traj["freq" if not cell[-1].isdigit() or "L" not in cell else "ac"]
        # cell 形如 bai4（频率）或 wanL8（自相关）
        if "L" in cell:
            series = traj["ac"][cell]
            print(f"\n[轨迹] {cell}（数值自相关 r，窗口尾对齐）")
            print("  " + "  ".join(f"n={p['n']}:{p['r']:+.4f}" for p in series))
        else:
            series = traj["freq"][cell]
            print(f"\n[轨迹] {cell}（频率与 z，窗口尾对齐）")
            print("  " + "  ".join(
                f"n={p['n']}:{p['freq']*100:.2f}%(z={p['z']:+.2f})" for p in series))

    # 头尾差硬检验（焦点频率格）
    print("\n[头尾差硬检验]（前半 vs 后半，二比例 z）")
    half = n_full // 2
    head, tail = arr[:half], arr[half:]
    for cell in ("bai4",):
        j = POS.index(cell[:-1]) if cell[:-1] in POS else POS.index(cell[0:3])
        d = int(cell[-1])
        k1 = int((head[:, j] == d).sum())
        n1 = head.shape[0]
        k2 = int((tail[:, j] == d).sum())
        n2 = tail.shape[0]
        p_pool = (k1 + k2) / (n1 + n2)
        se = math.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2))
        z = (k2 / n2 - k1 / n1) / se
        pv = 2 * stats.norm.sf(abs(z))
        print(f"  {cell}: 前半 {k1}/{n1}={k1/n1*100:.2f}%  后半 {k2}/{n2}={k2/n2*100:.2f}%  "
              f"z={z:+.2f} p={pv:.4f}")

    out = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "n_full": n_full, "period_end": "latest", "k_seg": K_SEG,
        "seg_sizes": seg_ns,
        "verdict_counts": dict(cnt),
        "verdicts": verdicts,
        "focus_trajectories": {c: traj["ac" if "L" in c else "freq"][c] for c in focus},
        "freq_hom_p_min": min(h["p"] for h in freq_hom),
        "ac_hom_p_min": min(h["p"] for h in ac_hom),
        "note": "嵌套窗口轨迹仅观察用；推断以分段齐性+BH 为准。DRIFT 才构成前提漂移证据。",
    }
    with open(args.json_out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print(f"\n→ {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
