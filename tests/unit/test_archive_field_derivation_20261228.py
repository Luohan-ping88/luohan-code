"""归档字段一致性修复回归锁（2026-12-28 观测审计 P0）。

生产 2026347/ge 的 ``top_k`` 与 ``fused_probs`` 不一致（实际开奖 5），按旧值
对账会把命中记成 miss。本锁固定：
1. ``save_prediction`` 写时由 fused_probs 派生 top_k/probabilities，
   原交付值保留在 ``top_k_delivered``；
2. ``precomputed_reuse`` 遇到同类字段错配拒绝复用；
3. 修复脚本按 fused 重写并保留交付口径/修复事件；
4. 冷启动（无最新预测期号）也能用 processed 上界发现尾部断号。
"""

from __future__ import annotations

import json

import pytest

import scripts.prediction_archive as pa
from src.app.analyze_and_send import _archive_fields_self_consistent

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _fused_with_5_in_top8():
    """构造与审计 2026347 等价的分布：top-8 含 5，不含 8。"""
    return [0.055, 0.09, 0.12, 0.14, 0.11, 0.07, 0.10, 0.13, 0.065, 0.08]


def _preds_with(ge_top_k, fused):
    preds = {}
    for pos in POSITIONS:
        preds[pos] = {
            "top_k": ge_top_k if pos == "ge" else [0, 1, 2, 3, 4, 5, 6, 7],
            "probabilities": [0.1] * 8,
            "fused_probs": fused if pos == "ge" else [],
            "uncertainty": 0.9,
            "weights_used": {},
        }
    return preds


def test_stable_top8_is_deterministic_with_ties():
    fused = [0.1] * 10
    assert pa.stable_top8_from_fused(fused) == list(range(8))
    assert pa.stable_top8_from_fused([0.1] * 9) is None


class TestSavePredictionDerivation:
    def test_mismatched_topk_is_repaired_and_delivered_kept(self, monkeypatch, tmp_path):
        saved = {}
        monkeypatch.setattr(pa, "_load_archive", lambda: {})
        monkeypatch.setattr(pa, "_save_archive", lambda a: (saved.update(a), True)[1])
        monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path)
        monkeypatch.setattr(pa, "_with_param_snapshot", lambda x: x)

        rec = pa.save_prediction(
            "2099101",
            _preds_with([3, 7, 2, 4, 6, 1, 9, 8], _fused_with_5_in_top8()),
        )
        ge = rec["predictions"]["ge"]
        assert ge["top_k"] == [3, 7, 2, 4, 6, 1, 9, 5]
        assert ge["top_k_delivered"] == [3, 7, 2, 4, 6, 1, 9, 8]
        assert ge["field_consistency"] == "repaired"
        # probabilities 与派生 top_k 同源
        assert [round(p, 4) for p in ge["probabilities"]] == [
            round(_fused_with_5_in_top8()[i], 4) for i in ge["top_k"]
        ]

    def test_consistent_topk_is_ok_without_delivered(self, monkeypatch, tmp_path):
        saved = {}
        monkeypatch.setattr(pa, "_load_archive", lambda: {})
        monkeypatch.setattr(pa, "_save_archive", lambda a: (saved.update(a), True)[1])
        monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path)
        monkeypatch.setattr(pa, "_with_param_snapshot", lambda x: x)
        rec = pa.save_prediction(
            "2099102",
            _preds_with([3, 7, 2, 4, 6, 1, 9, 5], _fused_with_5_in_top8()),
        )
        ge = rec["predictions"]["ge"]
        assert ge["field_consistency"] == "ok"
        assert ge["top_k_delivered"] is None

    def test_missing_fused_keeps_delivered(self, monkeypatch, tmp_path):
        saved = {}
        monkeypatch.setattr(pa, "_load_archive", lambda: {})
        monkeypatch.setattr(pa, "_save_archive", lambda a: (saved.update(a), True)[1])
        monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path)
        monkeypatch.setattr(pa, "_with_param_snapshot", lambda x: x)
        preds = _preds_with([0, 1, 2, 3, 4, 5, 6, 7], [])
        rec = pa.save_prediction("2099103", preds)
        assert rec["predictions"]["ge"]["field_consistency"] == "unavailable"
        assert rec["predictions"]["ge"]["top_k"] == [0, 1, 2, 3, 4, 5, 6, 7]


class TestPrecomputedReuseGate:
    def test_mismatched_fields_rejected(self):
        raw = _preds_with([3, 7, 2, 4, 6, 1, 9, 8], _fused_with_5_in_top8())
        assert _archive_fields_self_consistent(raw) is False

    def test_consistent_fields_accepted(self):
        raw = _preds_with([3, 7, 2, 4, 6, 1, 9, 5], _fused_with_5_in_top8())
        assert _archive_fields_self_consistent(raw) is True

    def test_missing_fused_is_accepted_for_backward_compat(self):
        raw = _preds_with([0, 1, 2, 3, 4, 5, 6, 7], [])
        assert _archive_fields_self_consistent(raw) is True


class TestRepairScript:
    def _archive(self):
        return {
            "2099201": {
                "period": 2099201,
                "reconciled": True,
                "actual": {"wan": 1, "qian": 2, "bai": 3, "shi": 4, "ge": 5},
                "hits": {
                    "ge": {"top8": 0, "top5": 0, "top3": 0},
                },
                "predictions": {
                    "ge": {
                        "top_k": [3, 7, 2, 4, 6, 1, 9, 8],
                        "probabilities": [0.055, 0.09, 0.12, 0.14, 0.11, 0.07, 0.13, 0.065],
                        "fused_probs": _fused_with_5_in_top8(),
                    }
                },
            }
        }

    def test_dry_run_does_not_modify(self, tmp_path):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "repair_arch", pa.__file__.replace("prediction_archive.py",
                                               "repair_archive_field_consistency.py")
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        archive = self._archive()
        mism = mod.find_mismatches(archive)
        assert len(mism) == 1
        assert mism[0]["new_top_k"] == [3, 7, 2, 4, 6, 1, 9, 5]
        assert archive["2099201"]["predictions"]["ge"]["top_k"] == [
            3, 7, 2, 4, 6, 1, 9, 8
        ]

        applied = mod.apply_repairs(archive, mism)
        ge = archive["2099201"]["predictions"]["ge"]
        assert ge["top_k"] == [3, 7, 2, 4, 6, 1, 9, 5]
        assert ge["top_k_delivered"] == [3, 7, 2, 4, 6, 1, 9, 8]
        assert ge["field_consistency"] == "repaired"
        assert archive["2099201"]["hits"]["ge"]["top8"] == 1
        assert applied[0]["event"]["old_hits"]["top8"] == 0


class TestUnifiedTop8Criterion:
    """2026-12-28 二次修复：审计/修复/写时统一 O-59 判据（集合相等）。"""

    def test_membership_mismatch_under_exact_tie_is_invalid(self):
        fused = [0.1] * 10
        # 全并列时旧判据只看边界，会放行「成员不同」的集合；O-59 要求集合相等。
        assert pa.top8_matches_fused(fused, [4, 5, 6, 7, 8, 9, 0, 1]) is False

    def test_order_only_permutation_is_valid(self):
        fused = [0.1] * 10
        assert pa.top8_matches_fused(fused, [1, 0, 2, 3, 4, 5, 6, 7]) is True

    def test_derive_repairs_membership_mismatch_and_keeps_delivered(self):
        fused = [0.1] * 10
        tk, probs, delivered, status = pa.derive_archive_fields(
            [4, 5, 6, 7, 8, 9, 0, 1], [0.1] * 8, fused
        )
        assert status == "repaired"
        assert tk == list(range(8))
        assert delivered == [4, 5, 6, 7, 8, 9, 0, 1]
        assert probs == [0.1] * 8

    def test_audit_and_repair_agree_on_same_archive(self, tmp_path):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "repair_arch2", pa.__file__.replace("prediction_archive.py",
                                                "repair_archive_field_consistency.py")
        )
        rp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rp)

        from scripts import audit_archive_consistency as audit

        archive = {
            "2026347": {
                "period": 2026347,
                "predictions": {
                    "ge": {
                        "fused_probs": [0.1] * 10,
                        "top_k": [4, 5, 6, 7, 8, 9, 0, 1],
                        "probabilities": [0.1] * 8,
                    }
                },
            }
        }
        audit_bad = audit.scan_fields(archive)
        repair_bad = rp.find_mismatches(archive)
        assert len(audit_bad) == 1, audit_bad
        assert len(repair_bad) == 1, repair_bad
        assert audit_bad[0]["error"] == "top_k_not_derived_from_fused"

        rp.apply_repairs(archive, repair_bad)
        ge = archive["2026347"]["predictions"]["ge"]
        assert ge["top_k"] == list(range(8))
        assert ge["top_k_delivered"] == [4, 5, 6, 7, 8, 9, 0, 1]
        assert audit.scan_fields(archive) == []


class TestColdStartContinuity:
    def test_processed_upper_bound_detects_tail_gap(self):
        arch = {"2026319": {"period": 2026319}}
        r = pa.check_archive_gap(arch, None, processed_max_period=2026347)
        assert r["ok"] is False
        assert r["missing"][0] == 2026320 and r["missing"][-1] == 2026347
        assert r["upper_bound_source"] == "processed"

    def test_processed_upper_bound_passes_when_archive_current(self):
        arch = {"2026347": {"period": 2026347}, "2026348": {"period": 2026348}}
        r = pa.check_archive_gap(arch, None, processed_max_period=2026347)
        assert r["ok"] is True

    def test_no_bounds_keeps_legacy_skip(self):
        r = pa.check_archive_gap({"2026319": {}}, None)
        assert r["ok"] is True and "跳过" in r["reason"]


class TestContinuityArtifact:
    def test_audit_writes_json(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pa, "_load_archive", lambda: {"2026347": {"period": 2026347}})
        out = tmp_path / "continuity.json"
        r = pa.audit_archive_continuity(
            processed_csv=None, latest_prediction_period=2026347, out_path=out
        )
        assert r["ok"] is True
        assert json.loads(out.read_text(encoding="utf-8"))["ok"] is True


class TestTop8NegativeGuards:
    """统一判据的「拒绝」半边：畸形 top_k 一律判无效。

    写时/审计/修复都调这一个判据；漏拒会让损坏归档被当成合规（命中率虚高）。
    """

    @pytest.mark.parametrize(
        "top_k",
        [
            None,                      # 非 list/tuple
            (0, 1, 2, 3, 4, 5, 6),     # 长度不足
            [0, 1, 2, 3, 4, 5, 6, 6],  # 元素重复
            [0, 1, 2, 3, 4, 5, 6, "x"],  # 非整数
            [0, 1, 2, 3, 4, 5, 6, 10],   # 越界（>9）
        ],
    )
    def test_malformed_selection_is_invalid(self, top_k):
        assert pa.top8_matches_fused([0.1] * 10, top_k) is False

    def test_non_monotonic_order_is_invalid(self):
        """成员集合正确但次序明显违背概率：必须拒（并列只放宽次序，不放宽错序）。"""
        fused = [0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1, 0.0]
        assert pa.top8_matches_fused(fused, list(range(8))) is True
        assert pa.top8_matches_fused(fused, [1, 0, 2, 3, 4, 5, 6, 7]) is False
