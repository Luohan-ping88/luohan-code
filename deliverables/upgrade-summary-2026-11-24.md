# 闭环监督升级总结（方案 A / D 落地与方案 C 工具就绪）

- 日期：2026-11-24
- 范围：闭环监督子系统（六维监督 / 动作仲裁 / 执行 / Verify+Learn / 熔断）
- 分支：`fix/dtz-stage1-nonhotpath`
- 提交：`d45e379`（方案 A + D）、`b3bbf87`（方案 C 标定工具）
- 结论：**阶段一已上线并灰度开启；阶段二（阈值标定）工具就绪，待样本积累**

---

## 1. 背景与决策

上一轮优化总结（`deliverables/optimization-summary-2026-11-24.md`）识别出闭环监督的 4 类遗留问题，其中两项低风险、可立即推进：

1. **无真实执行样本** → 验证/熔断阈值全为先验值，无法标定。
2. **健康阻断「全有全无」** → 链路不健康时连只读排查动作 `validate_signal` 也被阻断，形成「无样本 → 无法调参 → 继续无样本」的死锁。
3. **闭环统计未进主报告** → 验证计数/熔断状态只在 `models/auto_action_verify_state.json` 与台账 jsonl 中，需人工翻文件。
4. **六维判定精度待升**（方案 E，需另行评估）。

据此确定分阶段路线：

| 阶段 | 内容 | 状态 |
|---|---|---|
| 阶段一 | 方案 A（健康阻断分级 + 只读豁免）、方案 D（闭环统计入快照与日报） | **已完成并灰度** |
| 阶段二 | 方案 C（阈值数据驱动标定，需 ≥20 周期样本） | 工具已就绪，**等样本** |
| 阶段三 | 方案 B（专用动作）、方案 E（判定精度） | 未启动 |

---

## 2. 方案 A：健康阻断分级与只读动作豁免

### 2.1 变更点

| 文件 | 位置 | 变更 |
|---|---|---|
| [action_arbiter.py](file:///f:/PL5/src/core/supervisor/action_arbiter.py#L32) | L32 | 新增 `READONLY_ACTIONS = ("validate_signal",)` |
| [action_arbiter.py](file:///f:/PL5/src/core/supervisor/action_arbiter.py#L44-L50) | L44-50 | `arbitrate()` 新增关键字参数 `exempt_readonly: bool = False`（默认 False，行为完全向后兼容） |
| [action_arbiter.py](file:///f:/PL5/src/core/supervisor/action_arbiter.py#L86-L92) | L86-92 | 健康阻断分支增加豁免条件：`overall/closed_loop=FAIL` 且豁免开启且动作属只读集时，不阻断，落到「非重训动作」分支 |
| [action_arbiter.py](file:///f:/PL5/src/core/supervisor/action_arbiter.py#L134-L138) | L134-138, L151 | 返回新增 `health_exempted` 字段，仅用于台账/快照可观测 |
| [run_auto_action.py](file:///f:/PL5/scripts/supervisor/run_auto_action.py#L73-L75) | L73-75 | 从配置读 `health_block.exempt_readonly` 并透传仲裁器 |
| [scheduler_config_v8.json](file:///f:/PL5/config/scheduler_config_v8.json#L331-L334) | L331-334 | 新增 `health_block.exempt_readonly`，**已灰度设为 true** |

### 2.2 行为矩阵（`overall/closed_loop = FAIL` 时）

| `super_learning` 建议 | 豁免关闭（false） | 豁免开启（true） |
|---|---|---|
| `validate_signal`（只读） | blocked | **execute**（`would_execute=true`） |
| `collect_more_data`（写指令） | blocked | blocked（不变） |
| `incremental_retrain` / `full_retrain` | blocked | blocked（不变） |
| `observe` / `monitor_and_validate` | blocked（decision）/ observe（final_action，不变） | blocked（decision）/ observe（final_action，不变） |

> 豁免**只覆盖只读动作**，写指令与重训类动作在链路不健康时仍被阻断。
> ⚠️ 语义说明：本表列值为 `decision`。`observe`/`monitor_and_validate` 在 `overall/closed_loop=FAIL` 下 `decision=blocked`（不在 `READONLY_ACTIONS`，豁免不生效），`final_action=observe` 不变；两类动作本就不执行，实际效果与 `blocked` 一致。（2026-11-24 按复核报告 `deliverables/supervisor-recheck-2026-11-24.md` §6.5 方案一订正，原表述混用了 `final_action` 值。）

### 2.3 期间发现并修复的隐患：配置 BOM 导致开关静默失效

灰度验证时发现：若配置文件带 UTF-8 BOM，`json.load(encoding="utf-8")` 抛异常被 `_read_json` 静默吞掉并返回 `{}`，**灰度开关会静默变回默认关闭**。已把
[run_auto_action.py](file:///f:/PL5/scripts/supervisor/run_auto_action.py#L45-L52) 的 `_read_json` 改为 `utf-8-sig`（兼容带/不带 BOM），消除此类静默故障。

---

## 3. 方案 D：闭环统计并入快照与日报

| 文件 | 位置 | 变更 |
|---|---|---|
| [build_supervisor_report.py](file:///f:/PL5/scripts/supervisor/build_supervisor_report.py#L322-L362) | L322-362 | 新增 `_collect_closed_loop_stats(root)`：只读聚合 `models/auto_action_state.json` + `models/auto_action_verify_state.json`；缺失/损坏/空对象均返回 `{}` |
| [build_supervisor_report.py](file:///f:/PL5/scripts/supervisor/build_supervisor_report.py#L401) | L401 | `evidence.update(...)` 把统计并入⑥ 链路闭环态证据 |
| [reporting.py](file:///f:/PL5/src/app/tasks/reporting.py#L26-L71) | L26-71 | 新增纯函数 `build_closed_loop_summary(models_dir)`，输出一行中文摘要，任何失败返回空串 |
| [reporting.py](file:///f:/PL5/src/app/tasks/reporting.py#L273-L277) | L273-277 | 摘要追加到 `_research_summary`，随每日邮件正文渲染 |

新增可见字段（仅追加 evidence，**不升 schema、不改维度、不改 verdict**）：

```
auto_action_mode / auto_action_decision_count / auto_action_consecutive_degraded
auto_action_last{super_action, final_action, decision, will_execute, reason}
auto_action_verify_cycle / auto_action_verify_totals{verified, failed, ineffective, pending}
auto_action_open_actions / auto_action_guard_all_closed
```

约束原因：既有测试硬断言 schema 为 `pl5.supervisor/1.1` 且维度固定为 6 个，故只追加证据字段。

---

## 4. 方案 C：阈值标定工具（就绪，等样本）

新工具 [calibrate_closed_loop.py](file:///f:/PL5/scripts/supervisor/calibrate_closed_loop.py)：

- 输入：`logs/auto_action_verify_ledger.jsonl`（逐周期验证台账）+ 配置中的当前阈值。
- 统计：逐动作有效率、坏链长度、`validate_signal` 无 edge 链长度、pending 间距。
- 建议规则（最近秩 P90，含安全夹取）：

| 阈值 | 来源 | 夹取区间 |
|---|---|---|
| `breaker.failure_threshold` | 坏链（failed/ineffective 连续段）长度 P90 | 2 ~ 6 |
| `verify.no_edge_threshold` | `validate_signal` 无 edge 链长度 P90 | 2 ~ 6 |
| `verify.pending_max_cycles` | ineffective 中 pending 间距 P90 | 1 ~ 5 |

- **样本门槛**：有效验证事件 < 20 时只输出「不足，暂不建议调阈值」，不产出任何变更建议。
- **只读纪律**：不写文件、不改配置；命令行支持 `--json`、`--min-samples`、`--root`、`--config`、`--verify-ledger-path`。

当前真实数据试跑（2026-11-24，只读）：

```
样本：有效验证事件 0（门槛 20）→ 不足，暂不建议调阈值
breaker.failure_threshold: 3 -> 3 （不变）
verify.no_edge_threshold: 3 -> 3 （不变）
verify.pending_max_cycles: 2 -> 2 （不变）
```

---

## 5. 影子验证证据

使用真实生产状态（快照 `overall=FAIL`、`closed_loop=WARN`；`super_learning` 建议 `validate_signal`；熔断全关闭），以 `mode=shadow` 跑 A/B，四个输出路径全部重定向到 `%TEMP%`：

| 运行 | `exempt_readonly` | super_action | final_action | decision | would_execute | will_execute | health_exempted |
|---|---|---|---|---|---|---|---|
| A 基线 | false | validate_signal | observe | **blocked** | false | false | false |
| B 豁免 | true | validate_signal | validate_signal | **execute** | true | **false** | true |

结论：

1. 豁免按预期把只读动作从 `blocked` 翻为 `execute`。
2. `will_execute=false` 确认影子模式**不真实执行**。
3. 三次运行前后，4 个生产文件（`models/auto_action_state.json`、`models/auto_action_verify_state.json`、`logs/auto_action_ledger.jsonl`、`logs/auto_action_verify_ledger.jsonl`）SHA256 **全部未变**，即生产零写入。

---

## 6. 灰度状态与回退

| 配置项 | 当前值 | 说明 |
|---|---|---|
| `closed_loop_auto_action.enabled` | `true` | 闭环总开关 |
| `closed_loop_auto_action.mode` | `apply` | 仲裁通过后真实执行 |
| `execute_actions.validate_signal` | `true` | 允许真实执行只读信号门重评估 |
| `cooldown_cycles` | `1` | 同动作每 1 周期最多一次 |
| `health_block.exempt_readonly` | **`true`** | 本次灰度开启项 |

`validate_signal` 的真实执行是**只读重评估**：复用 `signal_gate.run_signal_gate_sweep`，刷新两处观测态——追加台账 `logs/signal_gate_ledger.jsonl`（`signal_gate.py:1004`）并原子写 `models/signal_gate_state.json`（`signal_gate.py:1033`）；两者均为观测态/台账，**不改预测、不改模型权重、不触发重训**。

回退开关（均无需回滚代码）：

| 目的 | 操作 |
|---|---|
| 关闭只读豁免（回到改动前行为） | `health_block.exempt_readonly = false` |
| 整体退回影子（不真实执行） | `closed_loop_auto_action.mode = "shadow"` |
| 整体关闭闭环动作 | `closed_loop_auto_action.enabled = false` |

---

## 7. 质量门禁

| 检查 | 结果 |
|---|---|
| 聚焦回归（supervisor / action_* / auto_action / report / closed_loop） | **211 passed / 0 failed** |
| 全量单元回归（方案 A+D 提交后） | **3121 passed / 4 skipped / 0 failed**，595.94s |
| 标定工具测试 | **11 passed** |
| 标定相关聚焦回归（closed_loop / supervisor / auto_action / calibrat） | **143 passed / 0 failed** |
| O-8 生产零写入哨兵 | **硬失败 0**（共享写槽追加 4 / 观察 0） |
| ruff（全部改动文件） | All checks passed |

> 说明：全量 3121 为方案 A+D 落盘后的结果（较改前基线 3108 增加 13 个新用例）；方案 C 工具为纯新增脚本，以 11 个专属用例 + 143 项聚焦回归准入，**全量未在工具提交后重跑**。

新增/修改测试：

| 测试文件 | 用例数 | 覆盖 |
|---|---|---|
| [test_action_arbiter.py](file:///f:/PL5/tests/unit/test_action_arbiter.py) | +6 | 豁免矩阵：默认阻断、豁免放行、影子 would_execute 但不执行、写指令/重训仍阻断、健康时 no-op |
| [test_supervisor_report.py](file:///f:/PL5/tests/unit/test_supervisor_report.py) | +3 | 统计并入 evidence、缺文件保持 verdict 且无字段、统计不改 verdict |
| [test_closed_loop_reporting.py](file:///f:/PL5/tests/unit/test_closed_loop_reporting.py) | 4（新增） | 邮件摘要纯函数（正常/缺文件/损坏/字段拼接） |
| [test_closed_loop_calibration.py](file:///f:/PL5/tests/unit/test_closed_loop_calibration.py) | 11（新增） | 分位数/链长/样本门槛/三类建议/空台账降级/CLI 只读零写入 |

---

## 8. 提交记录

| 提交 | 内容 | 文件数 |
|---|---|---|
| `d45e379` | 方案 A + D：只读豁免、配置灰度、统计入快照与日报（含 3 份测试） | 8 |
| `b3bbf87` | 方案 C：只读阈值标定工具（含 1 份测试） | 2 |

未提交（按纪律保留在工作区）：`models/*.json` 运行时产物、`deliverables/*` 报告产物、`models/auto_action_state.json` 与 `models/auto_action_verify_state.json`。

---

## 9. 后续路线

1. **样本积累（进行中）**：灰度开启后，每个日循环真实执行一次只读 `validate_signal` 并回灌一条验证样本；`tracking.validate_signal` 的 `verified/failed/ineffective/no_edge_streak` 会随周期增长。
2. **阈值标定（样本 ≥20 后）**：

   **准入判定（只读，先看门槛是否满足）**：

   ```
   python scripts/supervisor/calibrate_closed_loop.py --json
   ```

   读输出 `samples.evaluated`（有效验证事件数）与 `samples.sufficient`：仅当 `sufficient=true`（`evaluated ≥ 20`）才产出调参建议；否则工具按设计只报「样本不足，暂不建议调阈值」，`current` 与 `suggested` 恒等，不产出任何变更。

   **当前进度（2026-11-24 12:23 复核）**：`total_events=1`、`evaluated=0`、`sufficient=false` ⇒ **未达门槛**；三阈值维持 3/3/2。台账中 1 条为 `observe/not_applicable`，不计入有效验证事件。此时**不得调阈值**——门槛 20 是防误调的硬约束，禁止通过改 `--min-samples` 或伪造样本绕过。

   达标后运行 `python scripts/supervisor/calibrate_closed_loop.py` 得到带依据的 P90 建议；阈值变更须人工确认 → 改配置 → 影子对比 ≥5 周期 → 全量回归。
3. **方案 B（专用动作）**：`feature_gate_recheck` / `degeneracy_downgrade_suggest` / `workflow_reconcile`，先以影子台账落地；其中涉及权重的动作需单独授权。
4. **方案 E（六维判定精度）**：`training_runtime` 的「子任务完成但 workflow 未收口」判定与 `function_application` 连续 WARN 分级，须先影子对比。

---

## 10. 风险与控制

| 风险 | 控制措施 |
|---|---|
| 灰度开关静默失效 | `_read_json` 改 `utf-8-sig`；影子 A/B 用生产配置实测翻转生效 |
| 只读动作实际写入生产 | `validate_signal` 仅刷新观测态（`signal_gate_state` + `signal_gate_ledger.jsonl` 台账），不触预测/权重/训练；影子验证 4 文件 SHA256 零变化 |
| 豁免范围扩大 | 白名单常量 `READONLY_ACTIONS` 仅含 `validate_signal`；写指令/重训类不受影响 |
| 阈值误调 | 标定工具只读、样本门槛 20、P90 建议夹取区间、须人工确认 + 影子对比 |
| 报告注入引入新失败点 | `build_closed_loop_summary` 纯函数 + 全异常捕获返回空串，非致命 |
