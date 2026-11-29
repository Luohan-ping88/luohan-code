"""
科研平台技术集合 · 知识图谱 ingestion 子系统  v0.1
================================================

客户需求（2026-09-10，Intent G）：
  模型每个周期的「训练 / 推理技术信息源」（来自邮件的『科研平台技术集合』）
  是智能自学习模型跟踪、经验回溯、自我进化、积累知识图谱的重要技术来源点。
  **必须如实、尽量精细丰富地记录技术指标**，使自学习模型能
  **依据知识点（knowledge point）精准切入**进行分析学习，
  **避免进行全量搜索、浪费算力**。

设计要点（对应「精准切入、避免全量搜索」）：
  - 每个技术指标落成 `TechIndicator` 节点，其 **node_id = "tech_indicator:<knowledge_point>"**。
    knowledge_point 是由 domain/position|model|strategy/metric 归一化出的 slug
    （如 "position.wan.training_loss" / "model.stacking.inference_top8_hit" /
     "regime.structural_break.flag"）。
  - 因此「按知识点取指标」= `kg.get_node("tech_indicator:" + kp)`，**O(1) 主键直查**，
    完全不触碰全图遍历。
  - 报告本身落成 `TechCollectionReport` 节点，与每个指标以 `REPORTS` 边关联；
    指标与既有 `Model` / `Strategy` / `Position` 节点以 `ABOUT_*` 边关联，
    支持「某模型 → 其全部技术指标」的图遍历，但仍以知识点主键为首选快速通道。

数据契约（输入 JSON 形状，见 data/tech_collection/SAMPLE_*.json）：
  {
    "source_id": "2026243",            # 周期号或邮件唯一 id
    "source_label": "科研平台技术集合",
    "period": "2026243",
    "received_at": "2026-09-10T21:00:00",
    "channel": "email",
    "indicators": [
      {
        "domain": "position"|"model"|"strategy"|"feature"|"regime"|"signal_gate"|"self_learning"|"resource",
        "position": "wan"|"qian"|"bai"|"shi"|"ge",   # 可选
        "model": "stacking"|"hmm"|...,               # 可选
        "strategy": "name",                           # 可选
        "metric": "training_loss",                    # 必填
        "value": 0.123,
        "unit": "nats",
        "direction": "lower_better"|"higher_better"|"neutral",
        "period": "2026243",
        "raw_text": "原始邮件/截图中的原文片段（尽量保留）",
        "confidence": 0.9
      }, ...
    ]
  }

本模块为**纯增量、安全 no-op**：
  - 不 import 日循环任何生产预测逻辑；仅接收已构建的 KnowledgeGraph 对象写节点/边。
  - `ingest_tech_collection_dir` 仅消费 `data/tech_collection/*.json`；目录缺失/空 → 直接返回。
  - 生产 `KnowledgeGraph.ingest()` 末尾调用 `_ingest_tech_collection()`，该调用在无数据时为 no-op。
"""

from __future__ import annotations

import glob
import json
import logging
import os

from src.core.utils.time_utils import now_utc8

logger = logging.getLogger("PL5.src.core.knowledge_graph_tech_collection")

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

# 可信 domain 白名单（用于 knowledge_point 归一化，防止脏数据炸库）
VALID_DOMAINS = {
    "position",
    "model",
    "strategy",
    "feature",
    "regime",
    "signal_gate",
    "self_learning",
    "resource",
    "consensus",  # 逐位共识（万位/千位/百位/十位/个位 8码稳健性）2026-09-10 补
}


def _now() -> str:
    return now_utc8().isoformat()


def make_knowledge_point(ind: dict) -> str:
    """由一条指标归一化出 knowledge_point slug。

    优先级：domain -> (position|model|strategy) -> metric。
    例：
      position + wan + training_loss        -> "position.wan.training_loss"
      model + stacking + inference_top8    -> "model.stacking.inference_top8"
      regime + structural_break + flag     -> "regime.structural_break.flag"
    """
    domain = str(ind.get("domain", "misc")).strip().lower()
    if domain not in VALID_DOMAINS:
        domain = "misc"
    anchor = []
    if ind.get("position"):
        anchor.append(str(ind["position"]).strip().lower())
    elif ind.get("model"):
        anchor.append(str(ind["model"]).strip().lower())
    elif ind.get("strategy"):
        anchor.append(str(ind["strategy"]).strip().lower())
    metric = str(ind.get("metric", "unknown")).strip().lower().replace(" ", "_")
    return ".".join([domain] + anchor + [metric])


def normalize_indicator(ind: dict) -> dict:
    """清洗并补全单条指标；非法指标返回 None（被调用方跳过并记录）。"""
    if not isinstance(ind, dict):
        return None
    metric = ind.get("metric")
    if not metric:
        return None
    value = ind.get("value")
    if value is None or (isinstance(value, float) and (value != value)):  # NaN 跳过
        # 仍允许字符串/布尔指标，但 NaN 数值无意义
        if isinstance(value, float):
            return None
    kp = make_knowledge_point(ind)
    return {
        "key": kp,
        "knowledge_point": kp,
        "domain": (ind.get("domain") or "misc"),
        "position": ind.get("position"),
        "model": ind.get("model"),
        "strategy": ind.get("strategy"),
        "metric": metric,
        "value": value,
        "unit": ind.get("unit"),
        "direction": ind.get("direction", "neutral"),
        "period": ind.get("period"),
        "raw_text": ind.get("raw_text"),
        "confidence": ind.get("confidence", 1.0),
        "created_at": _now(),
    }


def _js(obj) -> str:
    def default(o):
        try:
            import numpy as np

            if isinstance(o, np.integer):
                return int(o)
            if isinstance(o, np.floating):
                return float(o)
            if isinstance(o, np.ndarray):
                return o.tolist()
        except Exception:
            logger.warning(
                "[tech_collection] _js 序列化 numpy 类型失败(回退 str(), 已留痕)", exc_info=True
            )
        return str(o)

    return json.dumps(obj, ensure_ascii=False, default=default)


def build_tech_collection_nodes(kg, report: dict) -> dict:
    """把一份技术集合报告落成图节点 + 边。返回统计。

    kg: 已构建的 KnowledgeGraph 实例（src/core/knowledge_graph.KnowledgeGraph）。
    幂等：同 source_id 的报告以 INSERT OR REPLACE 覆盖（保留最新周期视角）。
    """
    source_id = str(report.get("source_id") or report.get("period") or _now())
    report_node_id = f"tech_collection_report:{source_id}"

    indicators = report.get("indicators") or []
    normed = []
    skipped = 0
    for ind in indicators:
        n = normalize_indicator(ind)
        if n is None:
            skipped += 1
            continue
        normed.append(n)

    # 报告节点
    kg.add_node(
        "TechCollectionReport",
        {
            "key": source_id,
            "source_id": source_id,
            "source_label": report.get("source_label", "科研平台技术集合"),
            "period": report.get("period"),
            "received_at": report.get("received_at"),
            "channel": report.get("channel", "email"),
            "indicator_count": len(normed),
            "skipped_count": skipped,
            "positions_covered": sorted(
                {n["position"] for n in normed if n.get("position")}
            ),
            "models_covered": sorted({n["model"] for n in normed if n.get("model")}),
            "created_at": _now(),
        },
        node_id=report_node_id,
    )

    # 指标节点 + 边
    for n in normed:
        ind_node_id = f"tech_indicator:{n['knowledge_point']}"
        kg.add_node("TechIndicator", n, node_id=ind_node_id)
        kg.add_edge(report_node_id, ind_node_id, "REPORTS", {})

        # 与既有图节点关联（支持图遍历；主键直查仍是首选快速通道）
        if n.get("position") and n["position"] in POSITIONS:
            pos_id = f"position:{n['position']}"
            if kg.get_node(pos_id) is None:
                kg.add_node(
                    "Position",
                    {"key": n["position"], "name": n["position"]},
                    node_id=pos_id,
                )
            kg.add_edge(ind_node_id, pos_id, "ABOUT_POSITION", {})
        if n.get("model"):
            m_id = f"model:{n['model']}"
            if kg.get_node(m_id) is not None:
                kg.add_edge(ind_node_id, m_id, "ABOUT_MODEL", {})
        if n.get("strategy"):
            s_id = f"strategy:{n['strategy']}"
            if kg.get_node(s_id) is not None:
                kg.add_edge(ind_node_id, s_id, "ABOUT_STRATEGY", {})

    kg.commit()
    return {
        "report_node_id": report_node_id,
        "ingested": len(normed),
        "skipped": skipped,
    }


def ingest_tech_collection_dir(kg, dir_path: str) -> list:
    """扫描 dir_path 下所有 *.json 技术报告并落成图。无文件则空列表返回。"""
    if not os.path.isdir(dir_path):
        return []
    files = sorted(glob.glob(os.path.join(dir_path, "*.json")))
    results = []
    # 跳过示例/模板文件（如 SAMPLE_*.json），避免把演示数据摄入生产图
    files = [
        fp
        for fp in files
        if not os.path.basename(fp).lower().startswith("sample")
        and ".sample." not in os.path.basename(fp).lower()
    ]
    for fp in files:
        try:
            with open(fp, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            logger.warning(f"[tech_collection] 跳过无法解析的文件 {fp}: {e!r}")
            continue
        if not isinstance(data, dict):
            continue
        # 允许一个文件内含多份报告
        reports = data.get("reports") if isinstance(data.get("reports"), list) else [data]
        for r in reports:
            stats = build_tech_collection_nodes(kg, r)
            results.append({"file": fp, **stats})
    return results


def main():
    """CLI：手动将 data/tech_collection/ 下的报告摄入知识图谱。"""
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from src.core.knowledge_graph import KnowledgeGraph

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    tc_dir = os.path.join(root, "data", "tech_collection")
    kg = KnowledgeGraph()
    try:
        res = ingest_tech_collection_dir(kg, tc_dir)
        print(f"[tech_collection] 摄入报告数={len(res)}")
        for r in res:
            print(f"  - {r['file']} -> report={r['report_node_id']} "
                  f"ingested={r['ingested']} skipped={r['skipped']}")
    finally:
        kg.close()


if __name__ == "__main__":
    main()
