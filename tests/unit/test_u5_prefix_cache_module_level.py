"""U5 前缀特征缓存「模块级化」定向测试（2026-10-27）

背景：每个调度任务都 new 一个 StrategyEvaluator，实例级 `_prefix_row_cache` 在
每任务结束时随实例丢弃 ⇒ 同一周期内同一 (数据指纹, target_idx) 被 17 个任务各抽
一次。实测单周期 extract_all_features 208 次调用 / 仅 38 个唯一指纹（重复率
81.7%，最大重复 11 次）。U5 把缓存 dict 提升为模块级 `_PREFIX_ROW_CACHE`。

本文件锁住 5 条不可退化的性质：
  1. 跨实例复用：同数据同 target，第二个实例 0 次真实抽取、1 次命中；
  2. 返回副本：调用方就地改 row/cols 不得污染缓存（跨任务共享后这是硬约束）；
  3. 数据失效：行数变化 / 同长度但末行号码被订正 → 必须 miss（防前视/串期）；
  4. 口径隔离：feature_config 不同（select_top / method）→ 不得串用结果；
  5. 满载淘汰：不得整表清空（模块级下一次全清=整个周期收益归零）。

隔离约束：__new__ 跳过 __init__（不加载生产模型/不建 collector），engineer 为
确定性 stub，全程不触碰任何生产文件。
"""

import numpy as np
import pandas as pd

import src.core.strategy_evaluator as se_module
from src.core.strategy_evaluator import StrategyEvaluator, reset_prefix_row_cache

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


# ───────────────────────────────────────────────────────────────────────────
# Stub 组件
# ───────────────────────────────────────────────────────────────────────────
class _CountingEngineer:
    """确定性 stub 特征工程器：记录每次真实抽取的行数。"""

    def __init__(self):
        self.calls: list[int] = []

    def extract_all_features(
        self, df, select_top=None, feature_selection_method="rfe", **kwargs
    ):  # kwargs 对齐真实 FeatureEngineer 签名（honor_contract/detect_drift/enable_scaler）
        self.calls.append(len(df))
        wan = df["wan"].astype(float).values
        out = pd.DataFrame(index=df.index)
        out["a"] = pd.Series(wan, index=df.index).rolling(5, min_periods=1).mean().values
        out["b"] = wan
        return out


def _make_df(n: int = 120, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {
            "period": [str(2026001 + i) for i in range(n)],
            **{p: rng.integers(0, 10, n) for p in POSITIONS},
        }
    )


def _make_evaluator(engineer=None, feature_config=None) -> StrategyEvaluator:
    """跳过 __init__，只注入 _get_prefix_feature_row 需要的最小属性集。

    刻意**不**设置 `_prefix_row_cache` —— 被测行为就是走模块级共享 dict。
    """
    obj = StrategyEvaluator.__new__(StrategyEvaluator)
    obj._features_aligned = True
    obj.prediction_feature_cols = ["a", "b"]
    obj.feature_config = feature_config or {
        "select_top": None,
        "feature_selection_method": "rfe",
    }
    obj.engineer = engineer if engineer is not None else _CountingEngineer()
    obj._prefix_cache_stats = {"hits": 0, "misses": 0}
    return obj


# ───────────────────────────────────────────────────────────────────────────
# 用例 1：跨实例复用（U5 的核心收益来源）
# ───────────────────────────────────────────────────────────────────────────
def test_second_instance_reuses_module_level_cache():
    df = _make_df()
    eng1 = _CountingEngineer()
    se1 = _make_evaluator(eng1)

    row1, cols1 = se1._get_prefix_feature_row(df, 110)
    assert row1 is not None and cols1 is not None
    assert len(eng1.calls) == 1, "首个实例必须真实抽取一次"

    # 模拟同周期的下一个调度任务：new 一个全新实例，数据未变
    eng2 = _CountingEngineer()
    se2 = _make_evaluator(eng2)
    row2, cols2 = se2._get_prefix_feature_row(df, 110)

    assert eng2.calls == [], "第二个实例不得重复真实抽取（模块级缓存应命中）"
    assert se2._prefix_cache_stats == {"hits": 1, "misses": 0}
    assert list(cols2) == list(cols1)
    assert np.allclose(
        row1.values.astype(float), row2.values.astype(float), equal_nan=True
    )


# ───────────────────────────────────────────────────────────────────────────
# 用例 2：返回副本（模块级共享后的硬约束）
# ───────────────────────────────────────────────────────────────────────────
def test_returned_row_and_cols_are_copies():
    df = _make_df()
    eng = _CountingEngineer()
    se = _make_evaluator(eng)

    row, cols = se._get_prefix_feature_row(df, 110)
    baseline = float(row["a"])
    row["a"] = -999.0
    cols.append("injected_col")

    again, cols_again = se._get_prefix_feature_row(df, 110)
    assert float(again["a"]) == baseline, "缓存行被调用方就地修改污染"
    assert "injected_col" not in cols_again, "缓存列名列表被调用方就地修改污染"

    # 换一个实例读同一 key，也必须干净
    se_b = _make_evaluator(_CountingEngineer())
    row_b, cols_b = se_b._get_prefix_feature_row(df, 110)
    assert float(row_b["a"]) == baseline
    assert "injected_col" not in cols_b


# ───────────────────────────────────────────────────────────────────────────
# 用例 3：数据变化必须失效（防串期 / 防前视）
# ───────────────────────────────────────────────────────────────────────────
def test_data_change_invalidates_cache():
    df = _make_df(n=120)
    eng = _CountingEngineer()
    se = _make_evaluator(eng)

    se._get_prefix_feature_row(df, 110)
    assert len(eng.calls) == 1

    # (a) 行数变化：新一期入库
    df_longer = _make_df(n=121)
    se._get_prefix_feature_row(df_longer, 110)
    assert len(eng.calls) == 2, "行数变化后不得复用旧指纹的结果"

    # (b) 行数、期号都不变，但末行号码被订正
    df_fixed = df.copy()
    last_wan = int(df_fixed["wan"].iloc[-1])
    df_fixed.loc[df_fixed.index[-1], "wan"] = (last_wan + 1) % 10
    se._get_prefix_feature_row(df_fixed, 110)
    assert len(eng.calls) == 3, "同一期号被订正重写后不得复用旧指纹的结果"

    # (c) 末行期号变化（同长度）
    df_reperiod = df.copy()
    df_reperiod.loc[df_reperiod.index[-1], "period"] = "2099999"
    se._get_prefix_feature_row(df_reperiod, 110)
    assert len(eng.calls) == 4


# ───────────────────────────────────────────────────────────────────────────
# 用例 4：抽取口径隔离（select_top / feature_selection_method）
# ───────────────────────────────────────────────────────────────────────────
def test_selector_signature_prevents_cross_config_reuse():
    df = _make_df()

    eng_a = _CountingEngineer()
    se_a = _make_evaluator(eng_a, {"select_top": None, "feature_selection_method": "rfe"})
    se_a._get_prefix_feature_row(df, 110)
    assert len(eng_a.calls) == 1

    eng_b = _CountingEngineer()
    se_b = _make_evaluator(eng_b, {"select_top": 171, "feature_selection_method": "rfe"})
    se_b._get_prefix_feature_row(df, 110)
    assert len(eng_b.calls) == 1, "不同 select_top 不得串用同一份缓存"

    eng_c = _CountingEngineer()
    se_c = _make_evaluator(eng_c, {"select_top": None, "feature_selection_method": "all"})
    se_c._get_prefix_feature_row(df, 110)
    assert len(eng_c.calls) == 1, "不同 feature_selection_method 不得串用同一份缓存"

    # 同口径再次调用 → 命中（证明签名稳定，不会自己抖成 miss）
    eng_d = _CountingEngineer()
    se_d = _make_evaluator(eng_d, {"select_top": 171, "feature_selection_method": "rfe"})
    se_d._get_prefix_feature_row(df, 110)
    assert eng_d.calls == []


# ───────────────────────────────────────────────────────────────────────────
# 用例 5：满载淘汰不得整表清空
# ───────────────────────────────────────────────────────────────────────────
def test_eviction_drops_stale_version_not_whole_cache():
    df_old = _make_df(n=100)
    df_new = _make_df(n=120)  # 同一 seed ⇒ 前 100 行与 df_old 完全一致，只有指纹不同
    eng = _CountingEngineer()
    se = _make_evaluator(eng)
    se._PREFIX_CACHE_MAX = 4  # 实例级覆写，避免为测试塞满 512 条

    for ti in (96, 97, 98):
        se._get_prefix_feature_row(df_old, ti)
    assert len(se_module._PREFIX_ROW_CACHE) == 3

    # 第 2 次新版本写入时 len>=4 → 触发淘汰：应只清掉旧版本那 3 条
    se._get_prefix_feature_row(df_new, 110)
    se._get_prefix_feature_row(df_new, 111)

    keys = list(se_module._PREFIX_ROW_CACHE)
    assert keys, "淘汰不得把整表清空（模块级全清=整个周期去重收益归零）"
    assert all(k[0] == 120 for k in keys), "旧数据版本条目应被优先淘汰"
    assert len(keys) == 2


# ───────────────────────────────────────────────────────────────────────────
# 用例 6：失效入口本身可用（运维/测试依赖）
# ───────────────────────────────────────────────────────────────────────────
def test_reset_prefix_row_cache_clears_shared_store():
    df = _make_df()
    eng = _CountingEngineer()
    se = _make_evaluator(eng)
    se._get_prefix_feature_row(df, 110)
    assert len(se_module._PREFIX_ROW_CACHE) == 1

    reset_prefix_row_cache()
    assert se_module._PREFIX_ROW_CACHE == {}

    se._get_prefix_feature_row(df, 110)
    assert len(eng.calls) == 2, "清空后必须重新真实抽取"
