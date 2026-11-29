# PL5 日循环复检报告 — 预测目标期号 2026290（2026-10-31）

> 复检时间：2026-10-31 11:05–11:40（本机本地时间）｜无人值守自动轮
> 本轮日志：`logs/daily_cycle_run_PROD_20261030.log`（23:24:08 → 01:46:19，单 banner）
> 数据末尾期号 **2026289** ｜ 预测目标期号 **2026290** ｜ 配对差恰 **1** ✅
> 分支 `fix/dtz-stage1-nonhotpath`（实测，非假设）｜ remote **恒空**、未 push

---

## 0 结论速览

| 维度 | 结果 | 说明 |
|---|---|---|
| 主链终态 | ✅ **26/26 completed** | `workflow_status=completed`，`pending_or_failed=[]` |
| 周期耗时 | ✅ **8530.3s（2.37h）** | 落在 7500–9000s 正常带第 4 轮 |
| 产出齐全 | ✅ 5/5 | 归档/邮件/HTML/双证据全在 |
| 审计门 | ✅ **GATE_PASS**（exit 0） | 且 `rc=0` 背后四项真出数已核 |
| 自愈层 | ✅ guard+keepalive 唯一且新鲜 | 配额 **1/6** |
| 错误扫描 | ✅ Traceback 0 / ERROR 0（主链） | 探针窗 ERROR 1 属 guard 拉起，非缺陷 |
| 信息哨兵 | ✅ 主臂 **NO_INFORMATION** | LLR −9.098，BF01 17.8 |
| 本轮处置 | 🔧 **O-124 已修（3 处）** + A 类入库 `053e9d9` | 见 §7 |

**唯一红线内改动**：`scripts/` 下 3 个只读/观测脚本（非生产主路径），下一周期生效。

---

## 1 前置自检

| 项 | 实测 | 判读 |
|---|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath` | ✅ 实测 |
| remote | 空（0 行） | ✅ 无 push 风险 |
| `git log -3` | `2df10cc` / `cc2506a` / `6535803` | ✅ |
| `_recheck_worktree_drift.py --launch "2026-10-31 11:04"` | **exit 0** | ✅ 生产路径 .py 与 HEAD 一致，无漂移 |
| 单/多轮判定 | 日志仅 1 个 scheduler banner（23:24:08），与 `workflow_state.start_time=2026-10-30T23:24:09` 差 **1s** | ✅ 无需 exit 3 |
| 并行会话占写 | 08:00 后仅 OC/哨兵/守卫日志与 `observability_center_*` 在动 | ✅ 无并发写代码，未覆盖任何人 |

> 工作树仍有 36 个已改动文件（含并行会话遗留的 `scripts/prediction_quality_audit.py`、`scripts/information_sentinel.py` O-123 修复），
> 但 drift 判定"生产路径 .py 0" ⇒ **不影响今晚生产加载**。按红线，本轮不自动 commit 工作树。

---

## 2 主链终态

| 判据 | 实测 |
|---|---|
| `workflow_state.tasks` | dict，`len=26`，`status` 计数 `{'completed': 26}` ✅ |
| `workflow_status` | `completed` ✅ |
| finalize 日志 | `finalize_cycle: status=completed completed=26/26 pending_or_failed=[]` ✅ |
| 四段式末段 ✓SUCCESS 块 | 全部 `✓ <task>: SUCCESS` |
| `scheduler_v8_status.json` | `last_run_success_count=26 / total=26`，`last_failed_tasks=[] / last_timeout_tasks=[] / last_blocked_tasks=[]` ✅ |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** ✅ |

> ⚠️ 取证注记：grep 出的 **`W=15` 是"窗口漂移快读(W=15)"的窗口长度标签**，不是警告计数器 ——
> 末段 SUCCESS 块内不存在 Z/W 计数 ⇒ 无需查次生爆炸半径。（误判来源已就地标注，避免下轮重复。）

**26 项任务**：data_fetch / process_monitor / continuous_review / reconcile_archive / evaluation / optimization / training / self_evolve /
incremental_training / first·second·third_prediction_verification / deep_strategy_optimization / prediction_preview / final_prediction /
final_prediction_verification / pre_sale_prediction / research_sweep / send_report / signal_gate_sweep / horizon_drift_sweep /
oc_decision_sweep / direction_admission_shadow / learning_artifact_sweep / learning_contract / observability_center_sweep —— 全绿。

---

## 3 产出齐全性（目标期 2026290）

| 判据 | 实测 | 判定 |
|---|---|---|
| `prediction_archive.json` 含 2026290 | ✅ `predicted_at=2026-10-31T01:45:56`，`source=precomputed_reuse`，`actual=None`（未开奖） | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | **5/5 全等** | ✅ |
| 归档精度 `probabilities[i]` vs `round(fused_probs[top_k[i]],4)` | **maxdiff = 0.00e+00**（硬门 1.5e-4） | ✅ |
| ΣP（8 个 probabilities 之和） | wan **0.8214** / qian **0.8178** / bai **0.8201** / shi **0.8156** / ge **0.8187** | ✅ 落在 0.81–0.87 |
| 契约维度 | `enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** | ✅ 未弱化 |
| 邮件 HTML | **`data/archive/reports/email_2026290.html`**（43,743 B）<br>⚠️ 真路径不在 `reports/`，在 `data/archive/reports/` | ✅ |
| HTML 结构 | `覆盖保证说明` 命中 1；`<section>` **5/5**；`<div>` **232/232**；`<table>` 0/0 | ✅ 开闭相等 |
| 邮件双证据 | `grep -c 邮件发送成功` = **2**（>0）；`logs/email_send_lock.json` = `{period: 2026290, status: sent}` | ✅ |
| 配置键名 | `email_send_time = "21:16"`（`config/scheduler_config_v8.json:7`） | ✅ |
| `_recheck_model_layer_state.py` | `verdict=OK`，`pending_validation=false`，`issues=[]` | ✅ |
| O-113 真源 `data/archive/raw_model_scores.jsonl` | 2026290 五位置齐全（最后两条 ts `2026-10-31T01:44:15`） | ✅ |
| `fusion_trace.jsonl` | 真路径 `data/archive/fusion_trace.jsonl`；rows_total **55**，2026290 = **5** 行（+5/期） | ✅ |

### ΣP 趋势（近 5 轮展示判据参考，不调门限）

| 轮次 | 区间 | 备注 |
|---|---|---|
| 10-27（2026287） | 0.8252–0.8562 | |
| 10-29（2026288） | 0.8142–0.8405 | 贴下沿 |
| **10-31（2026290）** | **0.8156–0.8214** | 继续贴下沿，**仍在带内** |

> 按 §2 口径：**跌破才记录"展示判据需重定稿"，复检轮不改门限**。当前未跌破 ⇒ 只记录趋势。

---

## 4 数据新鲜度与统计哨兵

| 检查 | 命令/口径 | 实测 | 判定 |
|---|---|---|---|
| 配对串 | `截止期号: 2026289，预测目标期: 2026290` | 差恰 1 | ✅ |
| 归档连续性 | `check_prediction_archive_continuity.py` 直接取 `$?` | **exit 1**（断号存在即常态）；断号 **5 期**：`[2026190, 2026202, 2026203, 2026224, 2026233]`（与上轮**同集合、未增加**）；**落后=无** | ✅ |
| 信息哨兵（只读） | `information_sentinel.py` | n=66 ｜ σ̂=0.008697 ｜ 主臂 LLR **−9.098** ｜ NO_INFORMATION ｜ BF01 **17.8** ｜ watching_positions `[]` | ✅ **exit 0，无告警** |
| 任务22（OC 观测） | 四项只读 | ①日志含【任务22】✅ ②`[LAO] 采集 A=5(有效 5) B=27 M=2 period=2026289` 无乱码 ✅ ③`exit_code==0`（`status: SUCCESS, retries: 0`）✅ ④`oc_learning_artifacts_history.jsonl` **14 行，本轮 +1**（ts `2026-10-31T01:46:17`）✅ | ✅ |
| `landable_any` | 真源 `models/observability_center_state.json → learning_artifacts.writeback.landable_any` | 字段**已存在** = `False`（设计态期望值） | ✅ 前几轮的"字段缺失"已消失 |
| PVOTED 单假设 | `_recheck_pvoted_single_hypothesis.py` | n=72 ｜ best=`fused_only` ｜ `p_fwer=0.11189`（>0.05）｜ mde80=0.016751 ｜ 需 277 期 | ✅ **未达门，维持现状** |
| 数据质量门 | `data_quality_gate.py` | exit **0**；`logs/data_quality.json` `severity=ok`，`reasons=[]` | ✅ |

> **统计纪律（不用命中数下结论）**：Top-8 期望命中恒等 0.80。
> 本周期级度量（`reports/daily/prediction_quality_2026-10-30.md`）：n=65 期（2026222–2026288），
> **平均名次 5.468**（零假设 5.500，se=0.165，z=−0.20）；**Brier 0.090294**（MDE80 = 0.000589，**不可检出**）；
> **LogLoss 2.318482**（MDE80 = 0.029800，不可检出）；判定 `INSUFFICIENT_SAMPLE`（门槛 100 期）。
> ⇒ **无任何可宣称的偏离**，与 i.i.d. 不可区分。

---

## 5 错误扫描（两种口径分开）

### 5.1 主链文件内（按 banner 切本轮）

| 类别 | 计数 |
|---|---|
| `Traceback` | **0** |
| `ERROR` | **0** |
| `WARNING` | 22（样本见下） |

样本（≤3/类）：PyTorch 缺失降级（预期，本机禁 TF/torch 依赖）；`[register] 实验 retired 拒绝自动注册`（防复活的预期卫兵）；
`[regret] 跳过 5 个候选数<8 的截断记录`（防基线被系统性压低的预期口径）。

### 5.2 完整探针窗 22:20–07:05（`_recheck_systemlog_scan.py --since/--until`）

窗口内 71,940 行 / 命中 34,212 行：

| 类别 | 计数 | 归类 |
|---|---|---|
| `ERROR` | **1** | `23:24:07 __main__ pipeline DOWN -> restarting (restart #1 today, free mem 2675MB)` → **guard 在周期启动前拉起**，归属：自愈层根因（非任务失败） |
| `CRITICAL` | 0 | — |
| `WARNING` | 31 | 见样本 |
| `INNER-FAILED` / `INNER-DEGRADED` | **0 / 0** | ✅ |
| `TOPK-MARGIN` (O-15) | 5 | 稳态：最薄 margin 1.500e-04（bai） |
| `COPULA-RAMP` (O-23) | 5 | 稳态：copula top8 退化为单调斜坡（已知恒等式级别失真，已登记） |
| `PATTERN-SCAN` (O-29) | 1 | 正常完成，无触发 |
| `O35-MARGIN` / `SSWITCH` | 68 / 67 | 策略权重正常切换留痕 |

WARNING 样本：
1. `[策略驱动] voting_ensemble 未通过生产注入门槛: robust=False`（**fail-closed 生效**，未污染权重）
2. `[O-35][S-SWITCH] 策略权重被清空 → 回落动态权重`（出现 **1 次**，回落路径正确，属调用方传 `None` 的已知提示）
3. `[知识图谱致用] 反推跳过(非致命)`

补充：`[FUSION-ARB] 硬契约校验失败(['VIOLATES_MIN_WEIGHT_FLOOR']) ⇒ fail-closed 回退锚 explicit_model_weights`
—— **5 次全部按 fail-closed 回退到锚点权重**，即守卫正确拦截了越界权重，属设计态而非放行。

---

## 6 自愈层与计划任务

| 判据 | 实测 |
|---|---|
| 存活 & 唯一（psutil 按 cmdline basename 精确匹配） | `pl5_guard.py` **1 个**（pid 3824）；`pl5_keepalive.py` **1 个**（pid 3552）✅ |
| `_recheck_selfheal_freshness.py` | **exit 0**；两进程启动于 `2026-10-31 10:24:5x`，晚于 `monitor/*.py` 最新修改（`2026-10-30 08:35:02`）⇒ 新鲜 ✅ |
| defer 日志字段 | 尾部静默 157s（上界，阈值冻结中）；主链正常拉起 ✅ |
| `restart_cap.json` | `restart_day=2026-10-30`，`restart_count=**1**`（上限 6），`last_restart_at=2026-10-30T23:24:07`，`corrupt_events=0` ✅ 配额 23:01 翻转、跨零点不翻 ⇒ 当前窗口仍属 10-30，未翻转属预期 |
| 今日 10:24 两进程重启 | 与 10:29:29 的 DataQualityGate + ObservabilityCenter 同批触发（机器唤醒后的错失任务补偿），**非崩溃循环**（guard 日志此后每 60s 稳定 tick） |

计划任务（`Get-ScheduledTask`，同时查 `PL5_*` 与 `WB_*`，共 **7** 项）：

| 任务名 | State | LastResult | 判读 |
|---|---|---|---|
| `PL5_DailyCycle` | Disabled | 267011 | ✅ 由 guard 自拉，从未由计划任务执行（预期）。NextRun 23:01 |
| `PL5_DataQualityGate` | Ready | **0** | ✅ |
| `PL5_ObservabilityCenter` | Ready | **0** | ✅ |
| `PL5_PreCycleAuditGate` | Ready | **0** | ✅ |
| `PL5_PreLaunch_FreeMemory` | Ready | **0** | ✅ |
| `WB_DataCycleSentinel` | Ready | **0** | ✅ |
| `WB_WorkflowSnapshot` | Ready | **0** | ✅ |

---

## 7 审计门（rc=0 ≠ 真出数）

| 判据 | 实测 | 判定 |
|---|---|---|
| `logs/pre_cycle_audit_exit.json` | `status=finished`，`exit_code=0`，`mode=real`，`updated_at=2026-10-30T23:24:01` | ✅ **GATE_PASS** |
| `results/pre_cycle_audit_20261030.md` | 第 5 行 `**放行判定**: GATE_PASS — 放行启动日循环` | ✅ |
| 报告 mtime | `2026-10-30 23:23:52~23:24:00` **早于** 主链启动 `23:24:08` | ✅ |
| `reports/daily/daily_check_2026-10-30.md` 「过程监控」 | `✅ pass`；PSI 五位置 `wan 0.0151 / qian 0.0143 / bai 0.0112 / shi 0.0275 / ge 0.0143` 全 `ok`；KL 五位置全 `ok` | ✅ |
| 「数据面体检:」行 | `severity=ok rows=7763 gaps=0 dup=0 数字越界=0 缺失率=0.0000%` | ✅ |
| Git 节 | `⚠️ warn` — 修改 31 / 暂存 0 / 未跟踪 48 | ℹ️ 属并行会话与未入库学习产物，**非阻塞** |
| `_recheck_edge_promote_gate.py` | `INSUFFICIENT_DATA`（R1 有效裁决 **1/30**，剔除 6 条回退污染）；`config.edge_promote=False` | ✅ 维持现状 |

> 无 INCONCLUSIVE 项 ⇒ 本轮无 DEBT 需新挂。

---

## 8 本轮发现与处置：O-124（**SPRT 主臂口径未贯穿到消费方**）

### 8.1 现象（trust-but-verify，先看现场再动刀）

同一轮里，"信息哨兵"这一件事报出了**两套数**：

| 来源 | 报的 LLR / BF | 实际用的备择 H1 |
|---|---|---|
| `information_sentinel.py` 主臂行 | **−9.098** | 0.105 ✅（预注册主臂） |
| `information_sentinel.py` BF 头行 | BF01 ≈ **19.5** | **0.110** ❌ |
| `prediction_quality_audit.py` 控制台头行 | −40.008 | **0.110** ❌ |
| 任务22（`learning_artifact_sweep`）周期日志 | `SPRT=NO_INFORMATION(LLR -40.008)` | **0.110** ❌ |

### 8.2 根因

O-116 预注册主臂独占 α 与 exit 2；O-123 只修了 `prediction_quality_audit.py` 自己那一处写死下标，
**下面三个消费方仍在用"网格中间那一格"隐式表达** ⇒ 一旦网格长度不是 3，还会漂到第三个档位。

| 位置（行号为**修复前** → **修复后**） | 旧代码 | 修复后 |
|---|---|---|
| `scripts/prediction_quality_audit.py` 1156 → **1159** | `g = sq["grid"][1]` | `g = sq["grid"][PRIMARY_ARM_INDEX]` |
| `scripts/information_sentinel.py` 186 → **196** | `_bayes_factor_10(..., h1_grid[len(h1_grid)//2], ...)` | `h1_grid[PRIMARY_ARM_INDEX]` |
| `scripts/learning_artifact_observatory.py` 246 → **275** | `g = grid[len(grid)//2]` | 新增 `_pick_primary_arm(grid)`（定义于 **:97**）：按 **μ1 值**匹配主臂（网格被改写顺序也成立），失败回退真源下标，再回退首格 |
| `scripts/information_sentinel.py` **:90 / :186** | 位置臂隐式用中位下标 | 具名常量 `EXPLORATORY_POS_ARM_INDEX = 1`（行为不变，仅去隐式） |

**副作用边界**：三处全部是**只读展示 / 观测留痕**，不接预测主链，不影响任何权重、top_k、契約。

### 8.3 修复后实测（同一份 `prediction_archive.json`，n=66）

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 哨兵 BF01（tau=0.02） | 19.5 | **17.8** |
| LAO `sprt_llr` | −40.008 | **−9.098** |
| LAO `bf01` | 19.46 | **17.82** |
| 主臂 LLR | −9.098（不变） | −9.098 |

⇒ **口径归一：三处现在都报主臂（H1=0.105）**。BF 变化 19.5→17.8 是"改成诚实口径"，不是"改成好看"。

### 8.4 顺带加固（避免下一轮被自己的注释骗）

| 文件 | 内容 |
|---|---|
| `tests/unit/test_o124_primary_arm_consumers.py`（**新增，8 项**） | 3 条静态锁（禁"中间臂/写死下标"）+ 4 条行为锁（μ1 匹配、正向对照证明主臂≠中位臂、畸形网格不抛）+ 1 条数值锁（证明三档 LLR 真的不同，否则锁是空的） |
| `tests/unit/test_o123_sprt_arm_unification.py`（**加固**） | 原静态锁用朴素 `in src`，而修复注释里正写着被禁字面量 ⇒ **会假失败**。改为 tokenize+untokenize 剥注释/docstring 后扫描，并补正向断言 |

> ⛔ 教训已写进注释：静态锁若用朴素子串匹配，"有人在注释里说明历史写法"就会触发误报。

### 8.5 未改（有意为之，附理由）

`information_sentinel.py` 的**位置臂**仍走次级档 —— 这是 O-116 的**设计**（5 个位置臂是探索性次级，留痕不告警，不得占用 α）。
把它改成主臂等于重演"8 重并集把 α 抬到 0.21"。
本轮只把隐式写法改为具名常量 `EXPLORATORY_POS_ARM_INDEX = 1`（行为不变），并加断言 `EXPLORATORY_POS_ARM_INDEX != PRIMARY_ARM_INDEX`。

### 8.6 O-35 决策边际（双推理一致性）

`scripts/o35_decision_margin_report.py`：

| 期号 | max&#124;Δp&#124;（5 位置） | margin(8/9) 最薄位 | 判读 |
|---|---|---|---|
| **2026290（本轮目标）** | **0.000e+00（5/5）** | **ge = 6.100e-04** | 双推理逐位一致，确定性成立 |
| 2026289 | NA（无 C5 对照） | wan = 1.100e-04 | 仅参考 |
| 2026288 | NA（无 C5 对照） | shi = 4.900e-04 | 仅参考 |

⇒ 本轮两次推理**逐位完全一致**，确定性成立；最薄位 ge 的翻转临界 6.1e-4 ⇒ 该位第 8 个号对数值扰动敏感（已属 FUSION-ARB fail-closed 覆盖范围内）。

---

## 9 成本口径

`cycle_cost_audit.py --log logs/daily_cycle_run_PROD_20261030.log`

| 项 | 实测 |
|---|---|
| wall | **8531s（2.37h）** → 落在 7500–9000s 正常带（第 4 轮），**未回到 ≈22000s**，无需查 `PL5_RETRAIN_CACHE` |
| `OPERATION_SUCCESS FEATURE_ENGINEERING` | **822.93s×8 = 6583.5s（77.2%）** ⛔ 这条是**训练整段**，不是特征工程 |
| ✅ **real_feature_engineering** | 调用 51 次（全量 49 / 命中 2）｜合计 **1449.2s = 17.0%** ｜ p50 29.1s ⇒ **缓存稳态** |
| predictive 合计 | 6744.4s（79.1%） |
| EMAIL_SEND | 30.8s |

---

## 10 变更台账

| 编号 | 类型 | 文件 | 内容 | 状态 |
|---|---|---|---|---|
| **O-124** | 缺陷修复 | `scripts/prediction_quality_audit.py:1156`<br>`scripts/information_sentinel.py:186`<br>`scripts/learning_artifact_observatory.py:246`(+新增 `_pick_primary_arm`) | SPRT 主臂口径归一到 3 个消费方 | ✅ 已修 + 8 项回归锁 |
| O-123 | 回归锁加固 | `tests/unit/test_o123_sprt_arm_unification.py` | 静态锁改 token 级剥注释扫描 + 正向断言 | ✅ 已加固 |
| A 类入库 | 提交 | `053e9d9` | 4 个 `models/*.json`（`best_feature_config` / `best_hyperparams` / `data_version` / `strategy_combo_weights`），**0 个 .py**，**未 push** | ✅ |

**验证链（逐项，未攒到最后）**

| 环节 | 结果 |
|---|---|
| 备份 | `backups/20261031_1120_{prediction_quality_audit,learning_artifact_observatory,information_sentinel}.py`（`cp -p`，原件属性保留） |
| `py_compile` ×3 | OK |
| `ruff check`（3 个脚本 + 2 个测试） | **All checks passed!** |
| 与备份逐码比对 `diff` | 仅预期 3 处语义改动 + 1 个新函数，无夹带 |
| 定向测试 | `test_o124` + `test_o123` = **15 passed** |
| `pre_deploy_smoke.py` | **exit 0** — "今晚 23:01 可安全加载新代码" |
| 全量 `pytest tests/unit` | **2366 passed / 3 skipped / EXIT=0**，`【O-8 生产零写入哨兵】硬失败项 0` |
| 环境未污染 | 探针全部落 `%TEMP%`；`logs/` 零写入哨兵通过；`git status` 无新增散落文件 |

**生效口径**：改的是 `scripts/`（非生产主路径），**下一周期 22:00/23:01 生效**。
按红线第 7 条，本轮**不**自动 commit 工作树 .py（含并行会话遗留的 O-123 修复）—— 是否入库交由客户拍板。

---

## 11 观察项状态（承 MEMORY.md §0）

| 编号 | 状态 | 本轮增量 |
|---|---|---|
| O-114 / O-115 / O-116 / O-121 / O-122 | 已闭环 | 本轮无复发（学习契约周期字段、冻结锚点、哨兵 α 预算、P3 预算 1900s 均正常） |
| O-123 | 已修（并行会话，未入库） | 本轮**加固回归锁**，防止注释触发假失败 |
| **O-124** | **本轮发现并根除** | 见 §8 |
| O-35 / O-15 / O-23 / O-29 | 稳态观察 | margin 6.1e-4；thin-margin 5 次；copula 斜坡 5 次；形态扫描无触发 |
| 任务22 `landable_any` | 判据已重定稿 | 字段**已存在**且为期望值 `False`，不再报"缺失" |

---

## 12 下轮必查（≤10 条）

1. O-124 三处消费方是否在今晚周期日志里**都**报 −9.098 量级（验证下周期生效）。
2. `landable_any` 是否持续为 `False`（出现 `True` 才告警）。
3. ΣP 是否跌破 0.81 —— 跌破只记录"展示判据需重定稿"，**复检轮不改门限**。
4. 哨兵主臂 LLR / BF01 是否继续下行；达到 INFORMATION_DETECTED 才 exit 2。
5. PVOTED `p_fwer` 与 n（当前 0.11189 / 72），达门须同时满足 p_fwer<0.05 且 n≥100 且样本外复现。
6. `_recheck_edge_promote_gate.py` R1 进度（当前 1/30）。
7. 审计 `pre_cycle_audit_exit.json` 是否仍 exit 0 且 mtime 早于主链启动。
8. `restart_cap.json` 配额是否在 23:01 正确翻转到 10-31 并归零。
9. 并行会话未入库的 `scripts/prediction_quality_audit.py` / `scripts/information_sentinel.py` 是否被别人推进（动手前 `git status` + mtime）。
10. `real_feature_engineering` 是否仍 ~17%（若跳到 >40% ⇒ 缓存失效，查 `PL5_RETRAIN_CACHE`）。
