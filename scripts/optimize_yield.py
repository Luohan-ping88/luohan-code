#!/usr/bin/env python3
"""【已收编·退役】收益优化 A/B 实验 (数据驱动, 不依赖任何伪信号)

⚠️ 退役声明 (用户 2026-08-05 战略转向): 本脚本属于「期望收益值固有逻辑」的最后残骸,
已被正式收编为科研平台的假设检验对象。其「每候选命中率=收益代理」「奖池赔率」等
期望收益话术不再作为系统目标。三套变体 (B_baseline / S_slim / G_gated) 现通过
src/research/legacy_yield_audit.py 接入科研平台四重门(OOS+二项+FDR-BH+置换零分布)
重新检验并归档, 结论见 experiments/legacy_yield_audit.json。本脚本保留仅供历史复现,
不再代表系统当前方向。

前提(已由前序实验确证): 排列五为 i.i.d. (卡方/FDR中位p=0.59; 短窗口聚集检验 NO_CLUSTERING;
cps 特征 3折 A/B 无稳定增益). 因此命中率天花板已被锁死, 不能靠"加特征/抓聚集"突破.

本脚本只优化两个【数据支持、可 A/B 验证】的合法杠杆, 且仅改训练/选择策略、不改假信号:
  1) 模型瘦身 (SLIM): 更深正则化(n_estimators/max_depth 降低 + reg_alpha/lambda/min_child_weight
     + subsample<1) -> 目标: 在命中率不降的前提下降低过拟合(折间波动)与训练成本.
  2) 置信度门控覆盖 (GATED): 预测时按校准概率累计质量阈值 tau 截断候选 -> 目标: 降低无效覆盖,
     提升"每候选命中率"(per-yuan 收益代理). 注: 纯 i.i.d. 下门控可能仅省成本不增益效率,
     脚本如实报告, 不强解释.

所有变体共享同一份 baseline 特征(不含 cps), 唯一变量=优化技术, 与日循环训练机制一致.

用法:
  python scripts/optimize_yield.py --smoke                     # 小数据冒烟
  python scripts/optimize_yield.py                             # 全量 3 折 (后台建议)
  python scripts/optimize_yield.py --folds 3 --test-len 80
"""

import argparse
import json
import os
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
import time
from pathlib import Path
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

for _v in (
    "LOKY_MAX_CPU_COUNT",
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_v] = "1"

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import logging  # noqa: F401, E402  # O-32 保留历史导入

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from scripts.cps_ab_experiment import (  # noqa: E402
    HIT_BASELINE,
    POSITIONS,
    TARGET_COLS,
    _mean,
    load_data,
)
from src.core.config import ModelConfig, get_model_config  # noqa: E402
from src.core.features.engineer import FeatureConfig, FeatureEngineerV9  # noqa: E402
from src.core.models.enhanced_predictor import EnhancedPL5Predictor  # noqa: E402

FeatureConfig.load_config = lambda self: {
    k: dict(v) for k, v in FeatureConfig.DEFAULT_CONFIG.items()
}


def make_baseline_features(df: pd.DataFrame) -> pd.DataFrame:
    # 不含 cps (未达准入门); 其余默认组与日循环一致
    for k, v in FeatureConfig.DEFAULT_CONFIG.items():
        v.setdefault("enabled", True)
    FeatureConfig.DEFAULT_CONFIG["cross_period_state"]["enabled"] = False
    eng = FeatureEngineerV9(use_config=True, enable_parallel=False)
    return eng.extract_all_features(df, select_top=None, feature_selection_method="all")


def slim_config() -> "ModelConfig":
    mc = get_model_config()
    bc = mc._data["stacking"]["base_config"]
    bc.update(
        {
            "n_estimators": 70,  # 减树 (基线100)
            "max_depth": 6,  # 浅树 (基线12)
            "learning_rate": 0.05,  # 更小步长
            "reg_alpha": 2.0,  # L1 正则
            "reg_lambda": 5.0,  # L2 正则
            "min_child_weight": 10,  # 叶子最小样本权重
            "subsample": 0.8,  # 行采样<1
            "colsample_bytree": 0.8,  # 列采样<1
            "n_jobs": 1,
        }
    )
    return mc


def run_verification(pred, df_features, feature_cols, test_start, test_end):
    correct = {k: 0 for k in ("top1", "top3", "top5", "top8")}
    total = 0
    for i in range(test_start, min(test_end, len(df_features) - 1)):
        row = df_features.iloc[i]
        x = row[feature_cols].values.astype(float)
        recent = {pos: df_features[pos].values[max(0, i - 10) : i] for pos in POSITIONS}
        actual = {pos: int(df_features[pos].iloc[i + 1]) for pos in POSITIONS}
        try:
            pred_d = pred.predict(x, recent, top_k=8)
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/optimize_yield.py:L105 in run_verification: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue
        for pos in POSITIONS:
            tk = pred_d.get(pos, {}).get("top_k", [])
            for k, w in (("top1", 1), ("top3", 3), ("top5", 5), ("top8", 8)):
                if actual[pos] in tk[:w]:
                    correct[k] += 1
            total += 1
    if total == 0:
        return {k: 0.0 for k in correct}
    return {k: correct[k] / total for k in correct}


def run_verification_gated(pred, df_features, feature_cols, test_start, test_end, tau=0.6):
    """置信度门控: 每位置按返回概率降序累计, 取到累计质量>=tau 的候选为止."""
    correct = {k: 0 for k in ("top1", "top3", "top5", "top8")}
    total = 0
    cand_sum = 0
    for i in range(test_start, min(test_end, len(df_features) - 1)):
        row = df_features.iloc[i]
        x = row[feature_cols].values.astype(float)
        recent = {pos: df_features[pos].values[max(0, i - 10) : i] for pos in POSITIONS}
        actual = {pos: int(df_features[pos].iloc[i + 1]) for pos in POSITIONS}
        try:
            pred_d = pred.predict(x, recent, top_k=8)
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/optimize_yield.py:L130 in run_verification_gated: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue
        for pos in POSITIONS:
            tk = pred_d.get(pos, {}).get("top_k", [])
            pr = pred_d.get(pos, {}).get("probabilities", [])
            if not tk:
                total += 1
                continue
            order = np.argsort(pr)[::-1]
            kept, mass = [], 0.0
            for idx in order:
                kept.append(tk[idx])
                mass += float(pr[idx])
                if mass >= tau:
                    break
            for k, w in (("top1", 1), ("top3", 3), ("top5", 5), ("top8", 8)):
                if actual[pos] in kept[:w]:
                    correct[k] += 1
            cand_sum += len(kept)
            total += 1
    if total == 0:
        return {k: 0.0 for k in correct}, 0.0
    return {k: correct[k] / total for k in correct}, cand_sum / total


def train_and_eval(df, feat, folds, test_len, tag, model_config, gated=False, tau=0.6):
    n = len(df)
    res = []
    t0 = time.perf_counter()
    for f in range(folds):
        split = n - test_len * (folds - f)
        if split < 50:
            split = min(50, n - test_len - 1)
        ts, te = split, min(split + test_len, n - 1)
        if te - ts < 5:
            continue
        pred = EnhancedPL5Predictor(model_config=model_config)
        pred.fit(df.iloc[:split], feat, parallel=False)
        if gated:
            m, cands = run_verification_gated(pred, df, feat, ts, te, tau)
            m["mean_candidates"] = cands
        else:
            m = run_verification(pred, df, feat, ts, te)
        m["fold"] = f
        m["train_rows"] = int(split)
        m["test_rows"] = int(te - ts)
        res.append(m)
        line = (
            f"  [{tag}] fold{f}: train={split} test={te-ts} "
            f"t1={m['top1']:.4f} t3={m['top3']:.4f} t5={m['top5']:.4f} t8={m['top8']:.4f}"
        )
        if gated:
            line += f" cands={m['mean_candidates']:.2f}/8"
        print(line, flush=True)
    dt = time.perf_counter() - t0
    return res, dt


def std_of(results, key):
    vals = [r[key] for r in results]
    return float(np.std(vals)) if len(vals) > 1 else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folds", type=int, default=3)
    ap.add_argument("--test-len", type=int, default=80)
    ap.add_argument("--max-rows", type=int, default=0)
    ap.add_argument("--tau", type=float, default=0.6)
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--out-json", default=str(ROOT / "experiments" / "optimize_yield.json"))
    ap.add_argument("--out-html", default=str(ROOT / "experiments" / "optimize_yield.html"))
    args = ap.parse_args()
    if args.smoke:
        args.max_rows = 600
        args.folds = 1
        args.test_len = 15

    print(f"[优化A/B] 加载数据 max_rows={args.max_rows}", flush=True)
    df = load_data(args.max_rows)
    print(
        f"[优化A/B] 数据 {len(df)} 期; 折={args.folds}; 测试窗={args.test_len}; tau={args.tau}",
        flush=True,
    )

    print("[优化A/B] 构建 baseline 特征(不含cps) ...", flush=True)
    df_b = make_baseline_features(df)
    feat = [c for c in df_b.columns if c not in TARGET_COLS]
    print(f"[优化A/B] 特征数={len(feat)}", flush=True)

    KEYS = ("top1", "top3", "top5", "top8")
    prog_path = Path(args.out_json).parent / "optimize_yield_progress.json"

    def save_progress(done):
        # 每变体完成即落盘, 防后台进程被杀丢数据
        cur = {}
        if prog_path.exists():
            try:
                cur = json.loads(prog_path.read_text(encoding="utf-8"))
            except Exception:
                cur = {}
        cur.update(done)
        cur["_updated"] = time.strftime("%H:%M:%S")
        prog_path.write_text(json.dumps(cur, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- B 基线 ----
    print("\n[优化A/B] === B 基线 (默认配置, 固定 top-8) ===", flush=True)
    res_b, t_b = train_and_eval(df_b, feat, args.folds, args.test_len, "B", get_model_config())
    b_mean = {k: _mean(res_b, k) for k in KEYS}
    b_std = {k: std_of(res_b, k) for k in KEYS}
    save_progress({"B_baseline": {"mean": b_mean, "std": b_std, "train_sec": round(t_b, 1)}})

    # ---- S 瘦身(正则化) ----
    print(
        "\n[优化A/B] === S 瘦身 (正则化: n_est=70,depth=6,lr=0.05,reg,subsample) ===", flush=True
    )
    res_s, t_s = train_and_eval(df_b, feat, args.folds, args.test_len, "S", slim_config())
    s_mean = {k: _mean(res_s, k) for k in KEYS}
    s_std = {k: std_of(res_s, k) for k in KEYS}
    save_progress({"S_slim": {"mean": s_mean, "std": s_std, "train_sec": round(t_s, 1)}})

    # ---- G 门控(基于 B 模型, 预测时门控) ----
    print(f"\n[优化A/B] === G 门控 (B模型 + 累计质量 tau={args.tau}) ===", flush=True)
    res_g, t_g = train_and_eval(
        df_b, feat, args.folds, args.test_len, "G", get_model_config(), gated=True, tau=args.tau
    )
    g_mean = {k: _mean(res_g, k) for k in KEYS}
    g_cands = _mean(res_g, "mean_candidates")
    # 每候选命中率 = 命中率 / 平均候选数; 均匀随机下对任何覆盖恒=0.10(1/10数字).
    # 仅当该指标 >0.10 才说明模型排序真有技能、门控值得采用.
    g_eff = {k: g_mean[k] / g_cands for k in KEYS}
    UNIFORM_PER_CANDIDATE = 0.10

    report = {
        "config": {
            "folds": args.folds,
            "test_len": args.test_len,
            "tau": args.tau,
            "n_periods": len(df),
            "n_features": len(feat),
        },
        "hit_baseline": HIT_BASELINE,
        "B_baseline": {"mean": b_mean, "std": b_std, "train_sec": round(t_b, 1)},
        "S_slim": {
            "mean": s_mean,
            "std": s_std,
            "train_sec": round(t_s, 1),
            "config": "n_est=70,max_depth=6,lr=0.05,reg_alpha=2,reg_lambda=5,"
            "min_child_weight=10,subsample=0.8,colsample=0.8",
        },
        "G_gated": {
            "mean": g_mean,
            "mean_candidates": round(g_cands, 3),
            "efficiency_per_candidate": g_eff,
            "uniform_baseline_per_candidate": UNIFORM_PER_CANDIDATE,
            "train_sec": round(t_g, 1),
        },
    }
    # 判定
    slim_ok = all(abs(s_mean[k] - b_mean[k]) < 0.01 for k in KEYS) and (
        s_std["top3"] <= b_std["top3"] + 1e-9
    )
    slim_verdict = (
        "采用: 命中率不降且折间波动≤基线 -> 更稳更低耗"
        if slim_ok
        else "不采用: 命中率下降或波动未改善"
    )
    gated_gain = g_eff["top3"] - UNIFORM_PER_CANDIDATE  # 每候选命中率超出均匀基线
    gated_verdict = (
        f"采用: 门控每候选命中率 {g_eff['top3']:.4f} > 均匀 {UNIFORM_PER_CANDIDATE} "
        f"(+{gated_gain*100:.2f}pp@top3) -> 模型排序有真实技能"
        if gated_gain > 0.005
        else f"不采用/需外部奖级: 门控每候选命中率 {g_eff['top3']:.4f} ≈ 均匀 {UNIFORM_PER_CANDIDATE}, "
        f"纯i.i.d.下门控仅省成本、效率持平, 需奖池赔率才显增益"
    )
    report["verdict"] = {
        "slim": slim_verdict,
        "gated": gated_verdict,
        "overall": (
            "在不引入伪信号前提下, 优先采用模型瘦身(降过拟合/成本); 门控作为成本旋钮保留, "
            "待奖级/奖池数据到位后重评。"
            if slim_ok
            else "当前瘦身未达标, 维持基线; 门控作为成本旋钮保留。"
        ),
    }
    outj = Path(args.out_json)
    outj.parent.mkdir(parents=True, exist_ok=True)
    outj.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    # HTML
    def row(k):
        return (
            f"<tr><td>{k}</td><td>{b_mean[k]:.4f}</td><td>{b_std[k]:.4f}</td>"
            f"<td>{s_mean[k]:.4f}</td><td>{s_std[k]:.4f}</td>"
            f"<td>{g_mean[k]:.4f}</td><td>{g_cands:.2f}</td></tr>"
        )

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>收益优化 A/B</title><style>body{{font-family:-apple-system,'Segoe UI',sans-serif;margin:24px;color:#222;background:#fff}}
table{{border-collapse:collapse;font-size:13px}} td,th{{border:1px solid #ccc;padding:5px 9px;text-align:center}}
th{{background:#f4f4f4}} .v{{color:#0a0;font-weight:700}} .n{{color:#b00}}</style></head>
<body><h1>收益优化 A/B (数据驱动, 不依赖伪信号)</h1>
<p>数据 {len(df)} 期 ｜ 折 {args.folds} ｜ 测试窗 {args.test_len} ｜ tau={args.tau} ｜ 特征 {len(feat)} (不含cps)</p>
<table><tr><th>指标</th><th>B命中</th><th>B折波动</th><th>S命中</th><th>S折波动</th><th>G门控命中</th><th>G候选/8</th></tr>
{''.join(row(k) for k in KEYS)}</table>
<p class="v">瘦身: {slim_verdict}</p>
<p class="n">门控: {gated_verdict}</p>
<p style="color:#666">无信息参照: top1/3/5/8 = 0.10/0.30/0.50/0.80（参照点，非上限）。S训练耗时 {t_s:.1f}s vs B {t_b:.1f}s。
命中率受天花板限制, 优化价值在【稳定性(折波动)与成本(训练耗时/候选数)】。
门控每候选命中率 = 命中率/平均候选数, 均匀随机恒=0.10; 仅>0.10 才说明排序有真技能。</p>
</body></html>"""
    Path(args.out_html).write_text(html, encoding="utf-8")

    print("\n==== 收益优化 A/B 结论 ====")
    for k in KEYS:
        print(
            f"  {k}: B={b_mean[k]:.4f}(σ{b_std[k]:.4f}) S={s_mean[k]:.4f}(σ{s_std[k]:.4f}) "
            f"G={g_mean[k]:.4f}(候选{g_cands:.2f})"
        )
    print(f"  训练耗时: B={t_b:.1f}s S={t_s:.1f}s")
    print(f"  ★ 瘦身: {slim_verdict}")
    print(f"  ★ 门控: {gated_verdict}")
    print(f"  JSON: {outj}")


if __name__ == "__main__":
    main()
