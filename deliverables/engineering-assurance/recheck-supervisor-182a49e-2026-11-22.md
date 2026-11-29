# 监督子系统独立复检报告 — 提交 `182a49e`（2026-11-22）

> 复检人：QA 严过关（software-qa-engineer）
> 复检对象：`182a49ec4fa534bec1ce7b855ca43a275c690156`，分支 `fix/dtz-stage1-nonhotpath`（20 文件 / +3022 / -8）
> 对照文档：`deliverables/optimization-summary-2026-11-22.md`
> 复检时间：2026-11-22 11:xx（非生产避让窗口）
> 纪律：所有构造场景在 `F:/PL5/.tmp/qa_recheck/` 临时目录执行；未修改任何生产代码。

---

## 1. 结论摘要

**整体可信度评级：部分失真。**

核心功能确已落地（六维采集器、仲裁/执行/验证三模块、熔断状态机、锁箱修复、任务 28/29 挂链、状态注册 45→51 均属实，聚焦测试与改动文件 Ruff 通过）。但文档与生产事实/实现存在多处实质偏差，且发现一处 Verify+Learn 核心逻辑路径失效。

**坐实问题共 10 项**：P0 × 2、P1 × 4、P2 × 4。其中：

| 级别 | 编号 | 一句话结论 | 性质 |
|---|---|---|---|
| P0 | F | 文档 §4.1/§8 通篇"影子模式 will_execute 恒 False"，但生产 `mode="apply"`，白名单动作实测 `will_execute=True` | 文档失真 |
| P0 | D | `incremental_retrain` directive 全仓无生产消费者；且"pending→2周期→ineffective→熔断"链在 cooldown=1 持续执行路径下**不可达**（consecutive_bad 恒 0） | 代码逻辑缺陷 |
| P1 | J | `no_edge_streak` 用诊断量 `fdr_edge` 判"无 edge"，而判定量是 `edge_detected`，语义错位 | 代码语义缺陷 |
| P1 | H | 六维中实际有 ①+⑥ 两维能 FAIL；真正进仲裁的只有 `closed_loop/overall/training` 三维，"六维 verdict × 学习建议"矩阵系夸大 | 文档失真 |
| P1 | G | `--reset-breaker` 在 task29 subprocess 参数列表中缺失，生产链路不可达，只能人工 CLI | 设计缺口 |
| P1 | A | `observability_center_sweep` 依赖图仅 `send_report`，不依赖 supervisor/auto_action；当前靠顺序执行兜底不抢跑，但缺依赖边是健壮性隐患 | 健壮性隐患 |
| P2 | C | `current_cycle` 畸形/缺失时 `cycle_gap=None`，熔断永不自动复位（实测复现）；但生产当前值 `2026311` 合法 | 潜在健壮性 |
| P2 | L | `state_registry.yaml` 6 条 observation 的 `readers` 声明与实际读者不符（2 处） | 元数据失真 |
| P2 | K | 6 条 observation 均 `atomic: false`，state 直接 `write_text` 覆盖，无原子替换（读取端有防御式降级兜底） | 低危健壮性 |
| P2 | 数值 | 全量回归实测 `3491 passed/5 skipped`，文档声称 `3098 passed/4 skipped`；"聚焦 60/54 通过"无法复现；Ruff"全部通过"仅改动文件范围成立 | 文档失真 |

**未发现**"代码存在即通过"式的空壳：所有模块均有真实逻辑与单测支撑。问题集中在**文档叙事口径**与**熔断/验证的边界行为**。

---

## 2. 逐条复检表（15 项）

> 四列：声称 / 实测 / 成立? / 证据（file:line + 原文片段）

### P0

#### 1. 疑点 F — mode 口径矛盾

| 项 | 内容 |
|---|---|
| 声称 | 文档 §4.1「阶段 1：影子仲裁」、L79「影子模式下 `will_execute` 恒为 False，只写决策台账，不触碰任何生产权重」；§8 运行示例均为 `--mode shadow`。 |
| 实测 | ① 生产配置真实值 `mode="apply"`；② 单测明确锁定 `assert sec.get("mode") == "apply"`；③ 生产调度 task29 的 `--mode` 实参来自 config 读取，**非硬编码 shadow**；④ 入口/仲裁/任务 docstring 确实写有"影子模式 will_execute 恒 False"，但均为条件式描述（`mode="shadow"` 时）。实测 apply + 闸门全过时 `will_execute=True` 且 directive 真实写入。 |
| 成立? | **成立（文档失真）**。影子模式在生产未启用；文档 §4.1/§8 的主叙事与生产事实矛盾。注意文档 §6.1 配置块又写 `mode="apply"`、§4.2 讲 apply 白名单执行——文档内部自相矛盾。 |
| 证据 | `config/scheduler_config_v8.json:309-311` `"closed_loop_auto_action": { "enabled": true, "mode": "apply",`；`tests/unit/test_auto_action_sweep_wiring.py:76-81` `assert sec.get("mode") == "apply"`；`src/app/auto_scheduler_v8.py:4840` `_mode = str(_cfg.get("mode") or "shadow")`，`:4868` `"--mode", _mode,`；`src/core/supervisor/action_arbiter.py:1` `"""动作仲裁器（闭环监督子系统·阶段 1 影子模式）。`、`:11` `影子模式（mode="shadow"）：will_execute 恒 False`；`scripts/supervisor/run_auto_action.py:5` `mode="shadow"：仅记录决策台账（will_execute 恒 False）`；实测日志 `DECISION: incremental_retrain execute will_execute= True`、`directive exists: True`。 |

#### 2. 疑点 D — incremental_retrain 必然熔断

| 项 | 内容 |
|---|---|
| 声称 | 架构师链：flag=true → 写 directive → registry `readers: []` 无消费者 → 验证要求 `model_version_log.json` 在 exec_ts 后出现 save → 永 pending → `pending_max_cycles=2` → ineffective → `consecutive_bad` → 3 次后熔断。文档 §4.3「超过 2 周期仍无新模型 → ineffective」。 |
| 实测 | ① **directive 无生产消费者属实**：全仓 grep `auto_action_directive` 仅命中 config / registry / 测试 / 执行器写入点，无任何生产读取点；registry `:535` 明确 `readers: []`。② 验证函数 L145-159 无 save 时返回 `pending` 属实。③ **熔断链实测不成立**：构造 4 场景（见 §5.4）——持续每周期执行（cooldown=1）时 `pending_since` 每周期被 `_new_entry` 重置为上一 exec_cycle，`cycle_gap` 恒为 1 < 2，**8 周期后 consecutive_bad 仍恒 0、熔断未打开**；执行1次后停止则转 ineffective 一次（bad=1）后状态变 ineffective 被 L312 跳过，bad 冻结在 1；仅间歇执行（每3周期）或 error 结果能累积到 bad=3 并熔断。 |
| 成立? | **部分成立，但架构师结论方向反了**。无消费者属实；但"必然熔断"不成立——最常见路径（持续执行）反而**永不熔断**。这是 Verify+Learn 的 pending→ineffective 升级路径在 cooldown=1 持续执行下的实质失效，与文档 §4.3 声称不符。 |
| 证据 | `config/state_registry.yaml:531-535` `- name: auto_action_directive ... readers: []`，note「当前仅留痕、尚无自动消费者」；`src/core/supervisor/action_verifier.py:145-159` `return "pending", "执行后尚无新模型（重训指令待主链 auto_apply 消费）"`；`:289-295` `is_new = (prev_entry.get("exec_cycle") != exec_cycle or prev_entry.get("exec_ts") != exec_ts)` → `_new_entry(...)`；`:328-332` `gap = cycle_gap(current_cycle, entry.get("pending_since")) if gap is not None and gap >= pending_max: status = "ineffective"`；`:311-312` `if entry.get("status") not in ("pending", None): continue`；`src/core/supervisor/action_executor.py:118-121` directive 写入；实测 8 周期输出 `cyc=2026311..2026318 | status=pending ... bad=0 ineff=0 | open=[]`。 |

#### 3. 疑点 A — OC 锚位依赖边缺失

| 项 | 内容 |
|---|---|
| 声称 | 文档 §3.2 L58-59：任务 28 锚定 `send_report` 后、OC 前，「必须排在 OC 快照之前，避免 OC 看到本任务 pending，触发 O-111② 的 `pipeline.healthy` 结构性恒 False」。 |
| 实测 | ① 依赖图属实：`supervisor_sweep=["send_report"]`、`auto_action_sweep=["supervisor_sweep"]`，但 `observability_center_sweep=["send_report"]`——**OC 不依赖 supervisor/auto_action**。② custom_tasks append 顺序实测 `..., supervisor_sweep, auto_action_sweep, observability_center_sweep`，OC 确实排最后。③ 主链用 `for task_name in task_chain` 顺序遍历（`task_chain=custom_tasks`），`get_next_pending_task` 按 `task_order` + `can_start_task` 驱动续跑/单任务链，两者都保持先后。④ `pipeline.healthy` 计算点 `health_aggregator.py:265-271`，`pending_tasks` = status=="pending" 且 `!= self_task`；O-111② 的真正修复是 OC 用 `self_task` 自报身份排除自己（`:224-262`），早于本次提交。 |
| 成立? | **成立（健壮性隐患，非当前故障）**。依赖边确实缺失，但当前顺序执行使 OC 不抢跑，"避免恒 False"在当前实现下成立：supervisor/auto_action 排在 OC 前，到 OC 构建快照时已 completed，不会进 `pending_tasks`。缺依赖边是把顺序保证全押在 `custom_tasks`/`task_order` 稳定排序上，若改为并发/依赖驱动则失效。文档把锚位与 O-111② 关联基本合理（代码注释用"同类问题"），但"结构性恒 False"的强归因夸大了风险。 |
| 证据 | `src/app/auto_scheduler_v8.py:941` `"supervisor_sweep": ["send_report"],`、`:943` `"auto_action_sweep": ["supervisor_sweep"],`、`:948` `"observability_center_sweep": ["send_report"],`；`:783-809` 三处 `custom_tasks.append(...)`；`:6256` `task_chain = self.custom_tasks`；`src/core/workflow/orchestrator.py:470-476` `get_next_pending_task` + `can_start_task`；`src/core/monitoring/health_aggregator.py:224-262`（self_task 排除）、`:265-271` `"healthy": bool(scheduler.get("last_run_success")) and not failed and not blocked ... and not pending_tasks and not unfinished_overdue`；实测 `deps OC= ['send_report']`、`deps auto_action= ['supervisor_sweep']`、`custom_tasks tail=[..., 'supervisor_sweep', 'auto_action_sweep', 'observability_center_sweep']`。 |

### P1

#### 4. 疑点 C — current_cycle 来源

| 项 | 内容 |
|---|---|
| 声称 | `run_auto_action.py:80-81` 取 `super_learning_state.json.last.cycle` 而非调度周期；`cycle_gap` 对非 7 位值返回 None；L234-235（熔断复位）与 L329-330（pending→ineffective）在 None 时跳过，guard 可能永不复位。 |
| 实测 | ① 来源属实。② 生产 `last.cycle='2026311'`（str，7 位），合法且可解析。③ `cycle_gap` 实测：**并非"非 7 位返回 None"**——`'311'`/`'308'`（3 位整数字符串）也能正常算 gap=3；只有真正非整数字符串（`'abc'`、`'2026-11-22'`）才返回 None。④ 构造畸形 cycle 场景实测：熔断打开后 `current_cycle='bad'` 或 `None` 时 `gap=None`，熔断保持 open、reason 不变——**guard 永不复位属实**。 |
| 成立? | **部分成立**。guard 在畸形 cycle 下确实永不复位（已实测复现），但生产当前值合法、不会触发；架构师"非 7 位即 None"的描述不准确，实际是"非整数字符串即 None"。 |
| 证据 | `scripts/supervisor/run_auto_action.py:80-81` `last = (super_state or {}).get("last") or {} / current_cycle = last.get("cycle")`；`src/core/supervisor/action_verifier.py:80-101` `def cycle_gap(...)`、`:87-90` `ci = _as_int(current) ... if ci is None or bi is None or ci < bi: return None`；`:233-241` `gap = cycle_gap(current_cycle, b.get("tripped_at_cycle")) if gap is not None and gap >= reset_after:`；生产值实测 `last.cycle = '2026311' type=str`；实测 `cycle_gap('311','308')=3`、`cycle_gap('abc','308')=None`；熔断实测 `current_cycle='bad' -> open=True reason='x'`。 |

#### 5. 疑点 G — 手动复位不可达

| 项 | 内容 |
|---|---|
| 声称 | `--reset-breaker` 在 `run_auto_action.py:63` 定义，但 task29 subprocess 参数列表是否真的不含它？ |
| 实测 | 全仓 grep `--reset-breaker` 仅命中：脚本 argparse 定义、入口/验证器/docstring、文档 §4.4/§8。**task29 的 subprocess 参数列表只有 `--mode/--state-path/--ledger-path/--verify-state-path/--verify-ledger-path`，不含 `--reset-breaker`**。 |
| 成立? | **成立**。生产调度链路无任何 `--reset-breaker` 触发点，手动复位只能人工 CLI；自动复位（周期差 ≥ reset_after_cycles）仍工作（依赖合法 cycle，见疑点 C）。 |
| 证据 | `scripts/supervisor/run_auto_action.py:63` `parser.add_argument("--reset-breaker", action="store_true", ...)`、`:94` `reset_breaker=bool(args.reset_breaker)`；`src/app/auto_scheduler_v8.py:4865-4873` subprocess 参数列表（无 `--reset-breaker`）；`src/core/supervisor/action_verifier.py:220-222` `if reset: b.update({"open": False, ...})`。 |

#### 6. 疑点 J — fdr_edge vs edge_detected 语义

| 项 | 内容 |
|---|---|
| 声称 | 执行器 L34-40 与验证器 L111-122 读 `fdr_edge`，报告采集器 L139-142 读 `edge_detected`，signal_gate L697-700 注释称二者语义不同（诊断量 vs 判定量），验证 `no_edge_streak` 是否误用。 |
| 实测 | 四处读法全部属实：执行器 `_default_signal_runner` 返回 `fdr_edge`；验证器 `_verify_validate_signal` 的 `evidence["fdr_edge"]=bool(st.get("fdr_edge"))`，L320 用 `not evidence.get("fdr_edge")` 累加 `no_edge_streak`；报告读 `edge_detected`；signal_gate 注释明确 `fdr_edge` 是旧语义诊断量，`edge_detected` 才是判定量。生产 `signal_gate_state.json` 当前 `fdr_edge=False, edge_detected=False, verdict=BELOW_GATE`（一致，暂无分歧），但 legacy 模式下二者可分离。 |
| 成立? | **成立**。验证口径把诊断量当判定量：`no_edge_streak` 反映的不是"连续无 edge 判定"而是"连续无 FDR 诊断拒绝"，与 signal_gate 的语义限定冲突，可能在 `fdr_edge` 与 `edge_detected` 分离时误判 ineffective。 |
| 证据 | `src/core/supervisor/action_executor.py:34-40` `return {"verdict": res.get("verdict"), "fdr_edge": res.get("fdr_edge")}`；`src/core/supervisor/action_verifier.py:111-122` `"fdr_edge": bool(st.get("fdr_edge"))`、`:320-324` `if status == "verified" and action == "validate_signal" and not evidence.get("fdr_edge"): entry["no_edge_streak"] = ...+1`；`scripts/supervisor/build_supervisor_report.py:139-142` `sg_edge = sg.get("edge_detected")`；`src/core/adaptive/signal_gate.py:697-700` `# 【2026-10-24】fdr_edge 保持旧语义（25 格 FDR-BH 是否有任一拒绝）= 诊断量；真正的判定是 edge_detected（max 模式 = p_max<alpha；legacy = fdr_edge∧perm_passed）。` |

#### 7. 疑点 H — 六维 verdict 只有 closed_loop 能 FAIL

| 项 | 内容 |
|---|---|
| 声称 | 架构师假设：只有第 ⑥ 维能产生 FAIL；arbiter L80 只看 `overall`/`closed_loop`；若成立则"六维 verdict × 学习建议 → 下一动作"矩阵退化为一维门禁。 |
| 实测 | 逐维核对 verdict 生成：① `_collect_training_runtime` **能 FAIL**（`workflow_status != "completed"`）；② 逻辑策略仅 WARN；③ 学习回灌仅 WARN；④ 函数应用仅 WARN；⑤ 超参激活仅 WARN；⑥ closed_loop 能 FAIL。**构造场景实测**：`workflow_status='running'` → ①维 `verdict=FAIL`、`overall=FAIL`，arbiter 输出 `decision=blocked`，证明 ①维 FAIL 通过 `overall` 传导也能阻断。另核对 arbiter 实际消费的维度：`closed_loop`（L66/L80）、`overall`（L65/L80）、`training_runtime`（L67/L85 重训闸门），其余四维 verdict **不进仲裁**。 |
| 成立? | **架构师假设不成立**。实际 ①+⑥ 两维能 FAIL；且即便如此矩阵也未退化为一维——①维 FAIL 经 `overall` 参与阻断。真正的文档失真在于：文档把"六维 verdict × 学习建议"写成决策矩阵输入，但 arbiter 只用三维，其余三维仅进报告。 |
| 证据 | `scripts/supervisor/build_supervisor_report.py:118-119` `if workflow_status and workflow_status != "completed": verdicts.append("FAIL")`（①维）；`:350-369`（⑥维 FAIL 多处）；`:152-162`/`:202-213`/`:260-271`/`:300-310`（②③④⑤仅 WARN）；`src/core/supervisor/action_arbiter.py:65-67` `overall/closed_loop/training`、`:80` `elif closed_loop == "FAIL" or overall == "FAIL"`、`:85` `training != "FAIL"`；实测 `dim1 training_runtime verdict = FAIL / overall = FAIL / arbiter decision = blocked reason= 链路不健康(overall=FAIL, closed_loop=UNKNOWN)`。 |

### P2

#### 8. 疑点 B — expected_order 不含新任务

| 项 | 内容 |
|---|---|
| 声称 | `expected_order` L453-470 止于 `send_report`，不含新任务；与 append 顺序排序机制分离，是否影响执行。 |
| 实测 | `expected_order` 确实止于 `send_report`。`sort_key` 对未知任务返回 `len(expected_order)`，这些任务保持 stable sort 的原相对顺序。实测 `custom_tasks tail = [..., 'supervisor_sweep', 'auto_action_sweep', 'observability_center_sweep']`，锚位正确。 |
| 成立? | **成立但不影响执行**。锚位由 `custom_tasks` append 顺序保证，`expected_order` 未登记只使这些任务排在其后、彼此顺序不变。 |
| 证据 | `src/app/auto_scheduler_v8.py:453-470` `expected_order = [ ... "send_report", ]`、`:489-498` `def sort_key(task): try: return expected_order.index(task) except ValueError: return len(expected_order)`、`:500` `self.orchestrator.task_order.sort(key=sort_key)`。 |

#### 9. 疑点 E — latest_period 与 super_learning.cycle 口径

| 项 | 内容 |
|---|---|
| 声称 | `data_version.json.latest_period` 与 `super_learning.cycle` 是否同为 7 位期号、推进节奏是否一致。 |
| 实测 | 生产两者当前值均 `'2026311'`（str，7 位），格式一致、当前值一致。`cycle_gap` 对两者用同一套 7 位解析（含跨年 divmod 1000）。二者的写入分属数据链与自学习链，是既有独立状态，非本次提交引入。 |
| 成立? | **核实通过**。格式与当前值一致；推进节奏属主链既有行为，非本次改动范围，未见不一致证据。 |
| 证据 | 生产实测 `super_learning last.cycle = '2026311' type=str`、`data_version latest_period = '2026311' type=str`；`src/core/supervisor/action_verifier.py:93-101` 7 位跨年解析。 |

#### 10. 疑点 I/K/L — 锁箱/原子性/registry 声明

| 项 | 内容 |
|---|---|
| 声称 | I：ledger_dir 三处共用（env 重定向实测）；K：6 条 observation 均 `atomic: false` 且 write_text 直接覆盖，有撕裂风险；L：registry readers 声明与实际读者不符。 |
| 实测 | I：`ledger_dir()`（L63）为单一真源，写入端 `_ledger_path`（L76）、shadow 评估（`run_model_probs_shadow.py:52`）、调度器门控（`auto_scheduler_v8.py:4681`）共用；env 重定向实测 `ledger_dir()` 与 `_ledger_path()` 均返回重定向路径。K：6 条 observation 实测全部 `atomic: false`；state 文件用 `write_text` 直接覆盖（无 tmp+rename）。L：2 处不符——`supervisor_snapshot` 声明 `readers:[src.app.auto_scheduler_v8]` 但 `run_auto_action.py:78` 也读；`auto_action_verify_ledger` 声明 `readers:[scripts.supervisor.run_auto_action]` 但全仓无读取点（只写）。 |
| 成立? | **I 成立（修复属实）；K 成立但影响有限**（读取端 `_read_json` try/except 降级为 `{}`，不崩，仅丢失本周期状态）；**L 成立**（元数据不准，不影响功能）。 |
| 证据 | `src/core/models/model_probs_ledger.py:63-76` `def ledger_dir() ... return Path(raw) if raw else DEFAULT_DIR` / `def _ledger_path() ... return ledger_dir() / ...`；env 实测 `PL5_MODEL_PROBS_LEDGER_DIR=F:/PL5/.tmp/qa_recheck/ledger_env → ledger_dir()=F:\PL5\.tmp\qa_recheck\ledger_env`；`config/state_registry.yaml:501-560` 实测 6 处 `atomic: false`；`scripts/supervisor/run_auto_action.py:98-100`/`:143` `write_text(...)`；`:78` `snapshot = _read_json(args.snapshot_path)`；`config/state_registry.yaml:505` `readers: [src.app.auto_scheduler_v8]`、`:554` `readers: [scripts.supervisor.run_auto_action]`。 |

#### 11. 测试数量

| 项 | 内容 |
|---|---|
| 声称 | 文档 §7.1 表格：20/9/18/12/15/6/9（test_supervisor_report / supervisor_sweep_wiring / action_arbiter / action_executor / action_verifier / auto_action_shadow / auto_action_sweep_wiring），lockbox 标 "-"。 |
| 实测 | 逐文件 grep 计数 `^def test_`：**20 / 9 / 18 / 12 / 15 / 6 / 9**，与表格完全一致；lockbox 实测 7 个。8 文件 `--collect-only` 合计 **96 tests collected**。 |
| 成立? | **成立**。 |
| 证据 | 逐文件计数输出：`test_supervisor_report.py: 20 / test_supervisor_sweep_wiring.py: 9 / test_action_arbiter.py: 18 / test_action_executor.py: 12 / test_action_verifier.py: 15 / test_auto_action_shadow.py: 6 / test_auto_action_sweep_wiring.py: 9 / test_lockbox_sweep_correctness.py: 7`；`96 tests collected in 3.10s`。 |

#### 12. 全量回归

| 项 | 内容 |
|---|---|
| 声称 | 文档 §7.2：`3098 passed, 4 skipped, 1 failed`；唯一失败为 O-116 那条，改动前既有、与本次无交集。 |
| 实测 | 实际运行 `1 failed, 3491 passed, 5 skipped, 3617 warnings in 1410.64s (0:23:30)`。唯一失败确为 `tests/unit/test_o116_sentinel_alpha_budget.py::test_exit_code_is_owned_by_primary_arm_only`，失败原因 `assert saw_divergence`（30 种子内未出现次级命中而主臂未命中，判据问题）。该文件首提交 `5c0f707`（2026-10-29），存在于 182a49e 的父树 `bc07418`；本次 20 文件不含任何 sentinel/signal/adaptive 文件——**与本次改动无交集属实**。 |
| 成立? | **部分成立**。"唯一失败及无交集"属实；但 passed/skipped 数字与文档不符（3491 vs 3098、5 vs 4），文档数字疑似早期快照，属失真。 |
| 证据 | 全量输出原文 `==== 1 failed, 3491 passed, 5 skipped, 3617 warnings in 1410.64s (0:23:30) ====`；失败栈 `E AssertionError: 30 个种子内未出现『次级命中而主臂未命中』`；`git log --diff-filter=A` → `5c0f707 2026-10-29`；`git cat-file -e bc07418:tests/unit/test_o116_sentinel_alpha_budget.py` → 存在。 |

#### 13. Ruff

| 项 | 内容 |
|---|---|
| 声称 | 文档 §7.2「Ruff：全部通过」。 |
| 实测 | 改动文件与监督目录（`scripts/supervisor/`、`src/core/supervisor/` + 8 个测试文件）`ruff check` → `All checks passed!`；但全仓 `ruff check .` → `Found 583 errors`（E402×203、I001×111、F401×77 等历史债务，`ruff.toml` 默认口径 select=E4/E7/E9/F/I/W/RUF100）。本次改动文件无任何 Ruff 错误。 |
| 成立? | **限定成立**。"全部通过"仅在改动文件/监督目录范围成立；若指全仓则不成立（583 历史错误，非本次引入）。 |
| 证据 | `All checks passed!`（监督目录 + 8 测试文件）；`Found 583 errors.`（全仓，statistics 见 §5.5）。 |

#### 14. O-8 生产零写入哨兵

| 项 | 内容 |
|---|---|
| 声称 | 文档 §7.2「O-8 生产零写入哨兵：硬失败 0」。 |
| 实测 | 聚焦 162 测试运行输出 `【O-8 生产零写入哨兵】硬失败项 0 / 共享写槽追加 0 / 观察 0`；全量运行输出 `硬失败项 0 / 共享写槽追加 4 / 观察 13`（共享写槽/观察均为日志与 cache 写入，非硬失败）。 |
| 成立? | **成立**。两次运行硬失败均为 0。 |
| 证据 | 聚焦运行原文 `【O-8 生产零写入哨兵】硬失败项 0 / 共享写槽追加 0 / 观察 0`；全量运行原文 `【O-8 生产零写入哨兵】硬失败项 0 / 共享写槽追加 4 / 观察 13`。 |

#### 15. §9 边界与未开启项

| 项 | 内容 |
|---|---|
| 声称 | §9.1 `full_retrain` 永不自动执行；§9.5 本次提交未包含运行态产物。 |
| 实测 | ① arbiter 对闸门全过的 `full_retrain` 输出 `will_execute=False, requires_human_confirm=True`，执行器 `skipped=not_will_execute`，永不进入执行；② `git show --numstat 182a49e` 复核 20 文件，**无** `models/*.json`、`logs/*`、`deliverables/supervisory/` 等运行态产物（唯一含 `models/` 的是源码路径 `src/core/models/model_probs_ledger.py`）。 |
| 成立? | **成立**。 |
| 证据 | 实测 `full_retrain: decision= execute will_execute= False requires_human_confirm= True` / `executor: executed= False result= skipped skipped= not_will_execute`；`git show --numstat --format="" 182a49e` 20 行文件清单见 §5.6。 |

---

## 3. 坐实的缺陷清单

### P0-1 · 文档 mode 口径与生产事实矛盾（文档失真）

- **精确根因**：文档 §1/§4.1/§8 以"阶段 1 影子模式"为主线叙事并强调 `will_execute` 恒 False，但 `config/scheduler_config_v8.json:311` 的 `mode="apply"` 才是生产真值，且单测 `test_auto_action_sweep_wiring.py:81` 锁死该值；docstring 中的"影子"表述是条件式说明，被文档当作了生产现状。
- **影响面**：任何按 §4.1/§8 操作的人会以"影子不会执行"的错误预期运行生产，实际白名单动作会真实写 directive / 跑信号门。文档 §6.1 又写 apply，内部不一致加剧误导。
- **修复方向**：改写 §1/§4.1/§8，明确"阶段 1 影子为设计验证用、生产当前为 apply 白名单执行"，统一全文口径；或若意图保持影子，则回退 config 与对应单测。

### P0-2 · pending→ineffective→熔断路径在持续执行下失效（代码逻辑缺陷）

- **精确根因**：`action_verifier.py:289-295` 对每周期新执行都以 `is_new=True` 调 `_new_entry`，将 `pending_since` 重置为本次 `exec_cycle`；`:329-332` 的 `cycle_gap(current_cycle, pending_since)` 因此在 cooldown=1 的持续执行中恒为 1，永远达不到 `pending_max_cycles=2`。同时 `:311-312` 使已转 ineffective 的条目不再复验，`consecutive_bad` 无法继续累积。叠加 directive 无消费者，最常见场景（持续下同一指令）永远 pending、bad 恒 0，熔断从不打开。
- **影响面**：文档 §4.4「连续 3 次 failed/ineffective → 打开」的 ineffective 一半在核心场景失效；对"指令长期不被消费"这一最该被熔断保护的场景反而不设防。（注：error 路径 §5.4 场景 D 正常熔断，故"熔断机制"整体非全废。）
- **修复方向**：`pending_since` 应在首次 pending 时固定、跨周期保留（勿被新执行重置），或引入独立的"自首次待验起"计时；确保 ineffective 后仍可被再次计数或一次性把该动作计入 `consecutive_bad`。并明确产品意图：持续重下的无效指令是否应当熔断。

### P1-1 · no_edge_streak 误用诊断量 fdr_edge（代码语义缺陷）

- **精确根因**：`action_verifier.py:111-122` 与 `:320-324` 用 `fdr_edge` 判"连续无 edge"，而 `signal_gate.py:697-700` 明确定义判定量为 `edge_detected`。
- **影响面**：`fdr_edge` 与 `edge_detected` 在 legacy 模式可分离（`edge_detected=fdr_edge∧perm_passed`），此时 no_edge_streak 与真实边沿判定脱节，可能误把动作标 ineffective（3 次阈值），影响熔断准确性。
- **修复方向**：验证口径与执行器统一改读 `edge_detected`，或在 evidence 同时保留两者并以 `edge_detected` 为准。

### P1-2 · "六维 verdict × 学习建议 → 下一动作"矩阵夸大（文档失真）

- **精确根因**：arbiter 实际仅消费 `closed_loop`、`overall`、`training_runtime` 三维 verdict（`action_arbiter.py:65-67/80/85`），②③④⑤ 四维 verdict 只进报告不进仲裁；且 ①维也能 FAIL（`:118-119`），非架构师假设的"只有⑥维 FAIL"。
- **影响面**：读者误以为六维 verdict 均参与动作决策，高估监督信号的决策覆盖度。
- **修复方向**：文档 §3/§4 明确区分"六维态势感知"与"仲裁实际使用的三维门禁"。

### P1-3 · --reset-breaker 生产链路不可达（设计缺口）

- **精确根因**：`run_auto_action.py:63` 定义的 flag 未进入 `auto_scheduler_v8.py:4865-4873` 的 subprocess 参数列表。
- **影响面**：熔断打开后只能靠周期差自动复位；若 current_cycle 畸形（见 P2-1）则两条复位路径全断，动作永久 blocked，只能人工登录跑 CLI。
- **修复方向**：在 task29 subprocess 参数中透传 `--reset-breaker`（配 config 开关），或提供运维侧受控触发入口。

### P1-4 · OC 缺依赖边（健壮性隐患）

- **精确根因**：`auto_scheduler_v8.py:948` 的 `observability_center_sweep` 依赖仅 `send_report`，不依赖 `supervisor_sweep`/`auto_action_sweep`。
- **影响面**：当前顺序执行兜底不抢跑；但顺序完全依赖 `custom_tasks`/`task_order` 的稳定排序，一旦引入并发或依赖驱动执行，OC 可能在两个新任务 pending 时构建健康快照 → `pipeline.healthy=False`（同类 O-111②）。
- **修复方向**：把依赖图补为 `"observability_center_sweep": ["send_report", "supervisor_sweep", "auto_action_sweep"]`，使锚位由依赖边而非仅列表顺序保证。

### P2-1 · 畸形 current_cycle 下 guard 永不复位（潜在健壮性）

- **根因**：`action_verifier.py:87-90` 非整数字符串 → `cycle_gap=None`；`:233-241` 复位要求 `gap is not None`，None 时静默跳过。
- **影响面**：生产当前 `2026311` 合法，不触发；但若上游写出畸形 cycle，熔断打开后无法自动复位（已实测复现）。
- **修复方向**：cycle 解析失败时记录告警并采用可回退的计时（如 wall-clock/自增序号）作为复位依据。

### P2-2 · registry readers 声明与实际读者不符（元数据失真）

- **根因**：`state_registry.yaml:505` 声明 `supervisor_snapshot` 读者仅调度器，但 `run_auto_action.py:78` 也读；`:554` 声明 `auto_action_verify_ledger` 读者为 run_auto_action，但全仓无读取点（只写）。
- **影响面**：`check_registry` 的 writer_only/reader 统计失真，误导依赖分析。
- **修复方向**：按实际读写点校正 readers 声明。

### P2-3 · observation state 非原子写（低危健壮性）

- **根因**：6 条 observation 均 `atomic: false`，`run_auto_action.py:98-100/143` 用 `write_text` 直接覆盖。
- **影响面**：进程在写中途退出可能留下半截 JSON；读取端 `_read_json` try/except 降级为 `{}`，不会崩，但会丢失本周期状态/统计。
- **修复方向**：state 类文件改 tmp+`os.replace` 原子替换（ledger 为 append 无需）。

### P2-4 · 文档数值失真

- **根因**：全量回归文档写 `3098 passed/4 skipped`，实测 `3491 passed/5 skipped`；§7.2"聚焦 60 通过/最终 54 通过"无法与实测 96（监督 8 文件）对应；Ruff"全部通过"仅改动文件范围成立（全仓 583 历史错误）。
- **影响面**：削弱文档作为交付证据的准确性。
- **修复方向**：以本次实测数值更新 §7.2，并注明测试计数口径与 Ruff 检查范围。

---

## 4. 文档失真清单（写了但代码不是那样）

| # | 文档位置 | 文档表述 | 代码事实 |
|---|---|---|---|
| 1 | §1 目标 2 / §4.1 / §8 | "阶段 1：影子模式""影子模式下 will_execute 恒为 False" | 生产 `mode="apply"`，白名单动作 `will_execute=True` 且真实执行；影子仅条件式存在 |
| 2 | §4.3 表 / §4.4 | "超过 2 周期仍无新模型 → ineffective；连续 3 次 ineffective → 熔断" | 持续执行路径下 `pending_since` 每周期重置，gap 恒 1，永不转 ineffective、bad 恒 0，不熔断 |
| 3 | §4.3 / §4 | "六维 verdict × 学习建议 → 下一动作" | arbiter 仅用 closed_loop/overall/training 三维；且 ①维也能 FAIL（非只⑥维） |
| 4 | §4.4 | "支持入口脚本 --reset-breaker 手动复位"（作为生产可用能力表述） | flag 未进入生产调度 subprocess，链路不可达 |
| 5 | §3.2 / §7.2 | "3098 passed, 4 skipped, 1 failed" | 实测 3491 passed, 5 skipped, 1 failed |
| 6 | §7.2 | "聚焦测试：60 项通过；最终复核 54 项通过" | 监督 8 文件实测 96 tests，无法对应 60/54 |
| 7 | §7.2 | "Ruff：全部通过" | 仅改动文件/监督目录通过；全仓 583 历史错误 |
| 8 | §6.2 表 / state_registry | 6 条 observation 读者声明 | 至少 2 处 readers 与实际读写点不符 |

> 说明：文档 §2/§3 六维定义、§5 锁箱修复、§6.1 配置块（明确写 mode=apply）、§9 边界均为**准确**描述，不在此失真清单内。

---

## 5. 数值重测量记录（原始输出粘贴）

### 5.1 测试函数逐文件计数

```
test_supervisor_report.py : 20
test_supervisor_sweep_wiring.py : 9
test_action_arbiter.py : 18
test_action_executor.py : 12
test_action_verifier.py : 15
test_auto_action_shadow.py : 6
test_auto_action_sweep_wiring.py : 9
test_lockbox_sweep_correctness.py : 7
```

### 5.2 聚焦回归（8 监督文件 + 总闸 test_production_write_isolation.py）

```
【O-8 生产零写入哨兵】硬失败项 0 / 共享写槽追加 0 / 观察 0
============================ 162 passed in 30.48s =============================
```

### 5.3 全量回归

```
命令: CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000 F:/PL5/venv/Scripts/python.exe -m pytest -q
【O-8 生产零写入哨兵】硬失败项 0 / 共享写槽追加 4 / 观察 13
FAILED tests/unit/test_o116_sentinel_alpha_budget.py::test_exit_code_is_owned_by_primary_arm_only
==== 1 failed, 3491 passed, 5 skipped, 3617 warnings in 1410.64s (0:23:30) ====
```

唯一失败单独复跑栈：

```
tests/unit/test_o116_sentinel_alpha_budget.py:117: in test_exit_code_is_owned_by_primary_arm_only
    assert saw_divergence, (
E   AssertionError: 30 个种子内未出现『次级命中而主臂未命中』——无法证明收紧真的生效，
    测试判据需要重新设计（可能 γ 选得过大，主臂恒命中）
```

O-116 归属证据：

```
git log --diff-filter=A → 5c0f70770c1a074fd74f3cf35ee1197105bd307b 2026-10-29
git cat-file -e bc07418:tests/unit/test_o116_sentinel_alpha_budget.py → 存在于父树
182a49e 改动文件 grep sentinel|signal|adaptive → NONE
```

### 5.4 构造场景（临时目录，未碰生产）

**incremental_retrain 持续执行（真实 main()，8 周期）**：

```
cyc=2026311 | status=None    bad=None | open=None  trip=None | exec=directive/None
cyc=2026312 | status=pending bad=0    | open=False trip=0    | exec=directive/None
cyc=2026313 | status=pending bad=0    | open=False trip=0    | exec=directive/None
cyc=2026314 | status=pending bad=0    | open=False trip=0    | exec=directive/None
cyc=2026315 | status=pending bad=0    | open=False trip=0    | exec=directive/None
cyc=2026316 | status=pending bad=0    | open=False trip=0    | exec=directive/None
cyc=2026317 | status=pending bad=0    | open=False trip=0    | exec=directive/None
cyc=2026318 | status=pending bad=0    | open=False trip=0    | exec=directive/None
directive= False model_log= False     ← 注：此轮 --root 指向临时目录，directive 写在临时目录
```

**执行 1 次后停止**：

```
cyc=2026311 act=incremental_retrain | status=None        bad=None ineff=None | open=None
cyc=2026312 act=observe             | status=pending     bad=0    ineff=0    | open=False trip=0
cyc=2026313 act=observe             | status=ineffective bad=1    ineff=1    | open=False trip=0
cyc=2026314/15/16 act=observe       | status=ineffective bad=1    ineff=1    | open=False trip=0  ← bad 冻结
```

**间歇执行（每 3 周期一次，仅验证器层）**：

```
cyc= 1 exec=True  status=pending     bad=0 open=[]
cyc= 3 exec=False status=ineffective bad=1 open=[]
cyc= 6 exec=False status=ineffective bad=2 open=[]
cyc= 9 exec=False status=ineffective bad=3 open=['incremental_retrain']   ← 熔断打开
cyc=12 exec=False status=ineffective bad=0 ineff=4 open=[]               ← 3 周期后自动复位
```

**error 结果路径（3 次执行异常 → 熔断）**：

```
cyc=2026311 status=failed bad=1 open=[]
cyc=2026312 status=failed bad=2 open=[]
cyc=2026313 status=failed bad=3 open=['validate_signal']   ← 熔断打开
```

**畸形 cycle 下 guard 不复位**：

```
cycle_gap('2026311','2026308') = 3 / ('311','308') = 3 / ('bad','2026308') = None / (None,'2026308') = None
current_cycle='2026311' -> open=False reason='熔断自动复位（间隔 11 周期）'
current_cycle='bad'     -> open=True  reason='x'      ← 不复位
current_cycle=None      -> open=True  reason='x'      ← 不复位
```

**①维 FAIL 传导**：`dim1 training_runtime verdict = FAIL / overall = FAIL / arbiter decision = blocked / reason= 链路不健康(overall=FAIL, closed_loop=UNKNOWN)`。
**full_retrain 边界**：`will_execute= False requires_human_confirm= True`；`executor executed= False result= skipped skipped= not_will_execute`。

### 5.5 Ruff

```
监督目录 + 8 测试文件: All checks passed!
全仓 ruff check .:
 203 E402  / 111 I001 / 77 F401 / 43 W292 / 31 RUF100 / 27 E702 / 22 F541 / 15 F841 / 14 E741 / 10 E701 / 9 E401 / 9 F811 / 7 W293 / 3 W291 / 2 E731
 Found 583 errors.
本次改动文件 grep（supervisor|action_*|run_auto_action|build_supervisor_report|model_probs_ledger）→ 无错误
```

### 5.6 提交文件清单（git show --numstat 182a49e）

```
31 1   config/scheduler_config_v8.json          61 0   config/state_registry.yaml
9 1    scripts/experiments/run_model_probs_shadow.py    5 0  .../run_prospective_lockbox_eval.py
625 0  scripts/supervisor/build_supervisor_report.py    173 0  scripts/supervisor/run_auto_action.py
246 3  src/app/auto_scheduler_v8.py             12 3   src/core/models/model_probs_ledger.py
1 0    src/core/supervisor/__init__.py
143 0  src/core/supervisor/action_arbiter.py   149 0   src/core/supervisor/action_executor.py
379 0  src/core/supervisor/action_verifier.py
131/140/192/117/113/104/260/131  tests/unit/{action_arbiter,action_executor,action_verifier,
        auto_action_shadow,auto_action_sweep_wiring,lockbox_sweep_correctness,
        supervisor_report,supervisor_sweep_wiring}.py
→ 无 models/*.json / logs/* / deliverables/supervisory/ 运行态产物
```

### 5.7 环境操作记录（透明披露）

复检初期一次构造场景误将 directive 写到默认 production 路径 `models/auto_action_directive.json`（未传 `--root`），随即删除；最终确认 `models/auto_action_directive.json absent`。此后所有场景均传 `--root` 指向 `.tmp/qa_recheck/`。未修改任何生产代码文件。

---

## 6. 未能验证的项（如实标注）

1. **22:56–23:25 生产避让窗口内的真实调度行为**：当前时间 11:xx，未在生产窗口跑真实 `run_full_pipeline`；OC 抢跑与 `pipeline.healthy` 的结论基于代码静态推导 + `_build_task_map` 动态构造，非生产真实运行日志。
2. **生产 `mode="apply"` 下 task29 的真实端到端输出**：生产尚无 auto_action 运行态产物（`auto_action_state.json` 等均 absent），因此 `will_execute=True` 的执行后果由临时目录构造场景推断，非生产实测。
3. **"聚焦 60 通过/最终 54 通过"的具体口径**：文档未给出对应命令或文件子集，无法精确复现该数字；只能确认监督 8 文件共 96 tests。
4. **`data_version.latest_period` 与 `super_learning.cycle` 的长期推进节奏一致性**：仅核对当前值与格式一致，未跨多周期追踪两者写入时序（属主链既有行为，非本次改动）。
5. **全仓 Ruff 583 错误的逐条归属**：仅确认本次改动文件无任何 Ruff 错误，未逐条判定 583 历史错误是否含本次间接影响（已 grep 确认监督相关路径 0 错误）。

---

## 7. 交付结论

文档 `optimization-summary-2026-11-22.md` 对**功能落地范围**的描述基本可信（六维监督、仲裁执行验证三模块、熔断状态机、锁箱修复、任务挂链、状态注册、边界项均经代码与测试证实）。但对**生产运行口径**（影子 vs apply）、**熔断有效性**（ineffective 路径失效）、**决策矩阵覆盖面**（六维 vs 三维）、**熔断复位可达性**（--reset-breaker 缺参）以及**回归数值**存在失真。

建议移交 Engineer 的优先修复顺序：**P0-2（熔断路径）→ P1-1（fdr_edge 语义）→ P1-3（--reset-breaker 透传）→ P1-4（OC 依赖边）→ P0-1/P1-2/P2-4（文档口径与数值订正）**。P2-1/P2-2/P2-3 可排入后续迭代。
