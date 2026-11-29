"""[检测架构 v1] 预注册 / BH 家族 / MDE / 状态机 —— 只读层的骨架测试。

锁定的不变量：
1. 只有 `pre_registered=True` 的检测器进入 BH 家族，才可能成为 CANDIDATE；
2. 事后发现（EXPLORATORY）永不可升级；
3. 状态机：连续显著累加、断一轮即清零、满 CONFIRM_STREAK 才 CONFIRM_ELIGIBLE；
4. 单路检测器抛异常 → 降级 INSUFFICIENT，不炸整轮。
"""

from __future__ import annotations

from src.core.detection import framework as fw


def test_registry_unique_and_family_size():
    ids = [s.id for s in fw.REGISTRY]
    assert len(ids) == len(set(ids))
    assert sum(1 for s in fw.REGISTRY if s.pre_registered) == 3
    for s in fw.REGISTRY:
        assert s.hypothesis and s.statistic and s.null_model and s.min_periods > 0


def test_bh_only_within_pre_registered_family():
    a = fw.DetectorResult("a", "L1", 1000, 1.0, 0.001, 1.0, 1.0, None, "PENDING", True)
    b = fw.DetectorResult("b", "L1", 1000, 1.0, 0.400, 1.0, 1.0, None, "PENDING", True)
    c = fw.DetectorResult("c", "ref", 1000, 1.0, 0.0001, 1.0, 1.0, None, "PENDING", False)
    fw._assign_verdicts([a, b, c])

    assert a.q_bh is not None and a.q_bh < 0.05
    assert a.verdict == "CANDIDATE"
    assert b.verdict == "NO_SIGNAL"
    # 事后发现的显著项只能是 EXPLORATORY，绝不 CANDIDATE
    assert c.verdict == "EXPLORATORY"
    assert c.q_bh is None


def test_exploratory_nonsignificant_is_no_signal():
    c = fw.DetectorResult("c", "ref", 1000, 0.5, 0.30, 1.0, 1.0, None, "PENDING", False)
    fw._assign_verdicts([c])
    assert c.verdict == "NO_SIGNAL"


def test_insufficient_never_enters_family():
    a = fw.DetectorResult("a", "L1", 0, None, None, None, None, None, "INSUFFICIENT", True)
    b = fw.DetectorResult("b", "L1", 1000, 1.0, 0.001, 1.0, 1.0, None, "PENDING", True)
    fw._assign_verdicts([a, b])
    assert a.verdict == "INSUFFICIENT"
    assert b.verdict == "CANDIDATE"      # 家族里只剩 1 个，BH 等于本身


def _res(spec_id: str, verdict: str, prereg: bool = True) -> fw.DetectorResult:
    return fw.DetectorResult(spec_id, "L1", 1000, 1.0, 0.001 if verdict == "CANDIDATE" else 0.5,
                             1.0, 1.0, None, verdict, prereg)


def test_state_machine_streak_and_reset():
    state = {"schema": "x", "detectors": {}}
    fw._update_state([_res("a", "CANDIDATE")], state)
    assert state["detectors"]["a"]["consecutive_significant"] == 1
    assert state["detectors"]["a"]["status"] == "CANDIDATE_TRACKING"

    fw._update_state([_res("a", "CANDIDATE")], state)
    assert state["detectors"]["a"]["consecutive_significant"] == 2

    fw._update_state([_res("a", "NO_SIGNAL")], state)
    assert state["detectors"]["a"]["consecutive_significant"] == 0
    assert state["detectors"]["a"]["status"] == "NO_SIGNAL"


def test_state_machine_confirm_eligible_after_streak():
    state = {"schema": "x", "detectors": {"a": {"status": "SHADOW", "consecutive_significant":
                                                fw.CONFIRM_STREAK - 1,
                                                "first_candidate_at": "t0", "updated_at": None}}}
    fw._update_state([_res("a", "CANDIDATE")], state)
    assert state["detectors"]["a"]["status"] == "CONFIRM_ELIGIBLE"


def test_single_detector_failure_degrades_not_crash(monkeypatch, tmp_path):
    monkeypatch.setattr(fw, "REPORT_PATH", tmp_path / "r.json")
    monkeypatch.setattr(fw, "LEDGER_PATH", tmp_path / "l.jsonl")
    monkeypatch.setattr(fw, "STATE_PATH", tmp_path / "s.json")

    import src.core.adaptive.marginal_shadow as ms

    monkeypatch.setattr(ms, "run", lambda *a, **k: {})

    def _boom(_shadow):
        raise RuntimeError("boom")

    monkeypatch.setattr(fw, "_detect_top8_max", _boom)
    rep = fw.run_sweep()
    v = {d["spec_id"]: d["verdict"] for d in rep["detectors"]}
    assert any(x == "INSUFFICIENT" for x in v.values())
    assert (tmp_path / "r.json").exists() and (tmp_path / "l.jsonl").exists()
