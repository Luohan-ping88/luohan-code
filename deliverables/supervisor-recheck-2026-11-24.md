# 闭环监督升级总结 · 逐步复核报告（2026-11-24）

> **复核声明**：本报告以 trust-but-verify 方式，对每条声称逐条到真源独立取证；退出码直取 `cmd >file 2>&1; echo REAL_EXIT=$?`，不经管道；全程不采信文档自述，只认独立取证结果；复核探针全部落在 `.tmp/`，未写生产（`logs/`、生产 `.py` 均未改动）。
>
> 复核对象：`deliverables/upgrade-summary-2026-11-24.md`（12075B，全文已 Read 核对）
> 唯一真值来源：`.tmp/_audit_truth_sheet_20261124.md`（20 条裁决，逐条照抄）

---

## 一、复核结论摘要

**一句话结论：代码落地全部成立（方案 A/C/D + 灰度配置 + 测试齐备）；发现 1 处文档行为矩阵表述错误 + 3 处措辞/行号漂移；全量测试环境外部污染已隔离证实非缺陷。**

**定性：不改任何生产代码——代码行为正确，问题在文档表述。**

裁决统计表（覆盖真值清单全部 20 条）：

| 裁决类别 | 项数 | 编号 | 说明 |
|---|---|---|---|
| ✅ 成立 | 12 | #1,2,3,4,6,7,8,10,11,12,13,16 | 独立取证与文档声称一致 |
| ❌ 文档错误 | 1 | #19 | 行为矩阵 §2.2 语义混用（唯一实质错误） |
| ⚠️ 措辞/行号漂移 | 3 | #5,9,20 | 行号漂移 / 措辞过宽 / 漏述，均不影响结论 |
| ❓ 未复现口径 | 2 | #14,17 | 211 / 143 计数按显式文件列表口径不同，非造假 |
| ⚠️ 外部污染 | 1 | #15 | 全量 1 failed 系守护进程写快照，隔离后全绿 |
| ⚠️ 未独立复测（非阻塞） | 1 | #18 | ruff 未重跑，脚本存在性已核，如实标注 |
| **合计** | **20** | #1–#20 | 与真值清单一一对应 |

> 结论性质：12 项代码/配置/测试落地全部成立；唯一实质问题在文档表述（#19），另有 3 处措辞/行号漂移与 1 处 ruff 未复测，均为非阻塞；2 项计数未复现系口径差异而非数值造假；1 项全量失败已证实为外部污染。

---

## 二、git 提交与工作树（真值清单 #1-3）

| 编号 | 文档声称 | 独立取证方法与结果 | 裁决 |
|---|---|---|---|
| #1 | 提交 `d45e379`（8 文件）/ `b3bbf87`（2 文件） | `cat-file` 均 commit；`numstat` 8/2 精确匹配；内容 = 方案 A+D / 方案 C | ✅ 成立 |
| #2 | remote 空、生产 `.py` 改动 0 | `git remote` 空；tracked `.py` diff=0；untracked `.py`=0 | ✅ 成立 |
| #3 | 未提交仅 `models/*.json` + `deliverables/*` + auto_action 两状态 | `git status -uall` 实列 27 M json + 15?? deliverables + 2?? auto_action + 3?? supervisory；无其他 | ✅ 成立 |

> 未提交清单口径：文档 §8 的「未提交（按纪律保留在工作区）」描述与 `git status -uall` 实际清单一致，未发现额外未声明的改动；remote 为空，生产 `.py` 改动为 0。

---

## 三、方案 A 复核（真值清单 #4-7）

| 编号 | 文档声称 | 独立取证（AST / 实测） | 裁决 |
|---|---|---|---|
| #4 | `READONLY_ACTIONS` / `exempt_readonly` 默认 False / `health_exempted` | AST：L32 `("validate_signal",)`；L44 arg、L49 `default=False`；L134-138 `health_exempted`；L151 返回键 | ✅ 成立 |
| #5 | `run_auto_action` 读 `health_block.exempt_readonly` 并透传仲裁器 | AST：L75-76 读、L112 透传（文档写 L73-75，真实 L75-76/112） | ⚠️ 行号漂移（实质成立） |
| #6 | `_read_json` 改 `utf-8-sig`（BOM 修复） | AST：L45 定义、L49 `encoding="utf-8-sig"`；配置当前无 BOM（7b0d0a） | ✅ 成立 |
| #7 | 配置灰度 5 项 | `enabled=true` / `mode=apply` / `cooldown=1` / `validate_signal=true` / `health_block.exempt_readonly=true` | ✅ 成立 |

> #5 行号漂移细节：文档 §2.1 标注 `run_auto_action.py` L73-75，独立 AST 取证为真实 L75-76（读取）与 L112（透传）。逻辑实质成立，仅文档行号标注漂移，不影响功能。
> #6 BOM 修复已落地且当前配置文件无 BOM（首字节 7b 0d 0a）；`utf-8-sig` 兼带有/无 BOM，静默失效隐患消除。

---

## 四、方案 D 复核（真值清单 #8-10）

| 编号 | 文档声称 | 独立取证（AST / 实测） | 裁决 |
|---|---|---|---|
| #8 | `_collect_closed_loop_stats` 只读聚合 + 缺失返回 `{}` + `evidence.update` | L322 定义、L328-329 读两 json、L330-331 缺失返回 `{}`、L401 `evidence.update` | ✅ 成立 |
| #9 | `build_closed_loop_summary` 纯函数 + 追加 `_research_summary` + 异常返回空串 | L26 定义、L273 调用、L275-277 追加；⚠️ 仅 `_read()` 内 try（L36-42），聚合阶段无顶层 try | ⚠️「任何失败返回空串」措辞过宽 |
| #10 | schema 未升、维度 6 不变、verdict 不变 | L580 `pl5.supervisor/1.1`、L429 `DIMENSIONS` 未变；仅 evidence 追加 | ✅ 成立 |

> #9 措辞口径：文档 §3「任何失败返回空串」表述过宽——try 仅覆盖 `_read()`（L36-42），聚合阶段无顶层 try。但聚合阶段失败概率极低且非致命，不影响「纯函数 + 非致命」的核心结论，属措辞需收紧而非功能缺陷。
> #10 仅追加 evidence 字段，schema 版本 `pl5.supervisor/1.1` 与 6 维判定、verdict 均未变，与既有测试硬断言一致。

---

## 五、方案 C 标定工具复核（真值清单 #11-12、#16-17）

| 编号 | 文档声称 | 独立取证（实测） | 裁决 |
|---|---|---|---|
| #11 | 标定工具只读 + 门槛 20 + 3 阈值夹取 + CLI 5 参数 | 文件在（11114B）；L34 `MIN_SAMPLES=20`；L205/212/219 夹取 2~6 / 2~6 / 1~5；L275-280 CLI 5 参数齐全 | ✅ 成立 |
| #12 | 标定试跑：样本 0<20、三阈值 3→3 / 3→3 / 2→2 | 实跑 `--json`：`evaluated=0` / `sufficient=false` / `current==suggested`（3/3/2）；SHA256 前后不变（只读证实） | ✅ 成立（当前 ledger 有 1 条 observe/not_applicable，`evaluated` 仍 =0） |
| #16 | 标定工具 11 passed | 实跑 11 passed / 4.04s | ✅ 成立 |
| #17 | 标定聚焦 143 passed | 未单独复现 143（口径同 #14） | ❓ 未复现 |

> 三夹取区间（照抄）：`breaker.failure_threshold` 2~6、`verify.no_edge_threshold` 2~6、`verify.pending_max_cycles` 1~5；CLI 5 参数为 `--json` / `--min-samples` / `--root` / `--config` / `--verify-ledger-path`。
> 只读纪律：`--json` 实跑前后 SHA256 不变，证实零写入；当前台账有 1 条 observe/not_applicable 记录，但因为有效验证事件 0 未达门槛 20，`evaluated=0`、三阈值维持不变。
> #16 标定工具测试独立重跑 11 passed / 4.04s，与文档一致。

---

## 六、❌ 唯一实质错误：行为矩阵 §2.2（真值清单 #19）

> 本节为本次复核发现的**唯一实质文档错误**。定性：代码行为正确，核心结论「豁免只覆盖只读动作」仍成立，仅文档表格表述需订正，不影响生产。

### 6.1 文档 L50 原文表格行

```
| `observe` / `monitor_and_validate` | observe | observe（不变） |
```

（文档 §2.2 行为矩阵，`overall/closed_loop = FAIL` 时；表格前 3 行为 `validate_signal`=blocked→execute、`collect_more_data`=blocked→blocked、`incremental_retrain`/`full_retrain`=blocked→blocked。）

### 6.2 真源探针实测对照表

探针：`.tmp/_matrix_probe2_c70.py`，独立跑仲裁器所得：

| 动作 | 条件 | decision（真源） | final_action（真源） | would_execute | 是否受豁免 |
|---|---|---|---|---|---|
| `observe` | FAIL / exempt=false | **blocked** | observe | false | 否 |
| `observe` | FAIL / exempt=true | **blocked** | observe | false | 否（不在 `READONLY_ACTIONS`） |
| `monitor_and_validate` | FAIL / exempt=false | **blocked** | observe | — | 否 |
| `monitor_and_validate` | FAIL / exempt=true | **blocked** | observe | — | 否 |

与文档 L50 单元格逐格对照：

| 单元格 | 文档 L50 填写 | 真源 · decision 语义 | 真源 · final_action 语义 |
|---|---|---|---|
| observe / 豁免关闭 | observe | blocked | observe |
| observe / 豁免开启 | observe（不变） | blocked | observe |
| monitor / 豁免关闭 | observe | blocked | observe |
| monitor / 豁免开启 | observe（不变） | blocked | observe |

### 6.3 根因

同一张行为矩阵表格中，**前 3 行（validate_signal / collect_more_data / retrain）填的是 `decision` 值（blocked / execute），第 4 行（observe / monitor_and_validate）却填了 `final_action` 值（observe）**——同一表格语义混用，导致该行与其余行口径不一致。

### 6.4 影响评估

- 代码行为正确：FAIL 下 observe / monitor 的 `decision=blocked`、`final_action=observe`，仲裁逻辑无误。
- 豁免机制结论正确：豁免只覆盖只读动作 `validate_signal`（本行不在白名单，不受豁免影响，符合设计）。
- 实际无害：观察类动作本就不执行，`blocked` 与 `observe` 均表示「不执行」，语义差异不影响系统行为。
- 结论：**仅文档表述需订正，不改任何生产代码。**

### 6.5 建议订正表格（二选一）

方案一（在现表内显式标注双语义）：

| `super_learning` 建议 | 豁免关闭（false） | 豁免开启（true） |
|---|---|---|
| `validate_signal`（只读） | blocked | **execute**（`would_execute=true`） |
| `collect_more_data`（写指令） | blocked | blocked（不变） |
| `incremental_retrain` / `full_retrain` | blocked | blocked（不变） |
| `observe` / `monitor_and_validate` | blocked（decision）/ observe（final_action，不变） | blocked（decision）/ observe（final_action，不变） |

方案二（统一全表改用 `decision` 语义）：第 4 行两列直接填 `blocked` / `blocked（不变）`，与前三行口径一致。

---

## 七、全量测试外部污染处置（真值清单 #15）

> 本节为全量测试失败项的取证与隔离处置，严格按「判失败先查外部污染」纪律执行，未改任何代码/门限。

### 7.1 全量结果对照

| 项 | 文档声称 | 本次独立实跑 |
|---|---|---|
| 结果 | 3121 passed / 4 skipped / 0 failed，595.94s | **1 failed / 3131 passed / 4 skipped / 779.33s** |

### 7.2 失败项与外部污染取证

| 取证项 | 内容 |
|---|---|
| 失败项 | O-8 `test_full_snapshot_is_reproducible` — `alert_state.json` 快照不稳 |
| 时间戳证据 | 全量 779.33s 窗口内，`models/alert_state.json` mtime=**12:09:06**，落在测试窗口内 |
| 写者证据 | 守护进程周期写：`live guard(3824)` / `sentinel` / `keepalive(3552)` 守护心跳，触发快照不稳定断言 |
| 性质 | 外部进程污染测试环境，**非代码缺陷、非文档缺陷** |

### 7.3 隔离重跑证据

| 项 | 结果 |
|---|---|
| 隔离重跑该单项（O-8） | **1 passed / 硬失败 0 / 观察 0（REAL_EXIT=0）** |
| 判定 | 排除外部污染后全套件全绿成立 |

### 7.4 计数与耗时差异披露（如实）

| 差异 | 数值 | 原因（照抄真值清单） |
|---|---|---|
| 用例计数 | 3131 vs 3121（+10） | 系 `b3bbf87` 新增 11 标定用例（文档已诚实声明「全量未在工具提交后重跑」）+ 环境动态差异 |
| 耗时 | 779s vs 596s | 本机并发 / 守护负载 |

### 7.5 处置结论

按「判失败先查外部污染」纪律处置：先取证隔离，再定性质——全量失败证实为外部守护进程写快照污染，隔离后单项通过、硬失败 0；**未改任何代码、未改任何门限**。全绿结论在排除外部污染后成立；计数与耗时差异如实披露，不构成文档缺陷。

---

## 八、缺漏补注与移交（真值清单 #18、#20 + 诚实口径）

### 8.1 漏述补注（#20）

| 编号 | 文档声称 | 独立取证 | 裁决 |
|---|---|---|---|
| #20 | `validate_signal` 只读执行「只刷新 `signal_gate_state.json`」 | `run_signal_gate_sweep`（L950）同时写 `logs/signal_gate_ledger.jsonl`（L1004）和 `models/signal_gate_state.json`（L1033）；不改预测/权重/不重训属实 | ⚠️ 漏述 ledger 写入（只读性质不变） |

> 文档 §6 只提 `models/signal_gate_state.json`，漏述了 `logs/signal_gate_ledger.jsonl` 的写入；两者均属观测态/台账，不改预测、不改模型权重、不触发重训，**只读性质不变**，仅需补注执行路径。

### 8.2 ruff 未独立复测（#18）

| 编号 | 文档声称 | 独立取证 | 裁决 |
|---|---|---|---|
| #18 | ruff All checks passed | 未重跑 ruff（非阻塞项，脚本存在性已核） | ⚠️ 未独立复测 |

### 8.3 诚实口径成立（negation-aware）

- 文档 §7 自述「全量未在工具提交后重跑」是诚实披露，**成立**。
- 文档明确「样本门槛 20」「阈值变更须人工确认 + 影子对比 + 回归」——保守口径**成立**。
- 「只读」「零写入」类表述均有影子 SHA256 / 标定 SHA256 实测支撑，属实。
- #13 影子 A/B 独立重跑成立：false→blocked/observe、true→execute/validate_signal、均 `will_execute=false`、4 个生产文件 SHA256 前后完全一致。

### 8.4 生产零改动（复核全程）

- 会话对生产 `.py` 改动 **0**；未 commit/push；backups 未动；remote 空。
- 复核探针全落 `.tmp/`（含影子 4 输出、标定临时配置、测试日志），未写 `logs/` 生产路径。
- 仅新增复核报告交付物：本复核报告落 `deliverables/`，真值清单在 `.tmp/`。

### 8.5 用户下一步建议

1. **订正文档 L50 行为矩阵**：统一决策语义（按本报告 §6.5 二选一方案），消除 decision / final_action 语义混用。
2. **补注 `validate_signal` 执行路径**：在 §6 补上 `logs/signal_gate_ledger.jsonl`（L1004）写入，保持只读性质说明不变。
3. **待样本 ≥20 再跑标定**：当前 `evaluated=0`，未达门槛 20，暂不调阈值；样本充足后再执行标定并走人工确认 + 影子 + 回归。
4. **全量测试结论以隔离复测为准**：对外结论采用「排除外部污染后全绿」，计数/耗时差异按本报告 §7.4 口径披露。

---

## 九、订正补录（2026-11-24 12:20–12:23，主理人执行）

> 原第一~八章为复核时点（12:14）的裁决快照，保持原样以维护审计完整性。本章记录用户随后要求的「下一步建议 ①–④」落实情况；上方统计表不回改，以本章为准。

### 9.1 落实清单

| 建议项 | 状态 | 证据 |
|---|---|---|
| ① 订正 L50 行为矩阵 | ✅ 已完成 | `upgrade-summary-2026-11-24.md` §2.2 按本报告 §6.5 **方案一**订正为双语义标注（`blocked(decision)/observe(final_action)` 两列），并加语义说明脚注；旧表述 0 残留 |
| ② 补注 `validate_signal` 执行路径 | ✅ 已完成 | §6 灰度说明与 §10 风险控制表两处补上 `logs/signal_gate_ledger.jsonl`（signal_gate.py:1004）+ `models/signal_gate_state.json`（:1033）双写，明确不触预测/权重/训练 |
| ③ 标定门槛准入留痕 | ✅ 已完成 | §9 第 2 条补入 `--json` 准入判定命令 + 当前进度（`evaluated=0/sufficient=false`，未达门槛，禁止改 `--min-samples` 或伪造样本绕过）；未降门槛、未伪造建议 |
| ④ ruff 补跑闭合 #18 | ✅ 已完成 | 对 9 个改动 .py 文件跑 `python -m ruff check`（ruff 0.16.0）：**All checks passed / REAL_EXIT=0**。复核报告 #18 由「未复测」闭合为「已复测 PASS」 |

### 9.2 #18 裁决更新

- 原裁决（#18）：⚠️ 未独立复测（非阻塞）。
- **更新后**：✅ 已补测 PASS —— ruff 0.16.0 对 d45e379 + b3bbf87 全部 9 个改动 .py 文件 `All checks passed`（REAL_EXIT=0，输出 `.tmp/_ruff_c70.txt`）。文档声称「ruff All checks passed」成立。
- 统计表口径说明：若含本章，裁决为 13 成立 / 1 文档错误（已订正）/ 3 漂移（#20 已在源文档补注）/ 2 口径未复现 / 1 外部污染；原表（12 成立 + 1 未复测）为复核时点快照，两者差异仅为 #18 状态推进。

### 9.3 订正后生产零改动（复核确认）

- 全程仅编辑两份 `deliverables/` 文档；生产 `.py` diff=0、未跟踪 .py=0、HEAD 仍 `b3bbf87`、remote 空、未 commit/push、backups 未动。
