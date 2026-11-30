#!/usr/bin/env python3
"""test_shadow_track_writeback.py — Leg B 写回消费层隔离回归
================================================================
验证影子赛道裁决(PROMOTE)经「写回开关」真正影响 super_learning 的 signal 门：

  1. apply OFF        → 即便有 PROMOTED 赛道，signal 门保持 False（零行为变更，默认安全）
  2. apply ON + PROMOTED → 即便 verdict=BELOW_GATE，signal 门被提升为 True（warn-only）
  3. apply ON 但无 PROMOTED → signal 门保持 False
  4. 历史兼容：传入旧值 "NO_EDGE" 时，normalize_verdict 归一为 BELOW_GATE

隔离：注册表与 super_learning 状态均落临时文件，绝不触碰生产 models/*。
"""
from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

from src.core.adaptive import super_learning as sl_mod  # noqa: E402
from src.core.adaptive.signal_gate import (  # noqa: E402
    VERDICT_BELOW_GATE,
    VERDICT_EDGE,
    normalize_verdict,
)
from src.core.adaptive.super_learning import SuperLearningCoordinator  # noqa: E402
from src.core.analysis import shadow_gate_registry as sgr  # noqa: E402
from src.core.analysis import shadow_track_adapters as sta  # noqa: E402
from src.core.analysis.shadow_track import STATUS_PROMOTED  # noqa: E402
from src.core.analysis.shadow_track_registry import ShadowTrackRegistry  # noqa: E402

_TMP = tempfile.gettempdir()


def _setup(tmp_reg_path: str, tmp_state_path: str) -> ShadowTrackRegistry:
    reg = ShadowTrackRegistry(path=tmp_reg_path)
    sta._REG = reg
    sl_mod._STATE_PATH = Path(tmp_state_path)  # 隔离 super_learning 状态落盘
    return reg


def _make_promoted(reg: ShadowTrackRegistry, site_id: str = "signal_gate") -> None:
    tid = f"{site_id}__wb_{uuid.uuid4().hex[:6]}"
    reg.open_track(tid, site_id, "wb test hypothesis",
                   created_period=2026001, shared_with=[], note="wb test")
    t = reg.get(tid)
    t.status = STATUS_PROMOTED
    reg._save()


def _contract() -> dict:
    coord = SuperLearningCoordinator(model_config=None)
    return coord.evaluate(
        performance_records=[],
        drift_report={"level": "stable"},
        signal_report={"verdict": VERDICT_BELOW_GATE},
        strategy_report={"weights": {}},
        canary_passed=True,
        cycle="2026090",
    )


def test_apply_off_no_override():
    rp = os.path.join(_TMP, f"shadow_wb_{uuid.uuid4().hex[:8]}.json")
    sp = os.path.join(_TMP, f"sl_state_{uuid.uuid4().hex[:8]}.json")
    reg = _setup(rp, sp)
    _make_promoted(reg)
    # apply 保持默认 OFF（不调用 enable_apply）
    res = _contract()
    assert res["gates"]["signal"] is False, "apply OFF 时即便有 PROMOTED 也不得覆盖 signal 门"
    assert res["evidence"]["signal_shadow_override"] is False
    if os.path.exists(rp):
        os.remove(rp)
    if os.path.exists(sp):
        os.remove(sp)
    print("  [PASS] apply OFF → 无覆盖（默认安全）")


def test_apply_on_promoted_override():
    rp = os.path.join(_TMP, f"shadow_wb_{uuid.uuid4().hex[:8]}.json")
    sp = os.path.join(_TMP, f"sl_state_{uuid.uuid4().hex[:8]}.json")
    reg = _setup(rp, sp)
    _make_promoted(reg)
    sgr.enable_apply("signal_gate", persist=False)  # 仅内存，不落盘
    try:
        res = _contract()
        assert res["gates"]["signal"] is True, "apply ON + PROMOTED 应提升 signal 门"
        assert res["evidence"]["signal_shadow_override"] is True
        assert res["evidence"]["signal_verdict"] == VERDICT_BELOW_GATE, "verdict 诚实值不得被改写"
    finally:
        sgr.disable_apply("signal_gate", persist=False)
        if os.path.exists(rp):
            os.remove(rp)
        if os.path.exists(sp):
            os.remove(sp)
    print("  [PASS] apply ON + PROMOTED → signal 门提升(verdict 仍 BELOW_GATE)")


def test_apply_on_no_promoted_no_override():
    rp = os.path.join(_TMP, f"shadow_wb_{uuid.uuid4().hex[:8]}.json")
    sp = os.path.join(_TMP, f"sl_state_{uuid.uuid4().hex[:8]}.json")
    _setup(rp, sp)  # 无 PROMOTED
    sgr.enable_apply("signal_gate", persist=False)
    try:
        res = _contract()
        assert res["gates"]["signal"] is False, "apply ON 但无 PROMOTED 不得覆盖"
        assert res["evidence"]["signal_shadow_override"] is False
    finally:
        sgr.disable_apply("signal_gate", persist=False)
        if os.path.exists(rp):
            os.remove(rp)
        if os.path.exists(sp):
            os.remove(sp)
    print("  [PASS] apply ON 但无 PROMOTED → 无覆盖")


def test_normalize_verdict_legacy_compat():
    """2026-09-10 重命名兼容层：已落盘的历史旧值必须仍能正确归一。

    背景：`logs/signal_gate_ledger.jsonl`、`models/signal_gate_state.json`、
    `models/pl5_basic_features_comprehensive_state.json` 中已存在裸值 "NO_EDGE"；
    带括号的历史 verdict（如 "NO_EDGE (consistent with i.i.d.)"）同理。
    """
    # ① 裸历史值
    assert normalize_verdict("NO_EDGE") == VERDICT_BELOW_GATE, "旧裸值 NO_EDGE 必须归一为 BELOW_GATE"
    # ② 带括号的历史存档键（A 类，字符串值永不改写，只能靠归一兼容）
    assert normalize_verdict("NO_EDGE (consistent with i.i.d.)") == VERDICT_BELOW_GATE
    assert normalize_verdict("NO_EDGE (FDR-only, fails permutation gate)") == VERDICT_BELOW_GATE
    # ③ 新值幂等
    assert normalize_verdict("BELOW_GATE") == VERDICT_BELOW_GATE
    assert normalize_verdict("BELOW_GATE (仅未达准入门: ...)") == VERDICT_BELOW_GATE
    assert normalize_verdict("EDGE_DETECTED") == VERDICT_EDGE
    assert normalize_verdict("EDGE_DETECTED (OOS + FDR-BH + permutation)") == VERDICT_EDGE
    # ④ 边界
    assert normalize_verdict(None) is None
    assert normalize_verdict("  NO_EDGE  ") == VERDICT_BELOW_GATE  # 容忍空白
    assert normalize_verdict("UNKNOWN") == "UNKNOWN"  # 无法识别原样返回
    # ⑤ 端到端：旧值喂进 super_learning 判定路径，必须等价于新值（不得误判为通过）
    coord = SuperLearningCoordinator(model_config=None)
    legacy = coord.evaluate(
        performance_records=[],
        drift_report={"level": "stable"},
        signal_report={"verdict": "NO_EDGE"},
        strategy_report={"weights": {}},
        canary_passed=True,
        cycle="2026090",
    )
    newv = coord.evaluate(
        performance_records=[],
        drift_report={"level": "stable"},
        signal_report={"verdict": VERDICT_BELOW_GATE},
        strategy_report={"weights": {}},
        canary_passed=True,
        cycle="2026090",
    )
    assert legacy["gates"]["signal"] == newv["gates"]["signal"] is False, (
        "旧值 NO_EDGE 与新值 BELOW_GATE 必须判定一致（均不通过 signal 门）"
    )
    print("  [PASS] 历史兼容 NO_EDGE → BELOW_GATE（normalize_verdict 归一有效）")


if __name__ == "__main__":
    print("== Leg B 写回消费层回归 ==")
    test_apply_off_no_override()
    test_apply_on_promoted_override()
    test_apply_on_no_promoted_no_override()
    test_normalize_verdict_legacy_compat()
    print("== ALL WRITE-BACK TESTS PASS ==")
