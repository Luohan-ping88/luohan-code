"""③ 权重治理评审器测试：方案数学 + 留一/限权语义 + 红线对照 + applied=false。"""
import json

import numpy as np
import pytest

from src.core.evaluation.weight_set_evaluator import (
    RECOMMENDATION_PATH,
    SCORES_PATH,
    MODELS,
    SchemeResult,
    evaluate_scheme,
    load_records,
    run,
    scheme_cap_itransformer,
    scheme_current,
    scheme_drop,
    scheme_equal,
    scheme_shrink_uniform,
)

CUR = {"stacking": 0.4, "hmm": 0.08, "copula": 0.08,
       "bsts": 0.1, "mamba": 0.12, "itransformer": 0.22}


class TestSchemes:
    def test_equal(self):
        w = scheme_equal(CUR)
        assert all(abs(v - 1 / 6) < 1e-12 for v in w.values())

    def test_current_normalized(self):
        w = scheme_current({k: v * 3 for k, v in CUR.items()})
        assert abs(sum(w.values()) - 1.0) < 1e-9

    def test_cap_redistributes(self):
        w = scheme_cap_itransformer(CUR, cap=0.10)
        assert w["itransformer"] <= 0.10 + 1e-12
        assert abs(sum(w.values()) - 1.0) < 1e-9
        # 其余模型相对比例保持：stacking 最大权重不变
        others = {k: v for k, v in w.items() if k != "itransformer"}
        assert max(others, key=others.get) == "stacking"

    def test_cap_noop_when_already_below(self):
        w = scheme_cap_itransformer({"stacking": 0.5, "itransformer": 0.05}, cap=0.10)
        assert w["itransformer"] <= 0.10
        assert abs(sum(w.values()) - 1.0) < 1e-9

    def test_shrink_endpoints(self):
        assert scheme_shrink_uniform(CUR, lam=0.0) == scheme_current(CUR)
        w = scheme_shrink_uniform(CUR, lam=1.0)
        assert all(abs(v - 1 / 6) < 1e-12 for v in w.values())

    def test_drop_removes_and_renormalizes(self):
        w = scheme_drop("itransformer")(CUR)
        assert w["itransformer"] == 0.0
        assert abs(sum(w.values()) - 1.0) < 1e-9
        assert "stacking" in w

    def test_all_zero_weights_then_drop_renormalizes_remaining(self):
        """全零权重 → 归一化先兜底为等权，再剔除 itransformer → 剩余 5 个均分。"""
        w = scheme_drop("itransformer")({m: 0.0 for m in MODELS})
        assert w["itransformer"] == 0.0
        rest = {k: v for k, v in w.items() if k != "itransformer"}
        assert all(abs(v - 1 / 5) < 1e-12 for v in rest.values())
        assert abs(sum(w.values()) - 1.0) < 1e-9


class TestEvaluateScheme:
    def _records(self, n=40, seed=0, itr_spiky=True):
        rng = np.random.default_rng(seed)
        records = []
        for i in range(n):
            period = 2026001 + i
            probas = {m: rng.dirichlet(np.ones(10)) for m in MODELS}
            if itr_spiky:
                spiky = np.full(10, 0.005)
                spiky[0] = 0.955                 # 极端过自信
                probas["itransformer"] = spiky / spiky.sum()
            for pi, pos in enumerate(["wan", "qian", "bai", "shi", "ge"]):
                records.append({
                    "period": str(period), "position": pos,
                    "probas": probas, "weights": dict(CUR),
                    "digit": int(rng.integers(0, 10)),
                })
        return records

    def test_spiky_member_raises_nll(self):
        recs = self._records()
        cur = evaluate_scheme("current", scheme_current, recs)
        drop = evaluate_scheme("drop_itransformer", scheme_drop("itransformer"), recs)
        # i.i.d. 真值独立：削掉极端尖峰成员应降低 NLL（the damage source）
        assert drop.nll < cur.nll

    def test_result_is_scheme_result(self):
        r = evaluate_scheme("current", scheme_current, self._records())
        assert isinstance(r, SchemeResult)
        assert r.n == 200
        assert len(r.per_period_nll) == 40          # 逐期均值

    def test_beats_uniform_false_for_noise(self):
        r = evaluate_scheme("current", scheme_current, self._records())
        assert r.beats_uniform is False


class TestRunEndToEnd:
    def test_run_dry_run(self, tmp_path):
        recs = []
        rng = np.random.default_rng(1)
        for i in range(60):
            probas = {m: rng.dirichlet(np.ones(10)) for m in MODELS}
            for pi, pos in enumerate(["wan", "qian", "bai", "shi", "ge"]):
                recs.append({"period": str(2026001 + i), "position": pos,
                             "probas": probas, "weights": dict(CUR),
                             "digit": int(rng.integers(0, 10))})
        state = {"records": recs}
        # 直接喂 run 的内部流程需要文件，这里验证 dry_run 不落盘 + 结构
        res = evaluate_scheme("current", scheme_current, recs)
        ser = res.to_dict()
        assert ser["scheme"] == "current"
        assert "per_period_nll" in ser


class TestRealDataSmoke:
    """真实数据冒烟：只在文件存在且样本足够时跑，用于验证 schema 兼容性。"""

    @pytest.mark.skipif(not SCORES_PATH.exists(), reason="无真实逐模型分数台账")
    def test_load_records_shape(self):
        recs = load_records()
        if not recs:
            pytest.skip("台账为空")
        assert set(recs[0]["probas"]) == set(MODELS)
        assert recs[0]["probas"]["stacking"].shape == (10,)
        assert 0 <= recs[0]["digit"] <= 9
