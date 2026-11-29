# -*- coding: utf-8 -*-
"""智能决策自动化回归锁（2026-11-08 客户令「一切按照智能决策为主，无需客户拍板」）。

覆盖晋升链自动化后的三条硬边界：
  1. SSL 固化脚本接受 PASS 终态（门过即自动准入），未知 verdict 仍拒绝；
  2. OC sweep 干跑（无 --apply）⇒ 写回通道 4 产物被评估但零生产写回；
  3. 生产真源体检：sweep 模块的真实导入面（apply/resolve 语义未被绕过）。

⛔ 全部在 tmp_path 沙箱 / monkeypatch 内运行，不碰生产 models/ logs/。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ── 1. ssl_bridge_prepare：PASS 自动准入 / 未知 verdict 仍拒绝 ────────────────


def _prep_base() -> dict:
    return {
        "report_version": "1.0.0",
        "generated_at": "2026-11-08T09:00:00",
        "snapshot_sha256": "a" * 64,
        "online_delta_s": 0.0,
        "config_snapshot": {"seed": 1},
    }


@pytest.fixture()
def prep_sandbox(tmp_path, monkeypatch):
    import scripts.ssl_bridge_prepare as prep

    monkeypatch.setattr(prep, "ROOT", tmp_path)
    src = tmp_path / ".tmp" / "rep" / "control_report.json"
    src.parent.mkdir(parents=True)
    return prep, src


def test_prepare_accepts_pass_verdict_auto_admission(prep_sandbox):
    """PASS = SSL 门自动准入终态 ⇒ 无需人工批准即可固化为主链快照。"""
    prep, src = prep_sandbox
    src.write_text(json.dumps({**_prep_base(), "final_verdict": "PASS"}), encoding="utf-8")
    rc = prep.main(["--source", ".tmp/rep/control_report.json",
                    "--out", ".tmp/ssl_bridge/active.json"])
    assert rc == 0
    assert (tmp_path_impl(prep) / ".tmp/ssl_bridge/active.json").exists()


def test_prepare_still_rejects_unknown_verdict(prep_sandbox):
    prep, src = prep_sandbox
    src.write_text(json.dumps({**_prep_base(), "final_verdict": "WEIRD"}), encoding="utf-8")
    rc = prep.main(["--source", ".tmp/rep/control_report.json",
                    "--out", ".tmp/ssl_bridge/active.json"])
    assert rc == 2


def tmp_path_impl(prep):
    return prep.ROOT


# ── 2. OC sweep 干跑：写回通道被评估但零生产写回 ─────────────────────────────


def test_sweep_phase2_dry_run_zero_production_write(tmp_path, monkeypatch):
    """无 --apply ⇒ 4 候选产物走评估但零落盘（干跑零变更纪律，含写回通道）。"""
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    import scripts.run_oc_apply as probe

    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    rc = probe.main(["--repo", str(repo), "--out", str(tmp_path / "out")])
    assert rc == 0
    assert not (repo / "logs" / "oc_promotion_ledger.jsonl").exists(), "干跑不得写晋升台账"
    assert not (repo / "models").exists(), "干跑不得创建生产产物目录"
    # 巡检报告应包含 4 个写回通道产物的评估记录（PENDING 诚实留痕）
    report = json.loads((tmp_path / "out" / "oc_apply_report.json").read_text(encoding="utf-8"))
    from src.core.observability import oc_learning_writeback as W

    for art in W.CANDIDATE_ARTIFACTS:
        assert art in report, f"写回通道产物 {art} 必须出现在 sweep 评估报告中"


def test_sweep_phase2_with_apply_still_zero_write_without_edge(tmp_path, monkeypatch):
    """--apply + 真实门 + 空效果数据（i.i.d. 稳态）⇒ 评估后零写回（门未过）。"""
    monkeypatch.delenv("OC_LEARNING_WRITEBACK", raising=False)
    import scripts.run_oc_apply as probe

    probe.OC_APPLY_ENABLED = True
    try:
        repo = tmp_path / "repo"
        (repo / "logs").mkdir(parents=True)
        rc = probe.main(["--repo", str(repo), "--out", str(tmp_path / "out"), "--apply"])
        assert rc == 0
        assert not (repo / "models").exists(), "门未过（空效果数据）严禁生产落盘"
        assert not (repo / "logs" / "oc_promotion_ledger.jsonl").exists(), (
            "空效果数据走真门不通过 ⇒ 连晋升台账都不落"
        )
    finally:
        probe.OC_APPLY_ENABLED = True  # 复位为模块默认，防泄漏


# ── 3. 生产真源体检 ─────────────────────────────────────────────────────────


def test_promotable_artifacts_registry_matches_candidates():
    """唯一写回点的产物登记表必须与写回通道候选一致（防两表漂移）。"""
    from src.core.observability import oc_control
    from src.core.observability import oc_learning_writeback as W

    assert set(oc_control._PROMOTABLE_ARTIFACTS.keys()) == set(W.CANDIDATE_ARTIFACTS)
    for rel in oc_control._PROMOTABLE_ARTIFACTS.values():
        assert rel.startswith("models/"), f"登记路径必须指向生产产物目录: {rel}"


def test_apply_promotion_signature_has_promotion_payload():
    """apply_promotion 必须暴露 promotion_payload（实时门驱动落盘的唯一入参）。"""
    import inspect

    from src.core.observability import oc_control

    sig = inspect.signature(oc_control.apply_promotion)
    assert "promotion_payload" in sig.parameters
    sig2 = inspect.signature(oc_control._write_back_actuator)
    assert "allow_production_write" in sig2.parameters
