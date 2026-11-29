# PL5 日循环复检报告 — 2026-11-06（预测目标期号 2026296）

> 执行时刻：2026-11-06 06:20–06:4x（本机 UTC+8）｜分支：`fix/dtz-stage1-nonhotpath`（实测，非 master）｜remote：恒空，未 push
> 主链窗口：2026-11-05 23:10:51 → 2026-11-06 01:21:21，wall **7830.4s**（成本口径 7832s，带内 7500–9000s 第 8 轮）
> 本轮日志：`logs/daily_cycle_run_PROD_20261105.log`（182753 行 / 16.0MB，BANNER_COUNT=1 单轮）
> 数据末尾期号 2026295 → 预测目标期号 2026296（差恰 1）

## 0 结论

**🟠 有条件通过** —— 主链 26/26 全绿、产出齐全、审计 GATE_PASS、0 崩溃 / 0 ERROR / 0 Traceback。
本轮**零生产 .py 改动**、零缺陷修复，仅 A 类学习产物入库 `2000cc5`（4 个 models/*.json，未 push）。
两项需跟踪的观察项（均非本轮生产故障、均未改代码）：

| 项 | 状态 | 处置 |
|---|---|---|
| **O-132** ΣP(top8) 越上界 | **连续 3 轮成立**（11-04 / 11-05 / 11-06），达 §8 立项阈值 | 已定量定位根因 + 给出候选 patch；**判据重定稿单独立项，复检轮不改门限** |
| **O-62** 自愈层字节码陈旧 | `_recheck_selfheal_freshness.py` **exit 2**（历史已登记项再现） | 唯一破局=外部重启 guard，属**第 7 条红线**，不修、只登记，待人工授权 |

## 1 前置自检（§0）

| 判据 | 实测 | 结论 |
|---|---|---|
| 分支 / remote / git log -3 | `fix/dtz-stage1-nonhotpath`；remote 空；`f1d82b8` / `5b549e5` / `96fc7c1` | 合规 |
| `_recheck_worktree_drift.py --launch "2026-11-06 06:20"` | **exit 0**：生产路径 .py 0、启动前已改动 .py 0、「已进入生产：否」 | 无漂移 |
| 并行会话写入面 | git status 31 M（30 个 models/*.json + 1 个 config）+ 1 个未跟踪（上轮报告 .md） | 无覆盖动作 |
| config 单行 diff | `last_completed_period 2026292→2026295`，mtime 23:10:52 紧随主链启动 | 生产自写进度，非半成品 |
| 轮次切分 | banner `[23:10:50] PL5 V10.3 自动调度器` vs `workflow_state.start_time 23:10:51.556`，差 ~1.5s（<120s） | 有效，无需 exit 3 |
| 收尾复核 drift | A 类 commit 后 27 M / 1 ??，**exit 0** | 归零 |

## 2 主链终态（§1）

| 判据 | 实测 |
|---|---|
| `logs/workflow_state.json` | `workflow_status=completed`，`tasks` dict **26 全 completed**，`non_completed=[]` |
| finalize（日志 :182752） | `status=completed completed=26/26 pending_or_failed=[]` |
| 四段式末段（日志 :182731–182750） | 26 条 `✓ <task>: SUCCESS`；尾部「主链执行 26 / 复用 0 / 槽位超时 0 / 失败 0」 |
| Z / W 复核 | `logs/scheduler_v8_status.json`：`last_run_success=true` 26/26，`last_failed_tasks=[]`、`last_blocked_tasks=[]`、`last_timeout_tasks=[]` ⇒ Z=0 W=0 |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0**（主链全文件 grep -c） |
| 日志头部昨日轮残留 | 无（头部即本轮 23:10:50 banner，单轮） |

## 3 产出齐全性（§2）

| 判据 | 实测 | 结论 |
|---|---|---|
| 归档条目 | `data/archive/prediction_archive.json` 含 `2026296`，五位 `predictions[pos]` 齐 | ✅ |
| 邮件 HTML | `data/archive/reports/email_2026296.html`（44240B, 01:20） | ✅ |
| 邮件双证据 | `logs/system.log`「邮件发送成功」**2** 条 + `logs/email_send_lock.json` `{"period":"2026296","status":"sent"}` | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | **5/5 MATCH=True**（stable argsort） | ✅ |
| 并列位 Δp（O-130 前置） | 8/9 边界余量 wan 1.186e-02 / qian 3.800e-03 / bai 3.463e-02 / shi 1.520e-03 / ge 5.790e-03，**均 >0**，无精确并列 | 无需容差 |
| 归档比对硬门 1.5e-4 | 五位 `maxdiff = 0.000e+00` | ✅ |
| HTML 结构 | section **5/5**、div **232/232**、「覆盖保证说明」1、footer `datetime/None/{{` 残留全 0 | ✅ |
| 契约真源 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** | ✅ 未弱化 |
| `_recheck_model_layer_state.py` | **verdict=WARN**，唯一 issue = 本轮 ΣP 越界（脚本文案误写「跌破下沿」，实为越上界，展示措辞仅登记） | 与 O-132 同源 |
| `fusion_trace.jsonl` | 总 85 行，本期 **+5**（wan/qian/bai/shi/ge） | ✅ |

### 3.1 ΣP 明细（O-132 第 3 轮）

| 位置 | ΣP(8 个 probabilities) | band 0.81–0.87 | 上轮 11-05 | 11-04 |
|---|---|---|---|---|
| wan | **0.871900** | ❌ 越上界 +0.0019 | 0.8745 ❌ | 0.8955 ❌ |
| qian | 0.849700 | ✅ | — | — |
| bai | **0.895100** | ❌ 越上界 +0.0251 | 0.8790 ❌ | 带内 |
| shi | 0.857300 | ✅ | — | — |
| ge | 0.864400 | ✅ | — | — |

> 范围 0.8497–0.8951；越界**只记录「展示判据需重定稿」**，复检轮不改门限（§2 明文）。
> wan 连续 3 轮、bai 连续 2 轮、整体连续 3 轮 ⇒ **O-132 达到 §8「≥3 连轮评估立项」阈值**。

## 4 数据新鲜度与只读探针（§3–3.9）

| 项 | 实测 | 结论 |
|---|---|---|
| 配对串 | 日志多处「截止期号 2026295，预测目标期 2026296」 | 差恰 1 ✅ |
| 归档连续性 | `exit 1`（常态）；断号恒 **5 期** `[2026190, 2026202, 2026203, 2026224, 2026233]` 未增；落后=无 | ✅ |
| §3.5 信息哨兵（只读） | **n_period=72**（上轮 71，+1 连贯）｜σ̂=0.008506｜**主臂 H1=0.105 LLR=−11.376 NO_INFORMATION**（上轮 −11.812，无跳变）｜BF01≈20.1｜exit 0 | 只报主臂，不宣称信号 |
| §3.6 A 类入库 | 前置满足（workflow 全终态 + `pipeline_count=0`）→ `2000cc5`，4 个 models/*.json，`commit -F`、未 push | ✅ 唯一 commit 例外 |
| §3.7 任务22 | 日志 :182672「【任务22】」；:182677 `[LAO] 采集 A=5(有效 5) B=27 M=2 period=2026295` 无乱码；history 末行 `ts=2026-11-06T01:21:20`（上轮 `2026-11-05T01:20:43`，+1），19 行，ts 在本轮窗口 | ✅ 四项全过 |
| §3.8 pvoted 单假设 | **n_periods=78 / p_fwer=0.0771**（上轮 0.0636，继续出界）、mde80=0.015852、periods_needed=243、verdict=未达门 | n<100，维持不立项 |
| §3.9 数据质量门 | exit 0；`logs/data_quality.json` `severity=ok`、`reasons=[]`、rows=7770、gaps=0、dup=0 | ✅ |

## 5 错误扫描（§4，两种口径不混）

| 口径 | Traceback | ERROR | CRITICAL | 裸 except | 说明 |
|---|---|---|---|---|---|
| ① 主链文件按本轮时间戳切轮 | **0** | **0** | — | **0** | 全文件 grep -c |
| ② 完整探针窗 22:20–07:05 | 未出现 | **0** | **0** | — | in-window 34030 行 / 69491 总行 |

> 口径② WARNING 24，样本均为设计态留痕：`agent_framework 未安装(可选依赖)` ×2、`C++ 核心未编译回退 Python` ×1；
> 分类计数：COPULA-RAMP 5、TOPK-MARGIN 5、O35-MARGIN 69、SSWITCH 68、PATTERN-SCAN 1、INNER-FAILED 0、INNER-DEGRADED 0。
> 按 §4 明确排除，非缺陷。

## 6 自愈层与计划任务（§5）

| 判据 | 实测 |
|---|---|
| guard / keepalive 唯一存活 | `pl5_guard.py` pid **3824**、`pl5_keepalive.py` pid **3552** 各 1（探针 cmdline 自匹配 4 条已排除） |
| `_recheck_selfheal_freshness.py` | **exit 2 ❌ 陈旧**（详见 §9） |
| `logs/restart_cap.json` | `restart_day=2026-11-05`、`restart_count=1`、`last_restart_at=2026-11-05T23:10:50` ⇒ 23:01 翻转后 cap 归零再 +1，跨零点未翻 |
| defer 日志 | 五字段齐：`blocked=False / reason=pre-cycle audit running / lock_pid=9996 / lock_age=901.7s / defer_held=1242s`（23:06:40，审计持锁设计态） |
| 计划任务（独立 PowerShell） | **7 项**：`PL5_DailyCycle` Disabled / 267011（预期）；其余 6 项 `LastTaskResult=0`（DataQualityGate、ObservabilityCenter、PreCycleAuditGate、PreLaunch_FreeMemory、WB_DataCycleSentinel、WB_WorkflowSnapshot） |

> 环境实测：`Get-ScheduledTaskInfo` 无参调用触发 `AmbiguousParameterSet`，已改逐项 `-TaskName/-TaskPath` 取数。

## 7 审计门（§6）

| 判据 | 实测 |
|---|---|
| `logs/pre_cycle_audit_exit.json` | `status=finished`、`exit_code=0`（GATE_PASS）、`mode=real`、`updated_at=2026-11-05T23:10:47` |
| `results/pre_cycle_audit_20261105.md` | :5 `**放行判定**: GATE_PASS`；:70 `FAIL=0 WARN=1`；:99 `RESULT: 41 PASS / 0 FAIL`；`ALL_SELFCHECK_PASS` |
| mtime 早于启动 | 审计 md **23:10:43** < 主链 **23:10:51** ✅ |
| `reports/daily/daily_check_2026-11-05.md` | :25「过程监控 ✅ pass」、PSI 五位全 ok（wan 0.0149 / qian 0.0148 / bai 0.010 / shi 0.027 / ge 0.013）、:193「数据面体检: severity=ok rows=7769 gaps=0 dup=0」、Git 节 27 修改 / 1 未跟踪 | rc=0 且真出数 ✅ |
| DEBT / INCONCLUSIVE | DEBT 1（P3 bandit_low 29 项历史欠账）+ WARN 1，**FAIL=0**，非阻塞 |
| `_recheck_edge_promote_gate.py` | `INSUFFICIENT_DATA`（有效裁决 1/30，影子语料积累期）→ 非缺陷 |
| `config/mechanism_events.json` | 事件本身 2 条，`confidence` 全 **suspected**；`confirmed` 仅出现在 `confidence_values` schema 串 ⇒ 无 confirmed 事件 ✅ |

## 8 O-132 专项：3 连轮立项评估（只登记，不实施）

### 8.1 根因链（只读证据，file:line 均已第二命令实测）

1. `src/core/models/enhanced_predictor.py:3312` 在温度/反饥饿之后调用 `self._apply_short_window_break_blend(p_final, pos, _swb_state, alpha_max=_swb_am)`（α_max 默认 0.20，:3304-3311），结果写入 `:3482` 的 `_swb_blend`。
2. 函数体 `src/core/models/enhanced_predictor.py:2568-2648`：门控**仅**要求 `breakout_detected` + `structure_level ∈ {high,mid}` + over/under 非空 + 未 `pattern_exhausted` + `s_norm>0`（:2586-2597）。
   - docstring :2576-2577 明写「**α 由观测偏离 S 归一化决定，与显著性无关**」；info :2646 亦注明「not FDR/perm significant => not a confirmed signal」——即**未过统计门仍施加 nudge**。
3. `:2626-2635`：`alpha = min(alpha_max, alpha_max*s_norm)`；`p_short` 均匀起算，over 位 **+0.25**、under 位 **−0.20**，`clip(0.03)` 后归一；`blended=(1−α)·p_final + α·p_short`。

### 8.2 本轮数值坐实（`data/archive/fusion_trace.jsonl` 的 `p_after_swb`）

| 位置 | p_after_swb 两个最小值 | 1 − 两者之和 | 实测 ΣP |
|---|---|---|---|
| wan | digit7 = 0.0573、digit9 = 0.0709 | 0.8718 | **0.8719** |
| bai | digit0 = 0.0389、digit7 = 0.0659 | 0.8952 | **0.8951** |

> 本轮 changepoint open 事件为 shi / ge，`adj_p_value=0.5341`（远未过 FDR）仍触发 nudge（wan 的 over 结构来自仍在生效的历史窗口）。
> ⇒ **ΣP 越上界不是归档/舍入缺陷，而是 SWB 后验混合把两个数字压到 0.03–0.07 的确定性算术后果**；band `[0.81,0.87]` 是融合链演进前的展示口径。

### 8.3 立项评估与候选 patch（本复检轮一律不实施）

| # | 候选 patch | 前置条件 / 风险 |
|---|---|---|
| ① | **门控语义**：在 `:2586-2597` 增加「信号门前置」——仅当 `adj_p_value` 过 FDR/置换门或 `gain_p_high_vs_low` 达预注册阈值才允许 α>0，否则 α=0 保持长基线 | 属重大行为变动；须配**正向+反向用例**（未削判据、强效应仍能检出）+ 只读影子证明（`deliverables/engineering-assurance/baselines/predict-delta0.json` 回放）后才可动预测主链 |
| ② | **展示解耦**：把 SWB nudge 幅度与邮件「覆盖保证说明」的 ΣP band 解耦，ΣP 改为按融合链实际分布动态标注 | 展示语义类，须单独立项 |
| ③ | **判据重定稿**：基于 ≥72 期 ΣP 分布重估 band，或改判「下界单调性」而非双侧硬门 | 判据类，须含反向用例证明未削判据 |

**结论**：根因已定位到代码行与数值链路，建议立项；但 §8 明文「判据/门限/展示语义类改动不在复检轮仓促定稿」，且红线禁止「未拿影子证明改预测主链」⇒ **本轮只登记，零代码改动**。

## 9 O-62 专项：自愈层字节码陈旧（红线内不可修）

| 项 | 实测 |
|---|---|
| 判定 | `pl5_guard.py` pid 3824（启动 2026-10-31 10:24:57）早于 `src/core/monitoring/alert_center.py`、`src/core/utils/logger.py`；`pl5_keepalive.py` pid 3552 早于 `logger.py` ⇒ **真陈旧** |
| 触发时点 | 上述 3 个 src 文件 mtime 均为 **2026-11-05 08:27–08:28**（白天质量整改），晚于进程启动；`monitor/pl5_guard.py`(10-28)、`pl5_keepalive.py`(08-23) 自身未变 |
| 判据本身是否回归 | **否**：O-81 回归锁 `tests/unit/test_o81_selfheal_freshness_deps.py` **6 passed**；脚本 `:180` 明写 `logger.py` 是 keepalive 经 `prevent_sleep.py` 的**真实间接依赖**（O-81 修掉的假阳性是 `pl5_proc_utils.py`）；`:448` 处置提示按陈旧方动态生成 |
| 主链实际影响 | **无**：本轮 26/26 全绿、guard 正常拉起（defer 留痕）、邮件发送成功 |
| 唯一破局 | 外部重启 guard（脚本 `:446-456`），属**第 7 条红线「重启或杀 guard/keepalive」**；窗口须避开 22:56–23:25 |
| 编号 | **O-62**（历史 automation memory 行 311/324/694 已多轮登记「exit 2，红线不重启」）⇒ 再现，不造新号 |

**处置**：不修、不重启、不放宽判据（避免掩盖真实不一致）。候选 patch = 人工授权在维护窗口重启 guard/keepalive 使字节码与 HEAD 对齐；本轮仅登记。

## 10 统计纪律（§7 / §8）

> ⛔ 全程禁用「命中 X/5」下结论；以下给平均名次 + 期数 + z + MDE。

| 指标 | 上轮 11-05 | **本轮 11-06** | 说明 |
|---|---|---|---|
| 窗口口径 | 71 期 / 355 观测 | **72 期 / 360 观测** | 固定起点 2026222 的累积窗口（首个完整 10 维 fused 归档） |
| hits | 270 | **273** | 仅作为复算中间量 |
| Top-8 hit_rate | 0.760563 | **0.758333** | — |
| z（H0=0.80） | −1.8576 | **−1.9764** | **首次越 −1.96 名义界，方向为负** |
| 平均名次 | 5.5408 | **5.5306** | 理论 5.5 |
| Brier / LogLoss | 0.90373 / 2.321933 | **0.903505 / 2.320764** | — |
| MDE80 | 0.059477 | **0.059062** | 0.7583 与 0.80 差 4.17pp < MDE ⇒ 仍在不可辨识区 |

> **trust-but-verify**：用同一探针反算 `PREV_71_end2026294` 得 270 hits / 0.760563 / z=−1.8576 / 平均名次 5.5408，与上轮报告**逐位精确复现** ⇒ 口径一致、本轮增量可信。
> **z 越界判读**：负向（低于零假设参照）+ 累积窗口逐轮重复观测（多重比较）+ i.i.d. 下真效应 0 ⇒ 按 D2「未检出≠不存在」、D7「信号不判噪声」**只登记，不宣称系统退化、不宣称发现信号**。
> **O-35 margin**：`o35_decision_margin_report.py` 本期 2026296 C5 影子自检 **5/5**，整体 `max|Δp| = 0.0`；最薄位 **shi 1.520e-03**（上轮 bai 4.70e-04，本轮变厚）；五位 margin(8/9) 均 >0，无精确并列。
> **成本**：`cycle_cost_audit.py --log <本轮日志>` 的 `real_feature_engineering` = **1460.3s / 18.6%**（51 次调用，稳态 17–19%）；⛔ `FEATURE_ENGINEERING` 标签 5795.5s 是训练整段，不得引用。

## 11 观察项 ①–⑩ 核对（§8）

| # | 项 | 本轮结果 |
|---|---|---|
| ① | O-132 ΣP 第 3 轮 | **3 连轮成立**（wan 0.8719 / bai 0.8951 双越）；根因+候选 patch 见 §8，评估立项但不实施 |
| ② | pvoted 只读 | n=78 / p_fwer=0.0771 继续出界，n<100 维持不立项 |
| ③ | O-129 | 已关闭（3/3），本轮未再现「持锁来源未定+无产物」模式，不重登记 |
| ④ | test_o59 六锁 | **6 passed** |
| ⑤ | O-35 | 最薄位 bai 4.70e-04 → **shi 1.520e-03**（变厚）；max|Δp|=0；无精确并列 |
| ⑥ | restart_day / 7 任务 | 23:01 翻转后 cap=1/6；7 项齐、6 项 Result=0、DailyCycle Disabled 预期 |
| ⑦ | A 类 commit | `2000cc5` 只含 4 个 models/*.json，0 个 .py，未 push |
| ⑧ | Top-8 fused 连贯性 | 72 期/360 观测 0.758333 z=−1.9764 平均名次 5.5306；反算上轮精确复现 |
| ⑨ | 哨兵连贯性 | n 71→72（+1）；主臂 LLR −11.812→−11.376 无跳变 |
| ⑩ | 改 .py 后 drift | 本轮**未改任何 .py**，drift 起点与收尾均 exit 0 |

> 已登记未做（禁当新缺陷）：O-128c PARKED_FOR_REPLAY 收敛、O-126d 逐位 None、ai_instruction_ledger 三件套、guard 对确定性错误烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 人工授权重启。

## 12 修复与验证（§7）

**本轮零代码改动**，故未触发「编辑前备份 / 逐文件 py_compile+ruff+定向测试」流程；仍执行健康验证三件套：

| 验证 | 结果 |
|---|---|
| `scripts/pre_deploy_smoke.py` | **exit 0**（「今晚 23:01 可安全加载新代码」） |
| 定向锁 | `test_o59_archive_field_consistency.py` **6 passed**；`test_o81_selfheal_freshness_deps.py` **6 passed** |
| 全量 `pytest tests/unit`（`CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000` + `--basetemp` 绝对路径 + UTF8） | **2506 passed / 3 skipped / 287 warnings / EXIT=0**（436.12s） |
| 零写入哨兵 | 全部探针脚本与输出落 `%TEMP%`；`logs/` 新增文件仅为只读脚本/常驻进程设计输出（information_sentinel / pvoted / data_quality / cycle_cost_audit / learning_artifact_commit / *.log）⇒ **硬失败 0** |
| 红线复核 | 未改开奖数据与已落盘预测、未删 backups/、未 push、未动 21:55 审计文件、未重启/杀 guard/keepalive/审计 schtasks、未弱化 contract-lock、未改预测主链、除 §3.6 外未自动 commit |

### 12.1 全量回归结果

`pytest tests/unit -q --basetemp=<%TEMP% 绝对路径>` ⇒ **2506 passed / 3 skipped / 287 warnings in 436.12s，EXIT=0**（本轮未改 .py，属健康验证）。
测试内嵌 **【O-8 生产零写入哨兵】硬失败项 0 / 共享写槽追加 4 / 观察 0** —— 4 条为常驻进程日志（`cycle_sentinel.log` / `pl5_guard.log` / `system.log`）与 `models/alert_state.json` 的 live 追加，非临时探针写入。

> pytest 输出含 `[WorkflowOrchestrator] 检测到从未执行的任务…已清除所有错过任务标记`，属测试内模拟编排器输出；已在收尾二次复核 `logs/workflow_state.json` 仍 `workflow_status=completed / tasks 26 completed`（见 §13）。

## 13 收尾

- 报告：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-06.md`；副本：`logs/recheck_2026296_20261106.md`
- 提交：`2000cc5`（A 类，未 push）；工作树收尾 27 M（models/*.json + config 进度）+ 1 未跟踪（上轮报告 + 本报告），drift **exit 0**
- 收尾二次复核 `logs/workflow_state.json`：`workflow_status=completed` / `tasks` 26 全 completed / `start_time` 未变 ⇒ 全量 pytest 未污染终态。
- 提示词按 §9 滚动更新（下轮必查 10 条，净增 ≤500 字，1–9 条结构与第 7 条授权保留）
