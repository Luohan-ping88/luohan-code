"""R1 数据源交叉校验（src/core/data/cross_validator.py）单元测试。

覆盖：四类比对结果、mismatch 本地优先（enforce）、模式开关（report/off）、
报告与待核实队列落盘、空副源跳过、禁前向填充语义。
"""
from __future__ import annotations

import json

import pandas as pd

from src.core.data import cross_validator as cv


def _df(rows: list[dict]) -> pd.DataFrame:
    base = {"period": [], "date": [], "wan": [], "qian": [], "bai": [], "shi": [], "ge": []}
    for r in rows:
        for k in base:
            base[k].append(r.get(k))
    return pd.DataFrame(base)


ROWS_OK = [
    {"period": 2026001, "date": "2026-01-01", "wan": 1, "qian": 2, "bai": 3, "shi": 4, "ge": 5},
    {"period": 2026002, "date": "2026-01-02", "wan": 6, "qian": 7, "bai": 8, "shi": 9, "ge": 0},
]


class TestCrossValidatePure:
    def test_all_match(self):
        rep = cv.cross_validate(_df(ROWS_OK), _df(ROWS_OK))
        assert rep["n_matched"] == 2 and rep["n_mismatch"] == 0
        assert rep["n_primary_only"] == 0 and rep["n_secondary_only"] == 0

    def test_mismatch_detail(self):
        bad = [dict(ROWS_OK[0], ge=9), ROWS_OK[1]]
        rep = cv.cross_validate(_df(ROWS_OK), _df(bad))
        assert rep["n_mismatch"] == 1 and rep["n_matched"] == 1
        assert rep["mismatch"][0]["period"] == 2026001
        assert rep["mismatch"][0]["primary"]["ge"] == 5
        assert rep["mismatch"][0]["secondary"]["ge"] == 9

    def test_date_mismatch_counted(self):
        bad = [dict(ROWS_OK[0], date="2026-01-99"), ROWS_OK[1]]
        rep = cv.cross_validate(_df(ROWS_OK), _df(bad))
        assert rep["n_mismatch"] == 1

    def test_primary_and_secondary_only(self):
        sec = _df(ROWS_OK + [{"period": 2026003, "date": "d", "wan": 0, "qian": 0, "bai": 0, "shi": 0, "ge": 0}])
        rep = cv.cross_validate(_df(ROWS_OK[:1]), sec)
        assert rep["n_primary_only"] == 0 and rep["n_secondary_only"] == 2
        assert rep["n_matched"] == 1

    def test_period_as_string_keys_align(self):
        p = _df(ROWS_OK)
        s = _df([dict(r, period=str(r["period"])) for r in ROWS_OK])
        rep = cv.cross_validate(p, s)
        assert rep["n_matched"] == 2  # 字符串/整数期号可比对


class TestCrossValidateUpdate:
    """cross_validate_update 接线语义（用 stub collector，不触网络）。"""

    class _Collector:
        def __init__(self, secondary: pd.DataFrame | None):
            self._sec = secondary

        def load_processed_data(self):
            return self._sec

    def test_enforce_local_wins(self, tmp_path, monkeypatch):
        monkeypatch.setattr(cv, "REPORT_PATH", tmp_path / "rep.json")
        monkeypatch.setattr(cv, "FROZEN_PATH", tmp_path / "frozen.json")
        monkeypatch.setattr(cv, "QUALITY_DIR", tmp_path)
        monkeypatch.delenv("PL5_CROSS_VALIDATION", raising=False)

        primary = _df([dict(ROWS_OK[0], ge=9), ROWS_OK[1]])  # 网络版 2026001 ge=9(坏)
        col = self._Collector(_df(ROWS_OK))
        out = cv.cross_validate_update(col, primary)

        # mismatch 期以本地版为准：ge 回到 5；无断档（期号仍在）
        assert int(out[out["period"] == 2026001]["ge"].iloc[0]) == 5
        assert int(out[out["period"] == 2026002]["ge"].iloc[0]) == 0
        # 待核实队列落盘 + 报告落盘
        frozen = json.loads((tmp_path / "frozen.json").read_text(encoding="utf-8"))
        assert 2026001 in frozen["periods"]
        rep = json.loads((tmp_path / "rep.json").read_text(encoding="utf-8"))
        assert rep["n_mismatch"] == 1

    def test_report_mode_no_fix(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PL5_CROSS_VALIDATION", "report")
        monkeypatch.setattr(cv, "REPORT_PATH", tmp_path / "rep.json")
        monkeypatch.setattr(cv, "FROZEN_PATH", tmp_path / "frozen.json")
        primary = _df([dict(ROWS_OK[0], ge=9)])
        out = cv.cross_validate_update(self._Collector(_df(ROWS_OK)), primary)
        assert int(out[out["period"] == 2026001]["ge"].iloc[0]) == 9  # 不修正
        assert (tmp_path / "rep.json").exists()  # 报告仍落盘

    def test_off_mode_zero_touch(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PL5_CROSS_VALIDATION", "off")
        monkeypatch.setattr(cv, "REPORT_PATH", tmp_path / "rep.json")
        primary = _df([dict(ROWS_OK[0], ge=9)])
        out = cv.cross_validate_update(self._Collector(_df(ROWS_OK)), primary)
        assert int(out[out["period"] == 2026001]["ge"].iloc[0]) == 9
        assert not (tmp_path / "rep.json").exists()  # off 不落报告

    def test_empty_secondary_skips(self, tmp_path, monkeypatch):
        monkeypatch.delenv("PL5_CROSS_VALIDATION", raising=False)
        monkeypatch.setattr(cv, "REPORT_PATH", tmp_path / "rep.json")
        primary = _df(ROWS_OK)
        out = cv.cross_validate_update(self._Collector(None), primary)
        assert len(out) == 2
        assert not (tmp_path / "rep.json").exists()

    def test_frozen_queue_accumulates(self, tmp_path, monkeypatch):
        monkeypatch.delenv("PL5_CROSS_VALIDATION", raising=False)
        monkeypatch.setattr(cv, "REPORT_PATH", tmp_path / "rep.json")
        monkeypatch.setattr(cv, "FROZEN_PATH", tmp_path / "frozen.json")
        primary = _df([dict(ROWS_OK[0], ge=9)])
        col = self._Collector(_df(ROWS_OK))
        cv.cross_validate_update(col, primary)
        # 第二轮：另一期坏
        primary2 = _df([ROWS_OK[0], dict(ROWS_OK[1], wan=5)])
        cv.cross_validate_update(col, primary2)
        frozen = json.loads((tmp_path / "frozen.json").read_text(encoding="utf-8"))
        assert set(frozen["periods"]) == {2026001, 2026002}  # append-only 累积


class TestQueries:
    def test_load_frozen_missing_returns_empty(self, tmp_path, monkeypatch):
        monkeypatch.setattr(cv, "FROZEN_PATH", tmp_path / "nope.json")
        assert cv.load_frozen_periods() == []

    class _Collector2:
        def __init__(self, secondary):
            self._sec = secondary

        def load_processed_data(self):
            return self._sec

    def test_no_forward_fill_semantics(self, tmp_path, monkeypatch):
        """禁前向填充：副源独有期（网络缺期）不得被构造/填充进主源。"""
        monkeypatch.delenv("PL5_CROSS_VALIDATION", raising=False)
        monkeypatch.setattr(cv, "REPORT_PATH", tmp_path / "rep.json")
        monkeypatch.setattr(cv, "FROZEN_PATH", tmp_path / "frozen.json")
        sec = _df(ROWS_OK + [{"period": 2026003, "date": "d", "wan": 1, "qian": 1, "bai": 1, "shi": 1, "ge": 1}])
        out = cv.cross_validate_update(self._Collector2(sec), _df(ROWS_OK))
        assert not (out["period"] == 2026003).any()  # 缺期保持缺失，不填充
