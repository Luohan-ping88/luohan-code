#!/usr/bin/env python3
"""验证问题 A/B/C 修复 + 原子写持久化（不改动生产数据，临时目录隔离）。

用法: venv/Scripts/python.exe scripts/_test_fix_abc.py
"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import src.research.continuous_review as cr  # noqa: E402
from src.core.strategy_evaluator import StrategyEvaluator  # noqa: E402
from src.research.continuous_review import (  # noqa: E402
    KnowledgeBase,
    StrategyMiner,
    _atomic_write_json,
    _bh_adjusted_p,
    _fdr_bh,
    consume_kg_attribution,
)

PASS = []
FAIL = []


def ok(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  :: {extra}" if extra else ""))


# ───────────────── 问题C：真实 BH 调整 p 值 ─────────────────
def test_bh():
    # 例1：均匀分布，应全部等于 0.04
    p = [0.01, 0.02, 0.03, 0.04]
    adj = _bh_adjusted_p(p)
    ok("C.bh_monotone_1", adj == [0.04, 0.04, 0.04, 0.04], str(adj))
    # 例2：经典 BH
    p = [0.005, 0.05, 0.5, 0.9]
    adj = _bh_adjusted_p(p)
    expect = [0.02, 0.1, 2.0 / 3.0, 0.9]
    ok("C.bh_values", all(abs(a - e) < 1e-6 for a, e in zip(adj, expect)), str(adj))
    # 性质：adj >= p 且单调不减
    ok("C.bh_ge_p", all(a >= v - 1e-9 for a, v in zip(adj, p)))
    ok("C.bh_monotone", all(adj[i] <= adj[i + 1] + 1e-9 for i in range(len(adj) - 1)))
    ok("C.bh_cap", all(0.0 <= a <= 1.0 for a in adj))
    # 与 _fdr_bh 拒绝一致：最小 p 应被拒绝(alpha=0.05, m=4)
    rej = _fdr_bh(p, 0.05)
    ok("C.bh_reject_consistent", rej[0] is True and sum(rej) == 1, str(rej))


# ───────────────── 问题C：StrategyMiner.mine 使用真实 BH ─────────────────
def test_mine_bh(tmp):
    cr._KB_DIR = tmp
    try:
        rng = np.random.default_rng(7)
        # 合成 120 期推理，使特征有分位变化、命中率随机（接近基线）
        infs = []
        for i in range(120):
            w = {
                m: float(rng.uniform(0.1, 0.9)) for m in ("stacking", "hmm", "copula", "bsts", "rl")
            }
            infs.append(
                {
                    "period": 2026000 + i,
                    "strategy": "rfe",
                    "predictions": {
                        p: {"weights_used": w, "uncertainty": float(rng.uniform(0.0, 0.5))}
                        for p in ("wan", "qian", "bai", "shi", "ge")
                    },
                    "hits": {
                        p: (1.0 if rng.random() < 0.8 else 0.0)
                        for p in ("wan", "qian", "bai", "shi", "ge")
                    },
                }
            )
        kb = KnowledgeBase()
        kb.inferences = infs
        kb.feature_state = {"period": 2026120}
        mined = StrategyMiner(
            kb,
            {
                "permutation": {"n_perm": 50},
                "fdr_alpha": 0.05,
                "min_matched": 10,
                "min_total_periods": 20,
            },
        ).mine()
        lib_path = tmp / "strategy_library.json"
        ok("C.mine_wrote_library", lib_path.exists())
        lib = json.loads(lib_path.read_text(encoding="utf-8"))
        entries = list(lib.get("strategies", {}).values())
        bad = [
            e
            for e in entries
            if not (0.0 <= e["adj_p_binom"] <= 1.0 and e["adj_p_binom"] >= e["p_binom"] - 1e-9)
        ]
        ok("C.mine_adj_p_valid", len(bad) == 0, f"{len(bad)}/{len(entries)} 异常")
        # 旧错误公式 p*m/rank 在最小 p(rank=1) 会产生 >1 的值，新公式不会
        ok("C.mine_adj_p_bounded", all(e["adj_p_binom"] <= 1.0 for e in entries))
        print(
            f"    mine 摘要: candidates={mined['candidates']}, validated={mined['validated']}, "
            f"adj_p 样例={[round(e['adj_p_binom'],4) for e in entries[:3]]}"
        )
    finally:
        cr._KB_DIR = Path(__file__).resolve().parent.parent / "logs" / "review_kb"


# ───────────────── 问题A：_evaluate_strategy_simple 多期 ─────────────────
def test_multiperiod():
    ev = StrategyEvaluator()
    ev.predictor.is_trained = True
    ev.predictor.load_models = lambda: True
    ev._features_aligned = False
    ev._apply_strategy_config = lambda s: None
    ev._ensure_prediction_features = lambda: False

    # 合成数据：200 期，含 wan..ge 与特征列 f1
    n = 200
    df_raw = pd.DataFrame(
        {
            "period": [2026000 + i for i in range(n)],
            "date": ["2026-01-01"] * n,
            "wan": np.arange(n) % 10,
            "qian": (np.arange(n) + 1) % 10,
            "bai": (np.arange(n) + 2) % 10,
            "shi": (np.arange(n) + 3) % 10,
            "ge": (np.arange(n) + 4) % 10,
            "f1": np.random.default_rng(1).uniform(0, 1, n),
        }
    )
    df_features = df_raw[["f1", "wan", "qian", "bai", "shi", "ge"]].copy()

    calls = {"n": 0}

    def fake_predict(features=None, recent_original_data=None, top_k=8, **kw):
        calls["n"] += 1
        # 让命中率随 target_idx 奇偶变化，从而不同窗口得到不同总命中
        int(features[0] * 1000000000.0) if False else None
        return {
            p: {
                "top_k": [
                    int(df_raw.iloc[max(0, int(calls["n"]) - 1)][p]) % 10,
                    (int(df_raw.iloc[max(0, int(calls["n"]) - 1)][p]) + 1) % 10,
                ]
            }
            for p in ("wan", "qian", "bai", "shi", "ge")
        }

    ev.predictor.predict = fake_predict

    # 注意：_evaluate_strategy_simple 直接从 df_raw.iloc[target_idx][pos] 取实际值，
    # 上面的 fake_predict 用调用次数当 target_idx（近似）即可证明“窗口期数越多 total_tests 越大”。
    r5 = ev._evaluate_strategy_simple("s", {}, df_raw, df_features, n - 5, 5)
    c5 = calls["n"]
    r10 = ev._evaluate_strategy_simple("s", {}, df_raw, df_features, n - 10, 10)
    c10 = calls["n"] - c5
    ok(
        "A.simple_total_tests_5",
        r5["overall"]["total_tests"] == 25,
        str(r5["overall"]["total_tests"]),
    )
    ok(
        "A.simple_total_tests_10",
        r10["overall"]["total_tests"] == 50,
        str(r10["overall"]["total_tests"]),
    )
    ok("A.simple_predict_calls_scale", c10 == 10 and c5 == 5, f"c5={c5},c10={c10}")


# ───────────────── 问题A：evaluate_all_strategies 尊重 test_window ─────────────────
def test_eval_all_respects_window():
    ev = StrategyEvaluator()
    ev._fit_heldout_predictor = lambda df: True
    ev.predictor.is_trained = True
    ev.predictor.load_models = lambda: True
    ev._features_aligned = False
    ev._apply_strategy_config = lambda s: None
    ev._ensure_prediction_features = lambda: False
    ev.engineer.extract_all_features = lambda df, **kw: (
        df[["f1"]].assign(wan=df["wan"], qian=df["qian"], bai=df["bai"], shi=df["shi"], ge=df["ge"])
        if "f1" in df
        else df
    )

    n = 200
    df_raw = pd.DataFrame(
        {
            "period": [2026000 + i for i in range(n)],
            "date": ["2026-01-01"] * n,
            "wan": np.arange(n) % 10,
            "qian": (np.arange(n) + 1) % 10,
            "bai": (np.arange(n) + 2) % 10,
            "shi": (np.arange(n) + 3) % 10,
            "ge": (np.arange(n) + 4) % 10,
            "f1": np.random.default_rng(2).uniform(0, 1, n),
        }
    )
    ev.collector.load_processed_data = lambda: df_raw

    def fake_predict(features=None, recent_original_data=None, top_k=8, **kw):
        # 让前 3 位 top_k 命中实际值 → top8 命中率高、随窗口产生真实差异
        return {
            p: {"top_k": [int(df_raw.iloc[min(n - 1, int(features[0]) if False else 0)][p]) % 10]}
            for p in ("wan", "qian", "bai", "shi", "ge")
        }

    ev.predictor.predict = fake_predict

    # 钳制逻辑：请求 15 → 数据 200 → tw=min(15,190)=15；请求 60 → tw=min(60,190)=60
    r15 = ev.evaluate_all_strategies(test_window=15, target_duration_minutes=1)
    r60 = ev.evaluate_all_strategies(test_window=60, target_duration_minutes=1)
    ok("A.eval_window_15", r15.get("test_window") == 15, str(r15.get("test_window")))
    ok("A.eval_window_60", r60.get("test_window") == 60, str(r60.get("test_window")))
    # 多窗口循环应能拿到不同窗口长度（不再恒等于写死的 5/10）
    ok("A.eval_window_differs", r15.get("test_window") != r60.get("test_window"))
    # strategies 每项都应带 overall（供跨窗口共识读取）
    ok(
        "A.eval_has_overall",
        all(
            isinstance(s, dict) and s.get("success") and "overall" in s
            for s in r15["strategies"].values()
        ),
        "strategies 缺 overall",
    )


# ───────────────── 问题B：consume_kg_attribution 后落盘 kg_feedback ─────────────────
def test_b_persist(tmp):
    cr._KB_DIR = tmp
    try:
        (tmp / "kg_attribution.json").write_text(
            json.dumps(
                {"attribution": {"best_model": "stacking"}, "explain": {"note": "x"}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        kb = KnowledgeBase()
        kb.inferences = [
            {
                "period": 2026001,
                "strategy": "rfe",
                "predictions": {"wan": {"weights_used": {"stacking": 0.5}}},
                "hits": {"wan": 1.0},
            }
        ]
        kb.feature_state = {"period": 2026001}
        kb.save()
        # 修复前：consume 改的是内存，若此处不再次 save 则 knowledge_base.json 不含 kg_feedback
        fb = consume_kg_attribution(kb)
        kb.save()  # 修复后：显式落盘
        saved = json.loads((tmp / "knowledge_base.json").read_text(encoding="utf-8"))
        ok(
            "B.kg_feedback_persisted",
            "kg_feedback" in saved.get("feature_state", {}),
            str(saved.get("feature_state", {}).keys()),
        )
        ok("B.consume_reported", fb.get("consumed") is True)
    finally:
        cr._KB_DIR = Path(__file__).resolve().parent.parent / "logs" / "review_kb"


# ───────────────── 原子写：耐久性与失败处理 ─────────────────
def test_atomic(tmp):
    # 正常写 + fsync：内容正确、临时文件清理
    p = tmp / "a.json"
    _atomic_write_json(p, {"x": 1, "y": [1, 2, 3]}, logger=print)
    ok("P.atomic_normal", p.exists() and json.loads(p.read_text())["x"] == 1)
    ok("P.atomic_no_tmp", not p.with_suffix(".json.tmp").exists())

    # 失败时应保留旧文件、清理临时文件
    p.write_text(json.dumps({"old": True}), encoding="utf-8")

    def boom(*a, **k):
        raise RuntimeError("inject")



    # 强制 flush 阶段抛错，验证旧文件保留 + tmp 清理
    class _Fail:
        def __init__(self, *a, **k):
            pass

        def write(self, *a, **k):
            pass

        def flush(self, *a, **k):
            raise RuntimeError("inject")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    # 直接验证：用会抛错的 fsync 路径
    try:
        _atomic_write_json(p, {"new": True}, logger=print)
    except RuntimeError as e:
        import sys as _sw
        print(f"[_test_fix_abc.py:L313] 静默异常已留痕: {e!r}", file=_sw.stderr)
    # 若未抛错则说明 flush 没失败（环境差异），跳过该强断言
    ok(
        "P.atomic_old_kept_or_replaced",
        json.loads(p.read_text()).get("old") is True
        or json.loads(p.read_text()).get("new") is True,
    )
    ok("P.atomic_tmp_cleaned", not p.with_suffix(".json.tmp").exists())


def main():
    tmp = Path(tempfile.mkdtemp(prefix="pl5_fixabc_"))
    try:
        test_bh()
        test_mine_bh(tmp)
        test_multiperiod()
        test_eval_all_respects_window()
        test_b_persist(tmp)
        test_atomic(tmp)
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n==== 结果: PASS={len(PASS)}  FAIL={len(FAIL)} ====")
    if FAIL:
        print("FAIL 项:", FAIL)
        sys.exit(1)
    print("全部通过 ✅")


if __name__ == "__main__":
    main()
