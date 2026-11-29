"""U7（第 2 项收口）模型退化登记 定向测试（2026-10-27）

锁住 5 条性质：
  1. 斜坡判据：连续等差（±1）才算斜坡，跳号不算。
  2. 冻结判据：单位置只输出 1–2 套 top-8 ⇒（配斜坡）判 DEGENERATE。
  3. 正常模型不误判：每期都不同 ⇒ ACTIVE。
  4. len==8 口径：候选数=3 的冷启动期必须被排除（否则零假设从 0.80 变 0.30）。
  5. 附加性：健康快照里的退化块即使抛异常也不得影响 overall/degraded_reasons。

隔离：全部用合成记录，不读生产 prediction_history；健康块用 monkeypatch 造异常。
"""

import src.core.monitoring.model_degeneracy as md
from src.core.monitoring.model_degeneracy import (
    _is_monotone_ramp,
    analyze_records,
    build_report,
)

POSITIONS = md.POSITIONS
MODELS = md.MODEL_NAMES


def _rec(period: str, tops: dict[str, dict[str, list]], n_cand: int = 8) -> dict:
    """构造一条 prediction_history 记录。tops = {pos: {model: [digits]}}"""
    preds = {}
    for pos in POSITIONS:
        preds[pos] = {
            "top_k": tops[pos]["stacking"],
            "model_top_k": {m: list(tops[pos][m]) for m in MODELS},
        }
        # 若要求候选数=3（冷启动体制），把每个模型截断
        if n_cand != 8:
            for m in MODELS:
                preds[pos]["model_top_k"][m] = preds[pos]["model_top_k"][m][:n_cand]
    return {"period": period, "predictions": preds}


def _uniform_tops(**overrides) -> dict[str, dict[str, list]]:
    """每期每位置给同一套集合，可按模型覆盖。"""
    base = {m: [0, 1, 2, 3, 4, 5, 6, 7] for m in MODELS}
    base.update(overrides)
    return {pos: dict(base) for pos in POSITIONS}


# ───────────────────────────────────────────────────────────────────────────
# 1) 斜坡判据
# ───────────────────────────────────────────────────────────────────────────
def test_monotone_ramp_detection():
    assert _is_monotone_ramp([0, 1, 2, 3, 4, 5, 6, 7]) is True
    assert _is_monotone_ramp([7, 6, 5, 4, 3, 2, 1, 0]) is True
    assert _is_monotone_ramp([2, 3, 4, 5, 6, 7, 8, 9]) is True
    assert _is_monotone_ramp([0, 1, 2, 3, 5, 6, 7, 8]) is False  # 跳号
    assert _is_monotone_ramp([1, 0, 2, 9, 3, 8, 4, 7]) is False  # 乱序
    assert _is_monotone_ramp([4, 2, 6]) is False  # 非等差
    assert _is_monotone_ramp([1, 2]) is False  # 太短


# ───────────────────────────────────────────────────────────────────────────
# 2) 冻结模型 ⇒ DEGENERATE
# ───────────────────────────────────────────────────────────────────────────
def test_degenerate_model_is_flagged():
    records = [_rec(f"20262{30 + i:02d}", _uniform_tops()) for i in range(30)]
    draws = {f"20262{30 + i:02d}": (0, 1, 2, 3, 4) for i in range(30)}

    report = analyze_records(records, draws)
    copula = report["models"]["copula"]

    assert copula["verdict"] == "DEGENERATE"
    assert copula["unique_sets_max"] == 1
    assert copula["ramp_ratio"] == 1.0
    assert copula["same_across_positions"] == 1.0  # 五位置完全同
    assert "copula" in report["degenerate_models"]


# ───────────────────────────────────────────────────────────────────────────
# 3) 正常模型不误判
# ───────────────────────────────────────────────────────────────────────────
def test_active_model_is_not_flagged():
    import numpy as np

    rng = np.random.default_rng(20261027)
    records = []
    draws = {}
    for i in range(30):
        period = f"20262{30 + i:02d}"
        # 每期每位置每模型都从 0–9 里随机取 8 个 ⇒ 集合几乎必然互不相同
        tops = {
            pos: {m: [int(d) for d in rng.permutation(10)[:8]] for m in MODELS}
            for pos in POSITIONS
        }
        records.append(_rec(period, tops))
        draws[period] = (0, 0, 0, 0, 0)

    report = analyze_records(records, draws)
    for model in MODELS:
        assert report["models"][model]["verdict"] == "ACTIVE", model
        assert report["models"][model]["unique_sets_max"] == 30, model
    assert report["degenerate_models"] == []


# ───────────────────────────────────────────────────────────────────────────
# 4) len==8 口径：3 候选的冷启动期必须排除
# ───────────────────────────────────────────────────────────────────────────
def test_cold_start_three_candidate_periods_excluded():
    good = [_rec(f"2026{300 + i:03d}", _uniform_tops()) for i in range(25)]
    bad = [_rec(f"2026{200 + i:03d}", _uniform_tops(), n_cand=3) for i in range(10)]

    report = analyze_records(good + bad, {})
    assert report["window"]["periods"] == 25, "3 候选期必须被排除"
    assert report["regime"] == "len==8"
    assert all(v["periods"] == 25 for v in report["models"].values())


# ───────────────────────────────────────────────────────────────────────────
# 5) 命中率与「缺开奖」处理
# ───────────────────────────────────────────────────────────────────────────
def test_hit_rate_and_missing_draw():
    tops = _uniform_tops()  # 所有模型都只给 0..7
    records = [_rec("2026230", tops), _rec("2026231", tops)]
    # 2026230 开出 (0,1,2,3,4) 全在 0..7 内 ⇒ 5/5 命中
    # 2026231 无开奖记录 ⇒ 不计入分母
    report = analyze_records(records, {"2026230": (0, 1, 2, 3, 4)})
    stacking = report["models"]["stacking"]
    assert stacking["top8_hit_rate"] == 1.0
    assert stacking["hit_samples"] == 5
    assert stacking["missing_draw_periods"] == 1

    # 开出 (8,9,9,8,9) ⇒ 全不在 top-8 内 ⇒ 0
    report2 = analyze_records(records[:1], {"2026230": (8, 9, 9, 8, 9)})
    assert report2["models"]["stacking"]["top8_hit_rate"] == 0.0


# ───────────────────────────────────────────────────────────────────────────
# 6) 样本不足 ⇒ INSUFFICIENT（不给出结论）
# ───────────────────────────────────────────────────────────────────────────
def test_insufficient_periods():
    records = [_rec(f"20262{30 + i:02d}", _uniform_tops()) for i in range(5)]
    report = analyze_records(records, {})
    assert all(v["verdict"] == "INSUFFICIENT" for v in report["models"].values())
    assert report["degenerate_models"] == []


# ───────────────────────────────────────────────────────────────────────────
# 7) 健康快照的退化块：异常不得影响 overall
# ───────────────────────────────────────────────────────────────────────────
def test_health_block_swallows_errors(monkeypatch):
    import src.core.monitoring.health_aggregator as ha

    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(md, "build_report", _boom)
    block = ha._model_degeneracy_block()
    assert block["available"] is False
    assert "boom" in block["error"]


def test_build_report_handles_missing_history(monkeypatch, tmp_path):
    monkeypatch.setattr(md, "HISTORY_PATH", tmp_path / "nope.json")
    md.reset_cache()
    report = build_report(force=True)
    assert report.get("error")
    assert "prediction_history" in report["error"]
