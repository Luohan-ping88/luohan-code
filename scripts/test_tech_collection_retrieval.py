"""
test_tech_collection_retrieval.py — 验证 Intent G 升级的『智能自学习消费层』O(1) 检索能力。

隔离运行（临时 DB），不触碰生产 graph.db。

验证点：
  1. retrieve_for_self_learning() 聚合的每一条知识点都通过 _kp() 与 ingestor 的
     make_knowledge_point 归一化严格对齐（domain/anchor/metric 全小写），
     故即使原始指标 metric 含大写字母（如 D2 / D5 / VR_q10 / Hurst），也能精准命中，
     不会因手写 slug 大小写漂移而主键错位（这正是 2026-09-10 O(1) 检索失效的根因类别）。
  2. 全部关键知识点非空（None 即表示主键错位，测试失败）。
"""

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
from src.core.knowledge_graph_tech_collection import build_tech_collection_nodes  # noqa: E402


def _report():
    # 注意 metric 刻意保留原始大小写（D2 / D5 / VR_q10 / Hurst），模拟生产邮件真实字段
    return {
        "source_id": "2026243",
        "period": "2026243",
        "indicators": [
            {"domain": "consensus", "position": "shi", "metric": "consensus_8code", "value": "82497603"},
            {"domain": "consensus", "position": "shi", "metric": "consensus_Consistency", "value": "high"},
            {"domain": "consensus", "position": "shi", "metric": "consensus_Coverage", "value": 100},
            {"domain": "consensus", "position": "shi", "metric": "consensus_head_agree", "value": True},
            {"domain": "consensus", "position": "shi", "metric": "consensus_robust_digits", "value": [8, 2]},
            {"domain": "consensus", "position": "shi", "metric": "consensus_majority_top8", "value": [0, 2, 3, 4, 6, 7, 8, 9]},
            {"domain": "signal_gate", "metric": "cumulative_hypotheses", "value": 144},
            {"domain": "signal_gate", "metric": "quadruple_gate_pass_count", "value": 0},
            {"domain": "signal_gate", "metric": "direction_arbitration_D2_verdict", "value": "no_edge"},
            {"domain": "signal_gate", "metric": "regime_exploitation_D5_state", "value": "dormant"},
            {"domain": "signal_gate", "metric": "kg_meta_selector_verdict", "value": "NO_EDGE"},
            {"domain": "regime", "metric": "polarization_state_layer_d", "value": "no_restoring_force"},
            {"domain": "regime", "metric": "polarization_VR_q10", "value": 1.0022},
            {"domain": "regime", "metric": "polarization_Hurst", "value": 0.5041},
            {"domain": "regime", "metric": "polarization_memory", "value": "none"},
            {"domain": "model", "metric": "top8_hit_rate_10cycle_mean", "value": 0.7633},
            {"domain": "model", "metric": "top8_hit_rate_10cycle_baseline", "value": 0.8},
            {"domain": "model", "metric": "top8_hit_rate_10cycle_trend", "value": "decreasing"},
        ],
    }


def main():
    db = tempfile.mktemp(suffix=".db")
    kg = KnowledgeGraph(db_path=db)
    fails = []
    try:
        build_tech_collection_nodes(kg, _report())

        snap = kg.retrieve_for_self_learning()

        # 1) consensus shi 全字段命中
        shi = snap["consensus_by_position"].get("shi")
        assert shi is not None, "consensus.shi 缺失"
        assert shi["consensus_8code"] == "82497603", f"8code 错位: {shi['consensus_8code']}"
        assert shi["consistency"] == "high", f"consistency 错位: {shi['consistency']}"
        assert shi["coverage"] == 100, f"coverage 错位: {shi['coverage']}"
        assert shi["head_agree"] is True, f"head_agree 错位: {shi['head_agree']}"
        assert shi["robust_digits"] == [8, 2], f"robust_digits 错位: {shi['robust_digits']}"
        assert shi["majority_top8"] == [0, 2, 3, 4, 6, 7, 8, 9], f"majority 错位: {shi['majority_top8']}"

        # 2) signal_gate（含大写 D2 / D5 metric，必须命中）
        sg = snap["signal_gate"]
        assert sg["cumulative_hypotheses"] == 144, f"D2 类错位: {sg}"
        assert sg["quadruple_gate_pass_count"] == 0
        assert sg["D2_verdict"] == "no_edge", f"D2_verdict 大小写归一失效: {sg['D2_verdict']}"
        assert sg["D5_state"] == "dormant", f"D5_state 大小写归一失效: {sg['D5_state']}"
        assert sg["kg_meta_selector_verdict"] == "NO_EDGE"

        # 3) regime（含大写 VR_q10 / Hurst metric，必须命中）
        rg = snap["regime"]
        assert rg["polarization_state"] == "no_restoring_force"
        assert rg["VR_q10"] == 1.0022, f"VR_q10 大小写归一失效: {rg['VR_q10']}"
        assert rg["Hurst"] == 0.5041, f"Hurst 大小写归一失效: {rg['Hurst']}"
        assert rg["memory"] == "none"

        # 4) model
        md = snap["model"]
        assert md["top8_hit_rate_10cycle_mean"] == 0.7633
        assert md["top8_hit_rate_10cycle_baseline"] == 0.8
        assert md["top8_hit_rate_10cycle_trend"] == "decreasing"

        # 5) _kp 与 make_knowledge_point 严格对齐（直接对照）
        from src.core.knowledge_graph_tech_collection import make_knowledge_point
        assert kg._kp("signal_gate", "direction_arbitration_D2_verdict") == \
            make_knowledge_point({"domain": "signal_gate", "metric": "direction_arbitration_D2_verdict"}), \
            "(_kp 与 make_knowledge_point 归一化不一致)"
        assert kg._kp("consensus", "consensus_8code", position="shi") == \
            make_knowledge_point({"domain": "consensus", "position": "shi", "metric": "consensus_8code"})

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
            get_logger(__name__).warning('[silent-except] scripts/test_tech_collection_retrieval.py:L110 in cleanup: Exception 异常被静默吞掉，已留痕', exc_info=True)

    if fails:
        print("FAIL:")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("PASS: retrieve_for_self_learning 全知识点 O(1) 命中（含大写 metric 归一），且 _kp 与 ingest 归一化严格对齐")
    sys.exit(0)


if __name__ == "__main__":
    main()
