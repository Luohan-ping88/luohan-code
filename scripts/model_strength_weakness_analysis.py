#!/usr/bin/env python
"""逐模型强项/弱点深度分析（只读；响应客户指令「摸清各模型强项弱点以便优化利用」）。

数据
----
* `logs/experience_replay/prediction_records.jsonl`：逐期逐模型 per_model_topk
  （去重按 target_period 取最新；完整度断言——M7 教训：占位/空记录不得当 0 命中）。
* `data/raw/pl5_history.txt`：实际开奖（期号→五位）。

指标（每 模型×位置）
--------------------
* Top-8 / Top-3 / Top-1 命中率 vs 结构参照 0.8 / 0.3 / 0.1（精确二项双侧 + Wilson CI）
* 数字偏置：每个数字 d 的「入选 top-8 频率」 vs 0.8（卡方离散度 df=9 + 极端位单格检验，BH-FDR）
* 前后半 split-half 稳定性
* 模型间 top-8 Jaccard 重叠（去冗余/去相关视角）与相邻期 churn

判读纪律
--------
* 显著高于参照 = 强项证据；显著低于 = 弱点证据；其余 = 「未检出可利用差异」（L1 不否决）
* 多重比较全部 BH-FDR（30/30/300/30 四族）；全部结论附 n 与 CI
* 本分析为**观测口径**：任何「利用」动作（逐位置权重、数字偏置修正）一律走 O-46 预注册管线

用法：F:/PL5/venv/Scripts/python.exe F:/PL5/scripts/model_strength_weakness_analysis.py
退出码：0 = 完成（无论是否检出显著项） / 1 = 故障。
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy import stats

RECORDS = Path("F:/PL5/logs/experience_replay/prediction_records.jsonl")
HISTORY = Path("F:/PL5/data/raw/pl5_history.txt")
OUT_DIR = Path("F:/PL5/deliverables/engineering-assurance")
MODELS = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
REF = {"top8": 0.8, "top3": 0.3, "top1": 0.1}


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    z = 1.96
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def bh(pvals: list[float]) -> list[float]:
    n = len(pvals)
    if n == 0:
        return []
    order = np.argsort(pvals)
    r = np.asarray(pvals)[order]
    q = r * n / (np.arange(n) + 1)
    q = np.minimum.accumulate(q[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.clip(q, 0, 1)
    return out.tolist()


def load() -> tuple[list[dict], dict[str, tuple[int, ...]]]:
    """返回 (records 去重后按期排序, actuals {期号:(d1..d5)})。"""
    actuals: dict[str, tuple[int, ...]] = {}
    for ln in HISTORY.read_text(encoding="utf-8").strip().splitlines():
        parts = ln.split()
        if len(parts) >= 7:
            actuals[parts[0]] = tuple(int(x) for x in parts[2:7])
    by_period: dict[int, dict] = {}
    dropped = 0
    for ln in RECORDS.read_text(encoding="utf-8").strip().splitlines():
        try:
            r = json.loads(ln)
        except json.JSONDecodeError:
            dropped += 1
            continue
        if r.get("kind") != "prediction":
            continue
        tp = r.get("target_period")
        if tp is None:
            dropped += 1
            continue
        prev = by_period.get(tp)
        if prev is None or str(r.get("recorded_at", "")) >= str(prev.get("recorded_at", "")):
            by_period[tp] = r
    records = []
    drop_no_actual = drop_incomplete = 0
    for tp in sorted(by_period):
        r = by_period[tp]
        key = str(tp)
        act = actuals.get(key)
        if act is None:
            dropped += 1
            drop_no_actual += 1  # 未来期/未开奖（正常）
            continue
        mtk = r.get("per_model_topk") or {}
        if set(mtk.keys()) != set(POSITIONS):
            dropped += 1
            continue
        ok = True
        for pos in POSITIONS:
            mm = mtk.get(pos) or {}
            if set(mm.keys()) != set(MODELS):
                ok = False
                break
            if any(not isinstance(mm[m], list) or len(mm[m]) < 8 for m in MODELS):
                ok = False
                break
        if not ok:
            dropped += 1  # M7 教训：不完整记录跳过，绝不按 0 命中计入
            drop_incomplete += 1
            continue
        records.append({"period": key, "actual": act, "mtk": mtk})
    print(f"[MSW] 去重后期数={len(records)} | 丢弃: 未开奖/缺actual={drop_no_actual} "
          f"不完整(占位/缺模型键)={drop_incomplete} 坏行={dropped - drop_no_actual - drop_incomplete}")
    return records, actuals


def main() -> int:
    records, _ = load()
    if len(records) < 20:
        print("[MSW] 样本不足 20 期，分析无意义")
        return 1
    n = len(records)
    half = n // 2

    # ---- 1) 每模型×位置：Top-8/3/1 命中 + split-half ----
    fam_a: list[tuple[tuple, float, int, int]] = []  # (key, p_two, k, n)
    table = {}
    for m in MODELS:
        for pi, pos in enumerate(POSITIONS):
            k8 = k3 = k1 = 0
            h1 = h2 = 0
            n1 = n2 = 0
            for idx, r in enumerate(records):
                seq = r["mtk"][pos][m][:8]
                a = r["actual"][pi]
                hit8 = 1 if a in seq else 0
                k8 += hit8
                k3 += 1 if a in seq[:3] else 0
                k1 += 1 if a == seq[0] else 0
                if idx < half:
                    h1 += hit8
                    n1 += 1
                else:
                    h2 += hit8
                    n2 += 1
            p8 = float(stats.binomtest(k8, n, REF["top8"]).pvalue)
            p3 = float(stats.binomtest(k3, n, REF["top3"]).pvalue)
            p1 = float(stats.binomtest(k1, n, REF["top1"]).pvalue)
            fam_a.append(((m, pos, "top8"), p8, k8, n))
            fam_a.append(((m, pos, "top3"), p3, k3, n))
            fam_a.append(((m, pos, "top1"), p1, k1, n))
            lo, hi = wilson(k8, n)
            table[(m, pos)] = {
                "top8": k8, "top8_rate": k8 / n, "top8_ci": [round(lo, 4), round(hi, 4)],
                "top3": k3, "top3_rate": k3 / n, "top1": k1, "top1_rate": k1 / n,
                "h1_rate": h1 / max(n1, 1), "h2_rate": h2 / max(n2, 1),
            }

    # ---- 2) 数字偏置：每(模型,位置) 10 个数字的入选频率 vs 0.8 ----
    fam_c: list[tuple[tuple, float, int, int]] = []
    digit_detail: dict[tuple, dict] = {}
    for m in MODELS:
        for pi, pos in enumerate(POSITIONS):
            incl = np.zeros(10)
            for r in records:
                seq = r["mtk"][pos][m][:8]
                for dg in seq:
                    incl[dg] += 1
            exp = 0.8 * n
            chi2 = float(np.sum((incl - exp) ** 2 / (exp * 0.2)))  # df=9 近似
            p_disp = float(stats.chi2.sf(chi2, 9))
            fam_c.append(((m, pos, "dispersion"), p_disp, int(incl.sum()), n))
            for dg in range(10):
                k = int(incl[dg])
                p_d = float(stats.binomtest(k, n, 0.8).pvalue)
                fam_c.append(((m, pos, f"digit{dg}"), p_d, k, n))
                digit_detail[(m, pos, dg)] = {"k": k, "rate": k / n, "p": p_d}

    # ---- 3) FDR（三族独立）----
    def apply_fdr(fam):
        keys = [f[0] for f in fam]
        qs = bh([f[1] for f in fam])
        return dict(zip(keys, qs)), dict(zip(keys, [(f[2], f[3]) for f in fam]))

    q_a, kn_a = apply_fdr(fam_a)
    q_c, kn_c = apply_fdr(fam_c)

    # ---- 4) 模型间重叠（Jaccard）与 churn ----
    jac = np.zeros((6, 6))
    churn = {}
    for mi, m in enumerate(MODELS):
        seqs = {pos: [set(r["mtk"][pos][m][:8]) for r in records] for pos in POSITIONS}
        for mj, m2 in enumerate(MODELS):
            vals = []
            for pos in POSITIONS:
                s2 = {pos: [set(r["mtk"][pos][m2][:8]) for r in records]}
                for a, b in zip(seqs[pos], s2[pos]):
                    vals.append(len(a & b) / len(a | b))
            jac[mi, mj] = float(np.mean(vals))
        ch = []
        for pos in POSITIONS:
            s = seqs[pos]
            ch.extend(len(a & b) / 8 for a, b in zip(s[:-1], s[1:]))
        churn[m] = float(np.mean(ch))

    # ---- 5) 汇总输出 ----
    strengths, weaknesses, neutral = [], [], []
    for (m, pos, metric), p in q_a.items():
        k, nn = kn_a[(m, pos, metric)]
        rate = k / nn
        if p < 0.05 and rate > REF[metric]:
            strengths.append((m, pos, metric, rate, p))
        elif p < 0.05 and rate < REF[metric]:
            weaknesses.append((m, pos, metric, rate, p))
        else:
            neutral.append((m, pos, metric))
    for (m, pos, tag), p in q_c.items():
        if tag == "dispersion":
            continue
        k, nn = kn_c[(m, pos, tag)]
        rate = k / nn
        if p < 0.05 and rate < 0.8:
            weaknesses.append((m, pos, f"{tag}_include", rate, p))
        elif p < 0.05 and rate > 0.8:
            strengths.append((m, pos, f"{tag}_include", rate, p))

    print(f"\n[MSW] 样本 {n} 期（前半 {half} / 后半 {n - half}）")
    hit_s = [x for x in strengths if not x[2].endswith("_include")]
    hit_w = [x for x in weaknesses if not x[2].endswith("_include")]
    bias_s = [x for x in strengths if x[2].endswith("_include")]
    bias_w = [x for x in weaknesses if x[2].endswith("_include")]
    print(f"  【hit-rate 族·强项】(FDR<0.05 且高于参照): {len(hit_s)} 项")
    for m, pos, metric, rate, p in hit_s:
        print(f"    + {m}/{pos}/{metric} = {rate:.3f} (q={p:.4f})")
    print(f"  【hit-rate 族·弱点】(FDR<0.05 且低于参照): {len(hit_w)} 项")
    for m, pos, metric, rate, p in hit_w:
        print(f"    - {m}/{pos}/{metric} = {rate:.3f} (q={p:.4f})")
    print(f"  【数字覆盖偏置·刻画用】显著排斥={len(bias_w)} 显著偏好={len(bias_s)}（非强弱，见 JSON）")
    print(f"  未检出可利用差异(hit-rate 族): {len([x for x in neutral if not x[2].endswith('_include')])} 项")
    print("  模型间平均 Jaccard（对角=自身=1）:")
    hdr = "          " + "  ".join(f"{m[:6]:>7}" for m in MODELS)
    print(hdr)
    for mi, m in enumerate(MODELS):
        row = "  ".join(f"{jac[mi, mj]:7.3f}" for mj in range(6))
        print(f"  {m[:8]:<9}{row}")
    print("  相邻期 churn（top-8 平均重合率）:")
    for m in MODELS:
        print(f"    {m:<13}{churn[m]:.3f}")

    out = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "n_periods": n,
        "records_source": str(RECORDS),
        "per_model_position": {
            f"{m}/{pos}": {**v, "q_top8": q_a[(m, pos, "top8")],
                            "q_top3": q_a[(m, pos, "top3")],
                            "q_top1": q_a[(m, pos, "top1")]}
            for (m, pos), v in table.items()
        },
        "digit_bias": {
            f"{m}/{pos}": {
                "chi2_df9": next(p for (mm, pp, tg), p in
                                 ((f[0], f[1]) for f in fam_c)
                                 if mm == m and pp == pos and tg == "dispersion"),
                "digits": {f"d{dg}": digit_detail[(m, pos, dg)] for dg in range(10)},
            }
            for m in MODELS for pos in POSITIONS
        },
        "jaccard": {f"{MODELS[i]}|{MODELS[j]}": round(float(jac[i, j]), 4)
                    for i in range(6) for j in range(6) if i < j},
        "churn": churn,
        "strengths": strengths,
        "weaknesses": weaknesses,
        "discipline": "观测口径：任何利用动作走 O-46 预注册管线；未检出=不提权不否决",
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "model-strength-weakness-2026-10-07.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(f"[MSW] 已写 {OUT_DIR / 'model-strength-weakness-2026-10-07.json'}")
    return 0


if __name__ == "__main__":
    sys_exit = __import__("sys").exit
    sys_exit(main())
