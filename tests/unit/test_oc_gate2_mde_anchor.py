"""W3 回归锁：门二 MDE 设计锚（离线表插值 / 构造性硬包络 / fail-closed）。

锁的是两条**可证伪**性质 + 一条成本性质：
  - I1 包络：``gate2_mde = max(闭式, 锚)`` **恒 ≥ 闭式**（构造上不可能朝放松方向）；
  - I9 同源带：锚落在闭式的 **[0.7, 1.4]×** 内（越界 ⇒ 锚与解析式不同源，须查口径）；
  - fail-closed：锚不可用 ⇒ ``gate2_mde=None``（**不得**退回乐观闭式）；
  - I7 可复现：离线表的 ``k = δ*·√m`` 逐点稳定在解析常数 2.80 附近（独立佐证同源）。

纯只读；不 import monitor.*。
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.observability import oc_control as OC  # noqa: E402


def _table(**over):
    """合成校准表（仅 4 个点；结构与真表一致）。"""
    mde = {"5": 1.0, "8": 0.94, "20": 0.64, "60": 0.3633}
    mde.update(over.pop("mde_sigma1", {}))
    meta = {
        "approach_version": OC._GATE2_MDE_TABLE_APPROACH,
        "n_perm": 200, "n_trials": 300, "seed": 20261016, "target_power": 0.8,
        "computed_at": "2026-10-16T10:56:11+08:00", "mde_sigma1": mde,
    }
    meta.update(over)
    pts = sorted((int(k), float(v)) for k, v in mde.items()
                 if int(k) >= OC._GATE2_MDE_MIN_NONZERO)
    return {"points": pts, "meta": meta}


#: n_nonzero=20、σ=√(1-0.1²)≈0.99499（11 正 9 负 + 280 个零）
_DIFFS_20 = [1.0] * 11 + [-1.0] * 9 + [0.0] * 280


def test_w3_symbols_preserved():
    """既有锁直接 import 的符号不得改名/删除（否则覆盖被静默解除）。"""
    assert OC._Z_POWER_080 == 2.80
    assert OC._gate2_mde_raw is OC._gate2_mde_closed_form          # 兼容别名
    assert OC._GATE2_MDE_MIN_NONZERO == 8
    # 旧键语义仍在 mde_source 文本里（tests/unit/test_observability_center.py:677 锁）
    assert "n_nonzero" in OC._MDE_SOURCE_GATE2
    assert "待接线" not in OC._MDE_SOURCE_GATE2                    # W3 已闭环
    assert "max(闭式" in OC._MDE_SOURCE_GATE2 or "max(closed" in OC._MDE_SOURCE_GATE2


def test_w3_envelope_only_tightens():
    """I1：gate2_mde = max(闭式, 锚) 恒 ≥ 闭式（构造性只收紧）。"""
    closed, nz, sigma = OC._gate2_mde_closed_form(_DIFFS_20)
    anchor, meta = OC._gate2_mde_anchor(_DIFFS_20, table=_table())
    assert nz == 20 and sigma is not None
    assert anchor is not None and anchor >= closed                  # 硬包络核心断言
    assert meta["n_nonzero"] == 20 and meta["source"] == "offline_table_interp"
    assert meta["approach_version"] == OC._GATE2_MDE_TABLE_APPROACH


def test_w3_anchor_within_analytic_band():
    """I9：锚落在闭式的 [0.7, 1.4]× 带内（同源，不越界）。"""
    closed, _, _ = OC._gate2_mde_closed_form(_DIFFS_20)
    anchor, _ = OC._gate2_mde_anchor(_DIFFS_20, table=_table())
    assert 0.7 <= anchor / closed <= 1.4, f"锚/闭式={anchor / closed:.3f} 越界"


def test_w3_anchor_matches_real_table():
    """真表在册时：n_nonzero=20 ⇒ 锚 = δ*(20)·σ，且落在闭式的 [0.7,1.4]×。"""
    tbl = OC._load_gate2_mde_table(str(_ROOT))
    if tbl is None:
        pytest.skip("离线校准表未生成（logs/ 为构建产物，不入 git）")
    closed, _, _ = OC._gate2_mde_closed_form(_DIFFS_20)
    anchor, meta = OC._gate2_mde_anchor(_DIFFS_20, table=tbl)
    assert anchor is not None and 0.7 <= anchor / closed <= 1.4


def test_w3_interp_extrapolates_asymptotically_beyond_grid():
    """大 m 必须按 k/√m 渐近外推 —— **不得** clamp 成表端点 δ*（否则大样本被虚假判功效不足）。"""
    tbl = _table()
    d_60 = OC._interp_mde_sigma1(tbl["points"], 60)
    d_6000 = OC._interp_mde_sigma1(tbl["points"], 6000)
    assert d_60 is not None and d_6000 is not None
    assert d_6000 < d_60 * 0.2, "超出表上界未按 1/√m 衰减 ⇒ 端点硬 clamp 回归"
    # k 近似常数 ⇒ δ*·√m 在两端大体一致
    assert 0.5 <= (d_6000 * math.sqrt(6000)) / (d_60 * math.sqrt(60)) <= 2.0


@pytest.mark.parametrize("diffs,reason", [
    ([], "no_nonzero"),
    ([0.0] * 300, "no_nonzero"),
    ([1.0, -1.0, 0.0], "insufficient_sample"),                       # n_total=3 < N_MIN
    ([0.5, -0.5] + [0.0] * 298, "continuous_support_fallback"),      # 非 ±1 离散支撑
    ([1.0] * 3 + [-1.0] * 2 + [0.0] * 295, "n_nonzero_below_table_grid"),  # m=5 结构死点
])
def test_w3_anchor_fail_closed(diffs, reason):
    """fail-closed：任一条件不满足 ⇒ (None, reason)，调用方据此不产出 gate2_mde。"""
    anchor, meta = OC._gate2_mde_anchor(diffs, table=_table())
    assert anchor is None
    assert meta["reason"] == reason


def test_w3_anchor_fail_closed_without_table():
    """表缺失 ⇒ fail-closed（**不得**退回乐观闭式 —— 那是朝放松方向偏移）。"""
    anchor, meta = OC._gate2_mde_anchor(_DIFFS_20, table=None, repo_root="/__nope__")
    assert anchor is None
    assert meta["reason"] == "calibration_table_missing_or_invalid"


def test_w3_table_version_and_shape_validation(tmp_path):
    """版本不符 / 结构缺失 ⇒ 表视为无效（防旧表被新代码误用）。"""
    base = tmp_path / "logs" / "oc_apply_cheap"
    base.mkdir(parents=True)
    f = base / "gate2_mde_calibration.json"

    f.write_text(json.dumps({"approach_version": "bogus", "mde_sigma1": {"20": 0.64}}),
                 encoding="utf-8")
    assert OC._load_gate2_mde_table(tmp_path) is None

    f.write_text(json.dumps({"approach_version": OC._GATE2_MDE_TABLE_APPROACH}),
                 encoding="utf-8")
    assert OC._load_gate2_mde_table(tmp_path) is None

    # 低 m 退化点被剔除：仅剩 m=5 ⇒ 无可用点 ⇒ 表无效
    f.write_text(json.dumps({"approach_version": OC._GATE2_MDE_TABLE_APPROACH,
                            "mde_sigma1": {"5": 1.0}}), encoding="utf-8")
    assert OC._load_gate2_mde_table(tmp_path) is None

    f.write_text(json.dumps({"approach_version": OC._GATE2_MDE_TABLE_APPROACH,
                            "mde_sigma1": {"5": 1.0, "20": 0.64}}), encoding="utf-8")
    tbl = OC._load_gate2_mde_table(tmp_path)
    assert tbl is not None and [p[0] for p in tbl["points"]] == [20]


def test_w3_real_table_k_is_coherent_with_analytic_constant():
    """I7：真表逐点 k = δ*·√m 与解析常数 2.80（α=0.05, power=0.80）同量级 ⇒ 口径自洽。"""
    tbl = OC._load_gate2_mde_table(str(_ROOT))
    if tbl is None:
        pytest.skip("离线校准表未生成")
    ks = {m: d * math.sqrt(m) for m, d in tbl["points"]}
    assert ks, "表无可用点"
    for m, k in ks.items():
        assert 2.0 <= k <= 3.5, f"m={m} 的 k={k:.3f} 偏离解析常数 2.80 过远 ⇒ 锚口径可疑"
