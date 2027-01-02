"""和尾约束策略（推理约束层）回归锁（2027-01-01 客户策略「和尾约束逐位候选」）。

锁定：
  1. 和尾核心运算：sum_tail_of / tail_series_from_df / last_tail_from_df；
  2. 模型训练 fit_model：边际/转移归一、均匀数据 NO_SKILL、确定性信号 EDGE、
     样本不足 INSUFFICIENT_DATA；
  3. 逐位候选约束 reweight_positions：均匀和尾先验 → 严格恒等；
     贝叶斯边缘化与暴力枚举一致；和尾先验集中时把质量移向满足和尾的数字；
  4. apply_to_prediction：无技能数值零改动仅留痕；EDGE / force_apply 生效且
     fused_probs/top_k/probabilities 相互一致；关闭/无模型/缺 fused_probs fail-open；
  5. 回封自学习台账：prediction 同期幂等、outcome 命中与去重、sum_tail_merit 汇总；
  6. 训练入口 fit_and_save_from_df 落盘/读回一致。
"""

from __future__ import annotations

import itertools
import json

import numpy as np
import pandas as pd
import pytest

from src.core.adaptive import sum_tail_constraint as st

POSITIONS = list(st.POSITIONS)


def _mk_df(tails) -> pd.DataFrame:
    """构造 df：wan=和尾、其余位=0 ⇒ 五位和 mod 10 == tails。"""
    arr = np.zeros((len(tails), 5), dtype=int)
    arr[:, 0] = list(tails)
    df = pd.DataFrame(arr, columns=POSITIONS)
    df["period"] = [2027001 + i for i in range(len(tails))]
    return df


def _mk_prediction() -> dict:
    base = np.array([0.25, 0.20, 0.15, 0.10, 0.08, 0.07, 0.06, 0.04, 0.03, 0.02])
    preds = {}
    for i, pos in enumerate(POSITIONS):
        row = np.roll(base, i)
        row = row / row.sum()
        top = sorted(range(10), key=lambda d: (-row[d], d))[:8]
        preds[pos] = {
            "fused_probs": [float(v) for v in row],
            "top_k": top,
            "probabilities": [float(row[d]) for d in top],
        }
    return preds


def _signal_model() -> dict:
    """确定性信号模型：last_tail=a → 下一期和尾必为 (a+5)%10。"""
    trans = []
    for a in range(10):
        row = [0.02 / 9] * 10
        row[(a + 5) % 10] = 0.98
        trans.append(row)
    return {
        "schema": st.SCHEMA,
        "trained_at": "2027-01-01T00:00:00+08:00",
        "n_periods": 400,
        "last_tail": 0,
        "shrink": 0.5,
        "marginal": [0.1] * 10,
        "transition": trans,
        "skill": st.SKILL_EDGE,
        "edge_detected": True,
        "oos": {"n": 80, "nll_model": 0.02, "nll_uniform": 2.302585, "delta_nll": -2.28},
    }


# ── 1) 和尾核心运算 ────────────────────────────────────────────────────────


def test_sum_tail_core():
    assert st.sum_tail_of([1, 2, 3, 4, 5]) == 5
    assert st.sum_tail_of([9, 9, 9, 9, 9]) == 5  # 45 % 10
    assert st.sum_tail_of([0, 0, 0, 0, 0]) == 0
    assert st.sum_tail_of([8, 7, 6, 5, 4]) == 0  # 30 % 10
    df = _mk_df([0, 3, 9, 7])
    assert st.tail_series_from_df(df).tolist() == [0, 3, 9, 7]
    assert st.last_tail_from_df(df) == 7
    assert st.tail_series_from_df(pd.DataFrame({"wan": [1], "qian": [2]})) is None
    assert st.last_tail_from_df(None) is None


# ── 2) 模型训练 ─────────────────────────────────────────────────────────────


def test_fit_model_uniform_data_is_no_skill():
    rng = np.random.default_rng(0)
    digits = rng.integers(0, 10, size=(600, 5))
    tails = digits.sum(axis=1) % 10
    model = st.fit_model(tails, min_periods=200, min_holdout=60)
    assert model["skill"] == st.SKILL_NO_SKILL
    assert model["edge_detected"] is False
    assert model["n_periods"] == 600
    assert sum(model["marginal"]) == pytest.approx(1.0, abs=1e-6)
    for a in range(10):
        assert sum(model["transition"][a]) == pytest.approx(1.0, abs=1e-6)
    assert model["oos"]["n"] > 0
    assert model["oos"]["nll_uniform"] == pytest.approx(np.log(10.0), abs=1e-6)
    assert model["oos"]["delta_nll"] > -0.005


def test_fit_model_deterministic_signal_is_edge():
    tails = np.array([0, 5] * 200)  # 一期 0 一期 5 交替：转移确定性
    model = st.fit_model(tails, min_periods=100, min_holdout=40)
    assert model["skill"] == st.SKILL_EDGE
    assert model["edge_detected"] is True
    assert model["oos"]["delta_nll"] < -2.0
    assert model["oos"]["top1_hit"] == pytest.approx(1.0)
    p0 = st.predict_tail_probs(model, last_tail=0)
    assert int(np.argmax(p0)) == 5
    p5 = st.predict_tail_probs(model, last_tail=5)
    assert int(np.argmax(p5)) == 0


def test_fit_model_insufficient_data():
    model = st.fit_model([1, 2, 3], min_periods=200)
    assert model["skill"] == st.SKILL_INSUFFICIENT
    assert model["edge_detected"] is False
    assert st.predict_tail_probs(model, last_tail=1) == pytest.approx([0.1] * 10)
    assert st.predict_tail_probs(None) == pytest.approx([0.1] * 10)


def test_fit_and_save_and_load_roundtrip(tmp_path):
    tails = [0, 5] * 150
    df = _mk_df(tails)
    model = st.fit_and_save_from_df(df, models_dir=tmp_path)
    assert model is not None
    path = tmp_path / "sum_tail" / "model.json"
    assert path.exists()
    loaded = st.load_model(tmp_path)
    assert loaded is not None
    assert loaded["skill"] == model["skill"]
    assert loaded["last_period"] == "2027300"
    assert loaded["last_tail"] == 5
    assert st.load_model(tmp_path / "missing") is None


# ── 3) 逐位候选约束 ─────────────────────────────────────────────────────────


def test_reweight_identity_under_uniform_tail_prior():
    pred = _mk_prediction()
    fused = {pos: pred[pos]["fused_probs"] for pos in POSITIONS}
    out = st.reweight_positions(fused, [0.1] * 10)
    for pos in POSITIONS:
        assert out[pos] == pytest.approx(fused[pos], abs=1e-12)


def test_reweight_matches_bruteforce_bayes_marginal():
    choices = [(0, 5), (1, 6), (2, 7), (3, 8), (4, 9)]
    fused = {}
    for pos, (a, b) in zip(POSITIONS, choices):
        v = [0.0] * 10
        v[a], v[b] = 0.7, 0.3
        fused[pos] = v
    w = [0.0] * 10
    w[0], w[5] = 0.6, 0.4  # 组合和尾只可能落在 {0,5}（10+5k）
    out = st.reweight_positions(fused, w)
    # 暴力枚举 2^5 = 32 种组合，按 P(d) ∝ ∏q · w(和尾) 求边缘
    marginals = {pos: np.zeros(10) for pos in POSITIONS}
    for combo in itertools.product([0, 1], repeat=5):
        weight = 1.0
        digits = []
        for pos, ci in zip(POSITIONS, combo):
            a, b = choices[POSITIONS.index(pos)]
            digit = a if ci == 0 else b
            digits.append(digit)
            weight *= fused[pos][digit]
        weight *= w[sum(digits) % 10]
        for pos, digit in zip(POSITIONS, digits):
            marginals[pos][digit] += weight
    for pos in POSITIONS:
        expect = marginals[pos] / marginals[pos].sum()
        assert out[pos] == pytest.approx(expect.tolist(), abs=1e-9)


def test_reweight_moves_mass_to_tail_consistent_digits():
    fused = {}
    for pos in POSITIONS:
        v = [0.0] * 10
        v[0], v[1] = 0.5, 0.5
        fused[pos] = v
    w = [0.0] * 10
    w[0] = 1.0  # 只有全 0 组合满足和尾 0
    out = st.reweight_positions(fused, w)
    for pos in POSITIONS:
        assert out[pos][0] == pytest.approx(1.0, abs=1e-9)
        assert out[pos][1] == pytest.approx(0.0, abs=1e-9)


def test_reweight_rejects_bad_shape():
    fused = {pos: [0.1] * 10 for pos in POSITIONS}
    fused["wan"] = [0.25] * 4
    with pytest.raises(ValueError):
        st.reweight_positions(fused, [0.1] * 10)


# ── 4) apply_to_prediction ──────────────────────────────────────────────────


def _cfg(**over):
    base = dict(st._DEFAULT_CFG)
    base.update(over)
    return base


def test_apply_no_skill_keeps_prediction_and_writes_metadata(tmp_path):
    rng = np.random.default_rng(7)
    digits = rng.integers(0, 10, size=(500, 5))
    model = st.fit_model(digits.sum(axis=1) % 10, min_periods=200)
    st.save_model(model, tmp_path)
    pred = _mk_prediction()
    before = json.dumps(pred, sort_keys=True)
    out, meta = st.apply_to_prediction(
        pred, period=2027001, last_tail=0, config=_cfg(), models_dir=tmp_path
    )
    assert meta["applied"] is False
    assert meta["reason"] == "no_skill"
    assert meta["skill"] == st.SKILL_NO_SKILL
    assert meta["tail_probs"] is not None and len(meta["tail_probs"]) == 10
    assert sum(meta["tail_probs"]) == pytest.approx(1.0, abs=1e-4)
    # 数值零改动（仅追加 sum_tail_constraint 元数据键）
    for pos in POSITIONS:
        for k in ("fused_probs", "top_k", "probabilities"):
            assert out[pos][k] == pred[pos][k]
        assert out[pos]["sum_tail_constraint"]["applied"] is False
        assert out[pos]["sum_tail_constraint"]["reason"] == "no_skill"
    stripped = {p: {k: v for k, v in out[p].items() if k != "sum_tail_constraint"} for p in POSITIONS}
    assert json.dumps(stripped, sort_keys=True) == before


def test_apply_edge_changes_prediction_consistently(tmp_path):
    st.save_model(_signal_model(), tmp_path)
    pred = _mk_prediction()
    out, meta = st.apply_to_prediction(
        pred, period=2027001, last_tail=0, config=_cfg(), models_dir=tmp_path
    )
    assert meta["applied"] is True
    assert meta["reason"] == "ok"
    assert meta["tail_top1"] == 5
    assert meta["tail_top3"][0] == 5
    fused_changed = any(out[p]["fused_probs"] != pred[p]["fused_probs"] for p in POSITIONS)
    assert fused_changed, "和尾先验集中在 5 时应重加权逐位分布"
    assert isinstance(meta.get("positions_changed"), int)
    for pos in POSITIONS:
        fp = out[pos]["fused_probs"]
        assert len(fp) == 10
        assert sum(fp) == pytest.approx(1.0, abs=1e-3)
        derived = sorted(range(10), key=lambda i: (-fp[i], i))[:8]
        assert out[pos]["top_k"] == derived
        assert out[pos]["probabilities"] == [round(fp[i], 4) for i in derived]
        assert out[pos]["sum_tail_constraint"]["applied"] is True
        assert out[pos]["sum_tail_constraint"]["tail_top1"] == 5


def test_apply_force_apply_overrides_gate(tmp_path):
    model = _signal_model()
    model["skill"] = st.SKILL_NO_SKILL
    model["edge_detected"] = False
    st.save_model(model, tmp_path)
    pred = _mk_prediction()
    out, meta = st.apply_to_prediction(
        pred,
        period=2027001,
        last_tail=0,
        config=_cfg(force_apply=True),
        models_dir=tmp_path,
    )
    assert meta["applied"] is True
    assert meta["force_apply"] is True
    assert any(out[p]["fused_probs"] != pred[p]["fused_probs"] for p in POSITIONS)


def test_apply_fail_open_paths(tmp_path):
    pred = _mk_prediction()
    # 配置关闭：原样返回、不写元数据
    out, meta = st.apply_to_prediction(
        pred, period=1, last_tail=0, config=_cfg(enabled=False), models_dir=tmp_path
    )
    assert meta["applied"] is False and meta["reason"] == "disabled"
    assert "sum_tail_constraint" not in out["wan"]
    # 无模型：原样返回
    out2, meta2 = st.apply_to_prediction(
        pred, period=1, last_tail=0, config=_cfg(), models_dir=tmp_path / "none"
    )
    assert meta2["applied"] is False and meta2["reason"] == "no_model"
    assert "sum_tail_constraint" not in out2["wan"]
    # 缺 fused_probs
    st.save_model(_signal_model(), tmp_path)
    bad = _mk_prediction()
    bad["wan"]["fused_probs"] = [0.1, 0.2]
    out3, meta3 = st.apply_to_prediction(
        bad, period=1, last_tail=0, config=_cfg(), models_dir=tmp_path
    )
    assert meta3["applied"] is False
    assert meta3["reason"] == "missing_fused_probs"
    assert out3["qian"]["top_k"] == bad["qian"]["top_k"]


# ── 5) 回封自学习台账 ────────────────────────────────────────────────────────


def _isolate_ledger(monkeypatch, tmp_path):
    from src.core.learning import counterfactual_ledger as cl

    monkeypatch.setattr(cl, "_REPLAY_DIR", tmp_path)
    monkeypatch.setattr(cl, "_DECISION_FILE", tmp_path / "counterfactual_ledger.jsonl")
    return cl


def test_ledger_prediction_idempotent_and_outcome_reconcile(monkeypatch, tmp_path):
    cl = _isolate_ledger(monkeypatch, tmp_path)
    probs = [0.1] * 10
    probs[5] = 0.55
    assert cl.record_sum_tail_prediction(2027001, probs, applied=False, skill="NO_SKILL")
    # 同期同内容重复写入被幂等跳过（pre_sale/final 双跑不重复记账）
    assert cl.record_sum_tail_prediction(2027001, probs, applied=False, skill="NO_SKILL") is False
    # 没有预测的期不凭空生成 outcome
    assert cl.record_sum_tail_outcome(2027999, [1, 2, 3, 4, 5]) is False
    # 实际开奖和尾 = (5+0+0+0+0)%10 = 5 = top1 → 命中
    assert cl.record_sum_tail_outcome(2027001, [5, 0, 0, 0, 0]) is True
    assert cl.record_sum_tail_outcome(2027001, [5, 0, 0, 0, 0]) is False  # 去重
    rows = [json.loads(line) for line in (tmp_path / "counterfactual_ledger.jsonl").read_text().splitlines()]
    kinds = [r["kind"] for r in rows]
    assert kinds == ["sum_tail_prediction", "sum_tail_outcome"]
    outcome = rows[1]
    assert outcome["actual_tail"] == 5
    assert outcome["top1_hit"] is True
    assert outcome["top3_hit"] is True
    assert outcome["top5_hit"] is True
    merit = cl.sum_tail_merit()
    assert merit["n_predictions"] == 1
    assert merit["n_outcomes"] == 1
    assert merit["top1_hit_rate"] == 1.0
    assert merit["baseline"] == {"top1": 0.1, "top3": 0.3, "top5": 0.5}


def test_record_prediction_to_ledger_end_to_end(tmp_path, monkeypatch):
    _isolate_ledger(monkeypatch, tmp_path)
    st.save_model(_signal_model(), tmp_path / "models")
    pred = _mk_prediction()
    out, meta = st.apply_to_prediction(
        pred, period=2027002, last_tail=0, config=_cfg(), models_dir=tmp_path / "models"
    )
    assert meta["applied"] is True
    assert st.record_prediction_to_ledger(2027002, meta) is True
    assert st.record_prediction_to_ledger(2027002, meta) is False  # 幂等
    from src.core.learning import counterfactual_ledger as cl

    assert cl.record_sum_tail_outcome(2027002, [5, 1, 2, 3, 4]) is True  # 和尾 15%10=5
    merit = cl.sum_tail_merit()
    assert merit["n_outcomes"] == 1 and merit["top1_hit_rate"] == 1.0
    assert merit["applied_n"] == 1


# ── 6) 归档元数据登记 ────────────────────────────────────────────────────────


def test_sum_tail_constraint_registered_in_archive():
    import scripts.prediction_archive as pa

    assert "sum_tail_constraint" in pa.ATTACHED_METADATA_REGISTRY
    assert "sum_tail_constraint" in pa.ARCHIVED_PER_POSITION_KEYS
    cls = pa.classify_producer_keys({"sum_tail_constraint", "top_k"})
    assert cls["unknown"] == []
    assert "sum_tail_constraint" in cls["metadata"]


# ── 7) fail-open / 数据校验边界（畸形输入一律降级，不污染预测）──────────────


def test_normalize_edge_cases():
    # 维度不足 ⇒ 视作全零 ⇒ 无 fallback 时回退均匀
    assert np.allclose(st._normalize([0.1, 0.2]), np.full(10, 0.1))
    # 全零 + 合法 fallback ⇒ 用 fallback 的归一化
    out = st._normalize([0.0] * 10, fallback=[0.5, 0.5] + [0.0] * 8)
    assert np.isclose(out.sum(), 1.0) and out[0] == 0.5 and out[1] == 0.5
    # 全零 + 非法 fallback ⇒ 均匀
    assert np.allclose(st._normalize([0.0] * 10, fallback=[0.0] * 10), np.full(10, 0.1))


def test_predict_tail_probs_fallbacks():
    assert st.predict_tail_probs(None) == [0.1] * 10
    # 非法 last_tail ⇒ 用 model.last_tail=0 的转移行 → argmax=(0+5)%10=5
    p = st.predict_tail_probs(_signal_model(), None)
    assert int(np.argmax(p)) == 5
    # 无 transition ⇒ 回退边际
    p2 = st.predict_tail_probs({"marginal": [0.0] * 5 + [1.0] + [0.0] * 4}, 3)
    assert int(np.argmax(p2)) == 5
    # 边际也畸形 ⇒ 均匀
    assert st.predict_tail_probs({"marginal": [0.1, 0.2]}, 3) == [0.1] * 10


def test_load_config_and_model_corruption(tmp_path):
    assert st.load_config(tmp_path / "missing.json") == st._DEFAULT_CFG
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert st.load_config(bad)["min_periods"] == st._DEFAULT_CFG["min_periods"]

    mdir = tmp_path / "models"
    (mdir / "sum_tail").mkdir(parents=True)
    mfile = mdir / "sum_tail" / "model.json"
    mfile.write_text("garbage", encoding="utf-8")
    assert st.load_model(mdir) is None
    mfile.write_text("[1, 2]", encoding="utf-8")
    assert st.load_model(mdir) is None


def test_fit_and_save_from_df_none_and_missing_columns():
    assert st.fit_and_save_from_df(None) is None
    assert st.fit_and_save_from_df(pd.DataFrame({"a": [1, 2]})) is None


def test_fit_and_save_from_df_swallows_save_error(tmp_path, monkeypatch):
    monkeypatch.setattr(
        st, "save_model", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
    )
    model = st.fit_and_save_from_df(_mk_df([0, 1, 2, 3, 4] * 50), models_dir=tmp_path)
    assert isinstance(model, dict), "落盘失败应降级为仅返回模型，不影响主链"


def test_fit_and_save_from_csv_errors(tmp_path):
    assert st.fit_and_save_from_csv(tmp_path / "nope.csv") is None
    d = tmp_path / "dir.csv"
    d.mkdir()
    assert st.fit_and_save_from_csv(d) is None, "路径不可读应 fail-open"


def test_last_tail_from_csv_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "_CSV_PATH", tmp_path / "nope.csv")
    assert st._last_tail_from_csv() is None


def test_apply_uses_model_last_tail_when_arg_none(tmp_path, monkeypatch):
    st.save_model(_signal_model(), tmp_path)
    monkeypatch.setattr(st, "_last_tail_from_csv", lambda: None)
    _, meta = st.apply_to_prediction(
        _mk_prediction(), period=1, last_tail=None, config=_cfg(), models_dir=tmp_path
    )
    assert meta["last_tail"] == 0, "缺外部和尾时应回退 model.last_tail"
    assert meta["applied"] is True


def test_apply_reweight_error_is_fail_open(tmp_path, monkeypatch):
    st.save_model(_signal_model(), tmp_path)
    monkeypatch.setattr(
        st, "reweight_positions", lambda *a, **k: (_ for _ in ()).throw(ValueError("boom"))
    )
    out, meta = st.apply_to_prediction(
        _mk_prediction(), period=1, last_tail=0, config=_cfg(), models_dir=tmp_path
    )
    assert meta["applied"] is False and meta["reason"].startswith("error:")
    assert "sum_tail_constraint" not in out["wan"]


def test_apply_counts_changed_positions(tmp_path, monkeypatch):
    st.save_model(_signal_model(), tmp_path)
    # 强制重加权把各位置压成「9 独占」，top8 必然重排 → 覆盖 changed 计数分支
    sharp = {p: [0.0] * 9 + [1.0] for p in POSITIONS}
    monkeypatch.setattr(st, "reweight_positions", lambda *a, **k: sharp)
    out, meta = st.apply_to_prediction(
        _mk_prediction(), period=1, last_tail=0, config=_cfg(), models_dir=tmp_path
    )
    assert meta["applied"] is True
    assert meta["positions_changed"] >= 1
    assert out["wan"]["top_k"][0] == 9


def test_record_prediction_to_ledger_guards(monkeypatch):
    assert st.record_prediction_to_ledger(2027001, None) is False
    assert st.record_prediction_to_ledger(2027001, {"tail_probs": [0.1] * 5}) is False
    from src.core.learning import counterfactual_ledger as cl

    monkeypatch.setattr(
        cl, "record_sum_tail_prediction", lambda **k: (_ for _ in ()).throw(ValueError("x"))
    )
    assert st.record_prediction_to_ledger(2027001, {"tail_probs": [0.1] * 10}) is False


def test_model_path_default_points_to_production():
    assert st.model_path() == st._MODEL_PATH


def _write_csv(path, rows):
    path.write_text(
        "period,wan,qian,bai,shi,ge\n"
        + "\n".join(",".join(str(v) for v in r) for r in rows)
        + "\n",
        encoding="utf-8",
    )


def test_fit_and_save_from_csv_success(tmp_path):
    csv = tmp_path / "pl5.csv"
    _write_csv(csv, [[2027001 + i, i % 10, 0, 0, 0, 0] for i in range(8)])
    model = st.fit_and_save_from_csv(csv, models_dir=tmp_path / "models")
    assert isinstance(model, dict)
    assert (tmp_path / "models" / "sum_tail" / "model.json").exists()


def test_last_tail_from_csv_success(monkeypatch, tmp_path):
    csv = tmp_path / "pl5.csv"
    _write_csv(csv, [[2027001, 1, 2, 3, 4, 5]])  # 和尾 15%10=5
    monkeypatch.setattr(st, "_CSV_PATH", csv)
    assert st._last_tail_from_csv() == 5


def test_apply_swallows_csv_tail_lookup_error(tmp_path, monkeypatch):
    st.save_model(_signal_model(), tmp_path)
    monkeypatch.setattr(
        st, "_last_tail_from_csv", lambda: (_ for _ in ()).throw(ValueError("bad csv"))
    )
    _, meta = st.apply_to_prediction(
        _mk_prediction(), period=1, last_tail=None, config=_cfg(), models_dir=tmp_path
    )
    assert meta["last_tail"] == 0  # 取和尾异常 ⇒ 回退 model.last_tail，不抛
