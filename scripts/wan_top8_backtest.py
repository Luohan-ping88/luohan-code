#!/usr/bin/env python3
"""万位 top-8 走窗回测 — 复现客户"最近8期命中率100%"的指控

方法(复刻日循环 task_train._evaluate_validation_accuracy, 无数据泄漏):
  对窗口 W in [8,16,30,60]: 用 data[0:n-W] 训练生产式 EnhancedPL5Predictor,
  对最后 W 期逐期走窗预测 万位 top-8, 比对真实开奖, 记录逐期命中 + 聚合命中率。
  并对最后 8 期输出"真实万位 vs 模型top-8"逐项对照。

统计基线: 万位=0-9 共10个数字, top-8 = 8个候选 -> 随机命中率理论值 = 8/10 = 0.80。
  若模型无技能, 8/8=100% 的概率为 0.8^8 ≈ 16.8% (纯偶然的1/6事件, 不显著)。
  真技能需看更长窗口(>=30期)是否稳定显著 > 0.80。

用法:
  python scripts/wan_top8_backtest.py
"""

import json
import os
import sys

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

import pandas as pd  # noqa: E402

from scripts.cps_ab_experiment import POSITIONS, load_data  # noqa: E402
from src.core.config import get_model_config  # noqa: E402
from src.core.features.engineer import FeatureEngineerV9  # noqa: E402
from src.core.models.enhanced_predictor import EnhancedPL5Predictor  # noqa: E402

WAN = "wan"
WINDOWS = [8, 16, 30, 60]


def build_features(df):
    eng = FeatureEngineerV9(use_config=True, enable_parallel=False)
    return eng.extract_all_features(df, select_top=None, feature_selection_method="all")


def main():
    print("[万位回测] 加载数据 ...", flush=True)
    df = load_data(0)
    n = len(df)
    print(
        f"[万位回测] 数据 {n} 期; 真实万位(末8期) = " f"{list(df[WAN].iloc[-8:].astype(int))}",
        flush=True,
    )

    print("[万位回测] 构建生产式特征(309列, 不含cps) ...", flush=True)
    df_f = build_features(df)
    feat = [
        c for c in df_f.columns if c not in POSITIONS and pd.api.types.is_numeric_dtype(df_f[c])
    ]

    report = {
        "n_periods": n,
        "theory_baseline_top8": 0.80,
        "actual_wan_last8": [int(x) for x in df[WAN].iloc[-8:]],
        "windows": [],
        "last8_detail": None,
    }

    for W in WINDOWS:
        split = n - W
        if split < 50:
            print(f"[万位回测] W={W} 跳过(数据不足)", flush=True)
            continue
        print(f"[万位回测] === 窗口 W={W}: 训练[0:{split}] 预测末{W}期 ===", flush=True)
        pred = EnhancedPL5Predictor(model_config=get_model_config())
        pred.fit(df_f.iloc[:split], feat, parallel=False)

        hits = []  # 逐期 万位 top8 是否命中
        detail = []  # 末8期: 期号/真实/预测top8
        correct8 = 0
        for i in range(split, min(n - 1, split + W)):
            test_features = df_f.iloc[i][feat].values.astype(float)
            recent_data = {pos: df_f[pos].values[max(0, i - 10) : i] for pos in POSITIONS}
            actual = int(df_f[WAN].iloc[i + 1])
            try:
                p = pred.predict(test_features, recent_data, top_k=8)
            except Exception:
                get_logger(__name__).warning('[silent-except] scripts/wan_top8_backtest.py:L92 in main: Exception 异常被静默吞掉，已留痕', exc_info=True)
                continue
            top8 = p.get(WAN, {}).get("top_k", [])
            hit = actual in top8
            hits.append(1 if hit else 0)
            correct8 += 1 if hit else 0
            if (n - 1 - i) <= 8:  # 最近8期明细
                detail.append(
                    {
                        "period": int(df_f.index[i + 1]) if df_f.index.dtype != object else i + 1,
                        "actual_wan": actual,
                        "pred_top8": [int(x) for x in top8[:8]],
                        "hit": bool(hit),
                    }
                )
        rate = correct8 / len(hits) if hits else 0.0
        # 二项检验: H0: p=0.80
        k = sum(hits)
        m = len(hits)
        # 双侧p: P(X>=k) + P(X<=k) 近似用 scipy 若可用
        pval = None
        try:
            from scipy import stats

            pval = float(2 * min(stats.binom.cdf(k, m, 0.8), 1 - stats.binom.cdf(k - 1, m, 0.8)))
        except Exception as e:
            import sys as _sw
            print(f"[wan_top8_backtest.py:L118] 静默异常已留痕: {e!r}", file=_sw.stderr)
        rec = {
            "window": W,
            "n_test": m,
            "hits": k,
            "hit_rate_top8": round(rate, 4),
            "vs_baseline_0.80": round(rate - 0.80, 4),
            "binom_p_vs_0.80": round(pval, 4) if pval is not None else None,
        }
        report["windows"].append(rec)
        print(
            f"[万位回测] W={W}: 命中 {k}/{m} = {rate:.4f} "
            f"(Δ基线 {rate-0.80:+.4f}, 二项p={pval})",
            flush=True,
        )
        if W == 8:
            report["last8_detail"] = detail

    report["verdict"] = (
        "若各窗口命中率≈0.80且二项p>0.05 -> 万位top8=100% over 8期属随机偶然(1/6事件), "
        "不证明模型对万位有预测技能; 仅说明短窗口观察易放大偶然。"
    )
    out = ROOT / "experiments" / "wan_top8_backtest.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[万位回测] 完成 -> {out}")


if __name__ == "__main__":
    main()
