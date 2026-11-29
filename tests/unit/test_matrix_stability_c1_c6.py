"""C1/C2/C3/C4/C6 针对性回归测试（矩阵精度与稳定性升级，2026-09-20）。

- C1: top_k 稳定排序——互异值下与旧实现完全一致；平秩下确定且低位优先。
- C2/C6: apply_decorrelate 进程内 memo——同输入同掩码、零行为变更；health 落盘；
  PL5_DECORRELATE_CACHE_OFF=1 可停用。（磁盘与 health 均用 tmp 隔离，不触生产文件）
- C3: FeatureScaler NaN 填充策略——默认 zero 与历史 fillna(0) 完全等价；
  train_median 用训练集中位数；非法策略报错。
- C4: expit 与手写 sigmoid 数值等价（<1e-12）。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.special import expit

_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_ROOT))

from src.core.features import decorrelate as dc  # noqa: E402
from src.core.features.engineer import FeatureScaler  # noqa: E402


# ─────────────────────────── C1 ───────────────────────────
def test_c1_stable_argsort_distinct_equivalence():
    rng = np.random.default_rng(7)
    for _ in range(50):
        p = rng.random(10)
        old = np.argsort(p)[::-1][:8]
        new = np.argsort(-p, kind="stable")[:8]
        assert np.array_equal(old, new)


def test_c1_stable_argsort_tie_deterministic():
    p = np.array([0.3, 0.1, 0.3, 0.2, 0.3, 0.1, 0.2, 0.3, 0.1, 0.2])
    r1 = np.argsort(-p, kind="stable")[:8]
    r2 = np.argsort(-p, kind="stable")[:8]
    assert np.array_equal(r1, r2)
    # 平秩按原始下界序（0,2,4,7 都是 0.3，按索引升序在前）
    assert r1[:4].tolist() == [0, 2, 4, 7]


# ─────────────────────────── C4 ───────────────────────────
def test_c4_expit_equivalence():
    rng = np.random.default_rng(0)
    x = rng.normal(size=50000) * 50
    assert np.max(np.abs(expit(x) - 1.0 / (1.0 + np.exp(-x)))) < 1e-12


# ─────────────────────────── C2/C6 ───────────────────────────
@pytest.fixture()
def isolated_decorrelate(tmp_path, monkeypatch):
    """把掩码存储与 health 目录隔离到 tmp，不触生产文件。"""
    monkeypatch.setattr(dc, "MASK_PATH", tmp_path / "feature_decorrelate_mask.json")
    monkeypatch.setattr(dc, "ROOT", tmp_path)
    # 【2026-10-14】C6 健康台账改走模块常量 COND_HEALTH_PATH（提为常量才能被 O-8 反射隔离）；
    # 只拍 ROOT 已不足以隔离它，必须同步重定向该常量。
    monkeypatch.setattr(dc, "COND_HEALTH_PATH", tmp_path / "health" / "decorrelate_cond.json")
    dc._MASK_MEMO.clear()
    dc._LOGGED_SCHEMA_KEYS.clear()
    dc._COND_WARNED.clear()
    yield tmp_path
    dc._MASK_MEMO.clear()
    dc._LOGGED_SCHEMA_KEYS.clear()
    dc._COND_WARNED.clear()


def _mk_df(n=60, seed=3):
    rng = np.random.default_rng(seed)
    cols = {f"f{i}": rng.normal(size=n) for i in range(12)}
    # 注入两列完全共线，保证剪枝必然发生
    cols["f12"] = cols["f0"] * 1.0 + 1e-12
    cols["f13"] = cols["f1"] * 1.0 + 1e-12
    df = pd.DataFrame(cols)
    df.insert(0, "period", np.arange(1, n + 1))
    return df


def test_c2_memo_same_mask_zero_behavior(isolated_decorrelate):
    df = _mk_df()
    r1_df, r1 = dc.apply_decorrelate(df.copy())
    r2_df, r2 = dc.apply_decorrelate(df.copy())
    # 掩码来源：首次计算，第二次 memo 命中
    assert r1["mask_source"] == "computed"
    assert r2["mask_source"] == "memo"
    # 剪枝结果与报告数值零变化（同输入同掩码）
    pd.testing.assert_frame_equal(r1_df, r2_df)
    assert r1["feature_cols_after"] == r2["feature_cols_after"]
    assert r1["removed"] == r2["removed"]
    # 首应用标记：第一次 True，第二次 False（供调用点降级日志）
    assert r1["first_apply_for_schema"] is True
    assert r2["first_apply_for_schema"] is False


def test_c2_kill_switch_skips_memo(isolated_decorrelate, monkeypatch):
    df = _mk_df()
    monkeypatch.setenv("PL5_DECORRELATE_CACHE_OFF", "1")
    _, r1 = dc.apply_decorrelate(df.copy())
    _, r2 = dc.apply_decorrelate(df.copy())
    # 开关关闭 memo：两次都走磁盘（disk），但结果仍零变化
    assert r1["mask_source"] in ("computed", "disk")
    assert r2["mask_source"] == "disk"
    assert r1["feature_cols_after"] == r2["feature_cols_after"]


def test_c6_health_record_written(isolated_decorrelate):
    df = _mk_df()
    dc.apply_decorrelate(df.copy())
    hp = isolated_decorrelate / "health" / "decorrelate_cond.json"
    assert hp.exists()
    import json

    data = json.loads(hp.read_text(encoding="utf-8"))
    assert isinstance(data.get("history"), list) and len(data["history"]) == 1
    entry = data["history"][0]
    assert entry["condition_after"] is not None and entry["condition_after"] > 0
    # JSON 合法（无非有限字面量）
    json.dumps(data)


def test_c2_memo_respects_protect_change(isolated_decorrelate):
    """保护集变化必须重算（沿用磁盘旧掩码会剪掉钉住列的契约不被缓存破坏）。"""
    df = _mk_df()
    dc.apply_decorrelate(df.copy(), protect={"f0"})
    df2 = _mk_df()
    r2_df, r2 = dc.apply_decorrelate(df2.copy(), protect={"f0", "f13"})
    # 不同 protect_sig → 不复用 memo → f13 必须被保住
    assert "f13" in r2_df.columns
    assert r2["protected"] >= 2


# ─────────────────────────── C3 ───────────────────────────
def _scaler_df():
    rng = np.random.default_rng(11)
    df = pd.DataFrame(
        {
            "a": rng.normal(size=100),
            "b": rng.normal(size=100),
        }
    )
    df.loc[df.index[:5], "a"] = np.nan  # 5% NaN
    return df


def test_c3_zero_strategy_is_legacy_behavior():
    df = _scaler_df()
    s = FeatureScaler(method="standard", nan_fill_strategy="zero")
    out = s.fit_transform(df.copy(), feature_cols=["a", "b"])
    ref = df[["a", "b"]].fillna(0)
    ref = (ref - ref.mean()) / ref.std(ddof=0)
    assert np.allclose(out[["a", "b"]].values, ref.values, atol=1e-8)


def test_c3_train_median_uses_training_median(monkeypatch):
    df = _scaler_df()
    monkeypatch.setenv("PL5_NAN_FILL_STRATEGY", "train_median")
    s = FeatureScaler(method="standard")
    assert s.nan_fill_strategy == "train_median"
    s.fit(df.copy(), feature_cols=["a", "b"])
    assert "a" in s._nan_fill_values
    assert s._nan_fill_values["a"] == pytest.approx(float(df["a"].median()), rel=1e-9)


def test_c3_invalid_strategy_raises():
    with pytest.raises(ValueError):
        FeatureScaler(method="standard", nan_fill_strategy="mean")


def test_c3_default_is_zero(monkeypatch):
    monkeypatch.delenv("PL5_NAN_FILL_STRATEGY", raising=False)
    s = FeatureScaler(method="standard")
    assert s.nan_fill_strategy == "zero"


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:
            failed += 1
            print("FAIL", t.__name__, "->", repr(e))
    print(f"\n{failed} failed / {len(tests)} total")
    sys.exit(1 if failed else 0)
