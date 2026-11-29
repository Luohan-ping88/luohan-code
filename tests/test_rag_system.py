#!/usr/bin/env python
"""
RAG 知识检索系统单元测试（确定性、无网络、无模型加载）。

覆盖当前 `src.core.knowledge.rag_system.PL5KnowledgeRAG` 的公开 API：
`__init__` / `add_pattern` / `search_similar_patterns` / `get_pattern_statistics`。
使用合成模式数据，断言真实逻辑（计数/结构/返回类型），不触发任何实时数据采集。
"""

from src.core.knowledge.rag_system import PL5KnowledgeRAG


def _make_pattern(period: str, wan: int = 0, qian: int = 1, bai: int = 2,
                  shi: int = 3, ge: int = 4) -> dict:
    return {
        "period": period,
        "wan": wan,
        "qian": qian,
        "bai": bai,
        "shi": shi,
        "ge": ge,
        "similarity": 1.0,
    }


def test_empty_knowledge_base_statistics():
    """空知识库：total_patterns 为 0，categories 为 dict。"""
    rag = PL5KnowledgeRAG()
    stats = rag.get_pattern_statistics()
    assert isinstance(stats, dict)
    assert stats["total_patterns"] == 0
    assert stats["categories"] == {}


def test_add_pattern_tracks_statistics():
    """add_pattern 累计计入统计；categories 始终为 dict。"""
    rag = PL5KnowledgeRAG()
    for i in range(5):
        rag.add_pattern(_make_pattern(f"20260{i:03d}"))
    stats = rag.get_pattern_statistics()
    assert stats["total_patterns"] == 5
    assert isinstance(stats["categories"], dict)


def test_search_similar_patterns_returns_list():
    """search_similar_patterns 返回可迭代 list（当前简化为空实现，仍须是 list）。"""
    rag = PL5KnowledgeRAG()
    rag.add_pattern(_make_pattern("2026001"))
    rag.add_pattern(_make_pattern("2026002"))
    result = rag.search_similar_patterns({"period": "2026003"}, top_k=3)
    assert isinstance(result, list)
    assert len(result) == 0  # 当前简化实现恒返回空列表


def test_add_pattern_preserves_payload_internally():
    """add_pattern 原样保存模式对象（payload 不被改写）。"""
    rag = PL5KnowledgeRAG()
    p = _make_pattern("2026001", wan=9, qian=8, bai=7, shi=6, ge=5)
    rag.add_pattern(p)
    # 内部 patterns 直接持有传入对象（引用语义），结构不变
    assert rag.patterns[0]["period"] == "2026001"
    assert rag.patterns[0]["wan"] == 9
    assert rag.patterns[0]["ge"] == 5


if __name__ == "__main__":
    test_empty_knowledge_base_statistics()
    test_add_pattern_tracks_statistics()
    test_search_similar_patterns_returns_list()
    test_add_pattern_preserves_payload_internally()
    print("RAG 单元测试全部通过")
