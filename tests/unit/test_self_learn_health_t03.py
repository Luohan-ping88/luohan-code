# -*- coding: utf-8 -*-
"""【2026-09-27 T03】桶注册表 + 双熵仪表回归。

台账经 conftest ``_isolate_selflearn_ledgers`` 沙箱；注册表为只读 config。
"""
import math

import pytest

from src.core.self_learn_health import bucket_registry as br
from src.core.self_learn_health import entropy as en


def test_registry_loads():
    reg = br.load_registry()
    assert len(reg.get("buckets", [])) >= 20
    enabled = [b for b in reg["buckets"] if b.get("enabled")]
    assert len(enabled) >= 10
    assert reg.get("default_bucket") == "UNCLASSIFIED"


def test_resolve_priority_order():
    """priority 降序：高优先桶命中即停（不落到低优先）。"""
    # SWB_BREAKOUT_MULTI(priority 20) 先于 SWB_BREAKOUT_SINGLE
    r = br.resolve_bucket({"short_window_break": {"breakout_positions": ["a", "b", "c"]}})
    assert r["bucket_id"] == "SWB_BREAKOUT_MULTI" and r["matched"] is True


def test_resolve_empty_sources_defaults():
    r = br.resolve_bucket({})
    assert r["bucket_id"] == "UNCLASSIFIED" and r["matched"] is False
    assert r["n_sources_present"] == 0


def test_predicate_ops():
    obj = {"n": 3, "flag": True, "name": "abc", "score": 0.7, "items": [1, 2, 3]}
    P = br.evaluate_predicate
    assert P(obj, {"field": "n", "op": "len_eq", "threshold": 1}) is False
    assert P(obj, {"field": "items", "op": "len_ge", "threshold": 2}) is True
    assert P(obj, {"field": "flag", "op": "is_true"}) is True
    assert P(obj, {"field": "name", "op": "str_contains", "threshold": "b"}) is True
    assert P(obj, {"field": "score", "op": "ge", "threshold": 0.5}) is True
    assert P(obj, {"field": "missing.x", "op": "exists"}) is False
    assert P(obj, {"field": "n", "op": "unknown_op"}) is False  # 未知 op 安全 False


def test_coverage_stats_and_insufficient():
    st = br.coverage_stats(["A", "A", "B", "C", "D"])
    assert st["total"] == 5 and st["distinct"] == 4 and st["status"] == "OK"
    assert st["distribution"]["A"]["ratio"] == pytest.approx(0.4)
    empty = br.coverage_stats([])
    assert empty["total"] == 0 and empty["status"] == "INFO_INSUFFICIENT"
    assert empty["distribution"] == {}


def test_entropy_insufficient_fails_closed():
    st = en.entropy_stats(["a", "b"], ["S1", "S1"])
    assert st["status"] == "INFO_INSUFFICIENT" and st["H_A"] is None and st["MI"] is None


def test_entropy_pure_lookup_vs_mixed():
    # 纯查表：每个状态唯一动作 → H(A|S)=0
    acts = ["x"] * 10 + ["y"] * 10 + ["z"] * 10
    sts = ["S1"] * 10 + ["S2"] * 10 + ["S3"] * 10
    st = en.entropy_stats(acts, sts)
    assert st["status"] == "OK"
    assert st["H_A_given_S"] == pytest.approx(0.0, abs=1e-9)
    assert st["MI"] == pytest.approx(st["H_A"], abs=1e-9)
    # 混合：条件熵介于 0 与 H(A) 之间
    mixed_acts = ["a1", "a2"] * 15
    mixed_sts = (["S1"] * 15) + (["S2"] * 15)
    st2 = en.entropy_stats(mixed_acts, mixed_sts)
    assert 0.0 < st2["H_A_given_S"] < st2["H_A"] + 1e-9


def test_entropy_norm_denominator_single_action():
    """观测动作基数=1 时归一化分母安全（log2(1)=0 → 用 1.0 兜底，不出 NaN/除零）。"""
    st = en.entropy_stats(["a"] * 30, ["S1"] * 15 + ["S2"] * 15)
    assert st["status"] == "OK"
    assert st["H_A"] == 0.0 and st["H_A_norm"] == 0.0
    assert not math.isnan(st["H_AS_norm"])


def test_rolling_windows():
    # 90 条 → 3 窗 × 30 样本（恰达 MIN_PAIRS）→ 全 OK
    recs = [{"action": f"a{i % 3}", "state_bucket_id": f"S{i % 2}"} for i in range(90)]
    outs = en.rolling_entropy_stats(recs, window=30)
    assert len(outs) == 3 and all(o["status"] == "OK" for o in outs)
    # 60 条 window=20 → 每窗 20 < 30 → 全 INFO_INSUFFICIENT（缺数不补零）
    recs2 = [{"action": f"a{i % 3}", "state_bucket_id": f"S{i % 2}"} for i in range(60)]
    outs2 = en.rolling_entropy_stats(recs2, window=20)
    assert len(outs2) == 3 and all(o["status"] == "INFO_INSUFFICIENT" for o in outs2)
    assert all(o["H_A"] is None for o in outs2)


def test_decide_learning_action_appends_bucket_fields():
    """真实路径接线：decide_learning_action 追加 5 审计字段（fail-open 已在真实路径验证）。"""
    from src.core.self_learning import SelfLearningSystem

    d = SelfLearningSystem().decide_learning_action()
    assert "state_bucket_id" in d and d["state_bucket_id"] not in ("", None)
    assert d.get("schema_version") == "1.1-bucket"
    assert isinstance(d.get("reason_codes"), list) and d["reason_codes"]
    assert isinstance(d.get("gate_verdicts"), dict)
    assert "input_feature_hash" in d
