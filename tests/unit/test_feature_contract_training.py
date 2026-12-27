"""训练/策略评估期特征装配单点（阶段 2）契约测试。

背景（阶段 2）：训练链在 ``tasks/training.py``、``auto_scheduler_v8``、
``strategy_evaluator``、``dynamic_validator`` 各自直调
``engineer.extract_all_features`` 并各自推导特征列，``honor_contract`` /
``detect_drift`` / ``enable_scaler`` 的取法不一致，列顺序漂移可绕开契约单点。

本模块锁定：
1. ``prepare_training_frame`` 与迁移前各调用点**逐项等价**（抽取参数、对齐、
   特征列推导、返回结构）；
2. 迁移入口不再直接持有 ``extract_all_features`` 调用（静态契约，防止回潮）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pandas as pd

from src.core.features.contract import (
    BASE_COLUMNS,
    prepare_training_frame,
    split_feature_columns,
    training_extract_kwargs,
)

REPO = Path(__file__).resolve().parents[2]


class _FakeEngineer:
    """记录抽取参数并返回固定特征表（不触发真实特征工程的重计算）。"""

    def __init__(self, columns: tuple[str, ...] = ("wan", "period", "f_a", "f_b")):
        self.columns = columns
        self.calls: list[dict] = []

    def extract_all_features(self, df, **kwargs):
        self.calls.append(kwargs)
        return pd.DataFrame({c: [0.0] * len(df) for c in self.columns})


# ───────────────────── 抽取约定 ─────────────────────


def test_training_extract_kwargs_defaults():
    """训练侧默认口径：honor_contract=True / 不检测漂移 / 不缩放（与迁移前一致）。"""
    assert training_extract_kwargs(select_top=50) == {
        "select_top": 50,
        "feature_selection_method": "rfe",
        "honor_contract": True,
        "detect_drift": False,
        "enable_scaler": False,
    }


def test_prepare_training_frame_passes_through_kwargs():
    """单点必须把调用方参数逐项透传，不得静默改写（否则训练列数会漂）。"""
    eng = _FakeEngineer()
    df = pd.DataFrame({"period": [1, 2]})
    prepare_training_frame(
        df,
        eng,
        select_top=171,
        feature_selection_method="all",
        honor_contract=True,
    )
    assert eng.calls == [
        {
            "select_top": 171,
            "feature_selection_method": "all",
            "honor_contract": True,
            "detect_drift": False,
            "enable_scaler": False,
        }
    ]


def test_feature_cols_exclude_base_columns():
    """非契约分支：特征列 = 全部列 - 基础列（顺序保持，与迁移前一致）。"""
    eng = _FakeEngineer(columns=("wan", "period", "f_b", "f_a", "ge"))
    out = prepare_training_frame(pd.DataFrame({"period": [1]}), eng)
    assert out.feature_cols == ["f_b", "f_a"]
    assert out.feature_cols == split_feature_columns(eng.columns)
    assert out.use_contract is False


def test_custom_base_columns_respected():
    """dynamic_validator 口径：基础列只含 8 列（无 parse_line）。"""
    eng = _FakeEngineer(columns=("period", "parse_line", "f_a"))
    base = ("period", "date", "full_number", "wan", "qian", "bai", "shi", "ge")
    out = prepare_training_frame(
        pd.DataFrame({"period": [1]}), eng, base_columns=base
    )
    assert out.feature_cols == ["parse_line", "f_a"]


def test_contract_mode_applies_aligner_and_resolver():
    """契约分支：先按模型列对齐，再直接采用模型登记的特征列。"""
    eng = _FakeEngineer(columns=("period", "f_a", "f_b"))
    aligned: list[int] = []
    contract_cols = ["f_a", "f_b", "f_missing"]

    def _align(frame):
        aligned.append(len(frame))
        return frame.reindex(columns=["period", "f_a", "f_b", "f_missing"]).fillna(0.0)

    out = prepare_training_frame(
        pd.DataFrame({"period": [1]}),
        eng,
        select_top=None,
        feature_selection_method="rfe",
        use_contract=True,
        aligner=_align,
        feature_cols_resolver=lambda _f: contract_cols,
    )
    assert aligned == [1], "契约模式必须调用对齐回调"
    assert eng.calls[0]["select_top"] is None, "契约模式必须先抽全量特征再对齐"
    assert out.feature_cols == contract_cols
    assert out.use_contract is True


def test_aligner_ignored_when_not_contract():
    """非契约分支不得调用对齐回调（迁移前无对齐语义）。"""
    eng = _FakeEngineer()
    calls: list[object] = []
    out = prepare_training_frame(
        pd.DataFrame({"period": [1]}),
        eng,
        use_contract=False,
        aligner=lambda f: calls.append(f) or f,
    )
    assert calls == []
    assert out.use_contract is False


def test_base_columns_constant_matches_documented_nine():
    """基础列契约：9 列（含 parse_line），与 strategy_evaluator.NON_FEATURE_COLS 一致。"""
    assert set(BASE_COLUMNS) == {
        "date",
        "period",
        "full_number",
        "parse_line",
        "wan",
        "qian",
        "bai",
        "shi",
        "ge",
    }


# ───────────────────── 静态契约：入口不再直调 ─────────────────────


_MIGRATED = {
    "src/app/tasks/training.py": "训练入口",
    "src/app/auto_scheduler_v8.py": "增量训练/超参入口",
    "src/core/strategy_evaluator.py": "策略评估重训练/前缀/特征矩阵入口",
    "src/core/features/dynamic_validator.py": "特征组合验证入口",
}

# 仍允许直调的文件（均已评估，非训练/策略评估路径）：
#   contract.py            —— 单点自身
#   engineer.py            —— 定义处
#   tools/core_tools.py    —— 工具层，参数口径不同（无 honor_contract/方法参数）
#   adaptive/integration.py—— 推理期重建特征矩阵，走默认口径
#   decorrelate.py         —— __main__ 演示脚本
#   research/*, ai/api.py  —— 研究/归档层，不纳入生产主链
_ALLOWED_DIRECT = {
    "src/core/features/contract.py",
    "src/core/features/engineer.py",
    "src/tools/core_tools.py",
    "src/core/adaptive/integration.py",
    "src/core/features/decorrelate.py",
    "src/research/experiment_runner.py",
    "src/research/legacy_yield_audit.py",
    "src/ai/api.py",
}


def _direct_extract_calls(path: Path) -> list[int]:
    """AST 取真实调用行号（注释/文档字符串里的同名字符串不算）。

    部分文件带 BOM，用 ``utf-8-sig`` 读，否则 ``ast.parse`` 会因 U+FEFF 报语法错。
    """
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    return [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "extract_all_features"
    ]


def test_training_entry_points_use_single_source():
    """迁移入口必须经 prepare_training_frame，且不再有直调。"""
    for rel, label in _MIGRATED.items():
        path = REPO / rel
        text = path.read_text(encoding="utf-8")
        assert "prepare_training_frame(" in text, f"{rel}（{label}）未接入训练特征装配单点"
        assert _direct_extract_calls(path) == [], (
            f"{rel}（{label}）仍直调 extract_all_features，须收敛到单点"
        )


def test_no_new_direct_assembly_outside_allowlist():
    """全树棘轮：出现新的直调文件即失败（新增必须先评估是否该走单点）。"""
    found = {
        str(p.relative_to(REPO)).replace("\\", "/")
        for p in (REPO / "src").rglob("*.py")
        if _direct_extract_calls(p)
    }
    unexpected = sorted(found - _ALLOWED_DIRECT)
    assert not unexpected, f"以下文件新增了 extract_all_features 直调，请改走单点: {unexpected}"

