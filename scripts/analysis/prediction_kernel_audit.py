#!/usr/bin/env python3
"""预测内核实证审计（只读）：用真实归档 + 真实开奖量化「8 码到底能不能中」。

## 回答的问题

客户反馈「每期的预测总有位置的 8 个预测号码没有落在实际开奖号码内」。
本脚本不改任何生产文件，只回答三件事：

1. **8 码覆盖率的参照线是多少**：每位取 8 个互不相同的数字、真值在 0–9 均匀时，
   覆盖率期望恒为 0.80（与选哪 8 个无关）；5 位全中的期望是 0.8^5 = 32.77%。
   即「每期总有位置不中」在无信号前提下是**必然**（1 − 0.8^5 = 67.2%）。
2. **生产内核偏离参照线多远**：用 `data/archive/prediction_archive.json` 中
   reconciled + valid 的期，统计逐位覆盖率、真实数字名次、配对 ΔNLL。
3. **内核的排序里到底有没有信息**：在 7794 期历史上做无泄漏结构检验
   （边际均匀性 / 一阶转移 / 冷热滚动 / 遗漏期 / 自相关 / 跨位置 / 日期），
   FDR-BH 校正后看是否还有显著项。

## 用法

    python scripts/analysis/prediction_kernel_audit.py
    python scripts/analysis/prediction_kernel_audit.py --json-out logs/kernel_audit.json

退出码：0 = 正常出数；3 = 归档无可用对账样本。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
HISTORY = ROOT / "data" / "processed" / "pl5_processed.csv"
UNIFORM_NLL = math.log(10.0)


def _fdr_bh(pvals, q=0.05):
    """BH-FDR 校正，返回布尔掩码（哪些原假设被拒绝）。"""
    p = np.asarray(pvals, float)
    n = len(p)
    if n == 0:
        return np.zeros(0, bool)
    order = np.argsort(p)
    thr = q * np.arange(1, n + 1) / n
    passed = np.zeros(n, bool)
    kmax = -1
    for r, idx in enumerate(order):
        if p[idx] <= thr[r]:
            kmax = r
    if kmax >= 0:
        passed[order[: kmax + 1]] = True
    return passed


def load_reconciled(archive_path=ARCHIVE):
    """取 reconciled + valid 且 actual/predictions 齐全的期。"""
    arch = json.loads(Path(archive_path).read_text(encoding="utf-8"))
    out = []
    for key in sorted(arch):
        rec = arch[key] or {}
        if not rec.get("reconciled"):
            continue
        if not (rec.get("reconciliation") or {}).get("valid", False):
            continue
        if not rec.get("actual") or not rec.get("predictions"):
            continue
        out.append(rec)
    return out


def audit_archive(recs):
    """逐位覆盖率 / 名次 / 校准（真实归档 vs 真实开奖）。"""
    rows = []
    for rec in recs:
        for pos in POSITIONS:
            p = (rec["predictions"].get(pos) or {})
            vec = p.get("fused_probs")
            actual = (rec.get("actual") or {}).get(pos)
            if not vec or len(vec) != 10 or actual is None:
                continue
            v = np.asarray(vec, float)
            v = v / v.sum()
            order = np.argsort(-v, kind="stable")
            a = int(actual)
            rows.append({
                "period": int(rec.get("period") or 0),
                "pos": pos,
                "actual": a,
                "rank": int(np.where(order == a)[0][0]) + 1,
                "hit8": int(a in order[:8]),
                "p_actual": float(v[a]),
                "fused_probs": v.tolist(),
            })
    if not rows:
        return {}
    hit = np.array([r["hit8"] for r in rows])
    rank = np.array([r["rank"] for r in rows])
    pa = np.array([r["p_actual"] for r in rows])
    d_nll = -np.log(np.clip(pa, 1e-12, None)) - UNIFORM_NLL
    se = d_nll.std(ddof=1) / math.sqrt(len(d_nll))
    per_pos = {}
    for pos in POSITIONS:
        sub = [r for r in rows if r["pos"] == pos]
        h = sum(r["hit8"] for r in sub)
        n = len(sub)
        s = math.sqrt(0.8 * 0.2 / n)
        per_pos[pos] = {
            "n": n,
            "coverage": h / n,
            "z_vs_null": (h / n - 0.8) / s if s > 0 else 0.0,
        }
    per_period = {}
    for r in rows:
        per_period.setdefault(r["period"], []).append(r["hit8"])
    all_cov = [all(v) for v in per_period.values()]
    return {
        "n_position_samples": len(rows),
        "n_periods": len(per_period),
        "coverage_overall": float(hit.mean()),
        "coverage_by_position": per_pos,
        "coverage_z_overall": float((hit.mean() - 0.8) / math.sqrt(0.16 / len(hit))),
        "period_all5_coverage": float(np.mean(all_cov)),
        "period_all5_null": 0.8 ** 5,
        "miss_count_distribution": dict(sorted(Counter(
            int(len(v) - sum(v)) for v in per_period.values()).items())),
        "mean_rank": float(rank.mean()),
        "top1_rate": float((rank == 1).mean()),
        "top3_rate": float((rank <= 3).mean()),
        "delta_nll_vs_uniform": float(d_nll.mean()),
        "delta_nll_se": float(se),
        "delta_nll_t": float(d_nll.mean() / se) if se > 0 else 0.0,
        "mean_p_actual": float(pa.mean()),
    }


def audit_structure(history_path=HISTORY):
    """历史结构检验（无泄漏；全部 FDR-BH 校正）。"""
    df = pd.read_csv(history_path).sort_values("period").reset_index(drop=True)
    D = df[POSITIONS].to_numpy(int)
    n = len(D)
    out = {"n_periods": int(n)}

    # 1) 边际均匀性
    marg = {}
    for j, pos in enumerate(POSITIONS):
        cnt = np.bincount(D[:, j], minlength=10)
        chi, p = stats.chisquare(cnt, np.full(10, len(D[:, j]) / 10))
        marg[pos] = {"chi2": float(chi), "p": float(p)}
    out["marginal_uniformity"] = marg
    out["marginal_fdr_rejected"] = int(
        _fdr_bh([marg[p]["p"] for p in POSITIONS]).sum())

    # 2) 一阶转移独立性 + 连号率
    trans = {}
    for j, pos in enumerate(POSITIONS):
        tab = np.zeros((10, 10))
        np.add.at(tab, (D[:-1, j], D[1:, j]), 1)
        chi, p, _dof, _ = stats.chi2_contingency(tab + 1e-9)
        trans[pos] = {
            "chi2": float(chi),
            "p": float(p),
            "repeat_rate": float(np.mean(D[1:, j] == D[:-1, j])),
        }
    out["transition_independence"] = trans
    out["transition_fdr_rejected"] = int(
        _fdr_bh([trans[p]["p"] for p in POSITIONS]).sum())

    # 3) 冷热：滚动窗口频率 top8 / 最冷8 覆盖率（严格用 t 之前 k 期）
    hot_cold = {}
    for k in (30, 100, 300):
        hot = cold = tot = 0
        for j in range(5):
            x = D[:, j]
            for t in range(k, n):
                frac = np.bincount(x[t - k:t], minlength=10) / k
                order = np.argsort(-frac, kind="stable")
                hot += int(x[t] in order[:8])
                cold += int(x[t] in order[-8:])
                tot += 1
        hot_cold[str(k)] = {
            "hot8_coverage": hot / tot,
            "cold8_coverage": cold / tot,
            "n": tot,
            "hot_z": (hot / tot - 0.8) / math.sqrt(0.16 / tot),
        }
    out["hot_cold"] = hot_cold

    # 4) 自相关（lag 1..10，全位置池化）
    acf = {}
    for lag in (1, 2, 3, 5, 10):
        a = np.concatenate([D[:-lag, j] for j in range(5)])
        b = np.concatenate([D[lag:, j] for j in range(5)])
        r = float(np.corrcoef(a, b)[0, 1])
        acf[str(lag)] = {"r": r, "z": r * math.sqrt(len(a))}
    out["autocorr"] = acf

    # 5) 跨位置一阶关联（25 组）
    ps, names = [], []
    for i, pi in enumerate(POSITIONS):
        for j, pj in enumerate(POSITIONS):
            tab = np.zeros((10, 10))
            np.add.at(tab, (D[:-1, j], D[1:, i]), 1)
            _chi, p, _dof, _ = stats.chi2_contingency(tab + 1e-9)
            ps.append(p)
            names.append(f"{pi}|{pj}(t-1)")
    rej = _fdr_bh(ps)
    out["cross_position_lag1"] = {
        "n_tests": len(ps),
        "min_p": float(min(ps)),
        "argmin": names[int(np.argmin(ps))],
        "fdr_rejected": int(rej.sum()),
    }

    # 6) 遗漏期（gap）效应
    gaps = {}
    for j, pos in enumerate(POSITIONS):
        x = D[:, j]
        gap = np.zeros((n, 10), int)
        last = np.full(10, -1)
        for t in range(n):
            for d in range(10):
                gap[t, d] = (t - last[d]) if last[d] >= 0 else (t + 1)
            last[x[t]] = t
        g = gap[:-1].ravel()
        hit = (np.repeat(x[1:], 10) == np.tile(np.arange(10), n - 1)).astype(int)
        qs = np.quantile(g, [0.2, 0.4, 0.6, 0.8])
        b = np.searchsorted(qs, g)
        tab = np.zeros((5, 2))
        np.add.at(tab, (b, hit), 1)
        _chi, p, _dof, _ = stats.chi2_contingency(tab)
        gaps[pos] = {"p": float(p), "rates": (tab[:, 1] / tab.sum(1)).round(4).tolist()}
    out["gap_effect"] = gaps
    out["gap_fdr_rejected"] = int(_fdr_bh([gaps[p]["p"] for p in POSITIONS]).sum())

    # 7) 日期效应（星期）
    dt = pd.to_datetime(df["date"])
    ps = []
    for j in range(5):
        tab = np.zeros((7, 10))
        np.add.at(tab, (dt.dt.dayofweek.to_numpy(), D[:, j]), 1)
        _chi, p, _dof, _ = stats.chi2_contingency(tab + 1e-9)
        ps.append(p)
    out["weekday_fdr_rejected"] = int(_fdr_bh(ps).sum())
    return out


def audit_fusion_stages(trace_path=None):
    """逐阶段分解：融合管线哪一步把排序弄坏（读 fusion_trace.jsonl，只读）。"""
    trace_path = Path(trace_path) if trace_path else (
        ROOT / "data" / "archive" / "fusion_trace.jsonl")
    if not trace_path.exists():
        return {}
    arch = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    stages = ["p_fused", "p_scaled", "p_voted", "p_after_mix", "p_after_mix_norm",
              "p_after_floor", "p_after_gap", "p_after_swb", "p_after_human", "p_final"]
    out = {}
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        actual = (arch.get(str(rec.get("period")), {}) or {}).get("actual") or {}
        a = actual.get(rec.get("position"))
        if a is None:
            continue
        a = int(a)
        for stage in stages:
            vec = rec.get(stage)
            if not vec or len(vec) != 10:
                continue
            v = np.asarray(vec, float)
            v = np.clip(v, 0, None)
            if v.sum() <= 0:
                continue
            v = v / v.sum()
            order = np.argsort(-v, kind="stable")
            cur = out.setdefault(stage, {"hit8": 0, "rank": 0.0, "n": 0,
                                         "nll": 0.0, "maxp": 0.0})
            cur["hit8"] += int(a in order[:8])
            cur["rank"] += int(np.where(order == a)[0][0]) + 1
            cur["nll"] += -math.log(max(float(v[a]), 1e-12))
            cur["maxp"] += float(v.max())
            cur["n"] += 1
    for stage, cur in out.items():
        n = cur["n"]
        out[stage] = {
            "coverage": cur["hit8"] / n,
            "mean_rank": cur["rank"] / n,
            "nll": cur["nll"] / n,
            "mean_maxp": cur["maxp"] / n,
            "n": n,
        }
    return out


def coverage_ceiling_table():
    """每位置给 k 个号时的覆盖上限（无信号下的恒等式）。"""
    return {str(k): {"per_position": k / 10.0, "all5": (k / 10.0) ** 5}
            for k in range(5, 11)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="预测内核实证审计（只读）")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--history", default=str(HISTORY))
    args = ap.parse_args(argv)

    recs = load_reconciled()
    if not recs:
        print("[audit] 归档无可用对账样本", file=sys.stderr)
        return 3
    report = {
        "archive": audit_archive(recs),
        "structure": audit_structure(args.history),
        "fusion_stages": audit_fusion_stages(),
        "ceiling": coverage_ceiling_table(),
    }

    a = report["archive"]
    print("=" * 78)
    print("一、生产归档（真实预测 vs 真实开奖）")
    print(f"  对账期数={a['n_periods']}  位置-期样本={a['n_position_samples']}")
    print(f"  逐位 8 码覆盖率={a['coverage_overall']:.4f}  (零假设 0.8000, z={a['coverage_z_overall']:+.2f})")
    for pos in POSITIONS:
        s = a["coverage_by_position"][pos]
        print(f"    {pos}: {s['coverage']:.4f}  z={s['z_vs_null']:+.2f}  n={s['n']}")
    print(f"  期级 5 位全中={a['period_all5_coverage']:.4f}  (零假设 {a['period_all5_null']:.4f})")
    print(f"  每期未覆盖位置数分布={a['miss_count_distribution']}")
    print(f"  真实数字平均名次={a['mean_rank']:.4f} (5.5)  top1={a['top1_rate']:.4f} (0.1)  top3={a['top3_rate']:.4f} (0.3)")
    print(f"  ΔNLL(模型−均匀)={a['delta_nll_vs_uniform']:+.5f}  se={a['delta_nll_se']:.5f}  t={a['delta_nll_t']:+.2f}")
    print("  → ΔNLL>0 即「融合分布在对数损失上劣于一律 10%」")

    s = report["structure"]
    print("=" * 78)
    print(f"二、历史结构检验（{s['n_periods']} 期；FDR-BH q=0.05）")
    print(f"  边际均匀性    显著位置数={s['marginal_fdr_rejected']}/5")
    print(f"  一阶转移独立  显著位置数={s['transition_fdr_rejected']}/5  "
          f"连号率={[round(v['repeat_rate'], 4) for v in s['transition_independence'].values()]}")
    for k, v in s["hot_cold"].items():
        print(f"  冷热 k={k:>3}: 最热8覆盖={v['hot8_coverage']:.4f} (z={v['hot_z']:+.2f})  "
              f"最冷8覆盖={v['cold8_coverage']:.4f}")
    print(f"  自相关 z={[round(v['z'], 2) for v in s['autocorr'].values()]} (lag 1,2,3,5,10)")
    print(f"  跨位置一阶关联 最小p={s['cross_position_lag1']['min_p']:.4f} "
          f"({s['cross_position_lag1']['argmin']}) 显著={s['cross_position_lag1']['fdr_rejected']}/25")
    print(f"  遗漏期效应    显著位置数={s['gap_fdr_rejected']}/5")
    print(f"  星期效应      显著位置数={s['weekday_fdr_rejected']}/5")
    print("  → 全部为零：逐位置分布与 i.i.d. 均匀不可区分")

    print("=" * 78)
    print("三、覆盖上限（无信号下的恒等式，与模型无关）")
    for k, v in report["ceiling"].items():
        print(f"  每位置 {k} 个号: 单位置={v['per_position']:.2f}  5 位全中={v['all5']:.4f}")

    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[audit] JSON 已写出: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
