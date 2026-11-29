# B2 方案：触发收敛 / 状态单一派生 / 预测单路径

> 来源：架构师「整合度修复」设计（`system_design_integration_fix.md` T05）。
> 性质：**方案文档，本轮不动手**。每项须客户拍板后立项，按 T01 的验收纪律执行。
> 前置事实（2026-10-25 实测）：真实触发者=人工 + guard + sentinel；`PL5_DailyCycle` 从未运行但 Enabled=True；watchdog.ps1 无计划任务；`find_pipeline_pid` 只认 `pl5_daily.py`；`MAX_PIPELINE_RESTARTS_PER_DAY=6`（周期间隙快速退出=烧光配额的夜杀器）。

---

## 方案一：触发权收敛（对应审计 P0-2，休眠缺陷排雷）

**目标**：把「该不该跑」的裁决收敛到 guard 一处；其余触发者降级为「只守护进程」或「带锁的任务调用」。

| # | 动作 | 文件:位置 | 说明 |
|---|---|---|---|
| 1.1 | `PL5_DailyCycle` 置 Disabled | 计划任务（**非 .py，须人工执行**） | `Disable-ScheduledTask -TaskName 'PL5_DailyCycle'`；回滚 `Enable-ScheduledTask`。它是「任何一次手工 Run 即引爆重复拉链」的唯一开关 |
| 1.2 | watchdog.ps1 归档 | `scripts/watchdog.ps1` → `_archive/` | 旧进程名表（无 guard/keepalive/daily）恒判未运行；无计划任务不在跑。归档前先确认无任何引用（`Get-ScheduledTask`+bat 全扫） |
| 1.3 | `find_pipeline_pid` 补第二签名 | `monitor/pl5_proc_utils.py:84` | `_PIPELINE_SCRIPTS = ("pl5_daily.py",)` 增补 `-m src.app.auto_scheduler_v8` 的**精确 token 序列**匹配（禁子串，避免误杀同前缀诊断脚本）；`require_schedule` 语义对该签名单独处理 |
| 1.4 | `--task send_report` 纳入锁与完成判定 | `auto_scheduler_v8.py:9482` 附近 | 包 `cycle_launch_lock()`（`pl5_proc_utils.py:103`）+ 前置 `today_cycle_done()` 判定；验收=同周期二次调用直接退出且不写 `last_successful_run` |

**验收口径**：
- 1.1：`Get-ScheduledTask PL5_DailyCycle | % State` → `Disabled`
- 1.3：单测——构造 `-m src.app.auto_scheduler_v8` 进程签名 → `find_pipeline_pid()` 命中；构造 `scripts/xxx_auto_scheduler_v8_probe.py` → 不命中
- 1.4：pytest 新用例（mock 锁与状态文件）+ 实盘次日 `send_report` 单次执行

**风险**：1.3 若把诊断脚本误判为 pipeline，guard 会拒拉（周期丢失）→ 用精确 token 序列+测试对冲；1.4 锁内做邮件外发动作要防死锁（锁只包「判定+登记」段，不包 SMTP）。

---

## 方案二：StatusService 单一派生（对应 P0-3 根治）

**目标**：`workflow_state.json` 是唯一真源；`scheduler_v8_status` / `system_health` / `cycle_invariants` 全部变为**带溯源的派生快照**。

**核心设计**：新增 `src/core/workflow/status_service.py`：

```
SystemStatus = {
  cycle_date, phase, tasks_total, tasks_terminal, current_task, terminal,
  active_tasks,          # ← 审计 H7 已落的链成员集合，终态判定作用域
  out_of_chain_pending,  # ← 幽灵任务可见化（判红依据只看 active_tasks）
}
```

**派生件必须带三件套**：`derived_from`（源文件路径）、`source_updated_at`（源 mtime/updated_at）、`source_cycle_date`。**派生件写入时刻早于源 → 读侧标 `stale=true`**——专治 10-25 实测的 86 秒时序错位（invariants 读到上一版 system_health）。

**读者收敛**：`src/ai/api.py:1308`（值班界面，现读最乐观的 scheduler_v8_status）、`health_aggregator`、邮件/报告全部改读 StatusService。

**验收口径**：
- 三文件同时刻采样一致率 100%（新增对拍测试：同一 state fixture → 三个派生件字段全等）
- 周期结束后 `current_task is None`（回归锁）
- 派生件 stale 标记用例：人工把 `source_updated_at` 拨早 → 读侧 `stale=true`

**风险**：新模块 + 改 3 个消费方，需一个完整周期验证；与 T02 抢时间窗 ⇒ 立项后排「明晚 T02 验证完成」的下一窗口。

---

## 方案三：预测单路径（对应 P0-4，最高风险，最后做）

**现状**：主链预计算 vs `scripts/analyze_and_send.py`（:327/:529/:540-654）即时推理；复用仅校验期号——同周期可产出两套号码（历史 F3 漂移根因）。

**设计**：抽 `src/core/prediction/service.py` 单一推理入口（特征对齐/策略查表/模型加载三处注入点统一）；`analyze_and_send` 改为**消费主链预测快照**而非重算。

**复用校验从单键升级四元组**：`data_version + feature_version + model_pkl_mtime/hash + cycle_date`；任一不符 → 重算，禁止静默复用。

**验收口径**：
- 同一期两条路径输出**逐字节一致**（fixture 回归）
- 篡改四元组任一项 → 必须触发重算（反作弊用例）
- 上线窗口：只在真实 5–6h 主链上验证 ⇒ 排周末窗口，**严禁与其它改动同批**

---

## 实施顺序（2026-10-25 拍板排期）

```
1.1(人工 Disable) ✅ ──→ 1.2(归档 watchdog) ✅ ──→ 1.3/1.4(代码+测试) ✅
                                                        │
方案二 StatusService ←── 等 T02 实盘验证窗口 ──→ 方案三(最后，独立窗口)
```

- **方案二 StatusService** → 等 T02（10-26 22:00 真实启动验证）完成后的**下一窗口**立项：新模块 + 改 3 个消费方，需一个完整周期验证，不与其它改动抢窗口。
- **方案三 预测单路径** → **独占周末完整周期**，严禁与其它改动同批（只在真实 5–6h 主链上验证）。

---

## 落实记录（2026-10-25 晚，方案一全部落地）

| # | 状态 | 证据 |
|---|---|---|
| 1.1 | ✅ 已执行 | `PL5_DailyCycle` State: Ready → **Disabled**（18:05；回滚=`Enable-ScheduledTask`） |
| 1.2 | ✅ 已归档 | `scripts/watchdog.ps1` → `_archive/auto_20261025/watchdog.ps1`（git mv，无活引用残留）；`create_scheduled_tasks.ps1` 注册段移除、汇总行改退役说明（清理列表保留 Watchdog 名，`--RemoveOnly` 仍可清历史残留任务） |
| 1.3 | ✅ 已落地 | `monitor/pl5_proc_utils.py`：`_matches_pipeline_module()`——精确相邻 token 对（`-m` + `src.app.auto_scheduler_v8`，禁子串）+ 排除 `--task/--manual-task/--wake-only/--status/--monitor/--setup-task`（`--run-once`/无参数=完整 pipeline 算命中）+ 工作区判定；`find_pipeline_pid()` 升级双签名。回归锁 `tests/unit/test_pipeline_second_signature.py` |
| 1.4 | ✅ 已落地 | `src/app/auto_scheduler_v8.py::_single_task_admission_gate()`——锁内判定：pipeline 在跑→`refuse_running`(exit 1)；同周期(23:01 锚窗)已完成→`skip_done`(exit 0，不写任何状态)；锁忙→`busy`(exit 1)。判定先于 `AutoSchedulerV8()` 构造；任务本体/SMTP 在锁外。状态真源 `LOGS_DIR/scheduler_v8_status.json`（与 guard.STATUS 同源）。回归锁 `tests/unit/test_b2_single_task_gate.py`（含 AST 断言「锁内只判定不执行」） |

**第 4 项核实（影子任务后置的消费方排查）**：报告构建器 `src/app/analyze_and_send.py` 对四个影子任务（lateral_supply / horizon_drift / oc_decision / direction_admission_shadow）的产物**零读取**；报告内唯一影子类字段 `correction_timing_shadow`（analyze_and_send.py:1273）来自主链 self_learning 载荷（self_learning.py:4164，报告前已生成，铁律 applied=False 仅供人工）。程序性读者（如 signal_gate 读 horizon_drift_state）均在下一周期链内、晚于影子任务完成时刻 ⇒ **影子任务后置（commit 9653670）对报告与下游零影响，无需回滚**。
