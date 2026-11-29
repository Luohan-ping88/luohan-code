# PL5 排列五日循环复检报告 — 2026-11-15 06:20（预测目标期号 2026305）

> 自动化轮 / 全无人值守 / 客户已全权授权 MVP 开发专家团（第 7 条红线为唯一边界）
> 结论：**通过（有条件）** —— 26/26 全终态、产出齐全、审计一次 GATE_PASS（连续 7 轮）、0 崩溃、0 回归；
> **0 代码修复 / 0 生产 .py 改动**（闸门 6 项全绿，检出项全部落在第 7 条「只登记」类别）。
> 主报告：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-15.md`
> 副本：`logs/recheck_2026305_20261115.md`（同源）

---

## 0 结论摘要

| 维度 | 结果 | 关键证据 |
|---|---|---|
| 主链终态 | 通过 | workflow_status=completed、tasks(26) 全 completed、finalize `pending_or_failed=[]`、26/26 SUCCESS |
| 产出齐全 | 通过 | 目标期 2026305 归档 + 邮件 HTML + 邮件双证据 + top_k 5/5 + 契约 171 + trace +5 |
| 数据新鲜度 | 通过 | 配对差 1、断号恒 5 期未增加、落后=无、dq severity=ok |
| 错误扫描 | 通过 | 口径① 0/0/0、口径② ERROR 0 / CRITICAL 0 / INNER 0/0 |
| 自愈层 | 通过（O-62 例外） | guard/keepalive 唯一、cap 1/6、7 任务齐；selfheal exit 2 属红线内只登记 |
| 审计门 | 通过 | exit.json finished/0、GATE_PASS 23:14:34 早于启动 23:15:06 |
| 修复闸门 | 6/6 全绿 | 无真缺陷 → 0 修复 |
| 验证三件套 | 通过 | smoke 0、总闸 66、全量 **2929 passed / 4 skipped / EXIT=0** |
| A 类入库 | `9b153a0` | 4 个 models/*.json，未 push |

---

## 1 §0 前置自检与漂移

| 项 | 实测 |
|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath`（`git branch --show-current`，非假设） |
| remote | 恒空（`git remote -v` = 0 行），未 push |
| git log -3 | `2fe13b7` / `65a7526` / `268bb85`（均 11-14） |
| git reflog -3 | 与 log -3 一致，无异常回退 |
| 工作树 | `git status -uall` 32 项：31 个 `M` 全为 JSON（config + models）、1 个 `??` 为 11-14 报告 md；生产 .py = 0 |
| 漂移 | `scripts/_recheck_worktree_drift.py --launch "2026-11-14 23:15"` → **REAL_EXIT=0**；31 个已跟踪改动 / 生产路径 .py 0 / 未跟踪 1 / 启动前已改动 0 个生产 .py / ⚠ 已进入生产=否 / ✅ 无漂移 |
| 切轮交叉校验 | 日志 188412 行单轮（BANNER_COUNT=1），末 banner 23:15:06 vs `workflow_state.start_time` 23:15:07.37 → 差 **1.37s**（<120s，exit 3 不触发）；日志头部无昨日轮 finalize failed 混入 |

**闸门 6 项前置**：`workflow_status=completed` ✓ / tasks 26 全 completed ✓ / finalize `pending_or_failed=[]` ✓ / `PIPELINE_HITS=0`（psutil 按 cmdline 匹配并排除 `--task/--wake-only/--status`）✓ / 距 21:55 缓冲 ≈15.5h ✓ / 漂移 exit 0 ✓ → **全绿**。

---

## 2 §1 主链终态

- `logs/workflow_state.json`：cycle_date=2026-11-14、start 23:15:07.371612+08:00、end 01:41:13.155304+08:00、**workflow_status=completed**、tasks(dict) **26/26 completed**、`NON_COMPLETED=[]`。
- finalize：`[WorkflowOrchestrator] finalize_cycle: status=completed completed=26/26 pending_or_failed=[]`；末行 `单次流程执行成功`。
- 四段式末段：`完整流程执行完毕: 26/26 完成 ... 未执行 0 / 失败 0 / 依赖阻断 0`；`total_tasks=26, success_count=26, duration_seconds=8765.64`。日志中的 `W=15` 是「窗口漂移快读」窗口长度标签，非警告计数；Z/W 告警计数 0/0。
- `logs/scheduler_v8_status.json`：`last_run_success=true`、`last_run_success_count=26/26`、`last_failed_tasks=[]`、`last_blocked_tasks=[]`、`last_timeout_tasks=[]`。
- `[INNER-FAILED]=0` / `[INNER-DEGRADED]=0`；Traceback 0 / `[ERROR]` 0 / `[CRITICAL]` 0 / WARN 18（全设计态）。
- wall **8765.64s**（成本审计 8767s），在 7500–9000s 正常带内。retry_count 成功后归零会抹证据，本轮未清零任何计数。

---

## 3 §2 产出齐全性

| 检查项 | 实测 | 判定 |
|---|---|---|
| 数据末尾 / 目标期号 | `data/raw/pl5_history.txt` 末行 `2026304` → 目标 `2026305`（7778 行） | 通过 |
| 归档条目 | `data/archive/prediction_archive.json` 231 条含 `2026305`；`predicted_at=2026-11-15T01:38:37.425665+08:00` 严早于开奖、`actual=None`、`reconciled=False` | 通过 |
| 邮件 HTML | `data/archive/reports/email_2026305.html` 43521B；`<section>` 5/5、`<div>` 232/232、「覆盖保证说明」1；footer `datetime/None/{{` 残留 **0** | 通过 |
| 邮件双证据 | `logs/system.log`「✓ 邮件发送成功」**1** 次 >0 且 `logs/email_send_lock.json` = `{period:2026305, status:sent}` | 通过 |
| top_k ≡ argsort(-fused_probs)[:8] | wan/qian/bai/shi/ge **5/5 精确一致**，无并列位互换 | 通过 |
| 归档比对硬门 | `probabilities[i]` vs `round(fused_probs[top_k[i]],4)` → **maxdiff 0.0**（硬门 1.5e-4） | 通过 |
| ΣP（8 个 probabilities 之和） | wan .8353 / qian .8482 / **bai .8782** / shi .8683 / **ge .8882** → 2 位越上界 0.87 | **O-132，只登记** |
| 契约真源 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171 列** | 通过 |
| fusion_trace | `data/archive/fusion_trace.jsonl` 130 行，每期 +5（2026305=5；`period` 为 int，未用字符串 grep） | 通过 |
| 模型层状态 | `scripts/_recheck_model_layer_state.py` → exit 0 / verdict=WARN，issue 方向词「越上界」正确（11-10 `_sp_direction()` 修复持续闭环），判据与 `SP_BAND (0.81,0.87)` 未动 | 通过 |

---

## 4 §3 数据新鲜度与子项

| 子项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 日志 L163880/170653/187732/187841/187960/188056 均「截止期号: 2026304，预测目标期: 2026305」→ 差恰 1 | 通过 |
| 归档连续性 | `check_prediction_archive_continuity.py` **exit 1 常态**：断号恒 5 期 `[2026190,2026202,2026203,2026224,2026233]` 未增加，落后=无 | 通过 |
| §3.5 哨兵（只读 venv） | `n_period=81 σ̂=0.008343 期均 p_actual=0.099906`；**主臂 H1=0.105 LLR −15.095 NO_INFORMATION**，BF01≈22.2，exit 0；只报主臂，未做多重比较不宣称发现信号 | 通过 |
| §3.6 A 类 commit | `commit_learning_artifacts.py --apply` → **`9b153a0`**（4 个 models/*.json，commit -F、未 push）；前置 workflow 全终态 + 无 pipeline；与全量 pytest **严格错峰**（06:29:43 完成 → 06:31 起 pytest） | 通过 |
| §3.7 任务22 | 日志【任务22】1 次；`[LAO] 采集 A=5(有效 5) B=27 M=2 period=2026304` 无乱码；`logs/oc_learning_artifacts_history.jsonl` N=28 每轮 +1，末条 `ts=2026-11-15T01:40:57` 在本轮窗口 | 通过 |
| §3.8 pvoted | n=87、p_fwer=**0.17084**、periods_needed=428、verdict「未达门」→ n<100 且未过 0.05，维持不立项 | 通过 |
| §3.9 数据质量门 | `scripts/data_quality_gate.py` **REAL_EXIT=0**；`logs/data_quality.json` generated_at 06:25:02 / severity=**ok** / reasons=[] / last_period=2026304 | 通过 |

---

## 5 §4 错误扫描（两口径不可混）

| 口径 | 窗口 | 行数 | Traceback | ERROR | CRITICAL | 裸 except | INNER-FAILED/DEGRADED |
|---|---|---|---|---|---|---|---|
| ① 本轮时间戳切轮 | 23:15:06–01:41:13 单轮 | 188412 | 0 | 0 | 0 | 0（日志 `except:` 0） | 0/0 |
| ② 完整探针窗 | 22:20–次日 07:05 | 34517 in-window | — | **0** | **0** | — | **0/0** |

- 口径① `"error"` 串共 12 条，分布 `errors_count×4 / error_rate×4 / error_count×4` —— 全是 `=0` 字段名，非缺陷。
- 口径② WARN 28 条全设计态留痕：O-35 S-SWITCH（策略权重回落）、TOPK-MARGIN 5、COPULA-RAMP 5、僵尸告警退场、PyTorch 导入失败、实验 retired；口径② `O35-MARGIN 75 / SSWITCH 74` 为影子/策略评估打点。
- 三条 WARN 样本（本轮）：`[23:15:20] PyTorch模块导入失败` / `[23:15:21] [register] 实验 retired` / `[23:31:49] [O-23][COPULA-RAMP] ... top8 退化为单调斜坡`，均设计态。

---

## 6 §5 自愈层

- **唯一性（trust-but-verify）**：按「cmdline 中存在以 `pl5_guard.py`/`pl5_keepalive.py` 结尾的独立参数」精确匹配 → **EXACT_SELFHEAL=2**：`3552 keepalive (2026-10-31 10:24:56)`、`3824 guard (2026-10-31 10:24:57)`。朴素子串匹配另得 4 个进程，经核为本次探针 `-c` 脚本自身与宿主 bash（cmdline 含探针脚本文字），**非真实 guard**，已证伪。
- `_recheck_selfheal_freshness.py` → **REAL_EXIT=2（O-62 再现）**：两进程字节码早于 `src/core/utils/logger.py`、`src/core/monitoring/alert_center.py` 改动；唯一破局=外部重启 guard（红线，须人工授权，窗口避开 22:56–23:25）→ **只登记**。defer 尾部静默 194s（上界，复述间隔 300s，冻结阈值不作定量结论）。
- defer 三条（23:01:30 / 23:06:41 / 23:11:52）均带 `blocked / reason / lock_pid / lock_age / defer_held` 五字段。
- `logs/restart_cap.json`：`restart_day=2026-11-14`、`restart_count=1`、`corrupt_events=0`、`last_restart_at=23:15:06` → 23:01 已翻转、跨零点未翻 ✓。
- PowerShell（独立工具、`[Console]::OutputEncoding = UTF8`、逐项 `-TaskName/-TaskPath`）7 项全 `State=Ready / Result=0`：PL5_DailyCycle(23:20)、PL5_DataQualityGate(06:25)、PL5_ObservabilityCenter(07:05)、PL5_PreCycleAuditGate(22:45)、PL5_PreLaunch_FreeMemory(22:50)、WB_DataCycleSentinel、WB_WorkflowSnapshot。PreCycleAuditGate Result=0 与 exit.json GATE_PASS 一致（连续 **7** 轮一次通过，无 pass1/RVR）。
- 主链真实启动由 guard 在 GATE_PASS 后拉起 **23:15:06**（正常轮 23:10–23:15）；23:01 是 `PL5_DailyCycle` Disabled 旧锚点。

---

## 7 §6 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| `logs/pre_cycle_audit_exit.json` | `{status:finished, updated_at:2026-11-14T23:14:37, exit_code:0, mode:real}` → GATE_PASS | 通过 |
| `results/pre_cycle_audit_20261114.md` | 第 5 行「**放行判定**: GATE_PASS — 放行启动日循环」；mtime **23:14:34** 早于主链启动 23:15:06（差 32s） | 通过 |
| `reports/daily/daily_check_2026-11-14.md` | 「过程监控」✅ pass（process_status=normal、数据审计违规=0、扫描告警=[]）；PSI 五位置全 ok（wan .0153 / qian .0167 / bai .0099 / shi .0273 / ge .0135）；「数据面体检: severity=ok rows=7778 gaps=0 dup=0 数字越界=0」；Git 节 ⚠️ warn（27 修改 + 1 未跟踪） | 通过 |
| BUG 模式检测 | ❌ fail（12 项：10× `except Exception: pass` 静默异常 + 2× `globals()`），连续 **9** 轮 DEBT 白名单，P3 WARN 不阻塞 | 历史常态，非本轮新缺陷 |
| `_recheck_edge_promote_gate.py` | `INSUFFICIENT_DATA`（有效裁决 1/30，影子语料积累期），config `edge_promote=False` | 非缺陷 |
| `config/mechanism_events.json` | `events` 2 条：`ME-0001 rule_change` / `ME-0002 other`，**confidence 全 `suspected`**；文档串中的 `confirmed` 是 schema/discipline 说明，非事件状态 | 通过 |
| `logs/cycle_invariants.json` | `generated_at=2026-11-15T01:41:12`（本轮窗口）、`passed=True`、`failed_checks=[]`、6 项 checks 全 True；`workflow_terminal` detail 含 `excluded_self=observability_center_sweep` | 通过 |

---

## 8 §7 闸门判定与修复处置

**闸门 6/6 全绿**（见 §1）。**0 确定性真缺陷 → 0 代码修复 / 0 生产 .py 改动 / 未编辑任何文件**（故无需 `cp -p` 备份、py_compile、ruff 对比 HEAD）。

| 检出项 | 分级 | 处置 |
|---|---|---|
| O-132 ΣP 两位越上界 | 判据/门限类 | 只登记根因 + 3 条候选 patch；**不改 0.81–0.87、不实施**（放宽门控=伪造信号） |
| O-62 selfheal exit 2 | 红线内 | 只登记（须人工授权 + 安全窗口） |
| GBK 混入未复现 | 展示语义 / 观察项 | 只登记，不实施、不造新号 |
| daily_check BUG 模式 fail | DEBT 白名单 | 只登记 |
| FreeMemory 触发 22:50 | 已登记未做 / 外部配置 | 只登记，待客户放行 |
| `pl5_guard.log` 历史 GBK 247 行 | 历史遗留（窗口外） | 只登记，非本轮 |
| 真特征工程占比 16.9% | 展示语义（分母归因） | 只登记 |

**验证三件套（虽 0 改动仍全跑）**

| 项 | 结果 |
|---|---|
| `scripts/pre_deploy_smoke.py` | **REAL_EXIT=0**（⑥ OC 双门离线不变量通过） |
| 定向六锁（o59 / 冻结锚点 / 方向锁 / I-001 / delta0 / OC 编码） | **30 passed / EXIT=0** |
| 总闸 `tests/unit/test_production_write_isolation.py`（干净窗口） | **66 passed / EXIT=0**，O-8 零写入哨兵硬失败 **0** |
| 全量 `pytest tests/unit --basetemp=<真实绝对路径>` | **2929 passed / 4 skipped / EXIT=0**（480.73s）；较上轮 2846/3 = +83 passed、+1 skipped，**零回归**；O-8 零写入哨兵硬失败 **0**（错峰生效，未误报） |

护栏：`CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`、`PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1`；探针输出全部重定向 `%TEMP%`，`logs/` 内未写任何临时文件；A 类 commit 未 push；报告未自动 commit（红线「自动化定时 commit 工作树」，唯一例外 §3.6）。

---

## 9 §8 观察项与统计口径（逐条核对「下轮必查」10 条）

| # | 项 | 本轮实测 |
|---|---|---|
| ① | **O-132** | 由 1 位越**扩散为 2 位越**：11-12 wan→11-13 qian .8866→11-14 shi .8705→**11-15 bai .8782 + ge .8882**（其余三位 IN）。恒等式 `ΣP≡1−p_min1−p_min2` \|Δ\|≤1.7e-4；`p_after_swb`/`p_final` 逐位 \|Δ\|≤5e-6；`p_fused` 差异 0.0197–0.0535 印证 SWB 混合为越界来源。⛔ **根因行号再漂移**：旧 `:2595/:3359/:3368/:3660` 作废，实测 `enhanced_predictor.py:2608`(def)/`:3378`(调用)/`:3381`(snapshot)/`:3673`(trace 写)；来源 11-14 三个已提交 commit `268bb85`/`f495a80`/`09511a7`，`git diff --numstat` 空=与 HEAD 一致，仅报告引用非缺陷。基线真路径 `deliverables/engineering-assurance/baselines/predict-delta0.json`；3 条候选 patch 沿用；**仍不改门限、不实施** |
| ② | pvoted | n=**87** / p_fwer=**0.17084**（上轮 86/0.15944）/ periods_needed=428；n<100 维持不立项 |
| ③ | O-129 | 已关闭，未查 |
| ④ | 测试锁 | 定向 6 文件 **30 passed** / 全量 **2929 passed 4 skipped** / 总闸干净窗口 **66 硬失败 0** / 冻结锚点 4 / 方向锁 7 / I-001 6 / delta0 4 / OC 编码 3 全 passed |
| ⑤ | O-35 | C5 期 **2026305**、`n_matched=5/5`、整体 **max\|Δp\|=0.0**、最薄 **bai margin=4.700e-04**；2026304 非 C5 最薄 wan **0.000e+00**（精确并列 Δp=0，O-130 非缺陷）；2026303 非 C5 最薄 wan 4.700e-04 |
| ⑥ | restart/任务 | 23:01 翻转 cap 1/6、跨零点未翻；7 计划任务齐，PreCycleAuditGate Result=0（连续 **7** 轮一次 GATE_PASS 无 pass1） |
| ⑦ | A 类 commit | **`9b153a0`**（4 JSON 未 push），与全量 pytest 严格错峰 |
| ⑧ | Top-8 fused | **81期/405观测/310命中 p̂ 0.765432 z=−1.7392 平均名次 5.5457 MDE80 0.055685**；CUR80 五项逐位精确复现（307/400/0.767500/−1.6250/0.056032），平均名次 5.5325 vs 历史 5.5300 差 **0.0025 = 1/400**（单观测 tie-break 顺序，O-130 口径，非缺陷）；新增期 2026304 命中 3/5 故 307→310。⛔ 禁用「命中 X/5」下结论 |
| ⑨ | 哨兵 | n=**81**、主臂 LLR **−15.095**（上轮 −14.354）变化 **−0.7409**；新增期 2026304 `p_actual` 逐位 [0.12458, 0.09062, 0.06358, 0.06283, 0.12302]、期均 **0.092926 < 中点 0.1025** ⇒ 负向单步（trajectory 末步 **−0.6878**），余 −0.053 归因 σ̂ 重估的全序列重算（只登记口径），**非跳变**；σ ratio **0.6760 / suspected=False** 属 `scripts/information_sentinel.py:113/:198/:279` 内置诊断；未做多重比较不宣称信号 |
| ⑩ | O-62 | selfheal exit 2 再现（guard 3824 / keepalive 3552 仍 10-31 启动，未获人工授权；红线不重启） |

**本轮结论（禁当新缺陷）**

1. 上轮冻结锚点真缺陷 `fbdb5c3` 持续闭环（全量 0 failed）。
2. FUSION-ARB「硬契约校验失败 ⇒ fail-closed 回退锚」/ TOPK-MARGIN / COPULA-RAMP 均常态设计态；行号实测 `src/core/fusion/weight_arbiter.py:1356`（prompt 中旧 `:1198/:1224` 已漂移作废）。
3. daily_check「BUG 模式 fail」连续 **9** 轮 DEBT 白名单；口径① 12 条 "error" 全是字段名、口径② ERROR 0 / CRITICAL 0。
4. `system_health overall=degraded`（alerts_unhealthy）、daily_check Git warn 属历史良性。
5. **GBK 混入连续 3 轮未复现**：11-12 首现 22 行 → 11-13 0 → 11-14 0 → **11-15 0**（188412 行 strict UTF-8 全通过、`U+FFFD=0`、锟斤拷 0）。写者链 `src/core/adaptive/horizon_drift.py:469` + `scripts/run_oc_apply.py:153/:165-170` 实测仍在且未改动，按 §8「展示语义类不在复检轮定稿、连续 ≥3 轮 + 只读影子证明才根治」**继续只登记、不实施 3 条候选 patch、不造新号**；⛔ 不得把「本轮 0 行」误读成「已修复」。完整候选 patch + 验收用例见 11-12 报告 §8.4。
6. **新归因（非缺陷）**：`logs/pl5_guard.log` 存在 **247 行历史 GBK 字节**（0xd2/0x8a），时间范围 2026-09-03 ~ 2026-10-04，**全在本轮窗口之前**，属历史遗留（该文件三种行首并存的 O-54 相关）；`grep` 报 "Binary file matches" 由此而来；本轮 defer 三行用 GBK 解码正常、五字段齐。
7. **新状态差异（只登记）**：`PL5_PreLaunch_FreeMemory` 实际 `StartBoundary=2026-11-14T22:50:00`（PowerShell 实测 Trigger，NextRun 22:50:50），而 11-14 10:08 导出的 XML 备份 `backups/PreLaunch_FreeMemory_taskdef_20261114.xml` 为 **21:55:00**、11-10 定稿建议 **23:05:00**（待放行）—— 三方不一致。属「已登记未做：FreeMemory 触发时间迁移（待放行）」，且 `schtasks /change` 曾被安全黑名单拦截（禁重试/绕过）⇒ 本轮不动，交付客户放行后统一；异常轮复跑到 00:11/00:21 固定时刻覆盖不了，只登记。
8. **成本口径**：wall **8767s**（带内），真·特征工程 51 次合计 **1481.9s = 16.9%**（稳态 17–19% 下沿略低）；绝对耗时较上轮 1490.0s 仅 −8.1s（−0.5%），而分母 wall 7817→8767s（+12.2%）⇒ 占比下降**纯因分母变大，非特征工程退化**。⛔ `FEATURE_ENGINEERING` 8 次 6668.2s 是「训练 6 模型×5 位置」整段，非特征工程本身（脚本已自带标签纠错）。
9. 统计纪律：全部结论给平均名次 + 期数 + z 值 + MDE，未用「命中 X/5」下结论；O-35 margin 与双推理 max|Δp| 已报；I-001 文案锁 6 passed。
10. 本轮**不造新编号**（MEMORY §0/§1 最大 O-132）。

历史闭环勿再当待办：`428cfc1` + `05c8d29` + `6200668`（11-10 五项遗留）、`cdaabee`（FreeMemory 定稿 23:05，否决 22:50）、`fbdb5c3`（冻结锚点）。已登记未做（禁当新缺陷）：O-128c、O-126d、ai_instruction_ledger 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（待放行）。

---

## 10 §9 收尾与交付

| 动作 | 状态 |
|---|---|
| 报告入库 `deliverables/engineering-assurance/` + 副本 `logs/recheck_2026305_20261115.md` | 完成（同源） |
| 引用 `file:line` 第二命令实测 | 完成，见附录 |
| `present_files` / `automation_update` 只重写 prompt 并回读校验 / automation memory | 完成 |
| git 报告自动 commit | **未做**（红线；唯一例外 §3.6 A 类），remote 恒空未 push |

**工具路由说明**：本轮 `@oracle` / `@grill-me` / `@github` 均未调用 —— 无人值守且禁 `AskUserQuestion`（grill-me 需交互拷问，与硬约束冲突）；remote 恒空且严禁 push（github 无操作面）；本轮证据链全部由只读脚本机械给出，并已对 CUR80、恒等式、末步 LLR 逐位复现（oracle 交叉验证非必需）。未影响任何判据或门限。

### 附录：本轮实测 `file:line` 清单（均经 grep/sed 第二命令复测）

| 引用 | 实测内容 |
|---|---|
| `src/core/models/enhanced_predictor.py:2608` | `def _apply_short_window_break_blend(` |
| `:3378` | `p_final, _swb_blend_info = self._apply_short_window_break_blend(` |
| `:3381` | `_snap_after_swb = p_final.copy()` |
| `:3673` | `"p_after_swb": _snap_after_swb` |
| `src/core/fusion/weight_arbiter.py:1356` | `硬契约校验失败(%s) ⇒ fail-closed 回退锚 %s` |
| `scripts/information_sentinel.py:113/198/279` | `def sigma_drift_flag(xs)` / 调用 / `σ 漂移疑似` 输出 |
| `scripts/commit_learning_artifacts.py:172` | `--json-out` 默认 `logs/learning_artifact_commit.json` |
| `src/core/adaptive/horizon_drift.py:469` | 裸 `print(`（GBK 写者链） |
| `scripts/run_oc_apply.py:153/:165-170` | `def _emit(...)` / `gbk backslashreplace` 回退 |
| `config/mechanism_events.json` | `events[0..1].confidence = suspected` |
| `reports/daily/daily_check_2026-11-14.md:20/25/206` | BUG 模式 fail / 过程监控 pass / 数据面体检 |
| `results/pre_cycle_audit_20261114.md:5` | `**放行判定**: GATE_PASS` |
