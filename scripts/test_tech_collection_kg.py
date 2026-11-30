"""
test_tech_collection_kg.py — 验证『科研平台技术集合』知识图谱 ingestion 子系统。
隔离运行（临时 DB），不触碰生产 graph.db。

验证点：
  1. knowledge_point 归一化（make_knowledge_point）
  2. O(1) 主键直查 get_tech_indicator(kp) 命中正确指标
  3. 报告节点 + REPORTS 边数量一致
  4. query_tech_indicators 表作用域过滤（无全图扫描）
  5. ABOUT_MODEL / ABOUT_POSITION 边关联既有图节点
  6. 真实 data/tech_collection/SAMPLE 文件可解析并摄入
"""

import json
import logging  # noqa: F401  # O-32 保留历史导入
import os
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
import tempfile
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.core.knowledge_graph import KnowledgeGraph  # noqa: E402
from src.core.knowledge_graph_tech_collection import (  # noqa: E402
    build_tech_collection_nodes,
    ingest_tech_collection_dir,
    make_knowledge_point,
)


def _sample_report():
    return {
        "source_id": "2026243",
        "source_label": "科研平台技术集合",
        "period": "2026243",
        "channel": "email",
        "indicators": [
            {"domain": "position", "position": "wan", "metric": "training_loss",
             "value": 0.218, "unit": "nats", "direction": "lower_better"},
            {"domain": "model", "model": "stacking", "metric": "inference_top8_hit",
             "value": 0.794, "unit": "rate", "direction": "higher_better"},
            {"domain": "model", "model": "itransformer", "metric": "inference_top2_hit",
             "value": 0.84, "unit": "rate", "direction": "higher_better"},
            {"domain": "signal_gate", "position": "shi", "metric": "fdr_edge",
             "value": False, "unit": "bool"},
            {"domain": "regime", "metric": "structural_break_flag",
             "value": False, "unit": "bool"},
        ],
    }


def main():
    db = tempfile.mktemp(suffix=".db")
    kg = KnowledgeGraph(db_path=db)
    fails = []

    try:
        # 既有图节点（供 ABOUT_* 边关联）
        kg.add_node("Model", {"key": "stacking", "type": "stacking", "version": "live"},
                    node_id="model:stacking")

        # 1) knowledge_point 归一化
        kp = make_knowledge_point({"domain": "position", "position": "wan", "metric": "training_loss"})
        assert kp == "position.wan.training_loss", f"kp 归一化错误: {kp}"
        kp2 = make_knowledge_point({"domain": "model", "model": "stacking", "metric": "inference_top8_hit"})
        assert kp2 == "model.stacking.inference_top8_hit", f"kp2 错误: {kp2}"

        # 2) 摄入
        rep = _sample_report()
        stats = build_tech_collection_nodes(kg, rep)
        assert stats["ingested"] == 5, f"ingested={stats['ingested']}"
        assert stats["skipped"] == 0, f"skipped={stats['skipped']}"

        # 3) O(1) 主键直查
        node = kg.get_tech_indicator("position.wan.training_loss")
        assert node is not None, "O(1) 直查失败"
        assert node["props"]["value"] == 0.218, f"value 错误: {node['props']['value']}"
        assert node["props"]["knowledge_point"] == "position.wan.training_loss"

        # 4) 报告节点 + REPORTS 边数
        rnode = kg.get_node("tech_collection_report:2026243")
        assert rnode is not None, "报告节点缺失"
        assert rnode["props"]["indicator_count"] == 5
        reports_edges = list(kg.edges(source="tech_collection_report:2026243", etype="REPORTS"))
        assert len(reports_edges) == 5, f"REPORTS 边数={len(reports_edges)}"

        # 5) query_tech_indicators 表作用域过滤
        wan_inds = kg.query_tech_indicators(position="wan")
        assert len(wan_inds) == 1 and wan_inds[0]["metric"] == "training_loss", f"wan 过滤错误: {wan_inds}"
        model_inds = kg.query_tech_indicators(domain="model")
        assert len(model_inds) == 2, f"model 过滤错误: {len(model_inds)}"
        stacking_inds = kg.query_tech_indicators(model="stacking")
        assert len(stacking_inds) == 1, f"stacking 过滤错误: {len(stacking_inds)}"

        # 6) ABOUT_MODEL 边（指标 -> 既有 model 节点）
        about_m = list(kg.edges(target="model:stacking", etype="ABOUT_MODEL"))
        assert len(about_m) == 1, f"ABOUT_MODEL 边数={len(about_m)}"
        # ABOUT_POSITION 边（自动建 Position 节点）
        pos_node = kg.get_node("position:wan")
        assert pos_node is not None, "Position 节点未自动创建"
        about_p = list(kg.edges(target="position:wan", etype="ABOUT_POSITION"))
        assert len(about_p) == 1, f"ABOUT_POSITION 边数={len(about_p)}"

        # 7) 真实 SAMPLE 文件可解析并摄入（验证 data contract）
        sample_path = os.path.join(ROOT, "data", "tech_collection", "SAMPLE_2026243.json")
        with open(sample_path, "r", encoding="utf-8") as f:
            sample = json.load(f)
        s_stats = build_tech_collection_nodes(kg, sample)
        assert s_stats["ingested"] == len(sample["indicators"]), \
            f"SAMPLE 摄入数={s_stats['ingested']} 期望={len(sample['indicators'])}"

        # 8) ingest_tech_collection_dir：SAMPLE 必须跳过，真实（非 sample）文件必须被摄入
        real_dir = os.path.join(ROOT, "data", "tech_collection")
        dir_res = ingest_tech_collection_dir(kg, real_dir)
        sample_ingested = [r for r in dir_res if "SAMPLE" in r["file"]]
        assert sample_ingested == [], f"SAMPLE 应被跳过，但被摄入: {sample_ingested}"
        real_ingested = [r for r in dir_res if "2026243.json" in r["file"]]
        assert real_ingested != [], "真实文件 2026243.json 应被摄入"

        # 8b) 真实（非 sample）文件应被摄入
        tmpd = tempfile.mkdtemp()
        real_fp = os.path.join(tmpd, "real_2026244.json")
        with open(real_fp, "w", encoding="utf-8") as f:
            json.dump({**_sample_report(), "source_id": "2026244", "period": "2026244"}, f)
        res2 = ingest_tech_collection_dir(kg, tmpd)
        assert any(r["report_node_id"] == "tech_collection_report:2026244" for r in res2), \
            "真实文件应被 ingest_tech_collection_dir 摄入"
        assert kg.get_tech_indicator("position.wan.training_loss") is not None

        # 8c) 回归（2026-09-10 O(1) 修复）：consensus 域必须落在 'consensus.' 前缀，
        #     不可因 VALID_DOMAINS 缺失而退化为 'misc.'（否则 get_tech_indicator 主键错位）。
        cons_rep = {
            "source_id": "REGR-CONSENSUS",
            "indicators": [
                {"domain": "consensus", "position": "wan", "metric": "consensus_8code",
                 "value": "12345678", "direction": "neutral"},
                {"domain": "consensus", "position": "shi", "metric": "consensus_robust_digits",
                 "value": [1, 2], "direction": "neutral"},
            ],
        }
        build_tech_collection_nodes(kg, cons_rep)
        n_c = kg.get_tech_indicator("consensus.wan.consensus_8code")
        assert n_c is not None and n_c["props"]["value"] == "12345678", \
            f"consensus 域应落在 consensus. 前缀下: {n_c}"
        n_s = kg.get_tech_indicator("consensus.shi.consensus_robust_digits")
        assert n_s is not None and n_s["props"]["value"] == [1, 2], "shi robust_digits 主键错位"
        # 确认没有 misc 退化节点
        misc_leftover = list(kg.db.execute(
            "SELECT id FROM nodes WHERE id LIKE 'tech_indicator:misc.%'"))
        assert misc_leftover == [], f"consensus 域不应退化为 misc.*: {misc_leftover}"

    except AssertionError as e:
        fails.append(str(e))
    finally:
        kg.close()
        try:
            for ext in ("", "-wal", "-shm"):
                p = db + ext
                if os.path.exists(p):
                    os.remove(p)
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/test_tech_collection_kg.py:L160 in cleanup: Exception 异常被静默吞掉，已留痕', exc_info=True)

    if fails:
        print("FAIL:")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("PASS: tech_collection KG ingestion 子系统全部断言通过（O(1) 知识点切入 + 表作用域检索 + 边关联 + SAMPLE 契约）")
    sys.exit(0)


if __name__ == "__main__":
    main()
