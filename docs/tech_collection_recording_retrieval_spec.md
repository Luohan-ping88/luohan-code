# 科研平台技术集合 · 信息记录与检索机制 设计规范（Intent G）

> 用途：采集并存储模型每个训练/推理周期的「技术信息源」（来源于邮件中的『科研平台技术集合』），
> 供智能自学习模型进行过程跟踪、经验回溯、自我进化及知识图谱积累。
> 系统支持**依据知识点（knowledge point）精准检索与切入分析**，避免全量搜索、节约算力。
> 本文档明确：核心数据字段、记录规范、索引结构、检索定位方式。

---

## 1. 核心数据字段（Core Data Fields）

一份技术集合报告（一个周期一封邮件）落地为 JSON，结构如下：

```jsonc
{
  "source_id": "2026243",          // 周期号或邮件唯一 id（主键来源）
  "source_label": "科研平台技术集合",
  "period": "2026243",             // 目标期号（字符串，保留前导零语义）
  "received_at": "2026-09-10T00:02:58",  // 邮件/采集时间戳
  "channel": "email",
  "indicators": [                  // 技术指标数组（核心载体）
    {
      "domain": "consensus",       // 必填：领域（见 §2 白名单）
      "position": "shi",           // 可选：位置锚点 wan/qian/bai/shi/ge
      "model": "stacking",         // 可选：模型锚点（与 position 互斥，position 优先）
      "strategy": "name",          // 可选：策略锚点（与上面互斥）
      "metric": "consensus_8code", // 必填：指标名
      "value": "82497603",         // 指标值（数值/字符串/布尔/数组均可）
      "unit": "code",              // 可选：单位
      "direction": "neutral",      // 可选：higher_better/lower_better/neutral
      "raw_text": "十位:82497603",  // 可选：原始邮件/截图原文片段（忠实留存）
      "confidence": 1.0            // 可选：置信度
    }
  ]
}
```

**锚点优先级（单条指标只有一个锚点）**：`position` → `model` → `strategy`。
**knowledge_point（知识点 slug）构造规则**：`domain.锚点.metric`，全部小写。
例：`consensus.shi.consensus_8code`、`signal_gate.direction_arbitration_d2_verdict`、`regime.polarization_vr_q10`、`model.top8_hit_rate_10cycle_mean`。

> ⚠️ **slug 全小写铁律**：domain / 锚点 / metric 一律 `.lower()`。手写检索 key 若带大写（如 `D2`/`VR_q10`/`Hurst`）会与 ingest 主键错位 → O(1) 命中失败。检索侧一律走 `_kp()` 构造器（见 §4），与 ingestor `make_knowledge_point` 严格对齐。

---

## 2. 记录规范（Recording Spec）

入口：`src/core/knowledge_graph_tech_collection.py`
- `ingest_tech_collection_dir(kg, dir)`：扫描 `data/tech_collection/*.json`。
- **SAMPLE 跳过**：文件名以 `sample` 开头或含 `.sample.` 的文件视为契约示例，不摄入生产图（防演示数据污染）。
- **幂等**：同 `source_id` 报告以 `INSERT OR REPLACE` 覆盖（保留最新周期视角）。
- **domain 白名单** `VALID_DOMAINS`：`position / model / strategy / feature / regime / signal_gate / self_learning / resource / consensus`。
  不在白名单的 domain 退化为 `misc`（仅影响 node_id 前缀，props.domain 保留原值——**切勿让真实 domain 落入 misc**，已修复 `consensus` 缺失）。
- **NaN 数值跳过**：`value` 为 float NaN 的指标被 `normalize_indicator` 丢弃（字符串/布尔仍保留）。
- **生产接线**：`KnowledgeGraph.ingest()` 末尾调用 `_ingest_tech_collection()`（守卫 no-op：目录缺失/空/仅 SAMPLE 时直接返回，不触生产）。
- **安全性**：纯增量、不 import 日循环预测逻辑；目录无数据时为 no-op。

落地为图（每报告一次 `build_tech_collection_nodes`）：
1. `TechCollectionReport` 节点（`tech_collection_report:<source_id>`），含 `indicator_count` / `positions_covered` / `models_covered`。
2. 每条指标 → `TechIndicator` 节点（`tech_indicator:<knowledge_point>`）+ `REPORTS` 边（报告→指标）。
3. 指标与既有图节点关联（支持图遍历）：
   - `position ∈ {wan,qian,bai,shi,ge}` → 自动建 `Position` 节点 + `ABOUT_POSITION` 边。
   - `model` 命中既有 `Model` 节点 → `ABOUT_MODEL` 边。
   - `strategy` 命中既有 `Strategy` 节点 → `ABOUT_STRATEGY` 边。

---

## 3. 索引结构（Index Structure）

存储：SQLite 属性图（`F:/PL5/knowledge_graph/graph.db`，WAL 模式）。

```
表 nodes(id TEXT PK, type TEXT, properties TEXT(JSON), created_at TEXT)
表 edges(id TEXT PK, source, target, type, properties TEXT(JSON), created_at)
```

**主键（O(1) 定位核心）**：
- 指标：`tech_indicator:<knowledge_point>` —— 即 `nodes.id` 主键。按知识点取指标 = `SELECT ... WHERE id=?`，零遍历。
- 报告：`tech_collection_report:<source_id>`。

**索引**（建表即建，`idx_nodes_type` / `idx_edges_source` / `idx_edges_target` / `idx_edges_type`）：支撑表作用域检索与边遍历。

**边类型**：`REPORTS`（报告→指标）、`ABOUT_POSITION` / `ABOUT_MODEL` / `ABOUT_STRATEGY`（指标→既有节点）。

**为什么 O(1)**：`knowledge_point` 是确定性 slug，检索直接拼出完整 `node_id` 走主键等值查询；不依赖 JSON 字段 LIKE、不扫全表、不载入全图。

---

## 4. 检索定位方式（Retrieval Positioning）

所有检索 API 位于 `src/core/knowledge_graph.py`：

| 方法 | 定位方式 | 复杂度 | 用途 |
|------|----------|--------|------|
| `get_tech_indicator(kp)` | `node_id = "tech_indicator:"+kp` 主键等值 | **O(1)** | 单知识点精准切入 |
| `get_latest_tech_indicator(kp)` | 同上（节点即最新周期） | **O(1)** | 语义化别名 |
| `query_tech_indicators(domain/position/model/metric=)` | `WHERE type='TechIndicator'` 表作用域 + Python 字段过滤（**非 LIKE**） | O(指标数) | 聚合切入（某位置/模型/域全指标） |
| `retrieve_for_self_learning()` | 内部全部走 `_kp()` + O(1) 主键直查 | **O(1)×k** | 自学习模型一键拉取最新上下文快照 |
| 边遍历 `neighbors()` | `edges` 索引（source/target） | 子图级 | 报告→指标、指标→Position/Model 图探索 |

**`_kp(domain, metric, position/model/strategy)` 构造器**：与 ingestor `make_knowledge_point` 归一化严格对齐（全小写、锚点优先级一致）。检索侧**只允许经 `_kp()` 生成 slug**，杜绝手写大小写漂移导致的 O(1) 失靶（2026-09-10 实测根因类别）。

`retrieve_for_self_learning()` 返回的快照结构（全 O(1) 主键直查，无全量搜索）：
```
{
  "consensus_by_position": { wan/qian/bai/shi/ge: {
      consensus_8code, consistency, coverage, head_agree, robust_digits, majority_top8 } },
  "signal_gate": { cumulative_hypotheses, quadruple_gate_pass_count,
                   D2_verdict, D5_state, kg_meta_selector_verdict },
  "regime":      { polarization_state, VR_q10, Hurst, memory },
  "model":       { top8_hit_rate_10cycle_mean, _baseline, _trend },
  "retrieved_at": <timestamp>
}
```
> 本方法**纯只读、不写图、不改动既有生产决策路径**。自学习模型可按需调用以获得精准上下文，强化其能力边界；更深度的决策路径接入（在生成建议时直接消费快照）属独立变更，需单独评估接入点后实施。

---

## 5. 验收（Tests）

- `scripts/test_tech_collection_kg.py`：归一化 / O(1) 直查 / 报告+REPORTS 边 / 表作用域过滤 / ABOUT 边 / SAMPLE 契约 / 真实文件摄入+SAMPLE 跳过 / **consensus 域不退化 misc 回归**。
- `scripts/test_tech_collection_retrieval.py`：**`retrieve_for_self_learning()` 全知识点 O(1) 命中（含大写 metric 归一）**，且 `_kp` 与 `make_knowledge_point` 归一化严格对齐。
- 手动摄入：`python -m src.core.knowledge_graph_tech_collection`（或下一周期 `ingest()` 自动摄入 `data/tech_collection/*.json`）。
