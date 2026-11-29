# -*- coding: utf-8 -*-
"""逐模型推理策略强项审计（只读，不改生产预测链）。

问题（客户 2026-10-24 提出）
    6 个基模型（stacking/hmm/copula/bsts/mamba/itransformer）目前共用同一套全局
    融合权重、同一套输出口径。「为每个模型找到各自模型的推理策略强项」=
    对每个模型分别判定：它的概率输出该**原样使用**，还是该先做温度校准 / 向均匀
    收缩 / 只保序均匀化 —— 哪一种在**样本外**最优。

为什么不能"找最准的模型"
    开奖序列与 i.i.d. 不可区分（未拒绝，工作假设）：Top-8 覆盖 ≡ 0.80 是该假设下的
    推论，任何"哪个模型更准"的检验在 H0 下拒绝率恒 = α。因此本审计**不做命中率选优**（那是 α 假阳温床），
    只度量三类**有信息量**的量：
      · 校准（NLL / Brier vs 均匀红线 ln10=2.3026 / 0.9000）
      · 名次（mean rank，均匀基准 5.5）
      · 锐度（mean max p，均匀基准 0.1）
    「强项」在本审计里的定义 = 该模型用自己的最优推理策略后，上述指标在样本外
    的改善幅度与稳定性。

方法（对齐 iid-gain-test-trap 纪律）
    1. 策略族（每个模型各自拟合，参数在**训练窗**内选，绝不用测试窗）
         as_is        原样
         temperature  p ∝ p**(1/T)，T 由训练窗 NLL 最小化
         shrink       p' = (1-λ)p + λ/10，λ 由训练窗 NLL 最小化
         rank_unif    只保留名次：p'_r = (10-r)/55（保序、固定锐度、零参数）
         blend_half   λ=0.5 固定收缩（对照锚）
    2. walk-forward 单切分：按**期号**排序，前 50% 训练窗，后 50% 样本外窗。
    3. 显著性：逐期 NLL 配对置换检验（optimization_gate.paired_permutation_test）
       + BH-FDR(q=0.05)，族 = 全部 (模型 × 候选策略)。
    4. 强制双报：表观（训练窗）与样本外两套数字并列，以样本外为准；
       并打印 M=候选策略数 的极值选择偏差膨胀（E[max of M]·se）。
    5. 过门处置预案预写（见 SCRIPT DOC / 报告）：① Bonferroni 复核 ② 数据完整性
       断言 ③ 过拟合检查 ④ i.i.d. 前提漂移检验 —— 任一步命中即止。

输出
    logs/model_inference_strength.json   结构化结果（含 applied=false）
    results/model_inference_strength.md  人读报告

⛔ 本脚本只读 data/archive/raw_model_scores.jsonl 与 data/processed/pl5_processed.csv，
   不写 models/、不碰 config/、不改任何预测路径。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation.optimization_gate import bh_fdr, paired_permutation_test  # noqa: E402
from src.core.evaluation.weight_set_evaluator import MODELS, _fuse, load_records  # noqa: E402
from src.core.models.base_model import N_DIGITS  # noqa: E402
from src.core.models.uniform_reference import UNIFORM_BRIER, UNIFORM_NLL  # noqa: E402

# 单一真源：均匀红线常量只在 uniform_reference.py 定义一次，此处只引用不重定义
UNIFORM = np.full(N_DIGITS, 1.0 / N_DIGITS, dtype=float)

OUT_JSON = ROOT / "logs" / "model_inference_strength.json"
OUT_MD = ROOT / "results" / "model_inference_strength.md"

# 候选策略（as_is 为基线，其余为候选）
CANDIDATES = ("temperature", "shrink", "rank_unif", "blend_half")
T_GRID = np.round(np.arange(0.30, 3.01, 0.05), 2)
LAM_GRID = np.round(np.arange(0.0, 1.001, 0.05), 2)


# ------------------------------------------------------------------ 策略算子


def _norm(p: np.ndarray) -> np.ndarray:
    p = np.clip(np.asarray(p, dtype=float), 1e-12, None)
    s = p.sum()
    return p / s if s > 0 else UNIFORM.copy()


def apply_strategy(p: np.ndarray, name: str, param: float | None = None) -> np.ndarray:
    """把单个模型的 10 维概率按给定策略重标定。"""
    p = _norm(p)
    if name == "as_is":
        return p
    if name == "temperature":
        t = float(param if param else 1.0)
        return _norm(p ** (1.0 / max(t, 1e-3)))
    if name in ("shrink", "blend_half"):
        lam = 0.5 if name == "blend_half" else float(param if param is not None else 0.0)
        lam = float(np.clip(lam, 0.0, 1.0))
        return _norm((1.0 - lam) * p + lam * UNIFORM)
    if name == "rank_unif":
        # 只保序：名次 0..9 -> 权重 10..1（固定锐度，抹掉模型自带的虚假自信）
        order = np.argsort(-p)
        w = np.empty(N_DIGITS, dtype=float)
        for r, idx in enumerate(order):
            w[idx] = float(N_DIGITS - r)
        return _norm(w)
    raise ValueError(f"未知策略: {name}")


def fit_param(probas: list[np.ndarray], digits: list[int], name: str) -> float:
    """在训练窗内按 NLL 最小化拟合策略参数（绝不看测试窗）。"""
    if name == "temperature":
        grid = T_GRID
    elif name == "shrink":
        grid = LAM_GRID
    else:
        return float("nan")
    best_v, best_loss = float(grid[0]), float("inf")
    for v in grid:
        loss = 0.0
        for p, y in zip(probas, digits):
            q = apply_strategy(p, name, v)
            loss -= math.log(max(q[y], 1e-12))
        loss /= max(len(digits), 1)
        if loss < best_loss - 1e-12:
            best_loss, best_v = loss, float(v)
    return best_v


# ------------------------------------------------------------------ 指标


def metrics(probas: list[np.ndarray], digits: list[int]) -> dict[str, float]:
    n = len(digits)
    if n == 0:
        return {}
    nll = brier = rank = mx = hit1 = hit8 = 0.0
    for p, y in zip(probas, digits):
        p = _norm(p)
        nll -= math.log(max(p[y], 1e-12))
        oh = np.zeros(N_DIGITS)
        oh[y] = 1.0
        brier += float(np.sum((p - oh) ** 2))
        order = np.argsort(-p)
        r = int(np.nonzero(order == y)[0][0])
        rank += r + 1
        mx += float(p.max())
        hit1 += 1.0 if r == 0 else 0.0
        hit8 += 1.0 if r < 8 else 0.0
    return {
        "n": float(n),
        "nll": nll / n,
        "brier": brier / n,
        "mean_rank": rank / n,
        "mean_max_p": mx / n,
        "hit1": hit1 / n,
        "hit8": hit8 / n,
        "ece_top1": _ece(probas, digits),
    }


def _ece(probas: list[np.ndarray], digits: list[int], n_bins: int = 10) -> float:
    conf, hit = [], []
    for p, y in zip(probas, digits):
        p = _norm(p)
        conf.append(float(p.max()))
        hit.append(1.0 if int(np.argmax(p)) == int(y) else 0.0)
    if not conf:
        return 0.0
    conf = np.asarray(conf)
    hit = np.asarray(hit)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    idx = np.clip(np.digitize(conf, edges) - 1, 0, n_bins - 1)
    tot = len(idx)
    ece = 0.0
    for b in range(n_bins):
        m = idx == b
        if not m.any():
            continue
        ece += (m.sum() / tot) * abs(hit[m].mean() - conf[m].mean())
    return float(ece)


def period_nll(probas: list[np.ndarray], digits: list[int], periods: list[str]) -> list[float]:
    """按期聚合 NLL（配对置换的单位是「期」）。"""
    bucket: dict[str, list[float]] = {}
    for p, y, per in zip(probas, digits, periods):
        bucket.setdefault(per, []).append(-math.log(max(_norm(p)[y], 1e-12)))
    return [float(np.mean(bucket[k])) for k in sorted(bucket)]


# ------------------------------------------------------------------ 主流程


def run(seed: int = 20261024, n_perm: int = 2000, q: float = 0.05) -> dict[str, Any]:
    records = load_records()
    if not records:
        raise RuntimeError("无对齐记录（raw_model_scores 与开奖未能对齐）")

    periods = sorted({r["period"] for r in records})
    if len(periods) < 20:
        raise RuntimeError(f"期数仅 {len(periods)}，不足以做 walk-forward")

    cut = periods[len(periods) // 2]
    train = [r for r in records if r["period"] < cut]
    test = [r for r in records if r["period"] >= cut]

    result: dict[str, Any] = {
        "schema": "model_inference_strength.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "data": {
            "n_records": len(records),
            "n_periods": len(periods),
            "period_range": [periods[0], periods[-1]],
            "split_period": cut,
            "n_train": len(train),
            "n_test": len(test),
            "n_train_periods": len({r["period"] for r in train}),
            "n_test_periods": len({r["period"] for r in test}),
        },
        "reference": {"uniform_nll": UNIFORM_NLL, "uniform_brier": UNIFORM_BRIER,
                      "uniform_mean_rank": 5.5, "uniform_mean_max_p": 0.1},
        "applied": False,
        "models": {},
        "tests": [],
    }

    # ---- 1. 每个模型 × 每条策略：训练窗拟合参数、双窗报数
    per_model: dict[str, dict[str, Any]] = {}
    for m in MODELS:
        per_model[m] = {}
        tr_p = [r["probas"][m] for r in train]
        tr_y = [r["digit"] for r in train]
        te_p = [r["probas"][m] for r in test]
        te_y = [r["digit"] for r in test]
        te_per = [r["period"] for r in test]

        for s in ("as_is",) + CANDIDATES:
            param = fit_param(tr_p, tr_y, s)
            tr_q = [apply_strategy(p, s, param) for p in tr_p]
            te_q = [apply_strategy(p, s, param) for p in te_p]
            per_model[m][s] = {
                "param": (None if (param is None or (isinstance(param, float) and math.isnan(param)))
                          else round(float(param), 4)),
                "train": metrics(tr_q, tr_y),
                "test": metrics(te_q, te_y),
                "test_period_nll": period_nll(te_q, te_y, te_per),
                "_test_arrays": te_q,
            }

    # ---- 2. 显著性：每模型各候选 vs as_is（样本外逐期 NLL 配对置换）
    pvals, keys = [], []
    for m in MODELS:
        base = per_model[m]["as_is"]["test_period_nll"]
        for s in CANDIDATES:
            cand = per_model[m][s]["test_period_nll"]
            perm = paired_permutation_test([-v for v in base], [-v for v in cand],
                                           n_perm=n_perm, seed=seed)
            keys.append((m, s))
            pvals.append(perm["p_value"])
            result["tests"].append({
                "model": m, "strategy": s,
                "delta_nll_oos": round(per_model[m][s]["test"]["nll"]
                                       - per_model[m]["as_is"]["test"]["nll"], 6),
                "perm_p": round(perm["p_value"], 6),
                "n_pairs": perm["n_pairs"],
            })
    rejects, qvals = bh_fdr(pvals, q=q) if pvals else ([], [])
    for row, rej, qv in zip(result["tests"], rejects, qvals):
        row["bh_q"] = round(qv, 6)
        row["bh_reject"] = bool(rej)

    # ---- 3. 每模型选「样本外 NLL 最小」的策略；同时记录是否过 BH 门
    se = math.sqrt(0.9 * 0.1 / max(result["data"]["n_test"], 1))  # 命中率型 se 仅供偏差对照
    e_max = {2: 0.56, 3: 0.85, 4: 1.03, 5: 1.27, 6: 1.54, 10: 1.87}.get(
        len(CANDIDATES) + 1, 1.03)
    for m in MODELS:
        rows = {s: per_model[m][s] for s in ("as_is",) + CANDIDATES}
        best = min(rows.items(), key=lambda kv: kv[1]["test"]["nll"])
        bh_pass = [r["strategy"] for r in result["tests"]
                   if r["model"] == m and r["bh_reject"] and r["delta_nll_oos"] < 0]
        result["models"][m] = {
            "as_is_test": {k: round(v, 6) for k, v in rows["as_is"]["test"].items()},
            "best_strategy": best[0],
            "best_param": best[1]["param"],
            "best_test": {k: round(v, 6) for k, v in best[1]["test"].items()},
            "best_train": {k: round(v, 6) for k, v in best[1]["train"].items()},
            "delta_nll_oos": round(best[1]["test"]["nll"] - rows["as_is"]["test"]["nll"], 6),
            "delta_brier_oos": round(best[1]["test"]["brier"] - rows["as_is"]["test"]["brier"], 6),
            "apparent_vs_oos_gap_nll": round(best[1]["train"]["nll"] - best[1]["test"]["nll"], 6),
            "bh_significant_improvements": bh_pass,
            "selection_bias_pp": round(100.0 * e_max * se, 2),
            "all": {s: {"param": rows[s]["param"],
                        "train_nll": round(rows[s]["train"]["nll"], 6),
                        "test_nll": round(rows[s]["test"]["nll"], 6),
                        "test_brier": round(rows[s]["test"]["brier"], 6),
                        "test_mean_rank": round(rows[s]["test"]["mean_rank"], 4),
                        "test_mean_max_p": round(rows[s]["test"]["mean_max_p"], 4)}
                    for s in ("as_is",) + CANDIDATES},
            "_test_arrays": None,
        }

    # ---- 4. 影子验证：逐模型最优策略重塑后的融合 vs 生产当前融合（样本外）
    prod_p, cal_p, ys, pers = [], [], [], []
    for r in test:
        w = r["weights"]
        prod_p.append(_fuse(r["probas"], w))
        calib = {}
        for m in MODELS:
            info = result["models"][m]
            calib[m] = apply_strategy(r["probas"][m], info["best_strategy"], info["best_param"])
        cal_p.append(_fuse(calib, w))
        ys.append(r["digit"])
        pers.append(r["period"])

    prod_m = metrics(prod_p, ys)
    cal_m = metrics(cal_p, ys)
    perm_f = paired_permutation_test(
        [-v for v in period_nll(prod_p, ys, pers)],
        [-v for v in period_nll(cal_p, ys, pers)],
        n_perm=n_perm, seed=seed,
    )
    # 对照：全员纯均匀（信息下界）
    uni_m = metrics([UNIFORM.copy() for _ in ys], ys)
    result["shadow_fusion_oos"] = {
        "production_current": {k: round(v, 6) for k, v in prod_m.items()},
        "per_model_calibrated": {k: round(v, 6) for k, v in cal_m.items()},
        "all_uniform": {k: round(v, 6) for k, v in uni_m.items()},
        "delta_nll_calibrated_vs_production": round(cal_m["nll"] - prod_m["nll"], 6),
        "delta_brier_calibrated_vs_production": round(cal_m["brier"] - prod_m["brier"], 6),
        "perm": {k: (round(v, 6) if isinstance(v, float) else v) for k, v in perm_f.items()},
    }

    # ---- 5. 结论（证据型措辞）
    sig = [(r["model"], r["strategy"], r["delta_nll_oos"], r["bh_q"])
           for r in result["tests"] if r["bh_reject"] and r["delta_nll_oos"] < 0]
    beat_uni = cal_m["nll"] < UNIFORM_NLL - 1e-9 and cal_m["brier"] < UNIFORM_BRIER - 1e-9
    result["conclusion"] = {
        "n_models_with_bh_significant_gain": len({m for m, _s, _d, _q in sig}),
        "significant_pairs": [{"model": m, "strategy": s, "delta_nll": d, "bh_q": qv}
                              for m, s, d, qv in sig],
        "calibrated_fusion_beats_uniform": bool(beat_uni),
        "nll_gap_to_uniform": round(cal_m["nll"] - UNIFORM_NLL, 6),
        "statement": (
            "逐模型校准后融合仍未越过均匀红线（NLL/Brier ≥ 均匀）⇒ 没有任何模型的"
            "「推理强项」具备可检出增益；按 i.i.d. 纪律，正确动作是保持推理口径不变，"
            "只保留可核查的择优记录。"
            if not beat_uni else
            "逐模型校准后融合越过了均匀红线，但单次过门须按预案四步排查"
            "（Bonferroni / 数据完整性 / 过拟合 / i.i.d. 前提漂移）后方可采信。"
        ),
        "applied": False,
    }

    # 清理不可序列化字段
    for m in MODELS:
        per_model[m] = {k: v for k, v in per_model[m].items() if k != "_test_arrays"}

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_md(result)
    return result


def _write_md(r: dict[str, Any]) -> None:
    d = r["data"]
    ref = r["reference"]
    L: list[str] = []
    L.append("# 逐模型推理策略强项审计（只读 · applied=false）\n")
    L.append(f"> 生成：{r['generated_at']}　数据：{d['n_records']} 条对齐记录 / "
             f"{d['n_periods']} 期（{d['period_range'][0]}–{d['period_range'][1]}）\n")
    L.append(f"> walk-forward：训练窗 < {d['split_period']}（{d['n_train']} 条 / "
             f"{d['n_train_periods']} 期）；样本外窗 ≥ {d['split_period']}（{d['n_test']} 条 / "
             f"{d['n_test_periods']} 期）\n")
    L.append(f"> 均匀红线：NLL {ref['uniform_nll']:.4f} / Brier {ref['uniform_brier']:.4f} / "
             f"mean_rank 5.5 / mean_max_p 0.10\n")

    L.append("\n## 1. 各模型基线（样本外 · as_is）\n")
    L.append("| 模型 | NLL | Brier | mean_rank | mean_max_p | hit1 | ECE(top1) | vs 均匀(NLL) |")
    L.append("|---|---|---|---|---|---|---|---|")
    for m in MODELS:
        a = r["models"][m]["as_is_test"]
        L.append(f"| {m} | {a['nll']:.4f} | {a['brier']:.4f} | {a['mean_rank']:.3f} | "
                 f"{a['mean_max_p']:.4f} | {a['hit1']:.4f} | {a['ece_top1']:.4f} | "
                 f"{a['nll'] - ref['uniform_nll']:+.4f} |")

    L.append("\n## 2. 每个模型的策略择优（样本外 NLL 最小者）\n")
    L.append("| 模型 | 最优策略 | 参数 | 最优 NLL | ΔNLL(OOS) | ΔBrier(OOS) | 表观−OOS 落差 | BH 显著改善 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for m in MODELS:
        x = r["models"][m]
        L.append(f"| {m} | `{x['best_strategy']}` | {x['best_param']} | "
                 f"{x['best_test']['nll']:.4f} | {x['delta_nll_oos']:+.4f} | "
                 f"{x['delta_brier_oos']:+.4f} | {x['apparent_vs_oos_gap_nll']:+.4f} | "
                 f"{', '.join(x['bh_significant_improvements']) or '无'} |")

    L.append("\n## 3. 全策略矩阵（样本外 NLL / 表观 NLL）\n")
    L.append("| 模型 | 策略 | 参数 | 表观 NLL | 样本外 NLL | 样本外 Brier | mean_rank | mean_max_p |")
    L.append("|---|---|---|---|---|---|---|---|")
    for m in MODELS:
        for s, v in r["models"][m]["all"].items():
            L.append(f"| {m} | `{s}` | {v['param']} | {v['train_nll']:.4f} | "
                     f"{v['test_nll']:.4f} | {v['test_brier']:.4f} | "
                     f"{v['test_mean_rank']:.3f} | {v['test_mean_max_p']:.4f} |")

    L.append("\n## 4. 影子融合（样本外，不改生产）\n")
    sf = r["shadow_fusion_oos"]
    L.append("| 方案 | NLL | Brier | mean_rank | mean_max_p | hit1 |")
    L.append("|---|---|---|---|---|---|")
    for k, label in (("production_current", "生产当前融合"),
                     ("per_model_calibrated", "逐模型最优策略校准后融合"),
                     ("all_uniform", "全员纯均匀（信息下界）")):
        v = sf[k]
        L.append(f"| {label} | {v['nll']:.4f} | {v['brier']:.4f} | {v['mean_rank']:.3f} | "
                 f"{v['mean_max_p']:.4f} | {v['hit1']:.4f} |")
    L.append(f"\n配对置换：ΔNLL = {sf['delta_nll_calibrated_vs_production']:+.6f}，"
             f"p = {sf['perm']['p_value']:.4f}（n_pairs={sf['perm']['n_pairs']}，"
             f"n_perm={sf['perm']['n_perm']}）\n")

    c = r["conclusion"]
    L.append("\n## 5. 结论\n")
    L.append(f"- BH 显著改善的模型数：**{c['n_models_with_bh_significant_gain']}**")
    for p in c["significant_pairs"]:
        L.append(f"  - {p['model']} / `{p['strategy']}`：ΔNLL {p['delta_nll']:+.4f}，"
                 f"BH q={p['bh_q']:.4f}")
    L.append(f"- 校准后融合是否越过均匀红线：**{'是' if c['calibrated_fusion_beats_uniform'] else '否'}**"
             f"（NLL 距红线 {c['nll_gap_to_uniform']:+.6f}）")
    L.append(f"- {c['statement']}")
    L.append("\n> ⛔ 本审计 applied=false：不改任何权重/阈值/预测路径。"
             "任何落地必须先有影子等价性证明 + 四门授权。\n")
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text("\n".join(L), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="逐模型推理策略强项审计（只读）")
    ap.add_argument("--n-perm", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=20261024)
    args = ap.parse_args()
    r = run(seed=args.seed, n_perm=args.n_perm)
    print(json.dumps({
        "data": r["data"],
        "models": {m: {"best": v["best_strategy"], "param": v["best_param"],
                       "nll": v["best_test"]["nll"], "d_nll": v["delta_nll_oos"],
                       "bh_sig": v["bh_significant_improvements"]}
                   for m, v in r["models"].items()},
        "shadow": r["shadow_fusion_oos"],
        "conclusion": r["conclusion"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
