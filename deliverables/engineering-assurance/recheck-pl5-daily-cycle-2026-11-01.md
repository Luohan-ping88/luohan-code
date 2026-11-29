# PL5 日循环复检报告 — 2026-11-01（目标期号 2026291）

> 生成时间：2026-11-01 06:20–06:45（本地 GMT+8）｜无人值守自动复检
> 分支：`fix/dtz-stage1-nonhotpath`（实测，非假设）｜remote 数量 **0**（未 push）
> 复检起点 HEAD：`053e9d9` → A 类入库后 `74c6646`
> 日志文件：`logs/daily_cycle_run_PROD_20261031.log`（14.4MB）

## 0. 一句话结论

🟠 **有条件通过** —— 主链 **26/26 全绿**、交付 **9/9 齐全**、审计 **GATE_PASS**、0 崩溃；
本轮**发现并根治 1 项真缺陷 O-125**（终态不变量自指恒假，连续 5 轮），已修 + 回归锁 + 全量验证通过；
**1 项性能级观察**（O-35 shi 位第 8 号 margin 掉到 1.0e-05）只登记不改判据。

---

## 1. 主链终态

| 项 | 实测值 | 判读 |
|---|---|---|
| 周期起点 / 终点 | `2026-10-31T23:09:07.598780` / `2026-11-01T01:27:44.211302` | — |
| wall | **8316.7s**（=2.31h） | ✅ 落在 7500–9000s 正常带（连续第 5 轮） |
| `workflow_state.tasks` | dict, **len=26**，status **completed 26 / 26**，non-completed `[]` | ✅ |
| `workflow_status` | `completed` | ✅ |
| finalize | `status=completed completed=26/26 pending_or_failed=[]` | ✅ |
| 四段式 | `26/26 完成 … 失败 0 / 依赖阻断 0`；**Z=0 W=0** | ✅ 无需回查 scheduler_v8_status |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| `scheduler_v8_status.last_run_total` | 26 | ✅（26/26 一致，非 24/26 收尾残留） |
| `cycle_invariants` | `passed=False failed=['workflow_terminal']` | ⚠️ **→ O-125，已根治** |

⚪ 良性常态：`cycle_invariants` 以前一直被记为「T03 半边时序假红」，本轮定性为**真缺陷**并修复（见 §7）。

---

## 2. 产出齐全性

| 判据 | 实测 | 门限 | 判读 |
|---|---|---|---|
| `data/archive/prediction_archive.json` 含 2026291 | ✅ 5 位置齐全 | — | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | **5/5 全等** | 必须全等 | ✅ |
| 归档精度 `probabilities[i]` vs `round(fused_probs[top_k[i]],4)` | **maxdiff = 0.000e+00** | ≤1.5e-4 | ✅ |
| ΣP（8 个 probabilities 之和） | wan 0.8140 / qian 0.8126 / bai 0.8171 / shi 0.8133 / ge 0.8159 | 0.81–0.87 | ✅（贴下沿，距下沿 +0.0026，未跌破） |
| 契约列数（`enhanced_predictor_v10.pkl` → `feature_cols`） | **171** | =171 | ✅ |
| 邮件 HTML 真路径 | `data/archive/reports/email_2026291.html`（43.6KB，mtime 01:27） | — | ✅ |
| HTML section 开闭 | **5 / 5** | 相等 | ✅ |
| HTML div 开闭 | **232 / 232** | 相等 | ✅ |
| 「覆盖保证说明」 | 命中 **1** | ≥1 | ✅ |
| 邮件证据① `邮件发送成功` 计数 | **2** | >0 | ✅ |
| 邮件证据② `logs/email_send_lock.json` | `{"period":"2026291","status":"sent"}` | status==sent | ✅ |
| 配置键名 `email_send_time` | `config/scheduler_config_v8.json` = **21:16** | 存在 | ✅ |
| `_recheck_model_layer_state.py` | verdict **OK**，`pending_validation=false`，issues=[] | PENDING≠OK | ✅ |
| O-113 真源 `data/archive/raw_model_scores.jsonl` | 2026291 **5 行**，均含 `p_stacking…p_itransformer` | 5 行且非空洞 | ✅ |
| `fusion_trace.jsonl` 当期行数 | **5**（每期 +5） | +5 | ✅ |
| `mix_weights` 求和 | fused .65 / voted .25 / consistency 0.0 → **0.9** | ≠1 属设计态 | ✅ 非缺陷 |
| 台账连续性 | 范围 2026070–2026291（217 条）；**断号 5 期未增加**；**落后=无** | 断号不增且落后无 | ✅ |

---

## 3. 统计口径（禁用「命中 X/5」下结论）

| 指标 | 实测 | 等概率参照 | 判读 |
|---|---|---|---|
| 期数 / 观测数 | **n=67 期 / 335 观测**（2026222–2026290） | — | — |
| 平均名次 | **5.5045** | 5.5 | ✅ 与随机不可区分 |
| Brier（多类，Σ(y−p)²） | **0.903268** | 0.900000（Δ **+0.0033**） | ⚪ 略差于参照，属噪声带内 |
| LogLoss | **2.320060** | ln10 = 2.302585（Δ **+0.0175**） | ⚪ 同上 |
| Top-8 命中 | **0.7582（254/335）** | 期望 0.80 | ⚪ z = **−1.91**（SE 0.0219），未过 ±1.96 |
| 95%CI / MDE(80% power, α=.05) | [0.7572, 0.8428] / **0.0612** | — | ⚠️ 观测值几乎贴下界，**需持续监控** |

⛔ 不得由「254/335」推出任何实用结论；Top-8 期望命中恒等 0.80，本轮 z=−1.91 属未拒绝范围。
若下轮 **z ≤ −1.96** 才立专项，且必须先做 i.i.d. 前提复核（防把前提漂移误判为命中退步）。

| 哨兵（§3.5 只读） | 实测 |
|---|---|
| n_period / σ̂ / 期均 p_actual | **67 / 0.008639 / 0.100369** |
| **主臂 H1=0.105 LLR** | **−9.564** → `NO_INFORMATION` ✅ 只报主臂 |
| BF01（τ=0.02） | **18.3**（ Jeffreys：强证据支持无信息） |
| watching_positions | **[]**，alert=False，sigma_drift_suspected=False |
| `_recheck_pvoted_single_hypothesis.py` | n=73，best=`fused_only`，**p_fwer=0.08415 > 0.05** → 未达门，需 246 期 |
| `data_quality_gate.py` | exit **0**，`logs/data_quality.json` severity=**ok**、reasons=**[]** |

---

## 4. 错误扫描（两种口径分开记）

| 口径 | ERROR | Traceback | CRITICAL | WARNING | INNER-F / D |
|---|---|---|---|---|---|
| ① 主链文件内按 banner 切本轮 | **0** | **0** | **0** | 19 | 0 / 0 |
| ② 完整探针窗 22:20–07:05 | **0** | 0 | **0** | 25 | 0 / 0 |

- WARNING 样本按来源归类：agent_monitor（可选依赖 `agent_framework` 未安装，回退）、cpp_core（C++ 核心未编译，Python 回退）、`[O-15] TOPK-MARGIN` **5**、`[O-23] COPULA-RAMP` **5**、`[O-35] S-SWITCH/W-UPDATE` 69/70、 `[O-29] PATTERN-SCAN` 1 —— 全部稳态。
- `[O-15] TOPK-MARGIN` 五次最小的二位：bai **3.554e-04**、shi **1.697e-04**。

---

## 5. 自愈层

| 项 | 实测 | 判读 |
|---|---|---|
| `logs/restart_cap.json` | `restart_day=2026-10-31`, `restart_count=**1**`, corrupt_events=0 | ✅ 1/6 |
| guard / keepalive 进程 | pid **3824** / **3552**，各 **1 个**（cmdline basename 精确匹配） | ✅ 存活且唯一 |
| `_recheck_selfheal_freshness.py` | exit **0** — 两者启动 2026-10-31 10:24:57/56，**晚于** monitor/*.py 最新 10-30 08:35 | ✅ 新鲜（上轮 guard 陈旧已消失） |
| defer 尾部静默 | 188s（上限值，含拉起延迟；阈值判据冻结） | ⚪ 不作定量引用 |
| PowerShell `Get-ScheduledTask` PL5_*/WB_* | **7 项全在**，除 Disabled 的 DailyCycle 外 **Result 全 0** | ✅ |

> `PL5_DailyCycle` state=**Disabled**，`LastRunTime=1999/11/30`（从未运行），`LastTaskResult=267011`（历史值，非本轮执行结果）。

---

## 6. 审计门

| 项 | 实测 | 判读 |
|---|---|---|
| `logs/pre_cycle_audit_exit.json` | `status=finished`, `exit_code=0`, `mode=real`, updated_at **23:08:25** | ✅ GATE_PASS，且早于主链启动 23:09:07 |
| `results/pre_cycle_audit_20261031.md` | 「**放行判定**: GATE_PASS — 放行启动日循环」，总耗时 **22.4 min**（预算 90） | ✅ |
| `reports/daily/daily_check_2026-10-31.md` mtime | **Oct 31 23:08** ⇒ 早于启动 | ✅ rc=0 且真出数 |
| ├ 过程监控 | `✅ pass`，数据审计违规=0，扫描告警=[] | ✅ |
| ├ PSI 五位置 | wan .0154 / qian .0144 / bai .0108 / shi .0277 / ge .0141，**全 ok** | ✅ |
| ├ 数据面体检 | `severity=ok rows=7764 gaps=0 dup=0 数字越界=0 缺失率=0.0000%` | ✅ |
| └ Git 节 | ⚠️ warn：修改 32 / 未跟踪 50 | ⚪ 并行会话工作树状态，非本轮缺陷 |
| `_recheck_edge_promote_gate.py` | `INSUFFICIENT_DATA`（有效裁决 1/30，影子语料积累中） | ✅ 非阻塞 |
| INCONCLUSIVE 计数 | 0 ⇒ 无需落 DEBT | ✅ |

---

## 7. 🔴 O-125：终态不变量 `workflow_terminal` 自指恒假（真缺陷，已根治）

### 7.1 现象与根因

`check_cycle_invariants()` 在 **`observability_center_sweep` 自己的 handler 内部**运行（调用点 `src/app/auto_scheduler_v8.py`），此刻：

- `workflow_state.workflow_status` 恒为 **`running`**（finalize 在 handler 返回之后）；
- 自任务在 `tasks` 里恒为 **`pending`**（start/end 在 handler 返回后才落盘）。

而旧判据为 `status in {"completed","failed"} and (status != "completed" or not pending)` —— **`status` 永远不是 completed ⇒ 结构性恒 False**，pending 集合里**只有它自己**。
这是「自指 ⇒ 同义反复」：判据不可能被否证，5 轮以来每轮都在刷同一条红，而真正的「某任务卡死」信号被淹没。

### 7.2 证据链

| 证据 | 内容 |
|---|---|
| 生产现测（本轮 01:27:43） | `cycle_invariants.json`： `passed=False`，`workflow_terminal` detail = `status=running, pending_or_in_progress=['observability_center_sweep']` |
| 连轮复现 | 10-27 / 10-28 / 10-29 / 10-30 报告均记为假红 + 本轮 10-31 ⇒ **连续 5 轮** |
| 只读影子证明 | 以检查时刻真值输入：旧判据 `False`（恒）；新判据 `True`；反向注入另一任务 pending ⇒ 新判据 **`False`**（检出力未丢） |
| 同文件先例 | **O-111②** 已在仅 8 行之上用 `build_health_snapshot(self_task=...)` 修过同一 BUG 类 —— `check_cycle_invariants` 是**漏网的第二个消费点** |

⛔已回避：本次**未**手工执行 `python -m src.core.monitoring.cycle_invariants`（会覆写生产 `logs/cycle_invariants.json`），取证全部走 `%TEMP%` + 影子副本。

### 7.3 修法（按 §7 护栏逐步执行：备份 → 改一个文件立刻校验）

| 文件 | 行号（改后实测） | 改动 |
|---|---|---|
| `src/core/monitoring/cycle_invariants.py` | `48`（签名）、`85–100`（判据） | 新增 `self_task` 形参；周期中（running 且自任务 pending）判「除自任务外无滞留非终态」；非周期中**沿用旧判据逐位一致** |
| `src/app/auto_scheduler_v8.py` | `5192` | `check_cycle_invariants(self_task=_ci_self)`，`_ci_self` 由方法名派生（非字面量，改名不失配） |

语义取舍：**不放宽** —— 真有任务卡在 pending/in_progress 依然报 False；只是不再把自己算进去。

### 7.4 验证

| 验证项 | 结果 |
|---|---|
| 备份 | `backups/20261101_063226_{cycle_invariants,auto_scheduler_v8}.py`，md5 与改前逐码一致 |
| `py_compile` | ✅ OK |
| `ruff check` | ✅ All checks passed（与备份 diff 行数 0/0，无新增风格债） |
| `git diff --numstat HEAD` | `src/app/auto_scheduler_v8.py` **8/1**、`src/core/monitoring/cycle_invariants.py` **30/3** —— 严格限定两个文件 |
| 定向回归锁 | **新增 `tests/unit/test_o125_cycle_invariants_self_exclusion.py`，5/5 passed** |
| `pre_deploy_smoke.py` | exit **0**（「今晚 23:01 可安全加载新代码」） |
| 全量 `pytest tests/unit` | **2371 passed / 3 skipped / EXIT=0**（480s；上轮 2366 + 本轮新增 5 = 2371，数量对得上） |
| 零写入哨兵 | 硬失败 **0**（全程 `%TEMP%` + `--basetemp` 绝对路径） |

回归锁 5 项：R1 正用例（自 pending 不再判失败，且 detail 留痕 `excluded_self`）、**R2 反向用例（其它任务真卡住仍报 False，证明不是削判据）**、R3 遗留语义（`self_task=None` 与修复前逐位一致）、R4 生产零写入（md5 前后比对）、R5 静态锁（`tokenize.untokenize` 剥注释 + AST 剥 docstring 后扫调用点，防 O-124 式假失败）。

> ⚠️ **下周期（23:01）起生效**；本次改动的两个 src/*.py **未入库**（红线：不自动 commit 工作树），drift 由本轮起点 exit 0 → 现 exit 2，但脚本明示 **「已进入生产：否」**（改动时刻 06:33 晚于本轮主链 01:27 终态）。

---

## 8. 观察项登记

| 编号 | 事项 | 本轮实测 | 处置 |
|---|---|---|---|
| **O-125** | 终态不变量自指恒假 | 见 §7 | ✅ **已根治**（本轮） |
| **O-124** | SPRT 主臂口径未贯穿消费方（并行会话 10-31 已修未入库） | 本轮 LAO 行 `SPRT=NO_INFORMATION(LLR **-9.564**)` 与哨兵主臂一致（不再报 −41.570），`information_sentinel.json` `primary_arm.index=0/μ1=0.105` | ✅ **生产验真通过**（主臂与网格中位口径已统一） |
| **O-35** | 决策边际（双推理一致性） | 2026291 **max&#124;Δp&#124; = 0.000e+00（5/5）**，确定性成立；最薄位 **shi margin(8/9) = 1.000e-05**（上轮最薄 ge 6.100e-04 ⇒ 薄了 **61×**） | ⚪ 只登记：确定性成立故不影响产出；第 8 号处于刀锋，**下轮继续盯** |
| O-15 / O-23 / O-29 | thin-margin 5 / copula 斜坡 5 / 形态扫描 0 触发 | 与上轮同量级稳态 | ⚪ 稳态，不处置 |
| A 类入库 | `commit_learning_artifacts.py --apply` | ✅ **`74c6646`**（4 个 `models/*.json`，0 个 .py，remote=0 未 push） | ✅ |

---

## 9. 成本口径

`cycle_cost_audit.py --log`：**wall 8318s（2.31h）**

| 口径 | 值 |
|---|---|
| 真·特征工程（唯一认可口径） | **51 次调用（全量 49 / 命中 2），合计 1466.1s = 17.6%**（p50 29.6s） |
| ⚠️ 纠错 | OP 标签 `FEATURE_ENGINEERING` 8 次 / 6437.8s 实为「训练 6 模型×5 位置」整段，**不得**引用为特征工程耗时 |

缓存稳态成立（对比 10-28 的 1460.0s / 18.6%）。

---

## 10. 下轮必查（已滚动进提示词）

1. `[cycle_invariants] passed=` 应由 False 首转 **True**；若仍 False ⇒ 回退。
2. `cycle_invariants.json` 的 workflow_terminal detail 必须含 `excluded_self=observability_center_sweep` 且 `other_pending=[]`。
3. ⚠️ 若出现 **`other_pending` 非空** ⇒ 那是**真信号**（有任务卡住），须深查，**不得**再当假红。
4. O-124：本轮只有 LAO 一个消费方活跃；若 `prediction_quality_audit` 恢复产出，须再核其 LLR 是否仍走主臂。
5. O-35：shi 位 8/9 margin 是否继续恶化（跌破 1e-5 需评估第 8 号稳定性 + 是否要在展示判据上标注刀锋提示）。
6. Top-8 命中 z 是否越过 **−1.96**（本轮 −1.91）；越过才立专项，且先复核 i.i.d. 前提。
7. 工作树两个 `src/*.py` 是否入库属**人工决定**（红线：不自动 commit），drift 会持续 exit 2 直至处置。

---

## 11. 收尾处置（2026-11-01 08:42–09:0x，用户追加「修复问题项并收尾完善」）

### 11.1 复判：06:45 之后是否出现新问题

| 检查 | 实测 | 判读 |
|---|---|---|
| 探针窗 06:45–08:45 错误扫描 | in-window 251 行，**ERROR 0 / WARNING 0 / CRITICAL 0**，各告警族（TOPK-MARGIN/COPULA-RAMP/O35-MARGIN/SSWITCH/INNER-*）全 0 | ✅ 无新问题 |
| 计划任务 7 项 | 全 Result=0；`PL5_ObservabilityCenter` 于 **07:05:05** 正常出报告；`WB_DataCycleSentinel` 每 5min 正常 | ✅ |
| 自愈层 | guard 3824 / keepalive 3552 各唯一、新鲜；restart_cap **1/6**（23:01 配额未翻） | ✅ |
| 瞬时 `auto_scheduler_v8` 进程 | 08:42:0x 见 PID 7736，08:42:1x 复查已退出（**未取到 cmdline**，不作来源断言）；项目权威判据 `monitor.pl5_proc_utils.find_pipeline_pid()` = **None** ⇒ 当前无 pipeline；三张计划任务的动作均不调用 `auto_scheduler_v8`（sentinel→`cycle_sentinel.py`、OC→`build_observability_center.py`、快照→`snapshot_workflow_state.py`） | ✅ 终态不受影响；来源未定，仅留痕 |

**结论：无新增问题项。** 待处置项即复检报告原列的 4 项。

> ⚠️ 本轮踩到一个自指陷阱（留痕供下轮避开）：自写的 `psutil` 探针若按「cmdline 含
> `auto_scheduler_v8`」判活，会**匹配到探针自身**（`python -c "...auto_scheduler_v8..."`
> 的源码字符串本身含该字面量）⇒ 一度误报 `live pipeline procs = 1`。
> 判活一律用项目权威 `monitor.pl5_proc_utils.find_pipeline_pid()`（返回 `None`）。

### 11.2 已处置

| # | 问题项 | 处置 | 证据 |
|---|---|---|---|
| P1 | **O-125 修复未入库** ⇒ drift exit 2 | ✅ 入库 **`3fef439`**（2 个 src .py + 1 个回归锁） | `git log -1 --stat`：3 files / +218 / −4 |
| P2 | **O-123 + O-124 未入库**（并行会话已修，本轮生产验真） | ✅ 逐 diff 复核后入库 **`48888ac`**（3 个 scripts .py + 2 个锁） | 5 files / +402 / −9；diff 含防漂移守卫与"位置臂≠主臂"反向断言 |
| P4 | 文档债：T03 表引用**从未创建**的 `tests/unit/test_cycle_invariants_scope.py` | ✅ 补落地状态 **`2f88996`**（仅文档，不改判据/代码） | 明确"自指半边已做 / active_tasks 半边未做 / 实际锁为 O-125 那份" |
| P5 | 漂移 | ✅ **drift exit 0**（生产路径 .py 0 个未提交） | `_recheck_worktree_drift.py` 判定「✅ 无漂移」 |

> ⛔ 未 push（remote 恒 0）。逐文件 `git add`，message 用 `-F` 临时文件（含反引号/竖线）。
> ⚠️ `scripts/benchmark/decision_latency.py` 仍显示 ` M`，但 `git diff --numstat HEAD` 为空
> ⇒ **仅 CRLF/行尾归一化，无内容改动**，不属待提交项。

### 11.3 O-35 薄边界：根因量化（只登记，不改判据）

独立复算 2026291（不引用工具输出）：shi `m(8/9) = 1.000e-05`（p8=0.093560 digit **1**，p9=0.093550 digit **8**），其余四位 2.9e-04~1.36e-03 —— 与 `o35_decision_margin_report.py` 逐位一致。

历史分布（2026222–2026290，335 观测）：

| 门槛 | 观测数 | 占比 |
|---|---|---|
| `margin(8/9) < 1e-04` | **2 / 335** | 0.6% |
| `< 3e-04` | 15 / 335 | 4.5% |
| `< 1e-03` | 69 / 335 | **20.6%** |

- shi 位历史分位：min **1.20e-04** / p10 6.87e-04 / p50 3.20e-03 / p90 9.18e-03 / max 1.53e-02。
- ⇒ 2026291 的 1.0e-05 **低于 68 期历史最小值**，是分布外的极薄边界。
- **根因**：fused_probs 近均匀（i.i.d. 无信号）⇒ 第 8/9 名概率天然只差 1e-5 量级；
  任何同量级数值扰动都能换掉第 8 个号。这与"模型有 bug"无关，是 i.i.d. 下 Top-8
  边界不可辨识的直接后果。
- **为何不修**：① 双推理 `max|Δp| = 0`，确定性成立，产出可复现；② `FUSION-ARB` fail-closed
  已覆盖该扰动路径；③ 改显示口径/加护栏属「展示语义」，按 §8 不在复检轮定稿。
  候选方向（仅登记，须单独立项）：在展示层对 `margin < 1e-4` 的位置标注"第 8 名不可辨识"。

### 11.4 `period=None` 判读（不处置）

本轮 5 条 `[O-15][TOPK-MARGIN]` 全为 `period=None`。经查 `enhanced_predictor.py:3285-3300`
注释：**这是已文档化的设计**——回测/评估路径成百上千次调用同函数（period 多为 None），
故去重键早已从 `(period,pos,k)` 降为 `(pos,k)`，单进程每位置最多 1 条、单周期上限 5 条。
非新缺陷，不改（改它要动预测主链，收益仅为日志可追溯性，不成比例）。

### 11.5 收尾状态

| 项 | 状态 |
|---|---|
| 主链 / 交付 / 审计 | ✅ 26/26、9/9、GATE_PASS（本轮已验） |
| O-125 / O-124 / O-123 | ✅ 全部入库（`3fef439` / `48888ac`），drift **0** |
| 定向回归（O-123/124/125 三锁） | ✅ **20 passed** |
| `pre_deploy_smoke`（提交后复跑） | ✅ exit 0 |
| 全量 `pytest tests/unit` | ✅ 2371 passed / 3 skipped / EXIT=0（提交内容与已验证内容逐位相同） |
| 遗留（人工决定） | `scripts/ai_instruction_ledger.py` + 其 16 项测试 + `config/client_instruction_ledger.json` 为**并行会话未接线产物**，本轮未纳入提交 |
