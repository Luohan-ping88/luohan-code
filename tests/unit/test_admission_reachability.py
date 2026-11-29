"""test_admission_reachability.py — 四重门可达性修复单测（SDD 整合方案 2026-09-16 · Q-24/Q-25）。

覆盖（Task-18 验收 V-32~V-34）：
  - check_reachability 闭式判据：m/(n_perm+1) >= alpha 即结构性不可达；
  - 完美最强信号在「n_perm=2000 + 按 (knob, category) 分族 BH」下 EDGE 可达
    （V-32），而旧「全局 BH + n_perm=200」下同信号必拒且带
    structurally_unreachable fail-closed 标记（V-33）；
  - apply_fdr_grouped 输出同序 + 旧全局行为兼容；
  - "检出但未确认"方向卡归口统一观测台账（V-34）。

数学依据（闭式，与 constants.py 注释一致）：置换 p 分辨率下限 = 1/(n_perm+1)。
完美信号 p=1/2001≈0.0005：族内 m'=8 时 q=p*8≈0.004<0.05（可达）；
全局 m=104 时 q=p*104≈0.052>0.05（不可达）—— 本测试即该对照的机器验证。
"""
from __future__ import annotations

import json

import pytest

from src.core.self_learn_guidance import guidance_bridge
from src.core.self_learn_guidance.admission_gate import (
    adjudicate,
    apply_fdr,
    apply_fdr_grouped,
    check_reachability,
)
from src.core.self_learn_guidance.constants import (
    FDR_ALPHA,
    N_MIN,
    N_PERM_MIN,
    N_PERM_RUN,
)


def _perfect_signal(n: int = N_MIN) -> list[float]:
    """构造完美最强信号：全同向等幅差值（观测均值压过任何符号置换）。"""
    return [1.0] * n


def _weak_signal(n: int = N_MIN) -> list[float]:
    """构造不显著信号（小噪声，p_perm 大）。"""
    return [0.01 * ((i % 3) - 1) for i in range(n)]  # -0.01/0/0.01 循环


def _adjudicate_many(paired_list: list[list[float]], n_perm: int) -> list[tuple[str, dict]]:
    """对一批同信号回测逐卡裁决（生产 run_admission_for_cards 的判据层等价路径）。"""
    out = []
    for paired in paired_list:
        v, ev = adjudicate(
            {"paired_diffs": paired, "n_perm": n_perm, "seed": 12345, "n": len(paired)}
        )
        out.append((v, ev))
    return out


class TestCheckReachability:
    """闭式可达性判据（不依赖运行数据的数学事实）。"""

    def test_old_global_death_lock_detected(self):
        # 09-15 实测形态：m=104, n_perm=200 -> m/(n_perm+1)=0.517 >= 0.05，不可达
        reachable, note = check_reachability(104, 200)
        assert reachable is False
        assert "结构性不可达" in note

    def test_run_grouped_reachable(self):
        # 修复形态：族内 m'=8, n_perm=2000 -> 8/2001=0.004 < 0.05，可达
        reachable, note = check_reachability(8, 2000)
        assert reachable is True
        assert "可达" in note

    def test_degenerate_inputs_skip(self):
        assert check_reachability(0, 200)[0] is True
        assert check_reachability(5, 0)[0] is True


class TestAdjudicateDefaults:
    """adjudicate 缺省 n_perm 提升至运行档 N_PERM_RUN（Q-24）。"""

    def test_default_n_perm_is_run_tier(self):
        _, ev = adjudicate({"paired_diffs": _perfect_signal()})
        assert ev["n_perm"] == N_PERM_RUN
        assert ev["n_perm"] > N_PERM_MIN

    def test_insufficient_still_forced_below_gate(self):
        # 铁律不回退：n < N_MIN 或 n_perm < N_PERM_MIN 仍强制 BELOW_GATE
        v, ev = adjudicate({"paired_diffs": [1.0] * 10, "n_perm": 300})
        assert v == "BELOW_GATE"
        assert ev.get("insufficient_sample") is True


class TestGroupedFdrReachability:
    """核心对照：最强信号在「分组+2000」可达，在「全局+200」必拒（V-32/V-33）。

    真实死锁形态：1 张完美信号 + 103 张弱信号（多数假设无信号，最强者需独扛
    m 放大）。BH 修正 q(1) = p(1)*m —— 闭式与 statsmodels 实现一致；
    （全同值 p 的退化情形 q=p 不构成死锁，不在此测试范围。）
    """

    def test_strongest_signal_edge_with_grouping(self):
        # 13 族 × (1 完美 + 7 弱)；族内 m'=8, n_perm=2000:
        # p=1/2001, q=p*8≈0.004 < 0.05 -> 每族最强信号 EDGE 可达
        paired_list: list[list[float]] = []
        for _ in range(13):
            paired_list.append(_perfect_signal())
            paired_list.extend([_weak_signal()] * 7)
        verdicts = _adjudicate_many(paired_list, n_perm=2000)
        families = [(f"k{i // 8}", f"c{i // 8}") for i in range(104)]  # 13 族各 8 张
        updated = apply_fdr_grouped(verdicts, family_keys=families)
        edges = [v for v, _ in updated if v == "EDGE_DETECTED"]
        assert len(edges) == 13, "每族最强信号在分组 BH + n_perm=2000 下必须可达 EDGE"
        assert all("structurally_unreachable" not in e for _, e in updated)

    def test_strongest_signal_rejected_globally_with_alarm(self):
        # 同样 1 完美 + 103 弱，单族（等价旧全局）+ n_perm=200:
        # m/(n_perm+1)=0.517>=0.05 -> 最强 q=p*104≈0.52>0.05 -> 全拒且 fail-closed 标记
        paired_list = [_perfect_signal()] + [_weak_signal()] * 103
        verdicts = _adjudicate_many(paired_list, n_perm=200)
        updated = apply_fdr_grouped(verdicts, family_keys=["g"] * 104)
        assert all(v == "BELOW_GATE" for v, _ in updated)
        assert all(e.get("structurally_unreachable") is True for _, e in updated)

    def test_grouped_preserves_order_and_family(self):
        verdicts = _adjudicate_many(
            [_perfect_signal(), _weak_signal(), _perfect_signal()], n_perm=2000
        )
        families = [("K1", "a"), ("K2", "b"), ("K1", "a")]
        updated = apply_fdr_grouped(verdicts, family_keys=families)
        assert [e.get("fdr_family") for _, e in updated] == [
            str(("K1", "a")),
            str(("K2", "b")),
            str(("K1", "a")),
        ]
        # 输出与输入同序（弱信号在中间且保持 BELOW_GATE）
        assert updated[1][0] == "BELOW_GATE"

    def test_legacy_global_behavior_compatible(self):
        # family_keys 缺省 -> 全部视为同族，等价旧 apply_fdr 行为（兼容既有调用）
        verdicts = _adjudicate_many([_perfect_signal()] * 3, n_perm=2000)
        grouped = apply_fdr_grouped(verdicts)
        legacy = apply_fdr(verdicts)
        assert [v for v, _ in grouped] == [v for v, _ in legacy]


def _make_card(
    card_id: str = "DC-TEST-1",
    knob: str = "K1",
    detected: bool = True,
    paired: list[float] | None = None,
) -> dict:
    return {
        "card_id": card_id,
        "knob": knob,
        "strength": "L1_SOFT_BIAS",
        "direction": {"category": "short_window_break", "summary": "测试卡"},
        "state_signature": {
            "short_window_break": {
                "breakout_detected": detected,
                "structure_level": "high" if detected else "low",
            }
        },
        "_paired": paired if paired is not None else _weak_signal(),
    }


class TestObservedNotConfirmed:
    """检出但未确认 → 统一观测台账归口（Q-25 / V-34）。"""

    def test_unconfirmed_card_logged_and_flagged(self, tmp_path, monkeypatch):
        obs_path = tmp_path / "self_learning_observations.jsonl"
        monkeypatch.setattr(guidance_bridge, "_OBSERVATIONS_LOG_PATH", obs_path)
        card = _make_card(detected=True)
        out = guidance_bridge.run_admission_for_cards(
            [card], paired_diffs_provider=lambda c: c["_paired"]
        )
        assert out and card["gate_verdict"] == "BELOW_GATE"  # 弱信号未过准入
        assert card.get("observed_not_confirmed") is True  # 显式标记
        lines = obs_path.read_text(encoding="utf-8").strip().splitlines()
        assert lines, "检出未确认卡必须写入统一观测台账"
        rec = json.loads(lines[-1])
        assert rec["category"] == "direction_card_unconfirmed"
        assert rec["payload"]["card_id"] == "DC-TEST-1"
        assert rec["payload"]["knob"] == "K1"

    def test_undetected_card_not_logged(self, tmp_path, monkeypatch):
        obs_path = tmp_path / "self_learning_observations.jsonl"
        monkeypatch.setattr(guidance_bridge, "_OBSERVATIONS_LOG_PATH", obs_path)
        card = _make_card(detected=False)  # 稳态：监测器未检出
        guidance_bridge.run_admission_for_cards(
            [card], paired_diffs_provider=lambda c: c["_paired"]
        )
        assert not obs_path.exists(), "未检出卡不应写观测台账（正常稳态不产生观测噪声）"
        assert "observed_not_confirmed" not in card

    def test_edge_card_not_logged(self, tmp_path, monkeypatch):
        obs_path = tmp_path / "self_learning_observations.jsonl"
        monkeypatch.setattr(guidance_bridge, "_OBSERVATIONS_LOG_PATH", obs_path)
        card = _make_card(detected=True, paired=_perfect_signal())
        # 完美信号 + n 缺省路径（provider 覆盖 n=len）—— 族内单卡必过双门
        out = guidance_bridge.run_admission_for_cards(
            [card], paired_diffs_provider=lambda c: c["_paired"]
        )
        assert out[0]["gate_verdict"] == "EDGE_DETECTED"
        assert not obs_path.exists(), "过准入的 EDGE 卡不进观测台账"
