# PL5 今日优化总结（2026-11-22）

> 提交：`182a49e feat(supervisor): 落地六维监督与闭环动作仲裁执行、Verify+Learn 回灌熔断`
> 分支：`fix/dtz-stage1-nonhotpath`
> 范围：20 个文件，+3022 / -8
> 结论：六维只读监督、动作仲裁、白名单真实执行、Verify+Learn 回灌与熔断全链落地；锁箱台账读写错位与未就绪报告堆积同步修复。

---

## 1. 今日目标

围绕「监督子系统不仅要看清现状，还要知道下一步怎么做，并能在受控范围内自动执行」逐层推进：

1. 建立六维只读监督，按周期产出报告与结构化快照，并给出下一步行动建议。
2. 阶段 1：建立「六维态势 + super_learning 建议 → 下一动作」仲裁矩阵（纯函数；健康阻断消费 overall / closed_loop / training 三维 verdict）。
3. 阶段 2：开放白名单动作的真实执行，带冷却、逐动作开关与非阻断护栏。
4. 阶段 3：验证上一周期执行是否生效，把结论回灌为统计与熔断，形成闭合回路。
5. 同步修复锁箱评估的台账目录读写错位与 NOT_READY 报告堆积问题。

---

## 2. 变更总览

| 模块 | 主要文件 | 作用 |
| --- | --- | --- |
| 六维监督 | `scripts/supervisor/build_supervisor_report.py` | 采集六维证据，产出 md 报告、json 快照、行动建议 |
| 动作仲裁 | `src/core/supervisor/action_arbiter.py` | 纯函数决策矩阵，输出唯一动作与执行许可 |
| 动作执行 | `src/core/supervisor/action_executor.py` | 白名单真实执行、冷却、开关、指令留痕、非阻断 |
| 验证回灌 | `src/core/supervisor/action_verifier.py` | 验证上一周期执行，累计统计，驱动熔断 |
| 统一入口 | `scripts/supervisor/run_auto_action.py` | shadow/apply 双模式，串联验证、仲裁、执行与台账 |
| 调度接线 | `src/app/auto_scheduler_v8.py` | 任务 28/29 挂链，锚定 OC 快照之前，异常非阻断 |
| 配置 | `config/scheduler_config_v8.json` | 监督开关、执行白名单、验证与熔断参数 |
| 状态注册 | `config/state_registry.yaml` | 新增 6 条 observation 状态/台账登记（总数 51） |
| 锁箱修复 | `src/core/models/model_probs_ledger.py` 等 | 台账目录单一真源；未就绪不落盘 |

---

## 3. 六维监督子系统（观测层）

### 3.1 六个维度

| 维度 | 关键证据 | 说明 |
| --- | --- | --- |
| ① 训练推理运行态 | workflow 状态、训练子任务、最近 top8 准确率、模型退化登记 | 判断训练主链是否完成、模型是否退化 |
| ② 逻辑策略 | 信息哨兵告警、信号门 verdict/edge、证据新鲜度 | 判断逻辑策略与信号门是否异常 |
| ③ 智能学习回灌 | 最近学习动作/置信度、反馈记录数、锁箱期数/断档、super_learning 动作 | 判断学习反馈链路是否运转 |
| ④ 函数的应用 | 特征测试数、过门数、结构不可达数、覆盖率、配置方法 | 判断特征/函数是否真正被应用 |
| ⑤ 超参数激活 | 最佳超参是否 applied、选中模型、策略组合、自适应学习率 | 判断超参是否选定并生效 |
| ⑥ 链路闭环态 | 周期不变量、系统健康、调度成功/失败/阻塞任务 | 判断整链是否闭环健康 |

每个维度输出 `PASS / WARN / FAIL / UNKNOWN`，整体取最差；单维采集异常不影响其余维度。

六维产出的是态势与 `P0 / P1 / P2` 建议（包括① training_runtime 在内的前五维同样可能 `FAIL`）；仲裁的健康阻断只消费 `overall / closed_loop / training` 三维 verdict 与 super_learning 建议，并非「只有第⑥维能 FAIL」。

### 3.2 产出与调度

- 报告：`deliverables/supervisory/`
- 快照：`logs/supervisor_snapshot.json`（schema `pl5.supervisor/1.1`）
- 行动建议：按 `P0 / P1 / P2` 排序，`next_action` 取首条；六维全 PASS 时输出「维持现状」。
- 调度任务：`supervisor_sweep`（任务 28），锚定 `send_report` 之后、`observability_center_sweep` 之前。
- 设计约束：必须排在 OC 快照之前，避免 OC 看到本任务 pending，触发 O-111② 的 `pipeline.healthy` 结构性恒 False。

---

## 4. 闭环监督三阶段

### 4.1 阶段 1：影子仲裁（决策矩阵）

输入为六维快照的态势/建议与 `models/super_learning_state.json` 的 `last`，输出唯一动作与决策依据；其中健康阻断仅消费 `overall / closed_loop / training` 三维 verdict，重训降级再叠加 `training` 维与置信度闸门。

| 条件 | 决策 | 说明 |
| --- | --- | --- |
| 动作非法/缺失 | `observe` | 白名单回退 |
| overall=FAIL 或 closed_loop=FAIL | `blocked` | 链路不健康时阻断 |
| 重训类且 `auto_apply_allowed=True`、置信度 ≥ 0.65、训练维非 FAIL | `execute` | `full_retrain` 仍要求人工确认 |
| 重训类但闸门未过 | `downgrade` → `monitor_and_validate` | 与既有训练契约一致 |
| `collect_more_data` / `validate_signal` | `execute` | apply 模式可自动执行 |
| `observe` / `monitor_and_validate` | `observe` | 无需执行 |
| 动作命中熔断 | `blocked` | 阶段 3 守卫 |

仲裁矩阵本身是纯函数、不直接执行任何动作；当前生产 `closed_loop_auto_action.mode="apply"`，白名单动作经执行器真实落地（见 §4.2）。`--mode shadow` 是保留的回退/验证选项，仅在该模式下 `will_execute` 恒为 False、只写决策台账、不触碰生产权重。

### 4.2 阶段 2：白名单真实执行

| 动作 | 执行语义 | 结果 |
| --- | --- | --- |
| `validate_signal` | 复用 `gate_api.run_signal_gate_sweep` 做只读信号门重评估 | `ok` |
| `collect_more_data` | 写补数据指令 `models/auto_action_directive.json` | `directive` |
| `incremental_retrain` | 写重训确认指令，不启动训练、不开主链 auto_apply | `directive` |
| `full_retrain` | 仲裁器恒要求人工确认，永不进入执行器 | 不执行 |

执行护栏：

- 每周期仅执行仲裁出的唯一动作。
- 同一动作距上次成功执行需满足 `cooldown_cycles`（当前 1）。
- `execute_actions` 支持逐动作开关。
- 白名单之外、熔断打开、开关关闭、冷却未满均跳过并记录原因。
- 任何执行异常被捕获，主链不中断。

### 4.3 阶段 3：Verify + Learn 回灌

每周期先验证上一周期执行，再仲裁本周期动作。

| 动作 | verified | pending | failed | ineffective |
| --- | --- | --- | --- | --- |
| `validate_signal` | 信号门状态在执行后刷新且含 verdict | 不适用 | 状态缺失、缺 verdict 或早于执行时间 | 连续无 edge 达 3 次 |
| `collect_more_data` | 数据期号越过指令周期 | 期号尚未前进 | 期号回退 | 超过 2 周期仍未前进 |
| `incremental_retrain` | 执行后出现新模型 save | 尚无新模型（指令待消费） | 不适用 | 超过 2 周期仍无新模型 |

回灌内容：

- 逐动作累计 `verified / failed / ineffective / pending`。
- `consecutive_bad`：连续未通过计数，`verified` 时清零。
- `no_edge_streak`：信号门连续无 edge 计数。
- `guard`：下一周期仲裁器与执行器共同消费的熔断守卫。

### 4.4 熔断状态机

- 逐动作独立熔断，连续 3 次 `failed/ineffective` → 打开。
- 打开期间：仲裁器输出 `blocked`，执行器跳过并标记 `circuit_open`。
- 打开满 3 个周期 → 自动复位并重新计数。
- 支持入口脚本 `--reset-breaker` 手动复位。
- 熔断只作用于闭环监督自身的自动动作，不影响主链训练与预测。

---

## 5. 锁箱修复

针对 M1-06 锁箱同步/评估的二次复检问题：

1. **台账目录读写错位**
   - 新增 `model_probs_ledger.ledger_dir()` 作为单一真源，统一读取 `PL5_MODEL_PROBS_LEDGER_DIR`。
   - 写入端、shadow 评估、调度器门控共用同一解析，避免「写 A 目录、读 B 目录」导致期数恒 0。
2. **未就绪报告堆积**
   - shadow 评估与 prospective 评估在 `status != READY` 时不再落盘。
   - 状态行走 stdout，由调度器日志捕获，避免每日向 `results/` 堆积 NOT_READY 报告。

对应守卫：`tests/unit/test_lockbox_sweep_correctness.py`。

---

## 6. 配置与状态注册

### 6.1 监督配置

```json
{
  "supervisory_subsystem": {
    "enabled": true,
    "report_dir": "deliverables/supervisory",
    "snapshot_path": "logs/supervisor_snapshot.json"
  },
  "closed_loop_auto_action": {
    "enabled": true,
    "mode": "apply",
    "state_path": "models/auto_action_state.json",
    "ledger_path": "logs/auto_action_ledger.jsonl",
    "directive_path": "models/auto_action_directive.json",
    "verify_state_path": "models/auto_action_verify_state.json",
    "verify_ledger_path": "logs/auto_action_verify_ledger.jsonl",
    "cooldown_cycles": 1,
    "execute_actions": {
      "validate_signal": true,
      "collect_more_data": true,
      "incremental_retrain": true
    },
    "verify": {
      "pending_max_cycles": 2,
      "no_edge_threshold": 3
    },
    "breaker": {
      "failure_threshold": 3,
      "reset_after_cycles": 3
    }
  }
}
```

### 6.2 状态文件

| 文件 | 作用 | 注册模式 |
| --- | --- | --- |
| `logs/supervisor_snapshot.json` | 六维监督结构化快照 | observation |
| `models/auto_action_state.json` | 最新决策、执行、验证与 guard | observation |
| `logs/auto_action_ledger.jsonl` | 每周期决策与执行台账 | observation |
| `models/auto_action_directive.json` | 补数据/重训确认指令 | observation |
| `models/auto_action_verify_state.json` | 逐动作验证统计与熔断状态 | observation |
| `logs/auto_action_verify_ledger.jsonl` | 每周期验证与熔断台账 | observation |

状态注册表共 51 条，新增项均为 `mode: observation`，不宣称影响预测。

---

## 7. 验证与证据

### 7.1 测试

| 测试文件 | 数量 | 覆盖重点 |
| --- | --- | --- |
| `test_supervisor_report.py` | 20 | 六维采集、verdict、建议与快照 |
| `test_supervisor_sweep_wiring.py` | 9 | 任务 28 挂链、锚位、非阻断 |
| `test_action_arbiter.py` | 18 | 决策矩阵、重训闸门、熔断守卫 |
| `test_action_executor.py` | 12 | 白名单、冷却、开关、指令、circuit_open |
| `test_action_verifier.py` | 15 | 验证口径、统计、熔断触发/复位 |
| `test_auto_action_shadow.py` | 6 | 影子不执行、台账追加、异常降级 |
| `test_auto_action_sweep_wiring.py` | 9 | 任务 29 挂链、参数透传、payload |
| `test_lockbox_sweep_correctness.py` | - | 台账目录统一与未就绪不落盘 |

### 7.2 回归结果

- 聚焦测试：60 项通过；最终复核 54 项通过。
- Ruff：全部通过。
- 全量单元回归：`3098 passed, 4 skipped, 1 failed`。
- `O-8 生产零写入哨兵`：硬失败 0。
- 唯一失败：`test_o116_sentinel_alpha_budget.py::test_exit_code_is_owned_by_primary_arm_only`，为本次改动前已存在的判据问题，与监督子系统无交集。

### 7.3 端到端冒烟

- 熔断场景：上一周期执行异常 → 验证 `failed` → 熔断打开 → 仲裁 `blocked`，执行 `skipped_reason=circuit_open`。
- 正常场景：信号门状态刷新 → 验证 `verified` → 守卫关闭 → 本周期动作继续执行 `ok`。

---

## 8. 运行与回退

```powershell
# 影子模式：只记录，不执行
python scripts/supervisor/run_auto_action.py --mode shadow

# 手动复位熔断（建议影子模式，避免同次执行动作）
python scripts/supervisor/run_auto_action.py --mode shadow --reset-breaker

# 查看状态
Get-Content models\auto_action_state.json
Get-Content models\auto_action_verify_state.json
Get-Content logs\auto_action_ledger.jsonl -Tail 5
```

回退方式：

- 整体关闭监督动作：`closed_loop_auto_action.enabled=false`。
- 退回影子：`closed_loop_auto_action.mode="shadow"`。
- 单独关闭某动作：`execute_actions.<action>=false`。
- 关闭六维监督：`supervisory_subsystem.enabled=false`。

---

## 9. 边界与未开启项

1. `full_retrain` 永不自动执行，始终要求人工二次确认。
2. `incremental_retrain` 当前只写指令，主链 `auto_apply` 未开启，不改变现有重训行为。
3. `collect_more_data` 的真实历史回补由主链 `data_fetch` 承担，监督侧只下指令。
4. 六维监督与动作台账均为观测/执行辅助，不替代 recheck 深度复检与审计门，不作生产决策依据。
5. 本次提交未包含 `models/*.json`、`logs/*`、`deliverables/supervisory/` 等运行态产物。

---

## 10. 后续建议

1. 若需让 `incremental_retrain` 真正自动重训，需单独授权并接线主链 `auto_apply` 消费 directive，同时保留候选模型校验与失败回退。
2. 可将验证状态与熔断摘要纳入六维监督报告或 OC 快照，减少人工翻台账成本。
3. 可基于逐动作长期有效率调优 `cooldown_cycles` 与熔断阈值，但应先积累多个周期的验证样本。
4. 持续保留 O-116 判据问题的独立跟踪，不与监督子系统改动混在一起处理。

---

## 附：今日提交文件清单

- `config/scheduler_config_v8.json`
- `config/state_registry.yaml`
- `scripts/experiments/run_model_probs_shadow.py`
- `scripts/experiments/run_prospective_lockbox_eval.py`
- `scripts/supervisor/build_supervisor_report.py`
- `scripts/supervisor/run_auto_action.py`
- `src/app/auto_scheduler_v8.py`
- `src/core/models/model_probs_ledger.py`
- `src/core/supervisor/__init__.py`
- `src/core/supervisor/action_arbiter.py`
- `src/core/supervisor/action_executor.py`
- `src/core/supervisor/action_verifier.py`
- `tests/unit/test_action_arbiter.py`
- `tests/unit/test_action_executor.py`
- `tests/unit/test_action_verifier.py`
- `tests/unit/test_auto_action_shadow.py`
- `tests/unit/test_auto_action_sweep_wiring.py`
- `tests/unit/test_lockbox_sweep_correctness.py`
- `tests/unit/test_supervisor_report.py`
- `tests/unit/test_supervisor_sweep_wiring.py`
