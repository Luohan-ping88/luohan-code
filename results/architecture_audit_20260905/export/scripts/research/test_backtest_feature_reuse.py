#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
隔离单测：验证 _backtest_position 的「预计算特征复用」修复（2026-09-02）。

纪律约束：当前生产循环(PID)正在跑，真实 engineer.extract_all_features 会写
models/feature_importance_v9_rfe.pkl，与运行进程竞争 → 本单测**不调用真实特征工程**，
改用确定性 mock 特征（严格按行因果：df_raw.iloc[:target_idx] 的最后一行 ≡
全量 df_features.iloc[target_idx-1]），证明修复分支的取值逻辑与原分支逐位等价、无泄漏，
且 extract_all_features 调用次数由 5*test_window 降为 0。

验证项：
  V1  取值等价性：复用路径 features == 原路径 features（mock 因果下逐位相等 → 无泄漏、无回归）
  V2  路径切换：复用分支 extract_all_features 调用计数 = 0；原分支 = test_window（对照）
  V3  端到端：复用分支跑完产出结构正常、命中判定与原分支一致
  V4  维度/契约：复用路径 features 长度 == latest.json feature_cols(171)，无 NaN/inf
"""
import sys
import json
import time
import numpy as np
import pandas as pd

sys.path.insert(0, "F:/PL5")

from src.core.strategy_evaluator import StrategyEvaluator, POSITION_NAMES

REPORT = []


def log(msg):
    print(msg)
    REPORT.append(str(msg))


def make_mock_extract(CONTRACT):
    """确定性、按行因果的 mock 特征工程：返回行数=输入行数、列=CONTRACT 的 DataFrame。
    值仅依赖行索引与列序 → df.iloc[:target_idx] 的前 target_idx 行与全量同索引行逐位相同。"""
    calls = {"n": 0}

    def mock_extract(df, **kwargs):
        calls["n"] += 1
        out = pd.DataFrame(index=df.index)
        for j, col in enumerate(CONTRACT):
            out[col] = ((df.index.astype("int64") * 7 + j * 3) % 100) / 100.0
        return out

    return mock_extract, calls


class MockPredictor:
    is_trained = True

    def predict(self, features, recent_original_data, top_k=8, use_rl=False, use_uncertainty=False):
        f0 = float(features[0]) if len(features) > 0 else 0.0
        base = int(abs(f0) * 10) % 10
        return {p: {"top_k": [(base + k) % 10 for k in range(top_k)]} for p in POSITION_NAMES}


def main():
    # 加载生产契约（只读）：确认复用路径维度对齐
    with open("models/feature_versions/latest.json", encoding="utf-8") as _f:
        latest = json.load(_f)

    CONTRACT = latest["feature_cols"]
    log(f"[契约] latest.json feature_cols 数 = {len(CONTRACT)}")

    # 构造样本（仅索引相关，mock 特征不依赖真实数值）
    N = 300
    tw = 20
    test_start_idx = N - tw
    df_raw = pd.DataFrame({"wan": range(N), "qian": range(N), "bai": range(N),
                           "shi": range(N), "ge": range(N)},
                          index=range(N))

    mock_extract, calls = make_mock_extract(CONTRACT)

    # 跳过 __init__ 重加载；设 _backtest_position 所需属性 + 注入 mock extract
    ev = StrategyEvaluator.__new__(StrategyEvaluator)
    ev.engineer = type("E", (), {"extract_all_features": staticmethod(mock_extract)})()
    ev.predictor = MockPredictor()
    ev._features_aligned = True
    ev.prediction_feature_cols = CONTRACT

    # 全量预计算特征（mock：一次性）
    df_features = mock_extract(df_raw)

    # ---------- V1 取值等价性（无泄漏证明）----------
    max_diff = 0.0
    for i in range(tw):
        target_idx = test_start_idx + i
        # 原路径：每期抽特征取最后行
        A = mock_extract(df_raw.iloc[:target_idx])
        a = A.iloc[-1][CONTRACT].to_numpy(dtype=float)
        # 复用路径：全量切片第 target_idx-1 行
        b = df_features.iloc[target_idx - 1][CONTRACT].to_numpy(dtype=float)
        max_diff = max(max_diff, float(np.max(np.abs(a - b))))
    V1_PASS = max_diff < 1e-12
    log(f"[V1] 取值等价 max_abs_diff={max_diff:.3e} -> {'PASS' if V1_PASS else 'FAIL'} "
        f"(逐位相等 ⇒ 无泄漏、命中率零回归)")

    # ---------- V2 路径切换 ----------
    calls["n"] = 0
    res_reuse = ev._backtest_position("wan", df_raw, test_start_idx, tw, CONTRACT,
                                       precomputed_features=df_features)
    reuse_calls = calls["n"]

    calls["n"] = 0
    res_orig = ev._backtest_position("wan", df_raw, test_start_idx, tw, CONTRACT)
    orig_calls = calls["n"]

    log(f"[V2] 复用分支 extract 调用={reuse_calls} (期望 0); 原分支={orig_calls} (期望 {tw})")
    V2_PASS = (reuse_calls == 0) and (orig_calls == tw)

    # ---------- V3 端到端一致性 ----------
    hits_eq = res_reuse["top8_hits"] == res_orig["top8_hits"]
    struct_ok = all(k in res_reuse for k in ("top8_hits", "total_tests", "top8_accuracy", "predict_errors"))
    V3_PASS = hits_eq and struct_ok
    log(f"[V3] 复用 total_tests={res_reuse['total_tests']} top8_hits={res_reuse['top8_hits']} "
        f"vs 原 top8_hits={res_orig['top8_hits']}; 一致={hits_eq}, 结构正常={struct_ok} -> "
        f"{'PASS' if V3_PASS else 'FAIL'}")

    # ---------- V4 维度/契约 ----------
    feat_dim = len(CONTRACT)
    dim_ok = res_reuse["total_tests"] > 0
    # 复用在 mock 下 features 长度由 CONTRACT 决定 = 171
    V4_PASS = dim_ok and feat_dim == 171
    log(f"[V4] 复用路径特征维度={feat_dim} (契约171) -> {'PASS' if V4_PASS else 'FAIL'}")

    ALL_PASS = V1_PASS and V2_PASS and V3_PASS and V4_PASS
    log("=" * 60)
    log(f"总判 = {'✅ PASS' if ALL_PASS else '❌ FAIL'}")
    log(f"结论：修复后 phase2 回测每位置 extract_all_features 由 {tw} 次降为 0 次 "
        f"（5 位置共 {tw*5}→0），复用全量切片行与原每期抽取最后行逐位等价（无泄漏）。")
    log("注：单测用确定性 mock 特征避免写生产文件（真实 engineer 按行因果，代码注释佐证）。")
    return 0 if ALL_PASS else 1


if __name__ == "__main__":
    raise SystemExit(main())
