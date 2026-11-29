"""
T-12 策略评估器单元测试（纯逻辑 / 无重训练 / 无前视泄漏）

覆盖：
  - _load_history / _load_feature_config（配置读取，monkeypatch 路径）
  - _align_features_to_model（特征契约对齐：顺序 / 缺失补 0 / 基础列保留）
  - _prefix_cache_key（记忆化缓存键 = (行数, 末期期号, 末行号码, target_idx, 口径签名)）
  - _backtest_position（Top-k 命中计数逻辑，mock predictor + 前缀特征行）

构造实例一律用 StrategyEvaluator.__new__(...) 跳过 __init__ 中的重型
EnhancedPL5Predictor() 实例化，仅注入测试所需属性，从而做纯逻辑单测。
"""

import json
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

import src.core.strategy_evaluator as se_module
from src.core.strategy_evaluator import StrategyEvaluator


# ───────────────────────────────────────────────────────────────────────────
# 辅助：构造无 __init__ 副作用的实例
# ───────────────────────────────────────────────────────────────────────────
def _make_se():
    return StrategyEvaluator.__new__(StrategyEvaluator)


# ───────────────────────────────────────────────────────────────────────────
# _load_history
# ───────────────────────────────────────────────────────────────────────────
class TestLoadHistory:
    def test_missing_file_returns_empty(self, tmp_path, monkeypatch):
        p = tmp_path / "no_history.json"
        monkeypatch.setattr(se_module, "_STRATEGY_HISTORY_PATH", p)
        obj = _make_se()
        assert obj._load_history() == []

    def test_valid_json_returns_list(self, tmp_path, monkeypatch):
        p = tmp_path / "hist.json"
        data = [{"best_strategy": {"name": "default"}}, {"best_strategy": {"name": "rfe"}}]
        p.write_text(json.dumps(data), encoding="utf-8")
        monkeypatch.setattr(se_module, "_STRATEGY_HISTORY_PATH", p)
        obj = _make_se()
        assert obj._load_history() == data


# ───────────────────────────────────────────────────────────────────────────
# _load_feature_config
# ───────────────────────────────────────────────────────────────────────────
class TestLoadFeatureConfig:
    def test_default_when_no_file(self, tmp_path, monkeypatch):
        # 两个候选路径所在目录都指向无文件的 tmp
        monkeypatch.setattr(se_module, "MODELS_DIR", tmp_path / "models")
        monkeypatch.setattr(se_module, "DATA_DIR", tmp_path / "data")
        obj = _make_se()
        cfg = obj._load_feature_config()
        assert cfg["select_top"] is None
        assert cfg["feature_selection_method"] == "rfe"

    def test_loads_best_config(self, tmp_path, monkeypatch):
        models_dir = tmp_path / "models"
        models_dir.mkdir()
        (models_dir / "best_feature_config.json").write_text(
            json.dumps({"best_config": {"select_top": 123, "feature_selection_method": "all"}}),
            encoding="utf-8",
        )
        monkeypatch.setattr(se_module, "MODELS_DIR", models_dir)
        monkeypatch.setattr(se_module, "DATA_DIR", tmp_path / "data")
        obj = _make_se()
        cfg = obj._load_feature_config()
        assert cfg["select_top"] == 123
        assert cfg["feature_selection_method"] == "all"


# ───────────────────────────────────────────────────────────────────────────
# _align_features_to_model（特征契约对齐）
# ───────────────────────────────────────────────────────────────────────────
class TestAlignFeaturesToModel:
    def test_order_and_values_preserved(self):
        obj = _make_se()
        obj._features_aligned = True
        obj.prediction_feature_cols = ["f2", "f1", "f0", "ge"]
        df = pd.DataFrame(
            {"f0": [0.0], "f1": [1.0], "f2": [2.0], "ge": [9], "extra": [99.0]}
        )
        out = obj._align_features_to_model(df)
        # 列顺序必须严格等于 prediction_feature_cols
        assert list(out.columns) == ["f2", "f1", "f0", "ge"]
        # 值逐列对齐正确
        assert out["f2"].iloc[0] == 2.0
        assert out["f1"].iloc[0] == 1.0
        assert out["f0"].iloc[0] == 0.0
        assert out["ge"].iloc[0] == 9

    def test_missing_col_filled_with_zero(self):
        obj = _make_se()
        obj._features_aligned = True
        obj.prediction_feature_cols = ["f0", "missing"]
        df = pd.DataFrame({"f0": [3.0]})
        out = obj._align_features_to_model(df)
        assert list(out.columns) == ["f0", "missing"]
        assert out["f0"].iloc[0] == 3.0
        assert out["missing"].iloc[0] == 0.0

    def test_not_aligned_returns_asis(self):
        obj = _make_se()
        obj._features_aligned = False
        obj.prediction_feature_cols = ["f0"]
        df = pd.DataFrame({"f0": [1.0], "f1": [2.0]})
        out = obj._align_features_to_model(df)
        # 未对齐时原样返回（保留全部列）
        assert set(out.columns) == {"f0", "f1"}


# ───────────────────────────────────────────────────────────────────────────
# _prefix_cache_key
# ───────────────────────────────────────────────────────────────────────────
class TestPrefixCacheKey:
    def test_key_contains_len_tail_digits_idx_sig(self):
        obj = _make_se()
        df = pd.DataFrame({"period": [str(2026001 + i) for i in range(60)]})
        key = obj._prefix_cache_key(df, 42)
        # 【U5·2026-10-27】键扩为 5 元组：
        #   数据指纹 (行数, 末期期号, 末行号码) + target_idx + 抽取口径签名。
        # 仅 period 列时末行号码退化为 ()；feature_config 缺失时口径签名退化为 (None,"rfe")。
        assert key == (60, "2026060", (), 42, (None, "rfe"))
        # key[:3] 即「数据版本」，_evict_prefix_cache 的版本淘汰依赖该约定
        assert key[:3] == (60, "2026060", ())

    def test_key_includes_last_row_digits(self):
        """同长度、同期号，仅末行号码不同 → 必须视为不同数据版本。"""
        obj = _make_se()
        base = {
            "period": [str(2026001 + i) for i in range(60)],
            "wan": [0] * 60,
            "qian": [1] * 60,
            "bai": [2] * 60,
            "shi": [3] * 60,
            "ge": [4] * 60,
        }
        df1 = pd.DataFrame(base)
        df2 = df1.copy()
        df2.loc[59, "ge"] = 9
        assert obj._prefix_cache_key(df1, 42) != obj._prefix_cache_key(df2, 42)

    def test_key_includes_selector_signature(self):
        """抽取口径不同 → 不得共用同一缓存条目。"""
        obj = _make_se()
        df = pd.DataFrame({"period": [str(2026001 + i) for i in range(60)]})
        obj.feature_config = {"select_top": None, "feature_selection_method": "rfe"}
        k1 = obj._prefix_cache_key(df, 42)
        obj.feature_config = {"select_top": 171, "feature_selection_method": "rfe"}
        k2 = obj._prefix_cache_key(df, 42)
        assert k1 != k2

    def test_deterministic(self):
        obj = _make_se()
        df = pd.DataFrame({"period": [str(2026001 + i) for i in range(60)]})
        assert obj._prefix_cache_key(df, 10) == obj._prefix_cache_key(df, 10)

    def test_different_target_different_key(self):
        obj = _make_se()
        df = pd.DataFrame({"period": [str(2026001 + i) for i in range(60)]})
        assert obj._prefix_cache_key(df, 10) != obj._prefix_cache_key(df, 11)


# ───────────────────────────────────────────────────────────────────────────
# _backtest_position（Top-k 命中计数）
# ───────────────────────────────────────────────────────────────────────────
class TestBacktestPosition:
    def _build(self):
        n = 60
        periods = [str(2026001 + i) for i in range(n)]
        df = pd.DataFrame(
            {
                "period": periods,
                "wan": np.random.randint(0, 10, n),
                "qian": np.random.randint(0, 10, n),
                "bai": np.random.randint(0, 10, n),
                "shi": np.random.randint(0, 10, n),
                "ge": np.random.randint(0, 10, n),
            }
        )
        # 让测试窗口 [50,60) 的 wan 值已知
        df.loc[50:59, "wan"] = list(range(10))
        return df

    def test_topk_hit_counting(self):
        df = self._build()
        test_start_idx = 50
        test_window = 10

        obj = _make_se()

        # 记录每次 _get_prefix_feature_row 的 target_idx，供 predict mock 使用
        call_log = []

        def fake_get_prefix(df_raw, target_idx):
            call_log.append(target_idx)
            # 返回一个非空 row 与一个非空 feature_cols（内容不参与实际命中判定）
            return (pd.Series({"dummy": 0.0}), ["f0"])

        obj._get_prefix_feature_row = fake_get_prefix

        def predict_side(features=None, recent_original_data=None, top_k=8,
                         use_rl=False, use_uncertainty=False):
            tidx = call_log[-1]
            loop_i = tidx - test_start_idx
            actual = int(df.iloc[tidx]["wan"])
            if loop_i % 2 == 0:
                top_k_list = [actual, (actual + 1) % 10, (actual + 2) % 10,
                              (actual + 3) % 10, (actual + 4) % 10, (actual + 5) % 10,
                              (actual + 6) % 10, (actual + 7) % 10]
            else:
                top_k_list = [(actual + 5) % 10, (actual + 6) % 10, (actual + 7) % 10,
                              (actual + 8) % 10, (actual + 9) % 10, (actual + 1) % 10,
                              (actual + 2) % 10, (actual + 3) % 10]
            return {"wan": {"top_k": top_k_list}}

        obj.predictor = Mock()
        obj.predictor.predict.side_effect = predict_side

        result = obj._backtest_position("wan", df, test_start_idx, test_window, ["f0"])

        # 偶数 loop_i 命中（共 5 个：0,2,4,6,8），奇数不命中
        assert result["top1_hits"] == 5
        assert result["top3_hits"] == 5
        assert result["top5_hits"] == 5
        assert result["top8_hits"] == 5
        assert result["total_tests"] == 10
        assert result["predict_errors"] == 0

    def test_data_insufficient_skips(self):
        df = self._build()
        obj = _make_se()
        obj._get_prefix_feature_row = lambda df_raw, ti: (pd.Series({"dummy": 0.0}), ["f0"])
        obj.predictor = Mock()
        obj.predictor.predict.return_value = {"wan": {"top_k": [0, 1, 2, 3, 4, 5, 6, 7]}}
        # test_start_idx=10, window=5 → target_idx 10..14，每期 df_train 仅 10..14 行 < 50 → 全部跳过
        result = obj._backtest_position("wan", df, 10, 5, ["f0"])
        assert result["total_tests"] == 0
        assert result["top1_hits"] == 0
