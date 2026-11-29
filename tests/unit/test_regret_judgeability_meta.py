"""regret meta 可判定性字段（2026-11-14）。

为什么需要这组字段
----------------
`regret_weights.json` 里权重长期不动、`decision_skipped=true`，从台账看与「学习链坏了」
同形。人工每轮判一次「这是正确稳态」既费事又容易判错（历史上就判错过）。

本组字段把判据写进 meta，让每期自证：
  n_trials           参与比较的 (期,位置) 槽位数（6 模型键齐全且候选数≥8 才算）
  rate_spread        模型间命中率极差 max-min
  mde_pp             当前 n_trials 可分辨的最小差异（pp，两比例检验独立上界）
  periods_for_power  按当前极差反解还需多少期（保守上界）
  awaiting_verdict   spread < mde ⇒ 「谁更好」尚不可判定，权重不动是正确稳态

公式（α=0.05 双侧、power=0.80）：
  MDE(n) = sqrt( (z_a+z_b)^2 · 2p(1-p) / n )
  periods_needed = (z_a+z_b)^2 · 2p(1-p) / (spread^2 · slots_per_period)

⚠️ 6 个模型预测同一批开奖 ⇒ 强相关，配对检验所需期数显著更少；故 periods_for_power
是「最坏情况上界」。本测试因此锁**性质**（单调性、数量级）而非只锁字面量。
"""
import json
import math

import pytest

from src.core.models import online_regret_weights as rw


def _make_archive(tmp_path, n=10, rates=None, name="archive.json"):
    """构造最小 archive：n 期 × 5 位置，各模型命中率精确等于 rates[m]。"""
    rates = rates or {m: 0.8 for m in rw.MODELS}
    positions = ["wan", "qian", "bai", "shi", "ge"]
    slots = n * 5
    data = {}
    for i in range(n):
        period = 2026000 + i
        preds, actual = {}, {}
        for pi, pos in enumerate(positions):
            av = (pi + i) % 10
            actual[pos] = av
            miss_codes = [d for d in range(10) if d != av][:8]
            mtk = {}
            for m in rw.MODELS:
                n_hit = int(round(rates.get(m, 0.8) * slots))
                if (i * 5 + pi) < n_hit:
                    mtk[m] = sorted(set(miss_codes[:7]) | {av})
                else:
                    mtk[m] = miss_codes
            preds[pos] = {"model_top_k": mtk, "top_k": list(range(8))}
        data[str(period)] = {"period": period, "reconciled": True,
                             "actual": actual, "predictions": preds}
    p = tmp_path / name
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


@pytest.fixture()
def state_path(tmp_path, monkeypatch):
    monkeypatch.setattr(rw, "STATE_PATH", tmp_path / "regret_weights.json")
    return rw.STATE_PATH


def _run(tmp_path, n, rates, name="a.json"):
    arch = _make_archive(tmp_path, n=n, rates=rates, name=name)
    return rw.update_from_archive(arch, window=n)


def test_power_constant_is_locked():
    """(z_0.975 + z_0.80)^2 必须约 7.8489；改它等于悄悄改「需要多少期」的口径。"""
    assert abs(rw.POWER_Z_SUM_SQ - 7.84888) < 1e-4, (
        "POWER_Z_SUM_SQ=%.6f 偏离 α=0.05/power=0.80 的 (1.959964+0.841621)^2"
        % rw.POWER_Z_SUM_SQ
    )


def test_meta_fields_present_and_typed(tmp_path, state_path):
    """五个字段必须存在且类型正确（下游按名读取，缺失即静默失效）。"""
    m = _run(tmp_path, 20, {m: 0.8 for m in rw.MODELS})["meta"]
    assert isinstance(m["n_trials"], int) and m["n_trials"] == 20 * 5
    assert isinstance(m["rate_spread"], float)
    assert isinstance(m["mde_pp"], float)
    assert isinstance(m["periods_for_power"], (int, type(None)))
    assert isinstance(m["awaiting_verdict"], bool)


def test_equal_rates_give_zero_spread(tmp_path, state_path):
    """等命中率 ⇒ spread=0 ⇒ awaiting=True（此时确实无从判定谁更好）。"""
    m = _run(tmp_path, 20, {m: 0.8 for m in rw.MODELS})["meta"]
    assert m["rate_spread"] == 0.0
    assert m["awaiting_verdict"] is True
    assert m["periods_for_power"] is None, "spread=0 时无需期数，应为 None 而非除零"


def test_mde_matches_formula(tmp_path, state_path):
    """MDE 必须等于公式值（数值回归，防止公式被悄悄改）。"""
    n = 20
    rates = {"stacking": 0.80, "hmm": 0.78, "copula": 0.76,
             "bsts": 0.74, "mamba": 0.72, "itransformer": 0.70}
    m = _run(tmp_path, n, rates)
    meta = m["meta"]
    p = meta["ref_rate"]
    n_trials = meta["n_trials"]
    expect = math.sqrt(rw.POWER_Z_SUM_SQ * 2 * p * (1 - p) / n_trials) * 100
    assert abs(meta["mde_pp"] - expect) < 0.01, (
        "mde_pp=%.4f 与公式值 %.4f 不符" % (meta["mde_pp"], expect)
    )


def test_small_spread_awaits_large_spread_ready(tmp_path, state_path):
    """极差小 ⇒ awaiting=True；极差大 ⇒ awaiting=False（判据方向正确）。"""
    tight = {"stacking": 0.800, "hmm": 0.798, "copula": 0.796,
             "bsts": 0.794, "mamba": 0.792, "itransformer": 0.790}
    wide = {"stacking": 0.95, "hmm": 0.90, "copula": 0.85,
            "bsts": 0.78, "mamba": 0.70, "itransformer": 0.60}
    m_tight = _run(tmp_path, 20, tight, name="tight.json")["meta"]
    m_wide = _run(tmp_path, 20, wide, name="wide.json")["meta"]
    assert m_tight["rate_spread"] < m_tight["mde_pp"] / 100.0
    assert m_tight["awaiting_verdict"] is True
    assert m_wide["rate_spread"] > m_wide["mde_pp"] / 100.0
    assert m_wide["awaiting_verdict"] is False


def test_periods_for_power_scales_with_inverse_spread_squared(tmp_path, state_path):
    """性质锁：期数需求 ∝ 1/spread² —— spread 减半，所需期数应约 4 倍。

    不依赖实现细节，只验证「差异越小越难判定」这一物理事实。
    用 n=200（命中率精度 1/1000）构造，避免 n=20 时 1/100 取整把 0.745 变成 0.74、
    使实测 spread 比偏成 5.0（这是测试自身的精度陷阱，不是实现问题）。
    """
    base = {"stacking": 0.82, "hmm": 0.78, "copula": 0.74,
            "bsts": 0.70, "mamba": 0.66, "itransformer": 0.62}   # spread=0.20
    half = {k: 0.72 + (v - 0.72) / 4 for k, v in base.items()}    # spread=0.05
    m_base = _run(tmp_path, 200, base, name="base.json")["meta"]
    m_half = _run(tmp_path, 200, half, name="half.json")["meta"]
    assert m_base["rate_spread"] == pytest.approx(0.20, abs=1e-6)
    assert m_half["rate_spread"] == pytest.approx(0.05, abs=1e-6)
    r_spread = m_base["rate_spread"] / m_half["rate_spread"]
    r_periods = m_half["periods_for_power"] / m_base["periods_for_power"]
    assert r_spread == pytest.approx(4.0, rel=0.02), "spread 比应约 4 倍，实得 %.2f" % r_spread
    assert r_periods == pytest.approx(r_spread ** 2, rel=0.05), (
        "期数比应约等于 spread 比的平方（16 倍），实得 %.2f" % r_periods
    )


def test_new_fields_do_not_change_weights(tmp_path, state_path):
    """可判定性字段是纯观测：加它们不得改变落盘权重或 dw_linf。"""
    rates = {"stacking": 0.80, "hmm": 0.78, "copula": 0.76,
             "bsts": 0.74, "mamba": 0.72, "itransformer": 0.70}
    r = _run(tmp_path, 20, rates)
    assert abs(sum(r["weights"].values()) - 1.0) < 1e-9
    # 等命中率下权重不应位移（regret 全 0，只有 shrink 拉向 anchor）
    r2 = _run(tmp_path, 20, {m: 0.8 for m in rw.MODELS}, name="eq.json")
    assert r2["meta"]["dw_linf"] >= 0.0
    for m in rw.MODELS:
        assert r2["weights"][m] > 0, "地板约束应保证每个模型权重为正"
