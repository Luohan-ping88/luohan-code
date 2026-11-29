"""回归锁：融合管道快照落盘（可审计性）+ 预测质量度量口径。

背景（2026-10-20 实测）：
  用 `raw_model_scores.jsonl` + `weights_used` 复现归档 `fused_probs`，270 条中仅
  60 条（22.2%）偏差 <2e-5，最大 1.32e-01 ⇒ 反饥饿之后还有三层改写
  （top3_gap 二次温度 / SWB 后验混合 / 人工校正）从未落盘，导致事后归因只能反推。
  故新增 `_persist_fusion_trace` 逐层快照。本锁固定四件事：

  c1  period=None ⇒ 不落盘（回测循环/无期号推理保持零副作用）
  c2  非 10 维向量必须被跳过且不抛错（脏数据不得污染台账）
  c3  正常写入的 JSONL 字段/取值正确，且各阶段和为 1（consistency 例外）
  c4  **不改预测产物**：`pos_result` 不得新增 fusion_trace 键（防归档膨胀/schema 漂移）
  c5  落盘失败必须静默（只 WARNING），绝不打断预测
  c6  度量口径冻结：均匀分布的 Brier=0.09、LogLoss=log10、名次=5.5、卡方≈0
  c7  `build_samples` 对缺 fused_probs 的归档仍出 hit、fused_probs=None
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _load_script(name: str, rel: str):
    path = os.path.join(ROOT, rel)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PQ = _load_script("pq_audit_lock", os.path.join("scripts", "prediction_quality_audit.py"))
EP = _load_script("ep_lock", os.path.join("src", "core", "models", "enhanced_predictor.py"))


# ─────────────────────── c1: period=None 不落盘 ───────────────────────


def test_c1_none_period_is_noop(tmp_path, monkeypatch):
    target = tmp_path / "fusion_trace.jsonl"
    monkeypatch.setattr(EP, "_FUSION_TRACE_PATH", target)
    EP._persist_fusion_trace(None, "wan", {"p_fused": [0.1] * 10})
    assert not target.exists(), "period=None 时不应创建文件（回测/无期号路径必须零副作用）"


# ─────────────────────── c2: 脏数据跳过 ───────────────────────


def test_c2_bad_vectors_are_skipped(tmp_path, monkeypatch):
    target = tmp_path / "fusion_trace.jsonl"
    monkeypatch.setattr(EP, "_FUSION_TRACE_PATH", target)
    EP._persist_fusion_trace(
        2026279,
        "wan",
        {
            "p_fused": [0.1] * 9,          # 维度错
            "p_scaled": None,               # 显式 None
            "p_final": ["x"] * 10,          # 不可转 float
            "temperature": 1.9,
        },
    )
    assert target.exists()
    rec = json.loads(target.read_text(encoding="utf-8").strip())
    for key in ("p_fused", "p_scaled", "p_final"):
        assert key not in rec, f"{key} 应被跳过（脏数据不得进台账）"
    assert rec["period"] == 2026279 and rec["position"] == "wan"
    assert rec["temperature"] == pytest.approx(1.9)


# ─────────────────────── c3: 正常写盘格式 ───────────────────────


def test_c3_roundtrip_schema(tmp_path, monkeypatch):
    target = tmp_path / "fusion_trace.jsonl"
    monkeypatch.setattr(EP, "_FUSION_TRACE_PATH", target)
    vec = [0.1] * 10
    trace = {st: vec for st in EP._FUSION_TRACE_STAGES}
    trace.update(
        {
            "temperature": 1.98,
            "mix_weights": {"fused": 0.65, "voted": 0.25, "consistency": 0.10},
            "spread_cond": False,
            "floor_applied": True,
            "weights_used": {"stacking": 0.3},
            "strategy_weights": False,
        }
    )
    EP._persist_fusion_trace(2026279, "ge", trace)
    rec = json.loads(target.read_text(encoding="utf-8").strip())

    assert set(EP._FUSION_TRACE_STAGES).issubset(rec.keys())
    for st in EP._FUSION_TRACE_STAGES:
        assert len(rec[st]) == 10
        assert sum(rec[st]) == pytest.approx(1.0)
    assert rec["mix_weights"]["consistency"] == pytest.approx(0.10)
    assert rec["floor_applied"] is True and rec["spread_cond"] is False


def test_c3b_appends_not_overwrites(tmp_path, monkeypatch):
    target = tmp_path / "fusion_trace.jsonl"
    monkeypatch.setattr(EP, "_FUSION_TRACE_PATH", target)
    for i in range(3):
        EP._persist_fusion_trace(2026279, "wan", {"p_fused": [0.1] * 10})
    assert len(target.read_text(encoding="utf-8").strip().split("\n")) == 3


# ─────────────────────── c4: 不改预测产物 ───────────────────────


def test_c4_pos_result_schema_untouched():
    """快照必须走独立文件，不得往 pos_result 塞数组（否则归档/邮件全线膨胀）。"""
    with open(os.path.join(ROOT, "src", "core", "models", "enhanced_predictor.py"), encoding="utf-8") as fh:
        src = fh.read()
    assert 'pos_result["fusion_trace"]' not in src, "禁止把快照塞进 pos_result"
    assert "pos_result['fusion_trace']" not in src
    # 快照只在 _persist_fusion_trace 调用点出现一次
    assert src.count("_persist_fusion_trace(") >= 2  # 定义 + 调用


def test_c4b_snapshot_is_pure_copy():
    """所有 _snap_* 必须是 .copy() 赋值，绝不允许把快照写回 p_final。"""
    with open(os.path.join(ROOT, "src", "core", "models", "enhanced_predictor.py"), encoding="utf-8") as fh:
        lines = fh.readlines()
    snaps = [ln.strip() for ln in lines if ln.strip().startswith("_snap_")]
    assert snaps, "未找到快照赋值（代码结构与预期不符）"
    for ln in snaps:
        assert ".copy()" in ln, f"快照未 copy（可能被后续改写污染）: {ln}"
        assert "p_final =" not in ln.split("=")[0], f"快照赋值不得覆盖 p_final: {ln}"


# ─────────────────────── c5: 落盘失败静默 ───────────────────────


def test_c5_write_failure_is_silent(tmp_path, monkeypatch):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")  # 占位文件，mkdir 必然失败
    monkeypatch.setattr(EP, "_FUSION_TRACE_PATH", blocker / "sub" / "fusion_trace.jsonl")
    EP._persist_fusion_trace(2026279, "wan", {"p_fused": [0.1] * 10})  # 不得抛异常


# ─────────────────────── c6: 度量口径冻结 ───────────────────────


def test_c6_uniform_baselines_are_exact():
    p = np.full(10, 0.1)
    for a in range(10):
        assert PQ.brier(p, a) == pytest.approx(0.09, abs=1e-12)
        assert PQ.logloss(p, a) == pytest.approx(math.log(10), abs=1e-12)
        assert PQ.rank_of_actual(p, a) == 1  # 全平秩 ⇒ 严格大于计数为 0
        assert PQ.norm_entropy(p) == pytest.approx(1.0, abs=1e-12)
        assert PQ.ece(p, a) == pytest.approx(0.0, abs=1e-12)


def test_c6b_rank_matches_argsort_convention():
    p = np.array([0.05, 0.05, 0.30, 0.10, 0.10, 0.10, 0.10, 0.10, 0.05, 0.05])
    assert PQ.rank_of_actual(p, 2) == 1
    assert PQ.rank_of_actual(p, 3) == 2  # 3/4/5/6/7 同值平秩，按严格大于计数
    assert PQ.rank_of_actual(p, 0) == 7  # 0.30 + 五个 0.10 均严格大于 0.05


def test_c6c_chi2_uniform_is_zero_on_flat_counts():
    chi2, p = PQ._chi2_uniform([10] * 10)
    assert chi2 == pytest.approx(0.0, abs=1e-12)
    assert p == pytest.approx(1.0, abs=1e-6)


def test_c6d_temperature_contract():
    """生产温度：熵=1(纯均匀) ⇒ T=2.0；熵=0(独热) ⇒ T=0.5；夹在 [0.5,2.0]。"""
    assert PQ.config_temperature(np.full(10, 0.1)) == pytest.approx(2.0, abs=1e-6)
    onehot = np.zeros(10)
    onehot[0] = 1.0
    assert PQ.config_temperature(onehot) == pytest.approx(0.5, abs=1e-6)


# ─────────────────────── c7: build_samples 容错 ───────────────────────


def test_c7_build_samples_tolerates_missing_fused_probs():
    archive = {
        "2026278": {
            "actual": {"wan": 5, "qian": 8, "bai": 3, "shi": 8, "ge": 3},
            "predictions": {
                "wan": {"top_k": [2, 4, 1, 3, 0, 8, 9, 7]},  # 无 fused_probs
            },
        }
    }
    samples = PQ.build_samples(archive)
    assert len(samples) == 1
    s = samples[0]
    assert s["fused_probs"] is None
    assert s["hit"][8] == 0  # actual=5 不在 [2,4,1,3,0,8,9,7] 内
    assert s["hit"][5] == 0


# ─────────────── c8–c11: 样本量门槛与「分解式」口径（2026-10-20 客户指正后固化） ───────────────
def _mk_samples(n_period: int, vec=None):
    base = list(vec) if vec else [0.1] * 10
    out = []
    for i in range(n_period):
        per = str(2027000 + i)
        for pos in ("wan", "qian", "bai", "shi", "ge"):
            out.append(
                {
                    "period": per,
                    "position": pos,
                    "actual": i % 10,
                    "top_k": list(range(8)),
                    "fused_probs": base,
                    "weights_used": {},
                    "hit": {3: 1, 5: 1, 8: 1},
                }
            )
    return out


def test_c8_min_periods_threshold_is_100():
    """⛔ 门槛冻结：低于 100 期不得对校准方向下结论（客户 2026-10-20 指正）。"""
    assert PQ.MIN_PERIODS_FOR_VERDICT == 100


def test_c9_brier_decomposition_reconciles():
    """ΔBrier 必须精确等于「锐化项 + 信息项」（Brier ≡ (Σp²+1−2p_act)/10）。"""
    vec = [0.12, 0.12, 0.12, 0.10, 0.10, 0.10, 0.10, 0.10, 0.07, 0.07]
    cal = PQ.audit_calibration(_mk_samples(10, vec))
    d = cal["decomposition"]
    assert d["reconciles"] is True
    assert abs(d["sharpen_term"] + d["info_term"] - d["total_delta"]) < 1e-9
    assert d["sharpen_term"] > 0, "给定分布 Σp²>0.1 ⇒ 锐化项必须为正"


def test_c10_independent_unit_is_period_not_position():
    """同期 5 位不是 5 个独立重复：n_period 必须按期计数。"""
    cal = PQ.audit_calibration(_mk_samples(10))
    assert cal["n_pos"] == 50
    assert cal["n_period"] == 10
    assert cal["period_level"]["brier"]["n_period"] == 10


def test_c11_insufficient_sample_refuses_direction():
    """55 期（<100）必须判 INSUFFICIENT_SAMPLE，禁止输出方向性结论。"""
    cal = PQ.audit_calibration(_mk_samples(55))
    assert cal["verdict"] == "INSUFFICIENT_SAMPLE"


def test_c11b_enough_periods_switches_verdict():
    cal = PQ.audit_calibration(_mk_samples(120))
    assert cal["verdict"] in ("DETECTABLE", "NOT_DETECTABLE")


def test_c11c_mde_present_when_variance_nonzero():
    vec = [0.12, 0.12, 0.12, 0.10, 0.10, 0.10, 0.10, 0.10, 0.07, 0.07]
    cal = PQ.audit_calibration(_mk_samples(20, vec))
    mde = cal["period_level"]["brier"]["mde"]
    assert mde is not None and mde > 0, "有方差时必须给出最小可检测效应"


# ─────────────── c12–c14: 序贯检验（SPRT + 贝叶斯因子）口径 ───────────────
def _mk_seq_samples(n_period: int, q_center: float, noise: float = 0.009, seed: int = 7):
    """构造「每期 p_actual ≈ q_center ± noise」的样本（actual 逐期轮换 0–9）。

    扰动去均值 ⇒ 期内 5 位共用同一 q_i，**期均 p_actual 精确等于 q_center**，
    使 SPRT/BF 的行为可预期（否则随机漂移会让断言不稳定）。
    """
    rng = np.random.default_rng(seed)
    d = rng.normal(0, noise, n_period)
    d = d - d.mean()
    out = []
    for i in range(n_period):
        per = str(2028000 + i)
        q = float(np.clip(q_center + d[i], 0.02, 0.6))
        for j, pos in enumerate(("wan", "qian", "bai", "shi", "ge")):
            a = (i + j) % 10
            vec = [(1.0 - q) / 9.0] * 10
            vec[a] = q
            out.append(
                {
                    "period": per,
                    "position": pos,
                    "actual": a,
                    "top_k": list(range(8)),
                    "fused_probs": vec,
                    "weights_used": {},
                    "hit": {3: 1, 5: 1, 8: 1},
                }
            )
    return out


def test_c12_sprt_bounds_match_alpha_beta():
    A = math.log((1 - PQ.SPRT_BETA) / PQ.SPRT_ALPHA)
    B = math.log(PQ.SPRT_BETA / (1 - PQ.SPRT_ALPHA))
    sq = PQ.audit_sequential(_mk_seq_samples(60, 0.10))
    g = sq["grid"][0]
    assert g["bound_upper"] == pytest.approx(A)
    assert g["bound_lower"] == pytest.approx(B)
    assert A > 0 > B


def test_c13_sprt_concludes_no_information():
    """真实 p_actual≈0.10 时，SPRT 必须能判出「无信息」（这正是固定样本检验做不到的）。"""
    sq = PQ.audit_sequential(_mk_seq_samples(60, 0.100))
    verdicts = {g["verdict"] for g in sq["grid"]}
    assert "NO_INFORMATION" in verdicts, f"应至少有一档 H1 触下界，实得 {verdicts}"
    bf = sq["bayes_factor_10"]["0.02"]
    assert bf is not None and bf < 1 / 3, f"BF10 应支持 H0（<1/3），实得 {bf}"


def test_c14_sprt_detects_information():
    """真实 p_actual≈0.14 时，SPRT 必须触上界（避免只会判"无信息"的单向缺陷）。"""
    sq = PQ.audit_sequential(_mk_seq_samples(60, 0.140))
    verdicts = {g["verdict"] for g in sq["grid"]}
    assert "INFORMATION_DETECTED" in verdicts, f"应有档位触上界，实得 {verdicts}"
    bf = sq["bayes_factor_10"]["0.02"]
    assert bf is not None and bf > 3, f"BF10 应支持 H1（>3），实得 {bf}"


# ─────────────── c15–c17: 信息哨兵 + 交付口径（覆盖说明） ───────────────
def _mk_archive(n_period: int, q_center: float, noise: float = 0.009, seed: int = 11):
    """构造替身归档：{期号: {actual, predictions}}，供哨兵端到端跑。"""
    rng = np.random.default_rng(seed)
    d = rng.normal(0, noise, n_period)
    d = d - d.mean()
    arc = {}
    for i in range(n_period):
        per = str(2029000 + i)
        q = float(np.clip(q_center + d[i], 0.02, 0.6))
        actual, preds = {}, {}
        for j, pos in enumerate(("wan", "qian", "bai", "shi", "ge")):
            a = (i + j) % 10
            vec = [(1.0 - q) / 9.0] * 10
            vec[a] = q
            actual[pos] = a
            preds[pos] = {"actual": a, "top_k": list(range(8)), "fused_probs": vec}
        arc[per] = {"actual": actual, "predictions": preds, "reconciled": True}
    return arc


def _sentinel_module():
    return _load_script("sentinel_lock", os.path.join("scripts", "information_sentinel.py"))


def test_c15_sentinel_reports_no_signal(tmp_path):
    """真实无信息 ⇒ exit 0（不告警），且 JSON 落盘含 NO_INFORMATION。"""
    import json as _json

    sent = _sentinel_module()
    arc_path = tmp_path / "arc.json"
    arc_path.write_text(_json.dumps(_mk_archive(60, 0.100)), encoding="utf-8")
    out = tmp_path / "sentinel.json"
    rc = sent.main(
        ["--archive", str(arc_path), "--json-out", str(out), "--no-history", "--quiet"]
    )
    assert rc == 0, f"无信息不应告警，实得 exit={rc}"
    data = _json.loads(out.read_text(encoding="utf-8"))
    assert data["alert"] is False
    assert any(g["verdict"] == "NO_INFORMATION" for g in data["overall"])


def test_c16_sentinel_alerts_on_signal(tmp_path):
    """真实有信息（p_actual≈0.14）⇒ exit 2 并给出 alert_reason。"""
    import json as _json

    sent = _sentinel_module()
    arc_path = tmp_path / "arc.json"
    arc_path.write_text(_json.dumps(_mk_archive(60, 0.140)), encoding="utf-8")
    out = tmp_path / "sentinel.json"
    rc = sent.main(
        ["--archive", str(arc_path), "--json-out", str(out), "--no-history", "--quiet"]
    )
    assert rc == 2, f"有信息必须告警（exit 2），实得 exit={rc}"
    data = _json.loads(out.read_text(encoding="utf-8"))
    assert data["alert"] is True and data["alert_reason"]


def test_c16b_sentinel_exit_3_on_thin_data(tmp_path):
    import json as _json

    sent = _sentinel_module()
    arc_path = tmp_path / "arc.json"
    arc_path.write_text(_json.dumps(_mk_archive(3, 0.100)), encoding="utf-8")
    rc = sent.main(["--archive", str(arc_path), "--json-out", str(tmp_path / "o.json"),
                    "--no-history", "--quiet"])
    assert rc == 3


def test_c17_coverage_note_is_wired_and_switchable():
    """交付口径：覆盖说明必须存在、可开关、且数值正确（0.8 / 32.77%）。"""
    path = os.path.join(ROOT, "src", "app", "analyze_and_send.py")
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    assert "PL5_COVERAGE_NOTE" in src, "缺少关闭开关（应可用环境变量关掉该段落）"
    assert "覆盖保证说明" in src
    assert "32.77" in src, "五位全中概率应为 0.8^5 = 32.77%"
    assert "8/10" in src
    # 必须走已修复的注入函数（N-4：不得追加到 </html> 之后）
    assert "_inject_section_before_close(" in src


def test_c17b_inject_keeps_body_closed():
    from src.app.analyze_and_send import _inject_section_before_close

    html = "<html><body><p>x</p></body></html>"
    out = _inject_section_before_close(html, "<section>note</section>")
    assert out.index("<section>note</section>") < out.index("</body>")
    assert out.rstrip().endswith("</html>")


# ─────────────── c18–c20: O-99 影子对照（consistency 归一化） ───────────────
def _mk_shadow_pair(period: str, pos: str, actual: int, sharp=0.20, flat=0.11):
    """构造一期的 trace：p_after_mix（尖）与 p_after_mix_norm（平）。"""
    def _vec(top_p):
        v = [(1.0 - top_p) / 9.0] * 10
        v[actual] = top_p
        return v

    trace_rec = {
        "period": int(period),
        "position": pos,
        "consistency": [0.55] * 10,          # 秩加权计数，sum=5.5（不是概率分布）
        "mix_weights": {"fused": 0.65, "voted": 0.25, "consistency": 0.10},
        "p_after_mix": _vec(sharp),
        "p_after_mix_norm": _vec(flat),
        "p_final": _vec(sharp),
    }
    sample = {
        "period": period,
        "position": pos,
        "actual": actual,
        "top_k": list(range(8)),
        "fused_probs": _vec(sharp),
        "weights_used": {},
        "hit": {3: 1, 5: 1, 8: 1},
    }
    return sample, trace_rec


def test_c18_fusion_stages_include_shadow_field():
    """影子字段必须在落盘白名单里，否则整条对照链路静默失效。"""
    assert "p_after_mix_norm" in EP._FUSION_TRACE_STAGES
    assert "p_after_mix" in EP._FUSION_TRACE_STAGES


def test_c19_shadow_norm_lowers_entropy_gap_and_restores_weights():
    samples, trace = [], {}
    for i, per in enumerate(("2030001", "2030002", "2030003")):
        for j, pos in enumerate(("wan", "qian", "bai", "shi", "ge")):
            s, t = _mk_shadow_pair(per, pos, (i + j) % 10)
            samples.append(s)
            trace[(per, pos)] = t

    res = PQ.audit_shadow_normalization(trace, samples)
    assert res["n"] == 15 and res["n_period"] == 3
    # 归一化后熵必须更高（向 1 靠拢）—— 代数必然
    assert res["norm_entropy"]["norm"] > res["norm_entropy"]["prod"]
    # 有效权重：生产式 consistency ≈37.9%，归一化后 ≈10%
    assert res["effective_weight_prod"]["consistency"] == pytest.approx(0.3793, abs=1e-3)
    assert res["effective_weight_norm"]["consistency"] == pytest.approx(0.10, abs=1e-6)
    # 期数不足 ⇒ Brier 方向必须拒绝判定
    assert res["brier"]["verdict"] == "INSUFFICIENT_SAMPLE"


def test_c20_shadow_norm_empty_when_no_trace():
    samples, _ = _mk_shadow_pair("2030001", "wan", 3)
    assert PQ.audit_shadow_normalization({}, [samples]) == {"n": 0}
