#!/usr/bin/env python
"""V1: legacy 等价性 —— 把 HEAD 版 signal_gate.py 加载为独立 module 逐字段比对。

用法:
  PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      deliverables/engineering-assurance/qa_gate_max/v1_legacy_equiv.py

判据: 对真实数据 + 5 组合成数据（含 NO_DATA），下列字段逐字段相同：
  verdict / fdr_edge / perm.p_perm / perm.perm_passed / best_cell.* /
  coverage / flagged_hit_rate / n_cells / n_periods
另外校验新实现自洽: new.edge_detected == (fdr_edge and perm_passed)，
以及 run_signal_gate_evaluation(legacy) 与 evaluate_signal_gate(legacy) 一致。
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.core.adaptive import signal_gate as new_sg  # noqa: E402
from src.core.evaluation.walkforward_evaluator import POSITIONS  # noqa: E402

OLD_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_old_signal_gate_head.py")
COMPARE_FIELDS = [
    "verdict",
    "fdr_edge",
    "coverage",
    "flagged_hit_rate",
    "n_cells",
    "n_periods",
]
COMPARE_BEST_CELL = [
    "position",
    "threshold",
    "n",
    "k",
    "rate",
    "baseline",
    "p",
    "adj_p",
]


def extract_head_module() -> str:
    """把 HEAD 版模块导出到本地文件（只读 git，不改工作区）。"""
    src = subprocess.run(
        ["git", "show", "HEAD:src/core/adaptive/signal_gate.py"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout
    with open(OLD_PATH, "wb") as fh:
        fh.write(src)
    return OLD_PATH


def load_old_module():
    """以独立 module 名加载 HEAD 版（其 import 全是绝对导入，无需相对导入注入）。"""
    spec = importlib.util.spec_from_file_location("old_signal_gate_head", OLD_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["old_signal_gate_head"] = mod
    spec.loader.exec_module(mod)
    return mod


def synth(n: int, seed: int, shift: dict[str, float] | None = None, n_pos: int = 5):
    """合成 pairs：score 与 hit 独立；shift 给指定位置加命中率偏移。"""
    rng = np.random.default_rng(seed)
    shift = shift or {}
    poss = list(POSITIONS)[:n_pos]
    s = rng.beta(2.0, 12.0, size=n)
    hits = {p: (rng.random(n) < (0.8 + shift.get(p, 0.0))).astype(int) for p in poss}
    return [(2026000 + i, float(s[i]), {p: int(hits[p][i]) for p in poss}) for i in range(n)]


def synth_score_dep(n: int, seed: int, hi: float = 0.95, lo: float = 0.70):
    """合成「命中率依赖信号分」的数据：高分段 hi、低分段 lo。

    该 DGП 让 legacy 的 gate2（标签置换，检验子集 vs 整体）**可以**拒绝，
    用于覆盖 legacy 判定为 EDGE_DETECTED 的分支。
    """
    rng = np.random.default_rng(seed)
    poss = list(POSITIONS)
    s = rng.beta(2.0, 12.0, size=n)
    tau = float(np.quantile(s, 0.70))
    probs = np.where(s >= tau, hi, lo)
    hits = {p: (rng.random(n) < probs).astype(int) for p in poss}
    return [(2026000 + i, float(s[i]), {p: int(hits[p][i]) for p in poss}) for i in range(n)]


def compare(tag: str, pairs, old_mod, new_sg, **kw) -> dict:
    """跑两版并逐字段比对。"""
    o = old_mod.run_signal_gate_evaluation(pairs, **kw)
    n = new_sg.evaluate_signal_gate(pairs, gate_mode="legacy", **kw)
    diffs = []
    for f in COMPARE_FIELDS:
        if o.get(f) != n.get(f):
            diffs.append(f"{f}: old={o.get(f)!r} new={n.get(f)!r}")
    for f in ("p_perm", "perm_passed"):
        ov = (o.get("perm") or {}).get(f)
        nv = (n.get("perm") or {}).get(f)
        if ov != nv:
            diffs.append(f"perm.{f}: old={ov!r} new={nv!r}")
    ob, nb = o.get("best_cell"), n.get("best_cell")
    if (ob is None) != (nb is None):
        diffs.append(f"best_cell: old={ob!r} new={nb!r}")
    elif ob is not None:
        for f in COMPARE_BEST_CELL:
            if ob.get(f) != nb.get(f):
                diffs.append(f"best_cell.{f}: old={ob.get(f)!r} new={nb.get(f)!r}")
    # 自洽: 新实现 legacy 的 edge_detected 必须等于 fdr_edge ∧ perm_passed
    expect_edge = bool(n["fdr_edge"] and n["perm"]["perm_passed"])
    if bool(n["edge_detected"]) != expect_edge:
        diffs.append(f"edge_detected: new={n['edge_detected']!r} expect={expect_edge!r}")
    # run_signal_gate_evaluation 包装层必须与纯计算内核一致
    w = new_sg.run_signal_gate_evaluation(pairs, gate_mode="legacy", **kw)
    if w != n:
        only = {k: (w.get(k), n.get(k)) for k in set(w) | set(n) if w.get(k) != n.get(k)}
        diffs.append(f"run_signal_gate_evaluation 与 evaluate_signal_gate 不一致: {only!r}")
    return {
        "case": tag,
        "verdict": o.get("verdict"),
        "fdr_edge": o.get("fdr_edge"),
        "p_perm": (o.get("perm") or {}).get("p_perm"),
        "perm_passed": (o.get("perm") or {}).get("perm_passed"),
        "n_cells": o.get("n_cells"),
        "n_periods": o.get("n_periods"),
        "coverage": round(o.get("coverage") or 0.0, 6),
        "flagged_hit_rate": o.get("flagged_hit_rate"),
        "best_pos": (ob or {}).get("position"),
        "best_tau": (ob or {}).get("threshold"),
        "diffs": diffs,
        "PASS": not diffs,
    }


def main() -> int:
    """跑真实数据 + 合成场景，打印 markdown 表。"""
    extract_head_module()
    old = load_old_module()
    print(f"# V1 legacy 等价性（HEAD 模块版本 = {len(open(OLD_PATH).readlines())} 行）\n")

    cases: list[tuple[str, list, dict]] = []
    real = new_sg.build_historical_pairs()
    cases.append(("真实数据 build_historical_pairs() n=207", real, {}))
    # 合成：命中率≈0.8 无信号
    cases.append(("合成 n=207 H0（hit~0.8, score 独立）", synth(207, 11), {}))
    # 合成：植入 10pp 到 wan（应出 EDGE）
    cases.append(("合成 n=400 植入 wan +10pp", synth(400, 12, {"wan": 0.10}), {}))
    # 合成：min_n 放宽 → 更多格
    cases.append(("合成 n=400 min_n=20", synth(400, 13, {"qian": 0.06}), {"min_n": 20}))
    # 合成：无分位网格可用 → 走回退分位网格
    cases.append(("合成 n=300 grid=[0.6~0.95] 触发分位回退", synth(300, 14), {
        "threshold_grid": [0.60, 0.70, 0.80, 0.90, 0.95],
    }))
    # NO_DATA：n 太小，全被 min_n 过滤
    cases.append(("NO_DATA n=30（min_n=50 全过滤）", synth(30, 15), {}))
    # NO_DATA：pairs 为空
    cases.append(("NO_DATA pairs=[] 空输入", [], {}))
    # alpha 收紧
    cases.append(("合成 n=207 alpha=0.01", synth(207, 16), {"alpha": 0.01}))
    # 强效应：整位置均匀偏移 ⇒ legacy 的 gate2（标签置换）结构性看不到该效应
    cases.append(("合成 n=800 整位置 wan +15pp（仅 gate1 可拒）", synth(800, 17, {"wan": 0.15}), {}))
    # score 依赖效应 ⇒ 双门都能拒，legacy 应出 EDGE_DETECTED（比对 EDGE 分支）
    cases.append(("合成 n=500 score 依赖效应（应出 EDGE_DETECTED）", synth_score_dep(500, 18), {}))
    # 同样的 score 依赖数据但噪声更大
    cases.append(("合成 n=200 score 依赖效应（弱）", synth_score_dep(200, 19, hi=0.92, lo=0.75), {}))

    rows = [compare(tag, p, old, new_sg, **kw) for tag, p, kw in cases]
    print("| # | 场景 | verdict | fdr_edge | p_perm | perm_passed | n_cells | n_periods | coverage | best_cell | 差异数 | 结论 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        bc = f"{r['best_pos']}@{r['best_tau']}" if r["best_pos"] else "None"
        print(
            f"| {i} | {r['case']} | {r['verdict']} | {r['fdr_edge']} | "
            f"{r['p_perm']} | {r['perm_passed']} | {r['n_cells']} | {r['n_periods']} | "
            f"{r['coverage']:.4f} | {bc} | {len(r['diffs'])} | "
            f"{'PASS' if r['PASS'] else 'FAIL'} |"
        )
    bad = [r for r in rows if not r["PASS"]]
    print()
    if bad:
        print("## 差异明细\n")
        for r in bad:
            print(f"### {r['case']}")
            for d in r["diffs"]:
                print(f"- {d}")
    print(f"\n**V1 结论: {'PASS' if not bad else 'FAIL'}** —— "
          f"{len(rows) - len(bad)}/{len(rows)} 场景逐字段相同")
    with open(os.path.join(os.path.dirname(OLD_PATH), "v1_result.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1, default=str)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
