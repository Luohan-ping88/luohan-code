# PL5 日循环复检报告 · 2026-09-25 06:20

**复检对象**：`F:/PL5/logs/daily_cycle_run_PROD_20260924.log`（238599 行）
**数据末尾期号**：`2026257`（`data/raw/pl5_history.txt` 末行，2026-09-24 开奖，7731 行）
**预测目标期号**：`2026258`（= 数据末尾期号 + 1）
**周期窗口**：2026-09-24 22:18:28 → 2026-09-25 05:28:01，总耗时 **25773s ≈ 7h09m33s**
**结论**：**1–7 项全部 ✅ → 预测目标期号 2026258 期日循环复检通过（数据末尾期号 2026257，报告文件沿用数据末尾期号命名）**

---

## 📌 TL;DR

- 主链 20/20 completed（cycle_date=2026-09-24），末行 L238599「单次流程执行成功」，无 pipeline 进程 → 空窗期。
- 产出齐全：archive `2026258` 五位置各 8 码 + `email_2026258.html`(59842B) + lock `status=sent` + L238519「邮件发送成功」。
- B+H 闸门通过：日志「截止期号: 2026257」= 数据末尾期号，「预测目标期: 2026258」= 末尾+1。
- 错误扫描全零：Traceback 0 / ERROR 0 / CRITICAL 0 / FAILED 0 / Exception 0；WARNING 10 全良性；「静默异常已留痕」0。
- **零自动修复动作**（白名单体检全绿）、**零观察项处置**（无 L1 死文件新增）。

---

## 逐条核查结论

| # | 项目 | 结论 | 关键证据 |
|---|------|------|---------|
| 1 | 主链结束状态 | ✅ | `logs/workflow_state.json` → `workflow_status=completed`、20 任务全 `completed`、`cycle_date=2026-09-24`；日志末行 L238599「[05:28:01] 单次流程执行成功」；末段 15 条 SKIPPED（13 TASK-MUTEX + 2 续跑 `reconcile_archive`/`send_report`）与状态表交叉一致；进程表无 `pl5_daily.py`/`main.py` |
| 2 | 产出齐全性 | ✅ | `data/archive/prediction_archive.json` 存在 `period=2026258`（`predicted_at 2026-09-25T05:27:53`，五位置 wan/qian/bai/shi/ge 各 8 码 + 8 概率 + `model_top_k`）；`data/archive/reports/email_2026258.html` 59842B；`logs/email_send_lock.json` = `{"period":"2026258","status":"sent"}`；L238519/238520「✓ 邮件发送成功: lhp871096134@qq.com」 |
| 3 | 数据新鲜度（B+H） | ✅ | `pl5_history.txt` 末行 `2026257 2026-09-24 4 9 3 3 0`；日志 L150562「全量训练完成 (截止期号: 2026257，预测目标期: 2026258)」、L238240「[最终预测] …截止期号: 2026257，预测目标期: 2026258…」共 9 处一致，差值恰为 1 |
| 4 | 错误扫描 | ✅ | Traceback 0 / ERROR 0 / CRITICAL 0 / FAILED 0 / Exception 0 / 「静默异常已留痕」0；WARNING 10 = 内存超阈 ×2（L184765 69.6%、L236179 70.7%）+ [策略驱动] default 未过注入门 ×6（L238115/238154/238200/238241/238346/238387）+ 知识图谱反推跳过 ×1（L238566）；往期良性项（naive/aware、safe-delete、sweep 任务不存在）本轮 **均为 0** |
| 5 | 自愈层 | ✅ | keepalive PID **11112** 存活；guard PID **12364** 存活（较上轮 9616 变更，见下）；`pl5_guard.log` 末条 `2026-09-25 06:20:44 keep-alive alive`；本周期窗口（09-24 22:18 后）guard ERROR/WARNING = **0**；`logs/restart_cap.json` = `{day:2026-09-24, count:1, last:22:18:28}`（未触达 cap 6）；guard 22:12→22:17 连续 `defer pipeline launch until audit completes`，22:18:28 `launched pl5_daily.py pid=14360 … restart #1` 闭环 |
| 6 | 审计门与告警消费 | ✅ | `logs/pre_cycle_audit_exit.json` = `{status:finished, exit_code:0, updated_at:2026-09-24T22:18:26}`；`results/pre_cycle_audit_20260924.md` L5「放行判定: GATE_PASS」，总耗时 20.4min；audit run log 末行「[audit-gate] 锁已释放 -> guard/sentinel 恢复常规自愈」；`self_learning_param_changes.jsonl` 全文件 ALERT_PARAM_NOT_PERSISTED 仅 2 条，均为 **2026-09-14 SUG-TEST**（L74/L76）→ 近 48h = **0** |
| 7 | 自动修复 | ✅ 无动作 | 三条闸门：① 16/16（实为 20/20）completed ✅ ② 无 pipeline 进程 ✅ ③ 06:20 运行，距 21:55 充足 ✅ → 闸门全开；白名单体检：19 个 pkl 仅 `analysis/feature_correlation.pkl` 因 venv 缺 pyarrow 报错（已知 N-5，全代码无引用，非本轮新增）；8 个关键 JSON 全可解析；`.tmp_*` = 0（`F:/PL5/tmp` 为实验脚本目录，非临时残留）→ **无需修复，零改动** |

---

## 白名单体检明细（第 7 条前置）

| 项 | 结果 |
|----|------|
| pkl 完整性 | 19 个，18 可 load；1 例外 `analysis/feature_correlation.pkl`（`No module named 'pyarrow'`，venv 缺依赖 + 全代码无引用，历史已知项） |
| JSON 可解析 | `workflow_state` / `scheduler_v8_status` / `email_send_lock` / `restart_cap` / `pre_cycle_audit_exit` / `scheduler_config_v8` / `report_info` / `final_prediction` 全 OK |
| `.tmp_*` 残留 | 0 |
| 会话自身临时文件 | 0 |

---

## 自动修复台账

### 补做项（2026-09-25 06:55，客户指出「空窗期应按最优方案实施」后补执行）

| # | 问题 | 根因证据 | 备份路径 | 处置 | 复检结果 |
|---|------|---------|---------|------|---------|
| 1 | `analysis/feature_correlation.pkl`（538646B，mtime 2026-04-13）为**无读取方死文件**，且 venv 缺 pyarrow 导致每轮体检误报 FAIL | 全仓扫描：`src/`、`scripts/`、`monitor/`、`main.py`、`pl5_daily.py` 中 `analysis` + `pkl|pickle|glob` 组合命中 **0** 处；`feature_correlation` 在 .py 中引用 **0** 处（仅两份 recheck 报告提及）；无 `glob("analysis/*.pkl")` 类动态读取方 → 满足第 8 条 L1「100% 确认无读取方」判据 | `F:/PL5/backups/20260925_065500_feature_correlation.pkl`（538646B，大小一致） | 移除原文件 | ✅ 全绿：pkl 总数 19→**18，全部可 load，bad=0**（历史 pyarrow 误报消除）；keepalive **11112** / guard **12364** 存活；末条心跳 `06:55:56 keep-alive alive`；guard 06:50 后 **0 ERROR / 0 WARNING** |

> 首轮 06:20 复检时该项被误判为「已知 N-5、仅记录」，未按 L1 处置——属执行口径偏保守，已按客户指示补执行。

### 空窗期实施批次（2026-09-25 07:10–07:16，客户「空窗期按最优方案实施」口径）

| # | 任务 | 备份路径 | 改动 file:line | 复检结果 |
|---|------|---------|---------------|---------|
| 2 | O-16 方案 B：legacy `setup_logging` 显式 UTF-8 | `backups/20260925_0710_config.py`（features）、`backups/20260925_0710_config_data.py`（data） | `src/core/features/config.py:5,7`（import io/sys）、`:58-67`（`StreamHandler(io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace", line_buffering=True))`）；`src/core/data/config.py:5,7`、`:51-60` 同款 | ✅ `StreamHandler utf-8` 两文件均通过；中文 `编码验收：中文不应乱码` 正常；加验三项：① 字节级 stderr 重定向后严格 utf-8 解码成功 ② `PYTHONIOENCODING=cp936` 下 handler 仍 utf-8（不依赖 ambient）③ `sys.stderr` 无 `.buffer`（StringIO）时不崩。logger 名/propagate/formatter/level/handler 数**全部未变** |
| 3 | O-16 方案 C：混编码日志只读读取工具 | 新建文件，无需备份 | 新建 `scripts/log_reader_mixed.py`（~130 行，回退链 utf-8→gbk 写死，`open(path,"rb")` 只读） | ✅ `utf8=236233 gbk=2366 undecodable=0 total=238599`；L181265 中文完整还原（`decoded_via=gbk`）；实证 gbk-first 会把 UTF-8 行静默二次解成乱码 |
| 4 | O-15：Top-8 边界只读打点 | `backups/20260925_0710_enhanced_predictor.py` | `src/core/models/enhanced_predictor.py:2630-2665`（纯插入，位于 :2628 后、:2667 `pos_result={` 前） | ✅ 离线复算 2026258：shi margin **3.92e-4**、wan min_gap_in **8.0e-6** 触发，五位置 topk 与归档逐位一致；`diff -u` **只有 + 行、无 - 行**；运行时 `p_final identical: True`、新增名仅 `_o15_*` 私有变量；消息体全 ASCII |

**全局复检**：4 个文件 `py_compile` 全 OK；ruff read-only **改动前后均 `All checks passed!`（零新增）**；定向测试 `tests/unit/test_enhanced_predictor_pure.py` **10 passed**、`tests/test_p0_zero_change.py` **7 passed**（含 segment3 短路/契约锁/no pkl 变更）。未跑全量 pytest（Windows 会话直跑必现伪影）。**未做 git 提交、未改任何 .json/.yaml、未动 pkl/contract-lock/guard/keepalive。**

**回滚路径**：`backups/20260925_0710_*` 三个 `cp -p` 备份逐文件可回滚；`scripts/log_reader_mixed.py` 删除即完全还原。改动默认 **22:00 下一周期生效**。

**遗留（不在本次授权清单）**：全仓若还有其他裸 `StreamHandler()` 绑 stderr 的落点（`src/core/config_v8.py:68` 同款但当前无调用方），仍会是 GBK 源；日志里 2366 行 GBK 来自这些遗留点，`log_reader_mixed.py` 只是"能读清"而非"根除"。建议下一轮全仓清点。

| 5 | **O-13 方案 C**（🟢 零数值影响）：门槛判定记忆化 + 告警诊断升级 | `backups/20260925_0730_auto_scheduler_v8.py` | `src/app/auto_scheduler_v8.py:2036-2045`（`_STRATEGY_GATE_CACHE`，FIFO 上限 64）、`:2047-2059`（指纹=mtime_ns+size）、`:2070-2098`（薄壳查缓存）、`:2100-2200`（原判定体逐位搬移为 `_compute_selected_strategy_config`）、`:2123-2147`（告警追加诊断字段）；**判据表达式 `:2116` 一个字符未改** | ✅ 12 个子例（6 种 json × 融合开关）返回值**逐位一致**；6 次调用告警 **6→1**；缓存内容变更即失效（3 次切换验证）；告警原文追加 `诊断: best_strategy='default', margin=-0.0127, eps=0.005, winner_mean=0.817, runner_mean=0.8297 | 判定=结构性拒绝: 胜者靠胜出次数当选但跨窗口均值低于次者(margin<0, 现判据下 margin_robust 恒 False)` |
| 6 | **O-13 B1 只读影子**（🟢 不切生产，为根治铺路） | 同上备份 | `auto_scheduler_v8.py:2281-2295`（常量+去重+锁）、`:2297-2388` `_run_strategy_gate_b1_shadow()`、`:6862`（任务9 `atomic_write_json` 之后调用一次/周期） | ✅ 影子产出 1 行：`best_strategy=default, margin=-0.0127, production_would_pass=false, b1_would_pass=true, b1_selected_strategy=fused_multiwindow`；生产 json **sha256 前后一致未被改写**、生产决策前后一致且等于备份实现 |

**O-13 处置说明**：按架构师结论，治理告警呈现（方案 C）属零数值改动，本次落地；**根治方案 B1（改判据轴）属重大数值行为变动，本次不切生产**，改以只读影子先行，累计 ≥3 周期（约 09-28 后）比对 `b1_would_pass` vs `production_would_pass` 再决定是否动 `:2116` 判据。

**O-13 复检汇总**：`py_compile` OK；ruff 只读**零新增**（改动文件 2 条告警与备份文件完全一致，属存量）；`tests/unit/test_strategy_injection_gate.py` **PASSED**（未改动该文件）；新增 `tests/unit/test_strategy_gate_memoization.py`（4 例，锁死等价/单告警/缓存失效）+ 8 个相关既有测试文件 = **68 PASSED / 0 FAILED**。
⚠️ 已知环境伪影：pytest 退出码恒为 1，尾部附 `[safe-delete][SAFE_DELETE_BULK_CONFIRM_REQUIRED]`（Windows 会话 tmp 清理钩子），单跑基线测试亦 EXIT=1，勿据此判失败。

**其余白名单项零待修**（pkl/JSON/`.tmp_*` 体检全绿）。

---

## 观察项修复（第 8 条）

本轮无 L1 死文件新增，无 L0 可关闭项需处置；活跃观察项状态更新见下表。

| 观察项ID | 级别 | 本轮状态 | 根因证据 | 处置 |
|---|---|---|---|---|
| O-5 | L2 | 活跃（数值刷新） | deep_strategy 02:11:05→04:45:09 = **154.07min**（L201125/L232692），占全周期 35.9%；周期总耗时 **25773s=7h09m33s**（新高，上轮 25488s，+285s） | 仅记录，方案 A/C 待拍板 |
| O-8 | L2 | 活跃（大幅改善） | `git status --porcelain` = **2 文件**（上轮 55），HEAD=`c29a0ac`（09-24 O-9 收口批次已入库）；未提交 = `config/scheduler_config_v8.json`、`deliverables/engineering-assurance/tech-debt-*.md` | 仅记录，提交与否待拍板 |
| O-9 | L2 | 活跃 | 本轮「静默异常已留痕」**0 条**（09-24 收口后零触发）；残余 print-in-except 16 = EXEMPT 7 + 评审保留 9 | 仅记录 |
| O-12 | L2 | **已闭环 09-24**（本轮确认） | `logs/system.log.1` 已于 09-24 归档至 `logs/archive/system.log.20260923_100844.bak`；本轮 `logs/system.log` 3.27MB < 10MB 阈值，未再产生 `.1` | 移入已闭环索引 |
| O-13 | L0 | **连续 2 轮复现 → 升级评估** | 本轮 [策略驱动] default 未过注入门 **×6**（L238115 等），参数 `robust=True, margin_robust=False, windows=5`（上轮为 robust=False）；09-23 周期 6 次、09-24 周期 6 次 → 触发「连续 2 轮复现则升级评估」条款 | 按条款升级为 L2 评估项并列入决策菜单，待拍板 |

### 新增观察项

| ID | 现象 | 根因硬证据 | 级别 | 首见 |
|---|---|---|---|---|
| O-14 | guard PID 由 9616 变更为 **12364** | `pl5_guard.log` L: 2026-09-24 06:50:34 / 06:59:21 `[WARNING] [GUARD-SELF] pl5_proc_utils.py 变更触发自重启（计划任务重建 guard）` —— 09-24 白天 O-9 收口批次改动 `pl5_proc_utils.py`，触发 guard 自重载（设计行为：guard 只认该文件 md5 指纹） | L0（良性，已自愈） | 09-25 |
| O-15 | Top-8 入选边界极薄，浮点扰动可翻转名单 | 独立复算 `fused_probs`：十位第 8 名 0.090055 vs 第 9 名 0.089663（margin **0.000392**）；万位第 5/6 名 0.097972 vs 0.097964（margin **8e-6**）。top_k 与 argsort(fused_probs)[:8] 逐位一致、probabilities 与 round(fused,4) diff=0（内部一致性无缺陷） | L2（观察·待拍板：margin<1e-3 打点告警） | 09-25 |
| O-16 | 部分日志行编码不一致（GBK 写入 / UTF-8 读取乱码） | L181265 `src.core.features.engineer - WARNING - []  15 ظ (5 ): ['wan_volatility_20', …]`（实为「丢弃 15 个共线特征」，语义良性但原文不可读） | L2（改 logger encoding 属改 .py，待拍板） | 09-25 |

---

## 独立交叉复核（工程保障团队 · 代码审查师）

第二方只读复核（未改动任何文件），结论与主线程逐项一致：

| 复核点 | 独立结论 | 与本线程差异 |
|---|---|---|
| 错误扫描 | 非 INFO 行仅 10 行（INFO 4043 / WARNING 10），Traceback/ERROR/CRITICAL/FAILED/Exception/静默异常已留痕/任务不存在 全 0 | 一致 |
| 主链完整性 | 20/20 completed、`missed_tasks=[]`、全部 `retry_count=0`、`error=None`；起止 22:18:29.8→05:27:53.97（state 侧 25764s） | 一致（日志侧 25773s，差 9s 为末行汇总输出） |
| 耗时 | 总 25773s = 7h09m33s；deep_strategy 9243.5s = **154.06min**（state 与日志两侧一致） | 一致 |
| 自愈层 | 本周期窗口 943 行 **0 ERROR / 0 WARNING**；心跳 415 条、最大间隔 69s 无断档；restart_cap count=1 | 一致 |
| 产出一致性 | 五位置 top_k 与 `argsort(fused_probs)[:8]` **逐位一致**；`probabilities` 与 `round(fused_probs[top_k],4)` **diff=0** | 新增（本线程未做独立复算） |
| 邮件证据链 | `email_2026258.html` 59842B + lock `sent`（ts=05:27:53.79，与 `predicted_at` 同秒）+ L238519/238520 成功行 | 一致 |
| 上期闭环 | `2026257` 已 `reconciled=True`，实际 4/9/3/3/0，Top8 五位置全命中 5/5 | 新增 |

复核方额外提示（非阻塞）：TASK-MUTEX 13 次说明主链与续跑执行体长期并发（历史每轮稳定 13 次，已按良性处理）；L181265 共线性剔除 WARNING 建议补录良性清单（该「重名列 15 列」项自 09-19 起每轮出现，历史复检一贯判为良性）。

---

## 规则变更提案（第 9 条：需客户拍板后方可写入提示词）

| # | 提案 | 现状（第 7/8 条） | 建议改为 | 风险 |
|---|------|-----------------|---------|------|
| 1 | **空窗期授权口径常态化**：第 8 条 L2 现为「严禁，只记录等拍板」，但客户 09-22（「按最优方案实施」）、09-24（「空窗期全部实施」）两次均在会话内逐次授权实施改 .py 项，该口径**未写进 automation prompt**，导致 06:20 无人值守复检一律降级为「只记录」 | L2（改 .py）一律只记录等拍板 | 空窗期 + 先备份 + 零数值行为变更 + 立即复检 四条件下，复检自动化可对**已给出完整 diff 方案的 L2 项**按最优方案直接实施，实施后写入修复台账并在报告单列 | 🟡 中：改 .py 默认下周期 22:00 生效，有 15h 观察窗；失败可回滚备份 |
| 2 | **L1 判据细化**：本轮 `feature_correlation.pkl` 已具备 L1 全部条件（全仓零引用、无动态读取方）却首轮被记为「仅记录」 | 需人工判断是否为死文件 | 白名单体检发现「不可 load 且全仓零引用」的 pkl/数据文件时，直接按 L1 处置（备份→移除→复检） | 🟢 低 |

---

## 成员产出 · 架构师（Archi）：O-13 判据错配与生产振荡

> **结论：O-13 不是「结果驱动的良性噪声」，而是判据错配 + 生产在两套数值路径间逐周期掷硬币（通过率 42%）。这是本轮复检最重要的发现，必须单独立项拍板。**

### 定位与判据

| 项 | 位置 | 内容 |
|---|---|---|
| 唯一判定点 | `src/app/auto_scheduler_v8.py:2036` `_resolve_selected_strategy_config()` | 门槛 `:2057` `if not (robust and margin_robust and n_windows >= 2)` → 拒绝注入 `return None`（:2062） |
| 字段生产者 | `auto_scheduler_v8.py:6381` `_select_strategy_cross_window()` | `min_wins=(5+1)//2=3`（:6383 硬编码）、`eps=0.005`（:6384 硬编码）；`robust = winner.wins>=3`（:6434）、`margin_robust = winner.mean-runner.mean>=eps`（:6432-6433） |
| 窗口数 | `auto_scheduler_v8.py:6589` `test_windows=[15,20,25,30,35]` | `n_windows` 恒 5，**从来不是阻因** |
| 回归锁 | `tests/unit/test_strategy_injection_gate.py:23-37` | 断言 `margin_robust=False → None`（现状被测试锁死） |
| 6 次/轮来源 | `:4950/:4997`（final_prediction）、`:5629/:5679`（pre_sale）、`:6743/:6789`（preview） | 同一决策被读 6 次，不是 6 个窗口 |

**错配根源**：选 winner 用 `(wins, mean)` 字典序（wins 主键，:6429），算 margin 却只用 `mean`（:6432）。当 winner 靠 wins 胜出而 runner 均值更高时 `margin<0` → `margin_robust` 必然 False。09-24 周期实测 **margin = -0.0127**（`deep_strategy_optimization.json`，`default` mean 0.8170 vs `stacking_dominant` 0.8297，其中 4 个策略得分完全相同）。

### 影响（日志证据）

```
L232685 [04:45:09] [跨窗口稳健选择] 候选=6, 一致胜出=default(3/5, 均值0.8170); 次者均值0.8297, 差值-0.0127; 稳健=True, 差值稳健=False
L238155 [05:25:39] [INFO] [策略驱动] 无有效选中策略，使用默认动态权重
L238525 [05:27:53] [INFO]    采用策略: （未启用策略驱动 / 默认动态权重）
```

### ⚠️ 更严重：生产在两套数值路径间振荡（近 19 有效周期 通过 8 / 失败 11 = 42%）

| | 门槛通过（42%） | 门槛失败（58%） |
|---|---|---|
| 权重 | 固定 6 维 `_strategy_weights`（`enhanced_predictor.py:2470-2472`） | 逐位置/逐期动态权重（`:2491` `_get_dynamic_weights`） |
| `ensemble_method` | **voting**（`:3305-3306`） | **weighted_average**（默认 `:856`） |
| `p_final` 配比 | 0.25/0.55/0.20 或 0.35/0.65/0.00（`:2547-2548`） | 0.55/0.35/0.10 或 0.65/0.25/0.10（`:2552-2557`） |

例证：09-22 周期通过 → `L224269 采用策略: fused_multiwindow（集成=voting, 特征=all）`；09-24 周期失败 → 默认动态权重。
**治理含义**：2026-08-29 客户决策「默认启用多尺度融合」实际只落地 42%（`PL5_USE_FUSED_STRATEGY` 默认 1 但被门槛拦）。

### 选项对比（架构师产出）

| # | 选项 | 风险 | 数值行为影响 | 预期收益 |
|---|---|---|---|---|
| A | 维持现状仅观察 | 🟢 低 | 零 | 0（刷屏+决策打折继续被掩盖） |
| B1 | 修正判据轴（wins 严格胜出即不再要求均值差） | 🟠 中高 | **显著**（通过率→近 100%，voting 常驻） | 根治错配、消除振荡 |
| B2 | 放宽 eps 0.005→0.0005 或自适应 | 🟡 中 | **有**（margin 为负仍 False，仅减弱） | 缓解不根治 |
| **C** | **仅治理告警呈现**：WARNING→INFO/周期汇总 + 调用点记忆化（6 次判定压到 1 次） | 🟢 低 | **零**（返回值/注入决策逐位不变） | 6 条→≤1 条，信息量反增 |
| D | 根治评估分辨率（换 top1/log-loss） | 🔴 高 | **有** | 消除「6 候选仅 2 个可区分」根源 |

**架构师推荐：C（零数值改动，可空窗期立即做）；B1/B2/D 属数值行为变更，必须客户拍板 + 先做 3 周期影子双轨对照。**

### 计数口径修正（架构师实测 vs 既往记录）

既往记录「09-20=6」与实测不符：实测 **09-20 门槛通过（0 条告警）**，6 次告警的周期是 09-19。近 20 周期实测序列：09-05✗ / 09-06✓ / 09-07✓ / 09-08✓ / 09-09✓ / 09-10✗ / 09-11✓ / 09-12✗ / 09-14✗ / 09-15✗ / 09-16✗ / 09-17✗ / 09-18✓ / 09-19✗ / 09-20✓ / 09-21✗ / 09-22✓ / 09-23✗ / 09-24✗（✗=6 条告警+3 次回退，✓=通过）。

---

## 成员产出 · 代码审查师（Cody）：O-15 / O-16 完整 diff 方案（含事实纠正）

### ⚠️ 事实纠正：L181265 不是「丢弃共线特征」

字节级解码实测（GBK/cp936）原文为：
```
2026-09-25 00:15:02,525 - src.core.features.engineer - WARNING - [重名列] 特征矩阵存在 15 个重复列 (5 个名字):
['wan_volatility_20','qian_volatility_20','bai_volatility_20','shi_volatility_20','ge_volatility_20']；已按位置处理, 不影响本轮结果
```
发射点 `src/core/features/engineer.py:2526-2533`；根因见 `engineer.py:2488-2494`（`{wan,qian,bai,shi,ge}_volatility_20` 由 `_add_garch_features` 与 `_add_time_series_features` 重复生成，已按位置处理规避 `df[c]` 歧义）。**语义良性**（比原判断更良性），此前报告表述"共线性剔除"不准确，已更正。

### O-15：Top-8 边界（定位）

| 项 | 结论 |
|---|---|
| 唯一生成点 | `src/core/models/enhanced_predictor.py:2628` `top_indices = np.argsort(-p_final, kind="stable")[:top_k]`（内嵌 `predict_position`，line 2369；`top_k` 默认 8，line 2200） |
| 截断方式 | **纯取前 8**，无概率阈值、无 min-prob 截断、无 tie-break 阈值 |
| 边界处理 | **无 margin/间隙检测**；既有自检仅 `predict()` line 2893-2908（长度/重复/越界） |
| 确定性 | `kind="stable"`（C1 修复）已消除排序抖动 → 复检逐位一致的原因 |
| 现象区分 | 十位 margin 3.92e-4 = **第 8/9 名边界**（会翻转成员集合）；万位 8e-6 = **Top-8 内部相邻位**（只影响顺序，不影响成员与 Top-1） |

**diff（🟢 零数值影响）**：line 2628 后、line 2630 前插入只读观测块——全序 argsort 后算 `margin=desc[k-1]-desc[k]` 与 `min_gap_in=min(desc[:k-1]-desc[1:k])`，任一 <1e-3 打 `WARNING [O-15][TOPK-MARGIN]`（全 ASCII 消息体）；整块 `try/except`，异常只 `logger.debug`。**不改 `top_indices`/`p_final`/`pos_result` 任何键值**。
**收益**：边界从不可见变可观测，为「是否引入边界迟滞/并列扩集」提供真实频率数据（先观测再决策）。

### O-16：日志编码（定位 + 三个方案）

**根因（新定位，非 logger.py）**：`src/core/features/config.py:54` 与 `src/core/data/config.py:47` 的 legacy `setup_logging()` 挂**裸 `logging.StreamHandler()`** → Windows `sys.stderr` 按 cp936/GBK 写中文。三条证据闭环：① formatter 串与乱码行一字不差 ② logger 名 `src.core.features.engineer` 匹配（`engineer.py:48`）③ L181265 中文段字节 `\xd6\xd8\xc3\xfb\xc1\xd0`="重名列" GBK，UTF-8 解码在 position 66 抛 `UnicodeDecodeError`。
父进程 launcher 的 `open(..., encoding="utf-8")` 只作用于父进程文件对象，子进程拿到裸 fd、编码由自身环境决定。
**实测混编码分布**（238599 行）：纯 ASCII 235065 / UTF-8 段 **1168** / GBK 段 **2366** / 不可解 **0**。

| 方案 | 内容 | 风险 |
|---|---|---|
| **C** | 复检侧逐行解码回退（**utf-8 先、gbk 后**，顺序颠倒会把 UTF-8 行解成二次乱码） | 🟢 零风险，实测 100% 恢复 |
| **B（优先）** | 改上述两个 legacy `setup_logging`：`StreamHandler(io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace", line_buffering=True))`；不改 logger 名/propagate/formatter | 🟢 低 |
| A | `monitor/pl5_proc_utils.py:build_safe_env()` 注入 `env.setdefault("PYTHONIOENCODING","utf-8")`（一行覆盖 launcher/guard/sentinel/restart 四入口） | 🟡 中低（作用域是全局子进程 stdio，需冒烟） |

**Windows 专项评估**：不触发轮转（轮转由 `SafeRotatingFileHandler.shouldRollover` 按 10MB 字节数判定，与编码无关）、不截断（全部 append，方案 A/B 均不碰 handler）、不写入失败（UTF-8 反而消除 cp936 遇生僻字抛 `UnicodeEncodeError` 丢日志）。唯一副作用：历史日志成"GBK 段+新 UTF-8 段"混编码，读取须用方案 C。

### 附带发现：**O-17 已澄清并关闭**（主线程实测，推翻"4× 权重重复"推测）

代码审查师推测「`{wan,qian,bai,shi,ge}_volatility_20` 各 4 份 ⇒ 模型侧隐含 4× 权重重复」。主线程实测**推翻该推测**：

| 实测项 | 结果 |
|---|---|
| 契约真源 `enhanced_predictor_v10.pkl` `state["feature_cols"]` 列数 | **171** |
| 171 列中重名列 | **0**（`Counter` 无 count>1） |
| 171 列中 `volatility` 相关列 | **0** |
| 是否含 `wan_volatility_20` | **否** |

**结论**：重名列只存在于特征工程**中间态** `result_df`（`engineer.py:2495-2533` 的 NaN 护栏阶段），RFE 选择后进入契约的 171 列**完全干净且不含 volatility 列** ⇒ 对模型零影响。`engineer.py:2488-2493` 注释亦证实这是 2026-09-03 已修的历史隐患（重名列曾让 `df[c]` 退化成 DataFrame 导致 `self_evolve` 静默空转，已改按位置处理规避）。
**处置**：O-17 关闭（L0·已澄清），无需改动。


---

## 待办清单

| # | 事项 | 类型 | 状态 |
|---|------|------|------|
| 1 | O-5 周期耗时再创新高 7h09m33s（deep_strategy 154min 占 35.9%） → 方案 A（窗口 5→3 配置化，先 shadow）/ 方案 C（跨窗特征缓存） | 仅记录·待拍板 | 活跃 |
| 2 | O-13 连续 2 轮复现（6 次/轮），按条款升级评估：是否调整 production 注入门槛判据 | 仅记录·待拍板 | 升级 |
| 3 | O-8 git 剩余 2 文件未提交 | 仅记录·待拍板 | 活跃 |
| 4 | O-14 guard PID 变更（白天改动触发自重启） | 良性·已自愈 | 观察 |
| 5 | O-15 Top-8 边界极薄（十位 margin 0.000392 / 万位 8e-6）→ 是否加 margin<1e-3 打点告警 | 仅记录·待拍板 | 新增 |
| 6 | O-16 日志 GBK/UTF-8 编码不一致影响排障可读性 → 改 logger encoding（改 .py） | 仅记录·待拍板 | 新增 |

---

## 全权授权批次 2（2026-09-25 09:16–09:4x，客户指令「全部进行调整优化，包括之前列出的需拍板项」）

| # | 任务 | 备份 | 改动 | 复检 |
|---|------|------|------|------|
| 7 | **O-13 B1 切换生产**（🟠 重大行为变更，客户拍板） | `backups/20260925_0916_auto_scheduler_v8.py` | 生成端 `:6433` `margin_robust` 改 B1 公式 `(winner_wins>runner_wins) or (wins 并列 and margin>=eps)`；**消费端 `:2116` 门槛表达式一字未改**；两处注释标注授权来源；影子升级 `legacy_would_pass` 字段保持对照链 | ✅ 09-24 真实数据 `_resolve_selected_strategy_config()` 返回 **fused_multiwindow**（`ensemble_method=voting, feature_selection=all, n_windows=5`）非 None；4 个新用例（wins 严格胜出+margin<0 通过 / 并列+margin≥eps 通过 / 并列+margin<eps 拒 / robust=False 拒）全过；门槛回归 `test_strategy_injection_gate.py` 3 PASSED |
| 8 | **O-5 方案 A**：deep_strategy 窗口配置化 5→3 | 同上备份 + `backups/20260925_0916_scheduler_config_v8.json` | 新增 `:6784-6810 _get_deep_strategy_test_windows()`（config 键 `deep_strategy_test_windows`，默认 **[15,25,35]**，非法回退+INFO）；`:7029` 改用该方法；`config/scheduler_config_v8.json` 显式写入该键 | ✅ 默认 3 窗 `[15,25,35]`；显式 5 窗回退开关可用；非法输入回退默认+INFO；3 窗交互用例过（wins 2/3 → B1 通过）；`min_wins` 自适应 2 |
| 9 | **O-16 遗留清点修复**（🟢） | `20260925_0916_pl5_launcher.py` / `_process_watchdog.py` / `_auto_backup.py` / `_restore_backup.py` / `_config_v8.py` | 全仓裸 `StreamHandler()` 清点 11 处：5 处已修（pl5_launcher.py:52、src/core/config_v8.py:84、scripts/deploy/process_watchdog.py:318、scripts/utility/auto_backup.py:132、scripts/utility/restore_backup.py:127）+ 2 处已 UTF-8（上轮）+ 4 处安全（`errors=` 容错）**零遗漏** | ✅ 5 文件 py_compile OK；逐文件验真 `stream.encoding=utf-8`（config_v8 对抗 cp936 环境亦 utf-8） |
| 10 | 测试基建修复 | `backups/20260925_0916_conftest.py` | `tests/conftest.py:216` `register_real_modules` 补 `config_v8`（模块名笔误致 import 失败）；`test_strategy_injection_gate.py` fixture 全面更新为 B1 语义 | ✅ 5 PASSED |

**契约锁红线自检**：`enhanced_predictor_v10.pkl` feature_cols = **171 列**（未动）✅；guard 12364 / keepalive 11112 存活 ✅；本地 commit **bd93899**（批次 2，未 push），HEAD 链 `c29a0ac → d28fc83 → bd93899`。

| 11 | **O-5 方案 C-1 死计算清除**（🟢 等价性已证） | `backups/20260925_1020_strategy_evaluator.py` | `src/core/strategy_evaluator.py:957-965`（过时注释如实重写）、`:973-984`（契约分支跳过全量 `extract_all_features`+align，`df_features=None`；**非契约回退分支一行未动**）、`:996-1006`（调用传 None + `[C-1]` INFO）、`_evaluate_strategy_simple`（`df_features: pd.DataFrame \| None`，feat_n 兜底 `len(df_raw)`） | ✅ 等价性核心用例：`df_features=真实对齐矩阵` vs `None` → Top-1/3/5/8 hits **逐位一致**（0.0000/0.3600/0.5200/0.8000, total_tests=25）；编排层断言全量 N 行 extract **0 次**、heldout 内部 N-tw 行抽取 ≥1 次（重训路径零变化）；3 passed；ruff `All checks passed!`；回归 test_strategy_evaluator + injection gate 全 PASSED。收益 ~29s/窗 × 3 窗 ≈ **1.5min/轮** + 消除 ~105MB 峰值内存 |

**O-5 方案 C（跨窗特征缓存）经架构师评估不实施**：① 前提误诊——38 次是全程总数而非每窗口（5 窗全程 30 次特征抽取 + 8 次矩阵构建），每窗口 30min 的真实构成是 `fit_model_on_window` 重训 13.5min + walk-forward 预测 13.5min + 特征抽取仅 2.5-8min（`auto_scheduler_v8.py:8954` fit / `:11154` predict_walk_forward）；② 跨窗缓存已在生效（`_build_window_features` 幂等，`pkl.cache` 未变化即命中）——38 次是检查缓存命中次数而非重载次数；③ 剩余收益仅 2-4min/轮（3 窗 × ~0.8-1.4min）；④ 文档原始形态（20s 重算+临时 parquet+pickle 全程缓存）触碰**前视偏差铁律**与 contract-lock。**方案 C-1 已于本批次实施（上表 #11），方案 C 其余部分否决。**

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
