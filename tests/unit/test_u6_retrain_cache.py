"""U6（=③b）重训结果缓存 定向测试（2026-10-27）

背景：`_fit_heldout_predictor` 每次新建 predictor 并全量重训（实测 ~820s/次），
单周期 17 次重训只覆盖 5 个窗口，最大复用距离 3。U6 用 4 条 LRU 快照缓存消除
12 次重复训练 + 12 次 1694 列整矩阵特征抽取（各 ~28s）。

本文件锁住 6 条不可退化的性质：
  1. **确定性**：fit 前播种全局 RNG、fit 后还原 ⇒ 同数据两次真训结果逐位相同；
     且还原生效（调用方 RNG 序列不被污染）。
  2. **命中不重训**：同数据第二次调用 0 次 fit，且拿到的是独立对象（母本不出场）。
  3. **数据失效**：行数/末期期号/末行号码任一变化 ⇒ miss。
  4. **口径隔离**：特征契约列变化 ⇒ miss。
  5. **LRU 淘汰**：超过容量时淘汰最旧，不整表清空。
  6. **双重置**：命中者不得携带 `_prev_weights`（predict 漂移不得被固化进缓存）。

隔离约束：`EnhancedPL5Predictor` 被替换为 stub（不加载/不写生产 pkl），engineer 为
确定性 stub，`__new__` 跳过 `__init__`。
"""

import numpy as np
import pandas as pd
import pytest

import src.core.strategy_evaluator as se_module
from src.core.strategy_evaluator import StrategyEvaluator, reset_retrain_cache

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


# ───────────────────────────────────────────────────────────────────────────
# Stub 组件
# ───────────────────────────────────────────────────────────────────────────
class StubFitPredictor:
    """模拟「受全局 RNG 影响的训练」：nonce 来自 np.random.rand()。

    这样只要播种/还原逻辑正确，nonce 就能作为「训练结果是否逐位相同」的判据。
    """

    fit_calls: list = []  # 类级：跨实例累计 (行数, nonce)

    def __init__(self, model_config=None):
        self.is_trained = False
        self.feature_cols: list[str] = []
        self.weights = {
            "stacking": 0.2857,
            "hmm": 0.1071,
            "copula": 0.1786,
            "bsts": 0.1429,
            "mamba": 0.1429,
            "itransformer": 0.1429,
        }
        self.model_config = model_config
        self.fit_nonce = None

    def load_models(self):
        self.is_trained = True
        return True

    def fit(self, df_features, feature_cols, parallel=False, incremental=False):
        # 未播种时每次不同；播种后必然相同 —— 与真实 HMM 初始化同构
        self.fit_nonce = float(np.random.rand())
        type(self).fit_calls.append((len(df_features), self.fit_nonce))
        self.is_trained = True
        self.feature_cols = list(feature_cols)
        return True


class StubEngineer:
    def __init__(self):
        self.extract_calls: list[int] = []

    def extract_all_features(
        self, df, select_top=None, feature_selection_method="rfe", **kwargs
    ):  # kwargs 对齐真实 FeatureEngineer 签名
        self.extract_calls.append(len(df))
        out = pd.DataFrame(index=df.index)
        out["a"] = np.arange(len(df), dtype=float)
        out["b"] = np.arange(len(df), dtype=float) * 2
        return out


def _make_df(n: int = 120, seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {
            "period": [str(2026001 + i) for i in range(n)],
            **{p: rng.integers(0, 10, n) for p in POSITIONS},
        }
    )


def _make_evaluator(engineer=None) -> StrategyEvaluator:
    obj = StrategyEvaluator.__new__(StrategyEvaluator)
    obj._features_aligned = True
    obj.prediction_feature_cols = ["a", "b"]
    obj.feature_config = {"select_top": None, "feature_selection_method": "rfe"}
    obj.engineer = engineer if engineer is not None else StubEngineer()
    obj._prefix_cache_stats = {"hits": 0, "misses": 0}
    obj._eval_feature_cols = None
    obj.predictor = StubFitPredictor()
    return obj


@pytest.fixture(autouse=True)
def _clean_retrain_cache(monkeypatch):
    reset_retrain_cache()
    StubFitPredictor.fit_calls = []
    monkeypatch.setattr(se_module, "EnhancedPL5Predictor", StubFitPredictor)
    monkeypatch.delenv("PL5_RETRAIN_CACHE", raising=False)
    # 缓存开关还受主机可用内存门控（默认 400MB）；低内存环境下会静默禁用缓存，
    # 使本文件 4 个「应命中/应入缓存」用例变成环境性失败。测试只验证缓存语义，
    # 与主机内存无关，故把门控阈值归零（不改生产常量）。
    monkeypatch.setattr(se_module, "_RETRAIN_CACHE_MIN_AVAIL_MB", 0.0)
    yield
    reset_retrain_cache()
    StubFitPredictor.fit_calls = []


# ───────────────────────────────────────────────────────────────────────────
# 用例 1：播种 ⇒ fit 确定性；且调用方 RNG 序列被还原
# ───────────────────────────────────────────────────────────────────────────
def test_seeded_fit_is_deterministic_and_restores_rng(monkeypatch):
    monkeypatch.setenv("PL5_RETRAIN_CACHE", "0")  # 关缓存，强制两次真训
    df = _make_df()

    # 固定调用方 RNG 起点，记录 fit 之前的期望序列
    np.random.seed(999)
    expected_next = float(np.random.rand())
    np.random.seed(999)

    se1 = _make_evaluator()
    se1._fit_heldout_predictor(df.iloc[:110])
    after_first = float(np.random.rand())  # 调用方拿到的下一个随机数

    se2 = _make_evaluator()
    se2._fit_heldout_predictor(df.iloc[:110])

    nonces = [n for _, n in StubFitPredictor.fit_calls]
    assert len(nonces) == 2
    assert nonces[0] == nonces[1], "播种后两次 fit 的随机结果必须逐位相同"
    assert after_first == expected_next, "fit 后必须还原全局 RNG 状态（不得污染调用方序列）"


# ───────────────────────────────────────────────────────────────────────────
# 用例 2：命中不重训，且交出独立对象
# ───────────────────────────────────────────────────────────────────────────
def test_second_call_hits_cache_without_refit():
    df = _make_df()
    eng = StubEngineer()
    se1 = _make_evaluator(eng)
    assert se1._fit_heldout_predictor(df.iloc[:110]) is True
    assert len(StubFitPredictor.fit_calls) == 1
    assert len(eng.extract_calls) == 1

    se2 = _make_evaluator(eng)
    assert se2._fit_heldout_predictor(df.iloc[:110]) is True
    assert len(StubFitPredictor.fit_calls) == 1, "命中时不得再次 fit"
    assert len(eng.extract_calls) == 1, "命中时不得再做 1694 列整矩阵特征抽取"
    assert se_module._RETRAIN_CACHE_STATS["hits"] == 1
    assert se_module._RETRAIN_CACHE_STATS["misses"] == 1

    # 独立对象：改命中者的权重不得影响缓存母本与后续命中者
    se2.predictor.weights["stacking"] = 0.99
    se2.predictor._prev_weights = np.array([1.0])
    se3 = _make_evaluator(eng)
    se3._fit_heldout_predictor(df.iloc[:110])
    assert abs(se3.predictor.weights["stacking"] - 0.2857) < 1e-9
    assert not hasattr(se3.predictor, "_prev_weights"), "命中者不得携带 _prev_weights"


# ───────────────────────────────────────────────────────────────────────────
# 用例 3：数据变化必须失效（三路指纹）
# ───────────────────────────────────────────────────────────────────────────
def test_data_change_invalidates_retrain_cache():
    df = _make_df(n=120)
    se = _make_evaluator()

    se._fit_heldout_predictor(df.iloc[:110])
    assert len(StubFitPredictor.fit_calls) == 1

    se._fit_heldout_predictor(df.iloc[:111])  # 行数变化
    assert len(StubFitPredictor.fit_calls) == 2

    df_trim = _make_df(n=120).iloc[:110].copy()
    df_trim.loc[df_trim.index[-1], "ge"] = (int(df_trim["ge"].iloc[-1]) + 1) % 10
    se._fit_heldout_predictor(df_trim)  # 同长度同末行期号，末行号码变
    assert len(StubFitPredictor.fit_calls) == 3

    df_rep = _make_df(n=120).iloc[:110].copy()
    df_rep.loc[df_rep.index[-1], "period"] = "2099999"
    se._fit_heldout_predictor(df_rep)  # 末行期号变
    assert len(StubFitPredictor.fit_calls) == 4


# ───────────────────────────────────────────────────────────────────────────
# 用例 4：特征口径隔离（契约列变化 ⇒ 不串用）
# ───────────────────────────────────────────────────────────────────────────
def test_contract_change_invalidates_retrain_cache():
    df = _make_df()
    se = _make_evaluator()
    se._fit_heldout_predictor(df.iloc[:110])
    assert len(StubFitPredictor.fit_calls) == 1

    se.prediction_feature_cols = ["a", "b", "c"]  # 契约列变化
    se._fit_heldout_predictor(df.iloc[:110])
    assert len(StubFitPredictor.fit_calls) == 2

    # 回到原契约 ⇒ 仍能命中第一次的条目（未被覆盖）
    se.prediction_feature_cols = ["a", "b"]
    se._fit_heldout_predictor(df.iloc[:110])
    assert len(StubFitPredictor.fit_calls) == 2, "原口径条目应仍在缓存中"


# ───────────────────────────────────────────────────────────────────────────
# 用例 5：LRU 淘汰（不整表清空）
# ───────────────────────────────────────────────────────────────────────────
def test_lru_eviction_keeps_recent_entries(monkeypatch):
    monkeypatch.setattr(se_module, "_RETRAIN_CACHE_MAX", 2)
    df = _make_df(n=130)
    se = _make_evaluator()

    se._fit_heldout_predictor(df.iloc[:110])  # A
    se._fit_heldout_predictor(df.iloc[:111])  # B
    se._fit_heldout_predictor(df.iloc[:112])  # C → 顶掉 A
    assert len(se_module._RETRAIN_CACHE) == 2
    assert se_module._RETRAIN_CACHE_STATS["evictions"] == 1

    before = len(StubFitPredictor.fit_calls)
    se._fit_heldout_predictor(df.iloc[:111])  # B 仍在 → 命中
    assert len(StubFitPredictor.fit_calls) == before
    se._fit_heldout_predictor(df.iloc[:110])  # A 已被顶掉 → 重训
    assert len(StubFitPredictor.fit_calls) == before + 1


# ───────────────────────────────────────────────────────────────────────────
# 用例 6：开关与失效入口
# ───────────────────────────────────────────────────────────────────────────
def test_kill_switch_disables_cache(monkeypatch):
    monkeypatch.setenv("PL5_RETRAIN_CACHE", "0")
    df = _make_df()
    se = _make_evaluator()
    se._fit_heldout_predictor(df.iloc[:110])
    se._fit_heldout_predictor(df.iloc[:110])
    assert len(StubFitPredictor.fit_calls) == 2, "开关关闭时必须每次都真训"
    assert len(se_module._RETRAIN_CACHE) == 0


def test_reset_retrain_cache_clears_entries_and_stats():
    df = _make_df()
    se = _make_evaluator()
    se._fit_heldout_predictor(df.iloc[:110])
    assert len(se_module._RETRAIN_CACHE) == 1

    reset_retrain_cache()
    assert se_module._RETRAIN_CACHE == {}
    assert se_module._RETRAIN_CACHE_STATS["fit_calls"] == 0

    se._fit_heldout_predictor(df.iloc[:110])
    assert len(StubFitPredictor.fit_calls) == 2, "清空后必须重训"
