# -*- coding: utf-8 -*-
"""归档写后读回校验 + 每轮对账断号闸门（2026-12-06 客户令）。

背景：云端 AI 自产 2026323/2026324 预测未进入 ``data/archive``，系统从未发现也
从未对账（归档 2026319 直接跳到 2026325）。两项防护：

  1. ``_save_archive`` 写盘后**读回逐字节比对**；不一致/读失败 → ERROR + RuntimeError。
     ``save_prediction`` 校验返回值，未通过即抛错（调用方防御式捕获并告警）。
  2. ``check_archive_gap`` / ``reconcile_all`` 校验
     **最新预测期号 − 归档最大期号 ≤ 1**，且最新预测期必须在档；缺口时
     ``gap_ok=False``，由 task_reconcile_archive fail 任务（不得静默跳过）。

隔离：所有落盘路径指向 tmp_path；断号测试禁用增强更新，绝不碰生产 models/。
"""

from __future__ import annotations

import json

import pytest

import scripts.prediction_archive as pa

POSITIONS = ("wan", "qian", "bai", "shi", "ge")


def _preds():
    # 2026-12-28：top_k 必须等于 fused_probs 的 Top-8（集合相等，O-59 判据）；
    # 旧夹具用全并列 fused + [1..8] 属自相矛盾，会触发写时修复。
    fused = [0.05, 0.15, 0.14, 0.13, 0.12, 0.11, 0.10, 0.09, 0.08, 0.03]
    top_k = [1, 2, 3, 4, 5, 6, 7, 8]
    return {
        pos: {
            "top_k": top_k,
            "probabilities": [round(round(fused[i], 5), 4) for i in top_k],
            "uncertainty": 0.9,
            "fused_probs": fused,
            "model_top_k": {"stacking": [1, 2, 3, 4, 5, 6, 7, 8]},
        }
        for pos in POSITIONS
    }


@pytest.fixture()
def archive_env(tmp_path, monkeypatch):
    d = tmp_path / "archive"
    monkeypatch.setattr(pa, "ARCHIVE_DIR", d)
    monkeypatch.setattr(pa, "ARCHIVE_JSON", d / "prediction_archive.json")
    monkeypatch.setattr(pa, "REPORTS_DIR", d / "reports")
    # reconcile_all 内部会调用 build_stability_audit 并默认写盘，必须一并隔离
    monkeypatch.setattr(pa, "STABILITY_JSON", d / "stability_report.json")
    return d


# ─────────────────────────────────────────────
# 1. 写后读回校验
# ─────────────────────────────────────────────
def test_save_archive_roundtrip_returns_true(archive_env):
    payload = {"2026326": {"period": 2026326, "predictions": {}}}
    assert pa._save_archive(payload) is True
    on_disk = json.loads(pa.ARCHIVE_JSON.read_text(encoding="utf-8"))
    assert on_disk == payload


def test_save_archive_readback_mismatch_raises(archive_env, monkeypatch):
    monkeypatch.setattr(pa, "_read_archive_text", lambda _p: '{"tampered": true}')
    with pytest.raises(RuntimeError, match="写后读回校验失败"):
        pa._save_archive({"2026326": {"period": 2026326}})


def test_save_archive_readback_io_error_raises(archive_env, monkeypatch):
    def _boom(_p):
        raise OSError("disk gone")

    monkeypatch.setattr(pa, "_read_archive_text", _boom)
    with pytest.raises(RuntimeError, match="写后读回失败"):
        pa._save_archive({"2026326": {"period": 2026326}})


def test_save_prediction_raises_when_save_not_verified(archive_env, monkeypatch):
    monkeypatch.setattr(pa, "_save_archive", lambda _a: False)
    with pytest.raises(RuntimeError, match="2026326"):
        pa.save_prediction(2026326, _preds())


def test_save_prediction_persists_with_real_io(archive_env):
    rec = pa.save_prediction(2026326, _preds())
    assert rec["predictions"]["wan"]["top_k"] == [1, 2, 3, 4, 5, 6, 7, 8]
    on_disk = json.loads(pa.ARCHIVE_JSON.read_text(encoding="utf-8"))
    assert "2026326" in on_disk
    assert on_disk["2026326"]["predictions"]["ge"]["top_k"][0] == 1


# ─────────────────────────────────────────────
# 2. 断号闸门（最新预测期 − 归档最大期 ≤ 1）
# ─────────────────────────────────────────────
def _arch(*periods):
    return {str(p): {"period": p, "reconciled": True} for p in periods}


def test_gap_ok_when_latest_within_one(archive_env):
    r = pa.check_archive_gap(_arch(2026324, 2026325), 2026326)
    assert r["ok"] is True
    assert r["gap"] == 1
    assert r["archive_max_period"] == 2026325


def test_gap_flags_latest_missing_when_archive_ahead(archive_env):
    # 归档最大期已超过最新预测期，但最新预测期本身缺失 → 仍是断号
    r = pa.check_archive_gap(_arch(2026326), 2026325)
    assert r["ok"] is False
    assert r["missing"] == [2026325]


def test_gap_flags_stale_archive(archive_env):
    r = pa.check_archive_gap(_arch(2026324), 2026326)
    assert r["ok"] is False
    assert r["gap"] == 2
    assert r["missing"] == [2026325, 2026326]


def test_gap_flags_latest_missing_even_if_archive_ahead(archive_env):
    r = pa.check_archive_gap(_arch(2026324, 2026326), 2026325)
    assert r["ok"] is False
    assert r["missing"] == [2026325]


def test_gap_without_latest_is_skipped_not_failed(archive_env):
    r = pa.check_archive_gap(_arch(2026325), None)
    assert r["ok"] is True
    assert "跳过断号校验" in r["reason"]


def test_gap_empty_archive_fails(archive_env):
    assert pa.check_archive_gap({}, 2026326)["ok"] is False


def _write_csv(path, period=2026330):
    lines = ["period,wan,qian,bai,shi,ge", f"{period},1,2,3,4,5"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_reconcile_all_returns_gap_fields(archive_env, tmp_path, monkeypatch):
    # 禁用增强更新，避免触碰生产 models/
    monkeypatch.setattr(pa, "_run_enhancement_updates", lambda *_a, **_k: None)
    # archive 停在 2026324，最新预测期 2026326 → 缺 2 期
    pa._save_archive({"2026324": {"period": 2026324, "reconciled": True, "predictions": {}}})
    csv = tmp_path / "pl5_processed.csv"
    _write_csv(csv, 2026330)  # 与归档无交集 → 不触发 render

    summary = pa.reconcile_all(str(csv), latest_prediction_period=2026326)
    assert summary["gap_ok"] is False
    assert summary["gaps"] == [2026325, 2026326]
    assert summary["gap"]["archive_max_period"] == 2026324


def test_reconcile_all_gap_ok_when_archive_current(archive_env, tmp_path, monkeypatch):
    monkeypatch.setattr(pa, "_run_enhancement_updates", lambda *_a, **_k: None)
    pa._save_archive(
        {
            "2026325": {"period": 2026325, "reconciled": True, "predictions": {}},
            "2026326": {"period": 2026326, "reconciled": True, "predictions": {}},
        }
    )
    csv = tmp_path / "pl5_processed.csv"
    _write_csv(csv, 2026330)

    summary = pa.reconcile_all(str(csv), latest_prediction_period=2026326)
    assert summary["gap_ok"] is True
    assert summary["gaps"] == []
