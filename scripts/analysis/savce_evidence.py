#!/usr/bin/env python
"""SAVCE 顺序校准 e-process 的可复核举证脚本（2026-12-18）。

产出（默认写 docs/reports/）：
  * savce_evidence_2026-12-18.json —— 全部数值（可二次核对）
  * savce_evidence_2026-12-18.md   —— 表格化摘要

四组实验：
  A 鞅性质：H0 下 E[K_T]=1（多 horizon 蒙特卡洛，报告均值/SD/SE）；
  B Ville 误报上界：连续逐日监看，P(∃t: K_t≥20) 是否 ≤ α=0.05；
  C 功效：人为注入过度自信偏差 δ，测首次拒绝的"天数"分布，与 KL 理论下界对比；
  D 现行固定窗口规则（|mean(y)-mean(p)| > θ）在同场景下的误报/延迟对照；
  E 真实归档应用：125 个有效期 ×5 位置 = 516 步，给出 e-value 与方向判定。

用法：
  .venv/bin/python scripts/analysis/savce_evidence.py
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.monitoring.calibration_eprocess import (  # noqa: E402
    BET_GRID,
    POSITIONS,
    CalibrationEProcess,
    top8_hit,
    top8_probability,
)

ALPHA = 0.05
THRESHOLD = 1.0 / ALPHA
STEP_PER_DAY = len(POSITIONS)


# ---------------------------------------------------------------------------
def load_series(archive_path: Path) -> tuple[np.ndarray, np.ndarray, list[int]]:
    """返回按时间升序的 (p, y, 每步所属期号)。仅用有效对账记录。"""
    arch = json.loads(archive_path.read_text(encoding="utf-8"))
    recs = [
        r
        for r in arch.values()
        if r.get("reconciled")
        and r.get("actual")
        and r.get("predictions")
        and r.get("reconciliation", {}).get("valid", True) is not False
    ]
    recs.sort(key=lambda r: int(r.get("period", 0)))
    ps: list[float] = []
    ys: list[int] = []
    periods: list[int] = []
    for rec in recs:
        for pos in POSITIONS:
            pred = (rec.get("predictions") or {}).get(pos) or {}
            p = top8_probability(pred)
            y = top8_hit(rec, pos, pred)
            if p is None or y is None:
                continue
            ps.append(p)
            ys.append(y)
            periods.append(int(rec.get("period", 0)))
    return np.asarray(ps, float), np.asarray(ys, int), periods


def episode(ps: np.ndarray, delta: float, rng: np.random.Generator) -> np.ndarray:
    """H1：真实命中率 = p - delta（overconfidence），返回 0/1 序列。"""
    q = np.clip(ps - delta, 1e-6, 1 - 1e-6)
    return (rng.random(ps.size) < q).astype(int)


def run_eprocess(ps: np.ndarray, ys: np.ndarray) -> dict:
    ep = CalibrationEProcess()
    first = None
    curve = []
    for i, (p, y) in enumerate(zip(ps, ys), start=1):
        d = ep.update(float(p), int(y))
        curve.append(d["log10_e"])
        if first is None and d["rejected_once"]:
            first = i
    out = ep.summary
    out.update({"first_reject_step": first, "curve": curve})
    return out


def fixed_rule_alarm(ps: np.ndarray, ys: np.ndarray, theta: float, window: int) -> int | None:
    """现行风格固定窗口规则：|mean(y)-mean(p)| > θ（窗口内），返回首次报警步。"""
    if ps.size < window:
        return None
    cs_y = np.cumsum(ys)
    cs_p = np.cumsum(ps)
    for t in range(window, ps.size + 1):
        sy = cs_y[t - 1] - (cs_y[t - window - 1] if t - window - 1 >= 0 else 0)
        sp = cs_p[t - 1] - (cs_p[t - window - 1] if t - window - 1 >= 0 else 0)
        if abs(sy - sp) / window > theta:
            return t
    return None


def step_kl(p: float, delta: float) -> float:
    """KL(Bernoulli(p-δ) ‖ Bernoulli(p))：单步可分辨信息的理论上界。"""
    q = min(max(p - delta, 1e-9), 1 - 1e-9)
    p = min(max(p, 1e-9), 1 - 1e-9)
    return q * math.log(q / p) + (1 - q) * math.log((1 - q) / (1 - p))


def summarize(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    arr = np.asarray(values, float)
    return {
        "n": int(arr.size),
        "mean": round(float(arr.mean()), 5),
        "median": round(float(np.median(arr)), 5),
        "p05": round(float(np.percentile(arr, 5)), 5),
        "p95": round(float(np.percentile(arr, 95)), 5),
        "sd": round(float(arr.std(ddof=1)) if arr.size > 1 else 0.0, 5),
    }


# ---------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", default=str(ROOT / "data/archive/prediction_archive.json"))
    ap.add_argument("--out-prefix", default=str(ROOT / "docs/reports/savce_evidence_2026-12-18"))
    ap.add_argument("--reps-null", type=int, default=1200)
    ap.add_argument("--reps-power", type=int, default=400)
    ap.add_argument("--seed", type=int, default=20261218)
    args = ap.parse_args()

    ps, ys, periods = load_series(Path(args.archive))
    n_periods = len(set(periods))
    rng = np.random.default_rng(args.seed)
    result: dict = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "archive": str(args.archive),
        "alpha": ALPHA,
        "threshold_e": THRESHOLD,
        "bet_grid": list(BET_GRID),
        "data": {
            "valid_periods": n_periods,
            "steps": int(ps.size),
            "mean_p": round(float(ps.mean()), 5),
            "hit_rate": round(float(ys.mean()), 5),
            "bias_pp": round(float(ps.mean() - ys.mean()) * 100, 3),
            "p_min": round(float(ps.min()), 5),
            "p_max": round(float(ps.max()), 5),
        },
    }

    # E. 真实归档应用
    real = run_eprocess(ps, ys)
    result["E_real_application"] = {
        "steps": real["steps"],
        "log10_e": round(real["log10_e"], 4),
        "max_log10_e": round(real["max_log10_e"], 4),
        "e_value": round(real["e_value"], 4),
        "rejected_once": real["rejected_once"],
        "first_reject_step": real["first_reject_step"],
        "first_reject_day": (
            None
            if real["first_reject_step"] is None
            else math.ceil(real["first_reject_step"] / STEP_PER_DAY)
        ),
        "direction": real["direction"],
        "implied_flip_prob": round(min(1.0, 1.0 / real["e_value"]), 8),
        "curve_tail": [round(v, 4) for v in real["curve"][-10:]],
    }

    # A. 鞅性质（H0）：E[K_T]=1
    #    用较窄赌注网格做数值核验：全网格最大 a=0.7 的 K_T 重尾（方差极大），
    #    样本均值标准误估计不稳；窄网格下同一恒等式可被高精度复核。
    #    （全网格同样满足 E[K_T]=1：它是各分量鞅的凸组合。）
    horizons = [60, 245]
    mart: dict = {}
    for h in horizons:
        finals = []
        idx = np.arange(ps.size - h, ps.size) if ps.size > h else np.arange(ps.size)
        p_h = ps[idx]
        for _ in range(args.reps_null):
            y = (rng.random(p_h.size) < p_h).astype(int)
            ep = CalibrationEProcess(bet_grid=(0.02, 0.05, 0.10, 0.20))
            for p, v in zip(p_h, y):
                ep.update(float(p), int(v))
            finals.append(ep.summary["e_value"])
        arr = np.asarray(finals)
        se = float(arr.std(ddof=1) / math.sqrt(arr.size))
        mart[f"T{h}"] = {
            "bet_grid": [0.02, 0.05, 0.10, 0.20],
            "mean_e": round(float(arr.mean()), 5),
            "dev_from_1": round(float(arr.mean() - 1.0), 5),
            "se": round(se, 5),
            "z": round(float((arr.mean() - 1.0) / se) if se > 0 else 0.0, 3),
        }
    result["A_martingale"] = mart

    # B. Ville 误报上界
    ville: dict = {}
    for h in horizons:
        idx = np.arange(ps.size - h, ps.size) if ps.size > h else np.arange(ps.size)
        p_h = ps[idx]
        alarms = 0
        maxes = []
        for _ in range(args.reps_null):
            y = (rng.random(p_h.size) < p_h).astype(int)
            ep = CalibrationEProcess()
            for p, v in zip(p_h, y):
                ep.update(float(p), int(v))
            if ep.summary["rejected_once"]:
                alarms += 1
            maxes.append(ep.summary["max_log10_e"])
        rate = alarms / args.reps_null
        se = math.sqrt(ALPHA * (1 - ALPHA) / args.reps_null)
        ville[f"T{h}"] = {
            "false_alarm_rate": round(rate, 4),
            "mc_se_at_alpha": round(se, 4),
            "bound_alpha": ALPHA,
            "within_bound": bool(rate <= ALPHA),
            "max_log10e_median": round(float(np.median(maxes)), 4),
        }
    result["B_ville"] = ville

    # C/D. 功效与固定规则对照
    power: dict = {}
    for delta in (0.01, 0.02, 0.05, 0.10):
        days_ep, days_fx = [], []
        rej_ep = rej_fx = 0
        for _ in range(args.reps_power):
            y = episode(ps, delta, rng)
            ep = run_eprocess(ps, y)
            if ep["first_reject_step"] is not None:
                rej_ep += 1
                days_ep.append(math.ceil(ep["first_reject_step"] / STEP_PER_DAY))
            t = fixed_rule_alarm(ps, y, theta=0.09, window=60 * STEP_PER_DAY)
            if t is not None:
                rej_fx += 1
                days_fx.append(math.ceil(t / STEP_PER_DAY))
        kl = float(np.mean([step_kl(p, delta) for p in ps]))
        theory_days = math.log(THRESHOLD) / (kl * STEP_PER_DAY)
        ep_days = summarize(days_ep)
        fx_days = summarize(days_fx)
        ep_power = rej_ep / args.reps_power
        fx_power = rej_fx / args.reps_power
        power[f"delta_{delta}"] = {
            "kl_per_step": round(kl, 6),
            "theory_days_log20": round(theory_days, 2),
            "eprocess_power": round(ep_power, 3),
            "eprocess_days": ep_days,
            "fixed_rule_power": round(fx_power, 3),
            "fixed_rule_days": fx_days,
            # 仅在检出率≥50% 时比较延迟（否则"已检出样本的中位数"是选择偏差）
            "efficiency_ratio": (
                round(ep_days["median"] / theory_days, 2)
                if ep_power >= 0.5 and theory_days > 0 and "median" in ep_days
                else None
            ),
            "note": (
                "power<0.5, 延迟中位数无意义（选择偏差）" if ep_power < 0.5 else "ok"
            ),
        }
    result["C_power_vs_fixed_rule"] = power

    # D. 固定规则在 H0 下的误报率（连续监看）
    fx_null: dict = {}
    for theta in (0.05, 0.09):
        alarms = 0
        for _ in range(args.reps_power):
            y = (rng.random(ps.size) < ps).astype(int)
            if fixed_rule_alarm(ps, y, theta=theta, window=60 * STEP_PER_DAY) is not None:
                alarms += 1
        fx_null[f"theta_{theta}"] = {
            "false_alarm_rate": round(alarms / args.reps_power, 4),
            "window_days": 60,
            "guarantee": "none (fixed threshold, repeated looks)",
        }
    result["D_fixed_rule_null"] = fx_null

    result["conclusion"] = {
        "ville_holds": all(v["within_bound"] for v in ville.values()),
        "martingale_ok": all(abs(v["z"]) < 4 for v in mart.values()),
        "real_data_verdict": (
            "校准显著失准（e-process 越过阈值）"
            if real["rejected_once"]
            else "未见显著失准"
        ),
    }

    prefix = Path(args.out_prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.with_suffix(".json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    prefix.with_suffix(".md").write_text(render_md(result), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("data", "E_real_application", "conclusion")},
                     ensure_ascii=False, indent=2))
    print(f"\nwritten: {prefix.with_suffix('.json')} / {prefix.with_suffix('.md')}")
    return 0


def render_md(r: dict) -> str:
    d = r["data"]
    lines = [
        "# SAVCE 顺序校准 e-process — 可复核举证（2026-12-18）",
        "",
        f"- 生成时间：{r['generated_at']}",
        f"- α = {r['alpha']}，拒绝阈值 e ≥ {r['threshold_e']:.0f}（Ville 上界）",
        f"- 赌注网格 a = {r['bet_grid']}",
        f"- 数据：{d['valid_periods']} 个有效对账期 / {d['steps']} 步；"
        f"mean p = {d['mean_p']}，实测命中 = {d['hit_rate']}，偏差 = {d['bias_pp']} pp",
        "",
        "## E. 真实归档应用",
        "",
        "| 指标 | 值 |",
        "|---|---|",
    ]
    e = r["E_real_application"]
    for k in (
        "steps",
        "log10_e",
        "max_log10_e",
        "e_value",
        "rejected_once",
        "first_reject_day",
        "direction",
        "implied_flip_prob",
    ):
        lines.append(f"| {k} | {e[k]} |")
    lines += ["", "## A. 鞅性质（H0: E[K_T]=1）", "", "| horizon | mean e | 偏离 | SE | z |", "|---|---|---|---|---|"]
    for k, v in r["A_martingale"].items():
        lines.append(f"| {k} | {v['mean_e']} | {v['dev_from_1']} | {v['se']} | {v['z']} |")
    lines += ["", "## B. Ville 误报上界（连续逐日监看）", "", "| horizon | 误报率 | MC SE | 上界 α | 合规 |", "|---|---|---|---|---|"]
    for k, v in r["B_ville"].items():
        lines.append(
            f"| {k} | {v['false_alarm_rate']} | {v['mc_se_at_alpha']} | {v['bound_alpha']} | {v['within_bound']} |"
        )
    lines += [
        "",
        "## C. 功效 vs 现行固定窗口规则（θ=0.09, 60 天窗）",
        "",
        "| δ | KL/步 | 理论延迟(天) | e-process 检出率 | e-process 中位天数 | 固定规则检出率 | 固定规则中位天数 | 效率比 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for k, v in r["C_power_vs_fixed_rule"].items():
        ep_d = v["eprocess_days"].get("median", "—") if v["eprocess_power"] >= 0.5 else "—"
        fx_d = v["fixed_rule_days"].get("median", "—") if v["fixed_rule_power"] >= 0.5 else "—"
        lines.append(
            f"| {k.replace('delta_', '')} | {v['kl_per_step']} | {v['theory_days_log20']} | "
            f"{v['eprocess_power']} | {ep_d} | {v['fixed_rule_power']} | {fx_d} | {v['efficiency_ratio']} |"
        )
    lines += ["", "## D. 固定规则 H0 误报率", "", "| θ | 误报率 | 保证 |", "|---|---|---|"]
    for k, v in r["D_fixed_rule_null"].items():
        lines.append(f"| {k.replace('theta_', '')} | {v['false_alarm_rate']} | {v['guarantee']} |")
    c = r["conclusion"]
    lines += [
        "",
        "## 结论",
        "",
        f"- Ville 上界成立：{c['ville_holds']}；鞅均值检验通过（|z|<4）：{c['martingale_ok']}",
        f"- 真实数据裁决：{c['real_data_verdict']}",
        "",
        "> 诚实声明：e-process 只回答「校准是否失准」，不改变预测数值/排序/权重/门控；"
        "检出失准≠模型可改进，近 IID 下 top1 信号上限仍约 +0.4~0.8pp。",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
