# PL5 整合度审计 · 断言核实表（trust-but-verify）

> **核实时间**：2026-10-25 16:55–17:15（只读，零改动）
> **核实对象**：`PL5 系统整合度深度审计报告`（下称「原报告」）
> **方法**：逐条重测原报告的关键断言，不采信其结论表述；代码断言读源码，状态断言读磁盘实测文件。
> **结论摘要**：原报告**主干判断成立**，但有 **3 处需修正**（其中 1 处显著影响优先级）、**3 处新发现**（原报告未覆盖）。

---

## 一、成立的断言（代码级 / 实测确认）

| # | 原报告断言 | 核实方式 | 实测证据 |
|---|---|---|---|
| 1 | P0-1 `_save_state` 保存时重算 `cycle_date` | 读 `src/core/workflow/orchestrator.py:346-349` | `:349` `self.state["cycle_date"] = self._get_current_cycle_date().isoformat()` 直接写在 `_save_state()` 内，确属保存时重算 |
| 2 | P0-1 污染链：加载侧按 `cycle_date` 判重置 | 同上 `:276-299` | `:282` `if loaded_cycle_date != current_cycle_date:` → `_init_state()`；相等则沿用旧 state |
| 3 | P0-3 任务口径 26 vs 24 | 实测 `logs/workflow_state.json` | `tasks` **len=26**，`status 分布={'completed': 24, 'pending': 2}`；`scheduler_v8_status.last_run_total=24` |
| 4 | P0-3 `current_task` 残留 | 实测 `logs/scheduler_v8_status.json` | `current_task='可观测中心'`，而 `last_successful_run=2026-10-25T06:53:52`（周期已结束 10 小时） |
| 5 | P0-3 自认不一致 | 实测 `logs/cycle_invariants.json` | `passed=False`，`failed_checks=["workflow_terminal","learning_contract_single_record"]` |
| 6 | P0-3 自认全绿 | 实测 `logs/state_registry_check.json` | `ok=43, total=43, missing=0, stale=0, writer_only=0` |
| 7 | **P0-5 学习契约同周期重复（2026283）** | 实测 `cycle_invariants.checks` | `last_two_cycles=['2026283','2026283'], duplicate=True, data_latest=2026283` |
| 8 | P1-2 `direction_card.py:254` 恒 `BELOW_GATE` | 读 `src/core/self_learn_guidance/direction_card.py:245-260` | `gate_verdict=VERDICT_BELOW_GATE`、`applied=False` **硬编码**；注释自述「P0 观察：诚实报告未达准入门」 |
| 9 | P0-2 `find_pipeline_pid` 只认 `pl5_daily.py` | 读 `monitor/pl5_proc_utils.py:84,175-186` | `_PIPELINE_SCRIPTS = ("pl5_daily.py",)`，且 `require_schedule=True` |
| 10 | P0-2 `today_cycle_done` 只看单字段 | 读 `monitor/pl5_proc_utils.py:226-270` | `ts = data.get("last_successful_run")`，无 `workflow_state` 交叉校验 |
| 11 | P0-2 watchdog 进程名表是旧名 | 读 `scripts/watchdog.ps1:8-13` | `$PL5_IDENTIFIERS=@('auto_scheduler_v8','process_watchdog','prevent_sleep','pl5_intelligent_system')` —— 无 `pl5_guard`/`pl5_keepalive`/`pl5_daily` |
| 12 | 锚点 23:01 / 21:16 | 读 `orchestrator.py:18-19` | `DATA_FETCH_TIME = time(23,1)`、`SEND_REPORT_TIME = time(21,16)` |
| 13 | 计划任务触发时刻 23:16 | `Get-ScheduledTask` 实测 | `PL5_DailyCycle` Trigger StartBoundary = `2026-10-25T23:16:00+08:00`，Enabled=True |

---

## 二、需修正的断言（3 处）

### 修正 1（**影响最大**）：P0-2 的触发链活跃度被高估

原报告 1.3 列出「6 个触发者」，并把 `watchdog.ps1:155/196`、`PS1 DailyCycle 23:16`、`PS1 SendReport 21:16` 当作**运行中**的重复触发源。

**实测计划任务全表（`Get-ScheduledTask`）**：

| 任务名 | 触发 | LastRunTime | LastTaskResult | 判定 |
|---|---|---|---|---|
| `PL5_DailyCycle` | 23:16 每日 | **1999/11/30** | **267011** (0x41303 从未运行) | ❌ **从未运行** |
| `PL5_DataQualityGate` | 06:25 每日 | 2026/10/25 08:43 | 0 | ✅ 活跃 |
| `PL5_ObservabilityCenter` | 07:05 每日 | **1999/11/30** | **267011** | ❌ **从未运行** |
| `PL5_PreCycleAuditGate` | 22:45 每日 | 2026/10/24 22:45 | 0 | ✅ 活跃 |
| `PL5_PreLaunch_FreeMemory` | 21:55 每日 | 2026/10/24 21:55 | 0 | ✅ 活跃 |

- **不存在** watchdog 计划任务（全表按 `watchdog|guard|send|PL5` 匹配，仅上述 5 项）
- **不存在** SendReport 计划任务

**修正后的真实触发拓扑**：

| 触发者 | 是否活跃 | 说明 |
|---|---|---|
| 人工启动 | ✅ 唯一实际首拉来源 | 与既有运维口径一致（「22:00 靠计划任务拉起」本就是错的） |
| `pl5_guard.py` / `cycle_sentinel.py` | ✅ 活跃（实测 PID 9988 / keepalive 4848） | pre_audit 锁 + today_cycle_done + 配额 |
| `PL5_DailyCycle` (23:16) | ❌ 从未运行 | 潜在雷：一旦启用 + watchdog 也启用，才有重复触发风险 |
| `PL5_ObservabilityCenter` (07:05) | ❌ 从未运行 | OC 状态文件的 `built_at=09:00:47` 是人工刷新，非任务产出 |
| watchdog.ps1 | ❌ 无计划任务 | 文件存在但不在跑 |
| `--task send_report` | ❌ 无计划任务 | 仅主链 step16 调用 |

**影响**：P0-2 从「正在发生的重复执行风险」降级为「**休眠缺陷**」。但**它仍是 P0**，因为：
1. `PL5_DailyCycle` 任务存在且 Enabled=True，任何一次手工 Run 或系统重启后补跑都会引爆；
2. watchdog.ps1 若被挂进计划任务（我上一轮的建议之一）则立即引爆 —— **该建议必须撤回**。

### 修正 2：`models/system_health.json` 的字段描述错误

原报告 1.2 表称该文件含 `tasks_total=24、success=24、pending=2`。

**实测该文件键**：`['components','critical_reasons','degraded_reasons','generated_at','overall','schema','slo']` —— **不含** `tasks_total/success/pending`。

正确读法：
- `overall = "degraded"`
- `degraded_reasons = ["pending_tasks=['learning_contract', 'observability_center_sweep']"]`
- `slo.composite = 82.5`、`slo.availability = 50.0`、`slo.status = "degraded"`
- `tasks_total=24 / success=24` 实际在 `logs/scheduler_v8_status.json`（`last_run_total` / `last_run_success_count`）

**结论不变**（该文件确实自报 degraded，与 scheduler 的「24/24 success」相反），但字段引用需订正，否则排障时按错误键名查不到。

### 修正 3：「cycle_invariants 内部自相矛盾」实为**时序错位**

核实中一度判定：`cycle_invariants` 的 `system_health_not_critical` 报 `overall=healthy, slo=100.0`，而磁盘 `models/system_health.json` 是 `degraded/82.5`，故「同一个不变量文件内部自相矛盾」。

**订正**：`cycle_invariants.py:52` 读的**确实**是 `MODELS / "system_health.json"`，无第二数据源。差异来自写入时序：

| 文件 | generated_at |
|---|---|
| `logs/cycle_invariants.json` | `2026-10-25T16:15:10.726803` |
| `models/system_health.json` | `2026-10-25T16:16:36.504628` |

**system_health 晚 86 秒才更新** ⇒ invariants 读到的是上一版（healthy/100）。

**但这仍是缺陷，只是换个名字**：两个互相判定的观测产物无同步保证，读者看到的「一致性」取决于采样瞬间。属 P1 观测层问题，不是 P0。

---

## 三、原报告未覆盖的新发现（3 处）

### 新发现 1：非主链进程在非运行时段写 `workflow_state`

```
cycle_date   = 2026-10-24
updated_at   = 2026-10-25T15:34:26.378880+08:00   ← 主链 06:53 已结束
workflow_status = completed
```

今天 15:34:26 有进程调用了 `orchestrator._save_state()`。此时 `_get_current_cycle_date()` 在 15:34 落 `<= 21:16` 分支返回 `10-24`，故**尚未污染**。但这条路径证明：**`_save_state` 的调用者不限于主链**，P0-1 的污染窗口比原报告描述的更宽（任何非主链进程在 23:01–23:59 之间保存都会把 `cycle_date` 推到新日期）。

**待定位**：谁在 15:34 写的？（候选：`build_observability_center.py`、`daily_check.py`、诊断脚本）

### 新发现 2：`system_health_not_critical` 的判据只排 `critical`

`cycle_invariants.py:103-107`：

```python
_add("system_health_not_critical",
     bool(health) and health.get("overall") != "critical",
     ...)
```

`degraded` **也能通过**。因此「不变量全绿」与「系统健康」不是同一命题 —— 今天 `overall=degraded` 而该 check 仍可判 passed（若读到的快照是 degraded）。原报告「registry 绿 vs invariants 红」的对比成立，但还应补一条：**invariants 内部这一项本身就是弱判据**。

### 新发现 3：两个「幽灵任务」从未被调度过

`workflow_state.tasks` 中的 `learning_contract` 与 `observability_center_sweep`：

```json
{"status":"pending","start_time":null,"end_time":null,"result":null,
 "error":null,"retry_count":0,"last_executed_time":null,"is_missed":false}
```

`retry_count=0` + `start_time=null` + `is_missed=false` ⇒ **一次都没进入执行**，不是「跑了失败」。而 `auto_scheduler_v8.py:618-619` 明确注册了 `("learning_contract", "任务23: 统一学习契约", "task_learning_contract")`。

⇒ `workflow_terminal` 的失败是**结构性假红**：只要这 2 个任务在任务表里而调度器永不执行，`cycle_invariants` 就永远红。这解释了为什么 `passed=False` 已持续多轮却无人处理。

---

## 四、今晚 22:00 的风险窗口（关键结论）

**今晚不会触发 P0-1**。推演：

| 时点 | `_get_current_cycle_date()` | 加载到的 `cycle_date` | 是否重置 |
|---|---|---|---|
| 今晚 23:21（沿用昨夜节奏） | 23:21 ≥ 23:01 → **10-25** | 10-24 | ✅ 不相等 → 重置 → 正常 |
| 今晚 22:00 若立即 init | 22:00 ∈ (21:16, 23:01) → **10-24** | 10-24 | ⚠️ **相等 → 不重置 → 全链 SKIPPED** |

⇒ **22:00 拉起进程、且 orchestrator 在 23:01 之前完成初始化** → 今晚就会空跑。
⇒ 昨夜之所以安全：日志显示 orchestrator 实际在 `10-25 00:00:48` 才加载状态（`daily_cycle_run_PROD_20261025.log:21`），已过 23:01。

**这是今晚唯一需要决策的时效性问题**：是否在 22:00 前修掉 `orchestrator.py:349`，或今晚刻意把启动推迟到 23:01 之后。

---

## 五、给架构师的约束（分批边界）

| 批次 | 内容 | 时间窗 | 风险 |
|---|---|---|---|
| **B0**（今晚前可做） | `cycle_date` 只读不写（`:349` 移除）+ 回归锁 | 17:30–20:00 | 中（触主链状态机，但改动面 1 行） |
| **B1**（今晚前可做） | 幽灵任务处置（接线或移出任务表）+ `current_task` 收尾置 None + 学习契约 upsert | 17:30–21:00 | 低–中 |
| **B2**（本轮不动，出方案） | 预测单一路径（P0-4）/ 触发权收敛（P0-2）/ StatusService（P0-3 根治） | 需拍板 | 高 |
| **B3**（本轮不动，出登记表） | 48 死模块退役 / 配置单入口 / 状态治理扩面 / 检测器三段契约 | 需拍板 | 高（涉及删代码） |

**红线（不可越）**：
- 避 22:56–23:25；改动下周期生效
- 任一 `.py` 改动须 `pre_deploy_smoke` + 相关 pytest + `test_production_write_isolation`
- 不删生产主路径代码；不新增状态文件表达新结论
- **撤回**上一轮我提的「把 watchdog.ps1 挂进计划任务」建议 —— 它是旧进程名表 + 无 cycle-done 校验，挂上即引爆重复拉链
