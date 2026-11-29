"""T02 · R2 门控可达性体检器验收（scripts/selflearn_gate_reachability_audit.py）。

验收判据（DESIGN §5 T02）：
  ③ 体检脚本输出族内 m′ 分布与 ``max(m′)/(n_perm+1)``，对 m′=104 / n_perm=2000
     判定 ``reachable=false``（104/2001 = 0.051974 ≥ α=0.05 → 结构性死门）；
  ④ ``block_reasons[]`` 覆盖 ≥3 类（死门 / A/B 冻结 / 新鲜度 / 影子期等）。

硬边界：本脚本**只测量**，不改任何判据、不解除 A/B 冻结、不触发落地。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import selflearn_gate_reachability_audit as audit  # noqa: E402
from src.core.self_learn_guidance.admission_gate import check_reachability  # noqa: E402
from src.core.self_learn_guidance.constants import FDR_ALPHA, N_PERM_RUN  # noqa: E402

_ALPHA = FDR_ALPHA


def test_production_criterion_unreachable_at_m104_nperm2000() -> None:
    """③ 生产判据本身：m=104 / n_perm=2000 → 不可达（0.051974 ≥ 0.05）。"""
    reachable, note = check_reachability(104, 2000, _ALPHA)
    assert reachable is False, f"结构性死门未被检出: {note}"
    assert 104 / 2001 >= _ALPHA
    assert abs(104 / 2001 - 0.0519740) < 1e-6


def test_closed_form_probe_reports_false_with_ratio() -> None:
    """③ 脚本闭式探针：输出 ratio 且 reachable=false。"""
    probe = audit.closed_form_probe(104, 2000, _ALPHA)
    assert probe["m_prime"] == 104
    assert probe["n_perm"] == 2000
    assert probe["reachable"] is False
    assert probe["ratio"] is not None
    assert abs(probe["ratio"] - 104 / 2001) < 1e-9
    assert audit.REASON_UNREACHABLE_M_PRIME in probe["block_reasons"]


def test_closed_form_probe_reachable_when_family_is_small() -> None:
    """对照：族内 m′ 足够小时可达（证明探针不是恒阴性）。"""
    probe = audit.closed_form_probe(13, 2000, _ALPHA)
    assert probe["reachable"] is True
    assert probe["block_reasons"] == []


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _make_cards_dir(tmp_path: Path, n_cards: int, knob: str = "K1", category: str = "short_window_break") -> Path:
    """构造方向卡台账目录：n_cards 张同族 L0 卡（无 EDGE）。"""
    cards_dir = tmp_path / "direction_cards"
    cards = [
        {
            "ts": "2026-09-26T22:33:45+08:00",
            "status": "accepted",
            "card": {
                "card_id": f"DC-TEST-{knob}-{i:04d}",
                "knob": knob,
                "direction": {"category": category},
                "strength": "L0_OBSERVE",
                "gate_verdict": "BELOW_GATE",
                "evidence": {"n_perm": N_PERM_RUN, "insufficient_sample": False, "p_perm": 0.9},
            },
        }
        for i in range(n_cards)
    ]
    _write_json(cards_dir / "20260926.jsonl", cards)
    return cards_dir


def test_audit_family_block_reasons_cover_at_least_three_classes(tmp_path: Path) -> None:
    """④ 单族 block_reasons 覆盖 ≥3 类：死门 + A/B 冻结 + 连续全拒 + 影子期 + 无 EDGE。"""
    cards_dir = _make_cards_dir(tmp_path, n_cards=104)
    ab_state = tmp_path / "ab.json"
    gate_stats = tmp_path / "gate_stats.json"
    _write_json(ab_state, {"status": "running"})
    _write_json(gate_stats, [{"period": "20260925", "all_reject_count": 12}])

    report = audit.run_audit(
        cards_dir=cards_dir,
        period="20260926",
        alpha=_ALPHA,
        probes=[(104, 2000)],
        gate_stats_path=gate_stats,
        ab_state_path=ab_state,
    )
    assert report["period"] == "20260926"
    assert report["all_reject_streak"] == 12
    assert report["ab_freeze"]["active"] is True
    assert report["max_m_prime"] == 104
    assert report["max_ratio"] is not None
    assert abs(report["max_ratio"] - 104 / 2001) < 1e-9
    assert report["unreachable_count"] >= 1

    classes = set(report["block_reason_classes"])
    assert len(classes) >= 3, f"阻塞原因类别不足 3 类: {classes}"
    for expected in (
        audit.REASON_UNREACHABLE_M_PRIME,
        audit.REASON_AB_FREEZE_RUNNING,
        audit.REASON_ALL_REJECT_STREAK,
        audit.REASON_SHADOW_PERIOD,
        audit.REASON_NO_EDGE_VERDICT,
    ):
        assert expected in classes, f"缺少阻塞类别: {expected}"
    # 每个原因码都在闭式词表内（禁止散点自造）
    assert classes.issubset(set(audit.BLOCK_REASON_CLASSES))


def test_audit_reports_m_prime_distribution(tmp_path: Path) -> None:
    """③ 输出族内 m′ 分布（多族场景）。"""
    cards_dir = _make_cards_dir(tmp_path, n_cards=5, knob="K2", category="direction_arbiter")
    # 追加第二个族（K3）
    cards_file = cards_dir / "20260926.jsonl"
    cards = json.loads(cards_file.read_text(encoding="utf-8"))
    cards += [
        {
            "status": "accepted",
            "card": {
                "card_id": f"DC-TEST-K3-{i:04d}",
                "knob": "K3",
                "direction": {"category": "polarization_state"},
                "strength": "L0_OBSERVE",
                "gate_verdict": "BELOW_GATE",
                "evidence": {"n_perm": N_PERM_RUN, "insufficient_sample": True},
            },
        }
        for i in range(3)
    ]
    _write_json(cards_file, cards)

    report = audit.run_audit(
        cards_dir=cards_dir,
        period="20260926",
        alpha=_ALPHA,
        probes=[(104, 2000)],
        gate_stats_path=tmp_path / "missing_gate_stats.json",
        ab_state_path=tmp_path / "missing_ab.json",
    )
    dist = report["m_prime_distribution"]
    assert dist["n_families"] == 2
    assert sorted(dist["values"]) == [0, 5, 104]
    # insufficient 卡不计入 m′（与 apply_fdr_grouped 同口径）
    k3 = [f for f in report["families"] if f["knob"] == "K3"][0]
    assert k3["m_prime"] == 0
    assert k3["n_total"] == 3
    assert audit.REASON_NO_CANDIDATES in k3["block_reasons"]
    assert audit.REASON_INSUFFICIENT_SAMPLE in k3["block_reasons"]
    # 探针仍锁定死门结论
    assert report["closed_form_probes"][0]["reachable"] is False


def test_audit_is_read_only_and_no_ledger_write(tmp_path: Path) -> None:
    """硬边界：run_audit 纯计算，不落任何台账（落盘只在 main() 显式触发）。"""
    cards_dir = _make_cards_dir(tmp_path, n_cards=2)
    before = sorted(p.name for p in tmp_path.rglob("*"))
    audit.run_audit(
        cards_dir=cards_dir,
        period="20260926",
        probes=[(104, 2000)],
        gate_stats_path=tmp_path / "gs.json",
        ab_state_path=tmp_path / "ab.json",
    )
    after = sorted(p.name for p in tmp_path.rglob("*"))
    assert before == after, "run_audit 产生了落盘副作用"


def test_audit_never_declares_drift_or_modifies_criteria() -> None:
    """硬边界声明：报告含免责声明，且不含任何"漂移/命中率"结论字段。"""
    probe = audit.closed_form_probe(104, 2000, _ALPHA)
    assert "block_reasons" in probe
    report = audit.run_audit(
        cards_dir=Path(__file__).resolve().parents[2] / "logs" / "direction_cards",
        probes=[(104, 2000)],
    )
    assert "disclaimer" in report
    assert "漂移" not in json.dumps(report, ensure_ascii=False).replace("不构成对任何信号真伪的判定", "")
