"""O-114 回归锁：EvidenceGuard 的 expected_period 三态语义。

背景（2026-10-29 复检第 4 轮定位）：
  学习契约（auto_scheduler_v8.task_learning_contract）里 evaluation_feedback /
  self_evolution_log / oc_decisions / adaptive_lr_state / strategy_combo_weights
  这 5 个源**结构上不带 period 字段**（self_evolution_log 甚至是 list），
  却被构造器上的全局 expected_period 兜底 ⇒ 恒判 `period_missing`（恒假谓词、
  零信息量）⇒ context_fresh 恒 False ⇒ action 恒被降级 collect_more_data，
  且审计 H4「不再只写不读」的回退读取永远拿不到数据。

修复：引入 _UNSET 哨兵区分「未传」与「显式 None」；显式 None = 该源只做时效校验。
本文件锁住三态语义，防止回归。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from src.core.evidence_guard import EvidenceGuard

_TZ = timezone(timedelta(hours=8))


def _write(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_omitted_arg_still_uses_constructor_default(tmp_path):
    """未传 expected_period：沿用构造器默认（历史语义，不得改变）。"""
    p = _write(
        tmp_path / "s.json",
        {"period": "100", "updated_at": datetime.now(_TZ).isoformat()},
    )
    chk = EvidenceGuard(expected_period="101").check("unit", p)
    assert chk.fresh is False
    assert chk.reason.startswith("period_mismatch")
    assert chk.expected_period == "101"


def test_explicit_none_disables_period_check(tmp_path):
    """显式 None：不做周期校验，只做时效校验（O-114 修复点）。"""
    p = _write(
        tmp_path / "s.json",
        {"period": "100", "updated_at": datetime.now(_TZ).isoformat()},
    )
    chk = EvidenceGuard(expected_period="101").check("unit", p, expected_period=None)
    assert chk.fresh is True
    assert chk.reason == "ok"
    assert chk.expected_period is None


def test_explicit_none_still_enforces_lag(tmp_path):
    """显式 None 只豁免周期校验，时效校验仍然生效。"""
    p = _write(
        tmp_path / "s.json",
        {
            "period": "100",
            "updated_at": (datetime.now(_TZ) - timedelta(hours=30)).isoformat(),
        },
    )
    chk = EvidenceGuard(expected_period="101", max_lag_hours=26).check(
        "unit", p, expected_period=None
    )
    assert chk.fresh is False
    assert chk.reason.startswith("stale")


def test_check_many_distinguishes_absent_key_from_null(tmp_path):
    """check_many：键缺省沿用构造器；显式 null 豁免周期校验。"""
    now = datetime.now(_TZ).isoformat()
    with_p = _write(tmp_path / "a.json", {"period": "100", "updated_at": now})
    no_p = _write(tmp_path / "b.json", {"updated_at": now})  # 结构上无 period

    checks = EvidenceGuard(expected_period="101").check_many(
        [
            {"source": "with_p_absent_key", "path": with_p},
            {"source": "no_p_absent_key", "path": no_p},
            {"source": "no_p_explicit_null", "path": no_p, "expected_period": None},
        ]
    )
    by = {c.source: c for c in checks}
    # 缺省键：沿用构造器 ⇒ 周期不匹配 / 缺失
    assert by["with_p_absent_key"].reason.startswith("period_mismatch")
    assert by["no_p_absent_key"].reason == "period_missing"
    # 显式 null：豁免周期校验 ⇒ 时效通过即新鲜（O-114 的核心断言）
    assert by["no_p_explicit_null"].fresh is True
    assert by["no_p_explicit_null"].reason == "ok"


def test_list_payload_source_can_be_marked_fresh(tmp_path):
    """self_evolution_log 是 list：显式 None 后可凭 mtime/时效判定新鲜。"""
    p = _write(tmp_path / "sel.json", [{"cycle": "c1", "lr_recommendation": {}}])
    chk = EvidenceGuard(expected_period="2026287").check(
        "self_evolution_log", p, max_lag_hours=26, expected_period=None
    )
    assert chk.fresh is True
    assert chk.period is None
    assert chk.expected_period is None
