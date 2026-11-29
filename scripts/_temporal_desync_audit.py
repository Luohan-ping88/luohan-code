#!/usr/bin/env python3
"""时序不同步正式检验（只读）：「位×段交互」是否存在？（O-120）

背景（2026-10-29 客户指令）
--------------------------
O-119 观察到 bai4 与 shi4 的分段轨迹形状不同（bai 衰减 229/225/197/205，
shi 回弹 228/216/178/229），客户提出「时序不同步是一个利用点」。
⛔ 但两条轨迹**各自都未通过 O-118 的段间齐性门**——对两条各自为噪声的
序列比较形状差异，会得出虚假的「互补/错峰」结论（经典陷阱）。
本脚本把「不同步」升级为**可拒绝的正式假设**再谈利用。

检验设计（预注册，跑之前冻结）
------------------------------
主判据：对每个数字 d，构造 5位×4段 计数表（格 = 该位该段数字 d 出现次数），
做列联表独立性卡方 —— H0 = 数字 d 的出现率**无位×段交互**（位间频率差
被行边际吸收，段间时间差被列边际吸收，剩余即交互）。df=(5-1)(4-1)=12，
格期望 ≈194，渐近可靠。10 个数字家族 BH(q=0.05)。

焦点（客户指名）：bai4 vs shi4 的 2×4 直接比较（同法，df=3），
门 = Bonferroni×10。

描述性（不设门）：滚动 500 期（步长 250）的 bai4 与 shi4 标准化 z 序列
Pearson r —— r<0 倾向「错峰互补」，r>0 倾向「同步共振」。

判定语义：
  · 交互未过门 ⇒ 「不同步」是形状噪声，**不可作为利用点**；
    转为预注册假设每轮复跑（与 O-118/119 同模式）。
  · 交互过门 ⇒ 登记为「位×段交互存在」，利用仍需**前瞻样本外确认**
    （iid-gain-test-trap：单次过门三选一排查：α 假阳/管线异常/过拟合）。
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime

import numpy as np
from scipy import stats

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "raw", "pl5_history.txt")
POS = ("wan", "qian", "bai", "shi", "ge")
K_SEG = 4
ROLL = 500
STEP = 250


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
    base, rem = divmod(n, k)
    bounds, s = [], 0
    for i in range(k):
        e = s + base + (1 if i < rem else 0)
        bounds.append((s, e))
        s = e
    return bounds


def main():
    arr = load()
    n_full = arr.shape[0]
    bounds = seg_bounds(n_full)
    segs = [arr[s:e] for s, e in bounds]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "n": n_full, "k_seg": K_SEG}

    # ── 主判据：数字 d 的 5×4 交互齐性 ────────────────────────
    rows_out = []
    for d in range(10):
        tbl = np.array([[int((s[:, j] == d).sum()) for s in segs]
                        for j in range(5)])
        c2, p, dof, exp = stats.chi2_contingency(tbl)
        # 标准化残差（交互的方向定位）
        resid = (tbl - exp) / np.sqrt(exp)
        rows_out.append({
            "digit": d, "chi2": round(float(c2), 2), "df": int(dof),
            "p": float(p),
            "max_std_resid": {
                "cell": f"{POS[int(np.unravel_index(np.argmax(np.abs(resid)), resid.shape)[0])]}"
                        f"段{int(np.unravel_index(np.argmax(np.abs(resid)), resid.shape)[1]) + 1}",
                "value": round(float(resid.max()), 2),
                "min": round(float(resid.min()), 2),
                "min_cell": f"{POS[int(np.unravel_index(np.argmin(resid), resid.shape)[0])]}"
                            f"段{int(np.unravel_index(np.argmin(resid), resid.shape)[1]) + 1}",
            },
            "table": tbl.tolist(),
        })
    qs = bh_reject([r["p"] for r in rows_out])
    for r, q in zip(rows_out, qs):
        r["q_bh"] = round(float(q), 4)
    sig = [r["digit"] for r in rows_out if r["q_bh"] < 0.05]
    print(f"[位×段交互 10 数字家族 BH] 拒绝 {sig or '无'}")
    for r in rows_out:
        print(f"  数字{r['digit']}: χ²={r['chi2']}(df{r['df']}) p={r['p']:.4f} "
              f"q={r['q_bh']:.3f}  最大标准化残差 {r['max_std_resid']['cell']}"
              f"={r['max_std_resid']['value']:+.2f} / {r['max_std_resid']['min_cell']}"
              f"={r['max_std_resid']['min']:+.2f}")
    out["interaction"] = rows_out
    out["interaction_rejects"] = sig

    # ── 焦点：bai4 vs shi4 2×4 直接比较 ──────────────────────
    d4 = next(r for r in rows_out if r["digit"] == 4)
    bai4 = d4["table"][2]
    shi4 = d4["table"][3]
    tbl2 = np.array([bai4, shi4])
    c2f, pf, doff, _ = stats.chi2_contingency(tbl2)
    gate = 0.05 / 10
    out["focus_bai4_shi4"] = {
        "bai4_per_seg": bai4, "shi4_per_seg": shi4,
        "chi2": round(float(c2f), 2), "df": int(doff), "p": round(float(pf), 4),
        "gate_bonferroni": gate, "pass": bool(pf < gate),
    }
    print(f"\n[焦点 bai4 vs shi4] χ²={c2f:.2f}(df{doff}) p={pf:.4f} "
          f"门={gate:.3f} ⇒ {'交互存在' if pf < gate else '未过门：不同步无统计支撑'}")

    # ── 描述性：滑窗 z 相关（bai4 vs shi4）────────────────────
    zs = {"bai4": [], "shi4": []}
    for st in range(0, n_full - ROLL + 1, STEP):
        w = arr[st:st + ROLL]
        se = math.sqrt(0.1 * 0.9 / ROLL)
        zs["bai4"].append(((w[:, 2] == 4).mean() - 0.1) / se)
        zs["shi4"].append(((w[:, 3] == 4).mean() - 0.1) / se)
    r_ls = float(np.corrcoef(zs["bai4"], zs["shi4"])[0, 1])
    out["rolling_corr"] = {
        "window": ROLL, "step": STEP, "n_points": len(zs["bai4"]),
        "pearson_r": round(r_ls, 3),
        "note": "描述性不设门：r<0 倾向错峰互补，r>0 倾向同步共振",
        "bai4_z_tail": [round(z, 2) for z in zs["bai4"][-8:]],
        "shi4_z_tail": [round(z, 2) for z in zs["shi4"][-8:]],
    }
    print(f"\n[滑窗 z 相关] r={r_ls:+.3f}（{len(zs['bai4'])} 个窗口）")
    print(f"  bai4 尾段 z: {[round(z, 2) for z in zs['bai4'][-8:]]}")
    print(f"  shi4 尾段 z: {[round(z, 2) for z in zs['shi4'][-8:]]}")

    # ── 结论 ─────────────────────────────────────────────────
    out["verdict"] = {
        "interaction_exists_any": bool(sig),
        "digit4_interaction": bool(d4["q_bh"] < 0.05),
        "bai4_shi4_desync_confirmed": bool(pf < gate),
        "usable_as_edge": bool(sig) and bool(pf < gate),
    }
    print("\n[结论（预注册措辞）]")
    if out["verdict"]["usable_as_edge"]:
        print("  · 位×段交互存在（家族 BH + 焦点双过门）⇒ 不同步有统计支撑；"
              "利用仍需前瞻样本外确认（单次过门三选一排查）")
    else:
        print("  · 位×段交互未过门 ⇒ 「时序不同步」是两条各自为噪声的轨迹的形状差，"
              "不可作为利用点；转为预注册假设每轮复跑")
    with open(os.path.join(ROOT, ".tmp", "temporal_desync_audit.json"), "w",
              encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print("\n→ .tmp/temporal_desync_audit.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
