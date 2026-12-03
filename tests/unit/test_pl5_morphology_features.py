"""pl5_morphology_features 单元测试：数值正确性 / 无泄漏 / fail-open / 末行可用。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.core.adaptive.pl5_morphology_features import (
    SHORT,
    add_pl5_morphology_features,
    build_morphology_feature_matrix,
)

POS = ["wan", "qian", "bai", "shi", "ge"]


def _hist(rows: list[list[int]]) -> dict:
    """rows: list of [wan,qian,bai,shi,ge] -> {period: {pos: digit}}。"""
    return {i + 1: {POS[j]: rows[i][j] for j in range(5)} for i in range(len(rows))}


def test_route012_and_sum_tail_values():
    h = _hist([[3, 4, 5, 6, 7], [0, 1, 2, 9, 8]])
    f = build_morphology_feature_matrix(h)
    # period1 digits 3,4,5,6,7 -> routes 0,1,2,0,1; sum=25 -> tail 5
    assert f["wan_route012"].iloc[0] == 0
    assert f["qian_route012"].iloc[0] == 1
    assert f["bai_route012"].iloc[0] == 2
    assert f["agg_sum_tail"].iloc[0] == 5
    # period2: 0,1,2,9,8 -> routes 0,1,2,0,2; sum=20 -> tail 0
    assert f["ge_route012"].iloc[1] == 2
    assert f["agg_sum_tail"].iloc[1] == 0


def test_pair_count_and_has_pair():
    # 1,1,2,3,3 -> two digits repeat (1 and 3) -> pair_count=2
    h = _hist([[1, 1, 2, 3, 3]])
    f = build_morphology_feature_matrix(h)
    assert f["agg_pair_count"].iloc[0] == 2
    assert f["agg_has_pair"].iloc[0] == 1
    assert f["agg_max_freq"].iloc[0] == 2
    # all distinct -> 0
    h2 = _hist([[1, 2, 3, 4, 5]])
    f2 = build_morphology_feature_matrix(h2)
    assert f2["agg_pair_count"].iloc[0] == 0
    assert f2["agg_has_pair"].iloc[0] == 0


def test_shape_codes():
    cases = {
        "asc": [1, 2, 3, 4, 5],
        "desc": [5, 4, 3, 2, 1],
        "flat": [7, 7, 7, 7, 7],
        "convex": [1, 3, 5, 3, 1],
        "concave": [5, 3, 1, 3, 5],
        "mixed": [1, 3, 2, 4, 1],
    }
    for code, digits in cases.items():
        f = build_morphology_feature_matrix(_hist([digits]))
        assert f[f"shape_{code}"].iloc[0] == 1, f"expected {code} for {digits}"
        # exactly one shape is 1
        onehot = [f[f"shape_{c}"].iloc[0] for c in ["asc", "desc", "concave", "convex", "flat", "mixed"]]
        assert sum(onehot) == 1


def test_ac_value_known():
    # 1,2,3,4,5: pairwise diffs = {1,2,3,4} -> 4 distinct -> AC = 4-4 = 0
    f = build_morphology_feature_matrix(_hist([[1, 2, 3, 4, 5]]))
    assert f["agg_ac"].iloc[0] == 0
    # 0,1,3,7,9: diffs {1,2,3,4,6,7,8,9} -> 8 distinct -> AC=4
    f2 = build_morphology_feature_matrix(_hist([[0, 1, 3, 7, 9]]))
    assert f2["agg_ac"].iloc[0] == 4


def test_cross_period_repeat_no_leakage():
    h = _hist([[1, 2, 3, 4, 5], [5, 6, 7, 8, 9], [0, 0, 0, 0, 0]])
    f = build_morphology_feature_matrix(h)
    # row0 无上期 -> NaN
    assert np.isnan(f["agg_repeat_prev"].iloc[0])
    # row1 vs row0: {5,6,7,8,9} ∩ {1,2,3,4,5} = {5} -> 1
    assert f["agg_repeat_prev"].iloc[1] == 1
    # row2 vs row1: {0} ∩ {5,6,7,8,9} = {} -> 0
    assert f["agg_repeat_prev"].iloc[2] == 0
    # 无泄漏：改变 row2 不影响 row1 的值
    h_alt = _hist([[1, 2, 3, 4, 5], [5, 6, 7, 8, 9], [9, 9, 9, 9, 9]])
    f_alt = build_morphology_feature_matrix(h_alt)
    assert f_alt["agg_repeat_prev"].iloc[1] == 1


def test_rolling_head_is_nan_no_leakage():
    h = _hist([[i % 10] * 5 for i in range(SHORT + 5)])
    f = build_morphology_feature_matrix(h)
    # 滚动均值前 SHORT-1 行应为 NaN（min_periods=SHORT）
    col = "wan_route012_r30"
    assert col in f.columns
    assert f[col].iloc[: SHORT - 1].isna().all()
    assert not f[col].iloc[SHORT:].isna().any()


def test_no_inf_and_last_row_complete():
    h = _hist([[i % 10, (i + 1) % 10, (i + 2) % 10, (i + 3) % 10, (i + 4) % 10] for i in range(600)])
    f = build_morphology_feature_matrix(h)
    assert not np.isinf(f.values).any()
    # 末行（预测下一期所用）应全非空
    assert bool(f.iloc[-1].notna().all())


def test_adapter_adds_columns_and_preserves_rows():
    df = pd.DataFrame({p: [1, 2, 3] for p in POS})
    out = add_pl5_morphology_features(df)
    assert len(out) == len(df)
    assert out.shape[1] > df.shape[1]
    # 末行特征可用
    assert bool(out["agg_ac"].notna().iloc[-1])


def test_adapter_fail_open_missing_cols():
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    out = add_pl5_morphology_features(df)
    # 缺数字列 -> 返回原 df 副本，不抛异常、不加列
    assert list(out.columns) == list(df.columns)
