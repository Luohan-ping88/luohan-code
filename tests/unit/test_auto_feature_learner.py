"""
T-07 自动特征学习器单元测试（候选生成 / 三重门控 / 无效特征 mask）

覆盖：
  - CandidateGenerator.generate_candidates（纯函数候选变换：滞后/滚动/差分/交互/谐波）
  - SignificanceGate.evaluate（阶段 A OOS 增益门：噪声候选应在 fast-path 被拦截）
  - fdr_bh_correct（FDR-BH 多重比较校正：单调递增 q 值裁决）
  - run_invalid_feature_detection（少列早退 / 纯相关性退化分支）
  - load_invalid_mask / get_invalid_features / get_passed_discoveries（mask/discovery 读写契约）
"""

import json

import numpy as np
import pandas as pd

import src.core.features.auto_feature_learner as afl
from src.core.features.auto_feature_learner import (
    CandidateGenerator,
    CandidateResult,
    SignificanceGate,
    fdr_bh_correct,
    get_invalid_features,
    get_passed_discoveries,
    load_invalid_mask,
    run_invalid_feature_detection,
)


def _make_df(n=120, seed=0):
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {
            "period": [str(2026001 + i) for i in range(n)],
            "wan": rng.integers(0, 10, n),
            "qian": rng.integers(0, 10, n),
            "bai": rng.integers(0, 10, n),
            "shi": rng.integers(0, 10, n),
            "ge": rng.integers(0, 10, n),
        }
    )


# ───────────────────────────────────────────────────────────────────────────
# CandidateGenerator
# ───────────────────────────────────────────────────────────────────────────
class TestCandidateGenerator:
    def test_returns_dataframes_with_single_col(self):
        df = _make_df()
        cands = CandidateGenerator.generate_candidates(df)
        assert len(cands) > 0
        for c in cands:
            assert isinstance(c, pd.DataFrame)
            assert c.shape[1] == 1
            assert list(c.columns)[0].startswith("cand_")

    def test_default_cap(self):
        df = _make_df()
        cands = CandidateGenerator.generate_candidates(df)
        assert len(cands) <= 60

    def test_max_candidates_truncation(self):
        df = _make_df()
        cands = CandidateGenerator.generate_candidates(df, max_candidates=5)
        assert len(cands) == 5

    def test_empty_when_no_position_cols(self):
        df = pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]})
        assert CandidateGenerator.generate_candidates(df) == []


# ───────────────────────────────────────────────────────────────────────────
# SignificanceGate.evaluate
# ───────────────────────────────────────────────────────────────────────────
class TestSignificanceGate:
    def test_noise_candidate_rejected_fast_path(self):
        df = _make_df(n=80)
        gate = SignificanceGate()
        base_X = df[["wan", "qian", "bai"]].astype(float)
        # 纯随机噪声候选，与 y 无关
        cand = pd.Series(np.random.default_rng(1).random(80), name="cand_noise")
        y = df["ge"].astype(int)
        res = gate.evaluate(base_X, cand, y, pos="ge")
        assert isinstance(res, CandidateResult)
        assert res.name == "cand_noise"
        # 噪声候选必须被三重门拦截（fast-path 或置换门），最终 passed=False
        assert res.passed is False
        assert res.note != ""

    def test_returns_result_object(self):
        df = _make_df(n=60)
        gate = SignificanceGate()
        base_X = df[["wan", "qian"]].astype(float)
        cand = df["bai"].astype(float).rename("cand_bai")
        y = df["ge"].astype(int)
        res = gate.evaluate(base_X, cand, y, pos="ge")
        assert isinstance(res, CandidateResult)
        assert res.transform_type == "auto"

    def test_default_n_perm_resolves_permutation_threshold(self):
        # 【第八轮 2026-12-03 门控审计】n_perm 默认必须能分辨 permutation_p=0.01：
        # 最小可分辨 p=1/n_perm，若 n_perm=50 → 1/50=0.02 > 0.01，门实际上不可达。
        gate = SignificanceGate()
        assert gate.n_perm >= 200
        assert 1.0 / gate.n_perm <= gate.permutation_p


# ───────────────────────────────────────────────────────────────────────────
# fdr_bh_correct
# ───────────────────────────────────────────────────────────────────────────
class TestFdrBhCorrect:
    def test_all_passed_stay_passed(self):
        results = [
            CandidateResult(name="a", transform_type="auto", perm_p=0.001, passed=True),
            CandidateResult(name="b", transform_type="auto", perm_p=0.002, passed=True),
        ]
        out = fdr_bh_correct(results)
        assert all(r.passed for r in out)

    def test_monotonic_rejection(self):
        # 两个候选 perm_p=[0.03, 0.04]，m=2：
        #   i=1 (0.03): q=0.03*2/1=0.06 >= 0.05 → 拦截
        #   i=2 (0.04): q=0.04*2/2=0.04 <  0.05 → 通过
        results = [
            CandidateResult(name="hi", transform_type="auto", perm_p=0.03, passed=True),
            CandidateResult(name="lo", transform_type="auto", perm_p=0.04, passed=True),
        ]
        out = fdr_bh_correct(results)
        by_name = {r.name: r for r in out}
        assert by_name["hi"].passed is False
        assert by_name["lo"].passed is True

    def test_no_passed_returns_unchanged(self):
        results = [CandidateResult(name="x", transform_type="auto", perm_p=0.5, passed=False)]
        out = fdr_bh_correct(results)
        assert out == results

    def test_q_threshold_is_honored(self):
        # 【第八轮 2026-12-03 门控审计】q_threshold 参数化后必须真正生效：
        # 候选 perm_p=[0.04]，m=1 → q=0.04。默认 0.05 通过；收紧到 0.01 应拦截。
        results = [CandidateResult(name="a", transform_type="auto", perm_p=0.04, passed=True)]
        assert fdr_bh_correct(results)[0].passed is True
        assert fdr_bh_correct(results, q_threshold=0.01)[0].passed is False


# ───────────────────────────────────────────────────────────────────────────
# run_invalid_feature_detection
# ───────────────────────────────────────────────────────────────────────────
class TestInvalidFeatureDetection:
    def test_few_cols_returns_empty_report(self):
        # 特征列 < 10 → 早退，不训练，返回空报告
        X = pd.DataFrame(np.random.default_rng(0).random((50, 5)), columns=[f"f{i}" for i in range(5)])
        report = run_invalid_feature_detection(X, y=None, write_mask=False)
        assert report.invalid_features == []

    def test_correlation_degenerate_branch(self):
        # 无 y：纯相关性退化分支（不训练模型）
        rng = np.random.default_rng(2)
        cols = [f"f{i}" for i in range(20)]
        X = pd.DataFrame(rng.random((60, 20)), columns=cols)
        report = run_invalid_feature_detection(X, y=None, write_mask=False)
        assert isinstance(report, object)
        assert hasattr(report, "invalid_features")
        # 随机数据难以出现 >0.95 相关，通常空；仅验证不抛异常且结构正确
        assert isinstance(report.invalid_features, list)


# ───────────────────────────────────────────────────────────────────────────
# mask / discovery 读写契约
# ───────────────────────────────────────────────────────────────────────────
class TestMaskDiscoveryIO:
    def test_load_invalid_mask_missing(self, tmp_path, monkeypatch):
        p = tmp_path / "invalid_feature_mask.json"
        monkeypatch.setattr(afl, "INVALID_MASK_PATH", p)
        assert load_invalid_mask() is None
        assert get_invalid_features() == []

    def test_invalid_features_roundtrip(self, tmp_path, monkeypatch):
        p = tmp_path / "invalid_feature_mask.json"
        monkeypatch.setattr(afl, "INVALID_MASK_PATH", p)
        payload = {
            "version": "1.0",
            "invalid_features": ["f_a", "f_b"],
            "n_invalid": 2,
            "created_at": "2026-09-08T00:00:00",
        }
        p.write_text(json.dumps(payload), encoding="utf-8")
        assert load_invalid_mask()["invalid_features"] == ["f_a", "f_b"]
        assert get_invalid_features() == ["f_a", "f_b"]

    def test_passed_discoveries_roundtrip(self, tmp_path, monkeypatch):
        p = tmp_path / "auto_feature_discoveries.json"
        monkeypatch.setattr(afl, "DISCOVERIES_PATH", p)
        payload = {
            "version": "1.0",
            "n_candidates": 2,
            "n_passed": 1,
            "candidates": [
                {"name": "cand_x", "passed": True},
                {"name": "cand_y", "passed": False},
            ],
        }
        p.write_text(json.dumps(payload), encoding="utf-8")
        assert get_passed_discoveries() == ["cand_x"]
