"""数学理论阶段（MTP）引擎契约。

锁定四件事：
  1. 配置边界：budget_min 必须夹到 [60,120]（客户要求「1–2 小时内收口」）；
  2. 数学正确性：TV 有限样本界单调、和分布精确 PMF 归一且对称；
  3. 证据链完整性：每条结论带 seed / data_sha256 / 复现命令，directive schema 合法，
     旋钮只在白名单内且有界；
  4. 降级路径：历史不足 / 数据缺失 / 超时 / 内部异常 → status=degraded|timeout、
     knobs 为空、绝不抛异常（不阻断日循环）。

所有用例只在 tmp_path 下落盘，不触碰生产 logs/ 与 models/。
"""

from __future__ import annotations

import json
import time

import numpy as np
import pytest

from src.core.research import math_theory_lab as lab
from src.core.research.math_theory_lab import (
    BUDGET_MIN_CEIL,
    BUDGET_MIN_FLOOR,
    MathTheoryLab,
    PhaseConfig,
    load_phase_config,
    run_phase,
    sum_pmf_exact,
    uniform_tv_bound,
)


def _cfg(tmp_path, **over) -> dict:
    base = {
        "enabled": True,
        "budget_min": 60,
        "target_min": 1,
        "n_perm": 60,
        "max_rounds": 1,
        "max_hypotheses": 8,
        "evidence_dir": str(tmp_path / "ev"),
        "directive_path": str(tmp_path / "directive.json"),
    }
    base.update(over)
    return base


def _iid_digits(n: int = 400, seed: int = 7) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    return np.arange(2000001, 2000001 + n), rng.integers(0, 10, size=(n, 5))


class TestConfigBounds:
    def test_budget_is_clamped_to_1_2_hours(self):
        assert load_phase_config({"budget_min": 5}).budget_min == BUDGET_MIN_FLOOR
        assert load_phase_config({"budget_min": 500}).budget_min == BUDGET_MIN_CEIL
        assert load_phase_config({"budget_min": 90}).budget_min == 90

    def test_target_never_exceeds_budget(self):
        cfg = load_phase_config({"budget_min": 60, "target_min": 120})
        assert cfg.target_min <= cfg.budget_min

    def test_start_time_defaults_to_2300(self):
        assert load_phase_config({}).start_time == "23:00"
        assert load_phase_config({"start_time": "23:00"}).start_time == "23:00"

    def test_bad_values_fall_back(self):
        cfg = load_phase_config({"budget_min": "abc", "n_perm": None, "seed": "x"})
        assert cfg.budget_min == PhaseConfig().budget_min
        assert cfg.n_perm == PhaseConfig().n_perm
        assert cfg.seed == PhaseConfig().seed


class TestMath:
    def test_tv_bound_decreases_with_sample_size(self):
        assert uniform_tv_bound(100) > uniform_tv_bound(1000) > uniform_tv_bound(5000)

    def test_sum_pmf_is_normalized_and_symmetric(self):
        pmf = sum_pmf_exact()
        assert pmf.size == 46
        assert abs(float(pmf.sum()) - 1.0) < 1e-12
        assert np.allclose(pmf, pmf[::-1], atol=1e-15)


class TestEvidenceChain:
    @pytest.fixture()
    def session(self, tmp_path):
        periods, digits = _iid_digits()
        return run_phase(_cfg(tmp_path), periods=periods, digits=digits)

    def test_status_ok_and_claims_present(self, session):
        assert session["status"] == "ok"
        assert session["summary"]["n_claims"] >= 6
        assert session["elapsed_sec"] >= 0

    def test_every_claim_is_reproducible(self, session):
        required = {"id", "title", "kind", "status", "seed", "data_sha256", "reproduce"}
        for claim in session["claims"]:
            assert required <= set(claim), f"{claim.get('id')} 缺少证据字段"
            assert claim["seed"] == 20261215
            assert claim["data_sha256"]

    def test_directive_schema_and_artifact(self, session, tmp_path):
        d = json.loads((tmp_path / "directive.json").read_text(encoding="utf-8"))
        assert d["schema"] == "pl5.math_theory_directive/1.0"
        assert d["status"] == "ok"
        assert d["cycle_date"] == session["cycle_date"]
        assert d["evidence_sha256"] == session["evidence_sha256"]
        # 证据链追加台账必须落盘
        chain = (tmp_path / "ev" / "evidence_chain.jsonl").read_text(encoding="utf-8")
        assert '"evidence_sha256"' in chain

    def test_knobs_are_whitelisted_and_bounded(self, session):
        knobs = session["knobs"]
        if not knobs:
            pytest.skip("本轮无可用旋钮（i.i.d. 数据下的正常留白）")
        training = knobs.get("training") or {}
        if "feature_selection_method" in training:
            assert training["feature_selection_method"] in {"model", "rfe"}
        pred = knobs.get("prediction") or {}
        if "probability_shrinkage_alpha" in pred:
            assert 0.05 <= float(pred["probability_shrinkage_alpha"]) <= 0.20
        if "digit_bias_strength" in pred:
            assert 0.0 <= float(pred["digit_bias_strength"]) <= 0.50


class TestDegradation:
    def test_insufficient_history_degrades_without_raising(self, tmp_path):
        periods, digits = _iid_digits(n=30)
        s = run_phase(_cfg(tmp_path, min_history_periods=200), periods=periods, digits=digits)
        assert s["status"] == "degraded"
        assert s["knobs"] == {}
        assert s["directive"]["knobs"] == {}

    def test_missing_data_file_degrades(self, tmp_path):
        s = run_phase(_cfg(tmp_path, data_path=str(tmp_path / "nope.txt")))
        assert s["status"] == "degraded"
        assert s["knobs"] == {}

    def test_timeout_clears_knobs(self, tmp_path):
        periods, digits = _iid_digits()
        cfg = load_phase_config(_cfg(tmp_path))
        engine = MathTheoryLab(cfg, periods=periods, digits=digits)
        engine._deadline = time.monotonic() - 1.0  # 强制超时（模拟预算用尽）
        engine._target = engine._deadline
        session = engine.run()
        assert session["status"] == "timeout"
        assert session["knobs"] == {}
        assert session["directive"]["knobs"] == {}
        assert all(c["status"] == "DEFERRED" for c in session["claims"])

    def test_internal_exception_is_isolated(self, tmp_path, monkeypatch):
        def boom(*_a, **_k):
            raise RuntimeError("模拟数学阶段崩溃")

        monkeypatch.setattr(lab, "MathTheoryLab", boom)
        s = run_phase(_cfg(tmp_path))
        assert s["status"] == "degraded"
        assert s["knobs"] == {}
        assert "模拟数学阶段崩溃" in str(s["degraded_reason"])

    def test_disabled_writes_status_only(self, tmp_path):
        """enabled=false：仍落一份 status=disabled 的会话（供注册表巡检/运维判定），
        但绝不产出任何旋钮。"""
        s = run_phase(_cfg(tmp_path, enabled=False))
        assert s["status"] == "disabled"
        assert s["knobs"] == {}
        d = json.loads((tmp_path / "directive.json").read_text(encoding="utf-8"))
        assert d["status"] == "disabled"
        assert d["knobs"] == {}

    def test_single_claim_failure_does_not_abort_phase(self, tmp_path, monkeypatch):
        def boom(self):
            raise ValueError("单条命题崩溃")

        monkeypatch.setattr(MathTheoryLab, "_claim_sum_symmetry", boom)
        periods, digits = _iid_digits()
        s = run_phase(_cfg(tmp_path), periods=periods, digits=digits)
        assert s["status"] == "ok"
        statuses = {c["id"]: c["status"] for c in s["claims"]}
        assert statuses["MT-03"] == "ERROR"
        assert statuses["MT-01"] != "ERROR"


class TestEvidenceDrivenKnobs:
    def test_drift_window_produces_bounded_prediction_knob(self, tmp_path):
        """注入窗口内数字边际漂移：MT-02 应出现反例，且旋钮只降不升。"""
        n = 400
        rng = np.random.default_rng(3)
        digits = rng.integers(0, 10, size=(n, 5))
        digits[-300:] = 0  # 最近 300 期全 0：TV 必然越过有限样本界
        periods = np.arange(2000001, 2000001 + n)
        s = run_phase(_cfg(tmp_path, n_perm=80), periods=periods, digits=digits)
        verdicts = {c["id"]: c["status"] for c in s["claims"]}
        assert verdicts["MT-02"] == "REFUTED"
        strength = (s["knobs"].get("prediction") or {}).get("digit_bias_strength")
        assert strength is not None and 0.0 <= float(strength) <= 0.50

    def test_training_knob_requires_two_cycle_hysteresis(self, tmp_path):
        """首夜只记录建议（不落 knob），次夜同建议才落 —— 防单夜噪声来回翻转。"""
        n = 400
        rng = np.random.default_rng(11)
        digits = rng.integers(0, 10, size=(n, 5))
        periods = np.arange(2000001, 2000001 + n)
        cfg = _cfg(tmp_path, n_perm=60)

        # 第 1 夜：无历史 directive → 不允许改训练
        s1 = run_phase(cfg, periods=periods, digits=digits)
        assert "training" not in (s1["knobs"] or {})
        verdicts = {c["id"]: c["status"] for c in s1["claims"]}
        suggested = (
            "rfe"
            if verdicts.get("MT-04") == "DEPENDENCE_DETECTED"
            or verdicts.get("MT-05") == "ORDER1_DETECTED"
            else "model"
        )

        # 伪造「上一夜已给出同一建议」→ 第 2 夜应落 knob（证据一致 ⇒ 迟滞放行）
        prev = json.loads((tmp_path / "directive.json").read_text(encoding="utf-8"))
        prev["knobs"] = {"training": {"feature_selection_method": suggested}}
        (tmp_path / "directive.json").write_text(
            json.dumps(prev, ensure_ascii=False), encoding="utf-8"
        )
        s2 = run_phase(cfg, periods=periods, digits=digits)
        v2 = {c["id"]: c["status"] for c in s2["claims"]}
        assert v2 == verdicts  # 同 seed/同数据 ⇒ 判定可复现
        got = (s2["knobs"].get("training") or {}).get("feature_selection_method")
        assert got == suggested
