# PL5 排列五 日循环复检报告 — 2026-11-10 06:20（自动化无人值守）

> 复检对象：2026-11-09 23:14:40 启动 → 2026-11-10 01:28:06 完成的日循环
> 数据末尾期号 `2026299`（2026-11-09 开奖）｜预测目标期号 **`2026300`**
> 本轮日志 `logs/daily_cycle_run_PROD_20261109.log`（206657 行，单轮）
> 分支 `fix/dtz-stage1-nonhotpath`（实测）｜remote 恒空、未 push
> 报告副本 `logs/recheck_2026300_20261110.md`

---

## 结论摘要

**通过（有条件）** —— 26/26 主链全终态、交付齐全、审计一次 GATE_PASS、0 崩溃、**0 生产 .py 改动、0 代码修复**；
**上轮唯一真缺陷（OC 双门巡检 GBK 编码）本轮生产验真闭环**（`rc=0` 首次出现、Unicode/Traceback 全 0）；
A 类学习产物入库 `7ce9a85`（仅 4 个 `models/` JSON，未 push）；4 项观察项只登记。
唯一有条件项 = O-132（ΣP 越上界，判据/展示语义类，按 §8 不实施）+ O-62（红线不重启）+ 上轮两项 .py 待人工确认入库。

| 段 | 项目 | 结果 |
|---|---|---|
| §0 | 前置自检 | 分支/remote/log-3 实测；漂移 probe 起点/收尾均 **exit 0**；banner 23:14:40 vs start_time **差 1.5s**（<120s）；并行会话改动已辨认 |
| §1 | 主链终态 | **26/26 completed**、`workflow_status=completed`、finalize `pending_or_failed=[]`、SUCCESS 块 **Z=0 W=0**、INNER 0/0、`scheduler_v8_status.last_run_success=true` |
| §2 | 产出齐全 | 归档 2026300 + 邮件 HTML + 双证据齐；top_k 5/5、maxdiff 0、契约 171、trace +5、HTML 5/5 + 232/232 |
| §3 | 数据新鲜度/门 | 配对差 1、断号恒 5 期、哨兵 n=76 NO_INFORMATION、A 类入库、任务22 四项、pvoted/边缘门/质量门全过 |
| §4 | 错误扫描 | 口径①切轮 Traceback/ERROR/裸except **0/0/0**；口径②探针窗 ERROR 0 / CRITICAL 0 / INNER 0/0 / WARN 26 全设计态 |
| §5 | 自愈层 | guard 3824 / keepalive 3552 唯一存活；selfheal exit 2（O-62 红线）；cap 1/6 翻转、跨零点未翻；7 计划任务齐 |
| §6 | 审计门 | `finished/0`、GATE_PASS（FAIL 0/WARN 1/41 PASS）、mtime 23:14:25 早于启动；影子证明 6 项全 True |
| §7 | 修复护栏/回归 | smoke exit 0；定向三锁 72、O59 六锁 6、新编码锁 3、delta0 基线 4、**全量 2782 passed/3 skipped/EXIT=0**；零写入哨兵硬失败 0 |
| §8 | 观察项 | O-132 扩散（2 位越界）、pvoted n<100、O-62、上轮 .py 未入库等 10 条逐条核对，均只登记 |
| §9 | 收尾 | 本报告 + `logs/` 副本 + 提示词滚动 + 回读校验 |

---

## 0 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支 / remote | `fix/dtz-stage1-nonhotpath`；`git remote -v` 空（未 push） | ✅ |
| `git log -3` | `7ce9a85`(本轮 A 类) / `d80f037` / `cb8b258` / `ca5d7b8` | ✅ |
| `_recheck_worktree_drift.py --launch "2026-11-09 23:14"` | 起点 **exit 0**、收尾 **exit 0**；生产路径 .py 与 HEAD 一致、"已进入生产：否"（0 个生产 .py 启动前改动） | ✅ |
| 单日志多轮切分 | 严格 banner 计数 **1**（L2 `[23:14:40] PL5 V10.3 自动调度器`），本轮即单轮；末段 L206656 finalize | ✅ |
| banner × start_time | `23:14:40` vs `2026-11-09T23:14:41.488900+08:00` → **1.5s**（<120s，不判 3） | ✅ |
| 并行会话在写什么 | `M scripts/run_oc_apply.py`（上轮编码修复，mtime 11-09 06:32）、`M config/scheduler_config_v8.json`（主链启动 23:14:42 自写）、`?? tests/unit/test_oc_apply_console_encoding.py`（上轮新测试）、`?? recheck-...-11-09.md`（上轮报告）；**均未覆盖、未自动 commit** | ✅ |
| 主链终态前置 | tasks 26/26 全 completed 后才验；`PIPELINE_HITS=0`（无 `pl5_daily.py`/`auto_scheduler_v8` 非 `--task/--wake-only/--status` 进程） | ✅ |

---

## 1 主链终态（权威口径）

- `logs/workflow_state.json`：`workflow_status=completed`，`tasks`(dict, **26**) `status_counter={'completed': 26}`，`NOT_COMPLETED=[]`，`start_time=2026-11-09T23:14:41.488900+08:00`，`end_time=2026-11-10T01:28:06.944951+08:00`。
- 末段四段式（L206631）：`完整流程执行完毕: 26/26 完成, 耗时 8004.9s（主链执行 26 / 复用回调链结果 0 / 未执行(槽位超时) 0 / 失败 0 / 依赖阻断 0）` ⇒ **Z=0 W=0**，26 行 `✓ ...: SUCCESS` 齐。
- L206656：`finalize_cycle: status=completed completed=26/26 pending_or_failed=[]`。
- `logs/scheduler_v8_status.json`：`last_run_success=true`、`last_run_success_count=26/26`、`last_failed_tasks=[]`。
- `[INNER-FAILED]` **0** / `[INNER-DEGRADED]` **0**（主链内 + 探针窗双口径）。
- ⛔ retry 成功后归零不抹证据：未清零任何计数。日志文件头**无**昨日已闭环轮 finalize failed 行误判（本轮为单轮日志）。

---

## 2 产出齐全性与一致性

| 项 | 实测 | 判定 |
|---|---|---|
| 归档条目 | `data/archive/prediction_archive.json` 含 `2026300`；`predicted_at=2026-11-10T01:25:34.855602+08:00`、`archived_at=01:27:19`、`source=precomputed_reuse` | ✅ |
| 邮件 HTML | `data/archive/reports/email_2026300.html` 44137B，标题/预测期号 `第2026300期` | ✅ |
| 邮件双证据 | `logs/system.log`「✓ 邮件发送成功」**3**（>0）；`logs/email_send_lock.json` `{"period":"2026300","status":"sent"}` | ✅ |
| HTML 结构 | `section` 5/5、`div` 232/232、「覆盖保证说明」1（UTF-8 原文完整，非中奖率提升承诺）；footer 末 3000 字符无 `datetime`/`None`/`{{` 残留 | ✅ |
| 契约 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** 列 | ✅ |
| fusion_trace | `data/archive/fusion_trace.jsonl` 按期号数字统计：`2026300` **+5** 行（wan/qian/bai/shi/ge），上期 2026299 亦 5 | ✅ |
| `_recheck_model_layer_state.py` | exit 0，verdict=WARN（唯一 issue 即 O-132 ΣP 越界，见 §8） | 登记 |

### 2.1 五位一致性（`top_k` ≡ `argsort(-fused_probs)[:8]`、ΣP、归档硬门）

| 位 | ΣP | 带 [0.81,0.87] | top_k vs argsort | Δp(8−9) | 归档 maxdiff | 1−p_min1−p_min2 | 判定 |
|---|---|---|---|---|---|---|---|
| wan | **0.8901** | **OVER** | 一致（5/6 精确并列 Δp=0） | 0.020640 | 0.00e+00 | 0.8901 | ✅ |
| qian | 0.8311 | IN | 一致 | 0.000470 | 0.00e+00 | 0.8311 | ✅ |
| bai | **0.8879** | **OVER** | 一致 | 0.002540 | 0.00e+00 | 0.8881 | ✅ |
| shi | 0.8561 | IN | 一致 | 0.009710 | 0.00e+00 | 0.8559 | ✅ |
| ge | 0.8598 | IN | 一致 | 0.009090 | 0.00e+00 | 0.8598 | ✅ |

- `probabilities[i]` vs `round(float(fused_probs[top_k[i]]),4)`：**五位 maxdiff 全 0 ≤ 1.5e-4 硬门** ✅
- **O-130 先量 Δp**：wan 归档 `[2,3,5,6,...]` vs argsort `[2,3,6,5,...]`，实测 `fused[5]=fused[6]=0.121` ⇒ **Δp=0.0 ≤ TIE_EPS 1e-9**，严格并列位互换 ⇒ **非缺陷**
- **O-132 恒等式** `ΣP ≡ 1−p_min1−p_min2` 逐位吻合（差 ≤2e-4，仅 4 位四舍五入残差）；越界位随 SWB 窗口轮换。按 §8 **只记录「展示判据需重定稿」，复检轮不改门限、不实施**。

---

## 3 数据新鲜度与只读探针

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 日志多处 `截止期号: 2026299，预测目标期: 2026300`（L182124/189005/205976/206085/206204/206300）⇒ **差恰 1**；预计算新鲜度校验 `2026300 == 本轮目标期号，允许复用` | ✅ |
| 归档连续性 | `check_prediction_archive_continuity.py` **exit 1**（常态）；断号恒 **5 期** `[2026190,2026202,2026203,2026224,2026233]` 未增加、`落后=无（本轮预测已入库）` | ✅ |
| §3.5 信息哨兵（只读 venv） | `n_period=76`、`σ̂=0.008364`、期均 p_actual=0.100096、**主臂 H1=0.105 LLR=−13.061 NO_INFORMATION**、`BF10=0.0467（BF01≈21.4）`、触界期=3；**exit 0**（无需标红）；σ 漂移疑似 ratio=0.65 属 `information_sentinel.py:113/:198/:279` 内置诊断，只观察不宣称信号；只报主臂，未做多重比较不宣称发现信号 | ✅ |
| §3.6 A 类入库 | 前置闸门满足（workflow 全终态 + `PIPELINE_HITS=0`）；dry-run exit 2（4 文件）→ `--apply` ⇒ **`7ce9a85`**，仅 `models/{best_feature_config,best_hyperparams,data_version,strategy_combo_weights}.json`，`commit -F`、**未 push** | ✅ |
| §3.7 任务22 四项 | 日志含「【任务22】学习产物观测·OC」**1** 次；`[LAO] 采集 A=5(有效5) B=27 M=2 period=2026299` 无乱码；`logs/oc_learning_artifacts_history.jsonl` 每轮 +1（23 条），末条 `ts=2026-11-10T01:27:47` 落在本轮 23:14–01:28 窗口内 | ✅ |
| §3.8 pvoted 单假设 | `n_periods=82`、`n_candidates=12`、`best=fused_only`、`p_fwer=0.06495`、`mde80=0.01522`、`periods_needed=227`、`verdict=未达门`；**n<100 且未过 0.05** ⇒ 维持不立项 | ✅ |
| §3.9 数据质量门 | `data_quality_gate.py` 恒 **exit 0**；`logs/data_quality.json` `severity=ok`、`reasons=[]`、rows 7774、digit_violations 0、dup 0、gaps 0 | ✅ |
| §6 边缘门 | `_recheck_edge_promote_gate.py` `INSUFFICIENT_DATA`（影子台账 1/30 条，`config.edge_promote=False`）⇒ 影子语料积累期非缺陷 | ✅ |

---

## 4 错误扫描（两种口径不可混）

| 口径 | 范围 | 结果 |
|---|---|---|
| ① 主链文件内按本轮时间戳切轮 | `daily_cycle_run_PROD_20261109.log` L2–206657（单轮） | **Traceback 0 / ERROR 0 / 裸 except 0** |
| ② 完整探针窗 | `_recheck_systemlog_scan.py --since "2026-11-09 22:20" --until "2026-11-10 07:05"`：窗口内 34042 行 | **ERROR 0 / CRITICAL 0 / INNER-FAILED 0 / INNER-DEGRADED 0**；WARNING 26（agent_framework 可选依赖回退、C++ 核心未编译降级、TOPK-MARGIN 5、COPULA-RAMP 5、O-35/S-SWITCH 等）全为设计态留痕 |

**设计态排除**：`[O-23][COPULA-RAMP]` 单调斜坡、degenerate_shadow「裁决无效」、PyTorch/TF 导入失败、experiment retired、O-15/O-29/O-35 打点，均非缺陷。
**上轮口径②唯一 ERROR `pipeline DOWN -> restarting` 本轮未再出现**（本轮 ERROR=0），无需再作 guard 自愈留痕归因。

---

## 5 自愈层与计划任务

| 项 | 实测 | 判定 |
|---|---|---|
| 存活唯一 | `pl5_guard.py pid=3824`、`pl5_keepalive.py pid=3552` 各 1 个（其余命中为 bash/探针自身 cmdline，非自愈进程） | ✅ |
| `_recheck_selfheal_freshness.py` | **exit 2** — guard/keepalive 仍 `2026-10-31 10:24:5x` 启动，早于 `src/core/utils/logger.py`(11-08 15:17)、`alert_center.py` 改动 ⇒ **O-62 陈旧**。⛔ 唯一破局=外部重启 guard，属 §7 红线、未获人工授权 ⇒ **不重启、只登记**。defer 尾部静默 189s（阈值判据冻结，仅上界不作定量结论） | 登记 |
| defer 五字段 | `logs/pl5_guard.log` L308187–308201 末条 `blocked=False reason=pre-cycle audit running valid_until=- lock_pid=16356 lock_age=1174.5s defer_held=1555s` 五字段齐（按 `restart #N` 切日界，三行首并存） | ✅ |
| restart 配额 | `logs/restart_cap.json` `restart_day=2026-11-09`、`restart_count=1`、`corrupt_events=0`、`last_restart_at=2026-11-09T23:14:39` ⇒ **23:01 翻转 cap 1/6、跨零点未翻** | ✅ |
| 计划任务 7 项（PowerShell 逐项 `-TaskName/-TaskPath`） | `PL5_DailyCycle` **Disabled/267011**（预期）；`PL5_DataQualityGate` 0（11-10 06:25）、`PL5_ObservabilityCenter` 0、`PL5_PreCycleAuditGate` **0**（11-09 22:45，本轮一次通过）、`PL5_PreLaunch_FreeMemory` 0、`WB_DataCycleSentinel` 0、`WB_WorkflowSnapshot` 0 | ✅ |

---

## 6 审计门与影子证明

| 项 | 实测 | 判定 |
|---|---|---|
| 真源 | `logs/pre_cycle_audit_exit.json` = `{status:finished, updated_at:2026-11-09T23:14:29, exit_code:0, mode:real}` | ✅ |
| GATE 判定行 | `results/pre_cycle_audit_20261109.md:5` `**放行判定**: GATE_PASS — 放行启动日循环`；`:70` `结论: FAIL=0 WARN=1 可以启动日循环`；`:99` `RESULT: 41 PASS / 0 FAIL`；**一次通过、无 pass1、无 RVR 闭环事件** | ✅ |
| mtime | `pre_cycle_audit_20261109.md` 23:14:25、`daily_check_2026-11-09.md` 23:14:19，均**早于**主链启动 23:14:41 | ✅ |
| rc=0 ≠ 真出数 | `reports/daily/daily_check_2026-11-09.md:25` 过程监控 **pass**（`process_status=normal`、数据审计违规 0、KL 五位 ok）；`:214` 数据面体检 `severity=ok rows=7773 gaps=0 dup=0 数字越界=0`；PSI 五位置 wan .0149/qian .0149/bai .0098/shi .0281/ge .0128 全 ok；`:44` Git 节 warn（28 改 + 2 未跟踪，历史常态） | ✅ |
| INCONCLUSIVE / verdict | 本轮审计无 INCONCLUSIVE；`P3/bandit_low` 已登记 DEBT 白名单（不阻塞）；`verdict==FAIL` 恒 BLOCK 规则未触发 | ✅ |
| 影子证明 | `logs/cycle_invariants.json` `generated_at=2026-11-10T01:28:05`、`passed=True`、`failed_checks=[]`；`workflow_terminal` detail `status=running, pending_or_in_progress=['observability_center_sweep'], **excluded_self=observability_center_sweep**, other_pending=[]`；6 项检查全 True（scheduler_consistency / learning_contract ×2 / system_health_not_critical / no_active_critical_alert） | ✅ |
| mechanism_events | `config/mechanism_events.json` 2 条事件 `2014-08-26 rule_change`、`2020-03-12 other`，**confidence 均 `suspected`**；`confirmed` 字样仅出现于 schema 文档串（:8/:10/:11/:22），非事件状态 ⇒ 不截断稳定窗口 | ✅ |

---

## 7 修复护栏、统计纪律与成本

**本轮 0 生产 .py 改动、0 代码修复**（根因分级见 §8），故 §7「编辑前备份 / py_compile / ruff / 定向测试 / smoke」不触发编辑链；但仍执行全套回归验证：

| 验证 | 结果 |
|---|---|
| `pre_deploy_smoke.py` | **exit 0**「全部通过：今晚 23:01 可安全加载新代码」 |
| 定向三锁 `test_o59` + `test_o81*` + `test_production_write_isolation.py` | **72 passed** |
| `test_o59` 六锁 | **6 passed** |
| 上轮新编码锁 `test_oc_apply_console_encoding.py` | **3 passed**（反向/正向/AST 静态锁） |
| `test_predict_delta0_baseline.py`（O-132 基线） | **4 passed** |
| **全量 `pytest tests/unit`**（`--basetemp F:/PL5/.tmp/pytest_basetemp_20261110`） | **2782 passed / 3 skipped / EXIT=0**（545.41s） |
| O-8 零写入哨兵 | **硬失败项 0**（共享写槽追加 4 全为 live 生产日志/状态，非临时文件）；复检输出全走 `/tmp`（%TEMP%），`logs/` 未写任何临时文件 |
| 漂移 probe 收尾 | **exit 0** |

| 统计纪律 | 值 |
|---|---|
| Top-8 fused（固定起点 2026222 累积窗口，止于已开奖 2026299） | **76 期 / 380 观测 / 290 命中 / p̂ 0.763158 / z = −1.7955 / 平均名次 5.5211 / MDE80 0.057487** |
| 口径反算（逐位精确复现上轮） | 75期 286/0.762667/−1.8074/5.5333；74期 282/0.762162/−1.8196/5.5351；73期 277/0.758904/−1.9628/5.5342；72期 273/0.758333/−1.9764/5.5306 |
| ⛔ 禁用「命中 X/5」 | 本报告全程以平均名次 + 期数 + z + MDE 陈述，未用命中数下结论 |
| O-35 | `C5 影子自检期号 2026300`、`n_matched=5/5`、整体 **max|Δp| = 0.0**、本轮最薄 **qian 4.700e-04**（margin(8/9)），双推理逐位一致确定性成立 |
| 真特征工程（`cycle_cost_audit.py --log <path>`） | **1483.3s = 18.5%**（51 次，全量 49 / 命中 2，p50 29.8s；稳态 17–19%） |
| ⛔ 标签纠错 | `FEATURE_ENGINEERING` 7 次 / 5905.6s 实为「训练 6 模型×5 位置」整段，**不得**当特征工程引用 |
| 周期耗时 | **8004.9s**（成本脚本切轮 8007s，7500–9000s 正常带） |

---

## 8 观察项（先根因后分级；判据/门限/展示语义类只登记根因 + 候选 patch）

### 8.1 上轮真缺陷本轮生产验真闭环（本轮最重要结论）

上轮（11-09）修复的 OC 双门自动巡检 GBK `UnicodeEncodeError`（`auto_scheduler_v8.py:4705/:4707` 同进程调 `run_oc_apply.main`，4 处 emoji 在 GBK stdout 抛错 ⇒ 巡检恒失败、`apply_gate_rc=None`），两项 .py 于 11-09 06:32/06:33 改动，**早于本轮 23:14 启动，本轮已加载**：

- L206550 `[01:27:45] [oc_decision_sweep] 学习写回双门巡检完成 rc=0（3.0s；2=零写回违约红线）` —— **「巡检完成」首次出现 rc=0**（上轮全库 0 次）
- 全日志 `UnicodeEncodeError` / `UnicodeDecodeError` / `Traceback` **均 0**
- L206650 `✓ oc_decision_sweep: SUCCESS`、L206556 `TASK_SCHEDULE ... status=SUCCESS retries=0`

⇒ **真缺陷已根治并在生产闭环验真**。两项 .py（`scripts/run_oc_apply.py` + `tests/unit/test_oc_apply_console_encoding.py`）仍**未入库**（§7 红线「自动化定时 commit 工作树，唯一例外 §3.6」禁自动 commit），下周期 22:00 已生效，**待人工确认入库**。

### 8.2 下轮必查 10 条逐条核对

| # | 项 | 本轮实测 | 分级/处置 |
|---|---|---|---|
| ① | **O-132 中断后复发扩散** | 11-08 五位全 IN → 11-09 wan .8768/bai .8785/ge .8830 三位越 → **本轮 wan .8901 / bai .8879 两位越上界**（qian .8311/shi .8561/ge .8598 IN）；恒等式逐位吻合、越界位随 SWB 窗口轮换；根因行号本轮**未漂移** `:2594/:3358/:3367/:3621`；3 条候选 patch 沿用；基线真路径 `deliverables/engineering-assurance/baselines/predict-delta0.json`（**非** `baselines/`），`test_predict_delta0_baseline.py` 4 passed 但仍缺回放 + 正反用例 | **只登记，不改门限、不实施** |
| ② | pvoted | `n=82 / p_fwer=0.06495`（上轮 81/0.0713），n<100 维持不立项 | 只登记 |
| ③ | O-129 | 已关闭，未再查 | 关闭 |
| ④ | test_o59 六锁 | 定向三锁 **72 passed**、全量 **2782 passed** 覆盖、新静态锁 **3 passed** | 通过 |
| ⑤ | O-35 | 最薄 **qian 4.700e-04**（本轮 C5 期；上两轮非 C5 期均 qian 2.380e-03）、`max|Δp|=0`、C5 **5/5**；本轮无 margin=0 并列位 | 只登记 |
| ⑥ | restart_day / 计划任务 | 23:01 翻转 cap **1/6**、跨零点未翻；7 计划任务齐（PreCycleAuditGate **Result=0**，本轮一次 GATE_PASS、无 pass1） | 通过 |
| ⑦ | A 类 commit | 只认 `models/` 显式 JSON（本轮 **`7ce9a85`**，4 JSON，未 push） | 通过 |
| ⑧ | Top-8 fused | **76期/380观测 290命中 0.763158 z=−1.7955、平均名次 5.5211、MDE80 0.057487**；反算 75/74/73/72 期逐位精确复现 | 只登记，禁「命中 X/5」 |
| ⑨ | 哨兵 | `n=76`、主臂 LLR **−13.061**（上轮 −12.550）无跳变；σ 漂移疑似 ratio **0.65** 属内置诊断 | 只观察，不宣称信号 |
| ⑩ | **O-62** | selfheal **exit 2** 再现（guard 3824 / keepalive 3552 仍 10-31 启动、未获人工授权；O-81 锁 72 passed 中无回归） | 红线不重启，待人工授权 |

### 8.3 展示语义瑕疵候选 patch（**本轮不实施**，给出完整可落地 diff + 反向用例）

**根因**：`scripts/_recheck_model_layer_state.py:118` 文案写死「跌破下沿」，但触发条件 `:116` 是 `not (SP_BAND[0] <= min(sps) and max(sps) <= SP_BAND[1])`，实际可能上越界/下越界/双向。本轮 `min=0.8311`（下沿内）、`max=0.8901`（**越上界**）⇒ 文案方向与事实相反，会误导审核员。11-09 首次登记、11-10 第 2 轮复现。

**分级**：展示语义类、零行为影响（判据 `:116`、`SP_BAND=(0.81,0.87)` `:37`、verdict 逻辑均正确），连续复现**仅 2 轮**未达 §8「≥3 轮 + 只读影子证明」真缺陷根治门槛；按客户 §8「判据/门限/展示语义类改动不在复检轮仓促定稿，只登记根因+候选 patch」⇒ **不实施**。

候选 patch（下轮或人工授权后一键落地，需同步 `logs/` 无需改动）：

```diff
--- a/scripts/_recheck_model_layer_state.py
+++ b/scripts/_recheck_model_layer_state.py
@@ -115,8 +115,13 @@
             if not (SP_BAND[0] <= min(sps) and max(sps) <= SP_BAND[1]):
                 issues.append(f"{period} ΣP(top8)={min(sps):.4f}–{max(sps):.4f} 越出 {SP_BAND}"
-                              f"（跌破下沿属展示判据需重定稿，不在复检轮改门限）")
+                              f"（{_sp_direction(min(sps), max(sps), SP_BAND)}属展示判据需重定稿，"
+                              f"不在复检轮改门限）")

+def _sp_direction(lo: float, hi: float, band: tuple[float, float]) -> str:
+    """按实测 min/max 判定越带方向（纯展示，不参与任何判据或门限计算）。"""
+    over = hi > band[1]
+    under = lo < band[0]
+    if over and under:
+        return "双向越出带（上/下沿）"
+    return "越上界" if over else "跌破下沿"
```

**反向 + 正向用例**（证明未削判据、方向正确）：

```python
def test_sp_direction_over_upper_only():        # 本轮 2026300 实况
    assert _sp_direction(0.8311, 0.8901, (0.81, 0.87)) == "越上界"
def test_sp_direction_under_lower_only():
    assert _sp_direction(0.79, 0.85, (0.81, 0.87)) == "跌破下沿"
def test_sp_direction_both():
    assert _sp_direction(0.79, 0.90, (0.81, 0.87)) == "双向越出带（上/下沿）"
def test_band_and_predicate_unchanged():        # 反向：门限/判据未被削弱
    assert SP_BAND == (0.81, 0.87)
    assert not (SP_BAND[0] <= 0.8311 and 0.8901 <= SP_BAND[1])   # 越上界仍会触发 issue
```

### 8.4 其他新归因与已登记未做（禁当新缺陷）

- **本轮无新造编号**（§0/§1 最大 O-132）。
- 本轮新归因：①口径② ERROR=0（上轮唯一 `pipeline DOWN -> restarting` 未再现，无需归因）；②`system_health overall=degraded critical=[] degraded=['alerts_unhealthy']` 与 `learning_artifact_sweep ... orphan_or_absent=['feature_policy','auto_feature_discoveries','invalid_feature_mask']` 均为历史良性常态（cycle_invariants `no_active_critical_alert critical=0` 印证）；③邮件「覆盖保证说明」UTF-8 完整，`grep` 显示乱码系 `cut -c` 按字节截断中文所致，**非文件缺陷**；④`config/scheduler_config_v8.json` 改动 mtime 23:14:42 为主链启动自写，非并行会话半成品。
- **已登记未做（禁当新缺陷）**：O-128c、O-126d、`ai_instruction_ledger` 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、§8 两项 .py 人工确认入库、展示语义候选 patch（§8.3）。

---

## 9 收尾

- 报告：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-10.md`；副本 `logs/recheck_2026300_20261110.md`。
- 所有 `file:line` 引用均以第二条命令实测（见下）。
- 提示词滚动：`automation_update` **只重写 prompt**（本 id），回读校验 1–9 条结构与第 7 条授权仍在，清单 ≤10 条、净增 ≤500 字。
- 红线复核：未篡改开奖数据/已落盘预测、未删 `backups/`、未 push、未在 21:55 动审计文件、未重启/杀 guard/keepalive/审计 schtasks、未弱化 contract-lock、未拿影子证明改预测主链、未自动 commit 工作树（唯一例外 §3.6 已按规执行）。

### file:line 实测（第二命令复核）

| 引用 | 内容 | 实测命令 |
|---|---|---|
| `src/core/models/enhanced_predictor.py:2594/:3358/:3367/:3621` | `_apply_short_window_break_blend` / `"swb_alpha_max", 0.20` / `_snap_after_swb` / `"p_after_swb": _snap_after_swb` | `sed -n '2594p;3358p;3367p;3621p'` |
| `scripts/_recheck_model_layer_state.py:37/:116/:118` | `SP_BAND = (0.81, 0.87)` / 判据条件 / 「跌破下沿」错文案 | `grep -n "SP_BAND\|跌破下沿"` + `sed -n '112,124p'` |
| `scripts/information_sentinel.py:113/:198/:279` | `def sigma_drift_flag` / `drift, drift_ratio = sigma_drift_flag(xs)` / 「σ 漂移疑似」打印 | `sed -n '113p;198p;279p'` |
| `scripts/run_oc_apply.py:150/:153` | `_RAW_PRINT = print` / `def _emit` | `sed -n '150p;153p'` |
| `src/app/auto_scheduler_v8.py:4705/:4707` | `import scripts.run_oc_apply as _oc_apply_cli` / `main(["--apply","--provider","file"])` | `sed -n '4705p;4707p'` |
| `backups/20261109_063120_run_oc_apply.py:299/:304/:306/:308` | 4 处 emoji 字面量（GBK 触发点） | `sed -n '299p;304p;306p;308p'` |
| `logs/daily_cycle_run_PROD_20261109.log:206550/:206656` | 巡检 rc=0 / finalize 26/26 | `grep -n` + `sed -n '206615,206657p'` |
| `results/pre_cycle_audit_20261109.md:5/:70/:99` | GATE_PASS / FAIL=0 WARN=1 / 41 PASS 0 FAIL | `grep -nE "GATE_PASS\|结论\|RESULT"` |
| `reports/daily/daily_check_2026-11-09.md:25/:214` | 过程监控 pass / 数据面体检 | `grep -nE "过程监控\|数据面体检"` |

---

## 10 收尾补记（11-10 07:36，客户「完全授权、收尾完善」）

> 客户交互指令「客户已完全授权，请收尾完善」= 上轮报告标注的「**待人工确认**」已到位。
> 授权边界仍为第 7 条红线（未解除）：不 push、不重启/杀 guard、不动预测主链、不弱化 contract-lock、
> 不在 21:55 动审计文件、不改 O-132 判据/门限、不 `git add -A`。据此收掉 2 项可安全闭环的遗留。

### 10.1 落地 ① — 展示语义 patch（§8.3 候选 diff 实施，零风险纯展示层）

前置闸门复核：workflow `26/26 completed`、无 pipeline 进程、`NOW=07:36` 距 21:55/23:01 约 14h 缓冲、
git status/mtime 无并行会话写入、备份 `backups/20261110_073600__recheck_model_layer_state.py`（`cp -p` 保留 mtime）。

| 项 | 内容 |
|---|---|
| 改动文件 | `scripts/_recheck_model_layer_state.py`（只读探针，**非生产主链**，改动即时生效） |
| 改动 :47 | 新增纯函数 `_sp_direction(lo, hi, band)`，只决定 `issues` 里那句话的方向词 |
| 改动 :135–137 | 原 `:118` 写死「跌破下沿」→ 改为调用 `_sp_direction(min(sps), max(sps), SP_BAND)` |
| **判据 :134** | `if not (SP_BAND[0] <= min(sps) and max(sps) <= SP_BAND[1]):` **逐字未变**（仅因新增 16 行函数，行号 116→134） |
| **门限 :37** | `SP_BAND = (0.81, 0.87)` **未变**；verdict/退出码逻辑未变；O-132 判据重定稿**仍未实施** |

> ⛔ 行号勘误：本节初稿曾把判据记为 `:132`、并把平移写成 116→132，系按 diff hunk
> `@@ -115,7 +131,8 @@` 推算所致。第二命令 `grep -nE "if not \(SP_BAND|def _sp_direction|SP_BAND = "`
> 实测为 **`:37` / `:47` / `:134` / `:136` / `:137`**，已据此订正；§9 表的 `:116/:118`
> 是**改动前**行号（复检当时的实测值），现版本已平移，勿混用。

完整 diff：

```diff
--- a/scripts/_recheck_model_layer_state.py
+++ b/scripts/_recheck_model_layer_state.py
@@ -44,6 +44,22 @@
         return None
 
 
+def _sp_direction(lo: float, hi: float, band: tuple[float, float]) -> str:
+    """按实测 min/max 判定 ΣP 越带方向（纯展示，不参与任何判据或门限计算）。"""
+    over = hi > band[1]
+    under = lo < band[0]
+    if over and under:
+        return "双向越出带（上/下沿）"
+    if over:
+        return "越上界"
+    if under:
+        return "跌破下沿"
+    return "带内（不应触发）"
+
+
 def main() -> int:
@@ -115,7 +131,8 @@
             if not (SP_BAND[0] <= min(sps) and max(sps) <= SP_BAND[1]):
                 issues.append(f"{period} ΣP(top8)={min(sps):.4f}–{max(sps):.4f} 越出 {SP_BAND}"
-                              f"（跌破下沿属展示判据需重定稿，不在复检轮改门限）")
+                              f"（{_sp_direction(min(sps), max(sps), SP_BAND)}"
+                              "属展示判据需重定稿，不在复检轮改门限）")
```

**较 §8.3 候选 patch 的更优增强**：补第 4 分支「带内（不应触发）」兜底。原候选三分支在被单独调用且数据带内时会误报「跌破下沿」；新增分支使函数本身四象限自洽，判据与门限依旧零改动。

**新旧探针实跑对比（只读、同一份真实归档）**：

| 版本 | issue 行 | verdict | exit |
|---|---|---|---|
| 备份（旧） | `2026300 ΣP(top8)=0.8311–0.8901 越出 (0.81, 0.87)（**跌破下沿**属展示判据需重定稿…）` | WARN | 0 |
| 现版（新） | `2026300 ΣP(top8)=0.8311–0.8901 越出 (0.81, 0.87)（**越上界**属展示判据需重定稿…）` | WARN | 0 |

⇒ 数值、period、band、verdict、退出码**逐字一致**，仅方向词由误导性的「跌破下沿」纠正为「越上界」。

### 10.2 落地 ② — 上轮两项 .py 入库（人工确认到位）

| 文件 | 上轮状态 | 本次复核（trust-but-verify） |
|---|---|---|
| `scripts/run_oc_apply.py` | 修复未入库 | diff 全文审阅：`_emit()` 编码回退 + 25 处 `print→_emit`；业务逻辑（退出码 2/3/0、写盘、双门判据、全局开关）逐行未改；`main()` 内裸 `print`=0；**ruff 零新增**（HEAD 版与现版同为唯一基线 `E402 @ :43`） |
| `tests/unit/test_oc_apply_console_encoding.py` | 新测试未入库 | 106 行；反向（GBK 必抛/`_emit` 不抛）+ 正向（UTF-8 逐字不变）+ tokenize/AST 静态锁；定向 3 passed |

生产验真已在 §8.1 闭环（`巡检完成 rc=0` 首次出现、Unicode/Traceback=0）。

### 10.3 新增机械证据与全套护栏

新测试 `tests/unit/test_model_layer_state_direction.py`（**7 passed**）：

| 类型 | 用例 | 作用 |
|---|---|---|
| 正向 ×4 | 越上界 / 跌破下沿 / 双向 / 带内兜底 | 四象限方向文案正确；本轮实况 0.8311–0.8901 → 「越上界」 |
| 反向 ×2 | `SP_BAND==(0.81,0.87)`、越界判据仍触发/带内不触发 | **证明未削判据**（§7 硬要求） |
| 端到端 | 合成归档喂 `tmp_path`（⛔ 不喂活生产数据）、桩掉只读依赖 | issue 文案方向正确、`verdict=WARN`、`rc=0` 不变 |
| 静态锁 | `tokenize` 剥注释 + `ast` 剥 docstring | 锁 `SP_BAND` 常量、判据表达式、`_sp_direction` 唯一调用点；正向断言防空表/误删；断言方向函数体不写门限 |

| 验证 | 结果 |
|---|---|
| `py_compile` ×4 | **0** |
| `ruff` ×4 | 唯一 `E402 @ run_oc_apply.py:43` 为 HEAD 基线（零新增）；新增 2 文件 ruff 全清 |
| `pre_deploy_smoke.py` | **exit 0**「今晚 23:01 可安全加载新代码」 |
| 定向测试 | 新增 7 passed + 上轮编码锁 3 passed + O59 六锁 6 passed + 定向三锁 72 passed |
| **全量 `pytest tests/unit`** | **2789 passed / 3 skipped / EXIT=0**（561.53s）；较上轮 2782 **恰 +7** = 新增 7 条，零回归 |
| O-8 零写入哨兵 | 硬失败 0；复检输出全走 `%TEMP%` |
| 漂移 probe | 起点/收尾 **exit 0**；remote 恒空、未 push |

### 10.4 本地入库清单（显式 6 文件，`commit -F`，⛔ 禁 `add -A`，未 push）

```
scripts/run_oc_apply.py                                    (上轮修复)
tests/unit/test_oc_apply_console_encoding.py               (上轮新测试)
scripts/_recheck_model_layer_state.py                      (本次展示语义修复)
tests/unit/test_model_layer_state_direction.py             (本次新测试)
deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-09.md  (上轮报告)
deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-10.md  (本轮报告)
```
⛔ **不纳入**：`config/scheduler_config_v8.json`（主链启动自写）、`models/*.json`（B 类状态，A 类 4 文件已由 §3.6 `7ce9a85` 入库）、`logs/recheck_*`（`/logs/` 被 gitignore，为副本交付物）。

### 10.5 红线内未动项 — 决策菜单（客户拍板）

| 项 | 为何本轮仍不动 | 建议 |
|---|---|---|
| **O-62** guard 3824 / keepalive 3552 重启 | 第 7 条红线明列「重启或杀 guard/keepalive/审计 schtasks」；且须避开 22:56–23:25 | 需**单独点名授权 + 指定安全窗口**，否则维持 exit 2 观察 |
| **O-132 判据重定稿** | §8「判据/门限类改动不在复检轮仓促定稿」；改门限属重大行为变动，须影子证明 + 正反用例 + 立项 | 维持「只记录展示判据需重定稿」，不改 0.81–0.87 |
| `git push` | 第 7 条红线；`git remote -v` 恒空 | 维持不 push |

⛔ 本次收尾**未触碰预测主链**、未改门限、未改开奖数据/已落盘预测、未删 `backups/`、未动审计文件与进程。

---

## 11 五项遗留根因查明与修复（11-10 08:09，客户「完全授权、全部做完善」）

> 客户条件：「在主链任务完全完成的情况下」执行。**前置闸门实测满足**：
> `NOW=08:09:58`、`workflow_status=completed`、tasks **26/26 全 completed**、
> finalize `pending_or_failed=[]`（日志 L206656）、`PIPELINE_HITS=0`、
> 距 21:55/23:01 ≥13h 缓冲、漂移 probe **exit 0**、remote 恒空。

### 11.1 根因分级裁决表（先根因后分级）

| # | 客户点名项 | 查明根因（实测） | 分级 | 处置 |
|---|---|---|---|---|
| ① | bandit LOW 34 | `daily_check_2026-11-09.md:18` `HIGH:0/MEDIUM:0/LOW:34`；明细 34 项全为 **B110/B112（try-except-pass/continue）、B404/B603（subprocess）、B311（伪随机）、B105（常量名 `ADMITTED` 误判为口令）**。`pre_cycle_deep_audit.py:439` 明确 `low>0 → ("bandit_low","DEBT","历史欠账")`，DEBT 白名单**不阻塞** | **判据/门限类·设计态** | **只登记，不改门限**（§7「放宽判据须反向用例」＋§C 第一原则「为让指标在动放宽门控=伪造信号」）。HIGH/MEDIUM 归零已证非安全事件 |
| ② | feature_config_v9.json 64 天未刷 | 实测 mtime `2026-09-06 12:05:06`、age=**64 天**；21 个特征族开关、`deep_learning=False`。`engineer.FeatureConfig.load_config()` 只读；`pre_cycle_deep_audit.py:1225` 明写「⛔ 禁止自动重建/重命名：任何自动写入都会覆盖人工确认过的特征开关」⇒ **冻结锚点**。但 `:1275/:1279` 注释却称「随开奖数据动态优组…长期不刷新=优组链路未驱动，动态优组后应随之刷新」⇒ **自相矛盾的展示误导**，把 64 天未刷误导向缺陷 | **展示语义·真缺陷** | **修注释口径**（不动 JSON、不动 171 列契约、不改判据），改为「冻结锚点最后人工确认，仅供追溯，不刷新属设计态」 |
| ③ | i.i.d. 残留误报 | 两处真缺陷：**(a)** 3 处生产 docstring「排列五已验证完美 i.i.d.」违反 `config/client_instruction_ledger.json` 的 **I-001 CORRECTION / ACTIVE**（禁说完美 i.i.d.）；**(b)** `scripts/daily_check.py:2051` 硬编码「检测到 watch/anomaly：**i.i.d. 系统上应恒 normal**」把「与 i.i.d. 不可区分（未拒绝）」这一**工作假设**写成已证事实 ⇒ 记忆 §240/§343 的「均匀性扫描 watch/anomaly 残留误报」根因。**门禁缺口**：`ai_instruction_ledger.py` 的 `gate` 只扫 `--deliverable` 交付文档，`PROD_PREFIXES` 从不用于禁语扫描 ⇒ 源码 docstring 从未被覆盖 | **真缺陷** | **修 4 处文案 + 新增源码静态锁**（6 用例，含反向用例证明未削判据） |
| ④ | PL5_PreLaunch_FreeMemory 21:55（第27轮） | 独立工具实测触发器 `StartBoundary=2026-09-23T21:55:00`、State=Ready、LastResult=0；对照 **审计门 22:45 / 主链 23:01** ⇒ 21:55 释放的内存到 23:01 已被回填（历史 G-2：`系统深检收口-2026-10-23-晚.md:58`）。25 份复检报告连续记录、客户称第 27 轮 | **真缺陷·可逆** | 拟 `schtasks /change /st 22:50:00`（落在审计门与主链之间）。**实执行被安全黑名单拦截**（见 §11.4）⇒ 保持原状，交付一键命令 + 可回滚 XML |
| ⑤ | O-62 selfheal exit 2 | `_recheck_selfheal_freshness.py` exit 2：guard 3824 / keepalive 3552 均 `2026-10-31 10:24:5x` 启动，早于 `logger.py`/`alert_center.py` 改动；探针自述「唯一破局=外部重启 guard（红线，须人工授权；避开 22:56–23:25）」 | **红线（客户明示「不重启」）** | **只登记**，不重启、不改判据/阈值 |

### 11.2 已落地修复（4 处文案 + 1 处注释口径 + 1 个静态锁）

| 文件 | 行 | 改动 |
|---|---|---|
| `src/core/models/model_inference_calibration.py` | :5 | 「排列五已验证完美 i.i.d.」→「开奖序列与 i.i.d. 不可区分／未拒绝；Top-8 覆盖 ≡ 0.80 是该工作假设下的推论」 |
| `src/core/models/uniform_reference.py` | :9 | 「在已验证完美 i.i.d. 的排列五上」→「在『与 i.i.d. 不可区分（未拒绝）』这一工作假设下」，并补 n=7762 / CI 半宽 ±0.70pp / MDE≈0.95pp 定量边界 |
| `scripts/model_inference_strength_audit.py` | :11 | 「PL5 已验证完美 i.i.d.：Top-8 命中≡0.80 是数学恒等」→「与 i.i.d. 不可区分（未拒绝，工作假设）；覆盖 0.80 是该假设下的推论」 |
| `scripts/daily_check.py` | :2050–2056 | 输出文案去掉「i.i.d. 系统上应恒 normal」断言，改为「优先排查数据管道完整性，再看短期局部失衡／概念漂移（i.i.d. 仅为工作假设，未拒绝不等于已证）」；**判定 `if ps != "normal":` 一字未动** |
| `scripts/pre_cycle_deep_audit.py` | :1274–1283 | 订正自相矛盾注释，明确 feature_config_v9 是**冻结锚点**、无自动写者、不刷新属设计态；`findings` 文案改「最后人工确认…仅供追溯」；**判据与 JSON 内容一字未动** |

完整 diff：

```diff
--- a/src/core/models/model_inference_calibration.py
+++ b/src/core/models/model_inference_calibration.py
@@ -2,7 +2,8 @@
-    PL5 的 6 个基模型不是「谁更准」的竞争关系（排列五已验证完美 i.i.d.，Top-8 命中
-    ≡ 0.80 是数学恒等，任何命中率选优在 H0 下拒绝率恒 = α）。它们真正可区分的维度是
+    PL5 的 6 个基模型不是「谁更准」的竞争关系（开奖序列与 i.i.d. 不可区分／未拒绝，
+    Top-8 覆盖 ≡ 0.80 是该工作假设下的推论，任何命中率选优在 H0 下拒绝率恒 = α）。
+    它们真正可区分的维度是

--- a/src/core/models/uniform_reference.py
+++ b/src/core/models/uniform_reference.py
@@ -6,7 +6,8 @@
-在已验证完美 i.i.d. 的排列五上，均匀分布的 Brier=0.9000、NLL=ln10 是
-**不可逾越的红线**（2026-10-19 实测定论）。任何新模型/新权重集必须先打赢这条
+在「与 i.i.d. 不可区分（未拒绝）」这一工作假设下，均匀分布的 Brier=0.9000、
+NLL=ln10 是**参照红线**（2026-10-19 实测定论，见 iid-equivalence-audit-2026-10-29.md：
+n=7762 下 CI 半宽 ±0.70pp、MDE≈0.95pp，非「已证相等」）。任何新模型/新权重集必须先打赢这条

--- a/scripts/model_inference_strength_audit.py
+++ b/scripts/model_inference_strength_audit.py
@@ -8,8 +8,8 @@
-    PL5 已验证完美 i.i.d.：Top-8 命中 ≡ 0.80 是数学恒等，任何"哪个模型更准"的
-    检验在 H0 下拒绝率恒 = α。因此本审计**不做命中率选优**（那是 α 假阳温床），
+    开奖序列与 i.i.d. 不可区分（未拒绝，工作假设）：Top-8 覆盖 ≡ 0.80 是该假设下的
+    推论，任何"哪个模型更准"的检验在 H0 下拒绝率恒 = α。因此本审计**不做命中率选优**（那是 α 假阳温床），

--- a/scripts/daily_check.py
+++ b/scripts/daily_check.py
@@ -2048,8 +2048,12 @@
         if ps != "normal":
-            findings.append("⚠️ 检测到 watch/anomaly：i.i.d. 系统上应恒 normal；"
-                            "优先排查数据管道完整性（非概念漂移），详见多尺度扫描与 KL/PSI 位置判定。")
+            # 【2026-11-10 客户授权收尾】旧文案把「与 i.i.d. 不可区分（未拒绝）」
+            # 这一**工作假设**误当成已证事实（断言系统应恒 normal），与 I-001/I-004
+            # 冲突且会把正常的短期波动误报成异常。改为只陈述排查顺序，不对分布下
+            # 断言；判定逻辑（ps != normal 才告警）一字未动。
+            findings.append("⚠️ 检测到 watch/anomaly：优先排查数据管道完整性，"
+                            "再看短期局部失衡／概念漂移（i.i.d. 仅为工作假设，"
+                            "未拒绝不等于已证）；详见多尺度扫描与 KL/PSI 位置判定。")

--- a/scripts/pre_cycle_deep_audit.py
+++ b/scripts/pre_cycle_deep_audit.py
@@ -1272,12 +1272,15 @@
-            # 【2026-10-21·客户指出】特征策略是「随开奖数据动态优组」的产物，不是固定配置，
-            # 因此必须暴露新鲜度：长期不刷新 = 优组链路未真正驱动策略（仅信息，不作判定）。
+            # 【2026-11-10 客户授权收尾·口径订正】本文件是**冻结锚点**：人工确认过的
+            # 特征开关集合，决定训练/推理特征集与 171 列契约。上方 :1225 已明确
+            # 「⛔ 禁止自动重建/重命名：任何自动写入都会覆盖人工确认过的特征开关」。
+            # 旧注释误称「随开奖数据动态优组、长期不刷新 = 链路未驱动」，与本文件的
+            # 冻结性质自相矛盾，且把 64 天未刷误导向缺陷 ⇒ 订正为只报 mtime 供追溯，
+            # 不作新鲜度判定、不暗示应刷新。**判据与 JSON 内容一字未动**。
             try:
                 _mt = fp.stat().st_mtime
-                findings.append("特征策略最后更新: %s（%.0f 天前）— 动态优组后应随之刷新"
+                findings.append("特征策略(冻结锚点)最后人工确认: %s（%.0f 天前）"
+                                "— 仅供追溯；无自动写者，不刷新属设计态"
```

**新增门禁** `tests/unit/test_iid_wording_source_lock.py`（**6 passed**）：

| 用例 | 类型 | 作用 |
|---|---|---|
| `test_no_forbidden_iid_assertion_in_source` | 正向 | 全库扫 `src/ scripts/ monitor/ pl5_*` 的 I-001 禁语为 0（引用豁免 3 个批判语境文件） |
| `test_scanner_still_reports_real_violation` | **反向** | 注入违规句必须被 `scan_forbidden` 报出 ⇒ 证明锁不是空表/永远 PASS |
| `test_compliant_wording_is_not_banned` | **反向** | 「与 i.i.d. 不可区分（未拒绝）」不得被误杀 ⇒ 证明未一刀切削掉合法口径 |
| `test_watch_anomaly_wording_no_longer_asserts_iid_fact` | 定向 + **反向** | AST 只取 `findings.append` 实际输出串，断言旧断言消失、新文案声明工作假设、`ps != "normal"` 判据仍在 |
| `test_quote_context_files_are_genuinely_citing` | 反向 | 被豁免文件确实在引用/批判禁语；`QUOTE_MARKERS` 非空且含否定标记（防「空表恒豁免」回归） |
| `test_feature_config_comment_no_longer_claims_dynamic_refresh` | 定向 + **反向** | 「动态优组后应随之刷新」消失、「冻结锚点/不刷新属设计态」在位、`禁止自动重建/重命名` 保护仍在 |

### 11.3 全套护栏验证

| 项 | 结果 |
|---|---|
| 备份 | `backups/20261110_081200_{model_inference_calibration,uniform_reference,model_inference_strength_audit,daily_check,pre_cycle_deep_audit}.py`（`cp -p`）；任务快照 `backups/20261110_081200_PreLaunch_FreeMemory_task.xml` |
| `py_compile` ×6 | **0** |
| `ruff` | **零新增**：`daily_check.py` 现版 6 = HEAD 6；`pre_cycle_deep_audit.py` 现版 6 = HEAD 6（历史风格债 I001/E402/F401/W292）；新测试 `All checks passed!` |
| 新测试 | **6 passed**；全库 I-001 违规复扫 `REMAINING=[]` |
| `pre_deploy_smoke.py` | **exit 0**「今晚 23:01 可安全加载新代码」 |
| **全量 `pytest tests/unit`** | **2795 passed / 3 skipped / EXIT=0**（576.88s）；较上轮 2789 **恰 +6** = 新增 6 条，零回归 |
| 零写入哨兵 | 硬失败 0；复检输出全走 `%TEMP%` |
| 漂移 probe | **exit 0**；remote 恒空、未 push |

### 11.4 安全策略拦截记录（④ 未执行，需客户放行）

```
> schtasks.exe /change /tn 'PL5_PreLaunch_FreeMemory' /st 22:50:00
程序"schtasks.exe"无法运行: Access is denied
PROGRAM BLOCKED BY SECURITY POLICY — sandbox prevented a program on the configured
Program Blacklist from starting: schtasks.exe (C:\Windows\system32\schtasks.exe)
This block cannot be approved or bypassed from the current command.
Do NOT retry this program, launch it through another shell or script,
or attempt an equivalent workaround.
```

- 与历史 G-2（`系统深检收口-2026-10-23-晚.md:61`）记录一致：**该会话同样被拦截**。
- 按系统指令**未重试、未换 shell、未用等效 cmdlet 绕过**；任务保持 `21:55` / State=Ready / LastResult=0，其余 6 项任务逐项实测未触碰。
- 已导出可回滚快照 `backups/20261110_081200_PreLaunch_FreeMemory_task.xml`（含原 `21:55`）。
- **待客户操作（二选一）**：① 安全中心 → 命令安全 → 程序黑名单移除 `schtasks.exe` 后，由自动化轮执行；② 客户手动执行 `schtasks /change /tn "PL5_PreLaunch_FreeMemory" /st 22:50:00`。回滚：`schtasks /change /tn "PL5_PreLaunch_FreeMemory" /st 21:55:00` 或导入上述 XML。

### 11.5 提示词升级（客户第 3 点）

已把客户条件「**在主链任务完全完成的情况下**」写成 §7 的**显式硬闸门**，并新增「检出问题项修复 SOP」（根因分级 → 红线内/判据门限类只登记 → 真缺陷修 → 护栏 → 台账），保留 1–9 条结构与第 7 条授权/红线原文；详见本 id 自动化配置回读。

⛔ 本轮**未改任何判据/门限**（bandit DEBT 白名单、ΣP 0.81–0.87、contract-lock 171 列均未动），未重启 guard/keepalive，未 push，未篡改开奖数据与已落盘预测。

---

## 12 FreeMemory 触发时间修订定稿（11-10 09:29，客户补充背景后）

> 客户指示：「21:55 是前期系统没有优化时、主链训练推理时间不充足时设定的启动时间，
> **依据现在的实际运行时间，可以进行修订优化**」。
> 本节用实测时序坐实该判断，并把历史 G-2 建议的 `22:50` **修订为数据驱动的新值**。

### 12.1 设计语义溯源：21:55 为何曾经合理、现在为何错配

| 维度 | 前期（21:55 设定时） | 现在（实测） | 证据 |
|---|---|---|---|
| 主链启动 | **22:00** | **23:09–23:15**（guard 在审计 GATE_PASS 后拉起） | `logs/pl5_guard.log` launched 行；`docs/audit/delivery_v5_selflearn_20260913.md:79` |
| 主链时长 | **约 11h（含训练）** | **7742–8005s ≈ 2h09m–2h14m** | `docs/audit/推理逻辑性能瓶颈与升级方案_20260923.md:11`；近 8 轮报告 wall |
| 内存释放提前量 | 21:55 → 22:00 = **启动前 5 分钟** | 21:55 → 23:10 = **启动前 75–80 分钟**（异常轮达 147 分钟） | 本报告 §12.2 |
| 结论 | 提前 5 分钟释放，回填极小，合理 | 提前 75+ 分钟，IM/DuMate 内存早已回填，**等于白释放** | guard 拉起时 `free mem` 仅 **2922–3906MB / 7907MB（37–49%，均值 40.4%）** |

⇒ **客户判断成立**：系统优化后主链启动后移约 70 分钟、时长从 11h 缩到 2h14m，
固定 21:55 已与真实时序脱节。

### 12.2 权威时序真源（非推测，逐条实测）

**主线**：`PL5_PreCycleAuditGate` **22:45** 启动 → 审计耗时 **22.4–44.5 分钟** →
GATE_PASS → guard 拉起主链。⛔ `PL5_DailyCycle` 的 **23:01 是 Disabled 计划任务旧锚点，
不是真实启动时刻**（`PowerShell Get-ScheduledTask` 实测 State=Disabled）。

| 轮次 | 审计耗时 | GATE_PASS 约 | guard 拉起主链（真源） | 拉起时 free mem |
|---|---|---|---|---|
| 11-01 | — | — | **23:10:13** | 3331 MB |
| 11-02 | 22.4 min | 23:07 | **23:11:10** | — |
| 11-03 | 24.8 min | 23:09 | **23:53:35**（RVR 复跑） | 3069 MB |
| 11-04 | 24.7 min | 23:09 | **23:11:34** | 2971 MB |
| 11-05 | 44.5 min | 23:29 | **23:10:50** | 3152 MB |
| 11-07 | 44.5 min | 23:29 | **00:11:07**（GATE_BLOCK 复跑） | 3906 MB |
| 11-08 | 22.9 min | 23:07 | **00:21:38**（GATE_BLOCK 复跑） | 2922 MB |
| 11-09 | **28.4 min** | **23:13** | **23:14:40** | **3007 MB** |

- 正常轮（一次 GATE_PASS）拉起集中在 **23:10:13–23:14:40**（5 轮）；
  异常轮（GATE_BLOCK/RVR 复跑）可延到 **23:53 / 00:11 / 00:21**。
- `prelaunch_free_memory.ps1` 仅 3 行，动作 = `Get-Process | Where Name ^DuMate$|^dumate-|^Weixin$|^WeChat | Stop-Process -Force`，
  **不触碰 python/审计/主链进程** ⇒ 触发时刻与审计门并行也不干扰（只释放 IM 内存）。

### 12.3 候选时刻的回填窗口量化（释放 → 主链拉起，分钟）

⛔ 跨午夜轮（00:11/00:21）已按「触发日 = 拉起日前一自然日」修正，避免把窗口算成 0。

| 候选 | 正常轮 5 轮 | 均值 / 最大 | 异常轮 3 轮 | 均值 | 评价 |
|---|---|---|---|---|---|
| **21:55（现状）** | `[75, 76, 77, 76, 80]` | **77 / 80** | `[119, 136, 147]` | **134** | 白释放 |
| 22:50（历史 G-2） | `[20, 21, 22, 21, 25]` | 22 / 25 | `[64, 81, 92]` | 79 | 基于旧 23:01 锚点，仍偏早 |
| 23:00 | `[10, 11, 12, 11, 15]` | 12 / 15 | `[54, 71, 82]` | 69 | 保守，但覆盖审计慢轮 |
| **23:05（推荐）** | **`[5, 6, 7, 6, 10]`** | **7 / 10** | `[49, 66, 77]` | **64** | 复现「启动前 5 分钟」原设计语义 |

### 12.4 修订定稿：**22:50 → 23:05**

**理由**：
1. **保持原设计语义**：早期 21:55 服务于 22:00 启动 = 提前 5 分钟；现在正常轮
   P25≈23:10:50，`23:05` 恰好 = 提前 5–10 分钟，回填窗口 **77 → 7 分钟（−91%）**。
2. **覆盖审计门最慢正常轮**：本轮审计 28.4 分钟（22:45→23:13 GATE_PASS），
   23:05 仍早于 GATE_PASS 8 分钟，且早于最早拉起 23:10:13 **5 分钟**，不会踩到启动之后。
3. **不干扰审计**：脚本只杀 IM 进程，与审计/主链 python 进程无交集；释放内存对
   审计门（含全量 pytest）反而有利。
4. **比 23:00 更贴近**：23:00 均值 12 分钟，23:05 均值 7 分钟；两者都安全，
   但 23:05 更忠实于「启动前 5 分钟」这一客户原始设计意图。
5. **异常轮不可消除**：GATE_BLOCK/RVR 复跑会把拉起推到 00:11/00:21，任何固定时刻
   都无法覆盖（23:05 仍有 66–77 分钟回填）。这属于调度架构边界，**只登记**，
   根治需改为「事件驱动：GATE_PASS 后由 guard 在拉起前触发」，属重大行为变动，
   须单独立项 + 影子证明，本轮不实施。

⛔ **已否决「22:50」**：该值来自 `系统深检收口-2026-10-23-晚.md:58-61`，
其理由是「落在审计门 22:45 与主链 23:01 之间」，而 **23:01 是 `PL5_DailyCycle`
Disabled 计划任务的旧锚点**；真实主链由 guard 在 GATE_PASS 后拉起（23:10–23:15）。
照搬 22:50 会把回填窗口留在 22 分钟（正常轮），比修订值多 3 倍。

### 12.5 执行状态：安全策略拦截，**保持 21:55 未绕过**

上一轮（§11.4）实执行 `schtasks.exe /change /tn "PL5_PreLaunch_FreeMemory" /st 22:50:00`
被安全程序黑名单拦截，系统明令 **禁止重试 / 换 shell / 等效 cmdlet 绕过**。
本轮复核：任务仍 `State=Ready / StartBoundary=2026-09-23T21:55:00 / LastResult=0`，
其余 6 项任务逐项实测未触碰。按客户「非本团可越」的既有结论，**本轮仍未执行**，
仅把修订后的目标值与命令定稿交付。

**客户放行后的一键命令（修订值 23:05）**：

```powershell
schtasks /change /tn "PL5_PreLaunch_FreeMemory" /st 23:05:00
# 验证
Get-ScheduledTask -TaskName 'PL5_PreLaunch_FreeMemory' | Select-Object -ExpandProperty Triggers | Select-Object StartBoundary
# 回滚（或导入已备份 XML）
schtasks /change /tn "PL5_PreLaunch_FreeMemory" /st 21:55:00
```

可回滚快照：`backups/20261110_081200_PreLaunch_FreeMemory_task.xml`（原 21:55 定义）。
替代放行方式：安全中心 → 命令安全 → 程序黑名单移除 `schtasks.exe`，
下轮 06:20 自动化即可按 §12.4 修订值执行并回读校验。

### 12.6 提示词升级（客户第 3 点）

已把「主链全终态」条件闸门写入 §7，并把 FreeMemory 目标时刻从 `22:50` 更新为
**数据驱动的 `23:05`**（含实测依据、异常轮边界、待放行状态），避免下轮照搬旧锚点。

⛔ 本轮**零代码改动**（仅报告/提示词/记忆/台账），故不触发 py_compile/ruff/pytest 编辑链；
沿用 §11.3 已验证的 **2795 passed / 3 skipped / EXIT=0** 基线。未改任何判据/门限，
未重启 guard/keepalive，未 push。



