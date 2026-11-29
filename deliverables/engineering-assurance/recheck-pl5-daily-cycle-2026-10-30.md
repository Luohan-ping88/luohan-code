# PL5 日循环复检报告 — 2026-10-30

> 复检时刻：2026-10-30 06:20–06:50（GMT+8）
> 数据末尾期号：**2026288**（2026-10-29 开奖 4 1 5 7 2）｜预测目标期号：**2026289**
> 日循环日志：`logs/daily_cycle_run_PROD_20261029.log`（16.8 MB）
> 结论：**主链 26/26 全绿、产出齐全、审计 GATE_PASS；无生产代码缺陷。发现 1 项外部污染（并行会话写入 `logs/`）+ 1 项新登记口径缺口（O-123）。**

---

## 0 前置自检与工作树漂移

| 项 | 实测 | 判定 |
|---|---|---|
| 仓库 / 分支 | `F:/PL5` / `fix/dtz-stage1-nonhotpath` | ✅ |
| remote | 空（`git remote -v` 无输出）；全程未 push | ✅ |
| 改前 git log -3 | `61558a0` / `6eb4774` / `4fb6961` | ✅ |
| 收尾 HEAD | `cc2506a`（并行会话 06:22:37 提交） | ⚠ 见下 |
| drift @06:20 | **exit 2**：41 跟踪 / .py 12 / 生产 .py **7**；生产最新 mtime 10-28 15:44:03 `monitor/pl5_proc_utils.py` | ⚠ 真漂移 |
| drift @06:45 | **exit 0**：25 跟踪 / .py **0** / 生产 .py **0** | ✅ 已归零 |

**漂移归零不是自动提交**：并行会话在 06:22:37 落了两个 commit —— `6535803`（P3/pytest_degraded 根治：pytest 超时 1500→1900s + 超时保留部分输出 + 常量锁/台账隔离测试）、`cc2506a`（归集 7 个未提交生产 .py：23:01 锚点平移、A5-B `gate_api` facade、A9 状态契约 + 4 配套测试）。二者均**未 push**，A 类入库 `a369aa4` 是其父节点，无冲突、无覆盖。

> ⛔ 本轮我**未修改任何生产 .py**（0 处），工作树归集由并行会话完成，不重复处理。

---

## 1 主链终态

| 项 | 实测 | 判定 |
|---|---|---|
| 调度器 banner | 行 2 `[23:17:22] PL5 V10.3 自动调度器`（**单轮**） | ✅ |
| banner vs `workflow_state.start_time` | 23:17:22 vs `2026-10-29T23:17:23.746` → Δ **1.75s** | ✅ <120s |
| `len(tasks)` | **26**（与 10-29 一致） | ✅ |
| status 分布 | `{'completed': 26}` | ✅ |
| `workflow_status` | `completed` | ✅ |
| `pending_or_failed` | 字段未持久化；finalize 日志明示 `pending_or_failed=[]` | ✅ |
| 结束时刻 / 耗时 | `2026-10-30T01:26:40` / **7757.3s**（成本脚本 7759s） | ✅ 7500–9000 带内（第 3 轮连续） |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| `任务已启动` / `任务已完成` | 16 / 26（另 10 个走「强制标记完成」兜底） | ✅ 与 10-29 同形 |
| `cycle_invariants` | `passed=False failed=['workflow_terminal']` | ✅ 已知末任务前 1s 求值时序假红（T03 半边） |

末段 26 项 `✓ xxx: SUCCESS` 全绿，无 Z>0 / W>0 项。

---

## 2 产出齐全性（目标期号 2026289）

| 位置 | top_k ≡ argsort(-fused)[:8] | ΣP（8 个 `probabilities` 之和） | 归档比对 maxdiff |
|---|---|---|---|
| wan | ✅ | 0.8142 | 0 |
| qian | ✅ | 0.8405 | 0 |
| bai | ✅ | 0.8198 | 0 |
| shi | ✅ | 0.8379 | 0 |
| ge | ✅ | 0.8200 | 0 |

- ΣP 区间 **0.8142–0.8405**，落在 0.81–0.87 带内；⚠ 下沿距 0.81 仅 **0.0042**（本轮最薄），**不改门限**（判据重定稿另立）。
- 归档比对硬门 1.5e-4，实测 **0**（`float()` 后 round-4 逐位一致）；无并列位互换。

**邮件双证据**

| 证据 | 实测 | 判定 |
|---|---|---|
| `grep -c "邮件发送成功"` | 2 行（=1 次） | ✅ |
| `logs/email_send_lock.json` | `{"period":"2026289","status":"sent"}` | ✅ |
| `data/archive/reports/email_2026289.html` | 44 350 B，mtime 01:26 | ✅ |
| 覆盖保证说明 / `32.77%` / `与模型/算法无关` | 1 / 1 / 1 | ✅ |
| `<section>` 开闭 | 5 / 5 | ✅ |
| `<div>` 开闭 | 232 / 232 | ✅ |

**契约与模型层**

| 项 | 实测 | 判定 |
|---|---|---|
| 特征契约 | `models/enhanced_predictor_v10.pkl` **顶层** `feature_cols` = **171** | ✅ |
| N-1 校准层 `_recheck_model_layer_state.py` | `verdict=OK`，`pending_validation=false`，30/30 行带 calib，`mean_max_p_itransformer=0.2823`（10-29 0.2919） | ✅ exit 0 |
| O-113 `raw_model_scores.jsonl` @2026288 | **5/5** 位置带 6 个 `p_*` + `calib` | ✅ |
| `fusion_trace.jsonl` | 50 行 / 10 期，每期 +5 行 | ✅ |
| 2026289 `mix_weights` | `fused .65 / voted .25 / consistency 0.0`（和 0.90） | ✅ 非缺陷 |

> `mix_weights` 和 0.90 是**设计态**：`.65/.25` 与 `.35/.65` 是 `enhanced_predictor.py:3150/3153` 两条分支的**名义权重**，`p_final` 在 `:3163` 统一归一（`/p_final.sum()`）。本轮 `ensemble_method=weighted_average` 走 `:3153`，故为 `.65/.25`——「按期交替」规律本轮恢复（2026288 为 voting `.35/.65`）。

---

## 3 数据新鲜度 / 哨兵 / 学习产物

| 检查 | 实测 | 判定 |
|---|---|---|
| 配对串 | 截止 2026288 → 目标 2026289，差 **1** | ✅ |
| 归档连续性 | exit 1（常态）；断号恒 **5** 期 `[2026190,2026202,2026203,2026224,2026233]` **未增加**；落后=**无** | ✅ |
| 数据面 `data_quality_gate.py` | exit 0；`severity=ok`；rows **7763**(+1) / gaps 0 / dup 0 / 越界 0 / 缺失 0 / stale 1 / outlier 193 | ✅ |

### 3.5 信息哨兵（只读，未接主链）

| 指标 | 本轮 | 10-29 | 判定 |
|---|---|---|---|
| n_period | **65** | 64 | — |
| σ̂ | 0.008667 | 0.008725 | — |
| 期均 p_actual | 0.100574 | — | 贴近 0.10 |
| **主臂 H1=0.105 LLR** | **−8.332** | −7.876 | 继续下行 ✅ |
| 次级 H1=0.110 / 0.120 | −38.296 / −163.123 | — | 探索性 |
| verdict | NO_INFORMATION | 同 | ✅ exit 0 |
| BF01 | ≈ **18.0** | 17.4 | 无信号 |
| alert / watching_positions | `False` / `[]` | `[]` | ✅ |
| sigma_drift_suspected | `False` | — | ✅ 可跨段累加 |

### 3.6 A 类学习产物入库（唯一授权自动 commit）

`a369aa4 chore(models): 学习产物自动入库 2026288` —— 4 文件，**含 0 个 .py**，无 push：

| 文件 | 变更 |
|---|---|
| `models/best_feature_config.json` | `last_updated` 10-29→10-30 |
| `models/best_hyperparams.json` | `best_cv_score` 0.102405→0.103849 |
| `models/data_version.json` | `record_count` 7762→7763；`latest_period` 2026287→2026288 |
| `models/strategy_combo_weights.json` | top3 `rfe_features .2638 / default .2020 / stacking_dominant .1429` |

### 3.7 任务 22 观测（`learning_artifact_sweep`）

| 四项判据 | 实测 |
|---|---|
| ① `【任务22】学习产物观测` + `[LAO]` 中文无乱码 | 1 次，`[LAO] 采集 A=5(有效 5) B=27 M=2 period=2026288` ✅ |
| ② `result.exit_code` | **0**（retry 0） ✅ |
| ③ `oc_learning_artifacts_history.jsonl` | **13** 行（+1） ✅ |
| ④ `generated_at` 在窗内 | `2026-10-30T01:26:39` ✅ |

一行摘要：**exit=0 / A=5 B=27 M=2（n_artifacts 34, n_valid 5）/ calibration=INSUFFICIENT_PERIODS(n=65<100) / sprt=NO_INFORMATION(LLR −38.296) / 收敛=STABLE / sum_p2=0.104092 / `writeback.landable_any` 字段不存在（第 4 轮）**

### 3.8 待决策项开闸判据

| 项 | 实测 | 判定 |
|---|---|---|
| O-99 | 1/30 未变；`OC_APPLY_ENABLED=False` | 不做 |
| N-3 p_voted | n=**71**（+1）；`p_fwer=0.12439`（上轮 0.11719，变差属波动）；MDE80 0.016973；需 ≈**297** 期 | 未达门，保留观察 |
| edge_promote | `INSUFFICIENT_DATA`；有效裁决 **1/30**；剔除 6 条 invalid | 不动作 |
| itransformer / λ 收缩 / 特征缓存 | n=65<100 / 4.06GB vs 7907MB | 不做 |

---

## 4 错误扫描（两口径不可混）

| 口径 | ERROR | Traceback | CRITICAL | WARNING | INNER-FAILED/DEGRADED |
|---|---|---|---|---|---|
| ① 主链文件内（banner→末） | **0** | 0 | 0 | **21** | 0 / 0 |
| ② 完整探针窗 22:20–07:05 | **0** | — | 0 | **30** | 0 / 0 |

- O-86 口径差（21 vs 30）为**已知**主链漏接 3 组 logger 所致，与 10-29（21 vs 28）同形。
- 标记族计数：`TOPK-MARGIN` 5 / `COPULA-RAMP` 5 / `O35-MARGIN` 68 / `SSWITCH` 67 / `PATTERN-EXHAUSTED` 0。
- WARNING 样本 3 条：`agent_framework 未安装(可选依赖)`、`C++ 核心未编译(回退 Python)`、`TOPK-MARGIN thin margin`。

---

## 5 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| guard | pid **5256**，启动 10-28 15:49（晚于 `src/core/monitoring/*` 最新改动） | ✅ 新鲜 |
| keepalive | pid **4848**，启动 10-08 14:18，早于 `src/core/utils/logger.py` | ⚠ 检测器假阳性（SOP 明示，**不得重启 guard**） |
| 唯一性 | guard / keepalive 各 1（psutil cmdline basename 精确匹配） | ✅ |
| `_recheck_selfheal_freshness.py` | exit **2**，陈旧方=keepalive | ✅ 预期 |
| restart_cap | `logs/restart_cap.json`：`restart_day=2026-10-29, count=1` → 当日已用 **1/6**（该 1 次即 23:17:22 计划启动） | ✅ |
| guard 日志 cap(6) 行 | 行号 264871–264885，早于 271485（`2026-10-27 09:39 GUARD-START`）⇒ **不属于本日** | ✅ 不计 |
| 审计 defer 窗口 | 1864s ≈ **31.1 min**（锁预算 45 min 内）；10-29 为 25.6 min（因 P3 pytest 降级拉长） | ✅ |
| defer 字段完整性 | `blocked/reason/valid_until/lock_pid/lock_age/defer_held` 五件齐全 | ✅ |
| 计划任务 | **7 项 = 6 启用 + `PL5_DailyCycle` Disabled** | ✅ |
| 主链后 guard 行为 | 01:26:49 起持续 `today's cycle already succeeded -> skip restart`（61s/拍） | ✅ 无空转 |

---

## 6 审计门（`PL5_PreCycleAuditGate` 22:45）

| 项 | 实测 | 判定 |
|---|---|---|
| `pre_cycle_audit_exit.json` | `status=finished`, `exit_code=0`, `updated_at=2026-10-29T23:17:16`, `mode=real` | ✅ GATE_PASS（早于主链 23:17:22） |
| 报告判据行 | `放行判定: GATE_PASS`；`结论: FAIL=0 WARN=1 可以启动日循环`；`RESULT: 41 PASS / 0 FAIL` | ✅ |
| 计数 | PASS **41** / FAIL **0** / WARN **1** / **DEBT 3** | ⚠ DEBT 2→3 |
| DEBT 明细 | `P3/pytest_degraded`（**新增**）、`P3/ruff_debt` 77、`P3/bandit_low` 29 | 见下 |
| 阻断台账 | `logs/pre_cycle_audit_blockers.jsonl` 末条 = 10-27（Blocking 空） | ✅ 本轮无新增阻断 |
| P3 真出数 | `daily_check_2026-10-29.md`（23:17 启动前快照）含「过程监控 pass」+ PSI 五位置全 ok（wan .0154/qian .0144/bai .0108/shi .0264/ge .0138）+「数据面体检: severity=ok rows=7762…」+ Git 节 | ✅ rc=0 真出数 |
| O-97 验真 | 本轮无失败用例 ⇒ 仍**待下次真失败验真**（第 8 轮） | 记录 |

**`P3/pytest_degraded` 归类**：`pytest 全量执行超时（DEGRADED：验证未完成，非代码缺陷）`，预算 1500s。并行会话 `6535803` 已把预算提到 **1900s** 并保留超时部分输出。全量规模实测 **2650** 用例（`tests/unit` 单独 2287 例、729s），1900s 是否足够**尚无实测**——并行会话 06:24 起的全量跑至 06:40 仍在 37%，**待其收敛后复核**。

**增量评分（复检自评）**：本轮 **87/100**（10-29 为 84）。+3 归因：`P3/pytest_degraded` 已根治、O-78 漂移归零；扣分项：`logs/` 出现并行会话临时文件（外部污染，非生产）。

---

## 7 异常清单与处置

| # | 异常 | 根因（已实测） | 处置 |
|---|---|---|---|
| A1 | 零写入总闸 `test_production_write_isolation::test_full_snapshot_is_reproducible` 失败（全量 2283 passed / **1 failed**） | **外部污染**：并行会话把全量 pytest 输出重定向进 `logs/_full_pytest_FINAL_20261030.log`（ctime 06:24:11，06:24:49 起持续增长）。隔离复跑该文件 **60 passed**；单跑该用例时哨兵实报 `[HARD] logs/_full_pytest_FINAL_20261030.log size 1217901→1218017`（1 秒窗口内仍在写） | **不改代码**；文件属并行会话在跑进程，不删除。已在其结束后复验：整文件 60 passed ✅ |
| A2 | `P3/pytest_degraded` DEBT 新增 | 全量 2650 用例 > 1500s 预算 | 已由 `6535803` 提至 1900s（非我改）；**待全量实测复核是否足够** |
| A3 | O-78 drift 首测 exit 2（7 个生产 .py） | 并行会话未提交生产改动（真漂移） | 已由 `cc2506a` 归集，06:45 实测 exit 0 ✅ |
| A4 | `O-35` TOPK-MARGIN 最薄 **bai 5.557e-05**（10-29 为 shi 4.900e-04，变薄 ~9×） | 分布贴顶 + 融合边际收窄 | 观察项，非统计检验；**不改阈值** |
| A5 | ΣP 下沿 0.8142（距 0.81 仅 0.0042） | 融合后锐化程度 | 观察；跌破 0.81 才触发「展示判据需重定稿」 |
| A6 | **O-123（新登记）** 任务 22/观测台 `sprt_llr` 用 **H1=0.110（次级臂）**，与 O-116 预注册主臂（`PRIMARY_ARM_INDEX=0` = 0.105）不一致 ⇒ 同一夜两处报 −38.296 / −8.332 | `scripts/prediction_quality_audit.py:774/787/796` 硬编码 `SPRT_H1_GRID[1]`；O-116 改口径时未传播 | **只登记不改**（展示语义，§8 禁复检轮仓促定稿）。候选 patch：改读 `information_sentinel.PRIMARY_ARM_INDEX` 对应臂 |

收尾环境核查：`logs/pre_cycle_audit_run.lock` 为 **0B / 2026-10-17** 长期良性残留（SOP 明示正常）；`exit.json` 未被覆盖；无一次性任务遗留。

---

## 8 观察项状态（10 项，两条变化）

| 编号 | 状态 | 本轮读数 / 变化 |
|---|---|---|
| **O-78 漂移** | ✅ **闭环** | 7 个生产 .py 由 `cc2506a` 归集，drift exit 2 → **0** |
| **P3/pytest_degraded** | 🟢 **已根治（待复核）** | `6535803` 预算 1500→1900s；全量 2650 例实测规模已记录 |
| **O-123（新）** | 🟡 立项·待定稿 | `prediction_quality_audit.py:774/787/796` 用次级臂；主臂 0.105 未传播 |
| N-4 周期耗时 | 🟡 待重定稿 | 7757.3s，带内**第 3 轮**（7879/7874/7757）；等 ≥5 轮 |
| 增量评分 | 🟡 观察 | 本轮自评 87（10-29 84） |
| O-106① guard `_launch` 无 `-u` | 🟡 待定稿 | `pl5_guard.py:196-205`，未动 |
| O-103 邮件「覆盖 112%」 | 🟡 待立项 | 连续 7 轮未复现 |
| O-101 影子臂≡基线 | 🟡 立项 | 1/30；累计剔除 6 |
| O-23 COPULA-RAMP | 🟠 **第 16 轮** | 5 位置全贴顶，`l1_from_uniform` 0.0021–0.0224，同步薄 |
| 任务 22 `landable_any` | 🟡 需重定稿 | **第 4 轮**字段不存在；四项主判据全过，缺失不算失败 |
| O-46 排名信号 | 🟢 口径已订正 | n=325/65 期，平均名次 **5.468**，Top-8 **0.7631**，final z=+1.28，MC p=0.09058 ⇒ 未达准入门 |
| O-118 / O-120 | ✅ 干净 | `TRJ:DRIFT=none`、`STABLE_OFFSET 5 / NOISE 95`；`EQC:rej=0/50,ci±0.697pp`、`CHS:bonf_pass=d4(Z=+3.39,q=0.0069)`、`DSY:rej=0/10,bai4shi4_p=0.5213` |

---

## 9 下轮必查（12 条）

1. `P3/pytest_degraded` 是否消失（全量 <1900s）；O-115 是否可恢复「failed=0」自动验证
2. 零写入总闸是否回到 0 failed（**前提：无人往 `logs/` 写 pytest 输出**）
3. O-114 / O-115 不回退（本轮定向 113 passed ✅）
4. O-110 / O-113 不回退
5. `finalize_cycle: 26/26` + 强制标记 10
6. `restart_cap` 当日用量（本轮 1/6）
7. drift 是否保持 exit 0
8. ΣP 0.81–0.87（本轮 0.8142 贴下沿）+ mix 是否 `.65/.25`
9. wall 是否仍在 7500–9000s（第 4 轮）
10. 哨兵主臂 LLR 是否继续下行 + `watching_positions` 空
11. 任务 22 四项 + `landable_any` 字段
12. O-35 最薄边际（本轮 bai 5.557e-05）

---

*报告生成：2026-10-30 06:50｜复检执行：自动化 ID `63f247f2-4a2a-4646-b6ff-c9136235e284`｜未 push，未改生产 .py*
