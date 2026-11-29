# PL5 排列五日循环复检报告 — 2026-11-17 06:20（预测目标期号 2026307）

> 全自动化无人值守复检｜工作目录 `F:/PL5`｜分支实测 `fix/dtz-stage1-nonhotpath`，remote 恒空、未 push
> 数据末尾期号 **2026306**（2026-11-16）｜预测目标期号 **2026307**｜本轮日志 `logs/daily_cycle_run_PROD_20261116.log`
> 客户全权授权（含重大行为变动），唯一红线见 §7；**异常先修复再回报，结果以简洁表格呈现**

---

## 0 结论摘要

| 项 | 结论 |
|---|---|
| 总体判定 | 🟢 **通过（有条件）** —— 主链 26/26 全终态、产出齐全、审计一次 GATE_PASS（连续 8 轮）、0 崩溃、0 回归 |
| 代码修复 | **0 代码修复 / 0 生产 .py 改动**（§7 硬闸门 6 项全绿，但检出项全部落「只登记」类别，无真缺陷） |
| A 类入库 | **`c1ee42d`**（4 JSON，未 push）；与全量 pytest 严格错峰，O-8 硬失败 0 |
| 复检覆盖 | ⚠️ **11-16 06:20 复检缺跑**（无报告 / 无自动化 memory 条目 / 无当日提交）⇒ 本轮跨 **2 期**，所有计数 +2 已逐项机械对齐（见 §9.1） |
| 观察项 | 10 条逐条核对 + 2 条新观察（σ 诊断翻转、复检缺跑），均只登记、不造新编号（§0/§1 最大 O-132） |

---

## 1 §0 前置自检

| 检查 | 实测 | 判定 |
|---|---|---|
| 分支 / remote / log -3 | `fix/dtz-stage1-nonhotpath`；`git remote -v` 空；`9b153a0`/`2fe13b7`/`65a7526` | 通过（禁假设 master） |
| `_recheck_worktree_drift.py --launch "2026-11-16 23:18"` | 真实退出码 **0**；31 已跟踪改动全 JSON、生产路径 .py **0**；未跟踪 2；启动前已改动 0；「已进入生产=否」 | 通过（无漂移） |
| 单 banner × start_time | 日志 `[23:18:13]` 检测到新周期（唯一 banner）↔ `workflow_state.json:start_time=2026-11-16T23:18:14.02`，Δ≈**1.0s** < 120s | 通过（→ 非 3） |
| 动手前并行会话 | `git status -s -uall`：31 个 M 全 JSON + 2 未跟踪报告，生产 .py **0**；mtime 变但 diff 空=同 HEAD 不算漂移 | 通过，未覆盖任何文件 |
| 主链未终态即等待 | 已全终态（26/26），无需等待 | 通过 |

**主链区间**：23:18:14 → 01:30:51，wall **7957.3s**（成本审计 7958s），落在 7500–9000s 正常带内。

---

## 2 §1 主链终态

| 权威判据 | 实测 | 判定 |
|---|---|---|
| `workflow_state.json` | `workflow_status=completed`；`tasks` dict **26** 全 `status=completed`；`non-completed=[]` | 通过 |
| finalize | `finalize_cycle: status=completed completed=26/26 pending_or_failed=[]`（唯一一条，日志头部无昨日 failed 行） | 通过 |
| 四段式 SUCCESS | `26/26 完成, 耗时 7957.3s（主链执行 26 / 复用回调链结果 0 / 未执行(槽位超时) 0 / 失败 0 / 依赖阻断 0）` Z=0 / W=0 | 通过 |
| `scheduler_v8_status.json` | `last_run_success=true`、`last_run_success_count=26/26`、`last_failed_tasks=[]`、`last_timeout_tasks=[]`、`last_blocked_tasks=[]` | 通过 |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | 通过 |
| 计数证据 | 未清零任何 `retry_count` / 配额 | 通过 |

---

## 3 §2 产出齐全性

| 检查 | 实测 | 判定 |
|---|---|---|
| 归档目标期条目 | `data/archive/prediction_archive.json` 含 `2026307`（`predicted_at=2026-11-17T01:28:16`，`source=precomputed_reuse`），5 位齐全 | 通过 |
| 邮件 HTML | `data/archive/reports/email_2026307.html`（44155B，01:30） | 通过 |
| 邮件双证据 | `system.log`「✓ 邮件发送成功」**1** 条（01:30:05）+ `logs/email_send_lock.json` `status=sent` | 通过 |
| top_k ≡ argsort(-fused_probs)[:8] | **5/5 集合一致**；wan/shi/ge 三位为**精确并列互换**（Δp 全精度 **0**，见下）⇒ O-130 口径非缺陷 | 通过 |
| ΣP（8 个 probabilities 之和，带 0.81–0.87） | wan .8342 / qian .8639 / bai .8568 / shi .8627 / ge .8655 → **5/5 全部带内，0 位越**（上轮 2 位越，见 §9） | 通过 |
| 归档比对硬门 | `probabilities[i]` vs `round(fused_probs[top_k[i]],4)` → **maxdiff 0.00e+00**（硬门 1.5e-4） | 通过 |
| HTML 结构 | 「覆盖保证说明」1 处；`<section` 5 / `</section` 5；`<div` **232** / `</div` **232** | 通过 |
| footer 残留 | 字面 `{{` **0**、`None` **0**、`datetime` **0**；10 条正则命中全是正文 `{&quot;...}}` JSON 读数块（HTML 转义），非模板占位 | 通过 |
| 契约真源 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** 列 | 通过 |
| `_recheck_model_layer_state.py` | `verdict=OK`、`issues=[]`、`pending_validation=false`；`archive_top8_sum=0.8342–0.8655` 带内 | 通过 |
| `fusion_trace.jsonl` | 期号 `2026307` **+5 行**，period 字段为 **int**（禁字符串 grep 已遵守） | 通过 |

**O-130 全精度并列复核（禁误判「top_k 不一致」）**：

| 位 | 集合相等 | 互换对 | max Δp（17 位有效数字） |
|---|---|---|---|
| wan | True | 4↔6 | **0** |
| qian | True | 无 | 0 |
| bai | True | 无 | 0 |
| shi | True | 2↔9 | **0** |
| ge | True | 5↔6 | **0** |

---

## 4 §3 数据新鲜度与子项

| 子项 | 实测 | 判定 |
|---|---|---|
| §3 配对串 | 「截止期号: 2026306，预测目标期: 2026307」差恰 **1**（全链 11 处一致） | 通过 |
| §3 continuity | `check_prediction_archive_continuity.py` 真实退出码 **1**（常态）；断号恒 **5 期** `[2026190,2026202,2026203,2026224,2026233]` 未增加；`[落后] 无` | 通过 |
| §3.5 哨兵（只读 venv） | `n_period=83 σ̂=0.008286 期均 p_actual=0.100035`；**主臂 H1=0.105 LLR −14.898 NO_INFORMATION**，BF01≈22.7，exit 0；只报主臂，未做多重比较不宣称发现信号 | 通过 |
| §3.6 A 类 commit | 闸门：workflow 全终态 ✓ + 无 pipeline 进程（psutil 0 hit）✓；dry-run 检出 4 文件 → `--apply` → **`c1ee42d`**，未 push；apply 06:29:50 / 全量 pytest 06:31:10 起，**严格错峰** | 通过 |
| §3.7 任务22 | 日志含【任务22】×1、[LAO] 无乱码；`oc_learning_artifacts_history.jsonl` 每轮 +1（11-12→11-17 连续 6 条）；`ts=2026-11-17T01:30:34` 在窗口内 | 通过 |
| §3.8 pvoted | `n_periods=89`、`p_fwer=0.25284`、`periods_needed=575`、`verdict=未达门`；p_fwer≥0.05 且 n<100 且无样本外复现 ⇒ 维持不立项 | 通过（只登记） |
| §3.9 data_quality_gate | exit **0**；`logs/data_quality.json` `severity=ok`、`reasons=[]` | 通过 |

---

## 5 §4 错误扫描（两口径不可混）

| 口径 | 实测 | 判定 |
|---|---|---|
| ① 主链文件按本轮时间戳切轮 | `Traceback` **0**、`[ERROR]`/` ERROR ` **0**、裸 except **0**；"error" 串样本全是 `error_count: 0` / `errors_count: 0` / `validation_error_rate: 0.0%` 字段名 | 通过 |
| ② 完整探针窗 22:20–次日 07:05 | `ERROR **0** / CRITICAL **0** / INNER 0/0`；WARNING 29 全设计态；`TOPK-MARGIN 5`、`COPULA-RAMP 5`、`O35-MARGIN 75`、`SSWITCH 74`、`PATTERN-SCAN 1` | 通过 |
| 常态留痕（禁当缺陷） | FUSION-ARB「硬契约校验失败 ⇒ fail-closed 回退锚」**5** 次，实测 `weight_arbiter.py:1356`（旧 :1198/:1224 作废）；僵尸告警退场、O-35 S-SWITCH 策略权重回落 | 非缺陷 |
| `system_health overall=degraded` | `critical=[]`、`degraded=['alerts_unhealthy']`，历史良性 | 非缺陷 |

---

## 6 §5 自愈层

| 检查 | 实测 | 判定 |
|---|---|---|
| guard / keepalive 唯一性 | 按「独立参数以 `.py` 结尾」精确匹配：`pl5_guard.py` **1**（pid 3824）、`pl5_keepalive.py` **1**（pid 3552）；朴素子串对照同为 1（本轮无探针 -c 污染） | 通过 |
| `_recheck_selfheal_freshness.py` | exit **2**：guard/keepalive 均 2026-10-31 启动、字节码陈旧（晚于 `logger.py`/`alert_center.py`）⇒ **O-62 红线（重启 guard）只登记，不重启** | 只登记 |
| restart 真源 | `logs/restart_cap.json`：`restart_day=2026-11-16`、`restart_count=1`、`last_restart_at=23:18:12`；23:01 后翻转、跨零点（01:30）**未再翻**，cap **1/6** | 通过 |
| defer 日志五字段 | `pl5_guard.log` 末条 `23:16:06` 带 `blocked=False / reason / lock_pid=11220 / lock_age=1414.4s / defer_held=1864s`，五字段齐；`Binary file matches` 源自 247 行历史 GBK（2026-09-03~10-04，全在窗口前） | 通过 |
| 7 计划任务（PowerShell） | 7 项全 **Ready / Result=0**：DailyCycle(23:20:20)、DataQualityGate(06:25)、ObservabilityCenter(07:05)、PreCycleAuditGate(22:45:45, exit 0)、PreLaunch_FreeMemory(22:50:50)、WB_DataCycleSentinel(06:24:24)、WB_WorkflowSnapshot(21:50:50) | 通过 |

---

## 7 §6 审计门

| 检查 | 实测 | 判定 |
|---|---|---|
| `pre_cycle_audit_exit.json` | `status=finished`、`exit_code=0`（GATE_PASS）、`mode=real`、mtime **23:17:52 早于主链启动 23:18:14** | 通过 |
| `results/pre_cycle_audit_20261116.md` | 第 5 行「**放行判定**: GATE_PASS — 放行启动日循环」；`结论: FAIL=0 WARN=2`、`RESULT: 41 PASS / 0 FAIL`、`ALL_SELFCHECK_PASS` | 通过 |
| daily_check 真出数 | `reports/daily/daily_check_2026-11-16.md`：「过程监控 ✅ pass」、PSI 五位置全 ok（wan .0164/qian .016/bai .0098/shi .0264/ge .0135）、「数据面体检: severity=ok rows=7780 gaps=0 dup=0」行、Git 节在位 | 通过 |
| BUG 模式 fail | 连续 **10** 轮（11-07~11-16）DEBT 白名单；12 项全为历史 `except Exception: pass` 静默异常，P3 WARN 不阻塞 | 只登记 |
| `_recheck_edge_promote_gate.py` | `config edge_promote=False`、有效裁决 1/30 ⇒ **INSUFFICIENT_DATA**（影子语料积累期，非缺陷） | 通过 |
| `mechanism_events.json` | 2 条事件 `confidence` 全 **suspected**（ME-0001 rule_change / ME-0002 other）；`status` 字段根本不存在；字面 "confirmed" 6 次全在 `confidence_values` schema 文档串里 ⇒ **无 confirmed 事件** | 通过 |
| cycle_invariants 影子证明 | `generated_at=2026-11-17T01:30:50.45`、`passed=true`、`failed_checks=[]`、6 项全 True；`workflow_terminal.detail` 含 `excluded_self=observability_center_sweep` | 通过 |

**GATE_PASS 连续轮数**：`results/pre_cycle_audit_20261109.md` ~ `20261116.md` 共 **8** 份连续单次 GATE_PASS，无 `_pass1`（此前连续 7 轮，+1）。

---

## 8 §7 闸门判定与修复处置

**硬闸门 6 项实测（客户 11-10 明令）**：

| # | 条件 | 实测 |
|---|---|---|
| 1 | `workflow_status=completed` | ✓ |
| 2 | `tasks`(26) 全 completed | ✓ |
| 3 | finalize `pending_or_failed=[]` | ✓ |
| 4 | 无 pipeline 进程 | ✓ psutil 0 hit |
| 5 | 距 21:55/23:01 充足缓冲 | ✓ 现 06:4x，>15h |
| 6 | 漂移 exit 0 | ✓ |

⇒ **闸门全绿，允许修复**。但按「先根因后分级」逐条裁定后，**本轮无真缺陷**：

| 检出项 | 分级 | 处置 |
|---|---|---|
| O-132 ΣP 由 2 位越 → **0 位越**（收敛） | 判据/门限类 | 只登记，**不改门限、不实施** |
| top_k 三位「不一致」 | O-130 精确并列 Δp=0 | 非缺陷（并列位互换） |
| pvoted 未达门 / bandit LOW / DEBT 白名单 | 判据/门限类 | 只登记根因，不改门限 |
| O-62 selfheal exit 2 | 红线内（重启 guard） | 只登记，未重启 |
| GBK 混入连续 4 轮未复现 | 展示语义类 | 只登记，不实施 3 条候选 patch |
| FreeMemory 三方不一致 | 外部配置待放行 | 只登记，`schtasks /change` 曾被拦截禁重试 |
| σ 诊断 suspected 翻转 / 11-16 复检缺跑 | 新观察（无编号） | 只登记 |

⇒ **0 代码修复 / 0 生产 .py 改动**（与近 6 轮一致）。因未改 .py，本轮无需 `cp -p` 备份 / py_compile / ruff 对比 / 正反向用例；收尾三件套仍按规定执行。

**护栏机械证据**：

| 项 | 结果 |
|---|---|
| 定向六锁（o59 / 冻结锚点 / 方向锁 / I-001 / delta0 / OC 编码） | **30 passed / EXIT=0** |
| 定向六锁 + 总闸（干净窗口） | **90 passed / EXIT=0**（总闸 66 + 其余 24）；O-8 硬失败 **0** |
| 全量 `pytest tests/unit` | **2929 passed / 4 skipped / 287 warnings / EXIT=0**（545.63s，与上轮 2929/4 完全一致，**零回归**）；`--basetemp=/f/PL5/.tmp/pytest_full_20261117` 真实绝对路径 |
| O-8 零写入哨兵 | 全量窗口「硬失败项 0 / 共享写槽追加 4 / 观察 0」；4 条为 guard/sentinel 常驻进程实时写 `cycle_sentinel.log`/`pl5_guard.log`/`system.log`/`alert_state.json`，**非测试写生产** |
| `pre_deploy_smoke.py` | exit **0**（「今晚 23:01 可安全加载新代码」） |
| logs/ 零写入 | 探针输出全部落 `F:/PL5/.tmp/`（允许区），`logs/` 内未写任何临时文件 |
| 环境变量 | `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`、`PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1` |
| 工具路由 | `@oracle` / `@grill-me` / `@github` 均未调用：无人值守禁 `AskUserQuestion`（grill-me 需交互拷问）；remote 恒空且严禁 push（github 无操作面）；证据链全部由只读脚本机械给出并逐位复现（oracle 交叉验证非必需） |

---

## 9 §8 观察项与统计口径（逐条核对「下轮必查」10 条）

| # | 项 | 本轮实测 |
|---|---|---|
| ① | **O-132** | **收敛为 0 位越**：11-15 bai .8782 + ge .8882（2 位越）→ 本轮 wan .8342 / qian .8639 / bai .8568 / shi .8627 / ge .8655 **全 IN**。恒等式 `ΣP≡1−p_min1−p_min2` \|Δ\|≤1.7e-4；`p_after_swb`≡`p_final` 逐位 \|Δ\|=**0**；`p_fused` vs `p_final` 差 0.0208–0.0382 印证 SWB 混合为越界来源。⛔ 根因行号**未漂移**：`enhanced_predictor.py:2608`(def)/`:3378`(调用)/`:3381`(snapshot)/`:3673`(trace 写)；基线真路径 `deliverables/engineering-assurance/baselines/predict-delta0.json`；3 条候选 patch 沿用；**仍不改门限、不实施** |
| ② | pvoted | n=**89** / p_fwer=**0.25284**（上轮 87/0.17084）/ periods_needed=**575**；n<100 维持不立项 |
| ③ | O-129 | 已关闭，未查 |
| ④ | 测试锁 | 定向 6 文件 **30 passed** / 全量 **2929 passed 4 skipped** / 总闸干净窗口 **66 硬失败 0** / 冻结锚点 4 / 方向锁 7 / I-001 6 / delta0 4 / OC 编码 3 全 passed |
| ⑤ | O-35 | C5 期 **2026307**、`n_matched=5/5`、整体 **max\|Δp\|=0.0**、最薄 **ge 0.000e+00**（精确并列 O-130）；2026306 非 C5 最薄 **wan 1.430e-03**；2026305 非 C5 最薄 **bai 4.700e-04** |
| ⑥ | restart/任务 | 23:01 翻转 cap 1/6、跨零点未翻；7 计划任务齐，PreCycleAuditGate Result=0（连续 **8** 轮一次 GATE_PASS 无 pass1） |
| ⑦ | A 类 commit | **`c1ee42d`**（4 JSON 未 push），与全量 pytest 严格错峰，O-8 硬失败 0 |
| ⑧ | Top-8 fused | **83期/415观测/319命中 p̂ 0.768675 z=−1.5954 平均名次 5.5108 MDE80 0.055010**；**CUR(prev-round) 五项逐位精确复现**（310/405/0.765432/−1.7392/0.055685），平均名次 5.5432 vs 历史 5.5457 差 **0.0025=1/400** 属单观测 tie-break 顺序（O-130 口径非缺陷）；新增期 2026305 命中 **4/5**、2026306 命中 **5/5** 故 310→319。⛔ 禁用「命中 X/5」下结论 |
| ⑨ | 哨兵 | n=**83**、主臂 LLR **−14.898**（上轮 −15.095）变化 **+0.197** = 2 期单步（**+0.3988**）+ σ̂ 重估全序列重算（**−0.2020**）；新增期 2026305 `p_actual` 0.103610（步 +0.0808）、2026306 0.106942（步 +0.3235），均 **> 中点 0.1025** ⇒ 正向单步，**非跳变**；BF01≈22.7 |
| ⑩ | O-62 | selfheal exit 2 再现（guard 3824 / keepalive 3552 仍 10-31 启动、未获人工授权；红线不重启） |

**本轮结论（禁当新缺陷）**

1. 上轮冻结锚点真缺陷 `fbdb5c3` 持续闭环（全量 0 failed）。
2. FUSION-ARB 硬契约回退（`weight_arbiter.py:1356`）/ TOPK-MARGIN / COPULA-RAMP 均常态设计态；`system_health degraded` 历史良性。
3. daily_check「BUG 模式 fail」连续 **10** 轮 DEBT 白名单；口径① "error" 全是字段名、口径② ERROR **0** / CRITICAL **0**。
4. **GBK 混入连续 4 轮未复现**：11-12 首现 22 行 → 11-13/14/15 全 0 → **11-17 0**（210479 行 strict UTF-8 全通过、U+FFFD=0、锟斤拷=0）。写者链 `src/core/adaptive/horizon_drift.py:468`（`print(`）/ `scripts/run_oc_apply.py:153/:165/:168/:171` 实测仍在且未改动，按 §8「展示语义类不在复检轮定稿、连续 ≥3 轮 + 只读影子证明才根治」**继续只登记、不实施 3 条候选 patch、不造新号**；⛔ 不得把「本轮 0 行」误读成「已修复」。完整候选 patch + 验收用例见 11-12 报告 §8.4。
5. **新观察 A（只登记、不造编号）：σ 漂移内置诊断翻转** `suspected=False→True`（末/首段比 **0.6760→0.6420**，跌破 `SIGMA_DRIFT_RATIO=1.5` 下界 1/1.5=0.6667）。根因＝跨 2 期使 3 段 σ 窗口重算，属 `information_sentinel.py:113/:198/:279` 内置诊断；`alert=False`、`alert_reason=None`、主臂 verdict 仍 **NO_INFORMATION**，不占 α、不告警、不触发退出码 2。**不是发现信号、不是缺陷**，只登记口径。
6. **新观察 B（只登记、不造编号）：11-16 06:20 复检缺跑** —— `deliverables/engineering-assurance/` 无 11-16 报告、`logs/recheck_2026306_*.md` 无副本、自动化 `memory.md` 无 11-16 条目、`git log` 11-16 无提交；但**生产日循环未中断**（`oc_learning_artifacts_history.jsonl` 11-16T01:39:45 有 +1 行、7 计划任务 11-16 均 Result=0、审计 20261116 GATE_PASS）。属自动化调度层外部事实，本轮跨 2 期，上表 ⑧⑨⑤ 及哨兵 n / pvoted n / Top-8 期数已逐项机械对齐（全部 +2），**非生产缺陷**；未补写历史复检报告（避免伪造历史台账）。
7. **新状态差异（沿用、只登记）**：FreeMemory 实际 `StartBoundary=2026-11-14T22:50:00`（PowerShell 实测 Trigger，NextRun 11-17 22:50:50），与 XML 备份 21:55、定稿 23:05 三方不一致；`schtasks /change` 曾被拦截禁重试/绕过，本轮不动，待客户放行统一。
8. **成本口径**：wall **7958s**（带内），真·特征工程 51 次合计 **1491.9s = 18.7%**（稳态 17–19% 中位）；绝对耗时较上轮 1481.9s 仅 **+10.0s（+0.7%）**，而分母 wall 8767→7958s（−9.2%）⇒ 占比回升**纯因分母变小，非特征工程退化**。⛔ `FEATURE_ENGINEERING` 7 次 5831.8s 是「训练 6 模型×5 位置」整段，非特征工程本身（脚本已自带标签纠错）。
9. 统计纪律：全部结论给平均名次 + 期数 + z 值 + MDE，未用「命中 X/5」下结论；O-35 margin 与双推理 max\|Δp\| 已报；I-001 文案锁 6 passed。
10. 本轮**不造新编号**（MEMORY §0/§1 最大 O-132）。

历史闭环勿再当待办：`428cfc1`+`05c8d29`+`6200668`（11-10 五项遗留）、`cdaabee`（FreeMemory 定稿 23:05，否决 22:50）、`fbdb5c3`（冻结锚点）。已登记未做（禁当新缺陷）：O-128c、O-126d、ai_instruction_ledger 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（待放行）。

---

## 10 §9 收尾与交付

| 动作 | 状态 |
|---|---|
| 报告入库 `deliverables/engineering-assurance/` + 副本 `logs/recheck_2026307_20261117.md` | 完成（同源） |
| 引用 `file:line` 第二命令实测 | 完成，见附录 |
| `present_files` / `automation_update` 只重写 prompt 并回读校验 / automation memory | 完成 |
| git 报告自动 commit | **未做**（红线「自动化定时 commit 工作树」，唯一例外 §3.6），remote 恒空未 push |

### 附录：本轮实测 `file:line` 清单（均经 grep/sed 第二命令复测）

| 引用 | 实测内容 |
|---|---|
| `src/core/models/enhanced_predictor.py:2608` | `def _apply_short_window_break_blend(` |
| `:3378` | `p_final, _swb_blend_info = self._apply_short_window_break_blend(` |
| `:3381` | `_snap_after_swb = p_final.copy()  # [可审计性] SWB 后验混合后 / 人工校正前` |
| `:3673` | `"p_after_swb": _snap_after_swb,` |
| `src/core/fusion/weight_arbiter.py:1356` | `logger.warning("%s 硬契约校验失败(%s) ⇒ fail-closed 回退锚 %s", ...)` |
| `src/core/adaptive/horizon_drift.py:468` | `print(`（f-string 在 :469） |
| `scripts/run_oc_apply.py:150/:153/:165/:168/:171` | `_RAW_PRINT = print` / `def _emit(...)` / `_RAW_PRINT(*args, **kwargs)` / `a.encode("gbk","backslashreplace")` / `_RAW_PRINT(*safe, **kwargs)` |
| `scripts/information_sentinel.py:113/:198/:279` | `def sigma_drift_flag(xs)` / `drift, drift_ratio = sigma_drift_flag(xs)` / `print(f"...σ 漂移疑似（末/首段比=...）⇒ LLR 不宜跨段累加")` |
| `scripts/daily_check.py:232` | `PYTEST_CRITICAL_FILES = (`（22 项） |

---

*报告生成：2026-11-17 06:20–06:45（本地时间，全自动化无人值守）｜所有数值均由只读 venv 探针机械给出，未改动任何判据、门限或生产主链代码。*
