# PL5 日循环复检报告 · 2026-10-24（周期 cycle_date=2026-10-23，预测目标期 2026283）

> 复检窗口：2026-10-24 06:20–07:05（本机本地时间）
> 本轮主链：`logs/daily_cycle_run_PROD_20261023.log`，最后一个 banner **23:09:05**；
> `workflow_state.json:start_time = 2026-10-23T23:09:06.231411+08:00`（交叉校验差 **1s** < 120s ✅）
> 数据末尾期号 **2026282** / 预测目标期号 **2026283**（配对串实测 6 处全为 `2026282 → 2026283`，差恰 1 ✅）

---

## 🔴 首屏：本轮唯一故障 + 已修复

| 项 | 内容 |
|---|---|
| **故障** | `signal_gate_sweep` **FAILED**（24 任务中 23 completed + 1 failed，`workflow_status=failed`） |
| **根因** | 工作树把 `signal_gate.DEFAULT_GATE_MODE` 定为 `"max"` 后，`_evaluate_max_stat` **刻意**把 `perm.p_perm` 置 `None`；而 `src/app/auto_scheduler_v8.py` 仍把小数位格式符直接套在 `result['perm']['p_perm']` 上 ⇒ `TypeError: unsupported format string passed to NoneType.__format__` |
| **爆炸半径** | ① 任务 FAILED ⇒ `workflow_status=failed`；② guard 判 pipeline DOWN ⇒ **6 连败打满 `logs/restart_cap.json` 日上限 6/6**（05:47 起每分钟报 `manual attention needed`）；③ 故障点之后的**「检测架构 v1 sweep」整轮从未执行**（本轮日志 0 条 `[检测]`） |
| **已修复** | commit `1334b4d`（本地，未 push）：完成日志改走 None 安全格式化助手 `_fmt_num`，并补出 max 模式判定量 `p_max/max_stat/null_q95/MDE` |
| **验证** | `task_signal_gate_sweep` 真身调用 **返回 True**；检测架构 sweep 恢复产出 4 条；`pre_deploy_smoke` exit 0；ruff 与备份基线**逐码一致**；新增回归锁 `test_o104_...` 4 passed；定向 `test_signal_gate_max_stat.py` 35 passed |

### ⚠️ 次生风险（未处置，需知晓）
`logs/restart_cap.json = {restart_day: 2026-10-24, restart_count: 6}` 已打满。
⇒ **今日 22:00→24:00 期间若 pipeline DOWN，guard 不再自动重启**，只告警。
**未清零计数**（清零=抹掉本轮真实故障证据）。主链由 `PL5_*` 计划任务 22:00 拉起，非仅靠 guard；且修复已落地，同因复发概率低。

### ⚠️ 工作树漂移（exit 2）
| 项 | 值 |
|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath`（实测，非假设）；remote **空**；**未 push** |
| 生产 .py 未提交改动 | `src/core/adaptive/signal_gate.py`（mtime 2026-10-23 17:14:19，**已被本轮加载**） |
| 判定 | ❌ 漂移 —— 本轮故障正源于此（未提交代码进入生产）。⛔ 本脚本只检测不改；自动 commit 工作树属红线 |
| 建议 | 人工确认后入库 `src/core/adaptive/signal_gate.py`（+563/-86，检测架构 v1 主体） |

---

## 1. 主链结束状态

| 指标 | 值 | 判定 |
|---|---|---|
| `workflow_state.tasks` 长度 | **24**（现测） | 与 10-22/10-23 一致 |
| completed / failed | **23 / 1** | ⚠️ |
| 四段式 | 主链执行 0 / 复用 23 / 未执行(槽位超时) 0 / **失败 1** | ⚠️ |
| `[INNER-FAILED]` | **0** | ✅ |
| `[INNER-DEGRADED]` | **0** | ✅ |
| Traceback | **0** | ✅ |
| `scheduler_v8_status.json` | 与四段式一致（signal_gate_sweep FAILED） | ✅ |
| `retry_count` | `signal_gate_sweep.retry_count=3`（成功后归零会抹证据，失败史只能回日志） | ⚠️ 已回日志取证 |

> 说明：本轮主链在 05:41:32 判「单次流程执行失败」退出；guard 随后 6 次重启均因同一缺陷再次失败（详见首屏）。
> **W=1 且已定位根因并修复**：本轮 ERROR 共 2 条（口径①），**同属一个根因**，无第二个故障源。

## 2. 产出齐全性（目标期 2026283）

| 检查项 | 结果 | 证据 |
|---|---|---|
| 归档条目 | ✅ | `data/archive/prediction_archive.json[2026283]`，5 位置（wan/qian/bai/shi/ge） |
| `top_k ≡ argsort(-fused_probs)[:8]` | ✅ 5/5 | 逐位比对通过 |
| 归档比对 maxdiff（硬门 1.5e-4） | ✅ **0.00e+00** | `probabilities[i] vs round(fused_probs[top_k[i]],4)` |
| ΣP（0.81–0.87） | ✅ **0.8301 – 0.8604** | 未越界，无需触发 §2.1 |
| 契约 171 列 | ✅ **171** | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols`（pickle 实测） |
| 邮件 HTML | ✅ `data/archive/reports/email_2026283.html` 45810B | section 5/5、div 307/307 **未破版** |
| 覆盖保证说明 | ✅ | 「单位置命中概率 80%（=8/10），五位同时命中 32.77%，与模型/算法无关」原文在 |
| **邮件送达双证据** | ✅ | ① `grep -c "邮件发送成功"` in 主链日志 = **2 行（=1 次）**；② `logs/email_send_lock.json` = `{period:2026283, status:"sent"}` |
| 配置 `email_send_time` | 21:16（工作树值） | 引用已注明 |
| `fusion_trace.jsonl` 本期 | ✅ **+5 行** | `mix_weights = {fused:0.35, voted:0.65, consistency:0.0}`（与 10-23 一致） |

> ⛔ 报告口径更正：ΣP 指 **top-8 `probabilities` 之和**（10 个 `fused_probs` 之和恒 ≈1.0，不可用作判据）。
> 单日志含 6 轮：本次「邮件发送成功」计数已定位到最后一次（05:41:21，本轮窗口内）。

## 3. 数据新鲜度

| 项 | 值 |
|---|---|
| `check_prediction_archive_continuity.py` | **exit 1**（常态） |
| 台账范围 | 2026070–2026283（209 条） |
| 断号 | **恒 5 期**：2026190 / 2026202 / 2026203 / 2026224 / 2026233（**未增加** ✅） |
| 落后 | **无**（本轮预测已入库）✅ |
| 对账 | 2026282 已对账（仅记录）✅ |

## 3.5 信息哨兵（只读，直接取码）

**n=59 / σ̂=0.008870 / LLR(μ1=.110) = −35.640 / NO_INFORMATION / BF01≈19.1 / watching=ge**

- exit **0**（无信号），未触上界，无需首屏标红。
- 对比 10-23 基线（n=58 / −34.631 / BF01≈18.9）：**LLR 继续下行**，BF01 走强 ⇒ 与「无可检出信息」一致。
- `sigma_drift_suspected` 未触发 ⇒ 无需分段重算。
- ⛔ 单侧未做多重比较，**不宣称「发现信号」**。

## 3.6 A 类学习产物入库

**已入库 `fd152c2`**（`commit_learning_artifacts.py --apply`，exit 0，未 push）：

| 文件 | 字段变化 |
|---|---|
| `models/best_feature_config.json` | last_updated 2026-10-23T01:05:57 → 2026-10-24T01:12:32 |
| `models/best_hyperparams.json` | best_cv_score 0.10399037 → 0.10304281 |
| `models/data_version.json` | record_count 7756→7757；latest_period 2026281→2026282；data_hash c6e916d2→241ca811 |
| `models/strategy_combo_weights.json` | keys=6；top3 rfe_features 0.3931 / default 0.1652 / stacking_dominant 0.1410 |

非 A 类改动（**不提交，仅列出**）：config/*、models/*_state.json、tests/*、deliverables/* 等 46 项（另有 `src/core/adaptive/signal_gate.py` 待人工裁决）。

## 3.7 任务22 `learning_artifact_sweep`（主链内只读，复检只验结果）

**exit=0 / A=5(有效5) B=26 M=2 / STABLE / w_L1=0.00689 / sum_p2=0.104241**

| 四项必查 | 结果 |
|---|---|
| ① 日志含 `【任务22】学习产物观测` 且 `[LAO]` 中文无乱码 | ✅ 288963 / 288966（「采集 A=5(有效 5) B=26 M=2 period=2026282」） |
| ② `tasks['learning_artifact_sweep'].result.exit_code == 0` | ✅ |
| ③ `logs/oc_learning_artifacts_history.jsonl` 每轮 +1 | ✅ 6 → **7** |
| ④ `logs/oc_learning_artifacts.json:generated_at` 落本轮窗口 | ✅ **2026-10-24T05:41:31** |
| ⛔⛔ `writeback.landable_any` | ✅ **false**（`enabled_actuators=[]`、`sea_registered_candidates=[]`、`env_switch=0`、`apply_enabled=false` ⇒ 四门全关） |

补充：n_period=59 / Brier=0.090375 / SPRT=NO_INFORMATION(LLR −35.64) / 校准=INSUFFICIENT_PERIODS。
四项收敛指标**只判稳定不判好坏**：w_l1_delta_last 0.00689（≤0.25 ✅）、sum_p2_streak_rising 0、brier_rollsd 1.7e-05（≤0.008 ✅）⇒ STABLE。

## 3.8 待决策项开闸判据复核

| 项 | 判据 | 本轮 | 结论 |
|---|---|---|---|
| ② O-99 归一化 | ≥100 期内 consistency>0 期数 ≥30 ∧ same_set_ratio<0.95 ∧ 置换 p<0.05 | `mix_weights.consistency=0.0` ⇒ **不计数** | **未达门（累计仍 1/30）** |
| ③ 写回通道 | 四门任一被动即告警 | 四门一格未动，`landable_any=false` | **保持关闭** ✅ |
| ④ itransformer | 配对差 −0.000228，置换 p=**0.0934** > 0.05 | 未重算（判据复核） | **不做** |
| ⑤ λ 收缩 | n_period ≥ 100 | n=**59** | **不做** |
| ⑥ 特征工程缓存 | 满收益需 4.06GB 常驻 / 本机 7907MB | 条件未变 | **不做** |

## 4. 错误扫描（两种口径，禁止混用）

| 口径 | 范围 | ERROR 数 | 明细 |
|---|---|---|---|
| **① 主链文件内** | 按最后一个 banner 切出本轮 | **2** | `信号门控扫描异常(非阻断): unsupported format string passed to NoneType.__format__`；`任务 signal_gate_sweep 执行失败`（**同一根因**） |
| **② 完整探针窗 22:20–07:05** | `_recheck_systemlog_scan.py` | **84** | `restart cap (6) reached` ×54；`pipeline down but daily restart cap reached (6/6)` ×11；signal_gate 失败 ×7+×7+×4；`pipeline DOWN -> restarting` ×1；复检探针自身 ×1 |

- ⛔ **O-86 仍然成立**：主链漏接 3 组 logger（`cpp_core.pl5_core` / `monitor.agent_monitor` / 资源告警），**口径①恒少于口径②**（本轮 2 vs 84）。「主链无告警」必须注明是口径①。
- WARNING 31 条（口径②）：`agent_framework 未安装（可选依赖，良性）`、`C++ 核心未编译回退 Python（良性）`、O-15 TOPK-MARGIN、O-23 COPULA-RAMP。
- 无 CRITICAL。无裸 except 新增。
- ⛔ 定性：`restart cap` 一族是**本轮故障的次生后果**，非独立故障。

## 5. 自愈层

| 项 | 结果 |
|---|---|
| `pl5_guard.py` | **1 实例**（pid 9988，ppid 15532=conhost，托孤放行）✅ |
| `pl5_keepalive.py` | **1 实例**（pid 4848）✅ |
| `cycle_sentinel` | 0 实例（设计内）✅ |
| `find_pipeline_pid()` | **None**（主链已结束，符合预期）✅ |
| `_recheck_selfheal_freshness.py` | **exit 0** ✅（guard/keepalive 均晚于 monitor/*.py） |
| `restart_cap.json` | **6/6 已打满**（日上限 6）⚠️ |
| 审计 defer 窗口 | **1242s = 20.7min**（22:45→23:05:57 复述）⇒ **历史最优**（前值 10-23 31.1min / 10-22 77.7min / 10-21 44min）✅ |
| defer 日志字段 | ✅ 齐备 `blocked=False reason=pre-cycle audit running valid_until=- lock_pid=15612 lock_age=848.6s defer_held=1242s` |
| 计划任务 | **4 项**（`PL5_PreCycleAuditGate` / `PL5_PreLaunch_FreeMemory` / `WB_DataCycleSentinel` / `WB_WorkflowSnapshot`）✅ |
| ⛔ keepalive「陈旧」 | 未出现；检测器假阳性规则仍有效，**未据此触发重启红线** ✅ |

## 6. 审计门

| 项 | 结果 |
|---|---|
| `logs/pre_cycle_audit_exit.json` | `{status: finished, exit_code: 0, mode: real}` ⇒ **GATE_PASS** ✅（`note` 按需写入，缺省≠缺陷） |
| `results/pre_cycle_audit_20261023.md` | ✅ 含「**放行判定: GATE_PASS — 放行启动日循环**」 |
| 快照时点 | 报告 mtime **23:08:55** < 主链启动 23:09:05 ⇒ **启动前快照** ✅ |
| P3「过程监控」 | ✅ **pass**，`process_status=normal`、数据审计违规=0、PSI 五位置 = wan 0.0139 / qian 0.0145 / bai 0.0108 / shi 0.0255 / ge 0.0146（全 ok） |
| P3 Git 节真出数 | ✅ 修改 27 / 暂存 0 / 未跟踪 42 |
| Pytest（P3） | 收集 2322 / 通过 2318 / 失败 0 / 错误 0 / 跳过 4 ⇒ **无真失败** |
| ⛔⛔ O-97 | 因本轮 Pytest **无失败**（既非 DEGRADED 也非「失败 N」）⇒ ①③④⑤ **无触发点**，记「**待下次真失败验真**」 |
| ⛔ `PL5_AUDIT_INCONCLUSIVE_NONBLOCK` | 实测 `scripts/pre_cycle_deep_audit.py:627` 默认 **"1"（非阻塞）** ✅ 未被改回 0 / 未删除 |
| ⛔ 三条零放宽 | FAIL 恒 BLOCK / INCONCLUSIVE 必进 `G_ALERTS` / 报告须写「复检未执行」—— 本轮无 INCONCLUSIVE，规则未被触碰 ✅ |
| `edge_promote` 门 | `_recheck_edge_promote_gate.py` **exit 0**；config 值 False；**剔除 3 条** `backtest_status=invalid`（O-101 诚实态）；R1 = 有效裁决 **1/30** ⇒ INSUFFICIENT_DATA（预期）✅ |
| ALERT_PARAM_NOT_PERSISTED | 台账 `logs/self_learning_param_changes.jsonl` 本轮无新增告警（审计报告：「近 48h 0 条」）✅ |

## 7. 本轮自动修复台账（2026-09-25 全权授权）

| # | 动作 | 文件 | 前置闸门 | 护栏 | 结果 |
|---|---|---|---|---|---|
| 1 | O-104 None 安全格式化 | `src/app/auto_scheduler_v8.py:4291-4321`（+29/-4） | ① tasks 已终态 ✅ ② 无 pipeline 进程 ✅ ③ 距 21:55 充足（06:40）✅ | 备份 `backups/20261024_064031_auto_scheduler_v8.py`；py_compile ✅；ruff 与基线**逐码一致**（I001/F401/I001/W292 共 4 项）✅；定向验证 ✅；`pre_deploy_smoke` exit 0 ✅ | commit **1334b4d**（本地，未 push） |
| 2 | 回归锁 | `tests/unit/test_o104_signal_gate_none_fmt_lock.py`（新建，4 passed） | 同上 | 只锁不测行为 | 同上 |
| 3 | A 类学习产物入库 | 4 个 models/*.json | §3.6 唯一授权例外 | 脚本硬边界 7 项 | commit **fd152c2**（未 push） |

**环境清洁收尾**：`pre_cycle_audit_run.lock` 0B 残留（历史常态，未新增）；未创建一次性计划任务；`exit.json` 未被覆盖；无 push；remote 恒空。

**副作用如实记录**：定向验证真实调用了 `task_signal_gate_sweep`，
⇒ `logs/signal_gate_ledger.jsonl` 追加 2 行（同型数据）、`models/signal_gate_state.json` **仅 `updated_at` 变化**（14 字段逐一比对，其余全等）⇒ 无需回滚。已备份 `backups/20261024_064142_*`。

## 8. 成本与耗时（⛔ 成本口径铁律）

| 项 | 本轮 | 上轮(10-23) | 判据 |
|---|---|---|---|
| wall（主链 TASK_SCHEDULE） | **23546.1s (6.54h)** | — | — |
| ⛔ 标签 `FEATURE_ENGINEERING` 20 次 16983.5s | **72.1% —— 是「训练 6 模型×5 位置」整段，不是特征工程** | 同 | ⛔ 报告禁用「特征工程 70.6% wall」 |
| ✅ 真·特征工程（`V10.0 特征工程完成[:（缓存）]`） | **208 次（全量 197 / 命中 11）= 6045.2s = 25.7% wall，p50 30.5s** | 229 次 / 6581.3s / 27.3% / p50 30.1s | 基本一致 ✅ |
| EMAIL_SEND | 40.1s | — | — |
| 交付口径（启动→send_report） | **23535s / z = +2.84** | 22652.2s / z=+1.23 | ⚠️ **\|z\|>2** |
| 全流程口径（含尾任务） | **23546s / z = +2.86**；含 guard 重启尾巴 23846s / z=+3.40 | 24143.4s / z=+3.95 | ⚠️ 同上 |

⛔ 基线 均值 21974.5 / sd 549.8 ⇒ **|z|<2 判非回归**。本轮两个口径 **z≈+2.85 > 2** ⇒ 记为**疑似回归，单独立项**（不在复检轮内仓促定稿；不排除是 signal_gate 失败+6 次重启的连带开销）。

## 9. 观察项清单（滚动）

| ID | 状态 | 本轮 |
|---|---|---|
| **O-104** 🔴 **[新·已修]** | signal_gate_sweep None 格式化 FAILED ⇒ 6 连败打满重启上限 | 见首屏；回归锁已落 |
| O-103 🟡 | 邮件「覆盖=112%、平均 102%」 | **本轮未复现**（邮件中无 112%/102%）。语义定稿仍待客户：候选 patch = `auto_scheduler_v8.py:8073-8074` 分母改 10 + 显式数字 |
| O-97 🟢 | 三缺口 + 缺口A兜底 | 本轮 Pytest 无失败 ⇒ 五项**无触发点**，待下次真失败验真 |
| O-101 🟢 | 影子臂≡基线 ⇒ invalid 不计 R1 | 本轮**剔除 3 条**，R1 1/30 |
| O-82 🟡 | 健康评分 0/100 | 连续 **15** 轮（P1 7×3 + P2 61 + P3 155×0.5 + Ruff 189 + BUG 模式 7） |
| O-95 🟡 | 9 项立项 | ① O-88 凭据差 commit 仍未做（建议人工）② O-86 补接 3 组 logger 仍未做 |
| O-23 🟠 | COPULA-RAMP ∧ TOPK-MARGIN 双双贴顶 5 | 连续 **10** 轮 ⇒ 保留观察 |
| O-35 🟡 | 最薄位 margin | 本轮 **shi 1.111e-04**（上轮 ge 2.040e-03）⇒ 更薄，仍属诊断量非故障 |
| O-46 🟡 | z / MC p | `logs/o46_rank_signal.json` mtime 2026-10-23 06:22，**本轮未更新**；沿用 z=+1.06 / MC p=0.13258，未达门 ⇒ 需立项确认是否应每轮产出 |
| O-74-D 🟡 | 已落地·待实战 | 连续 10 轮首轮即成功 ⇒ 建议人工受控故障注入 |
| O-98 🟡 | `direction_admission_shadow` 零日志 | 本轮 SUCCESS（未卡死） |
| O-86 🟡 | 主链漏接 3 组 logger | 口径①2 vs 口径②84，仍然成立 |
| **重启上限（新）** 🟠 | `restart_cap.json` 6/6 | 今日 22:00–24:00 无自动重启窗口，见首屏风险 |

## 10. 下轮必查（10 条）

1. **22:00 那轮 `signal_gate_sweep` 是否 SUCCESS + 是否出现 `[检测]` 行**（O-104 修复实战验真）
2. `restart_cap.json` 是否跨日重置为 0（restart_day=2026-10-25）
3. 工作树 `src/core/adaptive/signal_gate.py`（+563/-86）是否人工入库
4. 下次 pytest 真失败 ⇒ 验 O-97 五项（①③④⑤）
5. 周期耗时 z 是否回落 <2（本轮 +2.85）；若持续 >2 需立项判基线
6. 断号仍 5 期 + 过程监控 PSI/快照时点
7. 哨兵 LLR 是否继续下行、watching 是否仍 `ge`
8. 任务22 四项 + `landable_any` 恒 False
9. 真·特征工程 ≈25.7% wall（⛔ 禁 70.6%）+ `fusion_trace.jsonl` 每期 +5 行 + O-99 计数（仍 1/30）
10. O-103 是否复现「覆盖 112%」；O-46 是否恢复每轮产出

---

**提交链（均未 push）**：…→ 31a1ab5 → 561c5a1 → **fd152c2**（A 类入库）→ **1334b4d**（O-104 修复）
