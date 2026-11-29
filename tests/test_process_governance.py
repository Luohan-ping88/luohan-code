"""tests/test_process_governance.py

过程治理接线（2026-09-22）回归护栏。

本模块是「过程监控 / 非劣效判据」两条升级的**消费入口**，护栏重点是三件事：
  1. **fail-open**：任何异常 / 缺证据一律 `blocked=False`，绝不阻断 auto_apply 主链。
  2. **影子默认**：只有 `mode="enforce"` 才有判定权；`shadow` 必须只留痕不拦截。
  3. **双族语义**：观测族（role=report_only）的 verdict **不得**触发漂移判定。

落盘路径由 conftest `_isolate_selflearn_ledgers` 重定向到 tmp（本模块已加入隔离
targets），测试永不写生产 `logs/process_governance_decisions.jsonl`。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.self_learn_guidance.process_governance import (  # noqa: E402
    MODE_ENFORCE,
    MODE_SHADOW,
    GovernanceConfig,
    drift_windows,
    evaluate,
    gate_auto_apply,
    load_governance_config,
    load_latest_process_monitor,
)


def _write_report(tmp_path: Path, status: str, decision_verdict: str = "ok",
                  report_only_verdict: str = "ok",
                  name: str | None = None) -> Path:
    """构造一份 process_monitor JSON（判定族 + 观测族各一个尺度）。

    ``name`` 缺省 ``process_monitor_20990101.json``（未来日期 = 天然新鲜）；
    M0-A 新鲜度测试经 ``name`` 注入相对日期文件名（禁 monkeypatch datetime）。
    """
    doc = {
        "process_status": status,
        "local_scan": {
            "family_k": 5,
            "decision_scales": [50],
            "report_only_scales": [10],
            "items": [
                {"scale": 50, "role": "decision", "verdict": decision_verdict},
                {"scale": 10, "role": "report_only", "verdict": report_only_verdict},
            ],
        },
        "uniformity_kl": {
            "wan": {"over_p99_ranges": [{"start_period": 100, "end_period": 120}]}
        },
    }
    p = tmp_path / (name or "process_monitor_20990101.json")
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return p


def _write_config(tmp_path: Path, enabled: bool, mode: str) -> Path:
    p = tmp_path / "cfg.json"
    p.write_text(
        json.dumps({"process_governance": {"enabled": enabled, "mode": mode}},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    return p


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def test_default_mode_is_shadow(tmp_path):
    cfg = load_governance_config(tmp_path / "missing.json")
    assert cfg.enabled is True
    assert cfg.mode == MODE_SHADOW


def test_invalid_mode_falls_back_to_shadow(tmp_path):
    cfg = load_governance_config(_write_config(tmp_path, True, "bogus"))
    assert cfg.mode == MODE_SHADOW, "非法 mode 必须回退 shadow（判定权只由显式配置开启）"


def test_config_reads_valid_values(tmp_path):
    cfg = load_governance_config(_write_config(tmp_path, False, MODE_ENFORCE))
    assert cfg.enabled is False
    assert cfg.mode == MODE_ENFORCE


# ---------------------------------------------------------------------------
# fail-open
# ---------------------------------------------------------------------------
def test_no_report_is_fail_open(tmp_path):
    empty = tmp_path / "empty_results"
    empty.mkdir()
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_ENFORCE), empty)
    assert d.blocked is False, "无过程证据时必须放行（fail-open）"
    assert d.degraded is True
    assert "fail-open" in d.reason


def test_missing_results_dir_is_fail_open(tmp_path):
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_ENFORCE), tmp_path / "nope")
    assert d.blocked is False
    assert d.degraded is True


def test_disabled_never_intervenes(tmp_path):
    _write_report(tmp_path, "anomaly", decision_verdict="anomaly")
    d = evaluate(GovernanceConfig(enabled=False, mode=MODE_ENFORCE), tmp_path)
    assert d.blocked is False
    assert d.in_drift_window is False


# ---------------------------------------------------------------------------
# 影子 / 执行
# ---------------------------------------------------------------------------
def test_normal_status_not_blocked(tmp_path):
    _write_report(tmp_path, "normal")
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_ENFORCE), tmp_path)
    assert d.in_drift_window is False
    assert d.blocked is False
    assert "正常" in d.reason


def test_drift_shadow_does_not_block(tmp_path):
    """影子模式的硬性要求：判定权被剥离，只留痕。"""
    _write_report(tmp_path, "watch", decision_verdict="anomaly")
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_SHADOW), tmp_path)
    assert d.in_drift_window is True
    assert d.blocked is False, "shadow 模式绝不能拦截"
    assert "shadow" in d.reason


def test_drift_enforce_blocks(tmp_path):
    _write_report(tmp_path, "watch", decision_verdict="anomaly")
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_ENFORCE), tmp_path)
    assert d.in_drift_window is True
    assert d.blocked is True
    assert d.triggered_scales == [50]


# ---------------------------------------------------------------------------
# 双族语义
# ---------------------------------------------------------------------------
def test_report_only_scale_does_not_trigger_drift(tmp_path):
    """观测族（W=10/20）即便 anomaly 也不得触发冻结 —— 它无判定权。"""
    _write_report(tmp_path, "normal", decision_verdict="ok", report_only_verdict="anomaly")
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_ENFORCE), tmp_path)
    assert d.in_drift_window is False
    assert d.blocked is False
    assert d.triggered_scales == []


# ---------------------------------------------------------------------------
# 治理卡走非劣效门
# ---------------------------------------------------------------------------
def test_rules_go_through_noninferiority_gate(tmp_path):
    _write_report(tmp_path, "watch", decision_verdict="anomaly")
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_SHADOW), tmp_path)
    assert len(d.rules) == 3
    for r in d.rules:
        gate = r["gate"]
        assert gate["claim_type"] == "non_inferiority"
        assert gate["alpha_eff"] == pytest.approx(0.05 / 3)
        # 影子期无配对数据 -> 诚实判样本不足，绝不伪造
        assert gate["insufficient_sample"] is True
        assert gate["verdict"] == "BELOW_GATE"
        assert r["applied"] is False


# ---------------------------------------------------------------------------
# 台账与前置门
# ---------------------------------------------------------------------------
def test_gate_auto_apply_writes_ledger_and_never_raises(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    _write_report(results, "normal")
    ledger = tmp_path / "ledger.jsonl"
    d = gate_auto_apply(
        GovernanceConfig(enabled=True, mode=MODE_SHADOW),
        results_dir=results,
        ledger_path=ledger,
    )
    assert d.blocked is False
    assert ledger.exists(), "影子期必须留痕（证据累积）"
    lines = [x for x in ledger.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["mode"] == MODE_SHADOW
    assert entry["in_drift_window"] is False


def test_gate_auto_apply_fail_open_on_bad_input(tmp_path):
    """前置门对任何非法输入都必须放行且不抛异常。"""
    d = gate_auto_apply(
        GovernanceConfig(enabled=True, mode=MODE_ENFORCE),
        results_dir=tmp_path / "does_not_exist",
        ledger_path=tmp_path / "ledger.jsonl",
    )
    assert d.blocked is False
    assert d.degraded is True


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------
def test_load_latest_process_monitor_picks_newest(tmp_path):
    (tmp_path / "process_monitor_20220101.json").write_text("{}", encoding="utf-8")
    _write_report(tmp_path, "normal")
    data, src = load_latest_process_monitor(tmp_path)
    assert data is not None
    assert "20990101" in src


def test_load_latest_process_monitor_missing(tmp_path):
    data, src = load_latest_process_monitor(tmp_path / "nope")
    assert data is None
    assert src == ""


def test_load_latest_process_monitor_ignores_cli_report(tmp_path):
    """【A1 补完·第二处】不得把 CLI 人工报告当成「最新过程监控」。

    `scripts/process_monitor_report.py` 的产物是 `process_monitor_report_<date>.json`，
    字典序下 `"…_report_…" > "…_20261024"`（'r' > '2'）⇒ 修复前 `cands[-1]` 恒选它，
    而无期号字段的人工报告一旦被消费为证据，`_evidence_staleness()` 会判
    `STALE_EVIDENCE`，自学习治理链静默降级。本锁即钉死该回归。
    """
    main_chain = _write_report(tmp_path, "normal", name="process_monitor_20261024.json")
    cli_report = tmp_path / "process_monitor_report_20261025.json"
    cli_report.write_text(json.dumps({"process_status": "normal", "params": {"window": 1000}},
                                     ensure_ascii=False), encoding="utf-8")
    data, src = load_latest_process_monitor(tmp_path)
    assert data is not None
    assert src.endswith("process_monitor_20261024.json"), "必须选主链产物"
    assert src == str(main_chain)
    assert "report" not in Path(src).name


def test_load_latest_process_monitor_only_cli_report_returns_none(tmp_path):
    """目录里只有 CLI 报告、无任何主链产物 ⇒ 视为「无过程证据」，不得去读 report。"""
    (tmp_path / "process_monitor_report_20261025.json").write_text(
        json.dumps({"process_status": "normal"}, ensure_ascii=False), encoding="utf-8")
    data, src = load_latest_process_monitor(tmp_path)
    assert data is None
    assert src == ""


def test_drift_windows_extraction(tmp_path):
    p = _write_report(tmp_path, "watch", decision_verdict="anomaly")
    data = json.loads(p.read_text(encoding="utf-8"))
    assert drift_windows(data) == ["wan:100~120"]


# ---------------------------------------------------------------------------
# M0-A 证据新鲜度守卫（真源=文件名日期，容差 1 天；过期证据不支撑冻结）
# ---------------------------------------------------------------------------
def _named(days_ago: int | None) -> str:
    """按相对今天的天数生成 process_monitor 文件名（days_ago=None -> 脏文件名）。"""
    if days_ago is None:
        return "process_monitor_notadate.json"
    d = datetime.now().date() - timedelta(days=days_ago)
    return "process_monitor_%s.json" % d.strftime("%Y%m%d")


@pytest.mark.parametrize("days_ago", [0, 1])
def test_fresh_evidence_behavior_unchanged(tmp_path, days_ago):
    """文件名日期=今天/昨天 -> fresh：degraded=False 且行为与现状完全一致。"""
    _write_report(tmp_path, "watch", decision_verdict="anomaly", name=_named(days_ago))
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_ENFORCE), tmp_path)
    assert d.degraded is False
    assert d.degrade_reason == ""
    assert d.in_drift_window is True
    assert d.blocked is True, "新鲜证据 + enforce + 漂移窗口：既有冻结语义回归不变"


def test_stale_evidence_degrades_but_never_blocks(tmp_path):
    """文件名日期=前天(差 2 天>容差 1) -> degraded=True + STALE_EVIDENCE，
    且 enforce+漂移窗口也 blocked=False（过期证据不支撑冻结，新语义锁死）。"""
    _write_report(tmp_path, "watch", decision_verdict="anomaly", name=_named(2))
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_ENFORCE), tmp_path)
    assert d.degraded is True
    assert "STALE_EVIDENCE" in d.degrade_reason
    assert d.in_drift_window is True
    assert d.blocked is False, "过期证据不支撑冻结（enforce 也不放权）"


def test_dirty_filename_treated_stale_without_raise(tmp_path):
    """脏文件名（无 8 位日期）按过期保守处理：degraded=True、不抛异常。"""
    _write_report(tmp_path, "watch", decision_verdict="anomaly", name=_named(None))
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_ENFORCE), tmp_path)
    assert d.degraded is True
    assert "STALE_EVIDENCE" in d.degrade_reason
    assert d.blocked is False


def test_mtime_is_not_the_truth_source(tmp_path):
    """文件名真源锁：mtime 被设为 30 天前、文件名日期=今天 -> 仍 fresh
    （防实现漂移到 mtime）。"""
    p = _write_report(tmp_path, "watch", decision_verdict="anomaly", name=_named(0))
    old = (datetime.now() - timedelta(days=30)).timestamp()
    os.utime(p, (old, old))
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_ENFORCE), tmp_path)
    assert d.degraded is False
    assert d.blocked is True


@pytest.mark.parametrize("days_ago", [0, 2, None])
def test_shadow_never_blocks_regardless_of_freshness(tmp_path, days_ago):
    """shadow 三态（fresh / stale / 脏文件名）全部 blocked=False（只留痕）。"""
    _write_report(tmp_path, "watch", decision_verdict="anomaly", name=_named(days_ago))
    d = evaluate(GovernanceConfig(enabled=True, mode=MODE_SHADOW), tmp_path)
    assert d.in_drift_window is True
    assert d.blocked is False, "shadow 模式绝不能拦截（与新鲜度无关）"
