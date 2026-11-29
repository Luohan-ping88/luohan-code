# PL5 日循环复检报告（2026-10-23 06:20）

> 执行人：工程保障（无人值守自动复检）｜授权依据：客户 2026-09-25 全权授权（发现问题即修复/升级，无需再拍板）
> 复检对象：最近一轮日循环（数据末尾 **2026281** / 预测目标 **2026282**）
> 仓库：`F:/PL5`｜分支：`fix/dtz-stage1-nonhotpath`｜remote：**空**｜HEAD：`31a1ab5`（本轮 A 类入库）
> 判定：**🟢 通过（0 阻塞）**，交付链路 9/9 全绿；新增 1 项报告层语义缺陷 **O-103**（不影响预测/归档），本轮仅登记不改语义。

---

## 0. 前置自检（防漂移）

| 项 | 实测 | 判定 |
|---|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath` | ✅ 与断言一致（非 master） |
| remote | 空（`git remote -v` 无输出） | ✅ 恒空，未 push |
| `git log -3` | `31a1ab5` → `fc50fbe` → `4b2dde7` | ✅ 连续 |
| 主链轮次锚点（O-96） | 日志共 **2 轮**，取最后 banner `[23:18:17] PL5 V10.3 自动调度器`（行 240787） | ✅ |
| 交叉校验 | `workflow_state.start_time = 2026-10-22T23:18:18.59`，与 banner 偏差 **1.6s** ≤120s | ✅ 未触发 exit 3 |
| `_recheck_worktree_drift.py --launch "2026-10-22 23:18"` | **exit 0**：已跟踪改动 29（.py 4 / **生产路径 .py 0**）、未跟踪 6、diff +20093/−4737；**启动前已改动生产 .py = 0** | ✅ 无漂移 |
| 主链是否仍在跑 | 无 `auto_scheduler_v8.py` 进程；guard 报 `today's cycle already succeeded` | ✅ 已收尾（05:35:50 交付 / 06:00:42 全流程） |

> 说明：漂移检测的「生产路径 .py 0」是关键 —— 4 个改动 .py 全在 `scripts/pre_cycle_deep_audit.py`、`tests/` 下（非预测主链），故本轮生产加载的代码 == HEAD。

---

## 1. 主链结束状态

| 检查项 | 实测 | 判定 |
|---|---|---|
| `workflow_state.tasks` | dict，**len=24**（现测），**24/24 completed** | ✅ |
| 起止 | 2026-10-22 23:18:18 → 2026-10-23 05:35:50（交付）/ 06:00:42（全流程） | ✅ |
| 四段式 | **主链执行 9 / 复用 15 / 未执行(槽位超时) 0 / 失败 0** | ✅ Z=0, W=0 |
| `scheduler_v8_status.json` | `last_run_success=true`，`last_run_success_count=24/24`，`last_timeout_tasks=[]`，`last_failed_tasks=[]` | ✅ 与四段式一致 |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| Traceback / CRITICAL | 0 / 0 | ✅ |
| `[ERROR]` | **1 条**：`[M2影子] 卡 DC-20261023-K1-dad09d67 裁决无效(degenerate_shadow(max\|Δw\|=0.0e+00))` | ✅ O-101 设计内诚实标记，非故障 |
| 耗时·交付口径 | **22652.2s**（启动→send_report 结束）｜z=**+1.23**（基线 21974.5 / sd 549.8） | ✅ 非回归 |
| 耗时·全流程口径 | **24143.4s**｜z=+3.95；增量主体仍是 `direction_admission_shadow`（1476.8s 卡） | ⚠️ 基线未含 24 任务结构，不判回归 |

---

## 2. 产出齐全性

| 检查项 | 实测 | 判定 |
|---|---|---|
| 归档条目 | `prediction_archive.json["2026282"]` 存在，`predicted_at=2026-10-23T05:35:50`，`source=precomputed_reuse` | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | 五位置 **5/5 一致** | ✅ |
| 归档比对（`probabilities[i]` vs `round(fused_probs[top_k[i]],4)`） | **maxdiff = 0.000e+00**（硬门 1.5e-4） | ✅ |
| ΣP（8 元素） | **0.8253 / 0.8358**（wan .8358、qian .8253、bai .8312、shi .8272、ge .8312） | ✅ 落在 0.81–0.87 |
| 报告 HTML | `data/archive/reports/email_2026282.html`（34376B，05:35）；结构校验 section 5/5、div 157/157 平衡 | ✅ 未破版 |
| 邮件送达双证据 | 本轮范围「邮件发送成功」**2 行 = 1 次**；`logs/email_send_lock.json` = `{period:2026282, status:"sent"}` | ✅ 双证据齐 |
| 覆盖保证说明 | 含「每位置 8 码 ⇒ 单位置 **80%**、五位同时 **32.77%**、**与模型/算法无关**」 | ✅ |
| 特征契约 | `models/enhanced_predictor_v10.pkl` **顶层** `feature_cols` = **171** | ✅ |
| 配置键 | `config/scheduler_config_v8.json: email_send_time = "21:16"`（**工作树 == HEAD**） | ✅ 引用工作树值 |
| 融合方式 | `model_info.ensemble_method = weighted_average`；`fusion_trace` 本期 `mix_weights={fused:0.35, voted:0.65, consistency:0.0}` | ✅ 与 ΣP 相符（无锐化上移） |

**2.1 ΣP 越界自查**：ΣP 全部 < 0.87，无需追查锐化来源。本期 `consistency=0.0` ⇒ 融合回落到静态 0.35/0.65（10-22 的 0.65/0.25/0.1 未延续），**锐度反而回落**。

---

## 3. 数据新鲜度 / 3.5 信息哨兵

| 检查项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 「截止期号: **2026281**，预测目标期: **2026282**」⇒ 相差 **1** | ✅ |
| `check_prediction_archive_continuity.py` | **exit 1（常态）**：台账 208 期（2026070–2026282）；断号 **恒 5 期** `[2026190, 2026202, 2026203, 2026224, 2026233]`（**未增加**）；落后=**无** | ✅ |
| `information_sentinel.py` | **exit 0**：`n_period=58`、`σ̂=0.008945`、`LLR(μ1=.110)=−34.631`、`NO_INFORMATION`、`BF01≈18.9`、`watching=ge` | ✅ 无信号（LLR 较上轮 −32.974 继续下行，BF01 18.2→18.9） |

> 哨兵结论：未见任何可检出信息；`ge` 位置仍是一等监视线但未判出。**不宣称发现信号**（单侧未做多重比较）。

---

## 3.6 A 类学习产物自动入库

| 项 | 实测 |
|---|---|
| 脚本 | `commit_learning_artifacts.py --apply` → **exit 0** |
| 提交 | **`31a1ab5`** `chore(models): 学习产物自动入库 2026281`（未 push） |
| 字段变化 | `best_feature_config.last_updated` 10-22T01:57→10-23T01:05；`best_hyperparams.best_cv_score` 0.10371517→**0.10399037**；`data_version.record_count` 7755→**7756**、`latest_period` 2026280→**2026281**；`strategy_combo_weights` keys=6、top3 `rfe_features:0.3946 / default:0.1659 / stacking_dominant:0.1416` |
| 非 A 类改动 | 25 改 + 6 未跟踪（`models/*_state.json`、`config/*`、`tests/*`、`deliverables/*`）**一律未提交**，仅列出 |

---

## 3.7 任务 22 观测（`learning_artifact_sweep`）

| 检查项 | 实测 | 判定 |
|---|---|---|
| 日志含 `【任务22】学习产物观测` 且 `[LAO]` 中文无乱码 | `[06:00:41] [LAO] 采集 A=5(有效 5) B=26 M=2  period=2026281` | ✅ |
| `result.exit_code` | **0** | ✅ |
| `oc_learning_artifacts_history.jsonl` | **6 行**（上轮 5）⇒ 本轮 +1 | ✅ |
| `oc_learning_artifacts.json:generated_at` | `2026-10-23T06:00:41`（本轮窗口内） | ✅ |
| `writeback.landable_any` | **False**；`enabled_actuators=[]`、`sea_registered_candidates=[]`、`env_switch="0"`、`apply_enabled=false` ⇒ 4 候选全 `BLOCKED_NOT_REGISTERED` | ✅ 四门未动 |

**一行摘要**：`exit=0 / A=5(有效5) B=26 M=2 / STABLE / w_L1=0.01847 / sum_p2=0.104275 / brier=0.090383 / landable_any=False`

> 四项收敛指标只判稳定：`w_l1_delta_last=0.01847`（≤0.25）、`w_l1_streak_over_cap=0`、`brier_rollsd=1.8e-05`（≤0.008）、`sum_p2_streak_rising=1`（未单调上升）⇒ **STABLE**，**不判好坏**。

---

## 3.8 待决策项开闸判据（只复核判据）

| 项 | 判据 | 本轮实测 | 状态 |
|---|---|---|---|
| ② O-99 归一化 | 连续 ≥100 期内 `consistency>0` ≥30 期、`same_set_ratio<0.95`、置换 p<0.05 | 本期 `consistency=0.0` ⇒ **不计数**，累计仍 **1/30** | 未达门 |
| ③ 写回四门 | 四门任一被开即回退 | 全部关闭（见 §3.7） | 未达门（保持关闭） |
| ④ itransformer | 置换 p<0.05 且连续 2 轮复现才提 | 沿用 10-21 实测 **p=0.0934**（配对差 −0.000228）；本轮未重算回测矩阵 | 未达门 |
| ⑤ λ 收缩 | n_period ≥100 | **n=58** | 未达门 |
| ⑥ 特征工程缓存 | 满收益 4.06GB 常驻（本机 7907MB）／磁盘 parquet 四条件全过 | 未变 | 不做 |

---

## 4. 错误扫描（两口径分开）

| 口径 | 范围 | ERROR | WARNING | 定性 |
|---|---|---|---|---|
| ① 主链文件内 | 本轮 banner 之后（行 ≥240787） | 1（O-101 `degenerate_shadow`，良性） | `[WARNING]` 19 + 标准 logging 1 = **20** | 主链无异常 |
| ② 完整探针窗 | 2026-10-22 22:20 → 2026-10-23 07:05（`_recheck_systemlog_scan.py`，exit 0） | **1**（同上） | **28** | 无新故障族 |

> **O-86 说明**：口径①（20）恒少于口径②（28）——主链未接 `cpp_core.pl5_core` / `monitor.agent_monitor` / 资源告警 3 组 logger，差值均为内存/资源类告警（`内存使用率 80.2% > 80.0%` 等，良性）。
> **ERROR 归类**：唯一 1 条 = O-101，`[M2影子] … 裁决无效(degenerate_shadow(max|Δw|=0.0e+00))` ⇒ 影子臂 ≡ 基线，按设计剔除、不计入 R1，**属诚实标记**。

---

## 5. 自愈层

| 检查项 | 实测 | 判定 |
|---|---|---|
| guard 唯一 | `pl5_guard.py` **1 个**（pid 9988，ppid 15532） | ✅ |
| keepalive 唯一 | `pl5_keepalive.py` **1 个**（pid 4848，ppid 4556） | ✅ 不放行误判 |
| cycle_sentinel | **0 个常驻** | ✅ 设计如此 |
| 遗留审计/pipeline 进程 | `pre_cycle_deep_audit.py` 0 / `auto_scheduler_v8.py` 0 | ✅ |
| `restart_cap.json` | `restart_day=2026-10-22, count=2`（上限 6），`last_restart_at=23:18:17` | ✅ 未触顶 |
| 审计 defer 窗口 | 22:45:07 → 末条 `[23:16:11] defer_held=1864s`；字段齐（blocked=False / reason=pre-cycle audit running / valid_until=- / lock_pid=12208 / lock_age=1430.2s） | ✅ **31.1 min**（7h22m→1h33m→44m→77.7min→31.1min，持续收敛） |
| `_recheck_selfheal_freshness.py` | **exit 0**：两常驻均晚于 `monitor/*.py`（最新 2026-10-21 14:34:55） | ✅ |
| 计划任务 | PowerShell `Get-ScheduledTask`：`PL5_PreCycleAuditGate` / `PL5_PreLaunch_FreeMemory` / `WB_DataCycleSentinel` / `WB_WorkflowSnapshot` = **4 项**，均 Ready | ✅ |

---

## 6. 审计门

| 检查项 | 实测 | 判定 |
|---|---|---|
| `logs/pre_cycle_audit_exit.json` | `status=finished, exit_code=0, mode=real`，`updated_at=2026-10-22T23:18:07` | ✅ GATE_PASS |
| `note` 字段 | **缺省**（`_write_exit` 仅在有降级事实/固定说明时写入；本轮无降级） | ✅ 符合设计，非缺陷 |
| 报告 | `results/pre_cycle_audit_20261022.md`（23:18:06，总耗时 **32.1 min** / 预算 90min）含 `**放行判定**: GATE_PASS — 放行启动日循环` | ✅ |
| P3 真出数 | `reports/daily/daily_check_2026-10-22.md` mtime **23:18:00.5** < 主链启动 23:18:17 ⇒ **启动前快照**；「过程监控 ✅ pass」含 PSI 五位置 `wan .0138 / qian .0145 / bai .0106 / shi .0259 / ge .0144`；Git 节真出数（25 改/0 暂存/6 未跟踪） | ✅ |
| DEBT 台账 | 3 项：`P3/pytest_degraded`（全量超时 >1500s，**验证未完成非代码缺陷**）、`P3/ruff_debt`（89）、`P3/bandit_low`（21） | ✅ 均登记不阻塞 |
| O-97 开关 | `scripts/pre_cycle_deep_audit.py:627` 默认 **`"1"`（非阻塞）** 仍有效 | ✅ 未被改回 0 |
| O-97 五项验真 | 本轮 Pytest 走 **DEGRADED（超时）** 路径而非「失败 N」⇒ ①③④ 无触发点；⑤ `logs/audit_recheck_pytest*` 无新写入（仍为 10-22 00:02 的 `exit_rc=2 / file or directory not found: tests`），**因无失败未 dump**，属预期 | ⚠️ 待下次真失败验真 |
| `_recheck_edge_promote_gate.py` | **exit 0**：`edge_promote=False`；**剔除 3 条** invalid（`backtest_status=invalid`，degenerate_shadow 累积）；有效裁决 **1**，R1 **1/30**，`INSUFFICIENT_DATA` | ✅ 冷启动预期 |
| 健康评分 | **0/100**（第 **14** 轮），扣分构成 `P1=7×3 / P2=61×1 / P3=155×0.5`（O-82 根因=扣分层算术） | ⚠️ O-82 观察 |

---

## 7. 本轮新发现

### O-103（新增，🟡 报告层语义缺陷）「共识覆盖率」可 >100%，本期 112% / 平均 102%

| 证据 | 位置 |
|---|---|
| 邮件正文：`个位: … 一致性=medium 覆盖=**112%**`；`**平均共识覆盖率: 102%**` | `data/archive/reports/email_2026282.html`（覆盖=112% ×1、覆盖=100% ×4） |
| 渲染侧 | `src/app/analyze_and_send.py:175` `tail += f"  覆盖={cov * 100:.0f}%"`；`:190` `平均共识覆盖率` |
| 计算侧 | `src/app/auto_scheduler_v8.py:8073-8074` `coverage = len(majority_top8) / 8.0` |

**根因**：`majority_top8` = 在 ≥⌈n/2⌉ 轮 top-8 中出现过的数字集合，其基数可为 **8~10**；除以固定 8 即得 >1 的「覆盖率」。9/8=1.125 ⇒ 112%。这是**分母语义错配**（集合基数 / 固定槽位），非随机波动。

**本轮处置**：**仅登记，不改代码**。理由：正确语义有两种互斥解释（a 分母改 10 → 90%/100%；b 分母保持 8 但分子改为「推荐 8 码 ∩ majority」→ 恒 ≤100%），二者对客户阅读口径影响不同，属「判据/展示语义」类改动，按 §8 纪律不在复检轮内拍板。**不影响预测、归档、邮件送达**（JSON 字段 `consensus_coverage` 不变，`knowledge_graph` 消费方不受影响）。
**建议 patch（下轮待确认后执行）**：`analyze_and_send.py:175` 改为 `共识数字={len(maj)}个（10 码中 {len(maj)/10*100:.0f}%）`，`:190` 同步；一处改动、纯展示层、可回滚。

---

## 8. 观察项与统计口径

| 项 | 本轮值 | 趋势 |
|---|---|---|
| O-82 健康评分 | **0/100**（第 14 轮） | 未改善（根因=扣分层算术，需立项） |
| O-86 logger 缺口 | 口径① 20 vs ② 28（差 8） | 差值收窄（上轮 20 vs 41） |
| O-23 COPULA-RAMP / TOPK-MARGIN | **各 5 次**（双双贴顶，第 **9** 轮） | 结构性上限，保留观察 |
| O-35 最薄 margin | **ge 2.040e-03**（8th .08777 / 9th .08573） | 明显厚于上轮 wan 1.574e-04 |
| O-46 名次信号 | `n=290/58 期`，`final z=+1.06`，`peak +1.84`，`MC p=0.13258`，T1–T4 BH-q 全 >0.63 | 未达门 |
| O-74-D | 审计首轮即 GATE_PASS（连续 **9** 轮） | 建议人工受控故障注入 |
| O-99 ② | `consistency=0.0`，计数 **1/30** | 未累计 |
| O-98 | `direction_admission_shadow` 1476.8s 卡、零日志（CPU 在跑） | 常态，勿误判挂死 |
| 对账 2026281（仅记录，不作结论） | Top-8 **2/5**；名次 qian 5 / bai 5 / shi 3 / wan >8 / ge >8 | — |

> ⛔ Top-8 期望命中率是数学恒等 0.80，**禁止**用「命中 X/5」下结论；校准方向须 ≥100 期（`MIN_PERIODS_FOR_VERDICT=100`，当前 58 期）。

---

## 9. 成本口径（禁 70.6% 复现）

| 项 | 实测（`cycle_cost_audit.py --log <本轮日志>`） |
|---|---|
| 轮次切分 | 检出 2 轮，本轮起点行 240787，本轮 wall **24145s** |
| **真·特征工程** | **229 次调用（全量 217 / 命中 12）= 6581.3s = 27.3% wall**，p50 **30.1s** |
| `[OPERATION_SUCCESS] FEATURE_ENGINEERING` | 40 次 / 34608.8s ⇒ **训练 6 模型×5 位置整段**，非特征工程（标签纠错已生效） |

---

## 10. 修复/改动台账

| 项 | 动作 | 结果 |
|---|---|---|
| A 类学习产物 | `commit_learning_artifacts.py --apply` | 提交 `31a1ab5`（4 文件），未 push |
| 代码改动 | **无**（本轮未改任何生产 .py） | — |
| 新登记 | **O-103**（共识覆盖率 >100%，登记待语义确认） | 见 §7 |
| 收尾环境检查 | `logs/pre_cycle_audit_run.lock` 0B 属常态残留（mtime 10-17，非本轮）；`logs/pre_cycle_audit.lock` **不存在**；无一次性计划任务残留；`pre_cycle_audit_exit.json` 未被本轮覆盖 | ✅ 环境无污染 |

---

## 11. 结论

- **🟢 通过**：24/24 任务完成，0 超时 0 失败，INNER 0/0，Traceback 0，ERROR 仅 O-101 诚实标记。
- 交付链路全绿：归档 2026282 `maxdiff=0`、`top_k 5/5`、ΣP 0.8253–0.8358、契约 171、报告未破版、覆盖保证说明齐全、邮件双证据（2 行 + lock sent）。
- 统计侧诚实：哨兵 `NO_INFORMATION`（LLR 继续下行）、O-46 未达门、O-99 未累计、写回四门未开。
- 唯一新增问题为**报告层语义**（O-103，覆盖率 112%），不影响预测与送达，已登记待确认语义后一行修复。
- 审计 defer 收敛至 **31.1 min**（历史最优），GATE_PASS 首轮达成。

**下轮必查**：① O-103 语义定稿与 patch（若客户未指示，按「分母 10 + 显式数字」默认执行）；② 下次 pytest 真失败时验 O-97 五项（用例名/原文尾段/时间戳副本）；③ edge gate invalid 累积是否影响 R1 有效数；④ O-35 最薄位是否维持 >1e-3；⑤ 哨兵 LLR 是否继续下行、watching 是否仍 ge；⑥ O-99 计数是否仍停滞在 1/30。
