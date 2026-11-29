"""T-09: experience_replay Wilson 区间 / 惰性生成器 / 计数单元测试。

覆盖：
- _wilson 二项比例置信区间（边界/单调性/样本越多越窄）
- _read_jsonl 惰性逐行生成器（M-39：跳过空行/非法行、文件缺失早返回）
- summary() 惰性计数（prediction_records / training_records）
"""
import json

import pytest

from src.core.learning import experience_replay as er


class TestWilson:
    def test_n_zero(self):
        assert er._wilson(0, 0) == (0.0, 0.0, 0.0)

    def test_bounds(self):
        for (h, n) in [(0, 10), (5, 10), (10, 10), (1, 100), (99, 100)]:
            c, lo, hi = er._wilson(h, n)
            assert 0.0 <= lo <= c <= hi <= 1.0

    def test_center_known(self):
        c, _, _ = er._wilson(50, 100, z=1.96)
        # 命中一半时 Wilson 中心 ≈ 0.5
        assert abs(c - 0.5) < 0.05

    def test_monotonic_center(self):
        c_low, _, _ = er._wilson(10, 100)
        c_high, _, _ = er._wilson(90, 100)
        assert c_high > c_low

    def test_more_data_tighter(self):
        _, lo1, hi1 = er._wilson(50, 100)
        _, lo2, hi2 = er._wilson(500, 1000)
        assert (hi2 - lo2) < (hi1 - lo1)


class TestReadJsonl:
    def test_yields_valid_skips_blank_invalid(self, tmp_path):
        p = tmp_path / "x.jsonl"
        p.write_text('\n  \n{"a":1}\nnot json\n{"b":2}\n', encoding="utf-8")
        items = list(er._read_jsonl(p))
        assert items == [{"a": 1}, {"b": 2}]

    def test_missing_file_returns_empty(self, tmp_path):
        items = list(er._read_jsonl(tmp_path / "nope.jsonl"))
        assert items == []

    def test_single_consume_count(self, tmp_path):
        p = tmp_path / "y.jsonl"
        p.write_text('{"a":1}\n{"a":2}\n', encoding="utf-8")
        gen = er._read_jsonl(p)
        assert len(list(gen)) == 2


class TestSummaryCounts:
    def test_counts_via_lazy_generator(self, tmp_path, monkeypatch):
        pred = tmp_path / "pred.jsonl"
        train = tmp_path / "train.jsonl"
        pred.write_text(
            "\n".join(f'{{"kind":"prediction_outcome","target_period":{i}}}' for i in range(7)) + "\n",
            encoding="utf-8",
        )
        train.write_text(
            "\n".join(f'{{"kind":"training","run_id":{i}}}' for i in range(4)) + "\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(er, "_PREDICTION_FILE", pred)
        monkeypatch.setattr(er, "_TRAINING_FILE", train)
        monkeypatch.setattr(er, "_REPLAY_DIR", tmp_path)

        s = er.summary()
        assert s["prediction_records"] == 7
        assert s["training_records"] == 4
        assert s["exists"] is True


class TestHasPredictionRecord:
    """【2026-10-06·兜底补记幂等闸】即时推理兜底补记前查重，防同期双快照
    （merit_ledger 按 target_period JOIN，双记=重复计数污染自学习）。"""

    def test_true_when_prediction_exists(self, tmp_path, monkeypatch):
        pred = tmp_path / "pred.jsonl"
        pred.write_text(
            '{"kind":"prediction","target_period":2026265,"run_id":"pred-2026265"}\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(er, "_PREDICTION_FILE", pred)
        assert er.has_prediction_record(2026265) is True

    def test_false_when_no_prediction_for_period(self, tmp_path, monkeypatch):
        pred = tmp_path / "pred.jsonl"
        pred.write_text(
            '{"kind":"prediction","target_period":2026264,"run_id":"pred-2026264"}\n'
            '{"kind":"prediction_outcome","target_period":2026265}\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(er, "_PREDICTION_FILE", pred)
        # 同期 outcome 行不算 prediction 快照；他期 prediction 也不算
        assert er.has_prediction_record(2026265) is False

    def test_false_when_file_missing(self, tmp_path, monkeypatch):
        monkeypatch.setattr(er, "_PREDICTION_FILE", tmp_path / "nope.jsonl")
        assert er.has_prediction_record(2026265) is False
