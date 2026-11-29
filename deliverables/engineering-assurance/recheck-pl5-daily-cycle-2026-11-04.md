# PL5 日循环复检报告 — 2026-11-04 06:20（目标期号 2026294）

> 复检人：MVP开发专家团（自动化无人值守）｜分支 `fix/dtz-stage1-nonhotpath`｜remote 恒空未 push
> HEAD 复检起点 `5d3e1e3`（11-03 10:07）｜A 类产物入库 `41da9ba`（本轮新增）

## 结论：🟠 有条件通过 —— 1 起生产事故（已根因、已修复、已恢复、已验证），修复未入库待人工提交

**事故**：send_report 因 `9c1ac7e`（11-03 09:51）引入的 `datetime` 未定义回归，11-04 02:03 起连败，6 个下游 sweep 被 DEP-GATE 连锁阻断，guard 烧尽 6/6 重启配额后停手。并行会话 05:49 修复（页脚 `datetime.now()`→`now_utc8()`）、06:18 恢复性重跑 send_report 成功，邮件已发出（2026294）。**客户可见交付已恢复；6 个影子 sweep 本轮缺失，下周期自然恢复。**

## 1. 事故时间线（全部实测）

| 时刻 | 事件 | 证据 |
|---|---|---|
| 11-03 22:45 | 审计 pass1 启动 | schtasks PreCycleAuditGate LastRunTime |
| 23:26:34 | 审计 pass1 **GATE_BLOCK**（pytest 失败 2 项=并行会话未完成的测试改动），锁保留至今日 22:01，告警邮件已发 | `results/pre_cycle_audit_20261103_pass1.md`、`logs/pre_cycle_audit_run_20261103_pass1.log` |
| 23:31:00 | 审计复跑（继承 BLOCK 锁，GATE_PASS 才收口释放） | `logs/pre_cycle_audit_run_20261103.log` 头部 |
| 23:53:27 | 审计 pass2 **GATE_PASS**（pytest rc=0），锁释放；pass1 归档为 _pass1（O-108） | `results/pre_cycle_audit_20261103.md`、`logs/pre_cycle_audit_exit.json`（finished/0） |
| 23:53:35 | guard 拉起主链（等审计放行 ⇒ 晚启动 42min，正常） | `daily_cycle_run_PROD_20261103.log:1` |
| 02:03:27 | 19/26 任务 SUCCESS（7791s 带内）后 **send_report 失败：`name 'datetime' is not defined`** | `daily_cycle_run_PROD_20261103.log:170828` |
| 02:04–02:08 | guard 重启 5 次，每轮 19 SKIPPED + send_report 复败 + 6 sweep BLOCKED | `daily_cycle_run_PROD_20261104.log`（5 个 banner） |
| 02:08:52 | 第 6 次重试耗尽，finalize=failed，guard 停手等待 23:01 | `logs/restart_cap.json`（6/6）、guard log |
| 02:08–06:18 | guard+sentinel 每分钟 ERROR 告警（正确行为） | `logs/pl5_guard.log`、`logs/cycle_sentinel.log` |
| 05:49:10 | 并行会话修复 `src/app/analyze_and_send.py:1131`（`datetime.now()`→`now_utc8()`） | git 工作树 +1/-1 |
| 06:18:22–53 | send_report 恢复性重跑**成功**，邮件发出 | `system.log:53917` + `email_send_lock.json`（status=sent, ts=06:18:53） |

**根因链**：`9c1ac7e` 提交信息自认「text_report 缺 f 前缀 ⇒ 已补 f」——补 f 前缀使 `{datetime.now()}` 开始求值，但模块从未 import `datetime`（页脚是全文件唯一裸用点，:13 已有 `now_utc8` import，:823/:912/:1423 同源用法长期正常）。09-15 `701f595` 起页脚为纯文本死串故数周不报错；11-03 09:51 起变为活 f-string，23:53 轮为首个暴露生产轮。**ruff F821 本可拦截（HEAD 版实测 3 errors 含 F821），该提交未跑 ruff。**

## 2. 修复验证（本团执行，未改代码、未提交）

| 项 | 结果 |
|---|---|
| py_compile | ✅ OK |
| ruff 对比 | 工作树 2 errors（既有风格债 I001 等）vs HEAD 3 errors——**修复净 -1（F821 消除）**，无新增 |
| 定向测试 | test_o74_email_retry + html_injection + precomputed_freshness + quality_trace + o84_o85 = **79 passed** |
| pre_deploy_smoke | ✅ exit 0（「今晚 23:01 可安全加载新代码」） |
| 全量 pytest tests/unit | ✅ **2461 passed / 3 skipped**（403.65s，含并行会话进行中的测试改动） |
| 入库状态 | ⛔ 未提交（红线：禁止自动化 commit 工作树）。**今晚 22:00 周期将加载该修复**；请人工确认后提交（仅 1 行） |

## 3. 常规复检读数

| 检查项 | 结果 |
|---|---|
| workflow_state | 26 任务：20 completed + 6 failed（全 blocked_by:send_report，事故后果）；workflow_status=failed |
| 产出齐全性 | 归档 2026294 ✓（五位齐全）；email HTML 31005B、section 5/5、div 157/157、覆盖保证说明 1、mtime=06:18:53 ✓；邮件双证据 ✓ |
| top_k ≡ argsort | 5/5 ✓（ge 位数字 1/5 精确并列 p=0.08433，Δ=0 集合相同，O-130 口径非缺陷） |
| ΣP(top8) | qian 0.8510 / bai 0.8679 / shi 0.8624 / ge 0.8512 在带内；**wan 0.8955 越上界 0.87**（见 O-131）；maxdiff 全 0 |
| 契约 | feature_cols **171** ✓ |
| 连续性 | exit 1（常态）：断号恒 5 期未增、落后=无、配对差 1（末 2026293/目标 2026294） |
| 哨兵（只读主臂） | n=70、σ̂=0.008507、主臂 LLR **−11.068** NO_INFORMATION、BF01≈19.8、exit 0 |
| model layer | verdict=WARN——唯一 issue 即 wan ΣP 越界（pending_validation=False） |
| fusion_trace / raw_scores | 2026294 计 5 行 ✓；raw_model_scores 末行含 2026294 ✓ |
| dq gate | severity=ok, reasons=[] ✓ |
| pvoted | n=76、p_fwer=**0.04755（连续 2 轮 <0.05）**、n<100 无样本外 ⇒ 不立项，继续只读（periods_needed=190） |
| 边缘晋升 | INSUFFICIENT_DATA（1/30 影子裁决，语料积累期，预期）；mechanism_events 全 suspected（2 条）✓ |
| 审计门 | exit.json finished/exit_code=0/GATE_PASS；daily_check 23:53:22 早于主链启动、过程监控 pass、PSI 五位置 ok、数据面 ok 7767 行、Git 节 warn（2 未提交测试文件=并行会话） |
| 自愈层 | guard 3824 / keepalive 3552 唯一且新鲜（selfheal exit 0）；restart_cap 6/6 烧尽（≤6 ✓，全部归因本事故）；计划任务 7 项齐（DailyCycle Disabled 267011 预期；PreCycleAuditGate=2 与 WB_DataCycleSentinel=2 均已归因） |
| 错误扫描 | 全窗 ERROR 360（≈guard cap 告警 ~270 + datetime 族 ~48 + DEP-GATE 级联；全部归因事故）/ WARNING 74 / CRITICAL 0 / INNER 0/0；M2 degenerate 与 COPULA-RAMP 设计态留痕 ✓ |
| A 类入库 | `41da9ba`：4 个 models/*.json（best_feature_config/best_hyperparams/data_version/strategy_combo_weights），无 .py、未 push ✓ |
| 任务22 | 本轮**无新行**（learning_artifact_sweep 被阻断）——事故豁免，下轮恢复 +1 |

## 4. 上轮观察项 ①–⑩ 复核

| # | 项 | 结果 |
|---|---|---|
| ① | O-129 首轮静默截断+幽灵锁 | **未再现（2/3 轮）**；昨夜审计两轮均有清晰留痕，非幽灵 |
| ② | kg_attribution 新鲜 + 致用≥1 | ✓（06:19:05；夜日志「知识图谱致用 1」） |
| ③ | research_sweep 消费 | ✓ 就绪 2 条、过门 0；台账累计 390 假设 0 通过；KB 219/219 全 reconciled |
| ④ | continuous_review 幂等 | ✓ 新开奖 2026293 ⇒ 新增 1 期、知识库 218→219 自洽 |
| ⑤ | cycle_invariants excluded_self | 本轮未执行（observability_center_sweep 被阻断）——事故豁免 |
| ⑥ | 哨兵只报主臂 | ✓ n=70 LLR −11.068 |
| ⑦ | O-35 margin | ✓ max\|Δp\|=0 全部位（双推理逐位一致）；margin(8/9) 最薄 ge 4.70e-04 ≥1e-5 |
| ⑧ | Top-8 命中 z | ✓ fused 口径 70 期/350 观测 **0.7600 z=−1.871** 未越 −1.96（Brier10 0.903461）；全档案口径 219 期/1095 观测 0.7826 z=−1.435 |
| ⑨ | drift/restart/计划任务 | drift=analyze_and_send.py 1 个（已验证，今晚生效）；cap 6/6（归因事故）；7 项齐 |
| ⑩ | A 类只认 models/ + test_o59 | ✓ `41da9ba` 仅 4 JSON；test_o59 **6 passed** |

## 5. 新登记观察项

| 编号 | 内容 | 处置 |
|---|---|---|
| **O-131** | **ΣP(top8) 首次越上界**：wan 0.8955 > 0.87（model layer WARN）。根因候选：`_swb_blend` change-aware nudge（structure_level=high、alpha=0.2、over_digits=[2,4,6] 恰为 wan top-3）使融合分布向近期超频数字集中。判据/展示语义类 ⇒ 复检轮不改门限 | 只登记；候选方向：①复核 blend 对「未过 FDR/置换信号」仍施加 nudge 的门控语义 ②ΣP 展示判据重定稿（上界是否应随融合链演进放宽） |
| 登记（不编号） | guard 对**确定性错误**（NameError）仍烧满 6/6 重启配额——重启不区分瞬态/确定性失败 | 候选专项：restart 前做错误签名去重；不动代码 |
| 登记（不编号） | `9c1ac7e` 未跑 ruff 即入库（F821 可拦）——流程缺口 | 候选：提交前 ruff 检查纳入 pre_deploy_smoke 或提交守门 |

## 6. 遗留/移交

1. **analyze_and_send.py 1 行修复未入库**（红线禁自动 commit）——请人工确认后提交；今晚 22:00 前不提交也会生效（工作树加载），但 drift 将持续 exit 2。
2. 并行会话 06:25 仍在改 `tests/test_fusion_arbitration.py`、`tests/unit/test_o67_git_resolver.py`、`scripts/benchmark/decision_latency.py`（本轮全量 pytest 已含其现状且全绿）；本轮未触碰。
3. 6 个被阻断 sweep 不补跑（影子观测性质，下周期 23:01 自然恢复，避免带外写状态）。
4. WB_DataCycleSentinel 将持续「pipeline down + cap 6/6」告警至今晚拉起——预期，非缺陷。

## 7. 下轮必查（滚动）
① O-131：wan ΣP 是否回落带内 / `_swb_blend` 是否再现 structure high；② analyze_and_send.py 是否已入库（drift 归零）；③ 6 sweep 是否恢复 + 任务22 恢复 +1；④ O-129 计数（3/3 则关闭）；⑤ pvoted n=77 与 p_fwer 稳定性；⑥ restart_day 翻转后 cap 归零；⑦ 修复后首个周期 send_report 全链成功；⑧ test_o59 六锁；⑨ O-35 最薄位与并列结构；⑩ A 类 commit 正常性。
