#!/usr/bin/env python3
"""技能可识别性报告（Skill Identifiability Report）—— 诚实评估的「分辨率」口径。

回答一个此前没人回答、但决定所有"更准/更强"结论成立与否的问题：

    **以本仓库现有样本量，多小的命中率提升才可能被证据支持？**

做法（全部可复核，无随机数）：
1. 用 ``data/raw/pl5_history.txt`` 的真实期数作为 n（开奖样本）;
2. 对 Top-1（p0=0.1）、Top-3（p0=0.3）、逐位齐中（p0=0.8）三种口径，
   分别给出精确二项 MDE、正态近似 MDE、以及 δ=0.5/1/2/5pp 所需期数;
3. 读 ``results/skill_benchmark/skill_benchmark.json``（若存在），把每个模型
   的 Top-1 命中率当成一条"宣称"，用 ``classify_claim`` 判三态：
   SIGNIFICANT_UP / UNDERPOWERED / INDISTINGUISHABLE / SIGNIFICANT_DOWN；
4. 给出 5 位置 × 6 模型的多重检验税，以及 SPRT 相对固定 n 的样本节省。

用法::

    python scripts/analysis/skill_identifiability.py
    python scripts/analysis/skill_identifiability.py --out deliverables/skill_identifiability_20261224

产物：``<out>/skill_identifiability.{json,md}``。默认 out = results/skill_identifiability
（results/ 已 gitignore；需要入库的证据请显式传 --out）。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation import skill_identifiability as sib  # noqa: E402

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
MODELS = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
P0_TOP1 = 0.1
P0_TOP3 = 0.3
# 逐位置命中（每位给 top-8 覆盖，命中率基线 0.8）——与 monthly_scorecard 的主判据同口径
P0_POS_HIT = 0.8


def count_history() -> int:
    p = ROOT / "data" / "raw" / "pl5_history.txt"
    if not p.exists():
        return 0
    n = 0
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split()
        if len(parts) >= 7 and parts[0].isdigit():
            n += 1
    return n


def load_benchmark() -> dict:
    p = ROOT / "results" / "skill_benchmark" / "skill_benchmark.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def classify_benchmark(bench: dict) -> list[dict]:
    """把 benchmark 的逐模型命中率转成三态判定（只看样本外 walk-forward 段）。"""
    rows: list[dict] = []
    for scope, table in (("oof_walkforward", bench.get("oof_walkforward") or {}),):
        if not isinstance(table, dict):
            continue
        for name, entry in table.items():
            if not isinstance(entry, dict):
                continue
            n = int(entry.get("n") or 0)
            if n <= 0:
                continue
            for metric, p0 in (("top1", P0_TOP1), ("top3", P0_TOP3)):
                rate = entry.get(metric)
                if rate is None:
                    continue
                hits = int(round(float(rate) * n))
                verdict = sib.classify_claim(hits, n, p0)
                rows.append({"scope": scope, "model": name, "metric": metric, **verdict})
    return rows


def build_report(n: int, bench_rows: list[dict]) -> dict:
    table = sib.identifiability_table(n, p0_list=(P0_TOP1, P0_TOP3, P0_POS_HIT))
    sprt_demo = {
        "delta": 0.01,
        "p0": P0_TOP1,
        **sib.sprt_expected_n(P0_TOP1, P0_TOP1 + 0.01),
    }
    sprt_demo["n_fixed"] = sib.n_required_normal(0.01, P0_TOP1, two_sided=False)
    sprt_demo["sample_saving_vs_fixed"] = 1.0 - sprt_demo["e_n_h1"] / max(
        sprt_demo["n_fixed"], 1.0
    )
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "sample_n": int(n),
        "alpha": 0.05,
        "power": 0.8,
        "table": table,
        "multiple_testing": {
            "hypotheses": len(POSITIONS) * len(MODELS),
            "tax_m30": sib.multiple_testing_tax(len(POSITIONS) * len(MODELS)),
            "tax_m5": sib.multiple_testing_tax(len(POSITIONS)),
        },
        "sprt": sprt_demo,
        "benchmark_claims": bench_rows,
        "notes": [
            "MDE = 最小可检出效应（绝对命中率差）；低于它的差异不可识别，不得当作证据。",
            "判定口径一律用精确二项（mde_exact / classify_claim）；正态近似只做设计估算。",
            "Stein 下界给出任何检验都绕不过的样本量量级，用于否决『再多跑几期就能证明』的乐观预期。",
        ],
    }


def render_md(rep: dict) -> str:
    n = rep["sample_n"]
    lines = [
        "# PL5 预测技能可识别性报告",
        "",
        f"> 生成时间：{rep['generated_at']}　样本量 n = **{n}** 期（α=0.05，power=0.80）",
        "> 结论口径：低于 MDE 的命中率差异**不可识别**，不得作为『策略有效』的证据。",
        "",
        "## 1. 当前分辨率（MDE）",
        "",
        "| 口径 | 基线 p0 | 精确 MDE | 相对基线 | δ=1pp 所需期数 | δ=2pp | δ=5pp |",
        "|---|---|---|---|---|---|---|",
    ]
    label = {0.1: "Top-1 命中", 0.3: "Top-3 命中", 0.8: "逐位置命中（top-8 覆盖）"}
    for row in rep["table"]:
        p0 = row["p0"]
        need = row.get("required_n") or {}
        def _n(k):
            v = (need.get(k) or {}).get("n_normal")
            return f"{int(v)}" if v else "—"
        mde = row.get("mde_exact")
        lines.append(
            f"| {label.get(p0, p0)} | {p0:.1f} | "
            f"{('%.2f pp' % (mde * 100)) if mde is not None and not math.isnan(mde) else '—'} | "
            f"{('%.1f%%' % (mde / p0 * 100)) if mde is not None and not math.isnan(mde) else '—'} | "
            f"{_n('delta_0.01')} | {_n('delta_0.02')} | {_n('delta_0.05')} |"
        )
    mt = rep["multiple_testing"]
    sp = rep["sprt"]
    lines += [
        "",
        "## 2. 多重检验税",
        "",
        f"- 同批比较 **{mt['hypotheses']}** 个假设（5 位置 × 6 模型）：样本量需求 × **{mt['tax_m30']:.2f}**",
        f"- 只比 5 个位置：× **{mt['tax_m5']:.2f}**",
        "",
        "## 3. 序贯检验（SPRT）的样本节省",
        "",
        f"- 检验 Top-1 提升 {sp['delta'] * 100:.1f}pp（p0={sp['p0']}）：固定 n 需 **{int(sp['n_fixed'])}** 期，",
        f"  序贯 ASN(H1) ≈ **{sp['e_n_h1']:.0f}** 期，节省 **{sp['sample_saving_vs_fixed'] * 100:.0f}%**",
        f"- 边界：log_A={sp['log_A']:.3f}（接受 H1）/ log_B={sp['log_B']:.3f}（接受 H0）",
        "",
        "## 4. 样本外基准的三态判定",
        "",
    ]
    if rep["benchmark_claims"]:
        lines += [
            "| 模型 | 指标 | n | 观测命中 | 基线 | MDE | p 值 | 判定 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in rep["benchmark_claims"]:
            mde = r.get("mde_exact")
            lines.append(
                f"| {r['model']} | {r['metric']} | {r['n']} | "
                f"{r['p_hat'] * 100:.2f}% | {r['p0'] * 100:.0f}% | "
                f"{('%.2f pp' % (mde * 100)) if mde else '—'} | "
                f"{r['p_value']:.4g} | **{r['verdict']}** |"
            )
    else:
        lines.append("_未找到 results/skill_benchmark/skill_benchmark.json；先跑 scripts/analysis/skill_benchmark.py_")
    lines += [
        "",
        "## 5. 口径边界",
        "",
        *[f"- {x}" for x in rep["notes"]],
        "",
        "## 6. 复现",
        "",
        "```bash",
        "python -m pytest tests/unit/test_skill_identifiability.py -q   # 数学验证（含 SPRT 蒙特卡洛）",
        "python scripts/analysis/skill_benchmark.py                     # 样本外基准",
        "python scripts/analysis/skill_identifiability.py               # 本报告",
        "```",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="预测技能可识别性报告")
    ap.add_argument("--out", default="results/skill_identifiability", help="输出目录")
    ap.add_argument("--n", type=int, default=0, help="覆盖样本量（默认取开奖期数）")
    args = ap.parse_args(argv)

    n = args.n or count_history()
    if n <= 0:
        print("ERROR: 无法确定样本量（data/raw/pl5_history.txt 缺失或无有效行）", file=sys.stderr)
        return 2

    rep = build_report(n, classify_benchmark(load_benchmark()))
    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    (out / "skill_identifiability.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "skill_identifiability.md").write_text(render_md(rep), encoding="utf-8")

    for row in rep["table"]:
        mde = row.get("mde_exact") or float("nan")
        print(f"p0={row['p0']}: n={n} MDE_exact={mde * 100:.2f}pp")
    print(f"多重检验税(m=30): x{rep['multiple_testing']['tax_m30']:.2f}")
    print(f"SPRT 样本节省: {rep['sprt']['sample_saving_vs_fixed'] * 100:.0f}%")
    print(f"判定: {len(rep['benchmark_claims'])} 条基准宣称")
    print(f"报告：{out / 'skill_identifiability.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
