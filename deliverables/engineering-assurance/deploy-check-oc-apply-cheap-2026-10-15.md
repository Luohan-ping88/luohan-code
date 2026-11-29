# OC 真实 apply 闭环「廉价门二」只读巡检报告

**日期**：2026-10-15
**工作流**：工作流 4（部署前检查 / Go-No-Go）+ 工作流 3（无事故，信息级分诊）
**参与成员**：Rex（SRE 工程师）；主理人 Zhen 编排与汇编

---

## 📌 TL;DR（执行摘要，3-5 行）

- 廉价门二档只读巡检 **rc=0、耗时 4.446s**，5 个学习执行器 **双门通过数 = 0、applied = 0**，`OC_APPLY_ENABLED=False`，台账 `logs/oc_promotion_ledger.jsonl` **未创建** —— 零变更纪律成立。
- 严重度分布：🔴严重 0 项 / 🟠高 0 项 / 🟡中 2 项（P1，均为既有已知缺口，非本轮引入）/ 🟢低 2 项（P2）。
- **安全面 Go、可审计面 Go**；真实 apply 放行 **No-Go（by design，双门通过数=0）**。
- 与上一轮差异：门二 n 290→295（+5）、p_perm 0.827→0.841（Δ=+0.014），**落在置换 MC 噪声带内（<2×sd=0.0174）**，机制可由「新增 5 对 diff 全为 0」确定性解释；**classification 全未变化**，仍为 `INCONCLUSIVE_LOW_POWER`。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过（安全面 + 可审计面双 Go） |
| 阻塞项数量 | 0 |
| 关键行动项 | 3 条（P1×2 + P2×1） |
| 建议下一步 | 维持零变更纪律；按 P1 接线真实门二锚（分锚 `calibrate_gate_null` 功率搜索同源）后再评估准入门 |

---

## ✅ 检查清单逐项打勾

| # | 检查项 | 结果 | 依据 |
|---|--------|------|------|
| 1 | `run_oc_apply.py --provider file --out logs/oc_apply_cheap` 执行成功 | ✅ | rc=0，real 4.446s |
| 2 | 未使用 `--apply` | ✅ | 命令行如实回显「本次 apply_enabled(实际) = False（--apply 只能叠加，不能绕过全局开关）」 |
| 3 | 未使用 `--force` 绕守卫 | ✅ | 命令行无 --force；本档为直接脚本（非 windowed）无需窗口守卫 |
| 4 | `OC_APPLY_ENABLED` 保持 False | ✅ | 脚本回显 + `src/core/observability/oc_control.py` 全局开关读取；env 未设置 ⇒ 默认 False |
| 5 | 5 执行器 `double_gate_passed` | ✅ 全 False | report.json 5/5 + bus apply_decision 5/5 |
| 6 | 5 执行器 `applied` | ✅ 全 False | report.json + bus（`all(applied==False)=True`） |
| 7 | 写回计数 | ✅ 0 | 脚本自报「实际写回(台账): 0」 |
| 8 | `logs/oc_promotion_ledger.jsonl` | ✅ 不存在 | `ls` → No such file；`find . -iname "*promotion*ledger*"` → 无 |
| 9 | 生产预测文件零改动 | ✅ | `find models config -newermt "07:00"` → 0；`find . -name "*_weights.json" -newermt "06:00"` → 0 |
| 10 | 可审计证据落盘 | ✅ | `oc_apply_report.json` + `oc_apply_bus.jsonl`（11 行），ts 07:17:38→07:17:43 与 mtime 一致 |

---

## 🔍 逐执行器结果（`logs/oc_apply_cheap/oc_apply_report.json`）

| 执行器 | double_gate_passed | applied | 门一 verdict | 门一 coverage | 门一 perm_p | 门二 verdict | 门二 p_perm | 门二 n / n_nonzero | classification(overall) |
|---|---|---|---|---|---|---|---|---|---|
| experience_replay | False | False | BELOW_GATE | 0.2965 | 0.98507 | **NO_DATA** | – | – / 0 | INCONCLUSIVE_LOW_POWER |
| regret | False | False | BELOW_GATE | 0.2965 | 0.98507 | BELOW_GATE | **0.84108** | **295 / 20** | INCONCLUSIVE_LOW_POWER |
| ensemble_weights | False | False | BELOW_GATE | 0.2965 | 0.98507 | BELOW_GATE | **0.84108** | **295 / 20** | INCONCLUSIVE_LOW_POWER |
| regime | False | False | BELOW_GATE | 0.2965 | 0.98507 | **NO_DATA** | – | – / 0 | INCONCLUSIVE_LOW_POWER |
| orientation_head | False | False | BELOW_GATE | 0.2965 | 0.98507 | **NO_DATA** | – | – / 0 | INCONCLUSIVE_LOW_POWER |

- 门一共通量：`n_periods=199`、`n_cells=10`、`flagged_hit_rate=0.69492`、`baseline=0.80`、`best_cell=qian(th=0.1566, n=59, adj_p=0.50488)`、`gate1_excess=-0.10508`、`fdr_edge=false`、`perm_passed=false`。
- 门一 MDE（闭式乐观下界）：`gate1_mde=0.1458`，`gate1_power_sufficient=false` → 分类 `INCONCLUSIVE_LOW_POWER`（低功效，非「无 edge」）。
- 门二 MDE（原始单位 `2.80σ/√n_nonzero`）：`gate2_mde≈0.623`、`sigma≈0.995`、`gate2_power_sufficient=false`。
- `regret` / `ensemble_weights` 门二方向：`paired_diff=+0.00678`（+1×11、−1×9、0×275；sum=+2）；门一 `/ 门二` 双 BELOW_GATE ⇒ 不写回。

---

## 🛡️ 安全风险

- **双重封死（fail-closed 正确）**：① `--apply` 默认关（且只能叠加，不能绕过全局开关）；② `OC_APPLY_ENABLED=False`；③ 写回守卫 `applied = passed and apply_enabled and not anti_conservative`；④ `_write_back_actuator` 仅追加台账、**绝不改生产预测**（代码级确认）。
- **实证零污染**：`models/`、`config/`、`logs/*_weights.json` 在巡检窗口均无改动；`logs/oc_promotion_ledger.jsonl` 自始不存在。
- 巡检窗口内其余被写文件（`logs/pl5_guard.log`、`logs/system.log`、recheck 产物）均属常驻 keep-alive / 日循环复检，**非 OC 脚本所为**，已在窗口排查中排除。

---

## 🧪 门二数值变化解读（与上一轮差异）

| 指标 | 上一轮（2026-10-14 15:22 廉价档） | 本轮（2026-10-15 07:17） | Δ |
|---|---|---|---|
| 门二 n（regret / ensemble_weights） | 290 | **295** | +5 |
| 门二 n_nonzero | 20 | 20 | 0 |
| 门二 p_perm | 0.827 | **0.841** | +0.014 |
| classification（overall，5 执行器） | INCONCLUSIVE_LOW_POWER ×5 | INCONCLUSIVE_LOW_POWER ×5 | **无变化** |
| 门一 coverage / perm_p | 0.2965 / 0.98507 | 0.2965 / 0.98507 | 无变化 |

**量化判据（Rex 独立复现门二链路，逐值复现 p_perm=0.841079460269865、n=295、nz=20、paired_diff=0.00678）：**

| 判据 | 数值 | 结论 |
|---|---|---|
| 蒙特卡洛噪声 sd（2000 seeds） | 0.00868（2sd = ±0.0174） | 判定带 |
| 解析 MC se = √(p(1−p)/n_perm) | 0.00818 | 与实测 sd 吻合 |
| 观测 Δp = 0.841 − 0.827 | **+0.014 = 1.6×sd** | **落在噪声带内（<2sd）** |
| 机制归因 | n 290→295（+5），新增 5 对**全为 0-diff** | 分母稀释均值 0.00690→0.00678 ⇒ p 机械性变大，方向自洽 |
| 效应量 z = mean/se_mean | 0.447（\|z\|<1） | 无可检出 edge，与 BELOW_GATE 自洽 |
| 2000 seeds 中 min p | 0.7916（**从不 <0.05**） | BELOW_GATE 非种子假象，稳健 |

**结论：属样本量自然增长 + 置换 MC 噪声叠加的抖动，无回归迹象。** 严格说 p 变大 = 候选优势未增强，在 H0 下正是统计量的正确表现。

> ⚠️ 基线数值来源：上一轮廉价档报告 `logs/oc_apply_cheap/oc_apply_report.json` 已被本轮运行覆盖，上表「上一轮」列取自项目记忆 `F:\PL5\.workbuddy\memory\MEMORY.md` 的记录值（p_perm=0.827 / n=290 / nz=20），非本轮原始 JSON 直读。

**输入数据核实（本轮现测）**：`data/archive/raw_model_scores.jsonl` 共 320 行 = **60 个不同期号**（2026212–2026274）+ **20 行重复**（2026217/2026230 各 10 行、2026265 为 15 行；15 组重复 `(period,position)` 且内容互不相同）。经 last-wins 去重后 **raw 有 60 期 × 5 位 = 300 对**；与 `_load_history`（7748 期）取交集后 **59 期 × 5 位 = 295 = 门二 n**，唯一被剔除期为 **2026274**（其开奖真值尚未进入 history）。

---

## 🚦 Go / No-Go 决策

| 面 | 判定 | 理由 |
|---|---|---|
| 安全面（是否可能污染生产预测） | **Go ✅** | 代码级守卫 + 全局开关 OFF + 实证「零文件改动 + 台账不存在」，闭环 fail-closed 正确 |
| 可审计面（是否留有可回溯证据） | **Go ✅** | report.json + bus.jsonl（11 行，5 条 apply_decision 全 applied=false，ts 与 mtime 一致）齐全，自报与实证一致 |
| 真实 apply 放行 | **No-Go（by design）** | 双门通过数 = 0，本就不得写回；符合红线 |

---

## 🔄 回滚方案

本轮为**只读巡检，零写入**，无需回滚。若后续启用真实 apply：回滚动作 = 删除/截断 `logs/oc_promotion_ledger.jsonl`（append-only 审计日志），生产预测不受影响；建议保留 ledger 全量作取证。

---

## ✅ 行动清单（按优先级排序）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | 接线**真实门二锚**（`calibrate_gate_null` 功率搜索同源，§5.4），消除「按权重重组命中差」代理统计量的偏差；接线前门二结论仅可表述为「该代理未检出 edge」，**不可**表述为「真实 edge 不存在」 | Rex + Archi | P1 | 下一迭代 |
| 2 | 修复 `data/archive/raw_model_scores.jsonl` **15 组重复且内容不一致** `(period,position)` 行的**顺序依赖**（当前 last-wins，结果依赖写入顺序）→ 显式去重规则（建议按 `ts` 取最新） | Cody | P1 | 下一周期前 |
| 3 | 登记并公示：`regret` 与 `ensemble_weights` 门二 **diff 向量逐位相同**（两套候选权重经 top-8 粗排序塌缩为同一 diff）⇒ 门二在这两执行器间**非独立证据**，解读时勿当两票 | Rex | P2 | 下次口径修订 |

---

## ⚠️ 待完善 / 已知局限

- **廉价门二为代理统计量**：`mde_source.gate2` 自标「设计目标锚为 calibrate_gate_null 功率搜索同源（§5.4），当前为折中实现，待接线」。故 p_perm 与 gate2_mde 均为折中估计，只能支撑「代理未检出 edge」的保守结论。
- **三个执行器门二结构性 NO_DATA**：`FileBackedEffectDataProvider._WEIGHT_FILES` 仅登记 `regret` 与 `ensemble_weights`；`experience_replay` / `regime` / `orientation_head` 的候选非「6 模型权重」形态（policy / 体制切换 / shadow `apply_weight=0`）⇒ 在**廉价路径**下其 `double_gate_passed` **结构性恒 False**（安全=真，但**功效=零**）。若未来确有真实 edge，本巡检**无法发现**，须走 `--provider prod` 锚。
- **门一为乐观下界**：门一 MDE 采用闭式 `2.80·√(p0(1−p0)/n_flagged)`，未计入 FDR/置换代价 ⇒ 真实 MDE 更大，`INCONCLUSIVE_LOW_POWER` 只会更保守，不会更激进。
- 上一轮廉价档原始 JSON 不可得（被覆盖），跨轮对比的基线来自项目记忆记录值。

---

## 📚 数据来源 & 成员产出索引

- **主理人（Zhen）执行**：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`（rc=0，4.446s）；读取 `logs/oc_apply_cheap/oc_apply_report.json`、`oc_apply_bus.jsonl`；`git status --porcelain`（161 项已改/未跟踪，本轮未新增 .py 改动）；输入数据行数/期号核对（`raw_model_scores.jsonl` = 320 行 / 60 期 / 15 组重复对）；`_load_raw_model_dists ∩ _load_history` 对齐核验（59 期 × 5 = 295）。
- **Rex（SRE 工程师）原始产出**：独立复核 5 执行器字段（逐值一致 5/5）、ledger 不存在、bus 11 行无写回事件、生产文件零改动；代码级确认写回守卫与 `_write_back_actuator` 行为；2000-seed 蒙特卡洛量化抖动（sd=0.00868）；SEV4 分诊；Go/No-Go 双 Go。
- **关键产物**：`logs/oc_apply_cheap/oc_apply_report.json`、`logs/oc_apply_cheap/oc_apply_bus.jsonl`（11 行）。

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
