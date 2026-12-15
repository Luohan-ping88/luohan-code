# 数学理论阶段接入日循环 执行报告（2026-12-15）

> 工作副本：`/workspace/luohan-code-39he794c`（GitHub `Luohan-ping88/luohan-code`，分支 `trae/agent-4a823b9ceb0ba1c8`）。
> 本地 `F:\PL5` 本轮未读取、未修改、未执行任何命令。
> 数值来源：真实历史数据 `data/raw/pl5_history.txt`（7794 期，2004001–2026319）、`models/prediction_history.json`（100 条归档预测）、pytest/ruff/门禁输出、`git diff`。缺失项如实标注。

## 一、需求与现状核对（先核对再落地）

| 项 | 现状（改造前实测） | 本轮处置 |
|---|---|---|
| 日循环锚点 | `23:01`（`monitor/pl5_proc_utils.CYCLE_BOUNDARY_*` + `orchestrator.DATA_FETCH_TIME`） | **未改**。它同时是 `today_cycle_done` 宽限期、重启配额归属边界，`test_restart_cap_cycle_window.py` 有「谁改 23:01 谁炸」的防回归钉子 |
| 审计门 | `PL5_PreCycleAuditGate` 22:45，持锁期间 guard 推迟拉起 | **未改**，新阶段在审计门放行之后才执行 |
| 唯一执行器 | `AutoSchedulerV8.run_full_pipeline()`，严格按 `custom_tasks` 顺序执行；DEP-GATE 只按「上游失败」阻断 | 沿用；新增任务作为**第 0 步**插入，恒返回 True 且**不进入任何下游依赖** |
| 生产主链 | 实测 **29 步**（`tests/unit/test_task_graph_contract.py::PROD_CHAIN` 与 `logs` 逐项一致） | 现为 **30 步**（新增 `math_theory`） |
| 任务映射 | `_registry` 33 项（4 项不挂链） | 34 项（新增 `math_theory`） |
| 启动链路 | 22:45 审计门 → guard/sentinel 幂等拉起 `pl5_daily.py schedule --once`；23:20 `PL5_DailyCycle` 兜底 | 计划任务唤醒提前到 **23:00**（`--wake-only`），拉起路径/六道护栏一行未动 |
| 主链实测耗时 | 12-15 日循环 01:00:07 → 04:58:48，`total_sec=14324.2` | 新阶段排在链首，1–2h 上限内收口，训练/预测仍在同一周期窗口内 |

**结论**：`23:00 启动`用「计划任务 23:00 唤醒 + 既有 23:01 周期锚点拉起」实现，**不触碰**锚点/审计门/guard/配额/单实例语义。这是刻意取舍：把锚点改成 23:00 会同时改变 `today_cycle_done` 宽限窗口与重启配额归属，属于护栏级改动，本轮不做（配置与代码注释均已写明）。

## 二、改动清单

| 文件 | 类型 | 说明 |
|---|---|---|
| `src/core/research/math_theory_lab.py` | 新增 1329 行 | 数学理论引擎：8 条命题（证明/反例/实验）、证据链、时间盒、降级、directive |
| `src/core/research/math_theory_bridge.py` | 新增 174 行 | 消费桥：schema/状态/同周期/26h 时效 + 白名单 + 有界 + 只降不升 |
| `src/app/tasks/math_theory.py` | 新增 90 行 | 主链任务薄壳：记账 + 调引擎，恒返回 True |
| `src/app/scheduler/chain_wiring.py` | 新增 31 行 | config-gated 挂链（纯列表操作，避免巨型文件增长） |
| `src/app/_scheduler_task_handlers.py` | +9 行 | `task_math_theory`（Mixin 内，`getattr` 可解析） |
| `src/app/auto_scheduler_v8.py` | **净 0 行**（6,891→6,891） | 注册表 +1 行、挂链 2 行；同步压缩同区域历史注释 3 行，满足 big_file_gate「只减不增」 |
| `src/app/tasks/training.py` | +19 行 | 训练消费 `feature_selection_method`（白名单 + 同周期 + 异常不影响训练） |
| `src/core/models/predictor_runtime.py` | +25 行 | 概率收缩 `alpha` 合并（[0.05,0.20] 有界） |
| `src/core/models/digit_bias_recalibration.py` | +22 行 | 边际校正 `strength` 合并（**只降不升**） |
| `config/scheduler_config_v8.json` | +20 行 | `math_theory_phase` 配置块（含设计/回滚说明） |
| `config/state_registry.yaml` | +49 行 | 登记 3 个状态文件（1 个 production_input + 2 个 observation） |
| `scripts/create_scheduled_tasks.ps1` / `setup_auto_wake.bat` / `setup_wake_timers.bat` | 改 4 行 | 唤醒 23:01→**23:00**（三处时间表保持一致，受 `test_schedule_consistency_locks.py` 锁定） |
| `README.md` / `docs/CODE_WIKI.md` | 改 3 处 | 主链 30 步 / 34 项、数学理论阶段说明 |
| `tests/unit/test_math_theory_phase.py` | 新增 18 例 | 配置边界、数学正确性、证据链、四类降级、证据驱动旋钮、两周期迟滞 |
| `tests/unit/test_math_theory_bridge.py` | 新增 17 例 | 八道拒绝门、白名单、有界、周期口径与 orchestrator 一致 |
| `tests/unit/test_math_theory_wiring.py` | 新增 10 例 | 非阻断（成功/降级/异常）、挂链/摘链、无下游依赖、预测消费端 |
| `tests/unit/test_task_graph_contract.py` | 更新 | 30 步契约、`math_theory` 首位与无下游依赖、关闭即恢复原链 |

## 三、数学理论阶段做了什么（真实数据实测）

配置：`budget_min=90`（代码夹 [60,120]）、`target_min=60`、`n_perm=2000`、`max_rounds=6`、`seed=20261215`。

| 命题 | 类型 | 判定 | 关键数字（2026-12-15 实测） |
|---|---|---|---|
| MT-01 几何等待时间 | 定理（证明 + 实验） | `SUPPORTED` | KS=0.050032，置换 p=0.9900（50 个位置×数字取 max） |
| MT-02 边际均匀性有限样本界 | 定理（types+Pinsker 并集界 + 数值自检） | `PROVED_WITHIN_BOUND` | ε(300,0.05)=0.128629；TV 最大 0.08（史位）；chi²max=11.93，p=0.7096 |
| MT-03 五位置和分布对称性 | 定理（生成函数 palindromic + bootstrap） | `PROVED_AND_SUPPORTED` | 精确 PMF 对称误差≈0；max\|Δ\|=0.02254，p=0.4673 |
| MT-04 位置间独立性 | 统计命题（互信息 max-stat 置换） | `INDEPENDENCE_NOT_REJECTED` | max MI=0.3135（万-个），p=0.7491 |
| MT-05 马尔可夫阶数 | 统计命题（G² + 参数化 bootstrap） | `ORDER0_NOT_REJECTED` | 万位 G²=100.56，p=0.2607；其余位置同样不拒绝 |
| MT-06 top1 校准度 | 统计命题（归档预测 bootstrap） | `OVERCONFIDENT` | n=500（100 期×5 位），mean p=0.1344 vs 命中 0.1040，gap=0.0304，CI95=[0.0029,0.0572] |
| MT-07 自适应窗口算法 | 自主构造算法（偏差-方差证明 + 步行前推） | `PROPOSED` | 网格最优 w250/s1.0，NLL=2.320229，相对生产窗口增益 0.0（诚实留白） |
| MT-08 一阶转移策略 | 自主构造逻辑策略（严格因果 NLL） | `NO_GAIN` | NLL 边际 2.315456 vs 转移 2.383018，增益 **-0.0676**（不提案） |

- 深化：`robustness` 3 轮（窗口 150/200/100），MI 与 Markov 判定均为「不拒绝」，第 3 轮后 `stop_reason=converged`。
- 实测运行 **3.45s**（7794 期，n_perm=2000）。**预算 60–120 分钟是硬上限而非必须耗尽**：研究收敛即提前收口，避免空转占用主链时间/内存；若客户要求用满窗口，调 `n_perm` / `max_rounds` 即可（二者已暴露为配置）。
- 每条命题都带 `proof.steps` / `counterexample`（如有）/ `experiment{estimator,window,alpha,n_perm,seed,decision_rule}` / `result` / `reproduce` 命令 / `data_sha256`。
- 证据链：`logs/math_theory/evidence_chain.jsonl`（append-only）+ `logs/math_theory/session.json`（+ 当日副本）；会话级 `evidence_sha256=ddce432c…e59d5a5`（本轮实测）。

## 四、如何驱动训练与预测（有界输入，不是空口）

`models/math_theory_directive.json`（schema `pl5.math_theory_directive/1.0`）是唯一出口，含 `status/cycle_date/knobs/evidence_sha256`。

| 消费端 | 旋钮 | 边界 | 触发证据 |
|---|---|---|---|
| 训练 `run_train` | `feature_selection_method` | 仅 `{model, rfe}`；**两周期迟滞**（上一周期同建议才生效） | MT-04 依赖检出 或 MT-05 一阶结构 |
| 预测 `predictor_runtime` | `probability_shrinkage_alpha` | ∈[0.05, 0.20]；严格单调变换 ⇒ 不改 Top-k 排名 | MT-06 `OVERCONFIDENT` |
| 预测 `digit_bias_recalibration` | `digit_bias_strength` | ∈[0, 0.50] 且 **只降不升**（min(建议, 现配置)） | MT-02 出现窗口反例（边际非平稳） |

共同门：`schema` 匹配 + `status=ok` + `cycle_date == 当前周期（23:01 锚定）` + 生成时间 26h 内 + `apply_to_*` 为真。任一不满足 → 空 dict，消费端与改造前**逐位一致**。本轮真实数据下唯一生效项为 `probability_shrinkage_alpha=0.15`（0.1→0.15，Top-k 不变）。

## 五、降级路径与不变量

| 场景 | 行为 | 证据 |
|---|---|---|
| 历史期数不足 | `status=degraded`，knobs 空 | `test_insufficient_history_degrades_without_raising` |
| 数据文件缺失 | `status=degraded`，knobs 空 | `test_missing_data_file_degrades` |
| 预算用尽 | `status=timeout`，未执行命题记 `DEFERRED`，knobs 空 | `test_timeout_clears_knobs` |
| 引擎整体异常 | `status=degraded`，不抛异常 | `test_internal_exception_is_isolated` |
| 单条命题异常 | 该条 `ERROR`，其余继续，整体仍 `ok` | `test_single_claim_failure_does_not_abort_phase` |
| 任务层 | 恒 `return True`，不写入任何下游依赖 ⇒ DEP-GATE 不会阻断 data_fetch/训练/预测 | `test_returns_true_when_lab_raises` + `test_no_downstream_dependency` |

不变量：`.scheduler_run_lock`、`cycle_launch_lock`、`pre_cycle_audit.lock`、guard/keepalive、restart cap、23:01 周期锚点**均未改动**；阶段内不读网络、不写主链台账，只写自己登记的 3 个状态文件。

## 六、验证结果

| 套件 | 命令 | 结果 |
|---|---|---|
| 新增引擎 | `pytest tests/unit/test_math_theory_phase.py -q` | **18 passed** |
| 消费桥 | `pytest tests/unit/test_math_theory_bridge.py -q` | **17 passed** |
| 任务接线 | `pytest tests/unit/test_math_theory_wiring.py -q` | **10 passed** |
| 任务图契约（更新） | `pytest tests/unit/test_task_graph_contract.py -q` | **32 passed** |
| 调度相关回归 | `pytest test_math_theory_* + test_task_graph_contract + test_scheduler_chain + test_workflow_orchestrator + test_v8_lateral_tasks_guard + test_schedule_consistency_locks + test_no_silent_except -q` | **120 passed**（0 failed，6.13s） |
| 静默异常 / F821 门 | `pytest tests/unit/test_no_silent_except.py tests/unit/test_ruff_f821_gate.py -q` | **13 passed** |
| 静态检查 | `ruff check src <改动/新增测试>` | All checks passed |
| 大文件门 | `python scripts/lint/big_file_gate.py --check` | **PASS**（`auto_scheduler_v8.py` 净 0 增长，无新巨文件） |
| 工作目录边界 | `python scripts/guard/workdir_boundary.py` | `{"ok": true, "errors": []}` |
| 状态注册表 | `load_registry()` / `check_registry()` | 54 条、无重名；3 条新登记均可解析，readers 非空（无 writer_only） |

未执行 / 环境限制（如实标注）：
- `test_restart_cap*.py`、`test_datafetch_dedup.py` 在本沙箱**无法收集**：`monitor/pl5_proc_utils.py` 顶层 `import msvcrt`（Windows-only），与本次改动无关；生产 Windows 环境可正常运行。
- 全量 unit（约 2968 例 / 18 分钟）未跑；本沙箱缺 `lightgbm/hmmlearn` 等依赖，本轮只跑与改动面相关的套件。
- `scripts/_test_taskmap_selfcheck.py` 的 A 段通过（`task_map=34, custom_tasks=22`）；B 段负例 `del Cls.task_reconcile_archive` 在本轮之前即失败——该处理器已迁至 `TaskHandlersMixin`，`del` 只能删类自身 `__dict__`，属**存量缺陷**，本轮未顺手改动（不在需求范围）。

## 七、风险与回滚

- **回滚（一键）**：`math_theory_phase.enabled=false` ⇒ 主链回到 16 步核心链 + 各扫描任务（`test_math_theory_disabled_restores_chain` 锁定），引擎不执行、不产 directive；预测/训练消费端因拿不到有效 directive 自动回到原行为。
- **局部回滚**：`apply_to_training=false` / `apply_to_prediction=false` 只停对应消费；`directive_path` 指向不存在文件即等价于「无数学输入」。
- 风险 1：数学阶段占用链首 1–2h（上限受 `budget_min` 夹定，且收敛提前退出）。若某日研究未收敛，最迟 120 分钟收口，仍早于历史 04:58 的链尾。
- 风险 2：MT-06 判定在 3pp 阈值附近（本轮 gap=3.04pp），单夜可能翻转；因此只调「排名不变」的收缩强度，且训练侧强制两周期迟滞。
- 风险 3：新增状态文件若长期不产出会被 `state_registry --check` 报 missing；已在 `enabled=false` 分支也落一份 `status=disabled` 会话，保持台账可解释。

## 八、提交与推送

- 提交：`d79d48c feat(scheduler): 新增数学理论阶段 math_theory 作为主链第 0 步（23:00 唤醒，1-2h 预算，降级不阻断）`
- 基线：已 rebase 到 `origin/main = d989bed`（云端定时 A+B 那笔），无冲突；分支 `trae/agent-4a823b9ceb0ba1c8`，工作树干净。
- **推送未完成**：`git push -u origin HEAD` 返回 `could not read Username for 'https://github.com': terminal prompts disabled`。
  本沙箱无 GitHub 凭据（无 `~/.git-credentials`、无 SSH key、`gh auth status` 未登录；
  `TRAE_REMOTE_AGENT_TOKEN`/`CFS_TOKEN` 均非 GitHub PAT），只读 `fetch` 正常、`push` 不可用。
- 交付包（供有凭据一侧直接推送/打补丁，已 `git bundle verify` 通过）：
  - `/trae/shared/agv2_11142cf0300a6cc889abc7aac125466f4a2f07c8/math-theory-phase/math_theory_d79d48c.bundle`（45K，基线 d989bed）
  - `/trae/shared/agv2_11142cf0300a6cc889abc7aac125466f4a2f07c8/math-theory-phase/0001-math-theory-phase.patch`（136K）
- 推送命令（在具备凭据的环境）：`git fetch <bundle> && git checkout -b trae/agent-4a823b9ceb0ba1c8 FETCH_HEAD && git push -u origin HEAD`，
  或 `git am 0001-math-theory-phase.patch && git push`。
- 提交仅含上表文件；`logs/`、`models/math_theory_directive.json` 属运行态产物，未纳入提交。

## 九、诚实声明

1. **23:00 vs 23:01**：计划任务在 23:00 唤醒机器，真正的主链启动仍由既有 23:01 锚点 + guard 幂等拉起决定（通常 23:01:xx）。没有为了「看起来 23:00」而改动周期锚点/审计门/配额窗口。
2. **1–2 小时**是阶段**预算上限**（代码强夹 [60,120] 分钟）。研究收敛即提前结束，本轮真实数据实测 3.45 秒；这不是「已用满 2 小时」，而是「在 2 小时内必然收口且不空转」。
3. 数学结论均来自本仓库真实历史数据 + 归档预测；MT-07/MT-08 两个自主算法在本轮**没有**增益（0.0 / -0.0676），因此**未**接入生产，只作为可复核提案留档。
4. 未跑全量测试与覆盖率；未改动 `F:\PL5`；未在真实 Windows 计划任务环境验证 23:00 唤醒（本沙箱为 Linux）。
