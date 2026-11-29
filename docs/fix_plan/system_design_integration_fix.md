# PL5 整合度审计修复 · 架构设计与分批任务分解

> 版本：v1（2026-10-25，架构师高见远）
> 口径声明：**以 team-lead 的 trust-but-verify 结论为准**。原审计报告 3 处被修正（P0-2 紧急度、system_health 字段、cycle_invariants 时序错位）、3 处新发现（外部进程写 state、弱判据、幽灵任务）已并入本设计，不重复原报告表述。
> 红线：只改 `.py`（`docs/` 文档除外）；改动下周期生效；避开 22:56–23:25；每批过 `pre_deploy_smoke` + 相关 pytest + `test_production_write_isolation.py`；不删生产主路径；不新增状态文件。

---

## 6.0 前提与提交纪律（开工前必读）

| 项 | 事实 | 对本次的含义 |
|---|---|---|
| 工作区脏 | `git status` 有 43+ 个 `models/*.json`、`config/*.json`、`main.py` 均为 `M` | **每批只 `git add` 本次改动的 `.py`**，禁止 `git add -A`，否则生产状态快照混入 commit |
| 触发真源 | 无 watchdog/SendReport 计划任务；`PL5_DailyCycle` 从未运行（267011） | 今晚的"能不能跑"取决于 guard 的 23:01 后自拉，不取决于计划任务 |
| 现场进程（17:05 实测） | `pl5_guard.py` PID **21988**（15:09 启动，非报告里的 9988）、`pl5_keepalive.py` PID 4848（10-08 启动）存活；**无 `pl5_daily.py` 主链进程** | 今夜 23:01 后 guard 必定自行首拉一个**新进程**→ 新进程会加载本次改动的字节码，**T01/T04 今夜即可生效**；不存在"老字节码占着主链"的情形 |
| 配额硬约束 | `monitor/pl5_proc_utils.py:563 MAX_PIPELINE_RESTARTS_PER_DAY=6`，`pl5_guard.py:421-427` 每 tick bump | **任何"快速退出"的闸门在 21:16–23:01 会烧光 6 次配额**（12 个 tick）→ 23:01 后 guard 拒绝拉起（`pl5_guard.py:383-391`）→ 整夜空转。这是本设计否决"exit 型闸门"的唯一理由 |
| 周期归属算法 | `orchestrator.py:236-245`：`≥23:01`→当天；`≤21:16`→前一天；`21:16–23:01`→**前一天** | 22:00 启动 → 算出 10-24 == 加载值 10-24 → 不重置 → 全链 SKIPPED。不是 bug，是"在周期之间的空档里启动了" |

---

## 6.1 修复架构总览

### 四层目标态

| 层 | 现状（实测） | 目标态 | 本次批次 |
|---|---|---|---|
| **状态层** | `cycle_date` 在 `_save_state()` 每次重算（`orchestrator.py:349`）→ 保存动作反过来定义了周期归属；周期唯一前移入口事实上变成"任意写者" | `cycle_date` 是**只读周期标签**，只在 `_init_state()`（`:172`）赋值、由 `_load_state()`（`:276-299`）比对后决定是否重置；`_save_state()` 永不重算，漂移仅告警 | B0（T01）|
| **触发层** | 人工首拉 + guard + sentinel；`PL5_DailyCycle` 休眠但 Enabled=True；watchdog.ps1 不在跑；`_PIPELINE_SCRIPTS` 只认 `pl5_daily.py` | 单入口 + 周期间隙拒绝空跑：`run_full_pipeline` 在 (21:16,23:01) 且当前周期已 completed 时 **原地 sleep 到 23:01**（不退出、不烧配额），醒来 `reload_cycle_state()` | B0（T02）+ B2 方案 |
| **检测器层** | 三套状态叙事并存；`workflow_terminal` 把"从未入链的补登记任务"计入 pending → 结构性假红；`system_health_not_critical` 判据为 `!= critical`（degraded 也过） | 终态判定按**链成员（active_tasks）**作用域；非链 pending 只作为 detail 可见、不判红；新增"入链成员未执行"仍红 | B1（T03）|
| **配置层** | 4 条访问路径；5+ 热模块绕过 effective | 单入口 `config_effective`，热模块白名单逐步收口 | B3 登记表 |

### 目标态数据流（唯一真源 / 派生快照 / 消费者）

```mermaid
graph TD
  subgraph SRC["唯一真源（cycle truth）"]
    WS["logs/workflow_state.json<br/>cycle_date · active_tasks · tasks{} · workflow_status"]
  end
  subgraph DER["派生快照（只读、必须带 derived_from + source_updated_at）"]
    SS["logs/scheduler_v8_status.json<br/>last_run_* · last_successful_run"]
    SH["models/system_health.json<br/>overall · slo"]
    CI["logs/cycle_invariants.json<br/>断言视图"]
  end
  subgraph CON["消费者"]
    G["pl5_guard.py<br/>today_cycle_done() 单一窗口判定"]
    SE["cycle_sentinel.py"]
    OC["observability_center_sweep"]
    HU["客户/值班人"]
  end
  O["orchestrator._save_state<br/>（不再重算 cycle_date）"] -->|唯一写入者| WS
  WS -->|派生| SS
  WS -->|派生| SH
  WS -->|断言| CI
  WS --> G
  WS --> SE
  SS --> G
  CI --> OC
  SH --> HU
  CI --> HU
  G -->|gap 期内不拉| RUN["run_full_pipeline<br/>[GAP-GATE] sleep→23:01→reload"]
  RUN -->|写回| WS
```

**三条不变量（本设计要锁住的）**
1. `cycle_date` 只由"周期判定"前移，永不因"保存"前移。
2. 任何进程在任何时刻保存 state，都不得改变本周期归属。
3. 空跑（全链 carryover SKIPPED）不得被后续消费者读成"本周期成功"。

---

## 6.2 批次任务分解

> 共 5 个任务。B0 = T01/T02（今晚 22:00 前可做）；B1 = T03/T04（今晚可做、低风险）；B2/B3 = T05（只出方案与登记表，不动生产）。

### T01｜B0-1 状态保存不再重算周期（P0-1 止血·根因）

| 字段 | 内容 |
|---|---|
| **改动文件 / 行号** | `src/core/workflow/orchestrator.py:346-349`（`_save_state` 函数体首两行）；新增 `reload_cycle_state()` 于 `:302`（`_load_state` 之后）；新测试 `tests/unit/test_orchestrator_cycle_save.py` |
| **改法** | `_save_state()` 只写 `updated_at`；`cycle_date` 改为"存在即保留、缺失才用 `_get_current_cycle_date()` 补齐"；当计算值 ≠ 保留值时打一条 `[CYCLE] 跨周期保存被拒绝: 保留=X, 当前=Y`（只进日志，不新增状态文件）。新增 `reload_cycle_state()`：直接调用 `_load_state()`，作为"进程内唯一合法的周期前移入口"。 |
| **依赖** | - |
| **验收口径（可命令化）** | ① `F:/PL5/venv/Scripts/python.exe -m pytest tests/unit/test_orchestrator_cycle_save.py tests/unit/test_workflow_orchestrator.py -q` 全绿 ② 反作弊：`F:/PL5/venv/Scripts/python.exe -c "import pathlib,sys;s=pathlib.Path('src/core/workflow/orchestrator.py').read_text(encoding='utf-8');b=s.split('def _save_state')[1].split('def get_workflow_status')[0];sys.exit(1 if '_get_current_cycle_date(' in b else 0)"` → 退出码 0 ③ 场景：state 预置 `cycle_date=2026-10-24` + 全 completed，冻结时钟 `2026-10-25T23:05`，调 `_save_state()`，读回磁盘 JSON → `cycle_date=="2026-10-24"` 且 `updated_at` 为新时钟 ④ 场景：冻结 `23:05` 后调 `reload_cycle_state()` → `state["tasks"]` 全为 `pending` |
| **回归锁** | `tests/unit/test_orchestrator_cycle_save.py` 四用例：保留（跨 23:01 保存不改 cycle_date）／补齐（缺失字段时用当前周期）／漂移日志（WARNING 出现且磁盘未变）／跨周期重载（`reload_cycle_state` 必重置） |
| **回滚方式** | `git revert <T01 sha>`；无状态迁移、无新文件，回滚即恢复旧语义，下周期生效 |
| **风险等级** | **中**。若 `cycle_date` 从此永不前移（某进程长期存活且从不走 `_load_state`），表现为"续跑永不复位"。缓解：`_load_state` 是 `__init__ :162` 必经路径，且 T01 用例③④把两侧都锁死。失败影响面：1 个周期（可 revert 后次夜恢复） |

### T02｜B0-2 周期间隙闸门（sleep-to-anchor，拒绝空跑）

| 字段 | 内容 |
|---|---|
| **改动文件 / 行号** | `src/app/auto_scheduler_v8.py:6594-6612`（在 `_acquire_run_lock()` 成功之后、`task_chain = self.custom_tasks` 之前插入闸门）+ 新增私有方法 `_inter_cycle_wait()`；`src/core/workflow/orchestrator.py:245` 之后新增只读方法 `current_cycle_finalized() -> bool`；新测试 `tests/unit/test_inter_cycle_gate.py` |
| **改法** | 仅当 `now.time() ∈ (21:16, 23:01)` **且** orchestrator 当前周期 `workflow_status == "completed"` 时：不退出、不写 `scheduler_v8_status`、每 60s 睡到 23:01（上限 105min），每 10min 打一条 `[GAP-GATE]`；唤醒后调 `reload_cycle_state()` 再继续主链。其余一切情况（failed / idle / 无 orchestrator / 异常）**直接放行**。急停开关 `PL5_SKIP_INTERCYCLE_GATE=1`（env，不是状态文件）。 |
| **依赖** | T01（`reload_cycle_state` 由 T01 提供） |
| **验收口径** | ① `pytest tests/unit/test_inter_cycle_gate.py -q` 三用例全绿：22:00+completed→返回"需等待"且**未调用** `save_current_status()`、**未写** `last_successful_run`；22:00+failed→立即放行；23:05→立即放行 ② `F:/PL5/venv/Scripts/python.exe -c "import pathlib;print('PL5_SKIP_INTERCYCLE_GATE' in pathlib.Path('src/app/auto_scheduler_v8.py').read_text(encoding='utf-8'))"` → `True` ③ `pytest tests/unit/test_scheduler_chain.py -q` 全绿（闸门不改 `custom_tasks`） ④ **不可今夜验证**：105min 真实睡眠行为，只能在 22:00 后的真实窗口观察一次 `[GAP-GATE]` 日志 |
| **回归锁** | `tests/unit/test_inter_cycle_gate.py`（三用例）+ `test_scheduler_chain.py` 增一条"闸门不修改 task_chain 内容" |
| **回滚方式** | `git revert <T02 sha>`；或零代码急停：启动前 `set PL5_SKIP_INTERCYCLE_GATE=1` |
| **风险等级** | **中高**（唯一能影响"今晚跑不跑得起来"的改动）。爆炸半径：判据写错（把 failed 当 completed）→ 22:00 启动被推迟到 23:01（最多晚 1h，非致命）；sleep 分支抛异常 → 必须 `try/except` 全包并"异常即放行"，否则=整夜不启动。**是否可当夜回滚：是（env 急停即时生效）** |

### T03｜B1-1 终态判定口径收口（幽灵任务结构性假红根治）

> **落地状态（2026-11-01 补记，勿再按"全未做"理解）**
> - ✅ **「自指假红」半边已由 O-125 以最小侵入方式落地**（commit `3fef439`）：
>   `check_cycle_invariants(self_task=...)` 在周期中只判「除自任务外无任务滞留非终态」，
>   非周期中沿用旧判据。生产连续 5 轮（10-27~10-31）的
>   `workflow_terminal` 假红由此消除。
> - ⛔ **`active_tasks` 链作用域半边仍未做**（本表描述的 orchestrator.py 三处改动、
>   `chain_member_unexecuted` 新检查、`out_of_chain_pending` detail 均未实施）。
> - ⛔ **本表原先引用的 `tests/unit/test_cycle_invariants_scope.py` 从未创建**；
>   O-125 实际回归锁为 `tests/unit/test_o125_cycle_invariants_self_exclusion.py`（5 项）。
>   引用旧名做验收会得到"文件不存在"，属本表的历史笔误。

| 字段 | 内容 |
|---|---|
| **改动文件 / 行号** | `src/core/workflow/orchestrator.py:164-175`（`_init_state` 增 `"active_tasks": []`）、`:301` 后 `setdefault("active_tasks", [])`、`:380-388`（`set_active_tasks` 持久化 + 与上一周期链不一致时 WARNING `[CHAIN] 主链成员变化`）；`src/core/monitoring/cycle_invariants.py:61-73`（`workflow_terminal` 口径）；`tests/conftest.py:322` 的 `ISOLATION_TARGET_MODULES` 增 `src.core.monitoring.cycle_invariants`；新测试 `tests/unit/test_cycle_invariants_scope.py` |
| **改法** | `active_tasks` 写入既有 state 文件（同文件同字段，**不新增文件**）。`workflow_terminal` 改为：存在 `active_tasks` 时只判链成员 pending；缺失时降级为"仅 `start_time` 非空的 pending 算失败"。`detail` 增 `out_of_chain_pending=[名字…]`（可见、不判红）。新增检查 `chain_member_unexecuted`（仅当 `active_tasks` 非空生效）保证"入链成员未执行"仍红。`system_health_not_critical` 判据**不动**，仅在 detail 追加 `degraded_reasons` 并标注 `weak=True`（新发现2，升级留 B3）。 |
| **依赖** | - （与 T01/T02 并行；三者都改 orchestrator.py，但行号区间不重叠） |
| **验收口径** | ① `pytest tests/unit/test_cycle_invariants_scope.py tests/unit/test_production_write_isolation.py -q` 全绿 ② fixture 用**当前生产快照**（24 completed + `learning_contract`/`observability_center_sweep` 从未启动 + 无 `active_tasks`）→ `passed is True` 且 `checks[0].detail` 含两个任务名 ③ 反向用例：`active_tasks` 含某任务而其 `start_time is None` + `workflow_status=="completed"` → `passed is False`、失败项含 `chain_member_unexecuted` ④ **禁止**手工执行 `python -m src.core.monitoring.cycle_invariants`（会覆写生产 `logs/cycle_invariants.json`），验收只在 pytest 沙箱内 |
| **回归锁** | `tests/unit/test_cycle_invariants_scope.py`（锁"从未入链的补登记任务不算终态失败"与"入链未执行仍算失败"两条相反行为）+ `conftest.py` 隔离登记（让总闸 L2 从今以后覆盖该模块） |
| **回滚方式** | `git revert <T03 sha>`；`active_tasks` 字段为附加字段，旧版 `_save_state` 会原样保留，无破坏 |
| **风险等级** | **低-中**。真实风险是"把真红刷成绿"：缓解=新增 `chain_member_unexecuted` 反向锁 + `out_of_chain_pending` 永久可见 + 生产快照 fixture 固化。爆炸半径：仅观测层断言，不影响主链执行 |

### T04｜B1-2 学习契约同周期幂等（P0-5）

| 字段 | 内容 |
|---|---|
| **改动文件 / 行号** | `src/core/adaptive/super_learning.py:274-276`（`evaluate()` 尾部 `_save_state(result)` + `history.append`）；新测试 `tests/unit/test_super_learning_idempotent.py` |
| **改法** | 落盘前判断 `history[-1]["cycle"] == cycle`：相同则**原地覆盖最后一条**并 log `[契约幂等] 同周期重复评估 → 覆盖不追加`；不同则 append。字段结构不变（`last` 仍指向最新）。 |
| **依赖** | - |
| **验收口径** | ① `pytest tests/unit/test_super_learning_idempotent.py -q` 两用例全绿：同 cycle 调 2 次 → `len(history)` 不变、`timestamp` 更新；不同 cycle → `len+1` ② 生产回放：以实测末两条（均 `2026283`）构造 fixture，修复后 `2026283` 只剩 1 条 ③ `pytest tests/unit/test_production_write_isolation.py -q` 全绿（该模块已在隔离清单） |
| **回归锁** | `tests/unit/test_super_learning_idempotent.py` |
| **回滚方式** | `git revert <T04 sha>` |
| **风险等级** | **低**。失败面：消费侧 `load_previous_decision`（`super_learning.py:293+`）按 `history` 结构读取，覆盖不改字段 → 无影响；误判周期会少 1 条历史，可 revert |

### T05｜B2 方案 + B3 登记表（只写文档，不动生产代码）

| 字段 | 内容 |
|---|---|
| **改动文件** | `docs/fix_plan/B2_trigger_status_prediction.md`、`docs/fix_plan/B3_registry.md`（两个文件，纯文档） |
| **B2 必含 3 份方案** | ① **触发收敛**：`PL5_DailyCycle` 置 `Disabled`（非 `.py`，需你手工执行 `Disable-ScheduledTask`，本身是运维动作不是代码改动）；watchdog.ps1 归档不启用；`pl5_proc_utils.py:84` 补签名（把 `-m src.app.auto_scheduler_v8` 纳入识别，token 精确匹配，禁子串）；`--task send_report` 包 `cycle_launch_lock()`（`pl5_proc_utils.py:103`）。② **StatusService 单一派生**：契约表（源=`workflow_state.json`；派生件必须带 `derived_from`+`source_updated_at`+`source_cycle_date`；派生件更新早于源 → 标 `stale=true`，用于消解"修正3"那类 86 秒时序错位）。③ **预测单路径**：`scripts/analyze_and_send.py:327/529/540-654` 的即时推理改为消费主链产出的预测快照，三处对齐点（特征列、策略查表键、模型版本）逐条给出替换位置与"期号校验→快照哈希校验"的判据 |
| **B3 必含 5 张登记表** | 死代码 48 模块（分"无调用者/仅测试引用/导入即失败"三档，先 `git mv _archive/`）；配置 4 路径（热模块白名单 5+，按改动成本排序）；状态治理 43/771（每周期一批 ≤30 条，登记字段：path/owner/producer/consumer/retention）；检测器三段契约（检测→结论文件→消费者，4 个零读者文件逐条判"补消费者 / 归档"）；三门口径仲裁（**列为产品决策项，本设计不裁决**） |
| **依赖** | T01–T04（需引用其最终行号与语义） |
| **验收口径** | `ls docs/fix_plan/` 两个文件存在；文件中每条建议必须带 `文件:行号`；`git diff --stat <BASE>..HEAD` 不含 `src/`、`scripts/`、`monitor/` 任何路径 |
| **回归锁** | 无（纯文档） |
| **回滚方式** | `git revert <T05 sha>` |
| **风险等级** | **低**（不可能引发运行事故） |

### 核实结论 → 任务映射

| 来源 | 结论 | 落到 |
|---|---|---|
| 修正1 P0-2 降级为"休眠缺陷" | 今晚无重复执行风险，但 `PL5_DailyCycle` Enabled=True 仍待处置 | B2 方案（T05）；今晚不动 |
| 修正2 `tasks_total/success` 在 `scheduler_v8_status.json` | 报告字段误指 | 已并入 T03 detail 说明 |
| 修正3 invariants 时序错位 86s | 观测层同步缺陷，非 P0 | B2 StatusService 的 `stale` 契约（T05） |
| 新发现1 非主链进程写 state | P0-1 污染窗口更宽 | T01（保存不再定义周期）+ T03（链变化告警）|
| 新发现2 弱判据 | 判据不动，只标注 | T03 detail `weak=True`；升级留 B3 |
| 新发现3 幽灵任务 | 结构性假红 | T03 |

---

## 6.3 依赖图

```mermaid
graph TD
  T01["T01 状态保存语义(B0)"] --> T02["T02 间隙闸门(B0)"]
  T01 -.->|行号不重叠, 可并行改| T03["T03 终态口径(B1)"]
  T04["T04 契约幂等(B1)"] -.->|独立文件, 完全并行| T03
  T01 --> T05["T05 B2方案+B3登记表"]
  T02 --> T05
  T03 --> T05
  T04 --> T05
  classDef b0 fill:#ffe6e6,stroke:#c00
  classDef b1 fill:#e6f0ff,stroke:#06c
  classDef doc fill:#eef7ee,stroke:#484
  class T01,T02 b0
  class T03,T04 b1
  class T05 doc
```

并行性：T04 与 T01/T02/T03 **完全独立**（不同文件）；T03 与 T01 改同一文件但行号区间不重叠（`:346-349` vs `:164-175/:301/:380-388`），可并行开发但**必须串行提交**以免冲突。**建议提交顺序：T01 → T04 → T03 → T02**（T02 最后，因为它依赖 T01 的入口且风险最高，出事只需 revert 一个 commit）。

---

## 6.4 风险矩阵

| 任务 | 失败模式 | 爆炸半径 | 缓解措施 | 可当夜回滚 |
|---|---|---|---|---|
| T01 | `cycle_date` 永不前移 → 续跑永不复位 | 1 个周期（~6h 空转或全 SKIPPED） | `_load_state` 为 `__init__` 必经路径；用例③④双向锁；漂移 WARNING 供 23:01 后 5 分钟内肉眼确认 | ✅ `git revert` |
| T01 | 旧 state 无 `cycle_date` 字段 → 走 `:288-299` 分支 | 无（该分支逻辑不动） | 保留原分支 | ✅ |
| T02 | 判据过宽 → 22:00 启动被推迟到 23:01 | 最多晚 1h 启动，周期仍完整 | 闸门只认 `completed`；failed/idle 放行 | ✅ `PL5_SKIP_INTERCYCLE_GATE=1` |
| T02 | sleep 分支抛异常 → 主链根本不启动 | **整夜**（最严重） | 全函数 `try/except`，异常即放行 + ERROR 留痕；单测覆盖异常分支 | ✅ env 急停 |
| T02 | **若误做成"快速退出"** → 12 tick 烧光 6 次配额 | **整夜**（guard 23:01 后拒拉，`pl5_guard.py:383`） | 设计上已否决 exit 型；review 时只认 "sleep 到 23:01" 这一种实现 | ✅ |
| T03 | 把真红刷成绿（判据放宽） | 观测层失真 1 周期 | 新增 `chain_member_unexecuted` 反向锁；`out_of_chain_pending` detail 永久可见 | ✅ |
| T03 | 隔离清单漏登记 → pytest 污染生产 `cycle_invariants.json` | 生产台账被测试覆盖 | `conftest.py` 同步登记；总闸 L2 会在下次红 | ✅（重置文件即恢复） |
| T04 | 误覆盖上一周期记录 | 少 1 条 learning history | `history[-1].cycle == cycle` 严格相等才覆盖 | ✅ |
| 全局 | 提交时 `git add -A` 把 43 个生产 json 带进 commit | 生产状态快照入库，污染 diff | 每批 `git add <具体 .py 路径>`，提交前 `git diff --cached --name-only` 自查 | ✅ `git reset` |

---

## 6.5 本轮明确「不做」清单及理由

| 不做的事 | 理由（可验收的边界） |
|---|---|
| 删任何死代码（48 模块 / 14,781 行） | 删代码需你拍板，且无法今夜用"生产零写入 + 主链绿"证明无害；B3 只出"三档分类 + 归档路径"登记表 |
| 改 Windows 计划任务（`PL5_DailyCycle` 禁用、删除 watchdog 任务） | 非 `.py`，超出本次红线；且 `Disable-ScheduledTask` 是一次性运维动作，我在 B2 只给命令与回滚命令，由你执行 |
| 改 `scripts/watchdog.ps1` | 非 `.py`；且它当前不在跑，改了也无法今夜验证 |
| P0-4 预测双路径改造（`analyze_and_send.py:327/529/540-654`） | 改的是"预测数值一致性"，只有真实一轮 5–6h 主链才能验证；今夜改=把不可验证的改动放到最贵的那条链上。B2 只出三处对齐点方案 |
| P0-3 根治 StatusService（统一三套叙事） | 需要新增模块 + 改 3 个消费方（guard/sentinel/OC），今夜做不完且与 T02 抢同一时段风险；本轮只用 T03 消解其中最硬的那个假红 |
| 三门口径仲裁（signal_gate / admission_gate / noninferiority_gate） | 属**产品决策**（谁压谁、是否需要并集），不是工程选择；我给出"以哪门为主判"的候选方案但不裁决 |
| 配置单入口收敛（4 路径 / 5+ 热模块） | 热模块任何一个读错键都会改变训练/预测行为，无法今夜验证；B3 只做登记表（含"改动成本 / 影响面"两列排序） |
| 状态治理 771 → 全量登记 | 单批 >30 条必然拖长今夜时间窗；B3 给分批节奏（每周期 ≤30 条） |
| 23:01/21:16 字面量统一（44+15 处）、116 处 `ROOT = Path(__file__)` | 纯整洁性改动，零功能收益、高冲突面（44 处分布在 13 个文件），任何一处手误都是"周期不启动"级别；登记进 B3 |
| 让 `learning_contract` / `observability_center_sweep` 今夜跑起来 | 它们是"从未进入执行"（新发现3），不是"跑失败"。真正需要的是口径修正（T03）＋下个周期自然执行。**今晚人工补跑这两个任务会污染本周期的 `super_learning` 台账**（P0-5 幂等修复在 T04，未修好前补跑=制造新的同周期重复记录） |

---

## 6.6 今晚 22:00 决策建议

**共同事实（三方都必须接受）**：现在起 `PL5_DailyCycle` 仍是 Enabled 但从未运行；23:01 之后 `today_cycle_done()` 会因 `last_successful_run=2026-10-25T06:53` 早于 `23:01` 而返回 False → guard 在 **23:01 后的第一个 tick（`HEARTBEAT=60s`，`pl5_guard.py:98`，即 23:01–23:03）** 自行拉起真周期。也就是说：**今晚不靠人工，系统自己也会在 23:01 后起跑**；人工在 22:00 拉起反而制造空跑风险。

### 选项 A（推荐）：先上 T01+T04，人工启动推迟到 23:01 之后
- 动作：22:00 前完成 T01、T04（两个中等风险以下、纯状态语义）→ 不手拉 → 23:03–23:10 观察 guard 是否自拉；拉了就用 `[CYCLE]`/`[续跑]` 日志确认 `cycle_date=2026-10-25`、`data_fetch` 重新执行。
- 收益：根因（P0-1）当夜消除；开启的是"最便宜的一段代码"（状态语义 + 契约幂等），不碰主链入口；T02/T03 放到明晚批次。
- 代价：今夜不修"空跑"，靠**人工纪律**（不提前拉）覆盖；若你 22:00 之前习惯性手拉，空跑风险仍在。
- 风险：低。若 T01 有误，最坏是"续跑不复位"，23:06 拉起的进程会全 SKIPPED → 日志立刻可见 → `git revert` 后 23:30 前重拉仍在开奖前（23:16 名义时刻之后，但 `data_fetch` 幂等且依赖链驱动）。

### 选项 B（最稳）：今晚只上 T04 + 把人工启动硬性推迟到 23:01 后，T01 明晚
- 动作：`git revert`-级最小面：只改 `super_learning.py` 三行；22:00–23:01 谁都不许拉。
- 收益：今夜零风险路径，P0-1 明晚再修（明晚有空窗验证）。
- 代价：P0-1 的"污染窗口"再多存一晚；若 23:01 后有人手拉得早（23:00:30），仍可能踩污染。
- 风险：极低；代价是技术债多一晚。

### 选项 C（不推荐）：今晚什么都不改，22:00 照常人工拉起
- 后果链（必须明说）：22:00 拉起 → 算出 10-24 == 加载值 → 不重置 → 全链 SKIPPED → `all_success=True` → 写 `last_successful_run=22:2x`；若该进程跨越 23:01 再 `_save_state()`（`orchestrator.py:349` 未修），`cycle_date` 被推到 10-25 + 任务全 completed → 23:02 左右 guard 拉起的新进程算出 10-25 == 10-25 → **同样不重置** → 再次写 `last_successful_run=23:0x` → `today_cycle_done=True` → **整夜不再拉起，10-25 期整期丢失**。
- 结论：若选 C，唯一安全前提是"22:00 到 23:01 之间绝不起任何 orchestrator 进程"——那就等于选 B。

### 我的推荐
**A**。理由一句话：今夜能消除的根因（`_save_state` 重算周期）改的是 3 行状态语义、有双向单测、revert 成本 3 秒；而"提前拉起"这个动作本身就是空跑的唯一触发条件，用启动纪律替代它，比今晚上 T02 那道闸门更省风险。T02（闸门）留到明晚，届时可用"明晚 22:00 真实启动一次"来验证闸门本身——今夜上它则没有任何验证窗口。

**给值班人的三条硬约束（今晚有效）**
1. 22:00–23:01 **不启动任何** `auto_scheduler_v8` / `pl5_daily.py` 进程；只读监控可以跑。
2. 23:01–23:06 只做一件事：`Get-Content logs\scheduler_v8_status.json` 看 `last_run_at` 是否刷新；不刷新则等 guard 1–2 个 tick（`HEARTBEAT=60s`，1–2 分钟）。
3. 23:10 后确认点：`logs\workflow_state.json` 的 `cycle_date == "2026-10-25"` 且 `data_fetch.start_time` 非空 → 视为本周期已正确起跑；否则立即 `git revert` 今晚 commit 并手工拉起。
