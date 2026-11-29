# PL5 排列五日循环复检报告 · 2026-10-07

**日期**：2026-10-07 06:20–07:10
**工作流**：日循环复检（工作流 4 变体 · 部署前/运行后健康检查）
**参与成员**：甄宇航（主理人·编排与实测）、科迪 Cody（code-reviewer·只读交叉复核）、雷克斯 Rex（sre-engineer·只读运维核验与 SEV 分诊）
**复检对象**：最近一轮已完成日循环（日志 `logs/daily_cycle_run_PROD_20261006.log` 第 77794 行起 22:19:54 → 04:22:33）
**术语**：数据末尾期号 = **2026265**（2026-10-06 开奖）；预测目标期号 = **2026266**

---

## 📌 TL;DR（执行摘要）

- **整体结论：🟡 有条件通过**。20/20 任务 completed、四段式「主链执行 5 / 复用回调链 15 / **未执行(槽位超时) 0 / 失败 0**」，产出齐全、邮件成功、B+H 配对 9/9、断号恒 5 期、审计门 GATE_PASS、自愈层双活 —— **交付链路健康**。
- **但本轮发现一处 🟠 级根因缺陷（O-41）**：`engineer.py` 副道 NaN 护栏在**重复列名**下抛 `ValueError`，令 `self_evolve` 特征重建崩溃 → 自进化**整轮 FAILED 空转**，而外层仍记 SUCCESS、四段式记「失败 0」（静默失败）。**同一根因在 10-06 07:28 已致 `pre_sale_prediction` 失败、该轮 12/20（失败 8）**。
- **本轮已按第 7 条全权授权修复 3 项 + 修复 2 个失明回归锁**，commit `bb02c5a`（未 push）。
- 严重度分布：🔴 0 / 🟠 1（O-41，已修）/ 🟡 3（O-42 C5 0/5、O-43 F821、O-45 历史测试失败）/ 🟢 多项良性。
- 阻塞性：**不阻塞**今晚 22:00（改动 22:00 生效，已过 `pre_deploy_smoke` exit 0）。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟡 有条件通过（交付健康 · 自进化本轮空转已修） |
| 阻塞项数量 | 0 |
| 关键行动项 | 4 条 |
| 本轮落地修复 | 3 项生产代码 + 2 个回归锁（`bb02c5a`） |
| 建议下一步 | 立项排查 O-42（C5 确定性首次 0/5），并观察今晚 22:00 自进化是否恢复 SUCCESS |

---

## 1️⃣ 主链结束状态

| 项 | 实测值 | 判据 | 判定 |
|---|---|---|---|
| 进程 | pipeline **0**（4 个命中均为 bash.exe 携带 `python -c` 文本的自匹配假阳性 + 自身进程） | 无 `pl5_daily.py`/`auto_scheduler_v8` 真进程 | ✅ |
| workflow_state | `workflow_status=completed`，`tasks` 为 dict，**20/20 completed**，cycle_date=2026-10-06 | `logs/workflow_state.json` | ✅ |
| 四段式汇总 | `20/20 完成, 耗时 21757.7s（主链执行 5 / 复用回调链 15 / 未执行(槽位超时) 0 / 失败 0）` | 日志 L322821 | ✅ Z=0 且 W=0 |
| 结束标记 | 「工作流已全部完成」「单次流程执行成功」 | L322803 / L322843 | ✅ |
| scheduler_v8_status | `last_run_success=true`、20/20、`last_failed_tasks=[]`、**`last_timeout_tasks=[]`** | `logs/scheduler_v8_status.json` | ✅ 三字段自洽 |
| O-40 观察 | 无 `[TASK-TIMEOUT]`、`last_timeout_tasks` 空、Z=0 | 第 1 条告警门槛 | ✅ **根治开关继续维持关闭** |
| ⚠️ 内层失败 | `self_evolve` 内部 **FAILED**（L252610），外层却记 SUCCESS | L252616 / system.log.1:31043 | 🟠 → 已修（见 §6） |

周期时长 **21757.7s ≈ 6h02m38s**（上轮 5h59m51s，+2.8min，正常波动）。

---

## 2️⃣ 产出齐全性与一致性

| 项 | 实测 | 判定 |
|---|---|---|
| 归档条目 | `prediction_archive.json` 存在 **2026266**，192 条 | ✅ |
| 五位置 8 码 | wan/qian/bai/shi/ge 各 8 码齐全 | ✅ |
| ΣP | 0.8512 / 0.8504 / 0.8503 / 0.8547 / 0.8463（区间 0.81–0.86） | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | 5/5 **True** | ✅ |
| `probabilities ≡ round(fused_probs[top_k],4)` | 5/5 **True**（maxdiff=0） | ✅ |
| O-25 P1 前置归档 | `[归档前置] 已提前归档第2026266期预测…(source=final_prediction, 幂等)` L322401 | ✅ |
| 最终 source | `precomputed_reuse`（`analyze_and_send.py:479`，10-06 防两份预测加固的设计标记；**未触发** `instant_inference` 兜底） | ✅ |
| 报告 | `data/archive/reports/email_2026266.html` 43308 B @ 04:22 | ✅ |
| 邮件 | 「✓ 邮件发送成功: lhp871096134@qq.com」×2（L322758-59），`email_sent=true` | ✅ |
| 上期对账 | 2026265 `reconciled=True`，实际 9/5/4/6/7，Top-8 命中 **4/5** | ✅ i.i.d. 正常波动 |

**O-35 边距实测（本轮 2026266）**：第 8/9 名 margin `1.14e-3 ~ 1.05e-2`；第 1/2 名 `1.12e-3 ~ 3.84e-2`。
→ 按既有敏感性标尺，**σ≈1.1e-3 的纯噪声即可在最小边距位置翻号**；本轮两次独立推理实测 `max|Δp| = 1.6e-2 ~ 4.4e-2`，**远高于 margin**，故出现换号属数学必然而非"异常"（见 O-42）。

---

## 3️⃣ 数据新鲜度（B+H 闸门）

| 项 | 实测 | 判定 |
|---|---|---|
| 数据末尾期号 | **2026265**（`pl5_history.txt` 末行，2026-10-06 开奖）= 昨日开奖期 | ✅ |
| 预测目标期号 | **2026266** = 2026265 + 1 | ✅ |
| 严格配对串 | 最后一段内 `截止期号: 2026265，预测目标期: 2026266` **9/9** | ✅ |
| 台账连续性 | `check_prediction_archive_continuity.py` **EXIT=1**（直接跑取 `$?`，非经管道） | ✅ 常态基线 |
| 断号 | 恒 **5 期**：2026190 / 2026202 / 2026203 / 2026224 / 2026233（未增加） | ✅ |
| 落后 | **无**（台账最新 2026266，开奖末行 2026265） | ✅ |
| 休市锁 | `logs/pre_cycle_audit.lock` 为空 → 非休市，B+H 判据按常态适用 | ✅ |

---

## 4️⃣ 错误扫描（最后一段 245,049 行）

| 类别 | 计数 | 明细 | 判定 |
|---|---|---|---|
| Traceback / CRITICAL | **0 / 0** | — | ✅ 连续第 12 轮 |
| `[ERROR]` | **1** | L252610 `[self_evolve] 数据/特征不可用…FAILED` | 🟠 已修 |
| `FAILED`（字面） | 2 | 其中 1 为自进化内部状态、1 为汇总行文本「失败 0」 | — |
| `[TASK-TIMEOUT]` / 槽位超时 | **0 / 0** | 汇总行命中 | ✅ |
| 平台级 WARNING（排除 `[LightGBM]`，本轮 0 条） | **18** | O-23 COPULA-RAMP ×5、O-15 TOPK-MARGIN ×5、regret 截断 35 条候选、torch 缺失、实验 TTL 暂停、adaptive_lr WinError32 ×2、integration 特征重建失败、C5 自检、知识图谱反推跳过 | 🟢 除 2 条外均良性 |
| 打点落盘 | O-15 **5**（≤5 ✅）、O-23 **5**（≤5 ✅）、O-25 P2 **1**（"全部计划窗口已完成，**无窗口被截断**"→ 无「停止后续窗口」→ 设计行为 ✅）、O-29 PATTERN-SCAN **1**（✅ O-31 闭环连续第 2 轮）、O-35 W-UPDATE **1** | — | ✅ 全部落盘 |

system.log（含 `system.log.1` 轮转）已按 22:20–04:20 窗口核对：`system.log.1:31036/31037` 为本次特征重建 WARNING + 自进化 ERROR 的落盘证据。

---

## 5️⃣ 自愈层 / 审计门 / 白名单

| 项 | 实测 | 判定 |
|---|---|---|
| guard | PID **10492**（2026-10-04 19:14 启动，RSS 8MB），单实例 | ✅（PID 变更系 monitor 改动触发 `[GUARD-SELF]` 自重建，设计行为） |
| keepalive | PID **9508**（2026-09-28 11:07 启动），单实例 | ✅ |
| guard 日志（近 4000 行） | ERROR **0**、WARNING **2**（均为 `pre-cycle audit lock held for 931s (>900s)`，O-22 设计行为）、`keep-alive alive` **2005** | ✅ |
| guard 末行 | `[06:49:07] today's cycle already succeeded -> skip restart` | ✅ |
| restart cap | `{2026-10-06, count 3}`，日硬上限 6 | ✅ |
| 审计门 | `pre_cycle_audit_exit.json` = `finished / exit_code 0` @ 2026-10-06T22:19:36 | ✅ |
| GATE 行 | `results/pre_cycle_audit_20261006.md:5` **GATE_PASS** | ✅ |
| ALERT | `ALERT_PARAM_NOT_PERSISTED` 全文件 **2** 条（历史基线 SUG-TEST，近 48h 0） | ✅ |
| pkl 体检 | 10/10 可加载，0 损坏（`sys.path.insert(0,'F:/PL5')`） | ✅ |
| 契约列数 | 生产 pkl `feature_cols` = **171**（10-06 事故窗口 186 已回正） | ✅ |
| `.tmp_*` | 0 | ✅ |

---

## 6️⃣ 本轮落地修复（第 7 条全权授权 · commit `bb02c5a` · 未 push）

前置闸门三条：workflow_state 全 completed ✅ ／ 进程表无 pipeline ✅ ／ 距 21:55 有充足缓冲（06:20）✅。
护栏：先 `cp -p` 备份至 `backups/20261007_063244_{engineer,auto_scheduler_v8}.py`；改后 py_compile + ruff **逐文件与备份基线逐码对比** + 定向 pytest + `pre_deploy_smoke`。

| # | 修复 | 文件 | 性质 | 验证 |
|---|---|---|---|---|
| **1** | **O-41 根因**：副道 NaN 护栏改「按位置 iloc」范式，与主道（2026-09-03 已改）统一。原 `_num2[c].isna().any() and not _num2[c].isna().all()` 在重名列下 `_num2[c]` 退化为 DataFrame → 布尔歧义 `ValueError`。dtype 口径显式对齐旧 `select_dtypes(include=[np.number])`（**含 timedelta64、不含 bool**，pandas 2.3.3 实测） | `src/core/features/engineer.py:2799-2838` | 纯健壮性，唯一列名下逐位等价 | py_compile OK；ruff 9 = 基线 9（零新增码）；**真实复现脚本由 ❌ 转 ✅**（`extract_all_features` 成功，shape=(7740,1709)，零写盘） |
| **2** | **O-41 可观测性**：`task_self_evolve` 内部 `FAILED` → ERROR `[INNER-FAILED]`；降级态 `SUCCESS_WITH_WARNING`（`integration.py:141`）→ WARNING `[INNER-DEGRADED]`（Cody 复核指出两态不可共用同一标签）。**返回值恒 True 不变**，不阻断日循环 | `src/app/auto_scheduler_v8.py:3526-3554` | 纯留痕 | ruff 与基线一致；smoke exit 0 |
| **3** | **C5 自检证据增强**：新增 `set_match` / `max_abs_dp` / `n_set_matched_positions` 字段与告警文案，**判定阈值完全不变**（仍要求五位置有序 top_k 全等） | `src/app/auto_scheduler_v8.py:6470-6520` | 纯可观测性 | ruff 与基线一致 |
| **4** | **新增回归锁** `tests/unit/test_o41_nan_guard_subchannel_dup_safe.py`：T1 旧实现重名列必崩 / T2 新实现正确且全 NaN 列保留 / T3 唯一列名逐位等价 / T4 防空转+防退化+防腐烂 / T5 dtype 口径等价（timedelta） | 新文件 | 结构性推导，禁硬编码行号 | **5 passed**，ruff clean |
| **5** | **修失明回归锁** `tests/unit/test_o20_all_success_gate.py`：O-40 根治开关（00b73ca）在 `_counted_as_done` 前插入 `_timeout_blocks_success()/_timeout_blocks`，原正则从 `def _counted_as_done` 起抓 → exec 时 `NameError` → **3/3 用例失明且无人察觉**。起点上移至 `_SKIPPED_ABNORMAL_REASONS`，namespace 补 `os` | `tests/unit/test_o20_all_success_gate.py:25-46` | 用例误设（非生产缺陷） | **8 passed**（原 3 failed），ruff clean |

**复检三件套**：`py_compile` 2/2 OK；ruff 逐文件与备份基线逐码一致（engineer 9=9、auto_scheduler 5=5，零新增）；`pre_deploy_smoke.py` **exit 0**（「今晚 22:00 可安全加载新代码」）；生产健康：guard 1 / keepalive 1 / pipeline 0。

**全量归因（trust-but-verify）**：`pytest tests/unit` = 1152 passed / **5 failed**。经 **A/B 实测**（把两个改动文件换回备份基线后重跑，失败完全一致，再还原并 md5 校验通过）→ **5 条均为改动前既有失败**，非本轮引入：
- `test_o20_all_success_gate` ×3 → 已随 #5 修复；
- `test_o37_logger_namespace::test_no_drift` → 漂移在 `scripts/manual_retrain_pkl_171.py:47`、`scripts/repro_incremental_fix.py:43`（非本轮改动目录），登记待治理；
- `test_window_drift_observer_gaps` → `top-3 读数应恰好 3 条，实际 4`（用例随数据漂移）。

---

## 7️⃣ 新登记观察项

| ID | 现象 | 根因（实测） | 级别 | 处置 |
|---|---|---|---|---|
| **O-42** | `[C5 自检] 确定性影子比对不一致: 仅 0/5 位置 top_k 一致 (期 2026266)`。`health/determinism_check.json`：wan/qian **集合相同仅排序 churn**；bai/ge **第 8 名换号**（bai 0↔1、ge 8↔7）。两次推理 `max|Δp|=1.6e-2~4.4e-2`，远大于本轮 margin(1.1e-3~1.05e-2) | **首次发生**：历史 7 次（09-21/22/23 归档日志 + 10-06 10:16:03 期 2026265）均「通过」。**离群方是 `final_prediction`**：`prediction_preview`(04:20:07) 与 `pre_sale`(04:21:48) top_k **逐位完全一致**，交付链路自洽；`final_prediction` 段出现 **3 组** `apply_strategy_weights`(0.38/0.40/0.34) 的多窗融合，pre_sale 仅 1 组 | 🟠 | **未改预测链**（红线：不动生产主路径）。已加证据字段；**建议立项**：确认 `final_prediction.json` 是否应与 pre_sale 同口径，或 C5 基准应改为 preview↔pre_sale |
| **O-43** | `ruff` F821 `Undefined name 'get_logger'` @ `src/app/auto_scheduler_v8.py:50`（except 块内引用，ruff 按作用域判定） | 块内 `get_logger` 未在块外导入；若该 except 真被触发 → NameError 掩盖原始异常 | 🟡 | 仅登记（既有、非本轮引入），待立项 |
| **O-44** | 同类「`df[c]` 参与布尔判断」范式残留（`src/core/features/multi_feature_fusion.py:258/417`、`src/core/monitoring/infrastructure.py:160/168/1096/1103`） | 未加重复列名保护 | 🟡 | 待立项批量评估（Cody 提示项，本轮**未实测未改**） |
| **O-45** | 全量 pytest 5 条既有失败（见 §6 归因） | O-40 开关后测试未同步 / scripts 命名空间漂移 / 用例数据漂移 | 🟡 | 1 项已修，2 项待治理 |

---

## ✅ 行动清单

| # | 行动 | 负责 | 紧急度 | 预期完成 |
|---|------|------|--------|---------|
| 1 | 今晚 22:00 周期验证：`[self_evolve] 完成: SUCCESS` 且 `[INNER-FAILED]` **0 条**（自进化不再空转） | 值班/自动化 | P0 | 2026-10-08 复检 |
| 2 | 立项排查 **O-42**：确认 `final_prediction.json` 与 pre_sale 是否应同口径；若否，C5 基准改为 preview↔pre_sale，并保留换号告警 | 架构 + 主理人 | P1 | 下轮拍板 |
| 3 | 修 `test_o37_logger_namespace` 漂移（`scripts/` 下 2 个新脚本）与 `test_window_drift_observer_gaps` 数据漂移用例 | 测试 | P2 | 下轮 |
| 4 | 评估 **O-44** 同类 `df[c]` 布尔范式是否需统一加固（批量 + 影子证明后实施） | 代码审查 | P2 | 立项 |

---

## ⚠️ 待完善 / 已知局限

- **修复 #1 尚未在真实 22:00 周期跑过**：等价性由「复现脚本 ✅ + 单测 T3/T5 逐位等价」证明；真值确认须待今晚周期。
- **O-42 未定位到最终根因**：已知离群方与多窗融合差异，但**未改任何预测代码**，本轮仅增强可观测性。
- `final_prediction.json` ΣP=1.0000 系中间产物（O-33，非缺陷），交付链路（pre_sale / report_info / archive）Σ 逐位一致。
- `experiments/` 被 .gitignore 覆盖，本轮未新增工具脚本。
- guard 日志 **全文件** ERROR 2567 为历史累计（近 4000 行区间 ERROR=0），未逐条回溯。

---

## 📚 数据来源 & 成员产出索引

- 主理人实测：`logs/daily_cycle_run_PROD_20261006.log`（L77794+ 共 245,049 行）、`logs/workflow_state.json`、`logs/scheduler_v8_status.json`、`logs/system.log` + `system.log.1`、`data/archive/prediction_archive.json`、`data/archive/reports/email_2026266.html`、`health/determinism_check.json`、`logs/restart_cap.json`、`logs/pre_cycle_audit_exit.json`、`results/pre_cycle_audit_20261006.md`、`logs/pl5_guard.log`
- Cody（code-reviewer）：dtype 口径复核（`select_dtypes(np.number)` 含 timedelta64、不含 bool）、`[INNER-FAILED]` 标签语义分级建议 —— **已采纳**
- Rex（sre-engineer）：自愈层/审计门核验、**发现 10-06 07:28 同一根因致 pre_sale 失败使该轮 12/20（失败 8）**、C5 历史 7 次通过基线、最终预测离群方定位 —— **已采纳并 trust-but-verify（`sed` 复核 L39602 / L322250-300 属实）**
- 提交：`bb02c5a`（分支 `fix/dtz-stage1-nonhotpath`，**未 push**）

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。

---
---

# 批次 2 · 遗留问题项修复（2026-10-07 07:30–08:05）

**触发**：客户指令「修复问题项」，对象为批次 1 报告行动清单第 3/4 项与观察项 O-42 / O-43 / O-44 / O-45。
**工作流**：工作流 1（综合代码审查）+ 工作流 5（技术债处置）
**参与成员**：Cody（code-reviewer）、Tessa（testing-expert）、主理人（编排 + 实测复核 + 落地）

## 📌 TL;DR

- 4 项问题全部修复：**O-42（🟠 根因级）／ O-43（🟡）／ O-44（🟡）／ O-45（🟡）**
- 其中最关键的是 **O-42**：C5 确定性自检首次 0/5 不是"两条路径本就不同源"，而是 **final_prediction 的策略权重被静默清空**的真实缺陷
- 严重度分布：🔴 0 / 🟠 1 / 🟡 3 / 🟢 0；**无阻塞项**
- 全量回归 **1169 passed / 0 failed / 1 skipped**（批次前基线 1152 passed / **5** failed），冒烟 **exit 0**

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过 |
| 阻塞项数量 | 0 |
| 关键行动项 | 3 条 |
| 建议下一步 | 今晚 22:00 验证 C5 自检是否回到 5/5 |

## 🔍 修复明细

| # | 项 | 严重度 | 根因（file:line + 实测） | 修法 | 状态 |
|---|-----|--------|--------------------------|------|------|
| 1 | **O-42** C5 确定性 0/5 | 🟠 | `window_winners_fusion.py:378/380` 快照取 `model_weights`/`feature_selection` —— `EnhancedPL5Predictor` 上**不存在**这两个属性（真名 `_strategy_weights` / `feature_selection_method`，`enhanced_predictor.py:1017/1021`）⇒ getattr 恒 None ⇒ 还原调 `apply_strategy_weights(None,…)` 走 else 分支把 `_strategy_weights` 置 None（`enhanced_predictor.py:3766`，不打「已应用策略权重」日志）。**日志铁证 L322384：只打 ensemble_method、无权重行** | 快照改取真属性；还原按 `_STRATEGY_WEIGHT_ORDER` 回灌；集成/特征法双保险兜底 | ✅ 已修 |
| 2 | **O-43** F821 | 🟡 | `auto_scheduler_v8.py:50` except 块内用未导入的 `get_logger`（ruff F821 实测）⇒ 触发即 NameError 掩盖原异常 | 改模块级 `logging.getLogger("PL5.src.app.auto_scheduler_v8")`；移除随之冗余的 L9 `# noqa: F401` | ✅ 已修 |
| 3 | **O-44** 同类布尔歧义范式 | 🟡 | `infrastructure.py`（8 处）与 `multi_feature_fusion.py`（2 处）的 `df[c].isna().any()` / `np.isfinite(df[f]).all()` / `df[c].dtype`，重复列名下同样抛 `ValueError: truth value of a Series is ambiguous` | 新增单一真源 `src/core/utils/df_access.py`；10 处改按位置访问 | ✅ 已加固 |
| 4 | **O-45** 测试失败 | 🟡 | 2 条：`test_o37_logger_namespace` 豁免行号随源码漂移（75→76→80）；`test_window_drift_observer_gaps` 数据漂移用例 | 行号复校（Tessa）；数据漂漂移用例修正。**未弱化任何断言** | ✅ 已处置 |

## ⚖️ O-42 红线判据：修复会不会改对外发布的号码？

**结论：不会。** 三层实测：

| 判据 | 实测结果 |
|------|---------|
| 归档 2026266 装的是哪一份？ | `archive == pre_sale` **逐位 True**；`archive == final` **False** |
| 报告/邮件用哪一份？ | `analyze_and_send.py:247` 显式优先 `pre_sale_prediction.json`，final 仅作 fallback |
| final 与 pre_sale 是否一致？ | **False**（wan/qian/shi 仅排序不同，bai/ge 集合就不同） |

⇒ 被污染的是 `final_prediction.json`，**对外发布链路走的是 pre_sale，未受影响**。
修复的真实收益在别处：`auto_scheduler_v8.py:4535` 的 `feedback_learning` **消费 final_prediction.json** —— 修好后它才拿得到正确权重下的结果。

**影子对照（红线要求的等价性证明）**：复刻本轮污染链（3 组 apply_strategy_weights）

```
快照前  策略权重 = [0.38, 0.08, 0.08, 0.107, 0.127, 0.226]
污染后          = [0.34, 0.08, 0.08, 0.12,  0.14,  0.24 ]
还原后          = [0.38, 0.08, 0.08, 0.107, 0.127, 0.226]   ← 修复前为 None
还原 == 快照前 ? True
```

## 🧪 可达性实证（O-44，避免"改死代码"）

| 模块 | 引用方 | 是否日循环主链 |
|------|--------|----------------|
| `multi_feature_fusion.py` | 仅 `src/ai/api.py:1894/1913/1922` | ❌ 否（**实测无 API/uvicorn 进程**） |
| `infrastructure.py` | 经 `src/tools/__init__.py:20` 导入；`DataLoaderTool`/`ValidationTool` 仅由 AI agent `registry.execute_tool` 编排调用 | ❌ 否 |

⇒ 10 处均属**潜伏同族地雷**（同根因已在主链爆过两次），非热路径；加固为"崩溃 → 优雅降级 + WARNING 留痕"，唯一列名下逐位等价。

## ✅ 行动清单

| # | 行动 | 负责 | 紧急度 | 预期完成 |
|---|------|------|--------|---------|
| 1 | 今晚 22:00 验证：C5 自检是否回到 **5/5**（O-42 修复的真值确认），且 `[self_evolve] 完成: SUCCESS`、`[INNER-FAILED]` 0 条 | 值班/自动化 | P0 | 2026-10-08 复检 |
| 2 | 观察 `final_prediction.json` 的 `weights_used` 是否变为**恒定的策略权重**（而非逐位动态），确认污染链已断 | 值班 | P1 | 2026-10-08 |
| 3 | O-39（10 处语义通道名是否统一）与 O-23（copula 持久化）仍需拍板立项 | 架构 + 客户 | P2 | 待排期 |

## ⚠️ 待完善 / 已知局限

- O-44 的 10 处经实测**不在日循环主链**，其修复收益是"防未来引爆"，本轮无直接可观测收益；仍有 21 处 `.dtype` 与 8 处 dtype-helper 的同类写法散落在 `scripts/` 下（非生产），未纳入本批。
- O-42 修复会改变 `final_prediction.json` 的内容（B→A），若下轮出现 C5 仍 <5/5，须先排除"O-41 改变特征数值"这一混淆项再判定。
- 本批仅做了单元级影子对照，**未做端到端真实推理 A/B**（需等今晚 22:00 生产窗口）。

## 📚 数据来源 & 成员产出索引

- 主理人实测：`auto_scheduler_v8.py` L9/L50/L80、`window_winners_fusion.py:374-396`、`enhanced_predictor.py:1017/1021/3761/3766`、`analyze_and_send.py:247`、`logs/daily_cycle_run_PROD_20261006.log` L322234–322602、`data/archive/prediction_archive.json`、`logs/final_prediction.json`、`logs/pre_sale_prediction.json`
- Cody（code-reviewer）：O-42 判定 **(b) 真实缺陷** + A1–A6 证据链（与我的独立实测一致，含"contract_aligned 是覆盖前打印、特征法不是根因"的前提修正）；O-44 审查 7 条，其中 2 条阻塞项（helper 零测试、视图写回副作用警示不足）已在本批补齐
- Tessa（testing-expert）：O-45 两条归因（均为**用例漂移**，非生产缺陷）+ 方案 A 建议 + 豁免行号复校（O-37 5 passed、window_drift 25 passed、ruff 全绿）
- 备份：`backups/20261007_072938_auto_scheduler_v8.py`、`backups/20261007_073503_infrastructure.py`、`backups/20261007_073503_multi_feature_fusion.py`、`backups/20261007_074327_window_winners_fusion.py`（HEAD 基线）
- 提交：**`ade2cf8`**（分支 `fix/dtz-stage1-nonhotpath`，**未 push**）

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。

---
---

# 批次 2 · 遗留问题项修复（2026-10-07 07:30–08:10）

**触发**：客户指令「修复问题项」——对象为批次 1 报告行动清单第 3/4 项与观察项 O-42 / O-43 / O-44 / O-45。
**工作流**：工作流 1（综合代码审查）+ 工作流 5（技术债处置）
**参与成员**：Cody（code-reviewer）、Tessa（testing-expert）、主理人（编排 + 落地 + 独立实测复核）

## 📌 TL;DR

- 4 项全部修复：**O-42（🟠 根因级）／O-43（🟡）／O-44（🟡）／O-45（🟡）**；严重度分布 🔴 0 / 🟠 1 / 🟡 3 / 🟢 0
- **最关键是 O-42**：C5 确定性自检首次 0/5 不是「两条路径本就不同源」，而是 **final_prediction 的策略权重被静默清空**的真实缺陷
- **不阻塞 22:00**：改动默认下一周期 22:00 生效；全量 pytest 1152→**1169 passed / 0 failed**，冒烟 exit 0

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过 |
| 阻塞项数量 | 0 |
| 关键行动项 | 3 条 |
| 建议下一步 | 今晚 22:00 验证 C5 自检是否回到 5/5 |

## 🔍 修复明细（按严重度）

| # | 项 | 严重度 | 根因（实测 file:line） | 修法 | 状态 |
|---|-----|--------|------------------------|------|------|
| 1 | **O-42** | 🟠 | `src/core/fusion/window_winners_fusion.py:378/380` 快照取 `model_weights` / `feature_selection`——`EnhancedPL5Predictor` 上**根本没有这两个属性**（真名 `_strategy_weights` @ `enhanced_predictor.py:1017`、`feature_selection_method` @ `:1021`）⇒ `getattr` 恒 None ⇒ 还原调 `apply_strategy_weights(None,…)` 走 else 分支置 `_strategy_weights=None`（`:3766`，不打「已应用策略权重」日志）⇒ final 主推理回落默认动态权重 | 快照改取真属性；还原按 `_STRATEGY_WEIGHT_ORDER` 回灌；集成/特征法双保险兜底 | ✅ |
| 2 | **O-43** | 🟡 | `src/app/auto_scheduler_v8.py:50` ruff **F821** `Undefined name 'get_logger'`（L71 才导入，except 块 L50 早于导入点）⇒ 触发即 NameError 掩盖原异常 | 改模块级 `logging.getLogger("PL5.src.app.auto_scheduler_v8")`；移除 L9 冗余 `# noqa: F401`（否则 RUF100） | ✅ |
| 3 | **O-44** | 🟡 | `infrastructure.py` 8 处 + `multi_feature_fusion.py` 2 处的 `df[c].isna().any()` / `np.isfinite(df[f]).all()` / `df[c].dtype`，重复列名下同样抛布尔歧义 ValueError | 新增单一真源 `src/core/utils/df_access.py`，10 处改按位置访问 | ✅ |
| 4 | **O-45** | 🟡 | `test_o37_logger_namespace` 豁免行号随源码漂移（75→76→**80**）；`test_window_drift_observer_gaps` 数据漂移用例 | 行号复校 + 用例修正，**未弱化任何断言** | ✅ |

## ⚖️ O-42 红线判据：会不会改对外发布的号码？

**结论：不会。** 三条独立实测：

| 判据 | 实测 |
|------|------|
| 归档 2026266 装的是哪一份 | `archive == pre_sale` **逐位 True**；`archive == final` **False** |
| 报告/邮件用哪一份 | `src/app/analyze_and_send.py:247` 遍历序 `("pre_sale_prediction.json", "final_prediction.json")`，pre_sale 优先 |
| 两份是否一致 | **False**（bai：final 含 0 / pre_sale 含 1；ge：final 含 8 / pre_sale 含 7） |

⇒ 被污染的是 `final_prediction.json`，对外链路走 pre_sale 未受影响。
**真正的受益方**：`auto_scheduler_v8.py:4535` 的 `feedback_learning` 消费 final_prediction.json——修好后才拿得到正确权重下的结果。

**影子对照（红线要求的等价性证明）**：复刻本轮污染链（3 组 apply_strategy_weights + 还原）

```
快照前  _strategy_weights = [0.38, 0.08, 0.08, 0.107, 0.127, 0.226]   ← pre_sale 口径
污染后                    = [0.34, 0.08, 0.08, 0.12,  0.14,  0.24 ]
还原后                    = [0.38, 0.08, 0.08, 0.107, 0.127, 0.226]   ← 修复前为 None
还原 == 快照前 ? True
```

## 🧪 O-44 可达性实证（避免「改死代码」）

| 模块 | 引用方（实测） | 日循环主链？ |
|------|----------------|--------------|
| `multi_feature_fusion.py` | 仅 `src/ai/api.py:1894/1913/1922` | ❌ （**实测无 uvicorn/API 进程**） |
| `infrastructure.py` | 经 `src/tools/__init__.py:20` 导入；`DataLoaderTool`/`ValidationTool` 仅由 AI agent `registry.execute_tool` 编排调用 | ❌ |

⇒ 10 处属**潜伏同族地雷**（同根因已在主链爆过两次：10-07 00:03 自进化空转、10-06 07:28 pre_sale 失败致 12/20）。
加固语义 = 「崩溃 → 优雅降级 + WARNING 留痕」，**列名唯一时逐位等价**（旧实现 oracle 逐位比对通过）。

## ✅ 行动清单（按优先级）

| # | 行动 | 负责 | 紧急度 | 预期完成 |
|---|------|------|--------|---------|
| 1 | 今晚 22:00 验证 O-41 + O-42：`[self_evolve] 完成: SUCCESS` 且 `[INNER-FAILED]`/`[INNER-DEGRADED]` 0 条；**C5 自检是否回到 5/5** | 值班/自动化 | P0 | 2026-10-08 复检 |
| 2 | 观察 final_prediction.json 的 `weights_used` 是否变为**恒定策略权重**（而非逐位动态），确认污染链已断 | 值班 | P1 | 2026-10-08 |
| 3 | O-39（10 处语义通道名是否统一）与 O-23（copula 持久化债）仍需客户拍板立项 | 主理人 + 客户 | P2 | 待排期 |

## ⚠️ 待完善 / 已知局限

- O-44 的 10 处经实测**不在日循环主链**，收益是「防未来引爆」，本轮无可观测收益；`scripts/` 下另有同类写法（`.dtype` 21 处、dtype-helper 8 处）未纳入本批。
- O-42 修复会改变 `final_prediction.json` 内容（被污染 → 正确）。若下轮 C5 仍 <5/5，须先排除「O-41 改变特征数值」这一混淆项再判定。
- 本批仅做单元级影子对照，**未做端到端真实推理 A/B**（需等今晚 22:00 生产窗口）。
- ⛔ 过程偏差已纠正：改 `window_winners_fusion.py` 时**备份晚于编辑**（备份成了新代码），已改用 `git show HEAD:<path>` 重建真基线 `backups/20261007_074327_window_winners_fusion.py`。

## 📚 数据来源 & 成员产出索引

- 主理人实测：`ruff F821` @ `auto_scheduler_v8.py:50`；`grep -n "self.model_weights"` @ enhanced_predictor **零命中**；`_STRATEGY_WEIGHT_ORDER` 真源 `enhanced_predictor.py:3761`；日志 L322234/322347/322354/322369/**322384**/322579/322602；三份产物 `final_prediction.json` / `pre_sale_prediction.json` / `prediction_archive.json` 逐位比对；`numeric_positions` vs `select_dtypes(np.number)` 多 dtype 等价性
- Cody（code-reviewer）：O-42 判定 **(b) 真实缺陷** + A1–A6 证据链；修正我的前提（contract_aligned 是覆盖前打印，两条路径最终都是 all，特征法不是根因）。O-44 审查 7 条，2 条阻塞（helper 零测试、视图写回副作用警示不足）已补齐
- Tessa（testing-expert-2）：O-37 豁免行号复校 76→**80**（O-37 5 passed / window_drift 25 passed / ruff 全绿）
- 备份：`20261007_072938_auto_scheduler_v8.py`、`20261007_073503_infrastructure.py`、`20261007_073503_multi_feature_fusion.py`、`20261007_074327_window_winners_fusion.py`
- 提交：批次 1 `bb02c5a` → 批次 2（分支 `fix/dtz-stage1-nonhotpath`，**未 push**）

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
