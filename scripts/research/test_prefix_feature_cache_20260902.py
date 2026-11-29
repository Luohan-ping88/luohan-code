"""
前缀特征行记忆化 验证（零 I/O、零生产文件写入、确定性 mock）
=============================================================
验证 2026-09-02 对 `src/core/strategy_evaluator.py` 的两处改动：

  P0′  : `_evaluate_strategy_simple` 原用「全量特征矩阵第 target_idx 行」→
         双重前视泄漏（(a) 无前缀不变性 (b) 用目标期自身行预测目标期）。
         现改为「严格早于 target_idx 的前缀特征行」。
  提速 : `_backtest_position` 每期重抽全量特征（5 位置 × W 期 = 5W 次）。
         现按 (数据指纹, target_idx) 记忆化 → W 次。

关键安全断言
------------
  * 去重缓存的是「对前缀单独抽取」的**逐位等价**结果，不复用全量矩阵的行；
  * 因此本测试用 marker 列做「指纹染色」：全量矩阵 marker=LEAK_MARK，
    前缀抽取 marker=len(prefix)=target_idx。若任何进入 predict() 的
    特征向量出现 LEAK_MARK / 出现非 target_idx 的值，即判定泄漏。

运行： venv/Scripts/python.exe scripts/research/test_prefix_feature_cache_20260902.py
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.core.strategy_evaluator import POSITION_NAMES, StrategyEvaluator  # noqa: E402

LEAK_MARK = 999999.0  # 全量特征矩阵的染色值（出现即代表前视泄漏）
N_ROWS = 300
TEST_WINDOW = 12
PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"  -- {detail}" if detail else ""))


class FakeEngineer:
    """确定性特征工程：返回 len(df) 行，marker 列 = len(df)（即前缀长度）。"""

    def __init__(self):
        self.calls = 0

    def extract_all_features(self, df, select_top=None, feature_selection_method="rfe"):
        self.calls += 1
        n = len(df)
        return pd.DataFrame(
            {
                "f0": np.arange(n, dtype=float),
                "f1": np.arange(n, dtype=float) * 2.0,
                "marker": np.full(n, float(n)),  # 前缀长度指纹
            }
        )


class FakePredictor:
    def __init__(self):
        self.is_trained = True
        self.seen = []  # 记录进入 predict 的特征向量

    def apply_strategy_weights(self, weights, ensemble_method=None, feature_selection=None):
        self.last_weights = dict(weights or {})

    def load_models(self):
        return True

    def predict(self, features, recent_original_data=None, top_k=8, use_rl=False, use_uncertainty=False):
        self.seen.append(np.asarray(features, dtype=float).copy())
        return {p: {"top_k": [0, 1, 2, 3, 4, 5, 6, 7]} for p in POSITION_NAMES}


def build_df(n=N_ROWS):
    rng = np.random.default_rng(20260902)
    return pd.DataFrame(
        {
            "period": [str(2026000 + i) for i in range(n)],
            "wan": rng.integers(0, 10, n),
            "qian": rng.integers(0, 10, n),
            "bai": rng.integers(0, 10, n),
            "shi": rng.integers(0, 10, n),
            "ge": rng.integers(0, 10, n),
        }
    )


def make_evaluator():
    ev = StrategyEvaluator.__new__(StrategyEvaluator)  # 跳过真实 __init__（不读模型/不写文件）
    ev._prefix_row_cache = {}
    ev._prefix_cache_stats = {"hits": 0, "misses": 0}
    ev.engineer = FakeEngineer()
    ev.predictor = FakePredictor()
    ev.collector = None
    ev.evaluation_history = []
    ev.feature_config = {"select_top": None, "feature_selection_method": "rfe"}
    ev.prediction_feature_cols = []
    ev._features_aligned = False
    # 强制走非契约分支（FakeEngineer 不产出契约列）
    ev._ensure_prediction_features = lambda: False
    return ev


def main():
    print("=" * 78)
    print("前缀特征行记忆化 · 隔离验证（P0′ 无泄漏 + 去重提速）")
    print("=" * 78)

    df = build_df()
    n_total = len(df)
    test_start_idx = n_total - TEST_WINDOW

    # ---------- V1: 逐位等价 + 缓存命中 ----------
    print("\n[V1] 缓存内容 = 对前缀单独抽取（逐位等价），二次调用命中缓存")
    ev = make_evaluator()
    t_idx = test_start_idx + 3
    row1, cols1 = ev._get_prefix_feature_row(df, t_idx)
    calls_after_first = ev.engineer.calls
    row2, cols2 = ev._get_prefix_feature_row(df, t_idx)
    direct = ev.engineer.extract_all_features(df.iloc[:t_idx]).iloc[-1]  # 参照：直接抽取
    check("V1.1 首次调用触发 1 次真实抽取", calls_after_first == 1, f"calls={calls_after_first}")
    check("V1.2 二次调用未再抽取（命中缓存）", ev.engineer.calls == 2, f"calls={ev.engineer.calls}")
    check("V1.3 命中计数正确", ev._prefix_cache_stats == {"hits": 1, "misses": 1},
          str(ev._prefix_cache_stats))
    check("V1.4 marker == 前缀长度 target_idx", float(row1["marker"]) == float(t_idx),
          f"marker={float(row1['marker'])} target_idx={t_idx}")
    check("V1.5 与直接抽取逐位等价", np.allclose(row1.values.astype(float),
          direct.values.astype(float), rtol=0, atol=0))
    check("V1.6 缓存返回同一对象（无重算）", row1 is row2)

    # ---------- V2: _backtest_position 去重 5W -> W ----------
    print("\n[V2] _backtest_position：5 位置 × W 期，抽取次数应为 W（去重前 5W）")
    ev = make_evaluator()
    ev.engineer.calls = 0
    for pos in POSITION_NAMES:
        ev._backtest_position(pos, df, test_start_idx, TEST_WINDOW, ["f0", "f1", "marker"])
    expect = TEST_WINDOW
    check("V2.1 抽取次数 == W", ev.engineer.calls == expect,
          f"calls={ev.engineer.calls} expect={expect} (去重前={5*TEST_WINDOW})")
    check("V2.2 命中 4W 次", ev._prefix_cache_stats["hits"] == 4 * TEST_WINDOW,
          str(ev._prefix_cache_stats))
    markers = [float(v[2]) for v in ev.predictor.seen]
    check("V2.3 全部特征向量 marker 均等于各自 target_idx（无泄漏）",
          markers == [float(test_start_idx + i) for i in range(TEST_WINDOW)] * 5,
          f"markers(前10)={markers[:10]}")
    check("V2.4 未出现全量矩阵染色值 LEAK_MARK", LEAK_MARK not in markers)

    # ---------- V3: _evaluate_strategy_simple 无前视（P0′ 核心） ----------
    print("\n[V3] _evaluate_strategy_simple：不得使用全量矩阵第 target_idx 行（P0′）")
    ev = make_evaluator()
    # 全量特征矩阵：marker 全部染成 LEAK_MARK（模拟「用全量数据抽取」的结果）
    df_features_full = pd.DataFrame(
        {
            "f0": np.zeros(n_total),
            "f1": np.zeros(n_total),
            "marker": np.full(n_total, LEAK_MARK),
        }
    )
    strategy = {"model_weights": {"stacking": 1.0}, "feature_selection": "all",
                "ensemble_method": "weighted_average"}
    res = ev._evaluate_strategy_simple("s1", strategy, df, df_features_full,
                                       test_start_idx, TEST_WINDOW)
    seen = np.asarray(ev.predictor.seen)
    check("V3.1 评估成功", bool(res.get("success")), str(res.get("error", "")))
    check("V3.2 抽取次数 == W（6 策略共享前缀后仍为 W）", ev.engineer.calls == TEST_WINDOW,
          f"calls={ev.engineer.calls}")
    check("V3.3 无一条特征来自全量矩阵（marker≠LEAK_MARK）",
          bool(np.all(seen[:, 2] != LEAK_MARK)), f"seen_markers={seen[:, 2].tolist()}")
    check("V3.4 marker == 前缀长度（严格早于目标期）",
          seen[:, 2].tolist() == [float(test_start_idx + i) for i in range(TEST_WINDOW)],
          f"seen_markers={seen[:, 2].tolist()}")
    check("V3.5 total_tests == 5 × W", res["overall"]["total_tests"] == 5 * TEST_WINDOW,
          str(res["overall"]["total_tests"]))

    # ---------- V4: 多策略共享（第一阶段 6 策略只抽 W 次） ----------
    print("\n[V4] 第一阶段 6 个策略共用同一批前缀")
    ev = make_evaluator()
    for k in range(6):
        ev._evaluate_strategy_simple(f"s{k}", strategy, df, df_features_full,
                                     test_start_idx, TEST_WINDOW)
    check("V4.1 6 策略总抽取 == W", ev.engineer.calls == TEST_WINDOW,
          f"calls={ev.engineer.calls} (去重前={6*TEST_WINDOW})")
    check("V4.2 命中 5W", ev._prefix_cache_stats["hits"] == 5 * TEST_WINDOW,
          str(ev._prefix_cache_stats))

    # ---------- V5: 数据指纹失效（跨周期不串用） ----------
    print("\n[V5] 数据指纹变化 → 缓存失效")
    ev = make_evaluator()
    ev._get_prefix_feature_row(df, t_idx)
    c1 = ev.engineer.calls
    df2 = build_df(n_total + 1)  # 多一期（行数 + 期号变化）
    ev._get_prefix_feature_row(df2, t_idx)
    check("V5.1 数据增长后重新抽取", ev.engineer.calls == c1 + 1,
          f"calls {c1} -> {ev.engineer.calls}")
    row_df2, _ = ev._get_prefix_feature_row(df2, t_idx)
    check("V5.2 新数据 marker 正确", float(row_df2["marker"]) == float(t_idx))
    # 只改最后一期期号（行数不变）也应失效
    df3 = df.copy()
    df3.loc[df3.index[-1], "period"] = "9999999"
    ev._get_prefix_feature_row(df3, t_idx)
    check("V5.3 仅期号变化也失效", ev.engineer.calls == c1 + 2, f"calls={ev.engineer.calls}")

    # ---------- V6: 数据不足 & 缓存上限保护 ----------
    print("\n[V6] 边界保护")
    ev = make_evaluator()
    row, cols = ev._get_prefix_feature_row(df, 10)  # <50 行
    check("V6.1 数据不足返回 (None, None) 且不抽取", row is None and cols is None
          and ev.engineer.calls == 0, f"calls={ev.engineer.calls}")
    ev = make_evaluator()
    ev._PREFIX_CACHE_MAX = 5
    for k in range(20):
        ev._get_prefix_feature_row(df, 100 + k)
    check("V6.2 缓存条目不超过上限", len(ev._prefix_row_cache) <= 5,
          f"size={len(ev._prefix_row_cache)}")

    print("\n" + "=" * 78)
    print(f"结果: {len(PASS)} PASS / {len(FAIL)} FAIL")
    if FAIL:
        for f in FAIL:
            print("  FAIL ->", f)
    print("=" * 78)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
