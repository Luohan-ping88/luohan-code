# PL5 排列五日循环复检报告（数据末尾 2026272 / 预测目标 2026273）

**日期**：2026-10-14
**工作流**：复检（工作流 4「部署前检查」变体 + 工作流 1「代码审查」交叉复核）
**参与成员**：Cody（代码审查师，只读交叉复核）/ Rex（SRE 工程师，只读交叉复核）/ 甄宇航（工程督导，编排 + 汇编）
**日志**：`logs/daily_cycle_run_PROD_20261013.log`（211,495 行，单段，23:20:37 → 05:15:59，周期 21320.6s ≈ 5h55m21s）

---

## 📌 TL;DR（执行摘要）

- **整体结论：🟢 通过**。主链 1–6 项全 ✅，0 阻塞；交付链路（邮件）本轮**真实送达**，O-74 修复守住。
- **严重度分布**：🔴 0 项 / 🟠 0 项 / 🟡 3 项（O-62 陈旧·红线待授权 / O-70 单点依赖 / O-74 重试路径未实战验证）/ 🟢 其余。
- **落地 3 项升级**（commit `003a29c`，未 push）：O-74-D 邮件瞬时网络族补全重试、O-76 monitor 导入禁令回归锁、O-77 任务 `return False` 纯观测留痕 + 行为锁。
- **唯一 ⚠️**：自愈层新鲜度 exit=2（O-62 鸡生蛋僵局，guard pid 3768 跑 2026-10-08 旧字节码），破局需外部重启 guard —— **属红线，未获授权，本轮未动**。
- **本周期硬性错误全 0**（Traceback / ERROR / CRITICAL / FAILED / INNER-FAILED / INNER-DEGRADED 六项全 0，连续第 14 轮）。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过 |
| 阻塞项数量 | 0 |
| 关键行动项 | 3 条（O-62 授权决策 / O-70 冗余 / O-74-D 实战验证窗口） |
| 建议下一步 | 见「行动清单」；O-62/O-73 授权包建议合并一次性执行 |

---

## 1️⃣ 主链结束状态

| 判据 | 实测值 | 判定 |
|------|--------|------|
| `workflow_state.json` tasks | dict，len=20，**20/20 completed**，retry_count 全 0 | ✅ |
| 四段式 | **主链执行 5 / 复用回调链结果 15 / 未执行(槽位超时) 0 / 失败 0** | ✅ |
| 真源 `scheduler_v8_status.json` | `last_failed_tasks=[]`、`last_timeout_tasks=[]`、`last_run_success=True` | ✅ |
| `[INNER-FAILED]` | **0** | ✅ |
| `[INNER-DEGRADED]` | **0** | ✅ |

日志原文（L211473）：
```
[05:15:59] [INFO] 完整流程执行完毕: 20/20 完成, 耗时 21320.6s（主链执行 5 / 复用回调链结果 15 / 未执行(槽位超时) 0 / 失败 0）
```

⛔ 注意：`workflow_state` 的 `retry_count` 在任务最终成功后会 reset 归零 ⇒ **状态文件会抹掉首次失败证据**，失败史只能回日志取证（本轮日志侧亦零失败，双口径一致）。

---

## 2️⃣ 产出齐全性

| 检查项 | 实测 | 判定 |
|--------|------|------|
| 归档条目 | `prediction_archive.json` 有 2026273（台账 199 条，范围 2026070–2026273） | ✅ |
| `source` | `precomputed_reuse`（台账先 `final_prediction` 后覆盖，正常） | ✅ |
| `instant_inference` | 日志 0 条 | ✅ |
| 契约 | `models/enhanced_predictor_v10.pkl` `feature_cols` = **171** | ✅ |
| C5 确定性自检 | 「双推理五位置 top_k 一致 (期 2026273)」 | ✅ |

五位置逐项（正确口径 `probabilities[i] vs round(fused_probs[top_k[i]], 4)`）：

| 位置 | top_k | ≡argsort(-fused_probs)[:8] | ΣP | maxdiff |
|------|-------|---------------------------|-----|---------|
| wan | [1,6,3,0,8,9,2,5] | ✅ | 0.8439 | **0.0** |
| qian | [9,2,4,7,1,0,8,3] | ✅ | 0.8292 | **0.0** |
| bai | [4,2,8,3,0,7,6,9] | ✅ | 0.8369 | **0.0** |
| shi | [4,2,7,5,8,6,9,0] | ✅ | 0.8547 | **0.0** |
| ge | [2,1,6,0,7,3,4,9] | ✅ | 0.8543 | **0.0** |

ΣP 全落 0.81–0.87 带内；maxdiff=0 ≪ 硬门 1.5e-4（C-3 双次舍入修复持续验真）。

**邮件链路（头号必查，双证据）**

| 判据 | 实测 | 判定 |
|------|------|------|
| `grep -c "邮件发送成功"` | **2**（L211410 `✓ 邮件发送成功` + L211411 `  邮件发送成功`） | ✅ |
| `logs/email_send_lock.json` | `{period: 2026273, ts: 1791926151.55, status: "sent"}` | ✅ |
| `data/archive/reports/email_2026273.html` | 34,357 B，mtime 10-14 05:15 | ✅ |

📌 **Cody 纠正（已采纳）**：「邮件发送成功」2 行 = **1 次发送**，分别由 `src/app/email_sender.py:58`（`✓` 前缀）与 `src/app/analyze_and_send.py:1316`（三空格前缀）两个模块各打一行，**不是重复发信**。
📌 **Cody 纠正（已采纳）**：O-74 修复**不在** `src/core/email_sender.py`（该路径不存在）；重试/SSL/锁逻辑实际在 `src/app/analyze_and_send.py:1298/1319/1327/1340/1361`。主理人已用独立命令复核属实。

---

## 3️⃣ 数据新鲜度（B+H 闸门）

| 检查项 | 实测 | 判定 |
|--------|------|------|
| 配对串 | 11 处命中，**全为「截止期号: 2026272，预测目标期: 2026273」**相差恰 1 | ✅ |
| 重训对照 | 1 处「旧模型历史数据截止期号: 2026271」（属重训对照，非 B+H 判据） | ✅ 正常 |
| `check_prediction_archive_continuity.py` | **exit=1（常态）**：断号恒 **5 期** `[2026190, 2026202, 2026203, 2026224, 2026233]`、落后 = **无** | ✅ 未增加 |
| 对账 2026272 | `reconciled=True`，actual `8/9/0/2/0`，Top-8 **4/5** | ✅ i.i.d. 下二项 p≈0.41，正常波动 |

---

## 4️⃣ 错误扫描

| 文件 | Traceback | ERROR | CRITICAL | FAILED | WARNING |
|------|-----------|-------|----------|--------|---------|
| 主链日志 | **0** | **0** | **0** | **0** | 15 |
| `system.log` + `.1`（22:20–05:30） | — | **0** | **0** | — | 20 |

主链 WARNING 15 条**全部落在良性白名单**（14 条 `[WARNING]` 括号格式 + 1 条标准 logging 格式 `... - src.core.features.engineer - WARNING -`，后者易被单格式扫描漏计）：

| 类别 | 条数 | 白名单 |
|------|------|--------|
| `[O-15][TOPK-MARGIN]` thin margin | 5 | ✅ |
| `[O-23][COPULA-RAMP]` copula 单调斜坡退化 | 5 | ✅ |
| `[regret]` 候选数<8 截断 | 1 | ✅ |
| PyTorch 无 torch → NumPy RL 回退 | 1 | ✅ |
| 实验 paused（防 TTL 复活） | 1 | ✅ |
| `[重列名]` 15 个重复列 | 1 | ✅ |
| `[知识图谱致用]` 反推跳过 | 1 | ✅ |

`system.log` 窗口内 WARNING 20 条亦全白名单（含 `agent_framework` 未安装 ×2、C++ 核心未编译回退 ×2）。**INNER-FAILED / INNER-DEGRADED 均 0**。

---

## 5️⃣ 自愈层

| 检查项 | 实测 | 判定 |
|--------|------|------|
| `pl5_guard.py` | **1 实例** pid=3768，start 2026-10-08 14:18:08，parent=conhost.exe（托孤放行） | ✅ |
| `pl5_keepalive.py` | **1 实例** pid=4848 | ✅ |
| `cycle_sentinel.py` | **0 实例**（Single-pass 设计，由 `WB_DataCycleSentinel` 每 5min 拉起） | ✅ |
| `auto_scheduler_v8.py` | 0 实例（无 pipeline 在跑，前置闸门满足） | ✅ |
| guard 心跳 | `pl5_guard.log` keep-alive alive 持续到 **06:34:20**（约每 60s） | ✅ |
| guard 近 24h ERROR | **0** | ✅ |
| `restart_cap.json` | `{day: 2026-10-13, count: 1}` ≤ 6 | ✅ |
| 计划任务 | **3/3 Ready**：`PL5_PreLaunch_FreeMemory`(21:55:55, rc 0)、`WB_DataCycleSentinel`(每 5min, rc 0)、`WB_WorkflowSnapshot`(21:50:50, rc 0) | ✅ |
| `_recheck_selfheal_freshness.py` | **exit=2** ⚠️ —— guard pid 3768 早于 `pl5_guard.py` 改动 | 🟡 O-62 |
| 审计 defer 窗口 | **22:57:47 → 23:13:18**，日志带 blocked/reason/valid_until/lock_pid/lock_age/defer_held | ✅ |

📌 **Rex 纠正（已采纳）**：defer 窗口是 **22:57–23:13（审计门持有期）**，不是「21:55」；`21:55` 是 `PL5_PreLaunch_FreeMemory` 计划任务。**prompt 术语已更正**。
📌 defer 尾部静默 **439s 是上界**（终点取主链启动时刻，含锁释放→内存/配额→拉起延迟），**阈值判据冻结**，不作定量结论。

⛔ **O-62 鸡生蛋僵局（未处置，红线）**：O-62 的 `_DEP_FILES` 联合指纹定义在 `monitor/pl5_guard.py` **自身**，而当前 guard 跑 10-08 旧字节码 ⇒ 自愈层自身永远修不好；回写 `pl5_proc_utils.py` 亦非充分条件。唯一破局 = **外部重启 guard，须客户授权**（窗口避开 22:56–23:25，并要求 `WB_DataCycleSentinel` 在线）。

---

## 6️⃣ 审计门（P-6c / O-4）

| 检查项 | 实测 | 判定 |
|--------|------|------|
| `pre_cycle_audit_exit.json` | `{status: finished, exit_code: 0}` → **GATE_PASS** | ✅ |
| `results/pre_cycle_audit_20261013.md` | 含「**放行判定**: GATE_PASS — 放行启动日循环」；P2.1 PASS(rc=0)、**P2.2 契约锁严格校验 PASS(rc=0, 314.6s)** | ✅ |
| `_recheck_audit_gate_order.py` | **exit 0**：审计 22:59:00 开始 → 23:20:09 结束 → 主链 23:20:37 启动 | ✅ |
| `self_learning_param_changes.jsonl`（ALERT 真源） | 近 48h **0 条** | ✅ |
| `reports/daily/daily_check_2026-10-13.md` | 「过程监控」**✅ pass**，PSI 五位置 **wan 0.0134 / qian 0.0151 / bai 0.0093 / shi 0.0249 / ge 0.0148** 全 ok；Git 节 **修改 29 / 暂存 0 / 未跟踪 3**（真出数，O-67 验真持续生效） | ✅ |

⛔ **口径声明**：P3 报告 mtime = 10-13 23:20，**早于主链启动** ⇒ 是**启动前快照**，**不能读作本轮日循环产出**。
⛔ **O-70（登记）**：审计由 WorkBuddy 自动化 `automation-1783408385184`（RRULE 每日 22:56）拉起，**非 schtask** ⇒ 应用层单点依赖，guard/sentinel 不会主动补跑。

---

## 7️⃣ 落地修复与升级（2026-09-25 全权授权）

前置闸门：① workflow_state 全 completed ✅ ② 无 pipeline 进程 ✅ ③ 06:20 天然满足缓冲 ✅。

### F-1｜**O-74-D**：邮件瞬时网络族补全重试 🟠
- **文件**：`src/app/analyze_and_send.py:1327-1345`（+ `import socket`）
- **根因**：10-13 只补了 `ssl.SSLError`。但 `socket.gaierror`（DNS 瞬时失败）、`TimeoutError`、`ConnectionError`（Reset/Refused/Aborted）**同属 OSError 族、同样不是 `smtplib.SMTPException` 子类** ⇒ 仍会落进通用 `except Exception` 直接 break，**同一根因的丢信风险原样保留**。
- **改法**：`except (SMTPException, ssl.SSLError, socket.gaierror, TimeoutError, ConnectionError)`。刻意**不含** `FileNotFoundError`/`PermissionError` 等非瞬时 OSError（重试无收益、白拖 50s）。`SMTPAuthenticationError` 分支仍前置且 break。
- **零风险点**：仅把「1 次即放弃」改为「最多 3 次、5/15/30s 退避」，成功路径完全不变。

### F-2｜**O-76**：monitor 子模块导入禁令回归锁 🟡
- **新增** `tests/unit/test_o76_monitor_import_ban.py`（214 行，9 passed）
- **锁定**：`pl5_guard`（顶层 basicConfig 接管 root logger + 导入即打 `[GUARD-START]` **幻影启动记录**污染进程取证）、`pl5_keepalive`（**导入即进防睡眠主循环挂死进程**）。
- **设计**：AST 扫**导入图**（非实现文本）；豁免 `pl5_proc_utils`（唯一取常量入口）与包内互导；含防空转（扫描 ≥100 文件、豁免项非空）、有牙齿（4 种违规写法必被抓）、反误伤（相对导入 `from .monitor import X` 指向 `src.agents.monitor`，不得误判）三类守卫。
- **实测导入面**：活跃代码 700 个 .py 中仅 6 处 monitor 导入，全部合规（3× `pl5_proc_utils` + 包内互导 + `run_smoke` 的 `perfect_monitor`）。

### F-3｜**O-77**：任务 `return False` 纯观测留痕 🟡
- **文件**：`src/app/auto_scheduler_v8.py:1302-1310`（+8 行，0 删除）+ 新增 `tests/unit/test_o77_task_return_false_shadow.py`（6 passed）
- **根因**：`execute_with_retry`（:1291）把 `task_func` 的 `return False` **当成功**（重试判定只看异常），10-13 因此掩盖了 send_report 实际 3 次失败。
- **本轮不改判定**（波及全部 20 任务，须先积累真实频次），只加**纯观测 WARNING** `[O-77][TASK-RETURN-FALSE]`，严格 `is False`（不用 `not result`，避免把 `0/''/[]` 误计）。
- **回归锁钉死三件事**：① 留痕分支存在且严格 `is False` ② 分支 body **只含日志调用**（无 return/raise/赋值/状态变更）③ `return result` 仍在原位 —— 防止后续有人借留痕之名顺手改判定。
- **AST 控制流对账**：与备份基线 diff 仅新增 `If(Compare(result, Is, False))` + `logger.warning` 子树，无删除、无移动。

### 护栏执行记录

| 护栏 | 结果 |
|------|------|
| ① 编辑前备份 | `backups/20261014_062519_auto_scheduler_v8.py`、`backups/20261014_063212_analyze_and_send.py`、`backups/20261014_063212_test_o74_email_retry.py` |
| ② py_compile | 4/4 OK |
| ② ruff 与备份基线**逐码**对比 | 现版 4 错 / 基线 4 错（auto_scheduler_v8）、现版 1 错 / 基线 1 错（analyze_and_send），**零新增**；两个新测试文件 `All checks passed` |
| ② 定向测试 | **72 passed**（o74 21 + o76 9 + o77 6 + workflow_orchestrator + scheduler_chain + o67 + o65） |
| ② 生产健康 | `pre_deploy_smoke` **exit 0**；提交后复验 guard 3768 / keepalive 4848 / pipeline 0 |
| ④ 生效时点 | 改 .py 默认今晚 **23:01** 生效 |
| ⑥ 带写盘副作用 | 无（本轮未调用生产写盘函数） |
| git | commit `003a29c`，**remote 为空、未 push**；仅提交本轮 5 个文件，未提交 29 个状态文件（遵守「不得自动化定时 commit 工作树」） |

---

## 📊 统计纪律（O-35 / O-46 / C5）

| 项 | 期 2026273 实测 | 判读 |
|----|-----------------|------|
| O-35 margin(8/9) 五位置 | wan **9.90e-04** / qian 1.64e-03 / bai 2.02e-03 / shi 5.36e-03 / ge 1.78e-03 | 最薄位 wan 9.9e-4 |
| O-35 两次推理 max\|Δp\| | 五位置全 **0.000e+00** | 确定性成立 |
| O-46 排序信号 | final **z=+1.34**，peak +1.84，**MC p=0.0793**；T1–T4 BH-q 0.40–0.93 | **未达准入门**（锁住 = 正确稳态），monitor exit 0 |
| C5 确定性自检 | 双推理五位置 top_k 一致 | ✅ |
| Top-8 覆盖率（对账期 2026272） | 4/5 | i.i.d. 下正常波动（p≈0.41） |

⛔ 纪律重申：「与零假设不可区分」一律给检验统计量，本轮 O-46 给出 z / peak / MC p 与 BH-q 四值。

---

## ✅ 行动清单（按优先级排序）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | **O-62/O-73 授权包**：外部重启 guard（窗口避开 22:56–23:25，确认 `WB_DataCycleSentinel` 在线）+ 常量下沉消「第二真源」+ defer 冷却可见性。授权后一次性执行 | 客户拍板 / Rex 执行 | P0 | 授权后首个安全窗口 |
| 2 | **O-74-D 实战验证窗口**：本轮首轮即成功 ⇒ 重试路径**未获实战验证**。下轮若出现 `SMTP/SSL错误第N次…重试` 日志即完成验证；若连续 5 轮无故障，考虑在维护窗口做一次受控故障注入（改 hosts 或断网）验证重试 + 锁回滚 | Rex | P1 | 下轮起持续观察 / 维护窗口 |
| 3 | **O-70 冗余**：审计现仅由 WorkBuddy 自动化单点拉起，建议加一条 schtask 兜底（22:58 触发，若审计门已 finished 则空转） | Rex | P2 | 立项后 |
| 4 | O-23 `copula_tau_sig` 未持久化（启用将静默 fail-open）→ 补持久化须单独立项走 A/B | Cody | P2 | 立项 |
| 5 | O-39（15 条语义通道名不一致）、O-71（alert_system 僵尸模块）、O-72（2 处裸 `["git"]`）低优先度在册 | Cody | P3 | 排期 |

---

## ⚠️ 待完善 / 已知局限

- **O-74 重试路径未实战验证**（Cody 提出、已采纳）：本轮邮件**首轮即成功**，SMTP/SSL/重试/失败日志全 0。本轮只能证明「修复未被回退 + 单测锁定」，**不能证明重试路径在真实故障下有效** —— 不得把「无错误日志」误读为「修复已实战验证」。
- **TOPK-MARGIN / COPULA-RAMP 双双贴顶 5**（Cody 观察）：恰好等于阈值上限而非低于；且 COPULA-RAMP 是 **5/5 个位置全部命中**的系统性单调斜坡退化。下一轮任一 +1 即破阈值 —— 建议保留观察、暂不处置（阈值改动属门限设计，须按「理论边界 + 余量 ≥30%」单独立项）。
- **O-62 自愈层陈旧**未处置（红线未授权），`_recheck_selfheal_freshness.py` 持续 exit=2。
- **14 期（2026208–2026221）`fused_probs` 空列表**属覆盖率分母缺口，不立项，仅记录。
- 审计 P3 报告中 `Pytest 测试 ❌ fail（>900s 超时）`、`Ruff 168 个 lint`、`BUG 模式 5` 属既有技术债，非本轮回归，已由 GATE_PASS 放行。

---

## 📚 数据来源 & 成员产出索引

- **主理人实测**：`logs/daily_cycle_run_PROD_20261013.log`、`logs/workflow_state.json`、`logs/scheduler_v8_status.json`、`data/archive/prediction_archive.json`、`data/raw/pl5_history.txt`、`logs/email_send_lock.json`、`logs/pre_cycle_audit_exit.json`、`logs/restart_cap.json`、`logs/pl5_guard.log`、`reports/daily/daily_check_2026-10-13.md`
- **只读工具**：`scripts/check_prediction_archive_continuity.py`(exit 1)、`scripts/_recheck_audit_gate_order.py`(exit 0)、`scripts/_recheck_selfheal_freshness.py`(exit 2)、`scripts/_recheck_systemlog_scan.py`、`scripts/o35_decision_margin_report.py`、`scripts/o46_rank_signal_monitor.py`(exit 0)、`scripts/pre_deploy_smoke.py`(exit 0)
- **临时探针（均在 F:/PL5 内）**：`.workbuddy/tmp/_scan_monitor_imports.py`、`.workbuddy/tmp/_recheck_proc.py`
- **Cody（代码审查师）**：O-74 五项修复在位核验（HEAD=`c4ba1a0`）、INNER 0/0、四段式 5/15/0/0、错误扫描 0/0/0/0、必查项抽样、归档独立校验；提出 2 处事实纠正 + 1 条关键局限 + 2 条贴边观察。
- **Rex（SRE 工程师）**：进程唯一性、guard 心跳、restart_cap、计划任务 3/3、审计门、`_recheck_audit_gate_order`/`_recheck_selfheal_freshness` 复跑；提出 defer 窗口术语纠正（22:57–23:13，非 21:55）。
- **提交**：`003a29c`（未 push，remote 为空）。提交链 …→ `f7e1979` → `c4ba1a0` → **`003a29c`**。

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
