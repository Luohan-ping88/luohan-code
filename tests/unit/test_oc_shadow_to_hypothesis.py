#!/usr/bin/env python3
"""test_oc_shadow_to_hypothesis.py — 影子赛道→假设池自动生成器回归锁。

覆盖（深审缺口②）：
  - fail-closed：源缺失/损坏时显式 reason + 0 条；
  - 终态转化路由：PROMOTED→superiority/testing，DEMOTED→rejected，RESET→parked；
  - 在跑（ACTIVE/QUEUED）跳过；
  - 幂等：重复执行不产生重复条目（sh2h-<track_id> 锚点）；
  - 只读影子：源文件内容前后不变；
  - flush 落盘至 tmp repo_root（零生产写入）。
"""
import hashlib
import json
from pathlib import Path

import pytest

from src.core.observability.oc_decision import (
    CLAIM_SUPERIORITY,
    HYP_PARKED,
    HYP_REJECTED,
    HYP_TESTING,
    HypothesisPool,
)
from src.core.observability.oc_shadow_to_hypothesis import (
    SCHEMA_VERSION,
    convert_tracks_to_hypotheses,
    load_shadow_track_seeds,
    run_shadow_to_hypothesis,
)


def _make_registry(tmp_path: Path, tracks: list[dict]) -> Path:
    p = tmp_path / "models" / "shadow_tracks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"tracks": tracks, "queue": []}, ensure_ascii=False), encoding="utf-8")
    return p


def _track(tid: str, status: str, obs=None) -> dict:
    return {
        "track_id": tid,
        "site_id": "d2",
        "hypothesis": f"hyp-{tid}",
        "created_period": 2026200,
        "hit_spec": "top8_5pos",
        "p0": 0.8,
        "looks": [10, 20, 30],
        "alpha_tier": "alpha=0.050(M=1)",
        "crit": [3, 5, 7],
        "status": status,
        "observations": obs or [],
        "preregistered": True,
        "shared_with": [],
        "created_at": 1.0,
        "last_updated": 2.0,
        "note": "",
    }


def test_s1_missing_source_fail_closed(tmp_path):
    out = load_shadow_track_seeds(repo_root=tmp_path)
    assert out["present"] is False
    assert "尚未创建" in out["reason"]
    assert out["tracks"] == []


def test_s2_terminal_conversion_routes(tmp_path):
    p = _make_registry(
        tmp_path,
        [
            _track("T1", "PROMOTED", obs=[[2026201, True], [2026202, False], [2026203, True]]),
            _track("T2", "DEMOTED", obs=[[2026201, False]] * 10),
            _track("T3", "RESET"),
        ],
    )
    seeds = load_shadow_track_seeds(repo_root=tmp_path, source_path=p)
    assert seeds["present"] is True
    assert len(seeds["tracks"]) == 3
    pool = HypothesisPool(repo_root=tmp_path)
    stats = convert_tracks_to_hypotheses(pool, seeds["tracks"])
    assert stats["added"] == 3 and stats["skipped"] == 0
    by_id = {it["hypothesis_id"]: it for it in pool.list()}
    assert by_id["sh2h-T1"]["status"] == HYP_TESTING
    assert by_id["sh2h-T1"]["claim_type"] == CLAIM_SUPERIORITY
    assert by_id["sh2h-T2"]["status"] == HYP_REJECTED
    assert by_id["sh2h-T3"]["status"] == HYP_PARKED
    # 观测统计搬运正确（PROMOTED 3 期 2 中）
    assert by_id["sh2h-T1"]["meta_evidence"]["n_observations"] == 3
    assert by_id["sh2h-T1"]["meta_evidence"]["n_hits"] == 2
    # 审计溯源事件
    assert any(h.get("event") == "shadow_terminal_ingest" for h in by_id["sh2h-T1"]["history"])


def test_s3_active_queued_skipped(tmp_path):
    p = _make_registry(tmp_path, [_track("TA", "ACTIVE"), _track("TQ", "QUEUED")])
    seeds = load_shadow_track_seeds(repo_root=tmp_path, source_path=p)
    assert seeds["tracks"] == []
    assert seeds["summary"] == {"ACTIVE": 1, "QUEUED": 1}


def test_s4_idempotent_rerun(tmp_path):
    p = _make_registry(tmp_path, [_track("T1", "PROMOTED"), _track("T2", "DEMOTED")])
    seeds = load_shadow_track_seeds(repo_root=tmp_path, source_path=p)
    pool = HypothesisPool(repo_root=tmp_path)
    first = convert_tracks_to_hypotheses(pool, seeds["tracks"])
    second = convert_tracks_to_hypotheses(pool, seeds["tracks"])
    assert first["added"] == 2
    assert second["added"] == 0 and second["updated"] == 2
    assert len(pool.list()) == 2  # 绝不产生重复条目


def test_s5_corrupted_source_fail_closed(tmp_path):
    p = tmp_path / "models" / "shadow_tracks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not-json", encoding="utf-8")
    out = load_shadow_track_seeds(repo_root=tmp_path, source_path=p)
    assert out["present"] is False
    assert "损坏" in out["reason"]


def test_s6_run_end_to_end_flush_to_tmp(tmp_path):
    p = _make_registry(tmp_path, [_track("T1", "PROMOTED", obs=[[1, True]])])
    out = run_shadow_to_hypothesis(repo_root=tmp_path, source_path=p, flush=True)
    assert out["seeds_present"] is True
    assert out["convert"]["added"] == 1
    assert out["flushed"] is True
    pool_file = tmp_path / "logs" / "oc_decisions" / "hypotheses.json"
    assert pool_file.exists()
    data = json.loads(pool_file.read_text(encoding="utf-8"))
    assert data["count"] == 1
    assert data["hypotheses"][0]["hypothesis_id"] == "sh2h-T1"
    # flush 的 payload 由 HypothesisPool 自管 schema（桥不改 pool 格式）
    assert data["schema_version"] == "oc.decision/1.0"


def test_s7_shadow_source_never_written(tmp_path):
    p = _make_registry(tmp_path, [_track("T1", "PROMOTED")])
    before = hashlib.md5(p.read_bytes()).hexdigest()
    run_shadow_to_hypothesis(repo_root=tmp_path, source_path=p, flush=True)
    after = hashlib.md5(p.read_bytes()).hexdigest()
    assert before == after  # 影子登记表只读，零改写


def test_s8_run_without_tracks_no_flush(tmp_path):
    out = run_shadow_to_hypothesis(repo_root=tmp_path, flush=True)
    assert out["seeds_present"] is False
    assert out["flushed"] is False
    assert not (tmp_path / "logs" / "oc_decisions" / "hypotheses.json").exists()


def test_s9_no_prediction_metric_keys_in_evidence(tmp_path):
    """meta_evidence 键集合冻结：只搬运影子预注册结构与观测计数（§3.7.6 纪律）。"""
    p = _make_registry(tmp_path, [_track("T1", "PROMOTED")])
    seeds = load_shadow_track_seeds(repo_root=tmp_path, source_path=p)
    pool = HypothesisPool(repo_root=tmp_path)
    convert_tracks_to_hypotheses(pool, seeds["tracks"])
    ev = pool.list()[0]["meta_evidence"]
    forbidden = {"top8", "hit_rate", "accuracy", "auc", "win", "中奖"}
    assert not (forbidden & set(ev.keys()))
    assert set(ev.keys()) == {
        "origin", "track_id", "site_id", "shadow_status", "created_period",
        "hit_spec", "p0", "looks", "alpha_tier", "n_observations", "n_hits", "note",
    }


def test_s10_invalid_status_defensive_skip():
    pool = HypothesisPool(repo_root=Path.cwd() / "__nonexistent_root__")
    stats = convert_tracks_to_hypotheses(pool, [{"track_id": "X", "status": "WEIRD"}])
    assert stats["skipped"] == 1 and stats["added"] == 0


# ── 批次一：rejected_proposal_score 真实数据源 ──


def test_r1_rejection_score_no_tracks(tmp_path):
    from src.core.observability.oc_shadow_to_hypothesis import rejected_proposal_score_from_tracks

    out = rejected_proposal_score_from_tracks(repo_root=tmp_path)
    assert out["available"] is False
    assert out["score"] is None
    assert "不可用" in out["note"]


def test_r2_rejection_score_with_demoted(tmp_path):
    from src.core.observability.oc_shadow_to_hypothesis import rejected_proposal_score_from_tracks

    _make_registry(
        tmp_path,
        [
            _track("D1", "DEMOTED", obs=[[1, True], [2, False], [3, False], [4, True]]),
            _track("D2", "DEMOTED", obs=[[1, False], [2, False]]),
            _track("P1", "PROMOTED", obs=[[1, True]]),  # 非 DEMOTED 不计入
        ],
    )
    out = rejected_proposal_score_from_tracks(repo_root=tmp_path)
    assert out["available"] is True
    assert out["n_rejected_tracks"] == 2
    assert out["total_obs"] == 6 and out["total_hits"] == 2
    assert out["hit_rate"] == pytest.approx(2 / 6)
    assert out["score"] == pytest.approx(2 / 6)
    assert out["mean_p0"] == pytest.approx(0.8)


def test_r3_rejection_demoted_without_obs_pending(tmp_path):
    from src.core.observability.oc_shadow_to_hypothesis import rejected_proposal_score_from_tracks

    _make_registry(tmp_path, [_track("D1", "DEMOTED")])
    out = rejected_proposal_score_from_tracks(repo_root=tmp_path)
    assert out["available"] is False
    assert out["score"] is None
    assert "pending" in out["note"]
