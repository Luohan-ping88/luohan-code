"""selection_pipeline 调度器回归锁（2026-12-30）。

``select_positions`` 是训练链的位置级特征选择调度：查命中持久化缓存 → 只算未命中
位置 → 并行失败降级串行（逐位置吞异常）→ 回写缓存。该模块此前无任何直接测试，
仅被 ``FeatureEngineer`` 间接覆盖，并行/degrade 分支完全裸奔。

本锁固定三条实质行为（决定产品能否在 RFE ~140 s/次的成本下稳定跑完）：
1. rfe 命中缓存的位置不再重算，且新算结果回写缓存（缓存账目正确）；
2. 并行异常时整体降级串行，且逐位置吞异常——失败位置缺键但不拖垮其它位置；
3. 非 rfe 方法走串行且**不**吞异常（异常上抛，保持调用方原有语义）。

⛔ 全部走替身：不真的起 loky 进程、不碰磁盘缓存、不跑 RFE。
"""

from __future__ import annotations

import joblib
import pandas as pd
import pytest

from src.core.features import selection_pipeline as sp


def _df() -> pd.DataFrame:
    return pd.DataFrame({"period": [2026347], "wan": [7], "qian": [5]})


class _Recorder:
    """替代 logger：记录级别与消息，便于断言降级/复用/失败日志。"""

    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def info(self, msg, *args, **kwargs):
        self.records.append(("info", msg % args if args else msg))

    def warning(self, msg, *args, **kwargs):
        self.records.append(("warning", msg % args if args else msg))

    def error(self, msg, *args, **kwargs):
        self.records.append(("error", msg % args if args else msg))

    def has(self, level: str, needle: str) -> bool:
        return any(lvl == level and needle in text for lvl, text in self.records)


class _FakeCache:
    """磁盘缓存替身：命中表 + 回写记录，key 只按位置区分。"""

    def __init__(self, hits: dict[str, list[str]] | None = None) -> None:
        self.hits = hits or {}
        self.puts: dict[str, list[str]] = {}

    def key_for(self, df, pos, n_features, method, params):
        return f"{pos}:{n_features}"

    def get(self, key, valid_names=None):
        return self.hits.get(key)

    def put(self, key, selected, **kwargs):
        self.puts[key] = list(selected)


@pytest.mark.unit
def test_rfe_reuses_cache_hits_and_writes_misses(monkeypatch):
    """命中位置不重算、未命中位置计算后回写；复用日志如实计数。"""
    cache = _FakeCache(hits={"wan:5": ["a", "b"]})
    monkeypatch.setattr(sp, "get_selection_cache", lambda: cache)
    calls: list[str] = []

    def fake_select(df, pos, method, n, analyzer):
        calls.append(pos)
        return ["x"] if pos == "qian" else ["y"]

    monkeypatch.setattr(sp, "_select_features_for_position", fake_select)
    log = _Recorder()

    out = sp.select_positions(
        _df(), ("wan", "qian"), 5, "rfe", ["a", "b", "x"],
        enable_parallel=False, n_jobs=1, analyzer=None, log=log,
    )

    assert out == {"wan": ["a", "b"], "qian": ["x"]}
    assert calls == ["qian"], "命中的 wan 不应重算"
    assert cache.puts == {"qian:5": ["x"]}, "只回写未命中位置"
    assert log.has("info", "复用 1/2")


class _FakeParallel:
    def __init__(self, n_jobs=None, prefer=None):
        self.n_jobs = n_jobs
        self.prefer = prefer

    def __call__(self, tasks):
        return [func(*args, **kwargs) for func, args, kwargs in tasks]


class _RaisingParallel:
    def __init__(self, n_jobs=None, prefer=None):
        pass

    def __call__(self, tasks):
        list(tasks)  # 消费生成器，模拟已开始调度
        raise RuntimeError("loky boom")


def _fake_delayed(func):
    def _call(*args, **kwargs):
        return (func, args, kwargs)

    return _call


@pytest.mark.unit
def test_parallel_success_collects_all_positions(monkeypatch):
    """并行成功：各位置结果按 pending 顺序落位，不依赖真进程。"""
    monkeypatch.setattr(joblib, "Parallel", _FakeParallel)
    monkeypatch.setattr(joblib, "delayed", _fake_delayed)
    monkeypatch.setattr(
        sp, "_select_features_for_position",
        lambda df, pos, method, n, analyzer: [f"{pos}_f"],
    )

    out = sp.select_positions(
        _df(), ("wan", "qian", "bai"), 5, "model_based", ["x"],
        enable_parallel=True, n_jobs=3, analyzer=None, log=_Recorder(),
    )

    assert out == {"wan": ["wan_f"], "qian": ["qian_f"], "bai": ["bai_f"]}


@pytest.mark.unit
def test_parallel_failure_degrades_to_swallowing_serial(monkeypatch):
    """并行抛错 → 全量降级串行；单位置失败只跳过该位置，不拖垮整体。"""
    monkeypatch.setattr(joblib, "Parallel", _RaisingParallel)
    monkeypatch.setattr(joblib, "delayed", _fake_delayed)

    def flaky(df, pos, method, n, analyzer):
        if pos == "bai":
            raise ValueError("bad position")
        return [f"{pos}_f"]

    monkeypatch.setattr(sp, "_select_features_for_position", flaky)
    log = _Recorder()

    out = sp.select_positions(
        _df(), ("wan", "qian", "bai", "shi"), 5, "model_based", ["x"],
        enable_parallel=True, n_jobs=4, analyzer=None, log=log,
    )

    assert "bai" not in out, "失败位置应缺键"
    assert out == {"wan": ["wan_f"], "qian": ["qian_f"], "shi": ["shi_f"]}
    assert log.has("warning", "降级为串行")
    assert log.has("error", "bai")


@pytest.mark.unit
def test_serial_non_rfe_propagates_failure(monkeypatch):
    """非 rfe + 串行：异常必须上抛（调用方依赖此语义做硬失败）。"""

    def boom(df, pos, method, n, analyzer):
        raise ValueError("must surface")

    monkeypatch.setattr(sp, "_select_features_for_position", boom)

    with pytest.raises(ValueError, match="must surface"):
        sp.select_positions(
            _df(), ("wan",), 5, "model_based", ["x"],
            enable_parallel=False, n_jobs=1, analyzer=None, log=_Recorder(),
        )
