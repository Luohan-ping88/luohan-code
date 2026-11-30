#!/usr/bin/env python3
"""跨期位置动态交互依赖 (cross_period_state) 训练 A/B 实验 (客户建议 V-cps)

目标: 在"日循环真实的训练 + 预测验证"机制下，隔离检验开启 cross_period_state
特征组是否实际改善"策略/模式效果"(top-1/3/5/8 命中率)。

设计(隔离, 不污染生产):
  - 用两个独立 FeatureEngineer 实例(各自独立缓存)分别构建:
      * baseline : 不含 cross_period_state 特征
      * experiment: 含 cross_period_state 特征 (feature_cols_ON = baseline + cps_cols)
    -> 唯一变量就是 cps 特征，其余训练/验证代码与日循环完全一致
  - 复刻 task_train 的 _evaluate_validation_accuracy: 单次训练 + 最近窗口走窗回测
  - 支持多折走窗(--folds) 以稳定估计；默认 1 折(对齐日循环单次训练验证)
  - 内存安全: 进程内设置 LOKY/OMP/OPENBLAS/MKL/NUMEXPR 并行度=1，fit(parallel=False)

用法:
  python scripts/cps_ab_experiment.py --smoke            # 小数据 API 冒烟
  python scripts/cps_ab_experiment.py                   # 全量 A/B (后台建议)
  python scripts/cps_ab_experiment.py --folds 3 --test-len 30
"""

import argparse
import json
import os
import sys

# ---------- 内存安全模式 (必须在导入重计算库前设置) ----------
# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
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

from src.core.config import get_model_config  # noqa: E402
from src.core.features.engineer import FeatureConfig, FeatureEngineerV9  # noqa: E402
from src.core.models.enhanced_predictor import EnhancedPL5Predictor  # noqa: E402

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
TARGET_COLS = ["date", "period", "full_number", "parse_line", "wan", "qian", "bai", "shi", "ge"]
HIT_BASELINE = {"top1": 0.10, "top3": 0.30, "top5": 0.50, "top8": 0.80}

# 让 FeatureConfig 忽略磁盘文件, 完全由 DEFAULT_CONFIG 控制(便于隔离切换)
FeatureConfig.load_config = lambda self: {
    k: dict(v) for k, v in FeatureConfig.DEFAULT_CONFIG.items()
}


def _set_cps_enabled(flag: bool):
    for k, v in FeatureConfig.DEFAULT_CONFIG.items():
        v.setdefault("enabled", True)
    FeatureConfig.DEFAULT_CONFIG["cross_period_state"]["enabled"] = flag


def make_engine(enable_cps: bool) -> FeatureEngineerV9:
    _set_cps_enabled(enable_cps)
    return FeatureEngineerV9(use_config=True, enable_parallel=False)


def load_data(max_rows: int = 0) -> pd.DataFrame:
    p = ROOT / "data" / "processed" / "pl5_processed.csv"
    df = pd.read_csv(p)
    for c in POSITIONS:
        df[c] = df[c].astype("int64")
    if max_rows and len(df) > max_rows:
        df = df.iloc[-max_rows:].reset_index(drop=True)
    return df


def build_features(df: pd.DataFrame, enable_cps: bool) -> pd.DataFrame:
    eng = make_engine(enable_cps)
    return eng.extract_all_features(df, select_top=None, feature_selection_method="all")


def run_verification(
    predictor: EnhancedPL5Predictor,
    df_features: pd.DataFrame,
    feature_cols: list,
    test_start: int,
    test_end: int,
) -> dict:
    """复刻 task_train._evaluate_validation_accuracy (top-1/3/5/8)"""
    correct = {k: 0 for k in ("top1", "top3", "top5", "top8")}
    total = 0
    for i in range(test_start, min(test_end, len(df_features) - 1)):
        test_row = df_features.iloc[i]
        test_features = test_row[feature_cols].values.astype(float)
        recent_data = {pos: df_features[pos].values[max(0, i - 10) : i] for pos in POSITIONS}
        actual = {pos: int(df_features[pos].iloc[i + 1]) for pos in POSITIONS}
        try:
            pred = predictor.predict(test_features, recent_data, top_k=8)
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/cps_ab_experiment.py:L102 in run_verification: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue
        for pos in POSITIONS:
            top_k = pred.get(pos, {}).get("top_k", [])
            if actual[pos] in top_k[:1]:
                correct["top1"] += 1
            if actual[pos] in top_k[:3]:
                correct["top3"] += 1
            if actual[pos] in top_k[:5]:
                correct["top5"] += 1
            if actual[pos] in top_k[:8]:
                correct["top8"] += 1
            total += 1
    if total == 0:
        return {k: 0.0 for k in correct}
    return {k: correct[k] / total for k in correct}


def train_and_eval(
    df_features: pd.DataFrame, feature_cols: list, folds: int, test_len: int, tag: str
) -> list:
    n = len(df_features)
    results = []
    for f in range(folds):
        # 折点: 训练 [0:split], 测试 [split : split+test_len]
        split = n - test_len * (folds - f)
        if split < 50:
            split = min(50, n - test_len - 1)
        test_start = split
        test_end = min(split + test_len, n - 1)
        if test_end - test_start < 5:
            continue
        pred = EnhancedPL5Predictor(model_config=get_model_config())
        pred.fit(df_features.iloc[:split], feature_cols, parallel=False)
        metrics = run_verification(pred, df_features, feature_cols, test_start, test_end)
        metrics["fold"] = f
        metrics["train_rows"] = int(split)
        metrics["test_rows"] = int(test_end - test_start)
        results.append(metrics)
        print(
            f"  [{tag}] fold{f}: train={split} test={test_end-test_start} "
            f"top1={metrics['top1']:.4f} top3={metrics['top3']:.4f} "
            f"top5={metrics['top5']:.4f} top8={metrics['top8']:.4f}",
            flush=True,
        )
    return results


def _mean(results: list, key: str) -> float:
    return float(np.mean([r[key] for r in results])) if results else 0.0


def _bar_svg(off: dict, on: dict) -> str:
    labels = ["top1", "top3", "top5", "top8"]
    W, H = 520, 240
    maxv = 1.0
    bw = 40
    groups = 4
    gap = (W - 2 * 40 - groups * bw) / (groups + 1)
    parts = [f'<rect x="0" y="0" width="{W}" height="{H}" fill="#fafafa"/>']
    for gi, lab in enumerate(labels):
        x0 = 40 + gap * (gi + 1) + bw * gi
        vo = off[lab] / maxv * (H - 60)
        vn = on[lab] / maxv * (H - 60)
        ybase = H - 30
        parts.append(
            f'<rect x="{x0:.1f}" y="{ybase-vo:.1f}" width="{bw}" height="{vo:.1f}" fill="#888"/>'
        )
        parts.append(
            f'<rect x="{x0+bw+6:.1f}" y="{ybase-vn:.1f}" width="{bw}" height="{vn:.1f}" fill="#0078c8"/>'
        )
        parts.append(
            f'<text x="{x0+bw/2:.1f}" y="{ybase+14:.1f}" font-size="11" text-anchor="middle" fill="#333">{lab}</text>'
        )
    parts.append(
        f'<rect x="40" y="20" width="{bw}" height="10" fill="#888"/><text x="40+bw+6" y="29" font-size="11" fill="#333">OFF</text>'
    )
    parts.append(
        f'<rect x="120" y="20" width="{bw}" height="10" fill="#0078c8"/><text x="120+bw+6" y="29" font-size="11" fill="#333">ON(cps)</text>'
    )
    return (
        (
            "<svg viewBox='0 0 %d %d' xmlns='http://www.w3.org/2000/svg' style='max-width:100%%;'>"
            % (W, H)
        )
        + "".join(parts)
        + "</svg>"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folds", type=int, default=1)
    ap.add_argument("--test-len", type=int, default=60)
    ap.add_argument("--max-rows", type=int, default=0, help="0=全量; >0=仅取最后N期(冒烟用)")
    ap.add_argument("--smoke", action="store_true", help="小数据快速 API 冒烟")
    ap.add_argument("--out-json", default=str(ROOT / "experiments" / "cps_ab_result.json"))
    ap.add_argument("--out-html", default=str(ROOT / "experiments" / "cps_ab_result.html"))
    args = ap.parse_args()

    if args.smoke:
        args.max_rows = 600
        args.folds = 1
        args.test_len = 15

    print(f"[A/B] 加载数据 max_rows={args.max_rows} ...", flush=True)
    df = load_data(args.max_rows)
    print(f"[A/B] 数据 {len(df)} 期", flush=True)

    print("[A/B] 构建 baseline(不含cps) 特征 ...", flush=True)
    df_off = build_features(df, False)
    print("[A/B] 构建 experiment(含cps) 特征 ...", flush=True)
    df_on = build_features(df, True)

    cps_cols = [c for c in df_on.columns if c not in df_off.columns]
    feat_off = [c for c in df_off.columns if c not in TARGET_COLS]
    feat_on = feat_off + cps_cols
    print(
        f"[A/B] baseline特征={len(feat_off)}  cps特征={len(cps_cols)}  experiment特征={len(feat_on)}",
        flush=True,
    )

    print("[A/B] === 训练+验证 OFF(baseline) ===", flush=True)
    res_off = train_and_eval(df_off, feat_off, args.folds, args.test_len, "OFF")
    print("[A/B] === 训练+验证 ON(experiment) ===", flush=True)
    res_on = train_and_eval(df_on, feat_on, args.folds, args.test_len, "ON")

    summary = {
        "config": {
            "folds": args.folds,
            "test_len": args.test_len,
            "n_periods": len(df),
            "cps_feature_count": len(cps_cols),
        },
        "off_mean": {k: _mean(res_off, k) for k in ("top1", "top3", "top5", "top8")},
        "on_mean": {k: _mean(res_on, k) for k in ("top1", "top3", "top5", "top8")},
        "hit_baseline": HIT_BASELINE,
        "off_folds": res_off,
        "on_folds": res_on,
    }
    # 提升量 (ON - OFF) 与相对 i.i.d. 基线的距离
    delta = {
        k: summary["on_mean"][k] - summary["off_mean"][k] for k in ("top1", "top3", "top5", "top8")
    }
    summary["delta_on_minus_off"] = delta
    best = max(delta, key=lambda k: abs(delta[k]))
    if abs(delta[best]) < 0.01:
        verdict = "NO_EVIDENCE"
        reason = (
            f"开启 cps 后各 top-k 命中率变化均 <1pp(最大 {best}={delta[best]*100:+.2f}pp)，"
            f"与 i.i.d. 检验基线下 cps 未显出可检测增益的预期一致 → 未达准入门，不纳入生产模型。"
        )
    else:
        verdict = "REVIEW"
        reason = (
            f"开启 cps 后 {best} 变化 {delta[best]*100:+.2f}pp，偏离较小但存在，"
            f"需在小规模样本外回测中确认稳定性后再决策。"
        )
    summary["verdict"] = verdict
    summary["reason"] = reason

    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>cps A/B 实验</title><style>body{{font-family:-apple-system,'Segoe UI',sans-serif;margin:24px;color:#222;}}
table{{border-collapse:collapse;font-size:13px;}} td,th{{border:1px solid #ccc;padding:4px 8px;}}</style></head>
<body><h1>cross_period_state 训练 A/B 实验</h1>
<p>{reason}</p>
<h3>top-k 命中率对比 (OFF=baseline, ON=含cps)</h3>
{_bar_svg(summary['off_mean'], summary['on_mean'])}
<table><tr><th>指标</th><th>OFF</th><th>ON(cps)</th><th>Δ</th><th>i.i.d 基线</th></tr>
{''.join(f"<tr><td>{k}</td><td>{summary['off_mean'][k]:.4f}</td><td>{summary['on_mean'][k]:.4f}</td><td>{delta[k]*100:+.2f}pp</td><td>{HIT_BASELINE[k]:.2f}</td></tr>" for k in ('top1','top3','top5','top8'))}
</table>
<p style="color:#666;margin-top:16px;">折数={args.folds} 测试窗={args.test_len} 期数={len(df)} cps特征={len(cps_cols)}</p>
</body></html>"""
    Path(args.out_html).write_text(html, encoding="utf-8")

    print("\n==== cross_period_state 训练 A/B 结论 ====")
    print(
        "  OFF : "
        + " ".join(f"{k}={summary['off_mean'][k]:.4f}" for k in ("top1", "top3", "top5", "top8"))
    )
    print(
        "  ON  : "
        + " ".join(f"{k}={summary['on_mean'][k]:.4f}" for k in ("top1", "top3", "top5", "top8"))
    )
    print(
        "  Δ   : "
        + " ".join(f"{k}={delta[k]*100:+.2f}pp" for k in ("top1", "top3", "top5", "top8"))
    )
    print(f"  ★ 判定: {verdict}")
    print(f"  {reason}")
    print(f"  JSON: {out_json}")
    return summary


if __name__ == "__main__":
    main()
