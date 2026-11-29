# PL5 日循环复检报告 — 2026-10-26（数据末尾 2026284 / 预测目标 2026285）

> 复检时点：2026-10-26 07:20–07:35（本机本地时间）
> 主链日志：`logs/daily_cycle_run_PROD_20261025.log`（49.4MB，末次写 10-26 06:37:32）
> 本轮切分：最后一个调度器 banner `[23:56:39]`（行 297854）⇄ `workflow_state.start_time=2026-10-25T23:56:40`，**Δ=1s**（O-96 交叉校验通过）
> 结论：**🟢 通过** —— 26/26 全绿，无独立新故障，无自动修复需求

---

## 0. 前置自检（防漂移断言）

| 项 | 实测 | 判定 |
|---|---|---|
| 仓库 / 分支 | `F:/PL5` / `fix/dtz-stage1-nonhotpath`（**实测，非 master**） | ✅ |
| remote | 空（`git remote -v` 无输出） | ✅ 无 push 面 |
| `git log -3` | `77251ec` → `1b433dc` → `792b387` | ✅ |
| `_recheck_worktree_drift.py --launch "2026-10-25 23:56"` | **exit 0**；已跟踪改动 28（生产路径 .py **0**）；未跟踪 14；启动前已改动生产 .py **0** | ✅ **无漂移** |
| `git status --porcelain` 总数 | 42（= 已改 28 + 未跟踪 14） | 记录 |

> 判定含义：本轮生产跑的就是 HEAD 的 .py，缺陷按 **HEAD 代码**查。

---

## 1. 主链结束状态（四段式）

| 指标 | 实测 | 判定 |
|---|---|---|
| `workflow_state.tasks` 长度 | **26**（现测） | 记录 |
| 终态分布 | **25 completed + 1 pending**（`self_evolve`） | ⚠️ 见下 O-109 |
| 日志四段式 | 执行 **X=26** / 复用 **Y=0**（`↷` 0 条）/ 槽位超时 **Z=0** / 失败 **W=0**（`✗` 0 条） | ✅ |
| `scheduler_v8_status` | `last_run_total=26` / `success_count=26` / `failed=[]` / `timeout=[]` / `blocked=[]` / `last_run_success=True` | ✅ 一致 |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| `Traceback` | **0** | ✅ |
| 本轮 ERROR | **1** 条（= `[M2影子] 卡 DC-20261026-K1-a5dd7942 裁决无效(degenerate_shadow(max\|Δw\|=0.0e+00))`） | ⚠️ 属 **O-101 诚实标记**，非独立故障 |
| 本轮 WARNING | 2353 | 记录 |
| `restart_cap.json` | `{restart_day: 2026-10-25, restart_count: **2**, last_restart_at: 23:56:38}` | ✅ **2/6 未打满** |
| 主链进程 | 无（`find_pipeline_pid` 双签名均未命中） | ✅ 已终态 |

> **⛔ 次生爆炸半径核查：未触发。** 上轮（10-25）78 条 ERROR 中 77 条为 `restart cap` 族；本轮 cap 仅 2/6 ⇒ **0 条 cap 族**。
> 主链首拉：22:00 计划任务 `PL5_DailyCycle` 仍 Disabled（B2-1.1 既定），**23:56:38 由 guard 自拉**（restart #2），非人工。

### ⚠️ O-109（新·登记）`workflow_state` 与调度器状态不一致

| 证据 | 内容 |
|---|---|
| `logs/workflow_state.json` | `tasks['self_evolve'] = {"status":"pending","start_time":null,"end_time":null,"result":null,"error":null,"retry_count":0,"last_executed_time":null,"is_missed":false}`（全空） |
| 主链日志 | `[01:55:36] [OPERATION_SUCCESS] TASK_SCHEDULE … {'task':'self_evolve','status':'SUCCESS','retries':0}` |
| `scheduler_v8_status` | `last_self_evolve = 2026-10-26T01:55:35.984184+08:00` |
| 四段式 | `✓ self_evolve: SUCCESS` |

⇒ 任务**真实执行且成功**，但 workflow_state 槽位被复位后未回写。
**非生产缺陷**（调度器终态绿），但 §1「以 workflow_state status=completed 为权威」的口径在此出现歧义。
**处置：§8 判据/可观测性类改动不在复检轮仓促定稿** ⇒ 只登记根因待立项（memory §K 已记 T03「invariants 半边未做」，疑为同源）。

---

## 2. 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| `prediction_archive.json["2026285"]` | 存在，`predicted_at=2026-10-26T06:13:50`，台账 211 条（2026070–2026285） | ✅ |
| `data/archive/reports/email_2026285.html` | 35,212 B，06:13 | ✅ |
| 配对串 | `[预测预生成]/[最终预测]/[final_prediction_verification]/[pre_sale预测]` 四处均 **「截止期号: 2026284，预测目标期: 2026285，特征: 171个」** | ✅ 差恰 1 |
| 契约真源 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** | ✅ |
| `email_send_time` | `config/scheduler_config_v8.json` = **21:16** | ✅（勿再"修"） |

### 2.1 top_k / ΣP 逐位置

| 位 | top_k（归档） | argsort(-fused_probs)[:8] | 一致 | ΣP(8) | ΣP(10) | maxdiff* |
|---|---|---|---|---|---|---|
| wan | 4,2,6,3,8,0,9,5 | 同 | ✅ | 0.8227 | 1.000000 | 1.0e-04 |
| qian | 7,8,0,4,1,9,6,5 | 同 | ✅ | 0.8447 | 1.000010 | 0.0e+00 |
| bai | 8,4,3,7,6,1,5,9 | 同 | ✅ | 0.8540 | 1.000000 | 0.0e+00 |
| shi | 4,8,5,0,2,6,**3,1** | 4,8,5,0,2,6,**1,3** | ⚠️ 并列互换 | 0.8338 | 1.000000 | 0.0e+00 |
| ge | 2,3,1,4,8,5,6,9 | 同 | ✅ | 0.8240 | 1.000000 | 0.0e+00 |

\* 正确比对式 = `probabilities[i] vs round(fused_probs[top_k[i]],4)`，硬门 **1.5e-4** ⇒ 最大 1.0e-04 ✅

> **shi 位说明（非缺陷）**：`fused_probs[1]=0.08751` 与 `fused_probs[3]=0.08751` 在归档 5 位精度下**完全并列**，归档顺序（3,1）与 `np.argsort(stable)`（1,3）不同源于全精度微差。**ΣP 完全相同、集合完全相同**。
> **ΣP 区间 0.8227–0.8540**，全部落在 **0.81–0.87** ✅；较上轮（0.8115–0.8191）整体上移，**已脱离 0.81 下沿**，无需「展示判据重定稿」。

### 2.2 邮件双证据（⛔ 不可单看四段式）

| 证据 | 实测 |
|---|---|
| `grep -c "邮件发送成功"`（本轮范围） | **2 行 = 1 次** ✅ |
| `logs/email_send_lock.json` | `{"period":"2026285","ts":1792966430.047473,"status":"sent"}` ✅ |
| 覆盖保证说明 | 在：`<div …>覆盖保证说明（非中奖率提升承诺）</div>`，含 **80%**（=8/10）、**32.77%**（五位全中）、**「与模型/算法无关」** ✅ |
| HTML 破版检查 | `section 5/5`、`div 157/157`、`table/tr/td 0/0` 全部平衡 ✅ |

### 2.3 N-1 校准层落点

`scripts/_recheck_model_layer_state.py` → **exit 0（OK）**

| 项 | 值 |
|---|---|
| `fusion_trace` 启用后行 / 带 `calib` 行 | 10 / 10 |
| `raw_model_scores` 检查行 / 带 `calib` | 50 / 10 |
| `mean_max_p_itransformer` | **0.2906**（原始应 ≈0.30，<0.20 才算 F-1 复发） ✅ |
| `calib` 内容 | `{"itransformer": {"strategy":"shrink","param":0.95}}` 五位置一致 ✅ |

### 2.4 ΣP 越界自查（§2.1）

| 项 | 本轮 | 上轮（10-25） |
|---|---|---|
| `data/archive/fusion_trace.jsonl` 每期行数 | **5**（2026283/84/85 各 5 行，共 30 行） ✅ | 5 |
| `mix_weights` | **fused 0.35 / voted 0.65 / consistency 0.0** ⚠️ | 0.65 / 0.25 / 0.0 |
| N-2 校准后 ΣP 预期 | 0.82–0.83 | — |

> **⛔ 行为变动记录（非缺陷，须立项观察）**：融合主导权由 `fused` 反转到 `voted`（0.65→0.35 / 0.25→0.65）。与日志 `[O-35][S-SWITCH] 策略权重切换 … new=[0.24,0.08,0.08,0.18,0.22,0.2]` 同期发生，属策略驱动预测的自学习产物。**ΣP 随之从 0.81 档上移到 0.82–0.85 档**，方向一致、无越界。不在复检轮内回改。

### 2.5 O-103 复现检查

邮件 HTML 中 `1xx%` 类数值：**仅 `100%` 出现 9 次**，无 112% / 102%。
⇒ **O-103 连续 3 轮未复现**（覆盖展示正常）。

---

## 3. 数据新鲜度

`scripts/check_prediction_archive_continuity.py` → **exit 1（常态）**

| 判据 | 实测 |
|---|---|
| 台账期号范围 | 2026070–2026285（211 条） |
| 开奖末行 / 台账最新预测 | **2026284 / 2026285**（差 1） ✅ |
| 断号 | **5 期：2026190 / 2026202 / 2026203 / 2026224 / 2026233**（未增加） ✅ |
| 落后 | **无**（本轮预测已入库） ✅ |

---

## 3.5 信息哨兵（只读）

`scripts/information_sentinel.py` → **exit 0（无信号，不告警）**

| 指标 | 本轮 | 上轮（10-25） |
|---|---|---|
| n_period | **61** | 60 |
| σ̂ | **0.008820** | 0.008894 |
| LLR(μ1=.110) | **−35.999** | −34.750 |
| verdict | **NO_INFORMATION** | NO_INFORMATION |
| BF01（τ=0.02） | **≈18.6** | ≈18.3 |
| watching_positions | **[]**（上轮 `ge`） | ge |
| `sigma_drift_suspected` | **False**（ratio 0.7348） | — |

> LLR 继续下行（−34.750 → −35.999），BF01 微升 ⇒ 证据继续朝「无信息」一侧累积。
> ⛔ 单侧未做多重比较，**不得宣称发现信号**。

---

## 3.6 A 类学习产物自动入库（唯一被授权的自动 commit）

`scripts/commit_learning_artifacts.py --apply` → **exit 0**

**已提交 `b370fb2` `chore(models): 学习产物自动入库 2026284`**（4 文件，**未 push**）：

| 文件 | 变更摘要 |
|---|---|
| `models/best_feature_config.json` | `last_updated` 2026-10-25T02:03:01 → 2026-10-26T01:55:37 |
| `models/best_hyperparams.json` | `best_cv_score` 0.10300842 → **0.10232078** |
| `models/data_version.json` | `record_count` 7758→**7759**；`latest_period` 2026283→2026284；`data_hash` 7666a2c9→789aaa8e |
| `models/strategy_combo_weights.json` | keys=6；top3 `rfe_features:0.4030 / default:0.1694 / stacking_dominant:0.1198` |

> 硬边界校验：`git show --stat b370fb2` 仅 4 个白名单路径，无越界、无 push ✅
> **非 A 类改动一律不提交**，见 §0 的 42 项工作树条目。

---

## 3.7 任务 22 观测（`learning_artifact_sweep`，主链内只读）

**一行摘要：`exit=0 / A=5 B=27 M=2 / STABLE / w_L1=0.00066 / sum_p2=0.104175 / landable_any=False`**

| 必查项 | 实测 | 判定 |
|---|---|---|
| ① 日志含「【任务22】学习产物观测」且 `[LAO]` 中文无乱码 | `[06:37:27] 【任务22】学习产物观测·OC (learning_artifact_sweep)`；`[LAO] 采集 A=5(有效 5) B=27 M=2  period=2026284`（中文正常） | ✅ |
| ② `tasks['learning_artifact_sweep'].result.exit_code` | **0** | ✅ |
| ③ `oc_learning_artifacts_history.jsonl` 每轮 +1 | 9 行，末 3 行 period = 2026282 / 2026283 / **2026284** | ✅ +1 |
| ④ `oc_learning_artifacts.json:generated_at` 落本轮窗口 | **2026-10-26T06:37:27** | ✅ |
| ⛔⛔ `writeback.landable_any` | **False**（`models/observability_center_state.json:/learning_artifacts/writeback/landable_any`） | ✅ 结构性零落地 |

收敛指标（**只判稳定，不判好坏**）：`n_series=9`、`w_l1_streak_over_cap=0`、`sum_p2_streak_rising=0`、`brier_rollsd=1.9e-05`、`keys_churn_last=[]`、`signals=[]`。
质量面：`n_period=61` `Brier=0.090336`（Δ vs 均匀 +0.000336）`ECE=0.097499` `SPRT=NO_INFORMATION(LLR −35.999)` `校准=INSUFFICIENT_PERIODS`（需 100 期）。

### ✅ O-106② 已闭环（本轮关闭）

`models/observability_center_state.json` `built_at=2026-10-26T07:05:01`（mtime 07:05），由新计划任务 **`PL5_ObservabilityCenter`（07:05，Result=0）** 刷新。
⇒ §3.7 判据真源**已恢复新鲜**（上轮：5 天未刷新 / built_at 10-20 17:50 / period 2026278）。
⚠️ 遗留小项：新产出 `period=None`（未带期号），下轮观察是否影响收敛序列。

---

## 3.8 待决策项开闸判据（全部未达门）

| 项 | 判据 | 本轮实测 | 结论 |
|---|---|---|---|
| ② O-99 归一化 | 连续 ≥100 期里 `consistency>0` 期数 ≥30 | 本轮 `mix_weights.consistency=0.0` ⇒ 不计数 | 累计仍 **1/30** ⇒ **不做** |
| ③ 写回通道 | `enabled_actuators=[]` / `env_switch=0` / `apply_enabled=False` | `models/observability_center_state.json:480 enabled_actuators=[]`；`src/core/observability/oc_control.py:140 OC_APPLY_ENABLED = False` | **保持关闭**，一格未动 |
| ④ itransformer | 配对差 + 置换 p | 沿用 10-25（配对差 −0.000228，p=0.0934） | **不做** |
| ⑤ λ 收缩 | n_period ≥ 100 | **61** | **不做** |
| ⑥ 特征工程缓存 | 满收益需 4.06GB 常驻 / 本机 7907MB | 不变 | **不做** |
| N-3 `p_voted` | `p_fwer<0.05` 且 n≥100 且样本外复现 | `n=69`、`p_fwer=0.0722`、`MDE80=0.017103 > 观测 0.009803`、需 **≈211 期** | **未达门，保留观察** |

> ⛔ 未引用「单检验 p=0.048」（那是 12 候选取最小的产物）。

---

## 3.9 数据面体检（只读，恒 exit 0）

`scripts/data_quality_gate.py` → exit 0；`logs/data_quality.json`：

`rows **7759**（+2） / gaps **0** / dup **0** / 数字越界 **0** / 缺失率 **0.0000%** / stale_days **1** / severity **ok**` ✅

> 本轮 JSON 由复检轮 07:22:58 刷新；计划任务 `PL5_DataQualityGate` 06:25:25 Result=0 亦已执行（冗余通道生效）。
> `outlier_rows=193` 属「仅提示」，不计 severity。

---

## 4. 错误扫描（⛔ 两种口径不可混用）

| 口径 | ERROR | WARNING | CRITICAL | Traceback | INNER-FAILED | INNER-DEGRADED |
|---|---|---|---|---|---|---|
| ① 本轮主链文件内（行 ≥297854） | **1** | 2353 | 0 | 0 | 0 | 0 |
| ② 完整探针窗 22:20–07:05（`_recheck_systemlog_scan.py`，37882/61127 行在窗） | **1** | 2371 | 0 | — | 0 | 0 |
| O-86 差距 | 0 | **+18** | 0 | — | — | — |

**ERROR 归类（本轮 1/1）**：
- `[06:37:26] [M2影子] 卡 DC-20261026-K1-a5dd7942 裁决无效(degenerate_shadow(max|Δw|=0.0e+00)): ⇒ 本条裁决标记 invalid, 不计入门控语料`
  → **O-101 诚实标记**（影子臂≡基线），已按设计剔除，**非独立故障**。
- **`restart cap` 族：0 条**（上轮 77 条）✅

> O-86「主链漏接 3 组 logger」本轮差距仅 WARNING +18，远小于上轮（15 vs 27），主链覆盖已接近完整。

---

## 5. 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| `pl5_guard.py` | pid **20604**，启动 2026-10-25 18:19:06，唯一 | ✅ |
| `pl5_keepalive.py` | pid **4848**，启动 2026-10-08 14:18:07，唯一 | ✅ |
| `cycle_sentinel` | 0 常驻实例（设计） | ✅ |
| `_recheck_selfheal_freshness.py` | **exit 0**「新鲜（所有常驻进程均晚于 monitor/*.py）」；defer 尾部静默 250s（上界） | ✅ |
| `restart_cap` | **2 / 6**（2026-10-25 当日） | ✅ 未打满 |
| guard 当前 tick | `keep-alive alive` + `today's cycle already succeeded -> skip restart` | ✅ |
| 计划任务（`PL5_*` + `WB_*`） | **6 项全在** | ✅ |

| 计划任务 | State | 末次运行 | Result |
|---|---|---|---|
| `PL5_DailyCycle` | **Disabled**（B2-1.1 既定） | 1999/11/30 | 267011 |
| `PL5_DataQualityGate` | Ready | 2026/10/26 06:25:25 | **0** |
| `PL5_ObservabilityCenter` | Ready | 2026/10/26 07:05:05 | **0** |
| `PL5_PreCycleAuditGate` | Ready | 2026/10/25 22:45:45 | **2** ⚠️ |
| `PL5_PreLaunch_FreeMemory` | Ready | 2026/10/25 21:55:55 | **0** |
| `WB_DataCycleSentinel` | Ready | 2026/10/26 07:24:24 | **0** |
| `WB_WorkflowSnapshot` | Ready | 2026/10/25 21:50:50 | **0** |

> ⛔ keepalive「陈旧」是检测器假阳性，**未据此触发任何重启**。

---

## 6. 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| `logs/pre_cycle_audit_exit.json` | `{status: finished, exit_code: **0**, mode: real, updated_at: 2026-10-25T23:55:44}` | ✅ **GATE_PASS** |
| `results/pre_cycle_audit_20261025.md` | `**放行判定**: GATE_PASS — 放行启动日循环`；`总耗时 21.7 分钟（预算 90 分钟）` | ✅ |
| `note` 字段 | 缺省（缺省≠缺陷） | ✅ |
| 锁 `logs/pre_cycle_audit_run.lock` | 0B 残留（正常） | ✅ |
| `PL5_AUDIT_INCONCLUSIVE_NONBLOCK` | 未在复检轮改动 | ✅ |
| O-97 验真 | 本轮 Pytest **无失败条目** ⇒ 第 4 轮无触发点，只记「待下次真失败验真」 | 记录 |
| `edge_promote`（`_recheck_edge_promote_gate.py`） | **exit 0 / INSUFFICIENT_DATA**；有效裁决 **1/30**；剔除 **5 条 invalid**（较上轮 +2） | ✅ 预期内 |

### P3 `daily_check_2026-10-25.md`（mtime 23:55 < 主链启动 23:56 ⇒ **启动前快照** ✅）

- **过程监控**：✅ pass，`process_status=normal 数据审计违规=0`，`来源=复用 process_monitor_20261024.json`
- **PSI 五位置**（逐位真出数）：`wan=0.0142(ok) / qian=0.0142(ok) / bai=0.0106(ok) / shi=0.0259(ok) / ge=0.0141(ok)`
- **✅ O-107 验真通过**（下轮必查⑩）：第 261 行出现
  `数据面体检: severity=ok rows=7758 gaps=0 dup=0 数字越界=0 缺失率=0.0000% 异常(仅提示)=193 [10-25 08:43]`
- **Git 节真出数**：`修改: 25, 暂存: 0, 未跟踪: 35`
- **健康评分**：🔴 **40/100**（新基线，非旧「0/100」异常）；**增量评分 100/100**（P2 −14 / P3 −17）；扣分构成 `P0=0(×10) P1=6(×3) P2=48(×1) P3=138(×0.5)`

### ⚠️ O-108（新·登记）审计 defer 70.5 分钟 + 首轮 GATE_BLOCK 无留痕

| 时点 | guard 日志（`pl5_guard.log`） |
|---|---|
| 22:45:12 | `pre-cycle audit lock held -> defer … lock_pid=24088 lock_age=11.8s defer_held=0s` |
| 22:46:15 起 | `lock_pid=12132`（锁被持续刷新） |
| 23:00:44 | `WARNING … lock held for 932s (> 900s) -> still deferring` |
| **23:26:36** | `blocked=**True** reason=**GATE_BLOCK: 生产就绪门未过** valid_until=**2026-10-26T22:01:00**` |
| 23:31:47 / 23:36:57 / 23:42:08 / 23:47:18 / 23:52:29 | 同上（blocked=True 持续） |
| 23:55:42 | `[audit-gate] 锁已释放 -> guard/sentinel 恢复常规自愈` |
| 23:56:38 | 主链拉起（restart #2） |

- `logs/pre_cycle_audit_run_20261025.log` **首行**即：`[audit-gate] 继承未过期 GATE_BLOCK（不降级为排查锁）；仅当本轮 GATE_PASS 才由收口 release`
- 计划任务 `PL5_PreCycleAuditGate` `LastTaskResult=**2**`（= exit 2 BLOCK）与最终 `exit.json exit_code=0` **并存** ⇒ 同一轮两个退出码，**判据须以 exit.json 为准**。
- **defer 全程 22:45:12→23:55:42 = 70.5 分钟**（历史：10-22 77.7 / 10-23 31.1 / 10-24 20.7 / 10-25 25.0 分钟）。

**根因待立项（不在复检轮定稿）**：
1. 首轮排查产出 GATE_BLOCK 的**报告被 RVR 复检覆盖**（`results/pre_cycle_audit_20261025.md` 只有 23:55 版本）⇒ **无法归因是哪道门首轮失败**；
2. `run_audit_clean.py` 未把首轮报告另存（建议 `_pass1` 副本），属可观测性缺口。
> ⛔ GATE_BLOCK 爆炸半径 ≈23h，本轮因 RVR 复检转 PASS 而自愈；**若复检也失败将吞掉整轮**。

---

## 7. 成本口径（⛔ 铁律：FEATURE_ENGINEERING 不是特征工程）

`scripts/cycle_cost_audit.py --log logs/daily_cycle_run_PROD_20261025.log`

| 项 | 本轮 | 上轮（10-25） |
|---|---|---|
| 本轮 wall | **24053s（6.68h）** | 24239s |
| 真·特征工程（`real_feature_engineering`） | **229 次（全量 217 / 命中 12）= 6249.3s = 26.0% wall，p50 28.6s** | 211 次 = 5984.7s = 24.7%，p50 29.9s |
| 标签纠错 | `FEATURE_ENGINEERING` 42/42 次调用 result 含 `positions_trained/models` ⇒ 实为「训练 6 模型×5 位置」整段 | 同 |
| EMAIL_SEND | 2 次 / 70.0s / p=35.02s | — |

### 周期耗时判基线（均值 21974.5、sd 549.8，|z|<2 判非回归）

| 口径 | 本轮 | z | 判定 |
|---|---|---|---|
| 交付（23:56:39 → `send_report` 06:13:54） | **22635s** | **+1.20** | ✅ **非回归** |
| 全流程（含尾任务 → 06:37:31） | **24053s** | **+3.78** | ⚠️ 超界但已归因 |

**归因**：本轮 `total_tasks=26`（基线 24，新增 `learning_contract` + `observability_center_sweep` 两个 sweep）⇒ 尾任务自然拉长；**逐任务耗时无一超上轮**。
⇒ 与上轮「疑似回归，单独立项」同源，**不在复检轮定稿**。

---

## 8. 统计纪律（禁用「命中 X/5」下结论）

| 指标 | 值 |
|---|---|
| n_period | 61 |
| Brier | 0.090336（Δ vs 均匀 **+0.000336**） |
| sum_p2 | 0.104175 |
| ECE | 0.097499 |
| SPRT LLR(μ1=.110) | **−35.999 / NO_INFORMATION** |
| BF01 | ≈18.6 |
| 校准结论 | `INSUFFICIENT_PERIODS`（`MIN_PERIODS_FOR_VERDICT=100`） |

> Top-8 期望命中率是**数学恒等 0.80**；<100 期不判校准方向。
> ΔBrier 分解：`sharpen_term=+0.000418`、`info_term=−8.2e-05` ⇒ 与零假设不可区分。

---

## 9. 活跃观察项清单（本轮更新）

| ID | 状态 | 本轮 |
|---|---|---|
| **O-108（新）** | 🟠 登记 | 审计 defer 70.5min（近 5 轮最长）+ 首轮 GATE_BLOCK 报告被复检覆盖 ⇒ 无法归因 |
| **O-109（新）** | 🟠 登记 | `workflow_state.tasks['self_evolve']` 全空 pending，但日志/调度器均 SUCCESS ⇒ 状态回写缺口 |
| O-106① | 🟡 待定稿 | guard `_launch` stdout 无 `-u` ⇒ 静默退出无法归因（本轮未触发） |
| O-106② | 🟢 **已闭环** | OC 状态文件已由 `PL5_ObservabilityCenter`(07:05) 刷新；遗留 `period=None` |
| O-107 | 🟢 **已验真** | `daily_check_2026-10-25.md:261` 出现「数据面体检: severity=ok …」 |
| O-103 | 🟡 | 邮件 112%/102% **连续 3 轮未复现**（本轮仅 100%×9） |
| O-101 | 🟡 待立项 | 本轮再剔除 1 卡 degenerate ⇒ 累计 invalid **5**；R1 仍 1/30 |
| O-23 | 🟠 第 12 轮 | COPULA-RAMP 5 条，五位置全贴顶 + TOPK-MARGIN 5 条同步薄 |
| O-35 | 🟡 判据级 | 最薄位 **ge 7.400e-04**（wan 2.010e-03 / qian 3.410e-03 / bai 5.670e-03 / shi 1.850e-03）⇒ 较上轮 1.494e-04 **改善** |
| O-46 | 🟠 需立项 | `logs/o46_rank_signal.json` **连续 3 轮未更新**（mtime 仍 10-23 06:22） |
| O-82 + O-95 | 🟡 立项 | 健康评分 40/100（新基线），增量 100/100；O-95 九项未动 |
| O-74-D | 🟡 | 连续 12 轮首轮即成功 ⇒ 建议人工受控故障注入 |
| O-97 | 🟢 | 第 4 轮无触发点 |
| **mix 反转（新·非缺陷）** | 🟡 观察 | `mix_weights` fused 0.65→0.35 / voted 0.25→0.65；ΣP 0.81 档 → 0.82–0.85 档 |

**已闭环**：O-104（实战验真通过）/ O-102 / O-106② / O-107。

---

## 10. 本轮动作台账（§7 授权范围内）

| # | 动作 | 结果 |
|---|---|---|
| 1 | `_recheck_worktree_drift.py --launch "2026-10-25 23:56"` | exit 0，无漂移 |
| 2 | `check_prediction_archive_continuity.py` | exit 1（常态），断号 5 期未增、落后=无 |
| 3 | `information_sentinel.py` | exit 0，NO_INFORMATION |
| 4 | `_recheck_model_layer_state.py` | exit 0（OK），p_itransformer 0.2906 |
| 5 | `_recheck_pvoted_single_hypothesis.py` | exit 0，未达门 |
| 6 | `data_quality_gate.py` | exit 0，severity=ok |
| 7 | `_recheck_selfheal_freshness.py` | exit 0，新鲜 |
| 8 | `_recheck_edge_promote_gate.py` | exit 0，INSUFFICIENT_DATA |
| 9 | `_recheck_systemlog_scan.py --since/--until` | ERROR 1 / WARNING 2371 |
| 10 | `cycle_cost_audit.py --log` | 真特征工程 26.0% wall |
| 11 | **`commit_learning_artifacts.py --apply`** | **已提交 `b370fb2`（4 个 A 类文件，未 push）** |
| 12 | 代码修复 | **无**（无白名单内缺陷；O-108/O-109 属 §8「判据/可观测性类」，不在复检轮仓促定稿） |

> ⛔ 环境未被污染复核：`pre_cycle_audit_run.lock` 0B 残留属正常；未创建一次性任务；未覆盖 `exit.json`；未 push；未杀 guard/keepalive/审计任务。

---

## 11. 下轮必查（11 条）

1. `restart_cap` 是否回 0 且当日无新重启（本轮 2/6 未打满 ⇒ 已达成）
2. drift 是否仍 exit 0（`signal_gate.py` 改动是否已入库）
3. ΣP 是否仍在 0.81–0.87（本轮 0.8227–0.8540，余量充足）+ **mix_weights 是否继续停在 voted 主导**
4. O-106① 是否被采纳（guard `-u` / `PYTHONUNBUFFERED`）
5. OC 状态文件是否继续每日 07:05 刷新 + **`period` 是否仍 None**
6. 哨兵 LLR 是否重回下行（本轮 −35.999↓）+ `watching_positions` 是否继续为空
7. 任务 22 四项 + `landable_any` 恒 False
8. 真·特征工程占比是否仍 ≈25%（本轮 26.0%）
9. O-46 是否恢复产出（已连续 3 轮未更新 ⇒ 建议立项）
10. **`daily_check_<date>.md` 是否继续出现「数据面体检:」行**（O-107 本轮已验真通过）
11. **O-108：审计 defer 是否回落（本轮 70.5min）+ 首轮 BLOCK 是否再次出现且仍无留痕**
12. **O-109：`workflow_state.tasks['self_evolve']` 是否仍为全空 pending**
