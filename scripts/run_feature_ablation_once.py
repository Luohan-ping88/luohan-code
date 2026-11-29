"""【R3】逐特征消融首轮/手动回填 runner。

加载生产 pkl 预测器 + 契约特征矩阵，执行一轮预算内逐特征消融，
并生成 docs/audit/ 报告。日循环内由 auto_scheduler 钩子自动轮转；
本脚本供首次播种/人工回填使用。

用法：
  PL5_FEATURE_ABLATION_PER_RUN=12 venv/Scripts/python.exe scripts/run_feature_ablation_once.py
"""

from __future__ import annotations

import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

PKL = ROOT / "models" / "enhanced_predictor_v10.pkl"
PROCESSED = ROOT / "data" / "processed" / "pl5_processed.csv"


def main() -> int:
    from src.core.features.engineer import FeatureEngineer
    from src.core.features.group_ablation import run_and_persist_feature_level
    from src.core.utils.time_utils import now_utc8

    print("[R3] 加载预测器 pkl ...")
    import types

    state = pickle.load(open(PKL, "rb"))
    if isinstance(state, dict):
        # pkl 是状态 dict（含真实 StackingEnsemble 对象）；包装成属性访问视图
        # （group_ablation 用 getattr(predictor, "stacking") 取模型）。
        predictor = types.SimpleNamespace(**state)
    else:
        predictor = state
    feature_cols = list(getattr(predictor, "feature_cols", None) or [])
    if not feature_cols:
        print("[R3] pkl 中未找到 feature_cols（契约真源），中止")
        return 1
    st = getattr(predictor, "stacking", None)
    if not isinstance(st, dict) or not st:
        print("[R3] pkl 中 stacking 不可用，中止（消融仅作用于 stacking 分支）")
        return 1
    print(f"[R3] 契约特征列: {len(feature_cols)}, stacking 位置: {sorted(st.keys())}")

    print("[R3] 加载 processed 数据 ...")
    df = pd.read_csv(PROCESSED)
    df = df.sort_values("period").reset_index(drop=True)
    print(f"[R3] 数据: {len(df)} 期 (末行 {df['period'].iloc[-1]})")

    print("[R3] 构建契约特征矩阵 (honor_contract=True, 可能命中缓存) ...")
    engineer = FeatureEngineer(use_config=True)
    df_features = engineer.extract_all_features(df, honor_contract=True)
    print(f"[R3] 特征矩阵: {df_features.shape}")

    res = run_and_persist_feature_level(
        predictor=predictor,
        engineer=engineer,
        df_features=df_features,
        feature_cols=feature_cols,
        df_history=df,
        cycle=now_utc8().strftime("%Y-%m-%d"),
    )
    n_measured = len(res.get("features", {}))
    print(f"[R3] 本轮测量 {n_measured} 列, 跳过 {len(res.get('skipped', []))}, "
          f"基线Top8={res.get('baseline_top8')}, 耗时={res.get('elapsed_s')}s")

    print("[R3] 生成报告 ...")
    import subprocess

    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "feature_ablation_report.py")],
        capture_output=True, text=True,
    )
    print(r.stdout.strip() or r.stderr.strip())
    return 0 if (n_measured > 0 or res.get("skipped") is not None) else 1


if __name__ == "__main__":
    sys.exit(main())
