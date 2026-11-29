# PL5 提交 182a49e「六维监督 + 闭环动作子系统」代码结构梳理

| 项 | 值 |
|---|---|
| 提交 | `182a49ec4fa534bec1ce7b855ca43a275c690156`（`fix/dtz-stage1-nonhotpath`，2026-11-22 11:18 +0800） |
| 统计 | 20 文件，+3022 / -8 |
| 梳理性质 | **只读**结构梳理（未修改任何文件）；行号取自工作区源码（非 `git show`，避开 CRLF 污染） |
| 方法 | Read 逐文件通读 + Grep 交叉定位读写点/参数消费点；git numstat 核对文件清单 |
| 结论定位 | 只列"结构事实 + 疑点 + 证据"，**不下最终正确性结论**；供 QA 下发复检 |

---

## 0. 20 文件分层清单（速览）

| # | 文件（相对 F:/PL5） | 变更 | 职责层 | 关键入口/符号 |
|---|---|---|---|---|
| 1 | `scripts/supervisor/build_supervisor_report.py` | +625 | 采集层 | `build_snapshot()` L518、`main()` L594 |
| 2 | `src/core/supervisor/action_arbiter.py` | +143 | 决策层 | `arbitrate()` L41 |
| 3 | `src/core/supervisor/action_executor.py` | +149 | 执行层 | `execute_action()` L62、`last_exec_cycles_from_ledger()` L127 |
| 4 | `src/core/supervisor/action_verifier.py` | +379 | 验证层 | `verify_and_learn()` L255、`_apply_breaker()` L201 |
| 5 | `scripts/supervisor/run_auto_action.py` | +173 | 入口层 | `main()` L53 |
| 6 | `src/app/auto_scheduler_v8.py` | +246/-3 | 调度层 | `task_supervisor_sweep()` L4740、`task_auto_action_sweep()` L4822 |
| 7 | `config/scheduler_config_v8.json` | +31/-1 | 配置层 | `supervisory_subsystem` L303、`closed_loop_auto_action` L309 |
| 8 | `config/state_registry.yaml` | +61 | 状态层 | 6 条 observation L501-560（45→51 条） |
| 9 | `src/core/supervisor/__init__.py` | +1 | 核心包 | 仅 docstring |
| 10 | `src/core/models/model_probs_ledger.py` | +12/-3 | 锁箱层 | `ledger_dir()` L63（目录单一真源） |
| 11 | `scripts/experiments/run_model_probs_shadow.py` | +9/-1 | 锁箱层 | `DEFAULT_LEDGER_DIR = ledger_dir()` L52；NOT_READY 不落盘 L365-369 |
| 12 | `scripts/experiments/run_prospective_lockbox_eval.py` | +5 | 锁箱层 | NOT_READY 不落盘 L275-279 |
| 13 | `tests/unit/test_action_arbiter.py` | +131 | 测试层 | 仲裁矩阵 |
| 14 | `tests/unit/test_action_executor.py` | +140 | 测试层 | 白名单/cooldown/flag |
| 15 | `tests/unit/test_action_verifier.py` | +192 | 测试层 | 验证口径/熔断 |
| 16 | `tests/unit/test_auto_action_shadow.py` | +117 | 测试层 | 端到端影子流程 |
| 17 | `tests/unit/test_auto_action_sweep_wiring.py` | +113 | 测试层 | 调度锚位/非阻断 AST 锁 |
| 18 | `tests/unit/test_lockbox_sweep_correctness.py` | +104 | 测试层 | 三处共用 ledger_dir() |
| 19 | `tests/unit/test_supervisor_report.py` | +260 | 测试层 | 六维采集/verdict |
| 20 | `tests/unit/test_supervisor_sweep_wiring.py` | +131 | 测试层 | 调度锚位/非阻断 AST 锁 |

---

## 1. 模块拓扑图

### 1.1 依赖关系（Mermaid）

```mermaid
graph TD
    subgraph SCHED["调度层"]
        SCHEDV8["auto_scheduler_v8.py<br/>task_supervisor_sweep L4740<br/>task_auto_action_sweep L4822<br/>deps L941/L943/L948"]
    end

    subgraph CFG["配置 / 状态层"]
        CFGJSON["scheduler_config_v8.json<br/>supervisory_subsystem L303<br/>closed_loop_auto_action L309"]
        REG["state_registry.yaml<br/>6 obs L501-560"]
    end

    subgraph ENTRY["入口层"]
        REPORT["build_supervisor_report.py<br/>main L594"]
        AUTOACTION["run_auto_action.py<br/>main L53"]
    end

    subgraph CORE["核心逻辑层"]
        VERIFY["action_verifier.py<br/>verify_and_learn L255"]
        ARBITER["action_arbiter.py<br/>arbitrate L41"]
        EXECUTOR["action_executor.py<br/>execute_action L62"]
        INIT["supervisor/__init__.py"]
    end

    subgraph LB["锁箱层"]
        LEDGER["model_probs_ledger.py<br/>ledger_dir L63"]
        SHADOW["run_model_probs_shadow.py L52"]
        PROSP["run_prospective_lockbox_eval.py L275"]
    end

    subgraph DATA["外部状态文件（只读来源 / 落盘产物）"]
        SNAP["logs/supervisor_snapshot.json"]
        ASTATE["models/auto_action_state.json"]
        ALEDGER["logs/auto_action_ledger.jsonl"]
        ADIR["models/auto_action_directive.json"]
        VSTATE["models/auto_action_verify_state.json"]
        VLEDGER["logs/auto_action_verify_ledger.jsonl"]
    end

    SCHEDV8 -->|subprocess L4771| REPORT
    SCHEDV8 -->|subprocess L4865| AUTOACTION
    CFGJSON -->|enabled/mode/paths L4753,L4839| SCHEDV8

    REPORT -->|写入 L606| SNAP
    SNAP -->|回读 L4789 调度层| SCHEDV8
    SNAP -->|读取 L78 入口层| AUTOACTION

    AUTOACTION -->|verify L87| VERIFY
    VERIFY -->|写 L98/L102| VSTATE
    VERIFY -->|写 L102| VLEDGER
    AUTOACTION -->|arbitrate L105| ARBITER
    AUTOACTION -->|execute L112 apply only| EXECUTOR
    EXECUTOR -->|写 directive L119| ADIR
    EXECUTOR -->|signal_gate L36| ARBITER
    AUTOACTION -->|写 L143| ASTATE
    AUTOACTION -->|写 L146| ALEDGER
    ALEDGER -->|cooldown 回读 L111| EXECUTOR
    ASTATE -->|prev_state 回读 L85| AUTOACTION
    VSTATE -->|prev_verify 回读 L89| AUTOACTION

    SCHEDV8 -->|ledger_dir L4681| LEDGER
    LEDGER -->|DEFAULT_LEDGER_DIR L52| SHADOW
    LEDGER -->|目录真源 L74| LEDGER
    SCHEDV8 -->|门控 L4667/L4698| PROSP
    SCHEDV8 -->|门控 L4698| SHADOW

    REG -.登记 6 条 observation.-> SNAP
    REG -.-> ASTATE
    REG -.-> ALEDGER
    REG -.-> ADIR
    REG -.-> VSTATE
    REG -.-> VLEDGER
```

### 1.2 分层职责与调用边界

| 层 | 模块 | 输入 | 输出 | 边界纪律 |
|---|---|---|---|---|
| 采集层 | `build_supervisor_report.py` | `logs/`、`models/`、`experiments/lockbox/` 现有文件（只读） | md 报告 + json 快照 | 逐维 try 隔离（L521-525）；单维异常记 UNKNOWN |
| 决策层 | `action_arbiter.py` | 六维快照 + super_learning.last | 纯 dict 决策 | 纯函数、确定性、不读写文件（L5-7） |
| 执行层 | `action_executor.py` | 决策 dict + cfg + flags | execution dict / directive 文件 | 白名单 3 动作（L26）；非阻断 try（L113-123） |
| 验证层 | `action_verifier.py` | 上周期 execution + 现有状态文件 | state/guard/record | 纯读 + 返回纯数据（L17）；异常降级 pending（L176-177） |
| 入口层 | `run_auto_action.py` | 快照 + super_state + cfg | 4 个状态/台账文件 | verify→arbitrate→execute→落盘串联（L84-147） |
| 调度层 | `auto_scheduler_v8.py` | cfg 开关 | subprocess 调用两脚本 | config-gated + 非阻断 try/except return True |
| 锁箱层 | `model_probs_ledger.py` + 2 eval 脚本 | env 重定向 + 台账 | 目录真源 + READY 才落盘 | 三处共用 `ledger_dir()` |

---

## 2. 核心调用链时序图（一个周期：verify → arbitrate → execute → 台账）

```mermaid
sequenceDiagram
    participant Sched as task_auto_action_sweep<br/>(auto_scheduler_v8.py L4822)
    participant Main as run_auto_action.main<br/>(run_auto_action.py L53)
    participant Ver as action_verifier<br/>(L255/L201/L169)
    participant Arb as action_arbiter.arbitrate<br/>(L41)
    participant Exe as action_executor<br/>(L127/L62)
    participant FS as 状态/台账文件

    Sched->>Main: subprocess.run L4865-4876<br/>(--mode/--state/--ledger/--verify-state/--verify-ledger)
    Main->>Main: 读 cfg L67-76；读 snapshot L78；读 super_state L79-81<br/>current_cycle = last.cycle L81
    Main->>FS: 读 auto_action_state.json (prev_state) L85
    FS-->>Main: last_execution L86
    Main->>FS: 读 auto_action_verify_state.json L89
    FS-->>Main: prev_verify_state

    Note over Main,Ver: 阶段3 验证回灌（先于仲裁）
    Main->>Ver: verify_and_learn L87-95<br/>(verify_cfg L92, breaker_cfg L93, reset L94)
    Ver->>Ver: tracking/breaker 复原 L271-280
    Ver->>Ver: 新执行入账 L284-308
    Ver->>Ver: verify_action L317 → _VERIFIERS L162<br/>validate_signal L107 / collect L125 / retrain L145
    Ver->>Ver: no_edge/pending→ineffective L320-332；计数 L338-346
    Ver->>Ver: _apply_breaker L356 → L201<br/>(阈值 L208, 打开 L225, 复位 L233, 手动 L220)
    Ver-->>Main: {state, guard, last_verify, record} L374-379
    Main->>FS: 写 verify_state L98-100；追加 verify_ledger L101-103

    Note over Main,Arb: 阶段1/2 仲裁（guard 参与）
    Main->>Arb: arbitrate(snapshot, super_state, mode, guard) L105
    Arb->>Arb: 白名单 L76 / 健康阻断 L80 / 重训闸门 L84 / 非重训 L103<br/>/ observe L108 / 熔断降级 L114 / will_execute L120
    Arb-->>Main: decision dict L124-143

    opt mode == "apply"（config L311 = apply）
        Main->>FS: 读 auto_action_ledger.jsonl L111
        FS-->>Main: last_exec cycles
        Main->>Exe: last_exec_cycles_from_ledger L111 → executor L127
        Main->>Exe: execute_action L112-122<br/>(flags L70, cooldown L71, guard L121, directive L120)
        Exe->>Exe: 熔断 L93 / will_execute L96 / 白名单 L98 / flag L100 / cooldown L103-111
        alt validate_signal
            Exe->>Exe: _default_signal_runner L34 → gate_api L36 → run_signal_gate_sweep L39
        else collect_more_data / incremental_retrain
            Exe->>FS: _write_directive L43-59（写 L58）
        end
        Exe-->>Main: execution dict
    end

    Note over Main,FS: 台账落盘
    Main->>FS: 写 auto_action_state.json L131-143（schema pl5.auto_action/1.2 L132）
    Main->>FS: 追加 auto_action_ledger.jsonl L124-147
    Main-->>Sched: stdout L150-168
    Sched->>FS: 回读 state L4885-4894 → 写 complete_task payload L4907-4922
```

**关键顺序事实**：实际执行顺序为 `verify → 写 verify 两文件 → arbitrate → (apply) execute → 写 state → 写 ledger`。verify 产生的 `guard` 同时喂给仲裁器（L105）和执行器（L121）。`execution` 落进 `state.last_execution`（L138），成为**下一周期** verify 的输入（L86）——这是闭环回灌的衔接点。

---

## 3. 熔断状态机图

```mermaid
stateDiagram-v2
    [*] --> CLOSED: 初始 / breaker 为空（verify_and_learn L276-280）
    CLOSED --> CLOSED: 验证成功 L338-340<br/>consecutive_bad = 0
    CLOSED --> CLOSED: failed/ineffective L341-346<br/>consecutive_bad += 1
    CLOSED --> OPEN: bad >= failure_threshold<br/>_apply_breaker L225-231<br/>threshold = cfg.breaker.failure_threshold L208<br/>(默认 DEFAULT_FAILURE_THRESHOLD=3 L33)
    OPEN --> CLOSED: cycle_gap >= reset_after_cycles<br/>_apply_breaker L233-241<br/>reset = cfg.breaker.reset_after L209<br/>(默认 3 L34)，cycle_gap L80
    OPEN --> CLOSED: 手动复位 reset=True<br/>_apply_breaker L220-222<br/>来源 --reset-breaker (run_auto_action L63/L94)
    OPEN --> OPEN: 打开期间 guard.open_actions 含该动作<br/>仲裁降级 blocked (arbiter L114-117)<br/>执行跳过 skipped=circuit_open (executor L93-95)
    note right of OPEN
      trip_count++ L229
      reason = "连续 N 次验证未通过" L230
      guard.all_closed = False L250
    end note
```

| 要素 | 代码位置 | 值/来源 |
|---|---|---|
| 状态载体 | `action_verifier.py` L213-218 | `b = {open, tripped_at_cycle, trip_count, reason}` |
| 打开触发 | L225-231 | `bad >= threshold` |
| 阈值 | L208 | `cfg.breaker.failure_threshold`，默认 `DEFAULT_FAILURE_THRESHOLD=3`（L33） |
| 自动复位 | L233-241 | `cycle_gap(current_cycle, tripped_at_cycle) >= reset_after` |
| 复位周期数 | L209 / L80 | `cfg.breaker.reset_after_cycles` 默认 3（L34）；`cycle_gap` 支持 7 位期号跨年（L93-100） |
| 手动复位 | L220-222 + `run_auto_action.py` L63/L94 | `--reset-breaker` 一次性 |
| 下游消费① | `action_arbiter.py` L114-117 | `final in open_actions` → `decision=blocked` |
| 下游消费② | `action_executor.py` L93-95 | `action in open_actions` → `_ret(skipped="circuit_open")` |

---

## 4. 状态文件流向表（6 条 observation）

> 6 条均在 `config/state_registry.yaml` L501-560 登记，`mode: observation`、`atomic: false`。计数核对：提交前 45 条 → 现 51 条（+6），与"新增 6 条"一致。

| 状态/台账 | 注册行 | 谁写（file:line） | 写入时机 | 谁读（file:line） | 读取时机 |
|---|---|---|---|---|---|
| `logs/supervisor_snapshot.json` | L501-510 | `build_supervisor_report.py:606`（`main`，快照）；schema `pl5.supervisor/1.1` L528 | task28 subprocess 每周期（调度 L4771-4779） | ① `auto_scheduler_v8.py:4789-4797`（task28 回读 verdict 入 payload）；② `run_auto_action.py:78`（仲裁输入） | ① 采集脚本返回后立即回读；② task29 启动时 |
| `models/auto_action_state.json` | L511-520 | `run_auto_action.py:143`（schema `pl5.auto_action/1.2` L132） | task29 每周期末尾 | ① `run_auto_action.py:85-86`（下一周期取 `last_execution`）；② `auto_scheduler_v8.py:4885-4894`（回读 decision/execution/verify/guard 入 payload） | ① 下周期 verify 前；② task29 subprocess 返回后 |
| `logs/auto_action_ledger.jsonl` | L521-530 | `run_auto_action.py:145-147`（append，每周期一条 `record`） | 每周期末尾 | `action_executor.py:127-149`（`last_exec_cycles_from_ledger`，由 `run_auto_action.py:111` 调用）；过滤 `executed && result in (ok,directive)` L142 | 仅 `mode=apply` 时，execute 前取 cooldown 基准 |
| `models/auto_action_directive.json` | L531-540 | `action_executor.py:43-59`（`_write_directive`，由 L119 调用） | `mode=apply` 且动作为 `collect_more_data`/`incremental_retrain` 时 | **registry 明确 `readers: []`（L535）** —— 当前无自动消费者 | 无（仅留痕；主链 data_fetch / auto_apply 为名义消费方，默认未开） |
| `models/auto_action_verify_state.json` | L541-550 | `run_auto_action.py:98-100`（`learn["state"]`，schema `pl5.auto_action_verify/1.0` L359） | 每周期 verify 后、arbitrate 前 | `run_auto_action.py:89`（下一周期 `prev_verify_state`） | 下周期 verify_and_learn 复原 tracking/breaker（L276-280） |
| `logs/auto_action_verify_ledger.jsonl` | L551-560 | `run_auto_action.py:101-103`（append `learn["record"]`） | 每周期 verify 后 | **无生产读点**（registry 声明 readers = `scripts.supervisor.run_auto_action` L554，但代码中该文件仅写不读） | 无（供审计追溯） |

---

## 5. 调度锚位表

### 5.1 实际注册位置（`src/app/auto_scheduler_v8.py`）

| 任务 | 注册（append 到 custom_tasks） | 任务体 | 依赖声明（`_build_task_dependencies` L910-953） | 开关来源 |
|---|---|---|---|---|
| 28 `supervisor_sweep` | L781-790（`@L783` append；`enabled` 缺省默认 True L781） | `task_supervisor_sweep` L4740 | `"supervisor_sweep": ["send_report"]` **L941** | `config.supervisory_subsystem.enabled` L304 |
| 29 `auto_action_sweep` | L795-804（`@L797` append；`enabled` 缺省默认 True L795） | `task_auto_action_sweep` L4822 | `"auto_action_sweep": ["supervisor_sweep"]` **L943** | `config.closed_loop_auto_action.enabled` L310 |
| 24 `observability_center_sweep` | L807-816（`@L809` append） | L4454 | `"observability_center_sweep": ["send_report"]` **L948** | `config.observability_center.enabled` L294 |

### 5.2 声称锚位 vs 代码可定位性

| 声称 | 代码定位结果 | 判定 |
|---|---|---|
| 任务28 锚 `send_report` 之后 | ✅ `custom_tasks` 顺序：初始表 L541 `send_report`，`supervisor_sweep` L783 追加在其后；依赖 L941 声明 `send_report` 为前置 | 可定位 |
| 任务28 锚 OC 之前 | ✅ L783 追加早于 OC 的 L809；单测 `test_supervisor_sweep_wiring.py:48-49` 锁定 `send_report < supervisor < OC` | 可定位（custom_tasks 层面） |
| 任务29 锚 supervisor 之后、OC 之前 | ✅ L797 位于 L783 与 L809 之间；依赖 L943 `auto_action: [supervisor]`；单测 `test_auto_action_sweep_wiring.py:48-49` 锁定 | 可定位 |
| 避免 O-111② 结构性恒 False | ⚠️ 代码注释声称（L779-780、L793-794、L4745-4746、L4831-4832），但**依赖图 L948 中 OC 仅依赖 send_report，不依赖 supervisor/auto_action**；若走智能依赖编排（`get_next_pending_task` L8490），OC 与两任务间无依赖边。见疑点 A | 注释可定位，机制待 QA 验证 |

### 5.3 非阻断机制（try/except 位置）

| 任务 | 外层 try/except | 内层防护 | 子进程 | 完成回执 |
|---|---|---|---|---|
| task28 | `try` L4760 / `except` L4812 → `return True` L4820 | 快照回读 try L4790-4799；`complete_task` try L4803-4809 | `subprocess.run(... check=False, timeout=180)` L4771-4779，非 0 记 warning L4783-4786 | `complete_task` L4805 带 overall/verdicts/next_action |
| task29 | `try` L4854 / `except` L4927 → `return True` L4935 | state 回读 try L4886-4894；`complete_task` try L4907-4924 | `subprocess.run(... check=False, timeout=120)` L4865-4876，非 0 记 warning L4880-4883 | `complete_task` L4909 带 mode/final_action/executed/verify_status/breaker_open |
| OC（对照） | `try` L4468 / `except` L4576 | 自报身份 `self_task` L4528-4531；health try L4519-4539；invariants try L4543-4560 | `check=False` L4488 | `complete_task` L4562-4573 |

---

## 6. 六维采集器清单（`scripts/supervisor/build_supervisor_report.py`）

| 维度 key | 采集函数（行号） | 证据来源文件 | verdict 判定逻辑位置 | 可产生的判定 |
|---|---|---|---|---|
| ① `training_runtime` | `_collect_training_runtime` **L85-130** | `logs/workflow_state.json`、`models/learning_history.json`、`models/system_health.json` | **L114-128**：workflow_status≠completed→FAIL；train 子任务异常→WARN；陈旧/退化→WARN | PASS/UNKNOWN/WARN/FAIL |
| ② `logic_strategy` | `_collect_logic_strategy` **L133-164** | `logs/information_sentinel.json`、`models/signal_gate_state.json` | **L152-162**：alert=True→WARN；陈旧→WARN | PASS/UNKNOWN/WARN（无 FAIL） |
| ③ `learning_feedback` | `_collect_learning_feedback` **L167-216** | `models/learning_decision_history.json`、`models/feedback_learning_history.json`、`experiments/lockbox/prospective_*.json`、`models/super_learning_state.json` | **L202-213**：锁箱期号 gaps>0→WARN；陈旧→WARN | PASS/UNKNOWN/WARN（无 FAIL） |
| ④ `function_application` | `_collect_function_application` **L219-273** | `models/feature_gate_state.json`、`models/best_feature_config.json` | **L260-271**：n_tests=0 或 n_passed=0→WARN；陈旧→WARN | PASS/UNKNOWN/WARN（无 FAIL） |
| ⑤ `hyperparameter_activation` | `_collect_hyperparameter_activation` **L276-313** | `models/best_hyperparams.json`、`models/strategy_combo_weights.json`、`models/adaptive_lr_state.json` | **L300-310**：applied=False→WARN；陈旧→WARN | PASS/UNKNOWN/WARN（无 FAIL） |
| ⑥ `closed_loop` | `_collect_closed_loop` **L316-372** | `logs/cycle_invariants.json`、`models/system_health.json`、`logs/scheduler_v8_status.json` | **L350-369**：ci_passed=False / last_success=False / failed\|blocked / n_critical>0 / overall∈{critical,down,unhealthy}→FAIL；degraded/陈旧→WARN | PASS/UNKNOWN/WARN/FAIL |

**聚合与派生**：`DIMENSIONS` 表 L377-384；`build_snapshot` L518-536 逐维 try（L521-525）→ `overall = _worst(...)` L526（`_V_RANK` L29，取最差）→ `recommendations = _build_recommendations(snapshot)` L533/L408-515（FAIL→P0、WARN→P1、UNKNOWN→P2，L421）→ `next_action = recs[0]` L535；md 渲染 `_render_markdown` L539-589。

**结构事实**：六维中**只有 ⑥ closed_loop 能产生 FAIL**（见上表）。由于 `overall = 最差`（L526）且 arbiter 只看 `overall`/`closed_loop`（L80），所以 `overall=FAIL` 的唯一来源是第⑥维——前五维对动作仲裁不具备阻断能力，仅提供态势与建议。见疑点 J。

---

## 7. 配置参数映射表（`closed_loop_auto_action`，config L309-332）

| 参数 | 配置行 | 生产消费点（file:line） | 消费链 | 备注 |
|---|---|---|---|---|
| `enabled` | L310 | `auto_scheduler_v8.py:795` | 决定是否 append task29 | 缺省默认 True |
| `mode` | L311 | `auto_scheduler_v8.py:4840` → 传 `--mode` L4868；`run_auto_action.py:69`（CLI 优先） | 决定 shadow/apply | **生产值 `"apply"`**，非 shadow（见疑点 G） |
| `state_path` | L312 | `auto_scheduler_v8.py:4841` → `--state-path` L4869；`run_auto_action.py:59` 默认同值 | state 读写 | — |
| `ledger_path` | L313 | `auto_scheduler_v8.py:4842` → `--ledger-path` L4870；`run_auto_action.py:60` 默认同值 | ledger 读写 + cooldown | — |
| `directive_path` | L314 | `run_auto_action.py:72` → `execute_action(directive_rel)` L120 → `_write_directive` L43 | 指令落盘 | 调度层未传 `--directive-path`，脚本直接读 cfg |
| `verify_state_path` | L315 | `auto_scheduler_v8.py:4843-4845` → `--verify-state-path` L4871；`run_auto_action.py:73` | verify state | — |
| `verify_ledger_path` | L316 | `auto_scheduler_v8.py:4846-4848` → `--verify-ledger-path` L4872；`run_auto_action.py:74` | verify ledger | — |
| `cooldown_cycles` | L317 | `run_auto_action.py:71` → `execute_action(cooldown_cycles)` L117 → `action_executor.py:106` | cooldown 判定 | **shadow 模式下不消费**（execute 不调用） |
| `execute_actions`（3 flag） | L318-322 | `run_auto_action.py:70` → `execute_action(execute_flags)` L116 → `action_executor.py:100` | 逐动作开关 | **shadow 模式下不消费** |
| `verify.pending_max_cycles` | L324 | `run_auto_action.py:92`（`section.get("verify")`）→ `action_verifier.py:267`（L330 使用） | pending→ineffective | — |
| `verify.no_edge_threshold` | L325 | `run_auto_action.py:92` → `action_verifier.py:268`（L322 使用） | no_edge→ineffective | — |
| `breaker.failure_threshold` | L328 | `run_auto_action.py:93`（`section.get("breaker")`）→ `action_verifier.py:208`（L225 使用） | 熔断打开 | — |
| `breaker.reset_after_cycles` | L329 | `run_auto_action.py:93` → `action_verifier.py:209`（L235 使用） | 熔断自动复位 | — |
| `note` | L331 | 无（文档字符串，非参数） | — | — |

### 7.1 无消费点 / 名义消费重点线索（供 QA）

| 线索 | 证据 | 说明 |
|---|---|---|
| `--reset-breaker` 手动复位在生产调度链路**无触发点** | `run_auto_action.py:63` 定义；`auto_scheduler_v8.py:4866-4873` 的 subprocess 参数列表**不含** `--reset-breaker` | 手动复位只能人工 CLI 执行；自动链路仅靠 L233-241 周期差复位 |
| `cooldown_cycles` / `execute_actions` 在 shadow 模式不消费 | `run_auto_action.py:110`（`if mode == "apply"`）包裹 L111-122；config 实际 mode=apply L311 | 参数有消费点，但受 mode 门控；若 QA 以 shadow 模式验证，这两组参数将"看起来无效果" |
| `mode` 生产值与文档口径矛盾 | config L311 `"apply"`；单测 `test_auto_action_sweep_wiring.py:81` 断言 `mode=="apply"`；但脚本 docstring L1-18、arbiter L1/L10-11、task docstring L4827 多处写"阶段1影子/shadow 仅记录" | 名义"影子模式"默认未启用（疑点 G） |
| `directive` 无下游消费者 | `state_registry.yaml:535` `readers: []`；`action_executor.py:53-56` note 称消费方为 data_fetch / auto_apply（默认不开） | 3 个白名单动作中 2 个（collect/retrain）的"执行"实为写文件 |
| `closed_loop_auto_action` 下所有**功能参数均有消费点** | 上表逐行核对 | 未发现完全未读取的参数；QA 重心应放在"名义消费但语义无效"（见 §8）而非"未读取" |

---

## 8. 结构层面的疑点清单（只列疑点与证据，不下结论）

| ID | 疑点 | 证据（file:line） | QA 建议验证方向 |
|---|---|---|---|
| **A** | **OC 与 supervisor/auto_action 之间缺依赖边**：注释反复声称两任务必须早于 OC（否则 O-111② 恒 False），但依赖图 L948 中 `observability_center_sweep` 仅依赖 `send_report`，未依赖 supervisor/auto_action；runtime 执行顺序实际由 `task_chain = custom_tasks`（L6256）的 append 顺序保证，而 `get_next_pending_task`（L8490）依赖编排若介入，OC 可能抢跑 | L779-780、L793-794、L4745-4746、L4831-4832 vs L941/L943/**L948** vs L6256、L8490 | 触发智能依赖编排路径，观察 OC 与 task28/29 的实际先后；核对 `pipeline.healthy` 是否受 pending 影响 |
| **B** | **`expected_order` 未覆盖新任务**：L453-470 的 `expected_order` 止于 `send_report`，不含 learning_contract/supervisor/auto_action/OC/lockbox；L497 `task_order.sort(key=sort_key)` 对这些任务返回 `len(expected_order)`（L495），注释 L471-473 却声称该表"必须与 custom_tasks 插入位置一致"——两处排序机制实际分离 | L453-470、L486-497、L471-473 | 核对 `orchestrator.task_order` 排序结果是否影响执行；若不影响，注释是否误导 |
| **C** | **`current_cycle` 来源非调度周期**：来自 `super_learning_state.json.last.cycle`（L81），非调度器当前期号。`cycle_gap`（verifier L80）对不可解析/非 7 位值返回 None → 熔断自动复位（L234-235）与 pending→ineffective（L329-330）判断被跳过 | `run_auto_action.py:80-81`；`action_verifier.py:80-101,234-235,329-330` | 检查生产 `super_learning_state.last.cycle` 的实际格式/是否缺失；构造缺失场景观察 guard 是否永不复位 |
| **D** | **`incremental_retrain` 结构性必然失败**：该动作 apply 模式下 flag=true（config L321），执行写 directive（executor L118-121），但 registry 明确 directive `readers: []`（L535）、note 称 auto_apply 默认不开；而验证口径要求 `model_version_log.json` 在 exec_ts 后出现 save（verifier L145-159）。无消费者 → 永 pending → 达 `pending_max_cycles`→ineffective（L328-332）→ consecutive_bad 累积 → 3 次后熔断 | config L321；`state_registry.yaml:531-540`（L535）；`action_executor.py:118-121`；`action_verifier.py:145-159,328-332` | 连跑多周期，观察 incremental_retrain 是否必然 ineffective→熔断；确认这是否为预期"空转护栏" |
| **E** | **`collect_more_data` 验证口径依赖主链 data_fetch 期号推进**：验证要求 `data_version.json.latest_period > exec_cycle`（verifier L129-142），而 exec_cycle 来自 super_learning.cycle（L81）；directive note（executor L55）称由 data_fetch 回补。两处期号语义是否一致未证 | `action_verifier.py:125-142`；`action_executor.py:53-56`；`run_auto_action.py:81` | 核对 `data_version.latest_period` 与 `super_learning.cycle` 是否同为 7 位期号及推进节奏 |
| **F** | **mode 口径矛盾**：生产 `mode="apply"`（config L311，单测 L81 锁定），但入口/仲裁/task docstring 多处声称"阶段1影子模式""shadow 恒不执行" | config L311；`test_auto_action_sweep_wiring.py:81`；`run_auto_action.py:1-18`；`action_arbiter.py:1,10-11`；`auto_scheduler_v8.py:4827` | 向需求方确认阶段定位；若确为 apply，评估文档/注释同步 |
| **G** | **手动复位在生产链路不可达**：`--reset-breaker`（L63）未被 task29 subprocess 传参（L4866-4873） | `run_auto_action.py:63,94`；`auto_scheduler_v8.py:4866-4873` | 验证是否存在其他复位途径；确认运维是否需手动介入 |
| **H** | **六维 verdict 中仅 closed_loop 可 FAIL**：前五维判定逻辑（§6）只产生 PASS/UNKNOWN/WARN；arbiter 健康阻断只看 `overall`/`closed_loop`（L80）→ 前五维对动作仲裁无阻断贡献 | `build_supervisor_report.py:114-128,152-162,202-213,260-271,300-310,350-369`；`action_arbiter.py:65-67,80` | 确认"六维监督"是否预期仅第⑥维参与闭环阻断 |
| **I** | **状态文件读写目录一致性（锁箱修复面）**：`ledger_dir()` 单一真源（L63-71）已被写入端（L74-76）、shadow 脚本（L52）、调度门控（L4681）共用，表面自洽；但 `_ledger_path` 用 `datetime.now()` 无时区（L75），与 verify 侧带 +08:00 时间戳混用 | `model_probs_ledger.py:63-76`；`run_model_probs_shadow.py:46,52`；`auto_scheduler_v8.py:4681`；对照 `action_verifier.py:67-77` | 用 env 重定向 `PL5_MODEL_PROBS_LEDGER_DIR` 验证三处同目录；核对跨时区比较影响 |
| **J** | **verify 口径字段命名不一致**：executor `_default_signal_runner` 返回/写入 `fdr_edge`（executor L40；signal_gate.py L1013）与 `edge_detected`（L1014）两个字段，而 logic_strategy 采集器读 `edge_detected`（build_supervisor_report.py L141），verify 读 `fdr_edge`（action_verifier.py L113）——两者语义不同（诊断量 vs 判定量，signal_gate.py L697-700 注释），取用需谨慎 | `action_executor.py:34-40`；`action_verifier.py:111-122`；`build_supervisor_report.py:139-142`；`signal_gate.py:697-700,1013-1014` | 核对 no_edge_streak 用 `fdr_edge` 是否与实际"边沿"判定对齐 |
| **K** | **json 状态非原子写**：6 条 observation 均 `atomic: false`（state_registry L508/518/528/538/548/558）；`auto_action_state.json`（L143）、verify state（L98）、snapshot（L606）用 `write_text` 直接覆盖，中断可能撕裂。对照 signal_gate.py L1029-1033 走 `atomic_io` | `state_registry.yaml` 各 atomic 字段；`run_auto_action.py:98,143`；`build_supervisor_report.py:606`；对照 `signal_gate.py:1029-1033` | 评估是否需要 atomic_write_json；观察是否存在半截状态 |
| **L** | **registry readers 声明不完整**：`supervisor_snapshot` 登记 readers 仅 `[src.app.auto_scheduler_v8]`（L505），但实际读者还有 `run_auto_action.py:78` 及 task28 自身回读（L4789）；`auto_action_verify_ledger` 登记 readers 含 run_auto_action（L554），但代码只写不读 | `state_registry.yaml:501-510,551-560`；`run_auto_action.py:78`；`auto_scheduler_v8.py:4789` | 核对 `state_registry --check` 是否校验 readers 真实性；更新声明 |

---

## 附：核心符号行号索引

| 符号 | 位置 |
|---|---|
| `build_snapshot` / `main`（采集） | `build_supervisor_report.py:518` / `:594` |
| `_build_recommendations` | `build_supervisor_report.py:408` |
| `arbitrate` | `action_arbiter.py:41` |
| `execute_action` / `last_exec_cycles_from_ledger` | `action_executor.py:62` / `:127` |
| `_write_directive` | `action_executor.py:43` |
| `verify_and_learn` / `_apply_breaker` / `verify_action` | `action_verifier.py:255` / `:201` / `:169` |
| `cycle_gap` | `action_verifier.py:80` |
| `main`（统一入口） | `run_auto_action.py:53` |
| `task_supervisor_sweep` / `task_auto_action_sweep` | `auto_scheduler_v8.py:4740` / `:4822` |
| 依赖图 | `auto_scheduler_v8.py:910-953` |
| `ledger_dir` | `model_probs_ledger.py:63` |

> 文档结束。所有疑点均为结构层观察，正确性判定交由 QA 复检阶段（任务 #2/#3）。
