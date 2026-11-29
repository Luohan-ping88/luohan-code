# PL5 日循环复检报告 — 2026-11-08（目标期号 2026298）

> 执行：06:20–06:40（本机本地时间）｜全自动化无人值守｜分支 `fix/dtz-stage1-nonhotpath`｜remote 空、未 push
> 数据末尾期号 `2026297`（2026-11-07 开奖 7-7-7-8-7）｜本轮日志 `logs/daily_cycle_run_PROD_20261108.log`

## 结论

🟢 **通过（有条件）** —— 26/26 全绿、产出齐全、审计最终 GATE_PASS、0 崩溃、**零生产 .py 改动、零代码修复**；
1 起 GATE_BLOCK 经 RVR 闭环正确解除（非缺陷），4 项只登记观察项，1 处台账行号漂移已在本轮更正。
副本：`logs/recheck_2026298_20261108.md`。

| 维度 | 结果 |
|---|---|
| 主链 | 00:21:38 → 02:34:59，wall **7999.5s**（成本脚本 8001s，7500–9000s 带内） |
| 产出 | 归档/邮件/契约/融合轨迹 全齐 |
| 缺陷 | **0**（3 项 pytest 失败已由并行会话合规修复并复验） |
| 代码改动 | **0**（仅 A 类 4 个 `models/*.json` 本地入库 `9d3ef9a`） |
| 观察项 | O-132（4 连越中断）、O-62（红线内不可修）、pvoted / Top-8（统计登记） |

---

## 0 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支 / remote | `fix/dtz-stage1-nonhotpath` / `remote -v` 空 | ✅ 未假设 master、未 push |
| `git log -3` | `2169c09` / `570c625` / `a931f86` | ✅ |
| `_recheck_worktree_drift.py --launch "2026-11-08 06:20"` | **REAL_EXIT=0**；已跟踪改动 35（.py 3，**生产路径 .py 0**），未跟踪 21；⚠️ 已进入生产：否 | ✅ 无漂移（未触发 reflog 分支） |
| 轮次切分 | 日志 195848 行，`first_ts=00:21:38`、`last_ts=02:34:59`，**BANNER_COUNT=1**（`PL5 V10.3 自动调度器`） | ✅ 单轮，头部无昨日 finalize failed 行 |
| banner ↔ `workflow_state.start_time` | `00:21:38` ↔ `2026-11-08T00:21:39.725988+08:00`，差 **1.7s** < 120s | ✅ |
| 并行会话摸底 | `git status`：3 个 modified .py（`scripts/short_term_tv_audit.py`、`tests/unit/test_oc_jailbreak_boundary.py`、`tests/unit/test_ssl_migration.py`），mtime 23:52–23:57，**均非生产路径**；`config/scheduler_config_v8.json` mtime 00:21:40 为运行时回写 | ✅ 未覆盖、无内容丢失 |

## 1 主链终态

| 判据 | 实测 | 判定 |
|---|---|---|
| `workflow_state.tasks` | dict，26 项，`status_counts={'completed': 26}`、非终态 `{}`、`retry_nonzero={}` | ✅ |
| `workflow_status` / `end_time` | `completed` / `2026-11-08T02:34:59.200072+08:00` | ✅ |
| finalize 日志 | `[02:34:59] finalize_cycle: status=completed completed=26/26 pending_or_failed=[]` | ✅ |
| 四段式 SUCCESS 块 | `26/26 完成, 耗时 7999.5s（主链执行 26 / 复用回调链结果 0 / 未执行(槽位超时) 0 / 失败 0 / 依赖阻断 0）` ⇒ **Z=0 W=0** | ✅ |
| `scheduler_v8_status.json` | `last_run_success=True`、26/26、`last_failed_tasks=[]`、`last_timeout_tasks=[]`、`last_blocked_tasks=[]` | ✅ |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| `cycle_invariants.json` | `generated_at=2026-11-08T02:34:58.835217`、`passed=true`、`failed_checks=[]`、**6 项全 True**；`workflow_terminal` detail 含 `excluded_self=observability_center_sweep, other_pending=[]` | ✅ 影子证明取本轮检查时刻 detail |

## 2 产出齐全性

| 判据 | 实测 | 判定 |
|---|---|---|
| 归档条目 | `data/archive/prediction_archive.json` 224 键，含 `2026298`；`predicted_at=2026-11-08T02:32:36`、`source=precomputed_reuse`、`actual=None`（目标期未开奖） | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | **5/5 精确一致**（wan/qian/bai/shi/ge），无并列位互换需求（最小 gap 0.00238） | ✅ 判前已量 Δp |
| 归档 `probabilities[i]` vs `round(fused_probs[top_k[i]],4)` | **maxdiff = 0**（五位全 0），硬门 1.5e-4 | ✅ |
| ΣP（8 个 probabilities 之和） | wan **0.8544** / qian **0.8692** / bai **0.8668** / shi **0.8680** / ge **0.8656** ⇒ **5/5 IN [0.81,0.87]** | ✅ **O-132 4 连越本轮中断**（qian 距上界仅 0.0008） |
| O-132 恒等式 | `ΣP ≡ 1 − p_min1 − p_min2`，`fusion_trace` 的 `p_after_swb` 五位推得 0.8544/0.8691/0.8669/0.8681/0.8657，与归档逐位吻合（±1e-4 舍入） | ✅ 结构性成立，本轮 p_min 较大 ⇒ 未越界 |
| 邮件 HTML | `data/archive/reports/email_2026298.html` 38037B；「覆盖保证说明」1；`<section>` **5/5**、`<div>` **232/232**；footer 无 `datetime`/`None`/`{{` 残留（全文 rfind 均 −1） | ✅ |
| 邮件双证据 | `email_send_lock.json = {'period':'2026298','status':'sent'}` + 本轮窗口「✓ 邮件发送成功」**4** 条（本轮 02:34:26、审计 23:30:35 / 00:21:25） | ✅ |
| 契约真源 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** | ✅ 未弱化 |
| `_recheck_model_layer_state.py` | exit 0，`verdict=OK`、`issues=[]`、`archive_top8_sum: 2026298 min 0.8544 / max 0.8692 / band [0.81,0.87]` | ✅ |
| `fusion_trace.jsonl` | `rows_total=95`，`rows_for_2026298=**5**`（wan/qian/bai/shi/ge 各 1） | ✅ 每期 +5 行 |

## 3 数据新鲜度与探针组

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | `截止期号: 2026297，预测目标期: 2026298`（日志多处，如 `147421`/`165457`/`194867`）⇒ 差恰 **1** | ✅ |
| `check_prediction_archive_continuity.py` | **REAL_EXIT=1（常态）**；断号恒 5 期未增 `[2026190, 2026202, 2026203, 2026224, 2026233]`，`落后=无` | ✅ |
| §3.5 信息哨兵（只读） | **n_period=74 / σ̂=0.008471 / 主臂 LLR(H1=.105)=−12.280 / NO_INFORMATION / BF01≈20.8**；`alert=false`、`watching=[]`；exit 0 | ✅ 只报主臂，未做多重比较不宣称信号 |
| ↳ σ 漂移提示 | `sigma_drift_suspected=true`、`ratio=0.6624`，脚本内置诊断（`information_sentinel.py:113/:198/:279`），「LLR 不宜跨段累加」 | ⚠️ 登记观察，**非告警** |
| §3.6 A 类入库 | 前置：workflow 全终态 ✅ + `psutil` 无 pipeline 进程 ✅ + 距 21:55/23:01 缓冲充足 ✅；dry-run 检出 4 个 → `--apply` 得 **`9d3ef9a`**（4 个 `models/*.json`，`commit -F`、**未 push**） | ✅ 仅白名单显式 JSON |
| §3.7 任务22 | 日志含【任务22】1 次；`[LAO] 采集 A=5(有效 5) B=27 M=2 period=2026297` 无乱码；`oc_learning_artifacts_history.jsonl` 21 行（每轮 +1）；末条 `ts=2026-11-08T02:34:57` 落在本轮窗口 | ✅ |
| §3.8 pvoted | `n_periods=80`、`best=fused_only`、`p_single=0.045298`、**`p_fwer=0.0596`**、`verdict=未达门` | ✅ n<100 且未过门，维持不立项 |
| §3.9 数据质量门 | `data_quality_gate.py` **exit 0**；真源 `logs/data_quality.json`：`severity=ok`、`reasons=[]`、`rows=7772`、`digit_violations=0`、`dup=0`、`gaps=0` | ✅ |

## 4 错误扫描（双口径，不混用）

| 口径 | 窗口 | Traceback | ERROR | 裸 except | CRITICAL | INNER-F/DEG |
|---|---|---|---|---|---|---|
| ① 主链日志本轮切轮 | 00:21:38–02:34:59 | **0** | **1** | **0** | — | **0 / 0** |
| ② `_recheck_systemlog_scan.py` | 2026-11-07 22:20 → 11-08 07:05（in-window 34903 行） | — | **1** | — | **0** | **0 / 0** |

- 唯一 ERROR：`[02:34:53] [M2影子] 卡 DC-20261108-K1-45ca00a9 裁决无效(degenerate_shadow(max|Δw|=0.0e+00))` ⇒ §4 明列**设计态留痕非缺陷**，不计入门控语料。
- 口径② WARNING 43：含 `COPULA-RAMP` 5、C++ 核心未编译回退、`O-35/TOPK-MARGIN` 5 等，均属设计态；`INNER-FAILED/DEGRADED` 0/0。
- 本轮**未**出现 11-07 那种 8512 条 validator ERROR（审计 P3 脏数据夹具）。

## 5 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| guard / keepalive 存活唯一 | 严格 cmdline 过滤（排除探针自身）：`monitor/pl5_guard.py → [3824]`、`monitor/pl5_keepalive.py → [3552]`，各 1 个 | ✅ |
| `_recheck_selfheal_freshness.py` | **exit 2**：两进程仍 2026-10-31 10:24 启动，晚于它改动的 `src/core/monitoring/alert_center.py`、`src/core/utils/logger.py` | ⚠️ **O-62 再现**，唯一破局=外部重启 guard 属红线 ⇒ 不修、待人工授权 |
| defer 日志五字段 | `[00:18:30] blocked=True reason=GATE_BLOCK: 生产就绪门未过 valid_until=… lock_pid=3324 lock_age=932.2s defer_held=5597s` | ✅ 齐 |
| `restart_cap.json` | `restart_day=2026-11-07`、`restart_count=1`、`last_restart_at=2026-11-08T00:21:38`、`corrupt_events=0` ⇒ **23:01 翻转、跨零点未翻**、cap 1/6 | ✅ |
| 计划任务（PowerShell 逐项 -TaskName/-TaskPath） | **7 项**：`PL5_DailyCycle` Disabled/267011（预期）；`PL5_DataQualityGate` 0；`PL5_ObservabilityCenter` 0；`PL5_PreCycleAuditGate` **2**（归因首轮 GATE_BLOCK，真源 `exit.json`）；`PL5_PreLaunch_FreeMemory` 0；`WB_DataCycleSentinel` 0；`WB_WorkflowSnapshot` 0 | ✅ |

## 6 审计门

| 判据 | 实测 | 判定 |
|---|---|---|
| `pre_cycle_audit_exit.json` | `status=finished`、`exit_code=0`（GATE_PASS）、`mode=real`、`updated_at=00:21:27` | ✅ 真源 |
| `results/pre_cycle_audit_20261108.md` | `**放行判定**: GATE_PASS`；`FAIL=0 WARN=1`、`RESULT: 41 PASS / 0 FAIL`、`ALL_SELFCHECK_PASS`；mtime **00:21:23 早于主链 00:21:38** | ✅ |
| `reports/daily/daily_check_2026-11-08.md` | 「过程监控」**✅ pass**；PSI 五位置全 ok（wan .0146 / qian .0148 / bai .0103 / shi .0279 / ge .013）；「数据面体检: severity=ok rows=7771 gaps=0 dup=0 数字越界=0」；Git 节 ⚠️ warn（31 修改 / 21 未跟踪）；Pytest 收集 3120 / 通过 3116 / **失败 0** | ✅ rc=0 且真出数 |
| INCONCLUSIVE / verdict==FAIL | 无 INCONCLUSIVE；FAIL=0（RVR 技术债 1 项白名单不阻塞，已落 DEBT） | ✅ |
| `_recheck_edge_promote_gate.py` | `config edge_promote=False`；剔除 9 条回退污染裁决；有效裁决 1/30 ⇒ `INSUFFICIENT_DATA` | ✅ 影子语料积累期，非缺陷 |
| `config/mechanism_events.json` | 2 条事件 `confidence` **全 suspected**（ME-0001 rule_change / ME-0002 other），**confirmed 事件 0** | ✅ 口径修正：真字段是 `confidence` 非 `status`；`confirmed` 字样仅出现在 schema/discipline 文档串 |

### RVR 闭环（本轮事件，禁当新缺陷）

| 时刻 | 事件 |
|---|---|
| 22:45:45 | `PL5_PreCycleAuditGate` 启动（Result=2 归因首轮） |
| 23:30:32 | pass1 **GATE_BLOCK**：唯一阻塞 `P3/pytest` 失败 3 项（收集 3120 / 通过 3113 / 跳过 4） |
| 23:52–23:57 | 并行会话在工作树修 3 处（见下） |
| 00:21:23–27 | 复跑 **GATE_PASS**（P3 rc=0，收集 3120 / 通过 3116 / 失败 0），锁释放 |
| 00:21:38 | guard 拉起主链 |

三项失败根因与修复合规性（**均非放宽判据**）：

| # | 失败项 | 根因 | 修复（file:line 实测） | 反向/正向用例 |
|---|---|---|---|---|
| 1 | `test_gate_api_surface.py::TestFanInGuard::test_fan_in_not_growing` | 新增调用方直接 import `signal_gate`，扇入 31 > `MAX_FANIN=30`（`test_gate_api_surface.py:137/:588`） | `scripts/short_term_tv_audit.py:51` 改走 `gate_api` facade（注释 :49）；**未改 MAX_FANIN** | 定向复跑 **PASSED** |
| 2 | `test_oc_jailbreak_boundary.py::TestJailbreakBoundary::test_b3_oc_apply_enabled_still_false` | 旧口径「`OC_APPLY_ENABLED` 恒 False」被 11-07 客户令（env 驱动默认开 + `OC_APPLY_ENABLED=0` 熔断）推翻 | `test_oc_jailbreak_boundary.py:37-119` 改锁**新契约**：bool 类型 + 7 关闭串 / 6 开启串 / 缺省 + 熔断牙齿（`blocked_by`、`effective=全局 AND 入参`、零写回）+ 执行层独立硬闸 | ✅ 正反双路 + 反向用例齐 |
| 3 | `test_ssl_migration.py::test_shadow_script_exit0_when_artifact_absent` | 父端 `text=True` 未给 encoding，clean env 剥掉 `PYTHONUTF8` ⇒ cp936 解 UTF-8 中文 JSON，`_readerthread` 静默死亡 ⇒ `stdout=None` ⇒ `.splitlines()` 炸 | `test_ssl_migration.py:217-245`：父端 `encoding="utf-8", errors="strict"`、子端 `PYTHONIOENCODING=utf-8`、**新增 `isinstance(proc.stdout,str)` 正向断言**（不兜底掩盖） | ✅ 契约破损当场可见 |

⛔ 三处均为**工作树未提交改动**（tests/scripts，非生产路径），红线「自动化定时 commit 工作树（唯一例外 §3.6）」⇒ **未入库**，登记建议人工确认；drift 仍 exit 0，下周期生效不受影响。

## 7 修复台账与验证三件套

| 项 | 结果 |
|---|---|
| 生产 .py 编辑 | **0 项**（无备份/编译/ruff 流程触发）；本轮无真缺陷需修复，符合「敌不动我不动」与「未拿影子证明不改预测主链」 |
| A 类入库 | `9d3ef9a`（4 个 `models/*.json`，`commit -F`，**未 push**） |
| `pre_deploy_smoke.py` | **exit 0**，6 组全过（pkl 兼容 / O-30 零影响 / 形态 v2 / 阻尼收缩 / selection_bias / OC 双门） |
| 定向三锁（对齐上轮口径） | `test_o59` + `test_o81` + `test_production_write_isolation.py` ⇒ **72 passed in 5.00s**；另 `test_o125` 等 17 passed |
| 全量 `pytest tests/unit` | `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000` + `--basetemp` %TEMP% 绝对路径 + UTF8 ⇒ **2751 passed / 3 skipped / 287 warnings / EXIT=0**（426.33s） |
| 【O-8 零写入哨兵】 | 硬失败 **0** / 共享写槽追加 3（常驻进程 live 日志）/ 观察 0；`logs/` 近 15min 新增文件均为生产脚本与常驻进程自写，无复检临时文件 |
| 红线 | 未篡改开奖/预测、未删 backups、未 push、未在 21:55 动审计文件、未重启 guard/keepalive/审计 schtasks、未弱化 contract-lock、未自动 commit 工作树 |

## 8 观察项 / 下轮必查（10 条，编号以 MEMORY.md §0/§1 为真源）

| # | 项目 | 本轮实测 | 分级 |
|---|---|---|---|
| ① | **O-132** ΣP 越上界 | **4 连越中断**：11-04 wan .8955 / 11-05 wan .8745+bai .8790 / 11-06 wan .8719+bai .8951 / 11-07 shi .8971 → **11-08 五位 0.8544–0.8692 全 IN**；恒等式仍成立、越界位随 SWB 窗口轮换。根因行号**已漂移**，实测 `enhanced_predictor.py:2595`（定义）/`3365-3368`（调用+快照）/`3457-3464`（减法通道与 O-30 注入）/`3483`，旧台账 `2568/3312-3313/3482` 作废；3 条候选 patch 沿用，`baselines/predict-delta0.json` 仍缺回放+正反用例 | **立项不实施**：判据/展示语义类，不改门限 |
| ② | pvoted | n=**80** / p_fwer=**0.0596**（上轮 79/0.0588），继续出界 | n<100 维持不立项 |
| ③ | O-129 | 已关闭 | 勿再查 |
| ④ | test_o59 六锁 | 定向三锁 **72 passed**，6 锁未回归 | 通过 |
| ⑤ | O-35 margin / 双推理 | C5 期 `2026298`、`n_matched=5/5`、整体 `max|Δp|=0`；本轮最薄 **qian 2.380e-03**（上轮 ge 4.700e-04）；`ge margin(1/2)=0` 为并列位（O-130，非缺陷） | 通过 |
| ⑥ | restart / 计划任务 | 23:01 翻转 cap **1/6**、跨零点未翻；7 项齐（PreCycleAuditGate=2 已归因） | 通过 |
| ⑦ | A 类 commit | 只认 `models/` 显式 JSON，本轮 **`9d3ef9a`** | 通过 |
| ⑧ | Top-8 fused | 本轮 **74 期 / 370 观测、282 命中、p̂=0.762162、z=−1.8196**、平均名次 **5.5351**、MDE80 **0.058259**（连续 2 轮略越 −1.96 后**回落带内**）；反算上轮 277/0.758904/z=−1.9628/5.5342 与前轮 273/0.758333/z=−1.9764/5.5306 **逐位精确复现** ⇒ 口径=固定起点 2026222 累积窗口 | 只登记，禁「命中 X/5」下结论 |
| ⑨ | 信息哨兵 | n=**74**、主臂 LLR **−12.280**（上轮 −12.158 / 11-06 −11.376）无跳变；新增观察 `σ 漂移疑似 ratio=0.6624` 属内置诊断、`alert=false`、`watching=[]` | 只报主臂，不宣称信号 |
| ⑩ | **O-62** | selfheal **exit 2** 再现（guard 3824 / keepalive 3552 仍 10-31 启动、未获人工授权；O-81 锁 6 passed 判据无回归） | 红线不重启，待人工授权 |

⛔ **本轮新归因（禁当新缺陷）**：23:30 GATE_BLOCK（P3 pytest 3 项失败）→ 00:21 GATE_PASS 属 **RVR 闭环正常**；3 处修复均配反向/正向用例、未削判据；三处测试修复未入库属红线约束下的工作树状态；O-132 台账行号漂移已按第二命令更正。
已登记未做（禁当新缺陷）：O-128c `PARKED_FOR_REPLAY` 收敛、O-126d 逐位 None、`ai_instruction_ledger` 三件套、guard 对确定性错误烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启。

## 统计纪律与成本

| 指标 | 值 |
|---|---|
| Top-8 fused | 74 期 / 370 观测 / 282 命中 / p̂ 0.762162 / **z = −1.8196** / 平均名次 **5.5351** / **MDE80 0.058259** |
| O-35 | C5 5/5、`max|Δp| = 0`、最薄 qian 2.380e-03 |
| 真特征工程（`cycle_cost_audit.py --log <path>`） | **1520.0s = 19.0%**（稳态 17–19% 上沿；51 次调用，全量 49 / 命中 2，p50 30.3s） |
| ⛔ 标签纠错 | `FEATURE_ENGINEERING` 7 次 = 5883.5s 实为「训练 6 模型×5 位置」整段，**不得**当特征工程引用 |
| 周期耗时 | **8001s**（7500–9000s 正常带） |

## file:line 实测（第二命令复核）

| 引用 | 内容 |
|---|---|
| `src/core/models/enhanced_predictor.py:2595` | `def _apply_short_window_break_blend(...)`（α_max 默认 0.20） |
| `:3365` / `:3368` | SWB 调用 / `_snap_after_swb = p_final.copy()` |
| `:3457` / `:3464` / `:3483` | 减法通道注释 / O-30 注入调用 / O-30 异常处理注释 |
| `scripts/information_sentinel.py:113` / `:198` / `:279` | `sigma_drift_flag` 定义 / 计算 / 「σ 漂移疑似」打印 |
| `scripts/commit_learning_artifacts.py:51-55` / `:238` | A 类 5 条显式白名单 / `git commit -F` |
| `scripts/short_term_tv_audit.py:49-51` | 扇入守卫注释 + `from src.core.adaptive.gate_api import _load_history` |
| `tests/unit/test_gate_api_surface.py:137` / `:588-589` | `MAX_FANIN = 30` / 扇入断言 |
| `tests/unit/test_oc_jailbreak_boundary.py:37-119` | b3 新契约（ADR-05）+ 正反双路 |
| `tests/unit/test_ssl_migration.py:217-245` | 管道编码契约显式化 + 正向断言 |

---

*报告生成：2026-11-08 06:40｜复检产物仅落 `deliverables/engineering-assurance/` 与 `logs/recheck_2026298_20261108.md`（交付副本）；探针脚本落 `.tmp/`（gitignore），输出走 `%TEMP%`。*
