#!/usr/bin/env python3
"""核查 W2 矩阵线性递推检验是否存在「平凡解/恒等递推」缺陷（只读 research 目录）。

三个必答问题：
A. 是否构造了「目标=预测子」的恒等项（即 i=0 的 A_0）？
B. 是否排除 k=0（y_t = b 常量模型）？
C. 恒等递推 A_1=I 是否被**默认接受**（而非作为候选被真正检验）？

方法：AST 读源码 + 构造性反证（造一个真恒等序列应相容；只改一个比特必须不相容）。
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import numpy as np

CODE = Path("/home/trae/pl5-archive/2026-12-29/research/radical_20261229/code")
sys.path.insert(0, str(CODE))

import w2_matrix_recurrence as W2  # noqa: E402

SRC = (CODE / "w2_matrix_recurrence.py").read_text(encoding="utf-8")
out: dict = {}


# ── A/B：静态核查 lag 循环上界与 k 取值 ──
def ast_lag_checks() -> dict:
    tree = ast.parse(SRC)
    lag_loops = []     # 形如 `for i in range(lo, hi)` 的滞后循环（含所在函数）
    k_loops = []       # main() 里 `for k in (<字面量>)`

    def visit(node, fn_name=None):
        for ch in ast.iter_child_nodes(node):
            name = fn_name
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = ch.name
            if isinstance(ch, ast.For) and isinstance(ch.target, ast.Name) \
                    and ch.target.id == "i" and isinstance(ch.iter, ast.Call) \
                    and getattr(ch.iter.func, "id", "") == "range" and ch.iter.args \
                    and isinstance(ch.iter.args[0], ast.Constant):
                lag_loops.append({"func": name, "line": ch.lineno,
                                  "lower": int(ch.iter.args[0].value)})
            if (isinstance(ch, ast.For) and isinstance(ch.target, ast.Name)
                    and ch.target.id == "k" and isinstance(ch.iter, ast.Tuple)):
                k_loops.append([e.value for e in ch.iter.elts
                                if isinstance(e, ast.Constant)])
            visit(ch, name)

    visit(tree)
    lowers = [x["lower"] for x in lag_loops]
    return {
        "lag_loops": lag_loops,
        "lag_loop_lower_bounds": sorted(set(lowers)),
        "min_lag": min(lowers) if lowers else None,
        "has_i0_identity_term": any(x == 0 for x in lowers),
        "k_values_tested": k_loops,
        "k0_excluded": all(0 not in ks for ks in k_loops) if k_loops else None,
    }


# ── C：构造性反证 ──
def constructive_checks() -> dict:
    d = 20
    n = 400
    # 1) 真恒等递推：y_t = y_{t-1}（即 A_1 = I, b = 0）
    y = np.zeros((n, d), dtype=np.uint8)
    y[0] = np.random.default_rng(0).integers(0, 2, size=d)
    y[1:] = y[0]
    M, rhs, unk = W2.gf2_build(y, 1, bias=True)
    r_id = W2.gf2_solve(M, rhs.copy())

    # 2) 恒等 + 单个比特翻转：必须不相容
    y2 = y.copy()
    y2[n // 2, 3] ^= 1
    M2, rhs2, _ = W2.gf2_build(y2, 1, bias=True)
    r_break = W2.gf2_solve(M2, rhs2.copy())

    # 3) 全零序列：y_t = b（A=0）确实相容——这是**真**递推，不是缺陷
    y3 = np.zeros((n, d), dtype=np.uint8)
    M3, rhs3, _ = W2.gf2_build(y3, 1, bias=True)
    r_zero = W2.gf2_solve(M3, rhs3.copy())

    # 4) iid 随机位：必须不相容（零解/恒等解都吸收不了）
    y4 = np.random.default_rng(7).integers(0, 2, size=(n, d)).astype(np.uint8)
    M4, rhs4, _ = W2.gf2_build(y4, 1, bias=True)
    r_iid = W2.gf2_solve(M4, rhs4.copy())

    # 5) 欠定性核查：未知量个数 vs 秩（满列秩 ⇒ 无自由参数方向可「凑」出解）
    n_unknowns = {f"k{k}": k * d * d + d for k in (1, 2, 3)}
    return {
        "true_identity_sequence": {k: r_id[k] for k in ("consistent", "violated_equations", "rank")},
        "identity_with_one_bit_flip": {
            k: r_break[k] for k in ("consistent", "violated_equations", "rank")},
        "all_zero_sequence": {k: r_zero[k] for k in ("consistent", "violated_equations", "rank")},
        "iid_random_bits": {k: r_iid[k] for k in ("consistent", "violated_equations", "rank")},
        "n_unknowns_by_k": n_unknowns,
        "shape": {"rows": r_iid["rows"], "unknowns_k1": n_unknowns["k1"]},
        "equations_per_unknown_k1": round(r_iid["rows"] / n_unknowns["k1"], 1),
    }


# ── D：真实数据上秩与未知量的关系（用归档结果）──
def archived_rank_evidence() -> dict:
    p = Path("/home/trae/pl5-archive/2026-12-29/research/radical_20261229/results/"
             "w2_matrix_recurrence.json")
    d = json.loads(p.read_text(encoding="utf-8"))
    rows = []
    for gf, dd in (("gf2", 20), ("gf5", 10)):
        for key, v in d[gf].items():
            k = int(key[1:])
            need = k * dd * dd + dd
            rows.append({
                "family": gf, "k": k, "rank": v["rank"], "unknowns": need,
                "full_column_rank": v["rank"] >= need,
                "rows": v["rows"], "violated": v["violated_equations"],
                "consistent": v["consistent"],
                "z_vs_iid": round(v["z_vs_iid"], 2),
            })
    ctrl = {k: {"consistent": v.get("consistent"),
                "violated": v.get("violated_equations"),
                "z": round(v.get("z_vs_iid", 0.0), 2)}
            for k, v in d["controls"].items() if isinstance(v, dict)}
    return {"per_k": rows, "controls": ctrl}


out["A_B_static"] = ast_lag_checks()
out["C_constructive"] = constructive_checks()
out["D_archived"] = archived_rank_evidence()
out["verdict"] = {
    "has_target_equals_predictor_defect": out["A_B_static"]["has_i0_identity_term"],
    "k0_excluded": out["A_B_static"]["k0_excluded"],
    "identity_is_tested_not_assumed": (
        out["C_constructive"]["true_identity_sequence"]["consistent"] is True
        and out["C_constructive"]["identity_with_one_bit_flip"]["consistent"] is False),
    "random_data_not_absorbed": out["C_constructive"]["iid_random_bits"]["consistent"] is False,
}
print(json.dumps(out, ensure_ascii=False, indent=2))
Path("/tmp/metrics_eve/w2_trivial_solution_audit.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
