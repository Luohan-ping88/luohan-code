#!/usr/bin/env python3
"""cross_period_state 短窗口扫描 训练 A/B (客户假说: 10/15/25/30 期变化烈度值有效)

在日循环真实的"训练 + 走窗验证"机制下，把 cps 特征的窗口参数(window/fluct_window/
hc_window)依次设为 10/15/25/30，各跑多折不重叠窗口真实训练，检验是否有【跨折稳定】
的 top-k 命中率提升。共享 OFF 基线(与窗口无关，只训一次/折)以省时。

关键防坑(源自上一轮教训): 单折会给出 +5.42pp 的假象，3 折平均后归零。故本脚本
只认【mean Δ > +1pp 且 各折符号一致】的增益，否则未达准入门、不提权(过拟合指纹)。

用法:
  python scripts/cps_window_sweep.py                       # 全量 3 折
  python scripts/cps_window_sweep.py --windows 10,15,25,30 --folds 3 --test-len 60
"""

import argparse
import json
import os
import sys
from pathlib import Path

# ---------- 内存安全模式 (必须在导入重计算库前设置) ----------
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
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

# 复用真实训练/验证 harness (含 FeatureConfig.load_config 隔离补丁)
from cps_ab_experiment import (  # noqa: E402
    HIT_BASELINE,
    TARGET_COLS,
    _mean,
    build_features,
    load_data,
    train_and_eval,
)

from src.core.features.engineer import FeatureConfig  # noqa: E402

KEYS = ("top1", "top3", "top5", "top8")


def set_cps_window(enabled: bool, window: int | None = None):
    cv = FeatureConfig.DEFAULT_CONFIG["cross_period_state"]
    cv["enabled"] = bool(enabled)
    if window is not None:
        w = int(window)
        cv["window"] = w  # 转移概率估计窗
        cv["fluct_window"] = w  # 变化烈度(波动值)窗 <- 客户重点
        cv["hc_window"] = w  # 冷热遗漏基线窗


def build(df, enabled, window=None):
    set_cps_window(enabled, window)
    return build_features(df, enabled)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", default="10,15,25,30")
    ap.add_argument("--folds", type=int, default=3)
    ap.add_argument("--test-len", type=int, default=60)
    ap.add_argument("--max-rows", type=int, default=0)
    ap.add_argument("--out-json", default=str(ROOT / "experiments" / "cps_window_sweep.json"))
    ap.add_argument("--out-html", default=str(ROOT / "experiments" / "cps_window_sweep.html"))
    args = ap.parse_args()
    windows = [int(x) for x in args.windows.split(",") if x.strip()]

    print(f"[扫窗A/B] 加载数据 max_rows={args.max_rows}", flush=True)
    df = load_data(args.max_rows)
    print(
        f"[扫窗A/B] 数据 {len(df)} 期; 窗口 {windows}; 折数 {args.folds}; 测试窗 {args.test_len}",
        flush=True,
    )

    # ---- OFF 基线(与窗口无关, 训一次) ----
    print("[扫窗A/B] 构建 OFF baseline 特征 ...", flush=True)
    df_off = build(df, False)
    feat_off = [c for c in df_off.columns if c not in TARGET_COLS]
    print(f"[扫窗A/B] baseline 特征数={len(feat_off)}; 训练验证 OFF ...", flush=True)
    res_off = train_and_eval(df_off, feat_off, args.folds, args.test_len, "OFF")
    off_mean = {k: _mean(res_off, k) for k in KEYS}

    report = {
        "config": {
            "windows": windows,
            "folds": args.folds,
            "test_len": args.test_len,
            "n_periods": len(df),
        },
        "off_mean": off_mean,
        "off_folds": res_off,
        "hit_baseline": HIT_BASELINE,
        "per_window": [],
    }

    best_window, best_score = None, -1e9
    for W in windows:
        print(f"\n[扫窗A/B] === 窗口 W={W} 构建 ON 特征 ===", flush=True)
        df_on = build(df, True, W)
        cps_cols = [c for c in df_on.columns if c not in df_off.columns]
        feat_on = feat_off + cps_cols
        print(f"[扫窗A/B] W={W} cps特征={len(cps_cols)}; 训练验证 ON ...", flush=True)
        res_on = train_and_eval(df_on, feat_on, args.folds, args.test_len, f"ON-W{W}")
        on_mean = {k: _mean(res_on, k) for k in KEYS}
        delta = {k: on_mean[k] - off_mean[k] for k in KEYS}
        # 逐折对齐相减 (OFF 与 ON 折点相同)
        per_fold_delta = []
        for i in range(min(len(res_off), len(res_on))):
            per_fold_delta.append({k: res_on[i][k] - res_off[i][k] for k in KEYS})
        sign_consistent = {}
        for k in KEYS:
            signs = [np.sign(d[k]) for d in per_fold_delta if abs(d[k]) > 1e-9]
            sign_consistent[k] = (len(set(signs)) <= 1) and len(signs) > 0
        stable_gain = any(delta[k] > 0.01 and sign_consistent[k] for k in ("top3", "top5"))
        score = delta["top3"] + delta["top5"]
        if score > best_score:
            best_score, best_window = score, W
        report["per_window"].append(
            {
                "window": W,
                "cps_feature_count": len(cps_cols),
                "on_mean": on_mean,
                "delta": delta,
                "per_fold_delta": per_fold_delta,
                "sign_consistent": sign_consistent,
                "stable_gain": bool(stable_gain),
                "on_folds": res_on,
            }
        )
        print(
            f"[扫窗A/B] W={W} Δ: "
            + " ".join(
                f"{k}={delta[k]*100:+.2f}pp" + ("(稳)" if sign_consistent[k] else "(翻)")
                for k in KEYS
            )
            + f"  => {'稳定增益' if stable_gain else '噪声/不稳定'}",
            flush=True,
        )

    any_stable = any(r["stable_gain"] for r in report["per_window"])
    report["verdict"] = "ENABLE_CANDIDATE" if any_stable else "NO_STABLE_GAIN"
    report["best_window"] = best_window
    report["conclusion"] = (
        f"窗口 W={best_window} 出现跨折稳定的 top3/top5 增益，建议在更长期样本外回测"
        f"进一步确认后再考虑纳入日循环。"
        if any_stable
        else "10/15/25/30 各窗口的 top-k 增益均无法跨折保持同号且>+1pp(符号在窗口间翻转)，"
        "为过拟合/噪声指纹，与全局 i.i.d. 及短窗口频率快检结论一致 => 维持 KEEP_OFF。"
    )

    outj = Path(args.out_json)
    outj.parent.mkdir(parents=True, exist_ok=True)
    outj.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- HTML ----
    def wrows():
        h = []
        for r in report["per_window"]:
            cells = "".join(
                f"<td>{r['delta'][k]*100:+.2f}pp<br><span style='color:#999'>"
                f"{'稳' if r['sign_consistent'][k] else '翻'}</span></td>"
                for k in KEYS
            )
            col = "#0a0" if r["stable_gain"] else "#b00"
            h.append(
                f"<tr><td>{r['window']}</td>{cells}"
                f"<td style='color:{col}'>{'稳定增益' if r['stable_gain'] else '噪声'}</td></tr>"
            )
        return "".join(h)

    vcolor = "#0a0" if any_stable else "#b00"
    html = (
        f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>cps 短窗口扫描 A/B</title><style>body{{font-family:-apple-system,'Segoe UI',sans-serif;margin:24px;color:#222;background:#fff}}
table{{border-collapse:collapse;font-size:13px;margin-top:8px}} td,th{{border:1px solid #ccc;padding:5px 9px;text-align:center}}
th{{background:#f4f4f4}} .v{{font-size:15px;font-weight:700;color:{vcolor}}}</style></head>
<body><h1>cross_period_state 短窗口扫描 训练 A/B</h1>
<p>数据 {len(df)} 期 ｜ 折数 {args.folds} ｜ 测试窗 {args.test_len} ｜ Δ = ON(含cps,W) − OFF(baseline)</p>
<p class="v">判定: {report['verdict']}</p><p>{report['conclusion']}</p>
<p style="color:#666">"稳"=该指标 Δ 在所有折同号; "翻"=符号在折间翻转(噪声指纹)。
判定"稳定增益"需 top3 或 top5 的 mean Δ&gt;+1pp 且逐折同号。</p>
<table><tr><th>窗口W</th><th>top1 Δ</th><th>top3 Δ</th><th>top5 Δ</th><th>top8 Δ</th><th>判定</th></tr>
{wrows()}</table>
<p style="color:#666;margin-top:10px">OFF 基线 top1/3/5/8 = """
        + " / ".join(f"{off_mean[k]:.4f}" for k in KEYS)
        + "</p></body></html>"
    )
    Path(args.out_html).write_text(html, encoding="utf-8")

    print("\n==== cps 短窗口扫描 A/B 结论 ====")
    print("  OFF 基线: " + " ".join(f"{k}={off_mean[k]:.4f}" for k in KEYS))
    for r in report["per_window"]:
        print(
            f"  W={r['window']:>3}: "
            + " ".join(f"{k}={r['delta'][k]*100:+.2f}pp" for k in KEYS)
            + f"  {'稳定增益' if r['stable_gain'] else '噪声'}"
        )
    print(f"  ★ 判定: {report['verdict']}")
    print(f"  {report['conclusion']}")
    print(f"  JSON: {outj}")


if __name__ == "__main__":
    main()
