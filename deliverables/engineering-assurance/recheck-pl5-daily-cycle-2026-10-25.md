# PL5 日循环复检报告 · 2026-10-25（预测目标期 **2026284**）

> 生成：2026-10-25 06:57（无人值守自动复检）｜仓库 F:/PL5 ｜分支 `fix/dtz-stage1-nonhotpath` ｜remote 空 ｜**未 push**
> 数据末尾期号 **2026283**（`data/raw/pl5_history.txt` 末行）｜预测目标期号 **2026284**
> 主链日志 `logs/daily_cycle_run_PROD_20261025.log`（banner **00:00:47**）＋ 本轮起点段 `logs/daily_cycle_run_PROD_20261024.log`（banner **23:20:57**）

## 结论

🟠 **有条件通过** —— 交付 9/9 全绿、24/24 任务 completed、0 独立新故障；
但 **restart_cap 6/6 的次生爆炸半径首次实证兑现**：主链 23:29 静默退出后自愈被锁 31min，周期整体推迟 **37.6min**。

---

## 0. 首屏（必读）

| # | 事项 | 实测 | 判定 |
|---|------|------|------|
| 1 | **工作树漂移** | `_recheck_worktree_drift.py` **exit 2**；生产路径 .py **1 个** `src/core/adaptive/signal_gate.py`（+563/−86，mtime 10-23 17:14）**已被本轮加载** | ⚠️ 未提交代码在生产运行（与 10-24 同一笔，仍待人工裁决；⛔ 本轮未自动 commit） |
| 2 | **重启配额次生效应** | 10-24 打满 `restart_cap 6/6` ⇒ 23:29 主链消失后 guard 每 60s 报 `restart cap (6) reached today -> wait for next 22:00 launch`，**直到 00:00 跨日重置**才于 **00:00:47** 拉起（restart #1） | 🔴 **31min 无自愈窗口**（10-24 预警的爆炸半径 → 10-25 实际发生）；⛔ 计数未清零（保留证据） |
| 3 | **静默退出成因未定** | 10-24 日志止于 23:23:12「执行任务: evaluation」，进程 14736 于 23:28:41 仍 alive、23:29:43 已消失；**无 traceback、无 ERROR、Windows 应用事件日志无记录** | 🟡 登记 **O-106**（guard 拉起未加 `-u`，崩溃尾部可能被 stdout 缓冲吞掉） |
| 4 | ΣP 贴近下沿 | 2026284 五位 ΣP **0.8115–0.8191**（shi 最低，距 N-2 下沿 0.81 仅 **+0.0015**） | 🟡 未跌破，但余量极薄，下轮起重点盯 |

---

## 1. 前置自检

| 项 | 实测 |
|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath`（实测，非 master） |
| remote | 空（`git remote -v` 无输出）→ 结构上不可能 push |
| 改前 git log | `745fc0d` / `f368b92` / `3ed35a6`（10-24 校准层 F-11 + O-105 落盘接缝，已提交） |
| 漂移 | **exit 2**：已跟踪改动 27（.py 5 / 生产路径 .py 1）、未跟踪 21、diff +22322/−4854 |
| 启动时刻交叉校验 | workflow_state.start_time `2026-10-24T23:21:02` ↔ 10-24 日志末 banner `23:20:57` ⇒ **Δ5s** ✓（10-25 日志 00:00:47 banner 是同日重启，非新轮） |

---

## 2. 主链结束状态（§1）

| 指标 | 实测 |
|---|---|
| `workflow_state.json` | `workflow_status=completed`；`len(tasks)=**24**`（现测）；**24/24 completed** |
| retry_count>0 | **无**（成功后归零，失败史需回日志 —— 本轮日志亦无重试记录） |
| 四段式 | **主链执行 7 / 复用回调链 17 / 未执行(槽位超时) 0 / 失败 0** |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** ✓ |
| Traceback | **0** |
| `logs/scheduler_v8_status.json` | `last_run_success=true`、`24/24`、`last_failed_tasks=[]` |
| 收尾时刻 | 06:53:52（`learning_artifact_sweep` 完成） |

任务时间轴（关键节点）：`evaluation 00:00:48→00:44:39`（重启后重跑）、`training →02:01:28`、三次佐证 02:03→04:01、`deep_strategy_optimization 04:01:45→05:44:56`、`prediction_preview 05:44:57→06:27:03`、`send_report 06:28:46→06:29:25`、`direction_admission_shadow 06:29:35→06:53:48`。

---

## 3. 交付齐全性（§2）

| 检查 | 实测 | 判定 |
|---|---|---|
| 归档条目 2026284 | 存在（`data/archive/prediction_archive.json` 顶层键） | ✅ |
| `top_k` ≡ `argsort(-fused_probs)[:8]` | 五位 **5/5 一致** | ✅ |
| `probabilities` ↔ `fused_probs` | 逐位 `maxdiff=0.0`（硬门 1.5e-4） | ✅ |
| ΣP（8 个 probabilities 之和） | wan 0.8149 / qian 0.8191 / bai 0.8171 / shi **0.8115** / ge 0.8175；区间 **0.8115–0.8191**（判据 0.81–0.87） | ✅（余量薄） |
| 邮件 HTML | `data/archive/reports/email_2026284.html`（34,616B，06:29） | ✅ |
| 邮件双证据 | `grep -c "邮件发送成功"` = **2 行 = 1 次**；`email_send_lock.json` = `{period:2026284, status:sent}` | ✅ |
| 覆盖保证说明 | 含「单位置 80%（=8/10）」「五位 32.77%（=0.8^5）」「由组合数学决定、**与模型/算法无关**」 | ✅ |
| HTML 未破版 | section 5/5、div 157/157 开闭相等 | ✅ |
| 特征契约 | `models/enhanced_predictor_v10.pkl` **顶层** `feature_cols` = **171 列** | ✅ |
| `email_send_time` | **21:16**（工作树 `config/scheduler_config_v8.json:7`） | ✅ |
| 融合权重 | `fusion_trace.jsonl` 2026284 **+5 行**（累计 25）；`mix_weights = fused 0.65 / voted 0.25 / consistency 0.0` | ✅ |
| O-103 复现（覆盖=112%/102%） | **未复现**（邮件中 `112%`/`102%` 各 0 次）—— 连续 2 轮未复现 | 🟡 |

> 万位 `top_k=[2,7,8,4,1,6,9,3]` —— 10-24 前长期被排除的 2/7 已回到 top-1/top-2，与 F-11 校准层上线一致。

---

## 4. 数据新鲜度与信息哨兵（§3 / §3.5）

| 项 | 实测 |
|---|---|
| 配对串 | 数据末尾 2026283 → 预测目标 2026284，**相差恰 1** ✓ |
| 连续性脚本 | exit 1（常态）；断号 **恒 5 期**（2026190/2026202/2026203/2026224/2026233）未增加；**落后 = 无** ✓ |
| 哨兵 | `n=60 / σ̂=0.008894 / LLR(μ1=.110)=−34.750 / NO_INFORMATION / BF01≈18.3 / watching=ge` |
| 哨兵趋势 | 较上轮 −35.640 **回升 +0.89**（仍处深负区）；`exit 0`，未触上界 |

> 单数字 MDE 仍 ≈0.95pp 量级；本轮结论仅「未检出可检出信息」，不得表述为「证明均匀」。

---

## 5. A 类入库 / 任务22 / 待决策项（§3.6–§3.8）

| 项 | 结果 |
|---|---|
| **§3.6 A 类入库** | **commit `a63d1e1`**（4 文件：best_feature_config / best_hyperparams / data_version / strategy_combo_weights）；data_version 7757→7758、2026282→2026283；无 push |
| **§3.7 任务22** | `exit=0 / A=5(有效5) B=26 M=2 / STABLE / w_L1=0.04262 / sum_p2=0.104234 / landable_any=False`；`[LAO]` 中文无乱码；history 7→8 行；`oc_learning_artifacts.json` generated_at `06:53:52` 落在本轮窗口 |
| §3.7 判据真源 | ⚠️ `models/observability_center_state.json` **mtime 2026-10-20 17:50**（`built_at` 同），`learning_artifacts.period=2026278` ⇒ 该文件 5 天未刷新；`landable_any=False` 结论仍成立（结构性零落地、白名单空、配置未动）→ 登记 **O-106②** |
| **§3.8②** O-99 归一化 | 本轮 `consistency=0.0` **不计数** ⇒ 累计仍 **1/30**（未达门） |
| **§3.8③** 写回通道 | 保持关闭（`enabled_actuators=[]`、`env_switch=0`、`apply_enabled=False`） |
| **§3.8④** itransformer | 不做（配对差 −0.000228 / 置换 p=0.0934 未过） |
| **§3.8⑤** λ 收缩 | 不做（n_period=**60** < 100） |
| **§3.8⑥** 特征工程缓存 | 不做（满收益需 4.06GB 常驻 / 本机 7907MB） |
| **N-1 校准层落点** | **OK（exit 0）**：`fusion_trace` 25 行 / 启用后 5 行 / 带 calib 5 行；`raw_scores` mean max `p_itransformer=0.3016`（≈0.30，**F-1 未复发**）；归档 ΣP 0.8115–0.8191 |
| **N-3 p_voted** | 未达门：n=69、`p_fwer=0.0722`>0.05、MDE80 0.0171>观测 0.0098、达标需 ≈211 期 |
| edge_promote | exit 0 / `INSUFFICIENT_DATA`；剔除 3 条 `invalid`；R1 有效裁决 **1/30** |

---

## 6. 错误扫描（§4，双口径不可混用）

| 口径 | ERROR | WARNING | CRITICAL | 定性 |
|---|---|---|---|---|
| **① 主链文件内**（10-25 日志全量） | **1** | **15** | 0 | ERROR 唯一 1 条 = `[M2影子] 卡 DC-20261025-K1-8d860ac9 裁决无效(degenerate_shadow)` —— **O-101 诚实标记**，非故障；WARNING 全为 `[O-23]COPULA-RAMP`(5) / `[O-15]TOPK-MARGIN`(5) / torch 缺失(1) / M2 影子(1) 等诊断量 |
| **② 完整探针窗 22:20–07:05** | **78** | **27** | 0 | **77 条 = restart cap 一族**（64 条 guard `restart cap (6) reached` + 13 条 sentinel `pipeline down but daily restart cap reached (6/6)`，全部 22:20–23:59 的 10-24 遗留配额）＋ **1 条 O-101** |

- **INNER-FAILED / INNER-DEGRADED 双口径均 0/0**。
- 结论：**0 条独立新故障**；78 条 ERROR 全部归因到「10-24 O-104 打满配额」这一根因，不计为独立故障。
- O-86 口径差实证：①15 vs ②27（主链漏接 `cpp_core.pl5_core` / `monitor.agent_monitor` / 资源告警 3 组 logger）。

---

## 7. 自愈层（§5）

| 项 | 实测 | 判定 |
|---|---|---|
| guard | pid **9988**（唯一，2026-10-14 启动） | ✅ |
| keepalive | pid **4848**（唯一，2026-10-08 启动） | ✅ |
| cycle_sentinel 常驻 | **0 实例**（schtasks 每 5min 拉起，设计如此） | ✅ |
| `restart_cap.json` | `restart_day=2026-10-25`、`count=1`、`last_restart_at=00:00:47` ⇒ **跨日已重置**，但**当日已用 1/6** | ✅/🟡 |
| 审计 defer | 22:45:43→23:10:43 ≈ **25.0min**；guard 末条 `defer_held=1242s`，字段齐（`blocked=False reason=pre-cycle audit running valid_until=- lock_pid=7188 lock_age=832.6s defer_held=1242s`） | ✅ |
| `_recheck_selfheal_freshness.py` | **exit 0**（guard/keepalive 均晚于 `monitor/*.py` 最新改动 10-24 10:42） | ✅ |
| 计划任务 | PowerShell `Get-ScheduledTask` 实测 **4 项**：PL5_PreCycleAuditGate(22:45) / PL5_PreLaunch_FreeMemory(21:55) / WB_DataCycleSentinel(5min) / WB_WorkflowSnapshot(21:50)，全部 Ready、LastTaskResult=0 | ✅ |
| ⚠️ 结构性事实 | **无任何计划任务负责 22:00/23:2x 拉起主链**（实测 4 项均非 launcher）⇒ 主链首拉仍依赖人工/会话；guard 只在配额内兜底 | 🟡 建议立项 |

---

## 8. 审计门（§6）

| 项 | 实测 |
|---|---|
| `pre_cycle_audit_exit.json` | `status=finished`、**`exit_code=0`**、`mode=real`、updated_at 23:10:43 |
| 报告 | `results/pre_cycle_audit_20261024.md:5` = **`GATE_PASS — 放行启动日循环`** |
| 耗时/预算 | 22:46:00→23:10:43 = **24.7min** / 90min |
| DEBT / WARN | DEBT **2**（ruff_debt 89 项 / bandit_low 22 项，白名单）；WARN 2（均匀性扫描 i.i.d. 残留误报 / P5 RVR 0 修复） |
| Pytest 项 | **本轮审计无 pytest 条目** ⇒ O-97 五项**无触发点**（连续第 3 轮），记「待下次真失败验真」 |
| P3 报告出数 | `reports/daily/daily_check_2026-10-24.md`：过程监控 **pass**、PSI 五位置 `wan .0137 / qian .0144 / bai .0106 / shi .0259 / ge .0141`、Git 节真出数（27/0/47）；mtime **23:10 < 23:21 启动** ⇒ 启动前快照 ✓ |
| 健康评分 | **0/100**（P0=0×10 / P1=6×3 / P2=62×1 / P3=155×0.5）—— 第 **16** 轮（O-82） |

---

## 9. 成本与耗时（§7）

| 口径 | 实测 | z（基线 21974.5 / sd 549.8） |
|---|---|---|
| 交付（start 23:21:02 → send_report 06:29:25） | **25,703s** | **+6.78** |
| 全流程（→ 06:53:52 全终态） | **27,170s** | **+9.45** |
| 扣除 cap 黑屏 2,255s 后（交付 / 全流程） | 23,448s / 24,915s | **+2.68 / +5.35** |

**逐任务对比（本轮 vs 10-24）**：evaluation −84s、deep_strategy_optimization −65s、prediction_preview −16s、三次佐证 −30/−13/−19s、training **+33s**、其余 ±1s
⇒ **没有任何任务变慢**；超出基线的部分 = **2,255s 黑屏 + ~790s 任务间等待/槽位 + direction_admission_shadow 1,453s**。
⇒ 维持「疑似回归，单独立项」结论，**本轮不定稿**；新证据指向「非任务耗时（gap/槽位）」而非模型算力。

**真·特征工程**（`cycle_cost_audit.py --log`）：**211 次（全量 199 / 命中 12）= 5,984.7s = 24.7% wall，p50 29.9s**。
（`FEATURE_ENGINEERING` 标签 21 次 / 17,746.6s / 73.2% 是「训练 6 模型×5 位置」整段，**不是**特征工程。）

---

## 10. 观察项台账

| 编号 | 状态 | 本轮实测 |
|---|---|---|
| **O-106 [🔴 新]** | 登记 | ① guard `_launch` 的 stdout 重定向**未加 `-u`/`PYTHONUNBUFFERED`** ⇒ 进程被外部终止时最后 4–8KB 日志丢失，本轮静默退出因此无法归因；② `models/observability_center_state.json` **5 天未刷新**（built_at 10-20 17:50），而 §3.7 判据指向它 ⇒ 判据真源陈旧。⛔ 两项均属判据/可观测性语义，**不在复检轮定稿** |
| O-104 | 🟢 **实战验真通过** | `signal_gate_sweep` **SUCCESS**，出现 **4 条 `[检测]`**（marginal_pooled_recent p=0.5929 / top8_max_gate p=0.2309 / run_k1_pooled p=0.6768 / marginal_full_history p=0.0007 EXPLORATORY），无 NoneType 格式化异常 |
| O-101 | 🟡 持续 | 本轮 1 卡 `degenerate_shadow(max\|Δw\|=0)` 判 invalid、不计 R1（诚实态）；根治（卡生成器产出 `direction.model_weights`）仍待立项 |
| O-103 | 🟡 未复现 | 连续 2 轮未见「覆盖=112%/平均 102%」 |
| O-97 | 🟢 无触发点 | 审计无 pytest 条目（第 3 轮） |
| O-82 | 🟡 第 16 轮 | 健康评分 0/100（扣分层算术，非真实故障） |
| O-86 | 🟡 实证 | 口径① 15 vs 口径② 27 |
| O-23 | 🟠 第 11 轮 | COPULA-RAMP 五位置全贴顶（hits=1/1…5/5）；TOPK-MARGIN 同步薄 |
| O-35 | 🟡 | 最薄位 **shi 1.494e-04**（wan 6.099e-04 / qian 2.471e-04 / bai 5.063e-04 / ge 1.522e-04） |
| O-46 | 🟡 第 2 轮未更新 | `logs/o46_rank_signal.json` mtime 仍 **10-23 06:22**，需立项确认是否应每轮产出 |
| O-98 | 🟡 正常 | `direction_admission_shadow` 06:29:35→06:53:48 = **24.2min**、全程近零日志、CPU 100%（勿误判挂死） |
| O-74-D | 🟡 第 11 轮 | 重启 #1 后首轮即成功（建议受控故障注入） |
| O-95 | 🟡 立项 | ⑨ 项未动；O-88 凭据差 commit 仍在（`run_audit_clean.py` 属工作树未提交） |

---

## 11. 本轮改动与遗留

| 项 | 内容 |
|---|---|
| 代码改动 | **0**（无白名单修复触发；唯一 git 变更为授权 A 类入库 `a63d1e1`） |
| 新增登记 | **O-106**（① guard 崩溃日志缓冲 ② OC 状态文件陈旧），均**未改代码** |
| 环境收尾 | `logs/pre_cycle_audit.lock` **不存在** ✓；`pre_cycle_audit_exit.json` 未被覆盖 ✓；无新增计划任务 ✓；无临时文件残留（仅本报告 + 副本） |
| 遗留阻断 | `src/core/adaptive/signal_gate.py`（+563/−86）仍未入库 → **drift exit 2 将持续**，需人工裁决 commit 或回滚 |

**下轮必查（10 条）**：① `restart_cap` 是否回 0 且当日无新重启 ② drift 是否仍 2（signal_gate.py 是否人工入库）③ ΣP 是否跌破 0.81（shi 已仅 +0.0015 余量）④ O-106① 是否被采纳（guard `-u`）⑤ O-106② OC 状态文件是否仍陈旧 ⑥ 哨兵 LLR 是否重回下行 ⑦ 任务22 四项 + `landable_any` 恒 False ⑧ 真·特征工程占比是否仍 ≈25% ⑨ O-46 是否恢复产出 ⑩ 周期耗时 gap/槽位是否被立项拆解。

---

*报告：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-10-25.md`｜副本：`logs/recheck_2026284_20261025.md`*
