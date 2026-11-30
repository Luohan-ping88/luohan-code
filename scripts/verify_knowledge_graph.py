"""一次性验证脚本：跑通知识图谱摄取 + 四能力，并核验 proxy 消除情况。"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.core.knowledge_graph import KnowledgeGraph  # noqa: E402

OUT_MD = os.path.join(ROOT, "results", "knowledge_graph_verification.md")
OUT_JSON = os.path.join(ROOT, "results", "knowledge_graph_verification.json")

kg = KnowledgeGraph()
kg.ingest(verbose=False)

# --- proxy 核验：GENERATED_BY 边中 proxy 标记占比 ---
cur = kg.db.cursor()
cur.execute("SELECT COUNT(*) FROM edges WHERE type='GENERATED_BY'")
total_gb = cur.fetchone()[0]
cur.execute(
    "SELECT COUNT(*) FROM edges WHERE type='GENERATED_BY' AND json_extract(properties,'$.proxy')=1"
)
proxy_gb = cur.fetchone()[0]
real_gb = total_gb - proxy_gb

cur.execute("SELECT COUNT(*) FROM nodes")
n_nodes = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM edges")
n_edges = cur.fetchone()[0]

# 各节点类型计数
cur.execute("SELECT type, COUNT(*) FROM nodes GROUP BY type ORDER BY 2 DESC")
node_types = {r[0]: r[1] for r in cur.fetchall()}
cur.execute("SELECT type, COUNT(*) FROM edges GROUP BY type ORDER BY 2 DESC")
edge_types = {r[0]: r[1] for r in cur.fetchall()}

# --- 四能力 ---
c1 = kg.capability1_closed_loop()
c2 = kg.capability2_attribution()
c3 = kg.capability3_recommend()
c4 = kg.capability4_explain()

kg.close()

report = {
    "nodes_total": n_nodes,
    "edges_total": n_edges,
    "node_types": node_types,
    "edge_types": edge_types,
    "generated_by": {"total": total_gb, "real": real_gb, "proxy": proxy_gb},
    "capability1_closed_loop": c1,
    "capability2_attribution": {
        "model_position_hit_matrix": c2.get("model_position_hit_matrix"),
        "position_overall_hit_rate": c2.get("position_overall_hit_rate"),
        "drift_strategy_switch_count": len(c2.get("drift_strategy_switch", [])),
        "note": c2.get("model_position_note"),
    },
    "capability3_recommend_top5": c3[:5] if c3 else [],
    "capability4_explain_steps": len(c4.get("trace", [])) if c4 else 0,
    "capability4_explain_sample": c4,
}

with open(OUT_JSON, "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=2, default=str)

# --- Markdown 报告 ---
lines = []
lines.append("# 知识图谱端到端验证报告\n")
lines.append(f"- 节点总数: **{n_nodes}**  | 边总数: **{n_edges}**")
lines.append(f"- 节点类型: {node_types}")
lines.append(f"- 边类型: {edge_types}")
lines.append("")
lines.append("## Proxy 消除核验（GENERATED_BY 边）")
lines.append(f"- 总数: {total_gb}  | 真实(无proxy): **{real_gb}**  | 仍标注proxy: {proxy_gb}")
if total_gb:
    lines.append(f"- 真实占比: {real_gb/total_gb*100:.1f}%")
lines.append("")
lines.append("## 能力① 闭环知识积累")
if c1:
    lines.append(f"- 全链路预测数: {c1.get('total_predictions')}")
    lines.append(f"- 有 FEEDBACK_TO 闭环的记录数: {c1.get('with_feedback')}")
    lines.append(f"- 示例: {json.dumps(c1.get('sample'), ensure_ascii=False, default=str)[:600]}")
lines.append("")
lines.append("## 能力② 关系发现归因")
mp = c2.get("model_position_hit_matrix", {})
lines.append("- 模型×位置命中率矩阵(真实,权重比例归因):")
for model, posmap in mp.items():
    lines.append(f"  - {model}: {posmap}")
lines.append(f"- 各位置总体命中率: {c2.get('position_overall_hit_rate')}")
lines.append(f"- 漂移×策略切换关联数: {len(c2.get('drift_strategy_switch', []))}")
lines.append(f"- 说明: {c2.get('model_position_note')}")
lines.append("")
lines.append("## 能力③ 策略推理推荐（Top 5）")
for r in (c3 or [])[:5]:
    lines.append(
        f"- 上下文 {r.get('context')} sim={r.get('similarity')} -> 策略 {r.get('strategy')} win={r.get('win_rate')} score={r.get('score')}"
    )
lines.append("")
lines.append("## 能力④ 可解释性审计")
lines.append(f"- 决策路径步数: {len(c4.get('trace', [])) if c4 else 0}")
if c4:
    for step in c4.get("trace", []):
        lines.append(f"  - {step[0]}: {step[1]}")
lines.append("")

with open(OUT_MD, "w", encoding="utf-8") as f:
    f.write("\n".join(lines))

print("VERIFY OK")
print(f"nodes={n_nodes} edges={n_edges} GENERATED_BY real={real_gb}/{total_gb} (proxy={proxy_gb})")
print(f"cap4 steps={len(c4.get('trace', [])) if c4 else 0}")
print(f"report -> {OUT_MD}")
