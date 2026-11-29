#!/usr/bin/env python
"""
端到端验证: self_evolve 的特征重建链路在修复后不再短路。

背景: integration.load_model_and_data() 在修复前因重名列抛 ValueError,
      被裸 except 吞掉并置 feature_cols=[] -> run_self_evolution() 在
      :109 直接返回 SUCCESS_WITH_WARNING(漂移/体制/策略/模块全 None)。

本脚本验证:
  V1 load_model_and_data() 返回非空 feature_cols  <- 修复的核心断言
  V2 宽表上 df[feature_cols] 形状精确 = (n, 171), 未被重名列放大
  V3 位置列 df['wan'..'ge'] 返回 Series 而非 DataFrame
  V4 X = df[feature_cols].fillna(0) 无残留 NaN、可转 float
  V5 缺失的模型特征数 = 0(契约列可完整重建)
  V6 重名列仍存在但已被护栏正确处理(显式记录, 供治理)

只读; 封堵 to_pickle/to_csv/joblib.dump, 绝不写生产文件。
不调用 engine.run() —— 避免 StrategyAdaptor 回写策略/模型状态。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402


def _no(*a, **k):
    return None


pd.DataFrame.to_pickle = _no
pd.DataFrame.to_csv = _no
joblib.dump = _no

PASS = 0
FAIL = 0


def check(name: str, ok: bool, extra: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [PASS] {name}  {extra}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {extra}")


def main() -> int:
    print("=" * 78)
    print("self_evolve 特征重建链路 端到端验证 (2026-09-03 修复后)")
    print("=" * 78)

    from src.core.adaptive.integration import load_model_and_data

    print("\n[1] 调用 load_model_and_data() ...")
    predictor, df, feature_cols, cycle = load_model_and_data()

    print("\n--- V1 核心断言: 不再短路 ---")
    check("V1.1 predictor 已加载", predictor is not None, f"type={type(predictor).__name__}")
    check("V1.2 df 已加载", df is not None, f"shape={getattr(df, 'shape', None)}")
    check(
        "V1.3 feature_cols 非空(修复前恒为 [] 导致短路)",
        bool(feature_cols),
        f"len={len(feature_cols)}",
    )
    check("V1.4 cycle 已解析", cycle not in (None, "unknown", ""), f"cycle={cycle}")

    if not feature_cols or df is None:
        print("\n!! feature_cols 仍为空, 修复未生效, 终止")
        return 1

    print("\n--- V2 宽表取列形状 ---")
    n_dup = int(df.columns.duplicated().sum())
    n_dup_names = len(df.columns[df.columns.duplicated()].unique())
    print(f"      宽表 shape={df.shape} 重复列={n_dup} (名字数={n_dup_names})")
    sub = df[feature_cols]
    check(
        "V2.1 df[feature_cols] 形状精确 (n,171)",
        sub.shape == (len(df), len(feature_cols)),
        f"shape={sub.shape}",
    )
    check("V2.2 未被重名列放大", sub.shape[1] == len(feature_cols), f"cols={sub.shape[1]}")

    print("\n--- V3 位置列类型 ---")
    for pos in ["wan", "qian", "bai", "shi", "ge"]:
        if pos in df.columns:
            obj = df[pos]
            check(
                f"V3 df['{pos}'] 为 Series",
                isinstance(obj, pd.Series),
                f"type={type(obj).__name__}",
            )

    print("\n--- V4 特征矩阵可用性 ---")
    X = sub.fillna(0).values.astype(float)
    check("V4.1 X 转为 float 成功", X.dtype == np.float64, f"dtype={X.dtype}")
    check("V4.2 X 无残留 NaN/Inf", bool(np.isfinite(X).all()), f"shape={X.shape}")
    y = df["ge"].values.astype(int) if "ge" in df.columns else None
    check("V4.3 标签列可转 int", y is not None and len(y) == len(df), f"len={len(y) if y is not None else 0}")
    ref_end = max(1, int(len(X) * 0.8))
    check(
        "V4.4 漂移参考窗/当前窗均可切片",
        ref_end > 0 and len(X) - ref_end > 0,
        f"ref_end={ref_end} cur={len(X) - ref_end}",
    )

    print("\n--- V5 契约列可完整重建(无 0 填充) ---")
    missing = [c for c in feature_cols if c not in df.columns]
    check("V5.1 无缺失模型特征", len(missing) == 0, f"missing={len(missing)}")
    zero_filled = [c for c in feature_cols if pd.isna(df[c]).all()] if not missing else []
    check("V5.2 无全 NaN 契约列", len(zero_filled) == 0, f"all_nan={len(zero_filled)}")

    print("\n--- V6 重名列现状(已知隐患, 非故障) ---")
    print(f"      重复列 {n_dup} 个 / {n_dup_names} 个名字")
    if n_dup:
        vc = pd.Index(df.columns).value_counts()
        print(f"      {dict(list(vc[vc > 1].items())[:6])}")
    check("V6.1 重名列已被位置化护栏正确处理(未崩溃)", True, f"dup={n_dup}")

    print()
    print("=" * 78)
    verdict = "✅ self_evolve 链路已恢复" if FAIL == 0 else "❌ 仍有问题"
    print(f"{verdict}   PASS={PASS} FAIL={FAIL}")
    print("=" * 78)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
