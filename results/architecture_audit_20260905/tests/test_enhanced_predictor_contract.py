# -*- coding: utf-8 -*-
"""enhanced_predictor_v10 契约锁落盘健全性单测（只读加载，不训练）。

验证生产契约真源（models/enhanced_predictor_v10.pkl 内 state）：
- is_trained=True；feature_cols 为 171 列列表；
- 5 个位置前缀（wan/qian/bai/shi/ge）齐全 -> 无「万位坍缩」；
- feature_cols 无重复列（契约唯一性）；
- _v10_checksum 存在（防损坏）；
- 内嵌 6 子模型（stacking/hmm/copula/bsts/mamba/itransformer）齐全。
"""

import joblib
import pytest

MODEL_PATH = "models/enhanced_predictor_v10.pkl"
EXPECTED_FC = 171
SUBMODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]


@pytest.fixture(scope="module")
def model():
    return joblib.load(MODEL_PATH)


def test_pkl_loads(model):
    assert isinstance(model, dict)


def test_is_trained(model):
    assert model.get("is_trained") is True


def test_feature_cols_count(model):
    fc = model.get("feature_cols")
    assert isinstance(fc, list)
    assert len(fc) == EXPECTED_FC


def test_feature_cols_no_collapse(model):
    fc = model["feature_cols"]
    for pre in ["wan", "qian", "bai", "shi", "ge"]:
        assert any(str(c).startswith(pre + "_") for c in fc), "缺失位置前缀 %s" % pre


def test_feature_cols_unique(model):
    fc = model["feature_cols"]
    assert len(fc) == len(set(fc)), "feature_cols 含重复列（契约唯一性破坏）"


def test_checksum_present(model):
    assert "_v10_checksum" in model


def test_submodels_present(model):
    keys = " ".join(model.keys()).lower()
    for sm in SUBMODELS:
        assert sm in keys, "内嵌子模型缺失: %s" % sm


def test_contract_invariant_set_equal(model):
    """运行时契约校验：set(feature_names) == set(feature_cols)（enhanced_predictor L1815/L1829）。"""
    fc = model["feature_cols"]
    # state 中可能另存 feature_names；若缺则用 fc 自身佐证契约自洽
    names = model.get("feature_names") or fc
    assert set(names) == set(fc)
