"""
T-08 知识图谱单元测试（摄取 / 查询 / 置换检验）

覆盖：
  - 工具函数 _js / _unjs（含 numpy 类型安全序列化）/ _cosine
  - KnowledgeGraph 基础 CRUD：add_node / add_edge / get_node / nodes_of / edges / neighbors / rebuild
  - _meta_permutation_gate（位置标签置换零分布门：p∈(0,1]、确定性、n_perm<=0 退化）

使用 tmp db_path 的真实 SQLite 实例验证持久化逻辑；置换检验为纯统计函数。
"""

import json

import numpy as np
import pytest

from src.core.knowledge_graph import KnowledgeGraph, _cosine, _js, _unjs


# ───────────────────────────────────────────────────────────────────────────
# 工具函数
# ───────────────────────────────────────────────────────────────────────────
class TestJsUnjs:
    def test_roundtrip_dict(self):
        obj = {"a": 1, "b": "中文", "c": [1, 2, 3]}
        assert json.loads(_js(obj)) == obj

    def test_numpy_int_serializable(self):
        s = _js({"x": np.int64(5), "y": np.float64(2.5)})
        assert json.loads(s) == {"x": 5, "y": 2.5}

    def test_numpy_array_serializable(self):
        s = _js({"arr": np.array([1, 2, 3])})
        assert json.loads(s) == {"arr": [1, 2, 3]}

    def test_unjs_none(self):
        assert _unjs(None) is None

    def test_unjs_normal(self):
        assert _unjs('{"k": 1}') == {"k": 1}


class TestCosine:
    def test_orthogonal(self):
        assert _cosine([1, 0], [0, 1]) == 0.0

    def test_identical(self):
        assert abs(_cosine([1, 2, 3], [1, 2, 3]) - 1.0) < 1e-9

    def test_empty(self):
        assert _cosine([], []) == 0.0

    def test_zero_vector(self):
        assert _cosine([0, 0], [1, 0]) == 0.0

    def test_negative(self):
        # 反向向量余弦 = -1
        assert abs(_cosine([1, 0], [-1, 0]) - (-1.0)) < 1e-9


# ───────────────────────────────────────────────────────────────────────────
# KnowledgeGraph CRUD
# ───────────────────────────────────────────────────────────────────────────
class TestKnowledgeGraphCRUD:
    def test_add_and_get_node(self, tmp_path):
        kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
        nid = kg.add_node("Strategy", {"key": "s1", "name": "s1", "win_rate": 0.3})
        kg.commit()
        node = kg.get_node(nid)
        assert node is not None
        assert node["type"] == "Strategy"
        assert node["props"]["name"] == "s1"
        assert node["props"]["win_rate"] == 0.3
        kg.close()

    def test_add_edge_and_neighbors(self, tmp_path):
        kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
        a = kg.add_node("Model", {"key": "m1"})
        b = kg.add_node("Model", {"key": "m2"})
        kg.add_edge(a, b, "SIMILAR_TO", {"similarity": 0.97})
        kg.commit()
        out_nbrs = kg.neighbors(a, direction="out")
        assert len(out_nbrs) == 1
        assert out_nbrs[0][1]["id"] == b
        in_nbrs = kg.neighbors(b, direction="in")
        assert len(in_nbrs) == 1
        assert in_nbrs[0][1]["id"] == a
        # edges 查询
        es = list(kg.edges(source=a))
        assert len(es) == 1
        assert es[0]["type"] == "SIMILAR_TO"
        kg.close()

    def test_nodes_of(self, tmp_path):
        kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
        kg.add_node("Context", {"key": "c1"})
        kg.add_node("Context", {"key": "c2"})
        kg.add_node("Strategy", {"key": "s1"})
        kg.commit()
        ctxs = list(kg.nodes_of("Context"))
        assert len(ctxs) == 2
        assert all(c["type"] == "Context" for c in ctxs)
        kg.close()

    def test_rebuild_clears(self, tmp_path):
        kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
        kg.add_node("Strategy", {"key": "s1"})
        kg.commit()
        kg.rebuild()
        # 重建后旧节点消失
        assert kg.get_node("strategy:s1") is None
        kg.close()


# ───────────────────────────────────────────────────────────────────────────
# _meta_permutation_gate（位置标签置换零分布门）
# ───────────────────────────────────────────────────────────────────────────
def _make_perm_records(n_preds=3, weights=100.0):
    """构造 (model, position, is_hit, weight, pred_id) 记录。"""
    from src.core.evaluation.walkforward_evaluator import POSITIONS

    models = ["m1", "m2"]
    recs = []
    for pi in range(n_preds):
        pid = f"p{pi}"
        for mi, m in enumerate(models):
            for pos_i, pos in enumerate(POSITIONS):
                is_hit = (pi + mi + pos_i) % 3 == 0
                recs.append((m, pos, bool(is_hit), float(weights), pid))
    return recs


class TestMetaPermutationGate:
    def test_returns_expected_keys(self, tmp_path):
        kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
        recs = _make_perm_records()
        out = kg._meta_permutation_gate(recs, n_perm=30, seed=20260805)
        assert set(["n", "p_perm", "perm_passed", "stat_obs"]).issubset(out.keys())
        assert 0.0 < out["p_perm"] <= 1.0
        assert isinstance(out["perm_passed"], bool)
        kg.close()

    def test_deterministic_with_seed(self, tmp_path):
        kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
        recs = _make_perm_records()
        a = kg._meta_permutation_gate(recs, n_perm=30, seed=20260805)
        b = kg._meta_permutation_gate(recs, n_perm=30, seed=20260805)
        assert a["p_perm"] == b["p_perm"]
        kg.close()

    def test_disabled_returns_p1(self, tmp_path):
        kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
        recs = _make_perm_records()
        out = kg._meta_permutation_gate(recs, n_perm=0)
        assert out["p_perm"] == 1.0
        assert out["perm_passed"] is False
        assert out["n"] == 0
        kg.close()

    def test_low_weight_yields_zero_stat(self, tmp_path):
        kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
        # 权重低于 min_weight=50 → 全部 cell 被忽略 → stat_obs=0 → p_perm=1
        recs = _make_perm_records(weights=10.0)
        out = kg._meta_permutation_gate(recs, n_perm=20, seed=20260805)
        assert out["stat_obs"] == 0.0
        assert out["p_perm"] == 1.0
        kg.close()
