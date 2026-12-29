"""特征选择持久化缓存单元测试（P1·2026-12-29 eve）。

覆盖点：
1. 键的确定性与区分度（数据 / 位置 / 目标列数 / 方法 / 参数 / 列集）；
2. 命中返回与写入逐字相同的列表；
3. 列集漂移时按未命中处理（不返回已消失的列名）；
4. 损坏文件 / 格式版本不符 → 未命中，不抛异常；
5. 原子落盘（不留 ``.tmp_`` 残片）；
6. 开关 ``PL5_SELECTION_CACHE=0`` 完全旁路；
7. 统计口径（hit/miss/hit_rate）。
"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from src.core.features import selection_cache as sc


@pytest.fixture()
def frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "period": [2026345, 2026346, 2026347, 2026348],
            "full_number": ["12345", "23456", "34567", "45678"],
            "f_a": [0.1, 0.2, 0.3, 0.4],
            "f_b": [1.0, 2.0, 3.0, 4.0],
        }
    )


@pytest.fixture()
def cache(tmp_path, monkeypatch) -> sc.SelectionCache:
    monkeypatch.setenv("PL5_SELECTION_CACHE", "1")
    monkeypatch.setenv("PL5_SELECTION_CACHE_DIR", str(tmp_path / "sel"))
    return sc.SelectionCache(tmp_path / "sel")


PARAMS = {"n_estimators": 30, "max_depth": 8, "random_state": 42, "step": 20}


def test_key_is_deterministic(frame):
    c = sc.SelectionCache()
    k1 = c.key_for(frame, "wan", 171, "rfe", PARAMS)
    k2 = c.key_for(frame.copy(), "wan", 171, "rfe", dict(PARAMS))
    assert k1 == k2
    assert len(k1) == 32


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda f: f.assign(f_a=[9.0, 9.0, 9.0, 9.0]), id="data"),
        pytest.param(lambda f: f.assign(period=[1, 2, 3, 4]), id="period"),
        pytest.param(lambda f: f.assign(f_c=[0, 0, 0, 0]), id="columns"),
        pytest.param(lambda f: f.iloc[:3], id="rows"),
    ],
)
def test_key_changes_with_input(frame, mutate):
    c = sc.SelectionCache()
    base = c.key_for(frame, "wan", 171, "rfe", PARAMS)
    assert c.key_for(mutate(frame), "wan", 171, "rfe", PARAMS) != base


def test_key_changes_with_params(frame):
    c = sc.SelectionCache()
    base = c.key_for(frame, "wan", 171, "rfe", PARAMS)
    assert c.key_for(frame, "qian", 171, "rfe", PARAMS) != base          # 位置
    assert c.key_for(frame, "wan", 50, "rfe", PARAMS) != base            # 目标列数
    assert c.key_for(frame, "wan", 171, "lightgbm", PARAMS) != base      # 方法
    assert c.key_for(frame, "wan", 171, "rfe", {**PARAMS, "step": 10}) != base  # 估计器参数


def test_put_get_roundtrip(frame, cache):
    key = cache.key_for(frame, "wan", 171, "rfe", PARAMS)
    assert cache.get(key) is None
    cache.put(key, ["f_a", "f_b"], target="wan", n_features=171, method="rfe", cost_sec=12.5)
    assert cache.get(key) == ["f_a", "f_b"]
    assert cache.get(key) is not None
    # 返回副本，调用方改动不污染缓存
    got = cache.get(key)
    got.append("f_x")
    assert cache.get(key) == ["f_a", "f_b"]
    assert cache.stats["hit"] == 4
    assert cache.stats["put"] == 1


def test_hit_validates_column_names(frame, cache):
    key = cache.key_for(frame, "wan", 171, "rfe", PARAMS)
    cache.put(key, ["f_a", "gone_col"], target="wan", n_features=171, method="rfe",
               cost_sec=1.0)
    assert cache.get(key, valid_names={"f_a", "f_b"}) is None
    assert cache.stats["invalidated"] == 1
    assert cache.stats["miss"] == 1


def test_corrupt_file_is_miss(frame, cache):
    key = cache.key_for(frame, "wan", 171, "rfe", PARAMS)
    cache.root.mkdir(parents=True, exist_ok=True)
    (cache.root / f"{key}.json").write_text("{not json", encoding="utf-8")
    assert cache.get(key) is None


def test_format_version_mismatch_is_miss(frame, cache):
    key = cache.key_for(frame, "wan", 171, "rfe", PARAMS)
    cache.root.mkdir(parents=True, exist_ok=True)
    (cache.root / f"{key}.json").write_text(
        json.dumps({"format": sc.FORMAT_VERSION + 1, "selected": ["f_a"]}), encoding="utf-8"
    )
    assert cache.get(key) is None


def test_atomic_write_leaves_no_tmp(frame, cache):
    key = cache.key_for(frame, "wan", 171, "rfe", PARAMS)
    cache.put(key, ["f_a"], target="wan", n_features=171, method="rfe", cost_sec=0.5)
    leftovers = [p.name for p in cache.root.iterdir() if p.name.startswith(".tmp_")]
    assert leftovers == []
    assert (cache.root / f"{key}.json").exists()


def test_disable_env_bypasses_cache(frame, cache, monkeypatch):
    key = cache.key_for(frame, "wan", 171, "rfe", PARAMS)
    cache.put(key, ["f_a"], target="wan", n_features=171, method="rfe", cost_sec=1.0)
    monkeypatch.setenv("PL5_SELECTION_CACHE", "0")
    assert cache.get(key) is None
    assert cache.stats["hit"] == 0


def test_clear_removes_entries(frame, cache):
    key = cache.key_for(frame, "wan", 171, "rfe", PARAMS)
    cache.put(key, ["f_a"], target="wan", n_features=171, method="rfe", cost_sec=1.0)
    assert cache.clear() == 1
    assert cache.get(key) is None


def test_stats_shape(frame, cache):
    key = cache.key_for(frame, "wan", 171, "rfe", PARAMS)
    cache.put(key, ["f_a"], target="wan", n_features=171, method="rfe", cost_sec=2.0)
    cache.get(key)
    cache.get("0" * 32)
    s = cache.stats
    assert s["hit"] == 1 and s["miss"] == 1
    assert s["hit_rate"] == pytest.approx(0.5)
    assert s["save_sec"] == pytest.approx(2.0)
