"""digit_bias_recalibration 降级/缓存契约测试（2026-12-11）。

228b0aa 的温度化重校准模块主路径已有 8 例，但 79% 覆盖：配置读取、文件签名、
融合重建的早退、历史/评分脏行跳过、外层异常 fail-open、mtime 缓存命中均未覆盖。
本文件锁定这些“坏数据也不得污染预测”的具体契约值。
"""

import json
import logging

import numpy as np
import pytest

import src.core.models.digit_bias_recalibration as dbr


def _entry(pos="wan", weight=1.0, vec=None):
    vec = [0.1] * 10 if vec is None else vec
    entry = {"position": pos, "weights_used": {"stacking": weight}}
    for m in dbr._MODELS:
        entry["p_" + m] = vec
    return entry


# ──────────────────────────────────
# 配置 / 文件签名
# ──────────────────────────────────
def test_load_cfg_reads_nested_section(tmp_path, monkeypatch):
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(
        json.dumps(
            {
                "prediction_enhancements": {
                    "digit_bias_recalibration": {
                        "enabled": True,
                        "window": 50,
                        "strength": 0.3,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(dbr, "DEFAULT_CONFIG", cfg_path)
    assert dbr._load_cfg() == {"enabled": True, "window": 50, "strength": 0.3}


def test_load_cfg_non_dict_section_returns_empty(tmp_path, monkeypatch):
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps({"prediction_enhancements": []}), encoding="utf-8")
    monkeypatch.setattr(dbr, "DEFAULT_CONFIG", cfg_path)
    assert dbr._load_cfg() == {}


def test_load_cfg_corrupt_file_returns_empty(tmp_path, monkeypatch):
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(dbr, "DEFAULT_CONFIG", cfg_path)
    assert dbr._load_cfg() == {}


def test_file_signature_missing_path_returns_zero(tmp_path):
    assert dbr._file_signature(tmp_path / "absent.txt") == 0


# ──────────────────────────────────
# 融合分布重建早退
# ──────────────────────────────────
def test_reconstruct_fused_requires_all_model_vectors():
    entry = _entry()
    del entry["p_hmm"]
    assert dbr._reconstruct_fused(entry) is None


def test_reconstruct_fused_zero_weights_returns_none():
    entries = _entry(weight=0.0)
    assert dbr._reconstruct_fused(entries) is None


def test_reconstruct_fused_normalizes_weighted_sum():
    vec = [0.0] * 10
    vec[3] = 0.5
    fused = dbr._reconstruct_fused(_entry(vec=vec))
    assert fused is not None
    assert fused[3] == pytest.approx(1.0)
    assert fused.sum() == pytest.approx(1.0)


# ──────────────────────────────────
# 边际估计：脏行跳过与精确边际
# ──────────────────────────────────
def test_estimate_marginals_skips_dirty_rows_and_keeps_exact_margins(tmp_path):
    history = tmp_path / "history.txt"
    history.write_text(
        "\n".join(
            [
                "2026001 x 1 2 3 4 5",
                "short line",
                "xxxxxxx 1 1 2 3 4 5",
                "2026003 x a 2 3 4 5",
                "2026004 x 6 7 8 9 0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    scores = tmp_path / "scores.jsonl"
    scores.write_text(
        "\n".join(
            [
                "",
                "{bad json",
                json.dumps({"position": "zzz"}),
                json.dumps({"position": "wan"}),
                json.dumps(_entry(pos="wan", weight=0.0)),
                json.dumps(_entry(pos="wan")),
                json.dumps(_entry(pos="wan")),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    out = dbr._estimate_marginals(history, scores, window=10, min_samples=2)

    assert set(out) == {"wan"}
    pred_marg, emp_marg, n = out["wan"]
    assert n == 2
    assert pred_marg.tolist() == pytest.approx([0.1] * 10)
    assert emp_marg.tolist() == pytest.approx([0, 0.5, 0, 0, 0, 0, 0.5, 0, 0, 0])


def test_estimate_marginals_outer_exception_fails_open(caplog):
    caplog.set_level(logging.DEBUG, logger="PL5.src.core.models.digit_bias_recalibration")
    assert dbr._estimate_marginals(None, None, 10, 2) == {}
    assert any("边际估计异常" in r.getMessage() for r in caplog.records)


# ──────────────────────────────────
# mtime 缓存：同签名只估计一次
# ──────────────────────────────────
def test_get_marginals_cache_hit_returns_same_object(tmp_path):
    history = tmp_path / "history.txt"
    history.write_text("2026001 x 1 2 3 4 5\n2026002 x 6 7 8 9 0\n", encoding="utf-8")
    scores = tmp_path / "scores.jsonl"
    scores.write_text(
        "\n".join(json.dumps(_entry(pos="wan")) for _ in range(2)) + "\n",
        encoding="utf-8",
    )
    cfg = {
        "history_path": str(history),
        "raw_scores_path": str(scores),
        "window": 10,
        "min_samples": 2,
    }

    first = dbr._get_marginals(cfg)
    second = dbr._get_marginals(cfg)

    assert first is second
    assert len(dbr._MARG_CACHE) == 1
    assert first["wan"][2] == 2


# ──────────────────────────────────
# apply：cfg=None / 零和 / 外层异常
# ──────────────────────────────────
def test_apply_without_cfg_loads_config(monkeypatch):
    monkeypatch.setattr(dbr, "_load_cfg", lambda: {"enabled": False})
    p = np.full(10, 0.1)
    out = dbr.apply_digit_bias_recalibration(p, "wan")
    assert isinstance(out, np.ndarray)
    assert np.allclose(out, p)


def test_apply_zero_sum_correction_returns_original(monkeypatch):
    monkeypatch.setattr(
        dbr,
        "_get_marginals",
        lambda _cfg: {"wan": (np.ones(10), np.zeros(10), 60)},
    )
    p = np.array([0.2] * 8 + [0.1, 0.1])

    out = dbr.apply_digit_bias_recalibration(p, "wan", cfg={"enabled": True})

    assert np.array_equal(out, p)


def test_apply_exception_fails_open(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger="PL5.src.core.models.digit_bias_recalibration")

    def _boom(_cfg):
        raise RuntimeError("margin cache broken")

    monkeypatch.setattr(dbr, "_get_marginals", _boom)
    p = np.array([0.2] * 8 + [0.1, 0.1])

    out = dbr.apply_digit_bias_recalibration(p, "wan", cfg={"enabled": True})

    assert np.array_equal(out, p)
    assert any("apply 异常" in r.getMessage() for r in caplog.records)
