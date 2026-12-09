"""reconcile_all 断号告警降噪契约测试（2026-12-08）。

4b9c6a6 引入 ``_KNOWN_ARCHIVE_HOLES`` 基线：已知历史空洞只记 INFO，只有
“新增内部空洞”才 WARNING，避免固定空洞每天刷屏淹没新缺口。此前测试只覆盖
``check_archive_gap``，未覆盖 ``reconcile_all`` 的分流日志与
``new_internal_gaps`` 摘要字段。本文件锁定：

- 已知基线空洞 → 无 WARNING，INFO 提示“均为已知基线”，``new_internal_gaps == []``；
- 新增空洞 → WARNING 且 ``new_internal_gaps`` 精确列出，不阻断主链（gap_ok=True）；
- 已知 + 新增混合 → 仅新增进入 ``new_internal_gaps``；
- 新增内部空洞不得掩盖尾部断号（gap_ok=False 且 ERROR 仍在）。
"""

import logging

import pytest

import scripts.prediction_archive as pa


@pytest.fixture()
def archive_env(tmp_path, monkeypatch):
    d = tmp_path / "archive"
    monkeypatch.setattr(pa, "ARCHIVE_DIR", d)
    monkeypatch.setattr(pa, "ARCHIVE_JSON", d / "prediction_archive.json")
    monkeypatch.setattr(pa, "REPORTS_DIR", d / "reports")
    monkeypatch.setattr(pa, "STABILITY_JSON", d / "stability_report.json")
    # 避免触碰生产 models/ 与增强更新
    monkeypatch.setattr(pa, "_run_enhancement_updates", lambda *_a, **_k: None)
    return d


@pytest.fixture()
def caplog_info(caplog):
    caplog.set_level(logging.INFO, logger="PL5.scripts.prediction_archive")
    return caplog


def _arch(*periods):
    return {
        str(p): {"period": p, "reconciled": True, "predictions": {}} for p in periods
    }


def _csv(tmp_path, period=2026400):
    path = tmp_path / "pl5_processed.csv"
    path.write_text(
        f"period,wan,qian,bai,shi,ge\n{period},1,2,3,4,5\n", encoding="utf-8"
    )
    return str(path)


def _records(caplog, level):
    return [
        r for r in caplog.records if r.levelno == level and r.name.startswith("PL5.")
    ]


def test_known_holes_only_are_info_not_warning(archive_env, tmp_path, caplog_info):
    pa._save_archive(_arch(2026318, 2026319, 2026325, 2026326))

    summary = pa.reconcile_all(_csv(tmp_path), latest_prediction_period=2026326)

    assert summary["gap_ok"] is True
    assert summary["internal_gaps"] == [2026320, 2026321, 2026322, 2026323, 2026324]
    assert summary["new_internal_gaps"] == []
    warnings = _records(caplog_info, logging.WARNING)
    assert not any("新增归档内部断号" in r.getMessage() for r in warnings)
    infos = [r.getMessage() for r in _records(caplog_info, logging.INFO)]
    assert any("均为已知基线" in m for m in infos)


def test_new_hole_warns_and_is_exposed_but_not_fatal(archive_env, tmp_path, caplog_info):
    # 2026325 不在 `_KNOWN_ARCHIVE_HOLES` 内 → 新增空洞
    pa._save_archive(_arch(2026324, 2026326))

    summary = pa.reconcile_all(_csv(tmp_path), latest_prediction_period=2026326)

    assert summary["gap_ok"] is True
    assert summary["internal_gaps"] == [2026325]
    assert summary["new_internal_gaps"] == [2026325]
    warnings = [r for r in _records(caplog_info, logging.WARNING) if "对账归档" in r.getMessage()]
    assert len(warnings) == 1
    assert "新增归档内部断号 1 期" in warnings[0].getMessage()
    assert "2026325" in warnings[0].getMessage()
    infos = [r.getMessage() for r in _records(caplog_info, logging.INFO)]
    assert not any("均为已知基线" in m for m in infos)


def test_mixed_known_and_new_only_new_flagged(archive_env, tmp_path, caplog_info):
    pa._save_archive(_arch(2026318, 2026324, 2026326))

    summary = pa.reconcile_all(_csv(tmp_path), latest_prediction_period=2026326)

    assert summary["internal_gaps"] == [2026319, 2026320, 2026321, 2026322, 2026323, 2026325]
    assert summary["new_internal_gaps"] == [2026319, 2026325]
    warning = next(
        r for r in _records(caplog_info, logging.WARNING) if "新增归档内部断号" in r.getMessage()
    )
    assert "新增归档内部断号 2 期" in warning.getMessage()


def test_new_internal_hole_does_not_mask_tail_gap(archive_env, tmp_path, caplog_info):
    # 尾部缺 2026327-2026330，同时内部缺 2026319/2026321-2026325
    pa._save_archive(_arch(2026318, 2026320, 2026326))

    summary = pa.reconcile_all(_csv(tmp_path), latest_prediction_period=2026330)

    assert summary["gap_ok"] is False
    assert summary["gaps"] == [2026327, 2026328, 2026329, 2026330]
    assert summary["new_internal_gaps"] == [2026319, 2026325]
    errors = [r for r in _records(caplog_info, logging.ERROR) if "归档断号" in r.getMessage()]
    assert len(errors) == 1
    assert "missing=" in errors[0].getMessage()
