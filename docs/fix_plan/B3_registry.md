# B3 登记表：死代码 / 配置 / 状态治理 / 检测器契约 / 门仲裁

> 来源：架构师 T05。性质：**登记与节奏，本轮不动手删改**。数据基线=2026-10-25 16:33（并行会话退役批次后）。

---

## 1. 死代码退役（审计 P1-1：48 模块 / 14,781 行 → 已完成 28 个）

**已完成（并行会话，工作树未提交）**：`config/module_policy.yaml` archived 段 **28 模块** + `config/module_archive_overrides.yaml` 台账（每条含 reason/evidence/tests 成对关系）+ 归档 `_archive/auto_20261025/{src,tests}`。含 `src.core.self_learn_loop` 7 模块、`src.core.email.sender`、`src.core.backup.backup_manager`、`src.core.models.model_adapters` 等。
**教训固化**：该批次漏改 2 个消费者（daily_check 硬门清单 / conftest 隔离清单），均已于 10-25 补齐——后续每批退役必须跑「硬门 16 项 + 总闸」再收工。

**待处理三档**：

| 档 | 内容 | 处置 |
|---|---|---|
| A 直接删 | `src.ai.agents`（与 src.agents 重复，需先验证动态导入） | 验证后并入下一批 |
| B 有测试引用 | `src.tools.orchestrator`(1527)、`src.core.models.predictor`、`predictor_v9`、`src.core.workflow.task_dependency_manager`(298) | 先 `git mv src/legacy/` + `@deprecated`，测试同批迁移，观察一个周期后删 |
| C 实验树整体评估 | experimental_trees 12 棵（src.ai/agents/tools/utils、cache/curriculum/learning/modules/policies/rl/training） | 逐树出「生产引用数」报表（`build_module_inventory.py` 已具备能力）再分批 |

**节奏**：每批 ≤10 模块；每批必过「硬门 16 项 + 总闸 + 主链次晨健康」；⛔ 一批多树混删。

---

## 2. 配置单入口（审计 P1-4：4 条访问路径）

现状：raw json / `config_effective` / `core.config` / `config_v8` 并存；5+ 热模块绕过 effective（`auto_scheduler_v8` raw×3、`self_learning` raw×4、`orientation_head` raw×3、`workflow/orchestrator` raw×2）。

| 批 | 对象 | 理由 |
|---|---|---|
| 1 | `workflow/orchestrator.py`(raw×2) | 改动面最小、已有回归锁 |
| 2 | `orientation_head.py`(raw×3) | 影子模块，apply_weight=0 兜底 |
| 3 | `self_learning.py`(raw×4) | 触 C 区 4 条违约链审查，须先留痕 |
| 4 | `auto_scheduler_v8.py`(raw×3) | 上帝模块，与任务插件化（P2）合并做 |

**配套**：`effective_config` 增 `config_hash`；每个状态文件落盘时附 `config_hash` 供事后复现。**验收**：改一处配置 → 状态文件里的 hash 变化可追。

---

## 3. 状态治理扩面（审计 P1-5：registry 43 条 vs 771 文件）

- depth≤2 未注册 **117 个**：每周期补登 ≤30 条（`state_registry.py` 批量生成候选 → 人工确认 owner/consumer）→ 约 4 个周期收口。
- depth=3 的 420 个：先出清单判「运行态临时件 / 可归档」，多数应随 §1 退役批次消亡。
- 旧状态补 `schema_version`：只对「仍被写」的文件做，随写随补，不做一次性迁移。
- `workflow_state` 双格式（pkl 232KB + json 872KB）：保留双写（pkl 给进程、json 给客户打开是既有设计），但 json 里剥离 `result` 内嵌大对象（联动 A9：`send_report.result` 摘要化，state 871KB→<300KB）——**待拍板项**。
- `state_registry_check` 从自检脚本升级为**夜间门禁**：新增未登记状态即红（挂 06:25 DataQualityGate 通道，不新开任务）。

---

## 4. 检测器三段契约（审计 P1-2：10+ 只算不用 / 4 个零读者）

统一 `DetectorResult{schema, confidence, action, ttl}`；`state_registry.yaml` 增必填 `consumer` 字段——**无 consumer 者只许写 `logs/`，禁止写 `models/`**。

零读者文件逐条处置（并行会话已给 `collect_detection` 补了 detection_report 消费侧）：

| 状态文件 | 处置建议 |
|---|---|
| `feature_gate_state.json` | 确认 feature_group_gate 是否保留：接线 consumer 或随退役批次归档 |
| `replay_gate.json` | replay_gate 若保留须接 `task_learning_contract` 消费；否则归档 |
| `iid_breakout_state.json` | 已有 regime_router → enhanced_predictor 闭环（真动作），补登记 consumer 即可 |
| `entropy_drift_state.json` | 纯观测 ⇒ 移出 `models/`，降级写 `logs/` |

---

## 5. 三门口径仲裁（**产品决策项，工程不裁决**）

三套门同锚 Top-8=0.80、各自独立零假设，可同时给出 EDGE / BELOW_GATE / NON_INFERIOR_PASS：

- 候选主判优先级：`noninferiority(健康/反保守) → admission(提权) → signal_gate(准入)`，对外只暴露单一 `GateDecision`。
- **待客户拍板**：①是否需要统一 verdict（还是三 verdict 并列各有用途）；②若统一，优先级是否如上；③`OC_APPLY_ENABLED` 链路是否作为唯一落地出口。
- 工程侧先决条件：无论拍板结果，须先落「三 verdict 同屏对拍」的日检行（只读、零改动），跑满一个周期供决策依据。

---

## 附：本轮已修 / 待办对照

| 项 | 状态 |
|---|---|
| daily_check 硬门 19→16 + 断言同步 | ✅ 10-25 修复（本会话） |
| conftest 隔离清单移除 structural_dynamics | ✅ 10-25 修复（本会话） |
| T01 cycle_date 保存不重算 + 5 用例锁 | ✅ 10-25 修复（本会话） |
| T04 契约幂等 | ✅ 并行会话 H3 代做 |
| T03 invariants 半边（active_tasks 作用域） | ⏳ 待办（低-中风险，可与 T02 同窗口） |
| T02 sleep-to-anchor | ⏳ 明晚（用 22:00 真实启动验证闸门） |
| 方案一 1.1 Disable PL5_DailyCycle | ⏳ 待客户拍板（3 秒人工操作） |
