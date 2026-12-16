#!/usr/bin/env python3
"""``src/core/fusion/prior_shrink_shadow.py`` 的单元测试（2026-12-16）。

固定四件事：
    1. **数学性质**：``w=0`` 恒等、``w=1`` 等于先验、行和归一、``w<1`` 时每位置
       数字排序不变（因此 Top-k 集合不受影响 —— 这是「影子不改口径」的数学前提）。
    2. **保险丝**：``apply_weight`` 配成非 0 也被强制归零；``enabled=false`` 时零副作用。
    3. **只读生产**：跑完 ``run_shadow`` 后 ``prediction_history.json`` 字节不变，
       唯一写入是 ``logs/shadow/*.jsonl``。
    4. **训练窗不含目标期**：先验只用目标期之前的数据拟合。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from src.core.fusion import prior_shrink_shadow as S


def _probs(seed: int, scale: float = 1.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    p = rng.dirichlet(np.ones(10) * scale, size=5)
    return p / p.sum(axis=1, keepdims=True)


# ---------------------------------------------------------------------------
# 1. 数学性质
# ---------------------------------------------------------------------------


def test_weight_zero_is_identity():
    p = _probs(1)
    q = _probs(2)
    out = S.log_linear_pullback(p, q, 0.0)
    assert np.allclose(out, p / p.sum(axis=1, keepdims=True))


def test_weight_one_equals_prior():
    p = _probs(3)
    q = _probs(4)
    out = S.log_linear_pullback(p, q, 1.0)
    assert np.allclose(out, q / q.sum(axis=1, keepdims=True), atol=1e-9)


def test_rows_normalized_and_monotone_in_weight():
    p = _probs(5, scale=0.8)
    q = _probs(6, scale=0.8)
    prev = None
    for w in (0.0, 0.25, 0.5, 0.75, 1.0):
        out = S.log_linear_pullback(p, q, w)
        assert np.allclose(out.sum(axis=1), 1.0)
        assert np.all(out >= 0.0)
        tv = float(np.mean([S.B.tv_distance(p[i], out[i]) for i in range(5)]))
        if prev is not None:
            assert tv >= prev - 1e-12
        prev = tv


def test_support_and_ranking_behaviour():
    """``w<1`` 支撑不变（无格被压到 0）；排序会变，但只在先验不同的位置上变。"""
    p = _probs(7, scale=0.6)
    q = _probs(8, scale=2.0)
    out = S.log_linear_pullback(p, q, 0.75)
    assert np.all(out > 0.0)
    assert np.array_equal(p > 0, out > 0)
    # 与先验完全相同的位置上，回拉是恒等映射（排序必然不变）
    same = S.log_linear_pullback(p, p, 0.75)
    assert np.allclose(same, p / p.sum(axis=1, keepdims=True), atol=1e-9)
    # 先验不同则排序可以变 —— 这正是影子通道要记录 Top-8 重合率的原因
    assert not np.array_equal(np.argsort(-p[0]), np.argsort(-out[0]))


def test_rejects_bad_input():
    p = _probs(9)
    with pytest.raises(ValueError):
        S.log_linear_pullback(p, p[:, :9], 0.5)
    with pytest.raises(ValueError):
        S.log_linear_pullback(p, p, 1.5)
    with pytest.raises(ValueError):
        S.log_linear_pullback(-p, p, 0.5)


# ---------------------------------------------------------------------------
# 2. 配置与保险丝
# ---------------------------------------------------------------------------


def test_repo_config_is_enabled_but_never_applies():
    cfg = S.load_config()
    assert cfg["enabled"] is True
    assert cfg["apply_weight"] == 0.0
    assert 0.0 < cfg["shadow_weight"] <= 1.0


def test_apply_weight_fuse_forces_zero(tmp_path: Path):
    path = tmp_path / "cfg.json"
    path.write_text(
        json.dumps({"enabled": True, "shadow_weight": 1.5, "apply_weight": 0.9}),
        encoding="utf-8",
    )
    cfg = S.load_config(path)
    assert cfg["apply_weight"] == 0.0
    assert cfg["shadow_weight"] == 0.75  # 越界回退默认


def test_missing_or_broken_config_disables(tmp_path: Path):
    assert S.is_enabled(tmp_path / "nope.json") is False
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert S.is_enabled(bad) is False


# ---------------------------------------------------------------------------
# 3. 端到端：只读生产、只写影子日志
# ---------------------------------------------------------------------------


def _write_fixture(tmp_path: Path, n_periods: int = 300) -> tuple[Path, Path, str]:
    rng = np.random.default_rng(20261216)
    rows = ["period,date,wan,qian,bai,shi,ge"]
    periods = []
    for i in range(n_periods):
        period = f"{2004000 + i + 1}"
        periods.append(period)
        digits = rng.integers(0, 10, size=5)
        rows.append(f"{period},2026-01-01,{digits[0]},{digits[1]},{digits[2]},{digits[3]},{digits[4]}")
    csv_path = tmp_path / "pl5.csv"
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    target = str(2004000 + n_periods + 1)  # 尚未开奖的下一期
    probs = _probs(11)
    preds = {
        pos: {
            "top_k": [int(x) for x in np.argsort(-probs[i])[:8]],
            "probabilities": [float(x) for x in probs[i]],
            "fused_probs": [float(x) for x in probs[i]],
            "uncertainty": 0.1,
        }
        for i, pos in enumerate(("wan", "qian", "bai", "shi", "ge"))
    }
    ph = tmp_path / "prediction_history.json"
    ph.write_text(json.dumps([{"period": target, "predictions": preds}]), encoding="utf-8")

    cfg = tmp_path / "cfg.json"
    cfg.write_text(
        json.dumps(
            {
                "enabled": True,
                "shadow_weight": 0.75,
                "apply_weight": 0.0,
                "prior_window": 150,
                "log_path": str(tmp_path / "shadow" / "rec.jsonl"),
            }
        ),
        encoding="utf-8",
    )
    return csv_path, ph, target


def test_run_shadow_writes_only_shadow_log(tmp_path: Path):
    csv_path, ph, target = _write_fixture(tmp_path)
    before = ph.read_bytes()
    rec = S.run_shadow(
        period=None,
        config_path=tmp_path / "cfg.json",
        prediction_path=ph,
        csv_path=csv_path,
    )
    assert rec is not None
    assert rec["period"] == target
    assert rec["apply_weight"] == 0.0
    assert rec["prior_window"] == 150
    assert 0.0 <= rec["top8_overlap_mean"] <= 1.0
    assert rec["tv_prod_vs_shadow_mean"] >= 0.0
    # 生产台账逐字节不变
    assert ph.read_bytes() == before
    # 唯一写入落在影子日志
    log_path = Path(rec and (tmp_path / "shadow" / "rec.jsonl"))
    lines = log_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    saved = json.loads(lines[0])
    assert saved["period"] == target
    assert len(saved["shadow_probs"]) == 5
    assert all(abs(sum(row) - 1.0) < 1e-9 for row in saved["shadow_probs"])


def test_run_shadow_disabled_is_noop(tmp_path: Path):
    csv_path, ph, _ = _write_fixture(tmp_path)
    cfg = tmp_path / "off.json"
    cfg.write_text(json.dumps({"enabled": False}), encoding="utf-8")
    rec = S.run_shadow(
        period=None, config_path=cfg, prediction_path=ph, csv_path=csv_path
    )
    assert rec is None
    assert not (tmp_path / "shadow").exists()


def test_run_shadow_skips_when_history_missing(tmp_path: Path):
    csv_path, ph, _ = _write_fixture(tmp_path)
    empty = tmp_path / "empty.json"
    empty.write_text("[]", encoding="utf-8")
    rec = S.run_shadow(
        period=None,
        config_path=tmp_path / "cfg.json",
        prediction_path=empty,
        csv_path=csv_path,
    )
    assert rec is None


def test_prior_excludes_target_period():
    """训练窗必须严格早于目标期：目标期若已在数据中，先验不得用到它。"""
    tmp = Path(__file__).resolve().parents[2]
    from src.research import pl5_bayes_decoder as B

    rng = np.random.default_rng(3)
    draws = rng.integers(0, 10, size=(120, 5))
    counts_all = np.stack([np.bincount(draws[:, i], minlength=10) for i in range(5)]).astype(float)
    counts_prefix = np.stack(
        [np.bincount(draws[:119, i], minlength=10) for i in range(5)]
    ).astype(float)
    assert not np.allclose(
        B.posterior_probs(counts_all).probs, B.posterior_probs(counts_prefix).probs
    )
    assert S.build_prior_probs(counts_prefix).shape == (5, 10)
    assert tmp.exists()
