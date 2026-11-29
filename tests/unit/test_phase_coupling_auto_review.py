"""耦合振子自动复核入口测试（纯临时路径，零生产写入）。

验收：牙齿失败 STOP / 样本不足 NO_CHANGE / 相干 PROMOTE / 噪声 ROLLBACK / apply 只改临时 config。
"""
from __future__ import annotations

import json

from scripts.supervisor.phase_coupling_auto_review import (
    apply_config,
    decide,
    persistence_scan,
    read_history,
)

DIMS = ["a", "b", "c", "d", "e", "f"]


def _rows(scheme: str, n: int = 8) -> list[dict[str, str]]:
    if scheme == "pass":
        return [{d: "PASS" for d in DIMS} for _ in range(n)]
    if scheme == "flip":
        return [{(d): ("PASS" if (i + k) % 2 == 0 else "FAIL") for k, d in enumerate(DIMS)}
                for i in range(n)]
    return []


class TestDecide:
    def test_no_history_insufficient(self):
        r = decide([], enabled=False)
        assert r["verdict"] == "INSUFFICIENT"
        assert r["action"] == "NO_CHANGE"
        assert r["evidence"]["teeth_ok"] is True

    def test_below_min_insufficient(self):
        r = decide(_rows("pass", 7), enabled=False)
        assert r["verdict"] == "INSUFFICIENT" and r["action"] == "NO_CHANGE"

    def test_coherent_promote(self):
        r = decide(_rows("pass", 8), enabled=False)
        assert r["verdict"] == "QUALIFIED" and r["action"] == "PROMOTE"
        assert r["evidence"]["persistence"]["frac_qualified"] == 1.0
        assert r["evidence"]["mean_omega"] == 0.0

    def test_coherent_already_on_no_change(self):
        r = decide(_rows("pass", 8), enabled=True)
        assert r["verdict"] == "QUALIFIED" and r["action"] == "NO_CHANGE"

    def test_noisy_rollback_when_on(self):
        r = decide(_rows("flip", 8), enabled=True)
        assert r["verdict"] == "NOT_QUALIFIED" and r["action"] == "ROLLBACK"
        assert r["evidence"]["mean_omega"] > 0.9

    def test_noisy_stays_off(self):
        r = decide(_rows("flip", 8), enabled=False)
        assert r["verdict"] == "NOT_QUALIFIED" and r["action"] == "NO_CHANGE"


class TestPersistence:
    def test_all_aligned(self):
        omega: dict[str, float] = {}
        p = persistence_scan(_rows("pass", 8), omega, 0.75)
        assert p["mean_r"] == 1.0 and p["frac_qualified"] == 1.0 and p["n"] == 8

    def test_empty(self):
        p = persistence_scan([], {}, 0.75)
        assert p["n"] == 0 and p["frac_qualified"] == 0.0


class TestHistoryRead:
    def test_corrupt_ignored(self, tmp_path):
        p = tmp_path / "h.jsonl"
        p.write_text('{"verdicts":{"a":"PASS"}}\nBAD\n{"no":"verdicts"}\n', encoding="utf-8")
        assert read_history(p) == [{"a": "PASS"}]


class TestApply:
    def test_apply_only_touches_given_config(self, tmp_path):
        cfg = tmp_path / "cfg.json"
        cfg.write_text(json.dumps({"closed_loop_auto_action": {"phase_coupling": {"enabled": False}}}),
                       encoding="utf-8")
        backup = apply_config(cfg, True)
        d = json.loads(cfg.read_text(encoding="utf-8"))
        assert d["closed_loop_auto_action"]["phase_coupling"]["enabled"] is True
        assert backup.endswith(".json")
