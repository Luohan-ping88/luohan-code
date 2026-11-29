# PL5 日循环复检报告 — 2026-10-08（数据末尾期号 2026266 / 预测目标期号 2026267）

**日期**：2026-10-08 06:20–07:0x（自动化无人值守）
**工作流**：每日日循环复检（1–9 项）
**参与成员**：工程督导（主编排）＋ Cody（code-reviewer，只读交叉复核，结论见 §7）
**对象日志**：`logs/daily_cycle_run_PROD_20261007.log`（243,272 行，**单段** 22:24:08 → 04:36:32）

---

## 📌 TL;DR

- **预测目标期号 2026267 期复检通过（数据末尾期号 2026266）**：1–6 项全 ✅，零阻塞项。
- 主链 **20/20 completed**，四段式 **主链执行 5 / 复用回调链结果 15 / 未执行(槽位超时) 0 / 失败 0**；`[INNER-FAILED]`=0、`[INNER-DEGRADED]`=0、`[self_evolve] 完成: SUCCESS` → **O-41、O-42 真值确认并闭环**。
- 产出齐全：台账 2026267 五位置 8 码（ΣP 0.8342–0.8556）、`email_2026267.html`(43,475B)、lock=sent、邮件成功；B+H 配对 10×(2026266→2026267)；断号恒 5 期、落后=无。
- **本轮发现并修复 3 处审计/体检脚本缺陷（commit `f2dbca7`，未 push）**：P2.2 契约锁校验连续 3 轮假 FAIL、P3 深度体检报告整份崩溃、P1.4 负例 ERROR 污染 system.log；另新增 O-35 决策敏感性期报工具。
- 严重度分布：🔴 0 / 🟠 0 / 🟡 3（O-48/O-49/O-50，均已修）/ 🟢 1（O-51 新登记，非缺陷）。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过（零阻塞） |
| 阻塞项数量 | 0 |
| 关键行动项 | 3 条（已在本轮执行）＋ 3 条下轮必查 |
| 周期耗时 | **22343.2s ≈ 6h12m23s**（22:24:09 → 04:36:24） |
| 本轮落地 | 3 修复 + 1 只读工具 + 1 回归锁（37 passed） |
| 建议下一步 | 维持现状；下轮重点验 P2.2 回 PASS、P3 报告产出、负例 ERROR 归零 |

---

## 1. 主链结束状态 ✅

| 判据 | 实测 | 结论 |
|------|------|------|
| `workflow_state.json` | `workflow_status=completed`，tasks 20/20 **全 completed**，cycle_date=2026-10-07 | ✅ |
| 四段式汇总（L243250） | `20/20 完成, 耗时 22343.2s（主链执行 5 / 复用回调链结果 15 / 未执行(槽位超时) 0 / 失败 0）` | ✅ Z=0, W=0 |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | 主链日志 **0 / 0**；system.log 窗口内 **0 / 0** | ✅ |
| `[self_evolve] 完成` | L173842 `完成: SUCCESS 漂移=stable 模式=normal 策略=default 模块={drift/adaptive_lr/strategy/super_learning/interpreter 全 ok}` | ✅ **O-41 闭环** |
| `scheduler_v8_status.json` | `last_run_success=true, 20/20, last_failed_tasks=[], last_timeout_tasks=[]` | ✅ 自洽 |

> 注：本轮日志**只有一段**（`PL5 V10.3 自动调度器` 抬头仅 L2 一处），无续跑拼接，判定无歧义。

## 2. 产出齐全性 ✅

| 项 | 实测 | 结论 |
|------|------|------|
| 台账 2026267 | `source=precomputed_reuse`（正常值，非 `instant_inference` 兜底）；`reconciled=False`（当期未开奖） | ✅ |
| 五位置 8 码 | wan `[8,3,2,0,1,4,5,7]` / qian `[7,3,8,9,1,6,4,2]` / bai `[3,1,9,8,4,2,5,7]` / shi `[4,0,5,6,3,7,9,2]` / ge `[2,1,0,9,3,7,5,8]` | ✅ |
| ΣP | 0.8365 / 0.8537 / 0.8491 / 0.8342 / 0.8556（区间 0.81–0.86） | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | 五位置 **全部 True** | ✅ |
| `probabilities ≡ round(fused,4)` | wan/qian/bai/ge **0**；shi 的 digit5 差 **1.0e-04**（见 O-51） | ✅（非缺陷） |
| 邮件 | `data/archive/reports/email_2026267.html` 43,475B；`email_send_lock.json` period=2026267 status=sent；L243187「✓ 邮件发送成功」 | ✅ |
| 当期对账 | 2026266 已 `reconciled=True`（实际 1/2/1/7/2，Top-8 命中 **4/5**，属 i.i.d. 正常波动） | ✅ |

## 3. 数据新鲜度（B+H 闸门） ✅

| 判据 | 实测 |
|------|------|
| 配对串 | 「截止期号: 2026266」×10、「预测目标期: 2026267」×9 → 差恒为 1 ✅ |
| 例外说明 | 另有 1 条 `旧模型历史数据截止期号: 2026265, 当前最新期号: 2026266`（L142533，重训对照输出，非 B+H 配对串） |
| 连续性脚本 | `scripts/check_prediction_archive_continuity.py` 直接取码 **EXIT=1（常态基线）**；断号恒 **5 期** `[2026190,2026202,2026203,2026224,2026233]` 未增加；落后=无 |
| 休市锁 | `pre_cycle_audit.lock` 不存在（非休市） |

## 4. 错误扫描 ✅

| 范围 | 结果 |
|------|------|
| 主链日志 | Traceback **0** / ERROR **0** / CRITICAL **0** / FAILED **0**（连续第 N 轮零硬错误） |
| 主链 WARNING | 21 条，全部为已定性良性类：adaptive_lr WinError32×4、内存 80.2%>80.0%、知识图谱反推×1、regret 候选数<8 截断守卫、实验 paused 防 TTL 复活、COPULA-RAMP×5（O-23 默认关闭）、资源降并行 |
| `system.log`(+`.1`) 窗口 22:20–04:20 | ERROR **1**（`pipeline DOWN -> restarting (restart #1 today)`，guard 设计行为）／CRITICAL 0／WARNING 20（同上良性类） |
| 打点 | `[O-15][TOPK-MARGIN]` **5**（≤5 达标）／`[O-23][COPULA-RAMP]` **5**（≤5 达标）／`[O-29][PATTERN-SCAN]` **1**（O-31 修复后每轮必现 ✅）／`[O-35][S-SWITCH]` 61（新打点落盘 ✅） |
| `[LightGBM]` 噪声 | 按口径排除，不计入 |

> ⛔ 口径修正（本轮踩坑）：`system.log` 同时存在 `| ERROR |`（PL5 处理器）与 ` - ERROR - `（标准 logging）两种格式，只匹配一种会漏检；已把该口径固化进 `scripts/_recheck_systemlog_scan.py`。

## 5. 自愈层 ✅

| 项 | 实测 |
|------|------|
| guard | **PID 10492** 单实例（psutil 排自身 PID + 非 python 父进程 + cmdline 末元素精确复核），与 10-07 复检一致未漂移 |
| keepalive | **PID 9508** 单实例 |
| pipeline | **0**（空窗期，修复闸门全开） |
| `pl5_guard.log` | 持续 `keep-alive alive` ＋ `today's cycle already succeeded -> skip restart` |
| `restart_cap.json` | `{restart_day: 2026-10-07, restart_count: 1}` ≤ 6 ✅ |
| 交叉核对 | `last_run_success=true` ↔ `last_failed_tasks=[]` ↔ `last_timeout_tasks=[]` 自洽 ✅ |
| 21:55 defer 日志 | 全字段齐全：`blocked=False reason=pre-cycle audit running valid_until=- lock_pid=... lock_age=...s defer_held=...s`（必查项 ⑥ 达标） |

## 6. 审计门（P-6c / O-4） ✅（含一处待修复项）

| 判据 | 实测 |
|------|------|
| `pre_cycle_audit_exit.json` | `status=finished, exit_code=0` @2026-10-07 22:24:01 ✅ |
| `results/pre_cycle_audit_20261007.md` | L5「**放行判定**: GATE_PASS — 放行启动日循环」✅；总耗时 21.9min / 预算 90min；阻塞门未过项 0 |
| `ALERT_PARAM_NOT_PERSISTED` 近 48h | system.log 与 system.log.1 均 **0** ✅ |
| **P2.2 契约锁严格校验** | ❌ FAIL rc=1，**连续 3 轮（10-05/10-06/10-07）** → 本轮定位并修（O-48） |
| **P3 深度代码体检** | ⚠️ WARN，实为 `daily_check.py` **报告生成崩溃**，整份报告缺失 → 本轮修（O-49） |
| P1.4 任务映射自检 | ✅ PASS，但底层负例向 system.log 打 2 条 ERROR → 本轮修（O-50） |

## 7. 本轮落地（第 7 条全权授权，commit `f2dbca7`，**未 push**）

| # | 观察项 | 问题与根因 | 修法（file:line） | 验证 |
|---|--------|-----------|------------------|------|
| 1 | **O-48 🟡** | `scripts/validate_contract_lock.py` 直接比对**未净化**特征列；R8 后 `extract_all_features(honor_contract=True)` 恒多出 15 个契约外 ride-along 列（`wan_omission_cur/_mean100/_max100` …），生产侧一律用 `purge_ridealong_from_contract()` 净化 ⇒ 10-05 起恒 FAIL 假失败 | 与生产共用同一真源：新增 `load_purge()`（L51-58），比对前双侧净化（L95-107）；契约侧若出现 ride-along（10-06 事故签名）仍判 FAIL（L128-134） | 实跑 **rc=0**：「净化后特征列 = 171 / 契约侧含 ride-along = 0 / 顺序一致 True」；md5 校验 `models/structural_break_state.json`、`models/feature_versions/latest.json` **运行前后完全一致** |
| 2 | **O-49 🟠** | `scripts/daily_check.py` 的 `generate_report()` 对 findings 统一取 `.severity`，而 Self-Learn Health / 过程监控 / 决策台账等检查项 append 的是**多行字符串** ⇒ `AttributeError: 'str' object has no attribute 'severity'`，P3 体检报告整份不产出 | 新增 `_coerce_findings()`（L192-215）＋ `CheckResult.__init__` 归一（L222）：Finding 原样透传，字符串包装为 `Finding(P3,"Info","",0,文本)` | **A/B 证明**：旧版（backups 基线）复现崩溃，新版成功生成；新增回归锁 `tests/unit/test_daily_check_str_findings.py` **3 passed** |
| 3 | **O-50 🟡** | `scripts/_test_taskmap_selfcheck.py` 负例（`del Cls.task_reconcile_archive`）必然打 2 条 ERROR 到 system.log，与「主链 def 真被误删」告警**同形** ⇒ 每日复检第 4 条必然误报 | 负例期间抬 logger 级别并在 `finally` 恢复（L51-74），判定逻辑一字未改；logger 取自被测模块 `mod.logger`（真实名 `PL5.scheduler`，`getLogger("scheduler")` 取到的是空 logger，首版已踩坑） | 实测 system.log 仅 **+1 行**（正例 INFO）；脚本 exit 0 且打印 `ALL_SELFCHECK_PASS` |
| 4 | 新工具 | O-35 要求「每期须报 margin 与两次推理 max\|Δp\|」，此前无现成工具 | 新增 `scripts/o35_decision_margin_report.py`（纯只读） | 实跑 exit 0，输出见 §8 |

**验证三件套**：`py_compile` 8/8 OK；`ruff` 与备份基线**逐码一致（5 条存量码，零新增）**；定向 pytest **37 passed**（含 `test_o37_logger_namespace::test_no_drift` → O-39 豁免仍有效、未因 src 改动漂移）；`pre_deploy_smoke.py` **EXIT=0**（「今晚 22:00 可安全加载新代码」）；生产健康 guard 1 / keepalive 1 / pipeline 0。

## 8. O-35 决策敏感性（逐期实测）

`scripts/o35_decision_margin_report.py --last 2` 输出（C5 期 2026267：`n_matched=5/5`，整体 max|Δp| = **0.0**）：

| 位置 | margin(8/9) | margin(1/2) | max\|Δp\| | 判读 |
|------|-------------|-------------|-----------|------|
| wan | **9.200e-05** | 1.894e-03 | 0.000e+00 | 确定性成立（最薄位） |
| qian | 3.045e-03 | 2.454e-02 | 0.000e+00 | 确定性成立 |
| bai | 9.610e-04 | 1.069e-02 | 0.000e+00 | 确定性成立 |
| shi | 2.817e-03 | 2.873e-02 | 0.000e+00 | 确定性成立 |
| ge | 3.590e-03 | 3.847e-02 | 0.000e+00 | 确定性成立 |

> 纪律说明：**margin 9.2e-5 是 wan 位第 8 个号的翻转临界**——双推理逐位一致（max|Δp|=0）证明本轮交付确定，但任何量级接近 1e-4 的数值扰动都足以换掉该号；不得因「差异不可统计检出」而断言无影响。

## 9. 观察项状态

| ID | 状态 | 本轮证据 |
|----|------|---------|
| O-23 copula 退化 | 活跃·默认 off | COPULA-RAMP 5 条（≤5）；`copula_tau_sig` 持久化债仍列 P2 |
| O-29 形态感知 v2 | 观察 | `[O-29][PATTERN-SCAN]` 1 条（扫描位置=3 触发=0） |
| O-33 final_prediction Σ=1 | 非缺陷 | 未复现为问题 |
| O-35 决策敏感性 | 判据级 | 见 §8；新增工具固化 |
| O-39 命名空间豁免 | 待拍板 | `test_o37::test_no_drift` 通过，10 处豁免仍有效（src 有改动但未漂移） |
| O-40 task_slot_timeout 开关 | 维持关闭 | 四段式 Z **恒 0** ✅ |
| O-41 副道 NaN 护栏 | **闭环** | `[self_evolve] 完成: SUCCESS` + INNER 失败/降级 **0 条** ✅ |
| O-42 C5 0/5 | **闭环** | `[C5 自检] 确定性影子比对通过`（5/5），`health/determinism_check.json` max_abs_dp=**0.0** ✅ |
| O-46 排序信号 | 监控中 | `o46_rank_signal_monitor.py` **exit 0**；轨迹 final z=**+1.57**、peak +1.84、MC p=**0.0517** → **未达准入门**（判据预注册冻结，不得因 z 抬升改判据） |
| O-47 权重重放 | 已闭环 | shrink=0.30 维持，本轮不改 |
| **O-48** 契约锁校验假 FAIL | **新增→已修** | 见 §7-1 |
| **O-49** daily_check 报告崩溃 | **新增→已修** | 见 §7-2 |
| **O-50** 负例 ERROR 污染 | **新增→已修** | 见 §7-3 |
| **O-51** 归档概率舍入 tie | **新增·🟢 非缺陷** | 近 12 期 480 个「位·号」比对中出现 **4 处** 1e-4 级差：2026256 ge（digit5 +1.0e-4、digit7 +1.0e-4）、2026267 wan（digit5 **−1.0e-4**）、2026267 shi（digit5 +1.0e-4）；max\|diff\| = 1.0000000000000286e-04（浮点略 **超过** 1e-4）→ 复检容差须取 **1.5e-4**。**top_k 与交付号码不受影响**；不动生产 |

## 10. Cody（code-reviewer）独立交叉复核

| 条目 | 我的结论是否正确 | 证据（复核实测） | 严重度 | 追加动作 |
|------|------------------|------------------|--------|----------|
| O-48 validate_contract_lock | ✅ 正确，**未弱化** | 净化只作用于「已知 ride-along 名单」，179/186 类未知多余列仍计 extra → FAIL；契约侧 ride-along 仍 FAIL（保留 10-06 事故可检出性） | 🟡 | 无 |
| O-49 daily_check 归一 | ✅ 正确 | 归一在 `CheckResult.__init__`，同时覆盖 `generate_report` 与 `main` 统计（原 1135 / 1408-1412 行一带）；字符串本无 severity 语义，定 P3 不掩盖高严重度 | 🟠 | 无 |
| O-50 负例 ERROR 抑制 | ✅ 正确 | 只作用于显式取得的对象（无全局 `logging.disable`）；`finally` 路径全恢复；`mod.logger` 无副作用 | 🟡 | 无 |
| O-51 归档舍入 tie | ⚠️ **我的实测被修正** | 复核实测 **4 处**（非 2 处）：2026256 ge×2、2026267 wan（**反向 −1.0e-4**）、2026267 shi；max\|diff\| 浮点略 > 1e-4 → **容差应取 1.5e-4**（我原写 1e-4 会被自身判据误判失败） | 🟢 | 改容差，不动生产 |

**总评**：3 处改动**可安全带入今晚 22:00 周期**；建议复检侧概率一致性校验按 **1.5e-4** 容差执行。

## 11. 提示词滚动自更新（第 9 条）

已 `automation_update`（id `63f247f2…`）只重写 prompt 并回读校验：1–9 条结构完整、第 7 条全权授权与红线仍在；新增第 4 条「system.log 双格式」与第 7 条「PL5.\<name\> logger / 排除 venv」纪律；活跃观察项清单保持 **10 条**（O-23/29/35/39/40/46/48/49/50/51），O-41、O-42 转入已闭环；下轮必查 10 条已更新。

---

## ✅ 行动清单

| # | 行动 | 负责角色 | 紧急度 | 状态 |
|---|------|---------|--------|------|
| 1 | P2.2 契约锁校验对齐 `purge_ridealong_from_contract` 真源 | 工程督导 | P1 | ✅ 已修 `f2dbca7` |
| 2 | daily_check 字符串 finding 归一，恢复 P3 报告 | 工程督导 | P1 | ✅ 已修＋回归锁 3 passed |
| 3 | 任务映射负例不再向 system.log 打 ERROR | 工程督导 | P2 | ✅ 已修，实测 +1 行 |
| 4 | O-35 逐期 margin / max\|Δp\| 工具化 | 工程督导 | P2 | ✅ 新增只读脚本 |
| 5 | 下轮验 P2.2 回 PASS / P3 报告产出 / 负例 ERROR 归零 | 下轮复检 | P2 | ⏳ |
| 6 | O-51：复检侧概率一致性校验改用 **1.5e-4** 容差（Cody 修正，不动生产） | 下轮复检 | P3 | ⏳ 已写进提示词 |

---

## ⚠️ 待完善 / 已知局限

- 历史日循环日志已被 P4 自动修复压缩（`.gz`），本轮**无法**给出与 10-06 周期的耗时对比，仅记录本轮 6h12m23s。
- P2.2 修复后需**连续 2 轮**观察确认 PASS 稳定；若再 FAIL，需回到 `[R8 遗漏池]` 上游而非继续放宽校验。
- O-49 的修法把字符串 finding 定为 P3/Info：这些条目本就无 severity 语义，若后续某检查项用字符串表达高严重度问题，应改为结构化 `Finding`，不可依赖本归一。
- O-51 若出现频率显著上升（>5% 位置·期），需回查生产舍入实现（推测为 half-up/`%.4f`），本轮因 2/60 频率且零交付影响，判定不立项。

---

## 📚 数据来源 & 成员产出索引

- 主链日志 `logs/daily_cycle_run_PROD_20261007.log`（243,272 行）
- `logs/workflow_state.json`、`logs/scheduler_v8_status.json`、`logs/restart_cap.json`、`logs/pre_cycle_audit_exit.json`
- `data/archive/prediction_archive.json`（193 条）、`data/archive/reports/email_2026267.html`
- `health/determinism_check.json`（C5）、`models/feature_versions/latest.json`（契约 171）
- 本轮新增/修改：`scripts/validate_contract_lock.py`、`scripts/daily_check.py`、`scripts/_test_taskmap_selfcheck.py`、`scripts/o35_decision_margin_report.py`、`tests/unit/test_daily_check_str_findings.py`、`scripts/_recheck_{proc_scan,systemlog_scan,whitelist_health}.py`
- 备份：`backups/20261008_064049_{validate_contract_lock,daily_check,_test_taskmap_selfcheck}.py`、`backups/20261008_064343_{structural_break_state,latest}.json`
- 提交：`f2dbca7`（分支 `fix/dtz-stage1-nonhotpath`，**未 push**，remote 为空）

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
