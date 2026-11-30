"""cyclic 开关接入冒烟测试（轻量路径，避免全量特征 OOM）。

验证点（在真实 extract_all_features 代码路径内）：
  1. 默认 cyclic_enabled=false -> 输出不含 cyc_ 列。
  2. 强制 is_cyclic_active()=True -> 输出追加 12 个 cyc_* 列（2 候选×3谐波×sin/cos）。
  3. 训练/预测一致性：用 N 行与 N+1 行（模拟预测追加未来行）分别生成，
     前 N 行 cyc_ 特征值逐列相等（位置确定性、无泄漏）。
  4. 未来行 cyc_ 值为位置 t=n_total 的确定性值。

只启用 'statistical' 轻量特征组 + 关闭并行，规避全量 20 组特征的内存峰值。
不改动任何配置/生产文件，纯只读验证。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.core.features import experiments_state  # noqa: E402
from src.core.features.cyclic_features import cyclic_feature_columns  # noqa: E402
from src.core.features.engineer import FeatureEngineerV9  # noqa: E402

DATA = ROOT / "data/processed/pl5_processed.csv"
OUT = ROOT / "results/cyclic_integration_smoke.json"


def build_engineer():
    eng = FeatureEngineerV9()
    eng.enable_parallel = False
    # 只启用轻量组，避免内存峰值
    eng.config.get_enabled_features = lambda: ["statistical"]
    return eng


def run_extract(engineer, df, cyclic_on: bool):
    with patch("src.core.features.engineer.is_cyclic_active", return_value=cyclic_on):
        experiments_state.refresh()
        return engineer.extract_all_features(df.copy(), select_top=None)


def main():
    assert DATA.exists(), f"缺少数据: {DATA}"
    df = pd.read_csv(DATA)
    n_total = len(df)
    df_pred = df.copy()
    last_period = int(df_pred["period"].iloc[-1])
    future = {
        c: (float("nan") if c in ("wan", "qian", "bai", "shi", "ge") else None)
        for c in df_pred.columns
    }
    future["period"] = last_period + 1
    df_pred = pd.concat([df_pred, pd.DataFrame([future])], ignore_index=True)

    expected_cols = cyclic_feature_columns()  # 12 列

    # ---- 测试1: 默认关 ----
    eng = build_engineer()
    out_off = run_extract(eng, df, cyclic_on=False)
    cyc_off = [c for c in out_off.columns if c.startswith("cyc_")]
    n_off = len(cyc_off)

    # ---- 测试2: 开关开 ----
    eng = build_engineer()
    out_on = run_extract(eng, df, cyclic_on=True)
    cyc_on = [c for c in out_on.columns if c.startswith("cyc_")]
    n_on = len(cyc_on)
    present_ok = set(expected_cols).issubset(set(out_on.columns))

    # ---- 测试3: 训练/预测一致性 ----
    eng2 = build_engineer()
    out_train = run_extract(eng2, df, cyclic_on=True)
    eng3 = build_engineer()
    out_pred = run_extract(eng3, df_pred, cyclic_on=True)
    cons_ok = True
    cons_detail = {}
    for col in expected_cols:
        if col not in out_train.columns or col not in out_pred.columns:
            cons_ok = False
            cons_detail[col] = "missing"
            continue
        a = out_train[col].iloc[:n_total].reset_index(drop=True)
        b = out_pred[col].iloc[:n_total].reset_index(drop=True)
        if not (a.fillna(-999).round(9).values == b.fillna(-999).round(9).values).all():
            cons_ok = False
            cons_detail[col] = "mismatch"
    future_ok = True
    if n_on == len(expected_cols):
        t_future = np.arange(n_total + 1)[-1]
        for pos, period in [("wan", 5), ("qian", 2)]:
            for h in [1, 2, 3]:
                w = 2.0 * np.pi * h / period
                exp_sin = np.sin(w * t_future)
                exp_cos = np.cos(w * t_future)
                got_sin = out_pred[f"cyc_{pos}_p{period}_h{h}_sin"].iloc[-1]
                got_cos = out_pred[f"cyc_{pos}_p{period}_h{h}_cos"].iloc[-1]
                if abs(got_sin - exp_sin) > 1e-9 or abs(got_cos - exp_cos) > 1e-9:
                    future_ok = False

    report = {
        "expected_cyclic_cols": len(expected_cols),
        "test1_default_off_cyclic_cols": n_off,
        "test1_pass": n_off == 0,
        "test2_on_cyclic_cols": n_on,
        "test2_all_expected_present": present_ok,
        "test2_pass": n_on == len(expected_cols) and present_ok,
        "test3_train_predict_consistent": cons_ok,
        "test3_consistency_detail": cons_detail,
        "test3_future_row_deterministic": future_ok,
        "test3_pass": cons_ok and future_ok,
        "overall_pass": (n_off == 0)
        and (n_on == len(expected_cols) and present_ok)
        and cons_ok
        and future_ok,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["overall_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
