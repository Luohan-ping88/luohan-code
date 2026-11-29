"""OC apply 守卫纵深加固回归锁（ADR-05）——F1 / F2 / F3。

背景（2026-10-16 巡检报告）：
  F1 🟠 `oc_control.apply_promotion` 曾把 `apply_enabled=args.apply` 直接当 effective
     开关，调用方显式传 True 即可**旁路** `OC_APPLY_ENABLED` 最终闸门；
  F2 🟢 `run_oc_apply.py` 用 `assert applied_count == 0` 兜底，`python -O` 会剥离 assert
     ⇒ 零写回校验静默失效（假绿）；
  F3 🟡 `run_oc_apply.py` 两处 `except Exception: pass` ⇒ 巡检产物落盘失败无告警。

本文件锁住三者的修复语义。**只读 + tmp**；不 import monitor.*。
"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.observability import apply_promotion, oc_control  # noqa: E402

LEDGER = Path("logs") / "oc_promotion_ledger.jsonl"


# ─────────────────────────── 公共桩 ───────────────────────────
def _fake_edge_gates(monkeypatch, verdict="EDGE_DETECTED"):
    """把双门换成恒 EDGE 的桩（与 test_observability_center._fake_edge_gates 同形）。"""

    def fake_run_sg(pairs, **kwargs):
        return {"verdict": "EDGE_DETECTED", "fdr_edge": True,
                "perm": {"perm_passed": True, "p_perm": 0.001},
                "coverage": 0.3, "n_periods": 198, "n_cells": 5,
                "flagged_hit_rate": 0.95, "baseline": 0.80,
                "best_cell": {"position": "wan", "threshold": 0.6, "n": 59, "adj_p": 0.001}}

    def fake_adjudicate(backtest):
        return ("EDGE_DETECTED", {"p_perm": 0.001, "n": 100, "n_perm": 2000,
                                 "paired_diff": 0.05, "fdr_q": 0.01})

    monkeypatch.setattr(
        oc_control, "_import_gates",
        lambda: (fake_run_sg, verdict, fake_adjudicate),
    )


_EFFECT = {"pairs": [(1, 0.9, {"0": 1})], "paired_diffs": [1.0, 1.0, 1.0]}


# ─────────────────── L1：F1 API 纵深锁（最高价值）───────────────────
def test_f1_api_depth_global_off_blocks_explicit_true(tmp_path, monkeypatch):
    """显式 apply_enabled=True + 双门恒 EDGE + 全局闸门关 ⇒ 仍不得写回。

    ``double_gate_passed is True`` 是**关键断言**：桩若因耦合变更失效，门退回真跑
    （NO_DATA）也会「不写台账」，仅凭 applied=False 会假绿。
    """
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    # 【2026-11-07 ADR-05 修订】全局开关默认开（客户令打通）；本测试锁「全局关⇒拦截」，
    # 显式置关（与旧默认等价）。canary 改为类型断言（实际值由 env 决定，不再钉 False）。
    assert isinstance(oc_control.OC_APPLY_ENABLED, bool)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", False)
    _fake_edge_gates(monkeypatch)

    res = apply_promotion(actuator="regime", effect_data=_EFFECT,
                          repo_root=repo, apply_enabled=True)

    assert res["double_gate_passed"] is True        # 门本身通过 ⇒ 排除"门没过"的假绿
    assert res["apply_enabled_requested"] is True   # 调用方意图被如实记录（可审计）
    assert res["apply_enabled"] is False            # 被全局闸门收敛
    assert res["applied"] is False
    assert res["blocked_by"] == "OC_APPLY_ENABLED"
    assert not (repo / LEDGER).exists()


def test_f1_global_on_and_explicit_true_writes_ledger(tmp_path, monkeypatch):
    """正对照（防"恒拦"）：全局闸门开 + 显式 True ⇒ 写台账。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    _fake_edge_gates(monkeypatch)

    res = apply_promotion(actuator="regime", effect_data=_EFFECT,
                          repo_root=repo, apply_enabled=True)

    assert res["applied"] is True
    assert res["blocked_by"] is None
    assert (repo / LEDGER).exists()


# ─────────────────── L2：F1 唯一写回点入口硬闸 ───────────────────
def test_f1_write_back_actuator_entry_hard_gate(tmp_path, monkeypatch):
    """`_write_back_actuator` 是全仓唯一写回点，须独立于调用方直查 OC_APPLY_ENABLED。

    刻意**只造 repo、不造 repo/logs**：硬闸若晚于 mkdir，会留下空 logs/ 目录 ⇒ 该断言会红。
    """
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", False)

    rec = oc_control._write_back_actuator("regime", {"passed": True, "actuator": "regime"}, repo)

    assert rec["written"] is False
    assert rec["blocked_by"] == "OC_APPLY_ENABLED"
    assert not (repo / "logs").exists(), "硬闸若晚于 mkdir，会留下空 logs/ 目录"
    assert not (repo / LEDGER).exists()


def test_f1_write_back_actuator_positive_control(tmp_path, monkeypatch):
    """正对照（防"恒拦"）：全局闸门开 ⇒ 写台账且 written=True。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)

    rec = oc_control._write_back_actuator("regime", {"passed": True, "actuator": "regime"}, repo)

    assert rec["written"] is True
    assert (repo / LEDGER).exists()


# ─────────────────── F1 blocked_by 优先级契约 ───────────────────
def test_f1_blocked_by_priority_contract(tmp_path, monkeypatch):
    """契约：A=double_gate > B=anti_conservative > C=OC_APPLY_ENABLED。

    - `:530` 三分支在**生产可能出现的组合**下互斥（仅"双门未过"时口径分歧，取 A）。
    - anti 硬门与全局闸门正交：全局 ON + anti ⇒ blocked_by == "anti_conservative"。
    """
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)

    # A：双门未过（effect_data 空）⇒ double_gate（无论 anti / 全局如何）
    a = apply_promotion(actuator="regime", effect_data={}, repo_root=repo)
    assert a["double_gate_passed"] is False
    assert a["blocked_by"] == "double_gate"

    # B：双门过 + 全局 ON + anti ⇒ anti_conservative（不得写成 OC_APPLY_ENABLED）
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    _fake_edge_gates(monkeypatch)
    b = apply_promotion(actuator="regime", effect_data=_EFFECT, repo_root=repo,
                        apply_enabled=True, anti_conservative=True)
    assert b["double_gate_passed"] is True and b["applied"] is False
    assert b["blocked_by"] == "anti_conservative"

    # C：双门过 + 非 anti + 全局 OFF ⇒ OC_APPLY_ENABLED
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", False)
    c = apply_promotion(actuator="regime", effect_data=_EFFECT, repo_root=repo,
                        apply_enabled=True, anti_conservative=False)
    assert c["double_gate_passed"] is True and c["applied"] is False
    assert c["blocked_by"] == "OC_APPLY_ENABLED"


def test_f1_blocked_by_global_off_and_anti_prefers_anti(tmp_path, monkeypatch):
    """契约补遗：全局 OFF 与 anti 同现时取 `anti_conservative`（更具体的门优先）。

    审计不依赖单一标签——同一 result 内 `apply_enabled=False` +
    `apply_enabled_requested=True` 已显式暴露「全局关 + 有人请求开」。
    """
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    # 【2026-11-07 ADR-05 修订】全局开关默认开（客户令）；本测试锁「全局 OFF 与 anti
    # 同现取 anti（更具体门优先）」，显式置关。canary 改类型断言。
    assert isinstance(oc_control.OC_APPLY_ENABLED, bool)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", False)
    _fake_edge_gates(monkeypatch)

    res = apply_promotion(actuator="regime", effect_data=_EFFECT, repo_root=repo,
                          apply_enabled=True, anti_conservative=True)

    assert res["double_gate_passed"] is True
    assert res["apply_enabled"] is False and res["apply_enabled_requested"] is True
    assert res["applied"] is False
    assert res["blocked_by"] == "anti_conservative"
    assert not (repo / LEDGER).exists()


def test_f1_write_failure_labelled_write_failed(tmp_path, monkeypatch):
    """写回执行层自身抛错（无 blocked_by）⇒ 顶层标签 `write_failed`（可自解释，不用下钻 detail）。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    _fake_edge_gates(monkeypatch)
    monkeypatch.setattr(oc_control, "_write_back_actuator",
                        lambda a, d, r, **kw: {"written": False, "error": "OSError('boom')"})

    res = apply_promotion(actuator="regime", effect_data=_EFFECT, repo_root=repo,
                          apply_enabled=True)

    assert res["double_gate_passed"] is True
    assert res["applied"] is False
    assert res["blocked_by"] == "write_failed"


# ─────────────────── L3：F2 零写回校验 helper ───────────────────
def test_f2_zero_write_violations_helper(tmp_path):
    """纯函数、五态；**不用 assert 实现**（-O 下仍生效）。

    判据基于**字节数**（非仅存在性）⇒ 可捕获「已存在台账被追加」的纵深削弱。
    """
    import scripts.run_oc_apply as probe

    ledger = tmp_path / "logs" / LEDGER.name
    (tmp_path / "logs").mkdir()

    assert probe._zero_write_violations(0, ledger, None) == []          # 干净：无台账、无写回
    assert len(probe._zero_write_violations(3, ledger, None)) == 1      # applied != 0
    ledger.write_text("x\n", encoding="utf-8")
    assert len(probe._zero_write_violations(0, ledger, None)) == 1      # 台账由无变有
    size = ledger.stat().st_size
    assert probe._zero_write_violations(0, ledger, size) == []          # 存在且字节数未变
    ledger.write_text("x\ny\n", encoding="utf-8")
    assert len(probe._zero_write_violations(0, ledger, size)) == 1      # 被追加（字节数增长）
    ledger.unlink()
    assert len(probe._zero_write_violations(0, ledger, size)) == 1      # 被删除


# ─────────────────── L4：F2 端到端（dry-run 全绿）───────────────────
def test_f2_main_dry_run_rc0_no_ledger(tmp_path):
    """`main()` dry-run ⇒ rc=0 且不创建台账。--out 必须指 tmp（否则触 O-8 哨兵）。"""
    import scripts.run_oc_apply as probe

    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    rc = probe.main(["--repo", str(repo), "--out", str(tmp_path / "out")])

    assert rc == 0
    assert not (repo / LEDGER).exists()


def test_f2_applied_nonzero_returns_nonzero_rc(tmp_path, monkeypatch):
    """**F2 的根本锁**：零写回违约时 `main` 以结构化非零 rc 返回（非 assert）。"""
    import scripts.run_oc_apply as probe

    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    monkeypatch.setattr(
        probe, "apply_promotion",
        lambda **k: {"double_gate_passed": True, "apply_enabled": False,
                     "applied": True, "detail": {}},
    )
    rc = probe.main(["--repo", str(repo), "--out", str(tmp_path / "out")])
    assert rc == 2


def test_f2_ledger_created_returns_nonzero_rc(tmp_path, monkeypatch):
    """行为判据②：计数为 0 但台账被本次新建 ⇒ 仍判违约（rc=2）。"""
    import scripts.run_oc_apply as probe

    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    ledger = repo / LEDGER

    real = probe.apply_promotion

    def _sneaky(**k):
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text("{}\n", encoding="utf-8")   # 模拟"绕过计数直接落盘"
        return real(**k)

    monkeypatch.setattr(probe, "apply_promotion", _sneaky)
    rc = probe.main(["--repo", str(repo), "--out", str(tmp_path / "out")])
    assert rc == 2


# ─────────────────── F3：落盘失败不得静默 ───────────────────
def test_f3_flush_failure_not_silent(tmp_path, monkeypatch, capsys):
    """bus.flush() 失败 ⇒ stderr 留痕 + rc=3（可审计面退化不得静默）。"""
    import scripts.run_oc_apply as probe

    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)

    def boom(self):
        raise RuntimeError("flush-boom")

    monkeypatch.setattr(probe.OcBus, "flush", boom)
    rc = probe.main(["--repo", str(repo), "--out", str(tmp_path / "out")])

    err = capsys.readouterr().err
    assert "flush" in err and "flush-boom" in err
    assert rc == 3


def test_f3_report_write_failure_not_silent(tmp_path, capsys):
    """report 写盘失败 ⇒ stderr 留痕 + rc=3。"""
    import scripts.run_oc_apply as probe

    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    out = tmp_path / "out"
    (out / "oc_apply_report.json").mkdir(parents=True)   # 占位成目录 ⇒ write_text 必败

    rc = probe.main(["--repo", str(repo), "--out", str(out)])

    err = capsys.readouterr().err
    assert "oc_apply_report" in err
    assert rc == 3
