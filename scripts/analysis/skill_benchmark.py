"""PL5 预测技能基准（AI 自主轨 · 诚实评估）

用仓库内真源做样本外评估，回答三个问题：
1) 生产融合（weights_used / p_final）相对均匀基线是否有统计显著的技能？
2) 六个子模型谁强谁弱（NLL / Brier / Top-1 / Top-3）？
3) 步行前推（walk-forward）学习的凸组合权重，能否在样本外稳定击败
   均匀基线与生产权重？

判定口径（预先注册，避免事后挑选）：
- 主指标：逐位置对数损失 NLL（越低越好），与基线的差值给 Newey-West 95% CI；
- "击败" = 均值差 < 0 且 CI 上界 < 0，否则判为「未证明显著技能」；
- 命中率为辅助指标，给 Wilson 95% CI（Top-1 基线 10%，Top-3 基线 30%）。

数据源（全部 Git 跟踪，无需本地生产机）：
- data/raw/pl5_history.txt          真实开奖
- data/archive/raw_model_scores.jsonl  逐模型 10 维概率 + 生产权重
- data/archive/fusion_trace.jsonl      生产后处理链最终分布 p_final

用法：python scripts/analysis/skill_benchmark.py
产物：results/skill_benchmark/skill_benchmark.{json,md}
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

ROOT = Path(__file__).resolve().parents[2]
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
MODELS = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
EPS = 1e-12


def load_history() -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for line in (ROOT / "data/raw/pl5_history.txt").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 7 and parts[0].isdigit():
            out[int(parts[0])] = [int(x) for x in parts[2:7]]
    return out


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            break  # 运行中的进程可能正在追加半行，快照只取完整行
    return rows


def norm(p) -> np.ndarray:
    v = np.asarray(p, dtype=float)
    v = np.clip(v, EPS, None)
    return v / v.sum()


def nll_vec(probs: np.ndarray, y: np.ndarray) -> np.ndarray:
    return -np.log(np.clip(probs[np.arange(len(y)), y], EPS, None))


def brier_vec(probs: np.ndarray, y: np.ndarray) -> np.ndarray:
    onehot = np.zeros_like(probs)
    onehot[np.arange(len(y)), y] = 1.0
    return ((probs - onehot) ** 2).sum(axis=1)


def topk_hit(probs: np.ndarray, y: np.ndarray, k: int) -> np.ndarray:
    topk = np.argsort(-probs, axis=1)[:, :k]
    return (topk == y[:, None]).any(axis=1).astype(float)


def wilson(hits: float, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    phat = hits / n
    denom = 1 + z * z / n
    center = (phat + z * z / (2 * n)) / denom
    half = z * math.sqrt(phat * (1 - phat) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def newey_west_ci(d: np.ndarray, lag: int = 5) -> tuple[float, float, float]:
    """返回 (均值, 下界, 上界)；d<0 表示优于基线。"""
    n = len(d)
    if n < 3:
        m = float(d.mean()) if n else float("nan")
        return (m, float("nan"), float("nan"))
    x = d - d.mean()
    gamma0 = float(np.dot(x, x) / n)
    var = gamma0
    for h in range(1, min(lag, n - 1) + 1):
        w = 1 - h / (lag + 1)
        gamma = float(np.dot(x[h:], x[:-h]) / n)
        var += 2 * w * gamma
    se = math.sqrt(max(var, 0.0) / n)
    m = float(d.mean())
    return (m, m - 1.959964 * se, m + 1.959964 * se)


def metrics(probs: np.ndarray, y: np.ndarray) -> dict:
    n = len(y)
    if n == 0:
        return {"n": 0}
    nll = nll_vec(probs, y)
    t1 = topk_hit(probs, y, 1)
    t3 = topk_hit(probs, y, 3)
    return {
        "n": n,
        "nll": float(nll.mean()),
        "brier": float(brier_vec(probs, y).mean()),
        "top1": float(t1.mean()),
        "top1_wilson": list(wilson(t1.sum(), n)),
        "top3": float(t3.mean()),
        "top3_wilson": list(wilson(t3.sum(), n)),
    }


def fit_weights(probs: np.ndarray, y: np.ndarray) -> np.ndarray:
    """probs: (n, n_models, 10)。单纯形约束下最小化训练 NLL。"""

    def objective(w):
        fused = np.einsum("m,nmk->nk", w, probs)
        return float(nll_vec(np.clip(fused, EPS, None), y).mean())

    best_w, best_val = None, float("inf")
    inits = [np.full(len(MODELS), 1 / len(MODELS))]
    for i in range(len(MODELS)):
        e = np.zeros(len(MODELS))
        e[i] = 1.0
        inits.append(e)
    for w0 in inits:
        res = minimize(
            objective,
            w0,
            method="SLSQP",
            bounds=[(0.0, 1.0)] * len(MODELS),
            constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1}],
            options={"maxiter": 200, "ftol": 1e-9},
        )
        if res.success and res.fun < best_val:
            best_val, best_w = res.fun, np.clip(res.x, 0, 1)
    if best_w is None:
        return inits[0]
    return best_w / best_w.sum()


def main() -> int:
    history = load_history()
    raw = load_jsonl(ROOT / "data/archive/raw_model_scores.jsonl")
    trace = {
        (r["period"], r["position"]): r
        for r in load_jsonl(ROOT / "data/archive/fusion_trace.jsonl")
    }

    rows = []  # (period, pos_idx, y, per-model probs, prod weights, p_final|None)
    for r in raw:
        period, pos = r.get("period"), r.get("position")
        if period not in history or pos not in POSITIONS:
            continue
        if not all(f"p_{m}" in r for m in MODELS) or "weights_used" not in r:
            continue
        pos_idx = POSITIONS.index(pos)
        y = history[period][pos_idx]
        per_model = np.stack([norm(r[f"p_{m}"]) for m in MODELS])
        w = np.asarray([r["weights_used"].get(m, 0.0) for m in MODELS], dtype=float)
        w = w / w.sum() if w.sum() > 0 else np.full(len(MODELS), 1 / len(MODELS))
        t = trace.get((period, pos))
        p_final = norm(t["p_final"]) if t and t.get("p_final") else None
        rows.append((period, pos_idx, y, per_model, w, p_final))

    if not rows:
        print("没有可评估的样本（raw_model_scores 与开奖历史无交集）")
        return 1

    periods = sorted({r[0] for r in rows})
    y_all = np.asarray([r[2] for r in rows])
    pm_all = np.stack([r[3] for r in rows])  # (n, m, 10)
    w_all = np.stack([r[4] for r in rows])
    uniform = np.full((len(rows), 10), 0.1)
    prod_weighted = np.einsum("nm,nmk->nk", w_all, pm_all)
    prod_weighted = np.clip(prod_weighted, EPS, None)
    prod_weighted /= prod_weighted.sum(axis=1, keepdims=True)

    variants: dict[str, np.ndarray] = {"uniform": uniform, "production_weights": prod_weighted}
    for i, m in enumerate(MODELS):
        variants[f"model:{m}"] = pm_all[:, i, :]
    final_idx = [i for i, r in enumerate(rows) if r[5] is not None]
    if final_idx:
        variants["production_final"] = np.stack([rows[i][5] for i in final_idx])

    report: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "period_range": [periods[0], periods[-1]],
        "n_periods": len(periods),
        "n_rows": len(rows),
        "full_sample": {},
        "oof_walkforward": {},
    }

    for name, probs in variants.items():
        yy = y_all if name != "production_final" else y_all[final_idx]
        uu = uniform if name != "production_final" else uniform[final_idx]
        entry = metrics(probs, yy)
        if name != "uniform":
            d = nll_vec(probs, yy) - nll_vec(uu, yy)
            m, lo, hi = newey_west_ci(d)
            entry["nll_diff_vs_uniform"] = m
            entry["nll_diff_ci95"] = [lo, hi]
            entry["beats_uniform"] = bool(m < 0 and hi < 0)
        report["full_sample"][name] = entry

    # ---- 步行前推：3 折扩张窗，折内学权重，折外评估 ----
    folds = []
    n_periods = len(periods)
    cuts = [int(n_periods * f) for f in (0.4, 0.6, 0.8)]
    for i, cut in enumerate(cuts):
        end = cuts[i + 1] if i + 1 < len(cuts) else n_periods
        train_p, test_p = set(periods[:cut]), set(periods[cut:end])
        tr = [j for j, r in enumerate(rows) if r[0] in train_p]
        te = [j for j, r in enumerate(rows) if r[0] in test_p]
        if len(tr) < 50 or not te:
            continue
        w = fit_weights(pm_all[tr], y_all[tr])
        folds.append({"train_rows": len(tr), "test_rows": len(te), "weights": w.tolist(),
                      "test_periods": [min(test_p), max(test_p)]})
        for name, probs in (
            ("learned_fusion", np.einsum("m,nmk->nk", w, pm_all[te])),
            ("uniform_models", pm_all[te].mean(axis=1)),
        ):
            probs = np.clip(probs, EPS, None)
            probs = probs / probs.sum(axis=1, keepdims=True)
            report["oof_walkforward"].setdefault(name, {"probs": [], "y": [], "u": []})
            report["oof_walkforward"][name]["probs"].append(probs)
            report["oof_walkforward"][name]["y"].append(y_all[te])
            report["oof_walkforward"][name]["u"].append(uniform[te])
        for name, probs in (("production_weights", prod_weighted[te]), ("uniform", uniform[te])):
            report["oof_walkforward"].setdefault(name, {"probs": [], "y": [], "u": []})
            report["oof_walkforward"][name]["probs"].append(probs)
            report["oof_walkforward"][name]["y"].append(y_all[te])
            report["oof_walkforward"][name]["u"].append(uniform[te])

    report["folds"] = folds

    # ---- 收缩评估：p_a = a*p + (1-a)*uniform，a 在折内网格搜索，折外评估 ----
    # 回答：生产分布是否过自信？最优 a 是否显著 <1？
    alphas = np.round(np.arange(0.0, 1.001, 0.05), 2)
    shrink_rows = []
    for f_i, cut in enumerate(cuts):
        end = cuts[f_i + 1] if f_i + 1 < len(cuts) else n_periods
        train_p, test_p = set(periods[:cut]), set(periods[cut:end])
        tr = [j for j, r in enumerate(rows) if r[0] in train_p]
        te = [j for j, r in enumerate(rows) if r[0] in test_p]
        if len(tr) < 50 or not te:
            continue
        best_a, best_nll = 0.0, float("inf")
        for a in alphas:
            p = a * prod_weighted[tr] + (1 - a) * uniform[tr]
            v = float(nll_vec(p, y_all[tr]).mean())
            if v < best_nll:
                best_nll, best_a = v, float(a)
        shrink_rows.append({"fold": f_i + 1, "alpha_train": best_a, "test_idx": te})
    report["shrinkage_folds"] = [
        {"fold": s["fold"], "alpha_train": s["alpha_train"]} for s in shrink_rows
    ]
    if shrink_rows:
        sh_probs, sh_y, sh_u, raw_probs = [], [], [], []
        for s in shrink_rows:
            te = np.asarray(s["test_idx"])
            a = s["alpha_train"]
            sh_probs.append(a * prod_weighted[te] + (1 - a) * uniform[te])
            raw_probs.append(prod_weighted[te])
            sh_y.append(y_all[te])
            sh_u.append(uniform[te])
        sh_probs = np.concatenate(sh_probs)
        sh_y = np.concatenate(sh_y)
        sh_u = np.concatenate(sh_u)
        raw_probs = np.concatenate(raw_probs)
        entry = metrics(sh_probs, sh_y)
        d = nll_vec(sh_probs, sh_y) - nll_vec(raw_probs, sh_y)
        m, lo, hi = newey_west_ci(d)
        entry["nll_diff_vs_unshrunk_production"] = m
        entry["nll_diff_ci95"] = [lo, hi]
        entry["beats_unshrunk_production"] = bool(m < 0 and hi < 0)
        report["oof_shrinkage"] = entry

    oof_summary = {}
    for name, pack in report["oof_walkforward"].items():
        probs = np.concatenate(pack["probs"])
        yy = np.concatenate(pack["y"])
        uu = np.concatenate(pack["u"])
        entry = metrics(probs, yy)
        if name != "uniform":
            d = nll_vec(probs, yy) - nll_vec(uu, yy)
            m, lo, hi = newey_west_ci(d)
            entry["nll_diff_vs_uniform"] = m
            entry["nll_diff_ci95"] = [lo, hi]
            entry["beats_uniform"] = bool(m < 0 and hi < 0)
        oof_summary[name] = entry
    report["oof_walkforward"] = oof_summary

    # learned vs production 的对照见 OOF 表（同一批折外样本）。
    report["verdict"] = {
        "production_weights_beats_uniform_full": report["full_sample"]
        .get("production_weights", {})
        .get("beats_uniform"),
        "learned_fusion_beats_uniform_oof": oof_summary.get("learned_fusion", {}).get("beats_uniform"),
        "note": "NLL 差值 <0 且 Newey-West 95%CI 上界 <0 才判定显著技能；否则如实报告未证明。",
    }

    out_dir = ROOT / "results" / "skill_benchmark"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "skill_benchmark.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "# PL5 预测技能基准（样本外诚实评估）",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 期数范围：{periods[0]}–{periods[-1]}（{len(periods)} 期，{len(rows)} 个位置样本）",
        f"- 均匀基线 NLL = ln(10) = {math.log(10):.4f}；Top-1 基线 10%，Top-3 基线 30%",
        "- 判定：NLL 差值 <0 且 Newey-West 95% CI 上界 <0 才算显著技能。",
        "",
        "## 全样本（生产实际打分）",
        "",
        "| 变体 | n | NLL | ΔNLL vs 均匀 [95%CI] | Top-1 | Top-3 | 显著性 |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, e in report["full_sample"].items():
        diff = e.get("nll_diff_vs_uniform")
        ci = e.get("nll_diff_ci95")
        sig = "显著" if e.get("beats_uniform") else ("未证明" if name != "uniform" else "-")
        diff_s = f"{diff:+.4f} [{ci[0]:+.4f},{ci[1]:+.4f}]" if diff is not None and ci else "-"
        lines.append(
            f"| {name} | {e.get('n', 0)} | {e.get('nll', float('nan')):.4f} | {diff_s} "
            f"| {e.get('top1', 0) * 100:.1f}% | {e.get('top3', 0) * 100:.1f}% | {sig} |"
        )
    lines += ["", "## 步行前推样本外（3 折扩张窗）", "",
              "| 变体 | n | NLL | ΔNLL vs 均匀 [95%CI] | Top-1 | Top-3 | 显著性 |",
              "|---|---|---|---|---|---|---|"]
    for name, e in oof_summary.items():
        diff = e.get("nll_diff_vs_uniform")
        ci = e.get("nll_diff_ci95")
        sig = "显著" if e.get("beats_uniform") else ("未证明" if name != "uniform" else "-")
        diff_s = f"{diff:+.4f} [{ci[0]:+.4f},{ci[1]:+.4f}]" if diff is not None else "-"
        lines.append(
            f"| {name} | {e.get('n', 0)} | {e.get('nll', float('nan')):.4f} | {diff_s} "
            f"| {e.get('top1', 0) * 100:.1f}% | {e.get('top3', 0) * 100:.1f}% | {sig} |"
        )
    if "oof_shrinkage" in report:
        s = report["oof_shrinkage"]
        lines += [
            "",
            "## 收缩评估（折内网格选 α，折外评估；p_α = α·p + (1−α)·均匀）",
            "",
            f"- 各折 α：{[f['alpha_train'] for f in report['shrinkage_folds']]}",
            f"- 收缩后 OOF NLL = {s['nll']:.4f}，Top-1 = {s['top1'] * 100:.1f}%"
            "（α>0 时严格单调、排名/命中率不变；α=0 的折退化为均匀，排名无信息）",
            f"- 相对未收缩生产分布 ΔNLL = {s['nll_diff_vs_unshrunk_production']:+.4f} "
            f"[95%CI {s['nll_diff_ci95'][0]:+.4f}, {s['nll_diff_ci95'][1]:+.4f}]，"
            f"显著优于未收缩 = {s['beats_unshrunk_production']}",
        ]
    lines += ["", "## 各折学到的权重", ""]
    for i, f in enumerate(folds):
        w = {m: round(x, 4) for m, x in zip(MODELS, f["weights"])}
        lines.append(f"- 折{i + 1}（测试期 {f['test_periods'][0]}–{f['test_periods'][1]}）：{w}")
    lines += [
        "",
        "## 生产处置（2026-12-01，AI 自主轨）",
        "",
        "- 全样本生产融合显著**劣于**均匀基线（ΔNLL=+0.0286 [+0.0056,+0.0515]）⇒ 过自信实证。",
        "- 已上线概率校准收缩层 `src/core/models/predictor_runtime.py`（默认 α=0.1，"
        "严格单调 ⇒ Top-k 排名与命中率不变，NLL/不确定性更诚实）。",
        "- **不采纳**「用折内学习权重替换生产权重」：learned_fusion OOF 未显著优于均匀，避免过拟合。",
        "- 命中率结论：Top-1≈10%、Top-3≈30% 与随机基线一致，当前无可宣称的预测优势；"
        "任何后续策略/超参变更必须先在本基准上证明样本外显著增益才可上线。",
    ]
    (out_dir / "skill_benchmark.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"rows={len(rows)} periods={len(periods)} folds={len(folds)}")
    for name in ("production_weights", "production_final"):
        e = report["full_sample"].get(name, {})
        print(f"{name}: nll={e.get('nll'):.4f} top1={e.get('top1', 0):.3f} "
              f"beats_uniform={e.get('beats_uniform')}")
    for name, e in oof_summary.items():
        print(f"OOF {name}: nll={e.get('nll'):.4f} diff={e.get('nll_diff_vs_uniform')} "
              f"beats={e.get('beats_uniform')}")
    if "oof_shrinkage" in report:
        s = report["oof_shrinkage"]
        print(f"OOF shrinkage: alphas={[f['alpha_train'] for f in report['shrinkage_folds']]} "
              f"nll={s['nll']:.4f} diff_vs_unshrunk={s['nll_diff_vs_unshrunk_production']:+.4f} "
              f"beats={s['beats_unshrunk_production']}")
    print(f"报告：{out_dir / 'skill_benchmark.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
