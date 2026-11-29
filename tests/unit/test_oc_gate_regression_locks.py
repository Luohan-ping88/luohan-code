"""OC 双门冻结回归锁（P0-2 / ADR-04）。

锁住判据口径，防「只改一处默认值即静默放松 α」的后门：
- α 真源**双源**：constants（组1）+ signal_gate 硬编码默认（组2）。两条入口 α 真源不同
  （run_signal_gate_sweep 走 config 传参；OC 双门走函数默认），故必须分别断言。
- verdict 归一语义锁。

纯只读；不 import monitor.*。
"""
import inspect
import math
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.self_learn_guidance import constants as C  # noqa: E402
from src.core.adaptive import signal_gate as SG  # noqa: E402


def test_alpha_frozen_dual_source():
    """α/N 双源冻结：改任一处即红（防 signal_gate:207 绕过 constants 放松门一 α）。"""
    # 组1 —— constants 真源
    assert C.N_PERM_MIN == 200
    assert C.N_MIN == 50
    assert C.FDR_ALPHA == 0.05
    assert C.N_PERM_RUN == 2000
    # 组2 —— signal_gate 独立硬编码默认（OC 双门实跑这组）
    assert SG.BASELINE_DEFAULT == 0.80
    sig = inspect.signature(SG.run_signal_gate_evaluation)
    assert sig.parameters["alpha"].default == 0.05
    assert sig.parameters["n_perm"].default == 200
    assert sig.parameters["min_n"].default == 50


def test_normalize_verdict_locked():
    assert SG.normalize_verdict("NO_EDGE") == SG.VERDICT_BELOW_GATE
    assert SG.normalize_verdict("NO_EDGE (consistent with i.i.d.)") == SG.VERDICT_BELOW_GATE
    assert SG.normalize_verdict("BELOW_GATE") == SG.VERDICT_BELOW_GATE
    assert SG.normalize_verdict("EDGE_DETECTED") == SG.VERDICT_EDGE
    assert SG.normalize_verdict(None) is None
    assert SG.VERDICT_EDGE == "EDGE_DETECTED"
    assert SG.VERDICT_BELOW_GATE == "BELOW_GATE"


def test_oc_apply_switch_env_driven_semantics(monkeypatch):
    """OC 真实 apply 开关语义（ADR-05 ·2026-11-07 客户令修订）：env 驱动默认开，=0 熔断。

    「禁静默改预测」不变：写回只追加审计台账；effective = 全局 AND 请求
    （入参只能再收敛，永不放开）——由 test_f1_* 与 switch_blocks 系列锁死。
    """
    from src.core.observability import oc_control as OC

    monkeypatch.setenv("OC_APPLY_ENABLED", "0")
    assert OC._apply_switch_from_env() is False
    monkeypatch.delenv("OC_APPLY_ENABLED", raising=False)
    assert OC._apply_switch_from_env() is True
    monkeypatch.setenv("OC_APPLY_ENABLED", "false")
    assert OC._apply_switch_from_env() is False
    assert isinstance(OC.OC_APPLY_ENABLED, bool)


# ─────────────────── W4：门一乐观下界标注 + 守恒锁（只收紧）───────────────────
def test_w4_gate1_optimistic_basis_is_labelled_and_value_unchanged():
    """W4：门一 MDE **数值不变**（仍是闭式），但方向须显式标注 —— 闭式偏**小** ⇒ 反保守。"""
    from src.core.observability.oc_control import _MDE_SOURCE_GATE1, _Z_POWER_080, _gate1_mde

    assert _Z_POWER_080 == 2.80
    assert "乐观下界" in _MDE_SOURCE_GATE1
    assert "反保守" in _MDE_SOURCE_GATE1, "方向纠正必须留在文本里（否则报告会把风险方向说反）"
    # 数值与闭式逐值一致（本次不改门一 MDE 数值）
    assert _gate1_mde(3136) == pytest.approx(_Z_POWER_080 * math.sqrt(0.80 * 0.20 / 3136))


def test_w4_no_actionable_requires_both_gates_concur(tmp_path, monkeypatch):
    """守恒锁：``overall == NO_ACTIONABLE_EDGE`` **必须**门一与门二同判 ——
    门一乐观闭式**不得单独**支撑 NO_ACTIONABLE（否则等价于用乐观值放松判定）。
    """
    from src.core.observability import oc_control as OC

    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    # 注入确定性合成表（表为 gitignore 构建产物，测试不得依赖其存在）
    monkeypatch.setattr(OC, "_load_gate2_mde_table", lambda *a, **k: {
        "points": [(8, 0.94), (300, 0.16016)],
        "meta": {"approach_version": OC._GATE2_MDE_TABLE_APPROACH, "n_perm": 200,
                 "n_trials": 300, "seed": 1, "target_power": 0.8, "computed_at": "T"},
    })

    def fake_sg(pairs, **k):
        # n_flagged = coverage*n_periods = 0.5*100000 = 50000 ⇒ mde1 ≈ 0.005 ≤ SEA(0.02)
        return {"verdict": "BELOW_GATE", "fdr_edge": False,
                "perm": {"perm_passed": False, "p_perm": 0.9},
                "coverage": 0.5, "n_periods": 100000, "n_cells": 10,
                "flagged_hit_rate": 0.80, "baseline": 0.80, "best_cell": {}}

    def fake_adj(backtest):
        return ("BELOW_GATE", {"p_perm": 0.9, "n": 20000, "n_perm": 2000, "paired_diff": 0.0})

    monkeypatch.setattr(OC, "_import_gates", lambda: (fake_sg, "EDGE_DETECTED", fake_adj))
    pairs = [(1, 0.9, {"0": 1})]

    # ① 两门皆 NO_ACTIONABLE ⇒ overall 才是 NO_ACTIONABLE
    res = OC.apply_promotion(
        actuator="regret",
        effect_data={"pairs": pairs, "paired_diffs": [1.0, -1.0] * 10000},   # n_nonzero=20000
        repo_root=repo, apply_enabled=False,
    )
    cl, pw = res["detail"]["classification"], res["detail"]["power"]
    assert pw["gate1_mde_basis"] == "optimistic_lower_bound"
    assert cl["gate1"] == "NO_ACTIONABLE_EDGE"
    assert cl["gate2"] == "NO_ACTIONABLE_EDGE"
    assert cl["overall"] == "NO_ACTIONABLE_EDGE"

    # ② 门一 NO_ACTIONABLE 但门二 NO_DATA ⇒ overall **不得** NO_ACTIONABLE（守恒锁）
    res2 = OC.apply_promotion(
        actuator="regret",
        effect_data={"pairs": pairs, "paired_diffs": []},
        repo_root=repo, apply_enabled=False,
    )
    cl2 = res2["detail"]["classification"]
    assert cl2["gate1"] == "NO_ACTIONABLE_EDGE"
    assert cl2["overall"] == "INCONCLUSIVE_LOW_POWER", "门一乐观闭式单独支撑了 NO_ACTIONABLE"
