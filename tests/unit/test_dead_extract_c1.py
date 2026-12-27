"""C-1 死计算清除 定向测试（2026-09-25）

验证 evaluate_all_strategies 契约模式下的全量特征抽取死计算已被清除：

  用例 1（编排层）：契约模式下主流程（原 :970-973 契约分支）不再调用
      extract_all_features 抽全量矩阵（全量 N 行抽取计数=0），
      而 _fit_heldout_predictor 内部仍按 df_train（N-tw 行）自行抽取（计数≥1，
      重训路径零变化）。前缀特征路径在用例 1 中 stub 掉以隔离编排逻辑
      （其真实行为由用例 2/3 覆盖）。
  用例 2（元数据等价）：_evaluate_strategy_simple 传 df_features=None 时
      feat_n = len(df_raw)（extract 不增删行），end 钳制正确。
  用例 3（评估值等价·核心）：同一 stub predictor + 真实 _get_prefix_feature_row
      路径，df_features=真实小矩阵 vs df_features=None，命中数逐位一致——
      证明评估值与全量矩阵完全无关。

隔离约束：不写生产 pkl/台账（__new__ 跳过 __init__；_STRATEGY_HISTORY_PATH
monkeypatch 到 tmp_path；预测器全部为 stub，不加载生产模型）。
"""

import numpy as np
import pandas as pd

import src.core.strategy_evaluator as se_module
from src.core.strategy_evaluator import StrategyEvaluator

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


# ───────────────────────────────────────────────────────────────────────────
# Stub 组件（轻量、确定性，不触碰任何生产文件）
# ───────────────────────────────────────────────────────────────────────────
class CountingEngineer:
    """stub 特征工程器：记录每次 extract_all_features 的输入行数。

    返回确定性小矩阵：'a' = 前 5 期 wan 滚动均值（前缀依赖，供用例 3 的
    predict 依据特征值产生不同 top_k），'b' = 当期 wan 值，另附 5 个位置列。
    """

    def __init__(self, feature_cols=("a", "b")):
        self.feature_cols = list(feature_cols)
        self.extract_calls = []  # 每次 extract 的 len(df)

    def extract_all_features(
        self, df, select_top=None, feature_selection_method="rfe", **kwargs
    ):  # kwargs 对齐真实 FeatureEngineer 签名
        self.extract_calls.append(len(df))
        wan = df["wan"].astype(float).values
        out = pd.DataFrame(index=df.index)
        out["a"] = pd.Series(wan, index=df.index).rolling(5, min_periods=1).mean().values
        out["b"] = wan
        for p in POSITIONS:
            out[p] = df[p].values
        return out


class StubPredictor:
    """stub 预测器：不加载生产模型；predict 可选「特征依赖」模式。"""

    def __init__(self, feature_cols=None, model_config=None, feature_dependent=False):
        self.feature_cols = list(feature_cols) if feature_cols else ["a", "b"]
        self.is_trained = feature_cols is not None  # 传入 feature_cols 即视为已训练
        self.fit_calls = []
        self._feature_dependent = feature_dependent

    def load_models(self):
        self.is_trained = True
        return True

    def fit(self, df, feature_cols, parallel=False, incremental=False):
        self.fit_calls.append((len(df), list(feature_cols)))
        self.is_trained = True
        self.feature_cols = list(feature_cols)
        return True

    def apply_strategy_weights(self, mw, ensemble_method=None, feature_selection=None):
        pass

    def predict(self, features=None, recent_original_data=None, top_k=8,
                use_rl=False, use_uncertainty=False):
        if self._feature_dependent and features is not None:
            # top_k 由特征值决定：features[0] 即 'a' 列（前缀依赖的滚动均值），
            # 使命中结果真正依赖 _get_prefix_feature_row 取到的特征值。
            base = int(round(float(features[0]) * 10)) % 10
            top = [(base + i) % 10 for i in range(top_k)]
        else:
            top = list(range(top_k))
        return {p: {"top_k": list(top)} for p in POSITIONS}


def _make_df_raw(n, seed=42):
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {
            "period": [str(2026001 + i) for i in range(n)],
            **{p: rng.integers(0, 10, n) for p in POSITIONS},
        }
    )


def _make_se():
    """构造跳过 __init__ 的评估器实例，并注入最小属性集。"""
    obj = StrategyEvaluator.__new__(StrategyEvaluator)
    obj._features_aligned = False
    obj.feature_config = {"select_top": None, "feature_selection_method": "rfe"}
    obj.evaluation_history = []
    obj._prefix_row_cache = {}
    obj._prefix_cache_stats = {"hits": 0, "misses": 0}
    return obj


class _StubCollector:
    def __init__(self, df):
        self._df = df

    def load_processed_data(self):
        return self._df.copy()


# ───────────────────────────────────────────────────────────────────────────
# 用例 1：契约模式下主流程不再抽全量矩阵；重训路径仍自行抽取（零变化）
# ───────────────────────────────────────────────────────────────────────────
class TestC1ContractModeSkipsDeadExtract:
    def test_main_flow_skips_full_extract_but_heldout_still_extracts(
        self, tmp_path, monkeypatch
    ):
        n_total, tw = 120, 10
        df_raw = _make_df_raw(n_total)

        obj = _make_se()
        obj.collector = _StubCollector(df_raw)
        obj.engineer = CountingEngineer()
        obj.predictor = StubPredictor(feature_cols=["a", "b"])  # is_trained=True → 建立契约

        # 隔离：前缀特征路径 stub 掉（由用例 2/3 覆盖其真实行为）
        obj._get_prefix_feature_row = lambda df_raw_, ti: (None, None)

        # 重训路径使用的 EnhancedPL5Predictor 换成 stub（不加载生产 pkl）
        monkeypatch.setattr(se_module, "EnhancedPL5Predictor", StubPredictor)
        monkeypatch.setattr(se_module, "_STRATEGY_HISTORY_PATH", tmp_path / "hist.json")

        result = obj.evaluate_all_strategies(test_window=tw, target_duration_minutes=0)

        # 主流程契约分支不再抽全量矩阵：所有 extract 调用行数均 ≠ n_total
        calls = obj.engineer.extract_calls
        assert all(c != n_total for c in calls), (
            f"主流程契约分支仍抽全量矩阵（{n_total} 行）：{calls}"
        )
        # _fit_heldout_predictor 内部路径仍自行抽取：对 df_train（n_total - tw 行）≥1 次
        assert (n_total - tw) in calls, (
            f"_fit_heldout_predictor 未按 df_train 自行抽取，extract 记录: {calls}"
        )
        assert len(calls) >= 1
        # 契约建立成功、评估流程正常返回（各策略因前缀 stub 无测试期而 success=False，
        # 属预期——本用例只验证编排层的抽取行为）
        assert obj._features_aligned is True
        assert "strategies" in result

        # 修复前契约分支会先抽一次全量（calls 首个应为 120）；修复后首个调用
        # 必须直接来自 _fit_heldout_predictor（n_total - tw = 110 行）
        assert calls[0] == n_total - tw


# ───────────────────────────────────────────────────────────────────────────
# 用例 2：df_features=None 时 feat_n = len(df_raw)，end 钳制正确
# ───────────────────────────────────────────────────────────────────────────
class TestC1FeatNFromDfRaw:
    def test_none_features_end_clamped_to_len_df_raw(self):
        n_total = 40
        df_raw = _make_df_raw(n_total)

        obj = _make_se()
        obj._features_aligned = True
        obj.prediction_feature_cols = ["a", "b"]
        obj.predictor = StubPredictor()  # is_trained=True，跳过 load_models

        visited = []

        def fake_get_prefix(df_raw_, ti):
            visited.append(ti)
            return (pd.Series({"a": 0.5, "b": 1.0}), ["a", "b"])

        obj._get_prefix_feature_row = fake_get_prefix

        # start=35, window=10 → 未钳制 end=45 > n_total=40 → 钳到 40，
        # 评估期数 = 40 - 35 = 5（feat_n 必须取 len(df_raw)=40）
        result = obj._evaluate_strategy_simple(
            "s", {"name": "s", "model_weights": {}}, df_raw, None, 35, 10
        )

        assert result["success"] is True
        assert visited == [35, 36, 37, 38, 39]
        # 每期 5 个位置 → total_tests = 25
        assert result["overall"]["total_tests"] == 25


# ───────────────────────────────────────────────────────────────────────────
# 用例 3（等价性核心）：真实前缀路径下 df_features=矩阵 vs None 命中逐位一致
# ───────────────────────────────────────────────────────────────────────────
class TestC1EvaluationEquivalence:
    def test_results_identical_with_and_without_df_features(self):
        n_total = 60
        test_start_idx, test_window = 55, 5  # 前缀 55~59 行，均 ≥ 50（可真实抽取）
        df_raw = _make_df_raw(n_total)

        engineer = CountingEngineer()

        def build(with_matrix):
            obj = _make_se()
            obj.engineer = engineer
            obj._features_aligned = True
            obj.prediction_feature_cols = ["a", "b"]
            # predict 依赖特征值 → 命中结果真正取决于 _get_prefix_feature_row 的返回
            obj.predictor = StubPredictor(feature_dependent=True)
            return obj

        obj_a = build(True)
        obj_b = build(False)

        # 「真实小矩阵」：模拟修复前主流程传入的全量矩阵（此处按 extract 原样 +
        # 契约对齐，等价于原 :970-973 的产物）
        df_features_full = obj_a._align_features_to_model(
            engineer.extract_all_features(df_raw)
        )

        r1 = obj_a._evaluate_strategy_simple(
            "s", {"name": "s", "model_weights": {}}, df_raw, df_features_full,
            test_start_idx, test_window,
        )
        r2 = obj_b._evaluate_strategy_simple(
            "s", {"name": "s", "model_weights": {}}, df_raw, None,
            test_start_idx, test_window,
        )

        assert r1["success"] is True
        assert r2["success"] is True
        # 评估值全部来自 _get_prefix_feature_row(df_raw, ...) → 两次命中逐位一致
        o1, o2 = r1["overall"], r2["overall"]
        assert o1["total_tests"] == o2["total_tests"] == test_window * 5
        assert o1["top1_hits"] == o2["top1_hits"]
        assert o1["top3_hits"] == o2["top3_hits"]
        assert o1["top5_hits"] == o2["top5_hits"]
        assert o1["top8_hits"] == o2["top8_hits"]
        for key in ("top1_accuracy", "top3_accuracy", "top5_accuracy", "top8_accuracy"):
            assert o1[key] == o2[key]
