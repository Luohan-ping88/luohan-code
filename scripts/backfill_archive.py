#!/usr/bin/env python3
"""一次性历史回填: 用生产式 EnhancedPL5Predictor 走窗预测最近 W 期,
把预测写入归档(按期号键控), 再对账真实开奖, 生成真实位置达成率审计。
复用 wan_top8_backtest.py 已验证的 特征+模型 路径(单次训练 + 走窗预测)。
内存安全: 并行度=1。防御式: 任何异常不影响其它任务。
"""

import os
import sys
from pathlib import Path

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

import pandas as pd  # noqa: E402

import scripts.prediction_archive as pa  # noqa: E402
from scripts.cps_ab_experiment import POSITIONS  # noqa: E402
from src.core.config import get_model_config  # noqa: E402
from src.core.features.engineer import FeatureEngineerV9  # noqa: E402
from src.core.models.enhanced_predictor import EnhancedPL5Predictor  # noqa: E402

W = 120  # 回溯期数


def main():
    print("[回填] 加载数据 ...", flush=True)
    df = pd.read_csv(ROOT / "data" / "processed" / "pl5_processed.csv")
    df["period"] = df["period"].astype(int)
    n = len(df)
    split = max(200, n - W)
    print(f"[回填] 共 {n} 期, 训练[0:{split}] 走窗预测末 {n-split} 期", flush=True)

    print("[回填] 构建特征 ...", flush=True)
    eng = FeatureEngineerV9(use_config=True, enable_parallel=False)
    df_f = eng.extract_all_features(df, select_top=None, feature_selection_method="all")
    feat = [
        c for c in df_f.columns if c not in POSITIONS and pd.api.types.is_numeric_dtype(df_f[c])
    ]
    print(f"[回填] 特征 {len(feat)} 列", flush=True)

    print("[回填] 训练生产式模型(单次) ...", flush=True)
    pred = EnhancedPL5Predictor(model_config=get_model_config())
    pred.fit(df_f.iloc[:split], feat, parallel=False)
    print("[回填] 训练完成, 开始走窗预测 ...", flush=True)

    saved = 0
    for i in range(split, n):
        test_features = df_f.iloc[i][feat].values.astype(float)
        recent = {pos: df_f[pos].values[max(0, i - 10) : i] for pos in POSITIONS}
        try:
            p = pred.predict(test_features, recent, top_k=8)
        except Exception as e:
            print(f"[回填] 期 {df['period'].iloc[i]} 预测失败: {e}", flush=True)
            continue
        preds = {}
        for pos in POSITIONS:
            pp = p.get(pos, {})
            preds[pos] = {
                "top_k": [int(x) for x in pp.get("top_k", [])[:8]],
                "probabilities": [float(x) for x in pp.get("probabilities", [])[:8]],
                "uncertainty": pp.get("uncertainty"),
                "weights_used": pp.get("weights_used"),
            }
        pa.save_prediction(
            period=int(df["period"].iloc[i]), predictions=preds, source="backfill_walkforward"
        )
        saved += 1
    print(f"[回填] 已写入 {saved} 期预测", flush=True)

    csv = ROOT / "data" / "processed" / "pl5_processed.csv"
    rec = pa.reconcile_all(str(csv))
    print(f"[回填] 对账: {rec}", flush=True)

    rep = pa.build_audit(window=W)
    print(
        f"[回填] 审计 n={rep['n_reconciled']} 最强={rep['best_position']} "
        f"最弱={rep['worst_position']}",
        flush=True,
    )
    print(f"[回填] 结论: {rep['verdict']}", flush=True)
    print(f"[回填] 完成 -> {pa.AUDIT_HTML}", flush=True)


if __name__ == "__main__":
    main()
