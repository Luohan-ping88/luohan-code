"""推理期特征装配单点（prepare_inference_frame）的契约测试。

锁定三件事：
1. 推理期抽取参数（select_top / 方法 / honor_contract / 漂移 / 标准化）只由单点决定；
2. 版本契约存在时按契约列对齐（缺失补 0），特征列剔除基础列；
3. 生产推理调用方不再各自拼装 `extract_all_features`（调用约定集中）。
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from src.core.features import contract as ct


class _RecordingEngineer:
    def __init__(self, frame: pd.DataFrame, fail: bool = False):
        self.frame = frame
        self.fail = fail
        self.calls: list[dict] = []

    def extract_all_features(self, df, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise AssertionError("不应调用特征工程")
        return self.frame.copy()


def _base_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": ["2026-01-01", "2026-01-02"],
            "period": [2026001, 2026002],
            "full_number": ["12345", "67890"],
            "parse_line": ["x", "y"],
            "wan": [1, 6],
            "qian": [2, 7],
            "bai": [3, 8],
            "shi": [4, 9],
            "ge": [5, 0],
            "f_a": [0.1, 0.2],
            "f_b": [0.3, 0.4],
        }
    )


def test_inference_extract_kwargs_is_single_convention():
    contract = ct.FeatureContract(
        select_top=None, feature_selection_method="rfe", use_version=True
    )
    assert ct.inference_extract_kwargs(contract) == {
        "select_top": None,
        "feature_selection_method": "rfe",
        "honor_contract": True,
        "detect_drift": False,
        "enable_scaler": False,
    }


def test_prepare_passes_convention_and_returns_feature_cols():
    engineer = _RecordingEngineer(_base_frame())
    contract = ct.FeatureContract(select_top=7, feature_selection_method="all")

    prepared = ct.prepare_inference_frame(
        pd.DataFrame({"period": [1]}), engineer, contract=contract, log_prefix="[t] "
    )

    assert engineer.calls == [
        {
            "select_top": 7,
            "feature_selection_method": "all",
            "honor_contract": True,
            "detect_drift": False,
            "enable_scaler": False,
        }
    ]
    assert prepared.feature_cols == ["f_a", "f_b"]
    assert prepared.contract is contract


def test_prepare_aligns_to_version_contract_and_fills_missing():
    engineer = _RecordingEngineer(_base_frame())
    contract = ct.FeatureContract(
        select_top=None,
        feature_selection_method="rfe",
        feature_cols=("f_b", "f_missing", "f_a"),
        use_version=True,
    )
    prepared = ct.prepare_inference_frame(
        pd.DataFrame({"period": [1]}), engineer, contract=contract, log_prefix="[t] "
    )
    assert prepared.feature_cols == ["f_b", "f_missing", "f_a"]
    assert prepared.frame["f_missing"].tolist() == [0.0, 0.0]
    # 基础列保留且顺序固定（不做模型特征）
    assert list(prepared.frame.columns) == list(ct.BASE_COLUMNS) + ["f_b", "f_missing", "f_a"]


def test_prepare_skips_alignment_without_version():
    engineer = _RecordingEngineer(_base_frame())
    contract = ct.FeatureContract(
        select_top=None, feature_selection_method="rfe", feature_cols=("f_a",), use_version=False
    )
    prepared = ct.prepare_inference_frame(
        pd.DataFrame({"period": [1]}), engineer, contract=contract, log_prefix="[t] "
    )
    assert prepared.feature_cols == ["f_a", "f_b"]  # 未对齐，保留全部特征


def test_prepare_wraps_contract_error_for_caller_semantics():
    frame = _base_frame().drop(columns=["f_a", "f_b"])
    engineer = _RecordingEngineer(frame)
    contract = ct.FeatureContract(
        feature_cols=("f_a", "f_b", "f_c", "f_d", "f_e"),
        use_version=True,
    )

    class _Boom(RuntimeError):
        pass

    with pytest.raises(_Boom):
        ct.prepare_inference_frame(
            pd.DataFrame({"period": [1]}),
            engineer,
            contract=contract,
            missing_ratio_limit=0.2,
            error_wrapper=_Boom,
            log_prefix="[t] ",
        )


def test_prepare_reraises_contract_error_without_wrapper():
    """不传 error_wrapper 时必须原样抛 FeatureContractError，禁止被吞成默认特征。"""
    frame = _base_frame().drop(columns=["f_a", "f_b"])
    engineer = _RecordingEngineer(frame)
    contract = ct.FeatureContract(
        feature_cols=("f_a", "f_b", "f_c", "f_d", "f_e"),
        use_version=True,
    )

    with pytest.raises(ct.FeatureContractError):
        ct.prepare_inference_frame(
            pd.DataFrame({"period": [1]}),
            engineer,
            contract=contract,
            missing_ratio_limit=0.2,
            log_prefix="[t] ",
        )


def test_prepare_resolves_fallback_contract():
    engineer = _RecordingEngineer(_base_frame())
    prepared = ct.prepare_inference_frame(
        pd.DataFrame({"period": [1]}),
        engineer,
        version_loader=lambda: None,  # 不读会话内其它测试写入的特征版本
        fallback_config_loader=lambda: {"select_top": 50, "feature_selection_method": "rfe"},
        log_prefix="[t] ",
    )
    assert prepared.contract.select_top == 50
    assert engineer.calls[0]["select_top"] == 50


def test_from_setup_dict_roundtrip():
    setup = {
        "select_top": None,
        "feature_selection_method": "rfe",
        "feature_cols": ["f_a", "f_b"],
        "use_version": True,
    }
    contract = ct.FeatureContract.from_setup_dict(setup)
    assert contract.as_setup_dict() == setup


def test_production_inference_callers_do_not_assemble_features_inline():
    """静态契约：推理入口不得再各自拼装 `select_top/method`。

    训练/研究/评估路径可以继续直调 ``extract_all_features``（它们不属于推理期
    调用约定）；本测试只锁推理入口，防止新代码绕过 prepare_inference_frame。
    """
    root = Path(__file__).resolve().parents[2]
    for rel in ("src/app/analyze_and_send.py", "src/app/tasks/prediction.py"):
        text = (root / rel).read_text(encoding="utf-8")
        assert "extract_all_features(" not in text, f"{rel} 仍内联拼装推理特征"

    scheduler = (root / "src/app/auto_scheduler_v8.py").read_text(encoding="utf-8")
    assert "select_top=feat_setup" not in scheduler
    assert scheduler.count("prepare_inference_frame(") >= 4
