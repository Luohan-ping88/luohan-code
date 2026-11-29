"""W1 回归锁：巡检产物**追加式历史留存**（跨轮可比 / 与台账解耦 / 失败不静默）。

背景：report 与 bus 每轮**覆盖写**，跨轮比对原须手工 ``cp`` 快照（自动化记忆在册的绕过手法）。
本批新增 ``--out/oc_apply_report_history.jsonl``（每轮一行紧凑摘要）⇒ 跨轮 diff 退化为 ``tail -2``。

锁的性质：
  - 每轮**恰好追加一行**，且 ``run_id`` 唯一；
  - 行内自解释（rc / provider / apply_enabled / per_actuator 摘要）；
  - 与台账**解耦**：写历史不影响 ``applied_count`` 判据、不创建台账；
  - 路径**派生自 ``--out``**（不得内联绝对/生产路径 ⇒ 否则测试会踩 O-8 生产零写入哨兵）；
  - 写失败 ⇒ stderr 留痕 + ``rc=3``（**不得静默**）。
纯只读；不 import monitor.*。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import scripts.run_oc_apply as probe  # noqa: E402


def _rows(out: Path) -> list:
    p = out / probe.HISTORY_REL
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    return repo


def test_w1_history_path_is_relative_and_out_scoped():
    """路径纪律：相对路径（由 ``--out`` 派生）；不得写死绝对/生产路径。"""
    assert not Path(probe.HISTORY_REL).is_absolute()
    assert probe.HISTORY_REL.name.endswith(".jsonl")


def test_w1_history_appends_one_line_per_run(tmp_path):
    repo, out = _repo(tmp_path), tmp_path / "out"
    assert probe.main(["--repo", str(repo), "--out", str(out)]) == 0
    assert len(_rows(out)) == 1                      # 首轮：1 行
    assert probe.main(["--repo", str(repo), "--out", str(out)]) == 0
    rows = _rows(out)
    assert len(rows) == 2, "每轮应恰好追加一行（覆盖写回归会掉到 1 行）"
    assert rows[0]["run_id"] != rows[1]["run_id"]    # 轮次可区分
    for r in rows:
        assert r["schema_version"] == probe._HISTORY_SCHEMA_VERSION
        assert r["rc"] == 0 and r["applied_count"] == 0 and r["n_passed"] == 0
        assert r["provider"] == "null" and r["apply_enabled"] is False
        assert isinstance(r["per_actuator"], dict) and r["per_actuator"]
        assert r["ts_iso"]


def test_w1_history_does_not_touch_ledger(tmp_path):
    """与零写回校验**解耦**：写历史不得创建/改动审计台账。"""
    repo, out = _repo(tmp_path), tmp_path / "out"
    probe.main(["--repo", str(repo), "--out", str(out)])
    assert (out / probe.HISTORY_REL).exists()
    assert not (repo / probe.LEDGER_REL).exists()


def test_w1_history_record_shape():
    """行 schema 自解释：per_actuator 摘要须含 W2/W3 新字段。"""
    decisions = {"regime": {
        "double_gate_passed": False, "applied": False, "blocked_by": "double_gate",
        "gate2_status": "wired",
        "detail": {
            "classification": {"overall": "INCONCLUSIVE_LOW_POWER"},
            "power": {"gate1_mde": 0.125, "gate2_mde": 0.637,
                      "gate2_mde_basis": "max(closed_form, offline_anchor)", "n_nonzero": 20},
            "admission_gate": {"verdict": "BELOW_GATE"},
        },
    }}
    rec = probe._history_record("rid0", 3, decisions, provider="file",
                                apply_enabled=False, generated_at="T")
    assert rec["rc"] == 3 and rec["n_actuators"] == 1
    assert rec["n_passed"] == 0 and rec["applied_count"] == 0
    pa = rec["per_actuator"]["regime"]
    assert pa["overall"] == "INCONCLUSIVE_LOW_POWER"
    assert pa["gate2_status"] == "wired"
    assert pa["gate2_mde"] == 0.637 and pa["n_nonzero"] == 20
    assert pa["gate2_mde_basis"].startswith("max(")
    assert pa["admission_verdict"] == "BELOW_GATE"


def test_w1_history_write_failure_not_silent(tmp_path, capsys, monkeypatch):
    """落盘失败 ⇒ stderr 留痕 + rc=3（可审计面退化不得静默）。"""
    repo, out = _repo(tmp_path), tmp_path / "out"

    def boom(*a, **k):
        raise RuntimeError("hist-boom")

    monkeypatch.setattr(probe, "_history_record", boom)
    rc = probe.main(["--repo", str(repo), "--out", str(out)])

    err = capsys.readouterr().err
    assert "历史留存" in err and "hist-boom" in err
    assert rc == 3
