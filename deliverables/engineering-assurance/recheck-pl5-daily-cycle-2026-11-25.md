# PL5 日循环复检报告 · 2026-11-25（目标期号 2026315）

> 复检时刻：2026-11-25 06:20–06:40 GMT+8｜分支 `fix/dtz-stage1-nonhotpath`｜remote 恒空、未 push
> 数据末行 2026314（2026-11-24 开奖）→ 预测目标 2026315｜本轮日志 `logs/daily_cycle_run_PROD_20261124.log`

## 结论

🟢 **通过（有条件）** —— 主链 29/29 全终态、产出齐全、审计一次 GATE_PASS（连续 14 轮）、0 崩溃、0 回归。
**0 代码修复**（闸门全绿，检出项全部落在 §7「只登记」类别）。
A 类学习产物入库 `6b6f5c6`（4 JSON，未 push）。

| 维度 | 实测 | 判定 |
|---|---|---|
| 主链终态 | 29/29 completed、workflow_status=completed、finalize `pending_or_failed=[]` | ✅ |
| 单 banner×start_time | 23:14:08 × 23:14:09.419（差 1.4s < 120s） | ✅ |
| 主链 wall | 23:14:08 → 01:21:38 = **7649.0s**（带内 7500–9000） | ✅ |
| INNER-FAILED / INNER-DEGRADED | 0 / 0 | ✅ |
| cycle_invariants | generated_at 01:21:37 passed=6/6 failed=[] | ✅ |
| 漂移探针 | exit 0（34 M 全 JSON、生产 .py 0、16 未跟踪） | ✅ |

## §0 前置自检（新提交核实）

git log -3 出现 3 个历史记忆外新提交，均早于本轮主链启动（23:14）且 drift exit 0：

| commit | 时间 | 主题 | 判定 |
|---|---|---|---|
| `77fd22e` | 11-24 15:37 | fix(config): Stacking 元配置默认值对齐生产 False | 合法进生产，勿回滚 |
| `3f03677` | 11-24 14:50 | feat(supervisor): 耦合振子门提示词自动推进 | 合法进生产，勿回滚 |
| `43e0a10` | 11-24 14:41 | feat(supervisor): 耦合振子门自动接线 | 合法进生产，勿回滚 |

`77fd22e` 改动 `src/core/models/enhanced_predictor.py`，导致 O-132 三处根因行号整体 +2（见 §8）。

## §1 主链终态

- workflow_state：tasks=dict(29)、29/29 status=completed、workflow_status=completed、cycle_date=2026-11-24。
- finalize 日志：`status=completed completed=29/29 pending_or_failed=[]`；末段 `单次流程执行成功`。
- scheduler_v8_status：last_run_success_count=29/29、last_failed_tasks=[]、last_timeout_tasks=[]、last_blocked_tasks=[]。
- 四段式末段无 Z/W 触发（无需额外核）；INNER-FAILED/INNER-DEGRADED 全 0。

## §2 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| prediction_archive[2026315] | 存在，5 位（wan/qian/bai/shi/ge），predicted_at 早于开奖 | ✅ |
| top_k ≡ argsort(-fused)[:8] | 5/5 集合+顺序全一致 | ✅ |
| 归档 probabilities[i] vs round(fused[top_k[i]],4) | maxdiff=0（硬门 1.5e-4） | ✅ |
| fusion_trace.jsonl | 期号数字型 2026315 +5 行（total 180） | ✅ |
| 邮件 HTML | data/archive/reports/email_2026315.html 43053B；覆盖保证说明有；section 5/5、div 237/237；`{{` 0 | ✅ |
| 邮件双证据 | system.log「✓ 邮件发送成功」1 次（01:20:46）+ email_send_lock status=sent | ✅ |
| 契约真源 | models/enhanced_predictor_v10.pkl 顶层 feature_cols=171 | ✅ |
| 模型层状态 | scripts/_recheck_model_layer_state.py exit 0 | ✅ |
| 配对串 | 截止 2026314 / 目标 2026315 差恰 1，特征 171 | ✅ |
| 归档连续性 | exit 1（常态）；断号恒 5 期未增加、落后无 | ✅ |

**ΣP（8 probabilities 之和，展示判据 0.81–0.87）**：wan 0.8728、qian 0.8843、bai 0.8781、shi 0.8834、ge 0.8480
→ **4 位越上界**（O-132 本轮回弹，上轮 5 位全落带内）。按 §7 门限类只登记，不改门限、不实施（见 §8）。

## §3 数据新鲜度与统计

| 项 | 实测 | 判定 |
|---|---|---|
| information_sentinel | n=91、σ̂=0.008390、主臂 H1=.105 LLR **−13.044** NO_INFORMATION、BF01≈20.1 | ✅ 只报主臂 |
| data_quality_gate | exit 0；severity=ok reasons=[] | ✅ |
| pvoted 单假设 | n=97、p_fwer=0.22854、periods_needed=565 → 未达门，不立项 | ✅ |
| 任务22 | 日志【任务22】；history 每轮 +1（末行 ts=2026-11-25T01:21:16 period=2026314 在本轮窗口）；[LAO] 无乱码 | ✅ |
| edge_promote_gate | exit 0；INSUFFICIENT_DATA（影子语料积累期，非缺陷） | ✅ |
| mechanism_events | 2 事件全 `suspected`，无 confirmed | ✅ |
| O-35 | C5 期 2026315 5/5 匹配、max\|Δp\|=0、最薄 ge margin=9.500e-04 | ✅ |

**哨兵 LLR 变化**：−15.161 → −13.044，变化 **+2.117**（跨 1 期，新增开奖期 2026314 单步 +1.2906 + σ̂ 0.008158→0.008390 全序列重算约 +0.83），非跳变。
σ suspected=False（drift_ratio 0.7866，上轮 True/0.6519 回升），alert=False、不占 α。次级探索 `secondary_positions=['ge']` 不告警、不消耗 α；未做多重比较不宣称发现信号。

**统计口径复算（禁「命中 X/5」下结论，可比期＝有 fused+有开奖；纯标准库只读脚本，逐位精确复现上轮）**：

| 窗口 | 实测 | 归因 / 复现 |
|---|---|---|
| 上轮全部可比期（end2026313） | 2026222–2026313 / 90 期 / 450 观测 / 348 命中 / p̂=0.773333 / z=−1.4142 / 名次 5.5000 / MDE80=0.052827 | 与上轮报告逐位精确复现 ✅ |
| 上轮末 85 期（end2026313） | 425 / 329 / p̂0.774118 / z−1.3339 / rank5.4941 / MDE80 0.054359 | 复现 ✅ |
| **本轮全部可比期（end2026314）** | 2026222–2026314 / **91 期 / 455 观测 / 353 命中 / p̂=0.775824 / z=−1.2892 / 名次 5.4571 / MDE80=0.052536** | +1 期 5 观测 5 命中（2026314 五码全中）；结论不变（与 i.i.d. 不可区分） |
| 本轮末 85 期（end2026314） | 2026229–2026314 / 425 / 332 / p̂0.781176 / z−0.9701 / rank5.4235 / MDE80 0.054359 | 同窗滑 1 期 |

## §4 错误扫描（两种口径不可混）

| 口径 | 实测 | 判定 |
|---|---|---|
| ①本轮日志按时间戳切轮 | Traceback 0、[ERROR]/CRITICAL 0（"error" 串全是 `error_count=0` 等字段名） | ✅ |
| ②完整探针窗 22:20–07:05 | ERROR **1**（guard `pipeline DOWN -> restarting restart #1`，自愈留痕常态）、CRITICAL 0、INNER-FAILED/DEGRADED 0/0 | ✅ |

设计态留痕（非缺陷）：FUSION-ARB 硬契约回退锚 225 次（真源 `src/core/fusion/weight_arbiter.py:1356` 未漂移）、TOPK-MARGIN 5、COPULA-RAMP 5、SSWITCH/O35-MARGIN 均 INFO。
GBK 混入本轮 **0 行**（202337 行 strict UTF-8 全通过、U+FFFD=0），写者链未改、连续未复现。

## §5 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| guard / keepalive 唯一性 | 精确匹配（独立参数以 .py 结尾）：guard=1（PID 7080）、keepalive=1（PID 10124） | ✅ |
| selfheal freshness | exit **0**（本轮不同于上轮 exit 2）；两进程 11-24 16:11 启动、晚于 monitor/*.py 15:25 → 新鲜 | ✅ |
| restart_cap | restart_day 2026-11-24 cap **1/6**、last_restart 23:14:08；跨零点未翻 | ✅ |
| defer | 尾部静默 170s 上界；带 blocked/reason/lock_pid/lock_age/defer_held | ✅ |
| 计划任务 | PL5_* 5 + WB_* 2 + FreeMemory = 8 项全 Ready/RC0 | ✅ |

> O-62：本轮 guard/keepalive PID 由历史的 3824/3552 变为 7080/10124（11-24 16:11 重启），freshness exit 0，不再是 exit 2；属外部会话重启，红线仍不主动重启。

## §6 审计门

- pre_cycle_audit_exit.json：status=finished、exit_code=0（GATE_PASS）、mode=real、updated_at 2026-11-24T23:13:31（早于主链 23:14:08）。
- results/pre_cycle_audit_20261124.md：`放行判定: GATE_PASS — 放行启动日循环`（连续 14 轮 GATE_PASS、无 BLOCK、无 defer）。
- daily_check（reports/daily/daily_check_2026-11-24.md）：过程监控 ✅ pass（违规=0、KL 五位置 ok、PSI 五位置 ok）、数据面体检 `severity=ok rows=7788 gaps=0 dup=0`、Git 节完整。
- 「BUG 模式检测 ❌ fail（14 个 BUG 模式）」连续第 **17** 轮 DEBT 白名单历史常态（P3 WARN 不阻塞），非本轮新缺陷。

## §7 修复护栏判定（条件授权 SOP）

闸门六项：主链全终态 ✅ + finalize[] ✅ + 无 pipeline ✅ + 缓冲充足（距 21:55 约 15h）✅ + drift 0 ✅。
**闸门通过**。但本轮检出项全部落在「只登记」类：

| 检出 | 分级 | 处置 |
|---|---|---|
| O-132 ΣP 4 位越上界 | 门限/展示语义类 | 只登记根因+候选，不改门限（放宽＝伪造信号） |
| FUSION-ARB / TOPK-MARGIN / COPULA-RAMP | 设计态留痕 | 非缺陷 |
| GBK 混入 0 行 | 连续未复现 | 只登记，不实施候选 patch |
| BUG 模式 fail 连续 17 轮 | DEBT 白名单 | 非本轮新缺陷 |
| FreeMemory 22:50 三方不一致 | 外部配置待放行 | schtasks /change 拦截禁重试 |
| 三新提交 | 合法进生产 | 勿回滚、勿当待办 |

→ **0 代码修复、0 生产 .py 改动**。

## §8 观察项（编号真源 MEMORY.md §0/§1，本轮不造新号）

- **O-132**：ΣP 由上轮 5 位全落带内回弹为 4 位越（wan .8728/qian .8843/bai .8781/shi .8834）。恒等式/p_after_swb 保持。三处根因行号因 `77fd22e` 整体 +2：`_snap_after_swb` 现 `:3383`（旧 3381）、`p_after_swb` trace 现 `:3675`（旧 3673）、展示 probabilities 现 `:3550`（旧 3548）——仅报告引用漂移，非缺陷。不改门限、不实施。
- **O-62**：selfheal freshness 本轮 exit 0（进程已重启），红线不重启 guard/keepalive。
- **GBK 混入**：本轮 0 行，连续未复现，写者链未改，只登记、不得读成「已修复」。
- **BUG 模式 fail**：连续 17 轮 DEBT（构成见 daily_check）。
- **σ 诊断**：suspected 由 True 回落 False（ratio 0.7866），alert=False、不占 α、非信号非缺陷。
- **FreeMemory 22:50** 与 XML 21:55、定稿 23:05 三方不一致待放行。
- **成本**：真特征工程只认 `cycle_cost_audit.py --log`（稳态 17–19%）；周期 wall 7649s 带内。
- **已登记未做（禁当新缺陷）**：O-128c、O-126d、ai_instruction_ledger 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移。

## §9 验证

| 项 | 结果 |
|---|---|
| 全量 `pytest tests/unit --basetemp`（阈值 100000） | **3166 passed / 4 skipped / 287 warnings / EXIT=0**（632.06s；上轮 3108，+58 零回归，增量来自三新提交的新测试） |
| 总闸 `test_production_write_isolation.py`（干净窗口、A apply 后） | **66 passed / 硬失败 0** |
| 定向锁 5 文件真实 nodeid | **66 passed / EXIT=0** |
| pre_deploy_smoke | exit 0（「今晚 23:01 可安全加载新代码」）；0 代码改动故未实际部署 |
| A 类 commit | `6b6f5c6`（4 JSON、未 push、与 pytest 严格错峰） |
| 成本 | 真特征工程 1420.1s = **18.6%**（稳态 17–19%）；wall 7650s 带内 |

**O-8 取证**：全量 pytest 窗口报硬失败 1 = `logs/data_quality.json size 565->565`（外部 06:25 `PL5_DataQualityGate` 写，非测试写生产）；另有 4 共享写槽追加（cycle_sentinel/guard/system/alert_state 均 live 追加）+ 观察 0。全量 EXIT=0（该哨兵为警告级）。干净窗口重跑总闸 66 passed / 硬失败 0 → **证伪：外部计划任务污染，非缺陷、非测试写生产**。

---

**最终结论**：本轮 PL5 日循环健康，主链 29/29 全终态、产出与统计链完整、审计连续 14 轮 GATE_PASS、零崩溃零回归。3 个记忆外新提交经核实为合法进生产（非待办）。全部检出项落在观察/门限/设计态类，按客户授权 SOP 只登记不修，**0 代码修复**。下一周期 22:00 正常加载当前 HEAD。
