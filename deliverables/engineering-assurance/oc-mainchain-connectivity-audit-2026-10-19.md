# OC 与主链贯通性审计报告

> 客户疑点：「整个系统各模型之间存在各自为战的情况，重点审查可观测中心与主链是否贯通」。
> 性质：**只读审计，未修改任何生产代码**。
> 取证时点：2026-10-19（全部结论经 `file:line` 实测）。

---

## 1. 结论（一句话）

**未贯通。OC 是一个「只写不读」的观测孤儿**：主链单向供数（4 个 span 写点、1 个 import），OC 对主链**零反馈、零消费、零协调**；主链真正的协调机制是「统一学习契约 → SuperLearningCoordinator」，**OC 被排除在该回路之外**。

---

## 2. 「贯通」的判定标准

贯通 = **双向闭环**，缺任一方向即不贯通：

```
正向（供数）  主链行为数据 ──→ OC 观测层
反向（反馈）  OC 决策产出 ──→ 主链控制流 / 自愈层 / 报告链
```

---

## 3. 贯通性矩阵（实测）

| # | 连接点 | 方向 | 实现 | 状态 |
|---|---|---|---|---|
| 1 | `execute_with_retry` 任务边界 span | 主链→OC | `auto_scheduler_v8.py:1349` import `emit_span`；`:1360/1382/1400/1433` 四个调用点（start / end-ok / end-fail×2） | ✅ **已通**（但只写不读） |
| 2 | OC state → 主链决策 | OC→主链 | 无任何 import / 读取 | ❌ **断** |
| 3 | OC → 三层自愈（guard/sentinel/keepalive） | OC→monitor | `grep observability\|oc_bus\|oc_runtime monitor/` **零命中** | ❌ **断** |
| 4 | OC → 报告链（`analyze_and_send.py`） | OC→客户 | `grep observability\|oc_bus\|oc_state` **零命中** | ❌ **断** |
| 5 | OC → 统一学习契约（SuperLearningCoordinator） | OC→协调 | 契约的四个输入（signal_state / drift / strategy / lr）**无一来自 OC** | ❌ **断** |
| 6 | OC 批处理 → 每日自动运行 | OC→调度 | `scheduled tasks` 清单无 OC；21 个 workflow 任务中**无 OC 任务** | ❌ **断** |

**矩阵读数：6 个连接点中，仅 1 个单向打通（且无消费者），5 个断裂。**

---

## 4. 证据链（file:line）

### 4.1 正向：主链对 OC 的全部供数面（1 个 import + 4 个写点）

- `src/app/auto_scheduler_v8.py:1341-1352` `_oc_emit_span`（`:1349` import，`:1351-1352` 双层 fail-open）
- 四个调用点全部位于 `execute_with_retry`（`:1354`）内：`:1360` start / `:1382` end ok=True / `:1400` end ok=False（ConfigError 早退）/ `:1433` end ok=False（重试耗尽）
- 写入 `logs/oc_bus_runtime.jsonl`（`oc_runtime.py:24` `_RUNTIME_BUS_PATH`）

**这是整个主链中 OC 的唯一触点。** 除此之外，`auto_scheduler_v8.py` 中再无任何 OC 引用。

### 4.2 反向：OC 产出的全部消费者（实测零）

| OC 产出 | 写入方 | 生产消费者 |
|---|---|---|
| `logs/oc_bus_runtime.jsonl` | `oc_runtime.py:24` | **无**（仅 `tests/conftest.py:363` 隔离注释提及） |
| `logs/oc_bus.jsonl` | `build_observability_center.py:47` | **无**（每次 `mode='w'` 覆写，纯构建副产物） |
| `models/observability_center_state.json` | `oc_state.py:write` | **无**（仅 `tests/unit/test_observability_center.py` 断言） |
| `logs/oc_promotion_ledger.jsonl` | `oc_control.py:637` | **无**（`run_oc_apply.py:196-197` 只 stat 字节数，不解析内容；文件本身从未创建） |

### 4.3 主链真正的协调机制（OC 不在其中）

`auto_scheduler_v8.py:3096-3207`「统一学习契约」块——这是主链**唯一**的跨子系统协调点：

```
读 signal_gate_state.json（:3100，含 >3 天陈旧告警 :3115）
读 structural_break_state.json（:3138-3157，drift 真源）
读 evaluation_feedback.json（:3163-3173，strategy）
读 self_evolution_log.json（:3182-3190，lr）
        ↓  strict_context=True（:3201）
SuperLearningCoordinator.evaluate(...)（:3194）
        ↓
training_action 覆盖（:3237-3248，须 auto_apply_allowed 闸门）
```

**四个输入无一来自 OC；协调器的产出（action）也只回流到训练动作，不回灌 OC。** 即：协调回路是闭合的，但 OC 是回路外的旁观者。

### 4.4 「各自为战」的真实范围判定

| 范围 | 是否各自为战 | 依据 |
|---|---|---|
| 6 个预测模型之间 | **否** | ensemble 融合（weighted_average/voting）+ 统一契约按 `evaluation_feedback.json` 协调权重 |
| 学习子系统之间 | **部分否** | signal_gate / drift / strategy / lr 四源经统一契约汇入 SuperLearningCoordinator |
| **OC 与主链之间** | **是（真实病灶）** | OC 单向写、零读、零协调、零自动运行、零自愈接入、零报告暴露 |

**结论：客户的「各自为战」判断成立，但病灶不在预测模型之间，而在 OC 这个本应充当「神经系统」的层被做成了「只会记录的摄像头」。**

---

## 5. 根因（三层）

1. **设计定位即旁路**：OC 各模块 docstring 一致声明「只读 / 不改控制流 / 纯观测」（`oc_runtime.py:1-5`、`oc_state.py:1-6`、`oc_bus.py:12-13`）。从设计上就不在控制回路内。
2. **产出无消费者 ⇒ 无反馈权**：观测数据写了 212 条 span、905 行 observations，但没有任何代码读它们做决策——**没有读者的观测等于没有观测**。
3. **批处理无调度入口**：OC 唯一的构建脚本 `scripts/build_observability_center.py` 不在 scheduled tasks 清单中，仅能手动跑 ⇒ 连「定期刷新观测」都不成立。

> 值得注意的反差：主链自己有一个**做得很好的协调范式**（统一学习契约：多源读入 → 单一协调器 → 受闸门覆盖 → 可审计）。OC 本应复用这个范式成为第 5 个输入源 + 新的协调产出面，但它被建在了范式之外。

---

## 6. 修复方向（三个选项，待拍板）

| 选项 | 内容 | 风险 |
|---|---|---|
| **R1 最小贯通** | 把 `observability_center_state.json` + `oc_bus_runtime.jsonl` 接入统一学习契约作为第 5 个输入源（`strict_context` 增补 OC 摘要）；并在 `analyze_and_send.py` 报告链暴露 OC 健康度 | 低（只读接入，不改协调器逻辑） |
| **R2 调度贯通** | 为 OC 建每日定时入口（scheduled task 或主链 config-gated sweep 任务，复用 `task_lateral_supply_sweep:4395-4533` 范式），使 OC state 每周期自动刷新 | 低（默认 OFF + 影子范式） |
| **R3 决策贯通** | 在 R1+R2 基础上，让 OC 的决策 artifact（方案 A+）经候选池进入统一学习契约的输入，形成「观测→决策→协调→再观测」闭环 | 中（须守 §3.6.3 三层边界 + 人工拍板） |

**我的建议：R1+R2 先行（本轮可做，风险低且直接消除「摄像头」状态），R3 随方案 A+ 的 A3 批次一并落地。**

---

## 7. 附：实测证据索引

| 事实 | file:line |
|---|---|
| 主链唯一 OC import | `src/app/auto_scheduler_v8.py:1349` |
| span 4 调用点 | `src/app/auto_scheduler_v8.py:1360/1382/1400/1433` |
| span 写入路径 | `src/core/observability/oc_runtime.py:24` |
| OC state 写入 | `src/core/observability/oc_state.py:87-112` |
| OC 离线构建（覆写式总线） | `scripts/build_observability_center.py:47` |
| OC promotion 账本 | `src/core/observability/oc_control.py:637` |
| OC 账本无解析消费者 | `scripts/run_oc_apply.py:196-197`（仅 stat） |
| monitor 层零 OC 引用 | `grep observability\|oc_bus\|oc_runtime monitor/` → 空 |
| 报告链零 OC 引用 | `grep observability\|oc_bus\|oc_state src/app/analyze_and_send.py` → 空 |
| 统一学习契约（协调点） | `src/app/auto_scheduler_v8.py:3096-3207` |
| 契约四输入源 | `signal_gate_state.json` / `structural_break_state.json` / `evaluation_feedback.json` / `self_evolution_log.json` |
| 契约产出覆盖训练动作 | `src/app/auto_scheduler_v8.py:3237-3248` |
| 21 任务无 OC 任务 | `logs/workflow_state.json` tasks（`process_monitor` 是过程监控，非 OC） |
| OC 影子范式模板 | `src/app/auto_scheduler_v8.py:4395-4533` `task_lateral_supply_sweep` |

---

*本报告为只读审计，未修改任何生产代码。修复方向待客户拍板。*
