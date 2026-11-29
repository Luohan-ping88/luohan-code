# -*- coding: utf-8 -*-
"""counterfactual_ledger 阈值链单测（RDD 检验 + 迟滞/冷却护栏）。

覆盖（真实签名与返回结构）：
- threshold_discontinuity_test：无决策 / 阈值附近战绩跳跃 / 无跳跃 / 带宽过滤；
- suggest_threshold_adjustment：证据不足 / 迟滞(2 次同向才调) / 冷却(3 周期) /
  收紧路径(0.55->0.575) / 放宽路径(0.55->0.50)。

全部用例 monkeypatch _DECISION_FILE / _PREDICTION_FILE / _ADJUST_STATE_FILE
到 tmp_path，绝不触碰生产 logs/experience_replay/。
"""

import json

import pytest

from src.core.learning import counterfactual_ledger as cf


def _dec(cycle, conf, adopted, tp, thr=0.55):
    return {
        "kind": "decision",
        "cycle": cycle,
        "category": "feature",
        "confidence_level": conf,
        "priority": 2,
        "adopted": adopted,
        "reason": "test",
        "suggestion_id": "s1",
        "thresholds": {"confidence_threshold": thr, "priority_threshold": 2},
        "target_period": tp,
    }


def _outcome(tp, rate):
    """rate=1.0 -> 5/5 位置全命中；rate=0.0 -> 全不命中；0.6 -> 3/5。"""
    n_hit = int(round(rate * 5))
    hits = {}
    for i in range(5):
        hits["pos%d" % i] = {"top8_hit": i < n_hit}
    return {"kind": "prediction_outcome", "cycle": "c", "target_period": tp, "hit_results": hits}


def _write(path, records):
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )


@pytest.fixture
def paths(tmp_path, monkeypatch):
    led = tmp_path / "ledger.jsonl"
    pred = tmp_path / "prediction_records.jsonl"
    state = tmp_path / "threshold_adjust_state.json"
    monkeypatch.setattr(cf, "_DECISION_FILE", led)
    monkeypatch.setattr(cf, "_PREDICTION_FILE", pred)
    monkeypatch.setattr(cf, "_ADJUST_STATE_FILE", state)
    return led, pred, state


class TestThresholdDiscontinuity:
    def test_no_decisions(self, paths):
        res = cf.threshold_discontinuity_test()
        assert res["sufficient"] is False
        assert res["n"] == 0
        assert res["reason"] == "无决策记录"

    def test_jump_detected(self, paths):
        led, pred, _ = paths
        decs, outs = [], []
        for i in range(10):
            decs.append(_dec("c%02d" % i, 0.58, True, 2026300 + i))  # 采纳组
            outs.append(_outcome(2026300 + i, 1.0))
        for i in range(10):
            decs.append(_dec("d%02d" % i, 0.58, False, 2026400 + i))  # 跳过组
            outs.append(_outcome(2026400 + i, 0.0))
        _write(led, decs)
        _write(pred, outs)
        res = cf.threshold_discontinuity_test(min_samples=20)
        assert res["sufficient"] is True
        assert res["n"] == 20
        assert res["current_threshold"] == 0.55
        assert res["intervals_overlap"] is False
        assert res["delta_rate"] == pytest.approx(1.0)
        assert "跳跃" in res["verdict"] and "含信息" in res["verdict"]

    def test_band_excludes_out_of_range(self, paths):
        """带宽外（如 conf=0.90）的决策不计入 n。"""
        led, pred, _ = paths
        decs, outs = [], []
        for i in range(10):
            decs.append(_dec("c%02d" % i, 0.58, True, 2026300 + i))
            outs.append(_outcome(2026300 + i, 1.0))
        for i in range(10):
            decs.append(_dec("d%02d" % i, 0.58, False, 2026400 + i))
            outs.append(_outcome(2026400 + i, 0.0))
        for i in range(5):  # 带宽外，不应计入
            decs.append(_dec("e%02d" % i, 0.90, True, 2026500 + i))
            outs.append(_outcome(2026500 + i, 1.0))
        _write(led, decs)
        _write(pred, outs)
        res = cf.threshold_discontinuity_test(min_samples=20)
        assert res["n"] == 20  # 25 条中仅 20 条在带宽内

    def test_no_jump_when_overlap(self, paths):
        led, pred, _ = paths
        decs, outs = [], []
        for i in range(10):
            decs.append(_dec("c%02d" % i, 0.58, True, 2026300 + i))
            outs.append(_outcome(2026300 + i, 0.6))
        for i in range(10):
            decs.append(_dec("d%02d" % i, 0.58, False, 2026400 + i))
            outs.append(_outcome(2026400 + i, 0.6))
        _write(led, decs)
        _write(pred, outs)
        res = cf.threshold_discontinuity_test(min_samples=20)
        assert res["intervals_overlap"] is True
        assert "误杀" in res["verdict"] or "不含信息" in res["verdict"]
        assert res["delta_rate"] == pytest.approx(0.0)


class TestSuggestThresholdAdjustment:
    def _seed(self, paths, adopted_rate, skipped_rate, n=20):
        led, pred, _ = paths
        decs, outs = [], []
        for i in range(n):
            decs.append(_dec("a%02d" % i, 0.58, True, 2026300 + i))
            outs.append(_outcome(2026300 + i, adopted_rate))
        for i in range(n):
            decs.append(_dec("b%02d" % i, 0.58, False, 2026400 + i))
            outs.append(_outcome(2026400 + i, skipped_rate))
        _write(led, decs)
        _write(pred, outs)

    def test_insufficient_keeps_threshold(self, paths):
        res = cf.suggest_threshold_adjustment(min_samples=10)
        assert res["adjust"] is False
        assert res["evidence"] == "insufficient"
        assert res["suggested"] == res["current"]

    def test_hysteresis_then_adjust_then_cooldown_tighten(self, paths):
        """采纳组显著更好 -> tighten：第 1 次被迟滞拦截，第 2 次放行，第 3 次冷却。"""
        self._seed(paths, adopted_rate=1.0, skipped_rate=0.0)
        r1 = cf.suggest_threshold_adjustment(min_samples=10)
        assert r1["adjust"] is False
        assert r1["hysteresis_count"] == 1
        assert r1["direction"] == "tighten"
        r2 = cf.suggest_threshold_adjustment(min_samples=10)
        assert r2["adjust"] is True
        assert r2["suggested"] == pytest.approx(0.575)  # 0.55 + 0.05/2
        r3 = cf.suggest_threshold_adjustment(min_samples=10)
        assert r3["adjust"] is False
        assert r3.get("cooldown") is True

    def test_loosen_path_when_skipped_better(self, paths):
        """跳过组战绩更好（阈值误杀）-> loosen：预置同向计数 1，单次即达迟滞门。"""
        self._seed(paths, adopted_rate=0.0, skipped_rate=1.0)
        _, _, state = paths
        state.write_text(
            json.dumps({"last_direction": "loosen", "same_dir_count": 1}),
            encoding="utf-8",
        )
        r = cf.suggest_threshold_adjustment(min_samples=10)
        assert r["adjust"] is True
        assert r["direction"] == "loosen"
        assert r["suggested"] == pytest.approx(0.50)  # 0.55 - 0.05
