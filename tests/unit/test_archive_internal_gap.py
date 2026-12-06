"""2026-12-07：归档断号闸门的**内部空洞**盲区回归。

背景：``check_archive_gap`` 原只校验"最新预测期 − 归档最大期 ≤ 1"，对被更晚期次
掩盖的内部空洞（2026320–2026324 正是此类）返回 ``ok=True``。本文件锁定新增的
``internal_missing``：内部空洞必须可见，但仅告警、不 fail（历史存在待查空洞，
直接 fail 会阻断日循环）。
"""

import scripts.prediction_archive as pa


def _arch(*periods):
    return {str(p): {"period": p, "reconciled": True, "predictions": {}} for p in periods}


def test_internal_hole_detected_but_not_fatal():
    # 2026004 缺失，但最大期 2026006 存在且最新预测期在档 → 尾部闸门原本 ok=True
    arch = _arch(2026001, 2026002, 2026003, 2026005, 2026006)
    r = pa.check_archive_gap(arch, latest_prediction_period=2026006)
    assert r["ok"] is True, "内部空洞不应阻断尾部闸门"
    assert r["internal_missing"] == [2026004]


def test_no_internal_hole():
    r = pa.check_archive_gap(_arch(2026001, 2026002, 2026003), 2026003)
    assert r["ok"] is True
    assert r["internal_missing"] == []


def test_multiple_internal_holes_sorted():
    r = pa.check_archive_gap(_arch(2026001, 2026004, 2026006), 2026006)
    assert r["internal_missing"] == [2026002, 2026003, 2026005]


def test_tail_gap_still_fails_and_reports_missing():
    r = pa.check_archive_gap(_arch(2026001, 2026002), 2026005)
    assert r["ok"] is False
    assert r["missing"] == [2026003, 2026004, 2026005]


def test_empty_archive_is_fatal_without_internal():
    r = pa.check_archive_gap({}, 2026001)
    assert r["ok"] is False
    assert r["internal_missing"] == []
