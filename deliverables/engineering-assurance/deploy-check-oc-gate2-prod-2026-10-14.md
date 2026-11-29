# OC 门二重活（`--provider prod`）只读验证 · Go / No-Go 评估

**日期**：2026-10-14
**工作流**：工作流 4（部署前检查 / Go-No-Go）—— 泛化为「只读验证可信度 Go-No-Go」
**参与成员**：Rex（SRE 工程师，独立评估）；主理人 Zhen（工程督导）编排与汇编

---

## 📌 TL;DR（执行摘要）

- 窗口守卫在 15:03 **PROCEED**（安全窗内，非 DEFER）；重活 `run_oc_apply_windowed.py` 已完成，`rc=0`，**耗时 2681.7s（≈44.7 分钟）**。
- 5 个执行器双门全部未通过（`double_gate_passed=False`），**`applied` 恒为 0**，`oc_promotion_ledger.jsonl` **未创建** —— **安全属性（零生产变更）成立**。
- 但**本次重活作为「验证」不可信、不可复现**：`logs/oc_apply_prod/oc_apply_bus.jsonl` **未落盘**（运行期加载的是 15:03 的旧版脚本，无 `bus.flush()`）；且全程伴生病态慢 + 每期每位置预测异常回退均匀分布。该重活路径当前**不可审计**。
- 严重度分布：🔴严重 **0** 项 / 🟠高 **2** 项 / 🟡中 **3** 项 / 🟢低 **2** 项
- 阻塞 / 非阻塞：对「生产零变更」**非阻塞**；对「把门二重活当作可信验证/CI」**阻塞**。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟡 有条件通过（安全面通过；可审计面不通过） |
| 阻塞项数量 | 2（bus 产物缺失、重活弱可复现） |
| 关键行动项 | 4 条 |
| 建议下一步 | 常规验证改用已提交的「廉价门二」；重活仅在**带 `--max-seconds` 的子进程运行器**下运行，并显式落盘 bus |

---

## 🔍 检查清单逐项打勾

| # | 检查项 | 结果 | 证据 |
|---|--------|------|------|
| 1 | 窗口守卫决策 | ✅ PROCEED `reason=ok` | `windowed tee log:50` → `now=2026-10-14 15:03  in_heavy_block=False  pre_audit_lock=False  decision: PROCEED` |
| 2 | 未误用 `--force` | ✅ | 命令行仅默认参数；decision 为守卫原生判定 |
| 3 | `OC_APPLY_ENABLED` 保持 False | ✅ | tee log:56 `全局开关 OC_APPLY_ENABLED = False`；`oc_control.py:139` 常量 False |
| 4 | `applied` 恒为 0 | ✅ | tee log:6973 `实际写回(台账) : 0`；`✅ 零变更纪律校验通过`（`run_oc_apply.py` dry-run 断言） |
| 5 | `logs/oc_promotion_ledger.jsonl` 未创建 | ✅ | 文件系统实测不存在 |
| 6 | 请求的 bus 产物落盘 | ❌ **未创建** `logs/oc_apply_prod/oc_apply_bus.jsonl` | 目录内仅 `windowed_report_20261014_150331.json` |
| 7 | 耗时是否可接受 | ❌ 2681.7s（≈44.7min），含 **~22min 无输出静默** | `windowed_report_20261014_150331.json` → `elapsed_sec: 2681.7` |
| 8 | 运行期对生产资源的干扰 | 🟠 内存一度 80.1% | tee log `[WARNING] 内存使用率超过阈值: 80.1% > 80.0%` |

---

## 🔐 安全风险（安全面结论）

- **无生产预测变更**：`applied=0` + dry-run 断言通过 + 台账未创建 → 用户硬约束（禁 `--apply`、禁 `--force`、`OC_APPLY_ENABLED=False`）**全部满足**。
- 🟠 但重活运行器 v1 **无硬上限**，在 7907MB 单机上跑满 44.7min；若与生产日循环/训练/其它重活并发，将争抢内存与 CPU（运行期已触及 80% 内存阈值）。

---

## 📊 5 执行器结果

### A. 本次重活运行（权威口径，来自 stdout 摘要）

| 执行器 | double_gate_passed | apply_enabled | applied | 行号(tee log) |
|--------|--------------------|---------------|---------|----------------|
| experience_replay | False | False | False | 59 |
| regret | False | False | False | 4285 |
| ensemble_weights | False | False | False | 6967 |
| regime | False | False | False | 6968 |
| orientation_head | False | False | False | 6969 |

汇总：`学习执行器总数=5  双门通过数=0  实际写回(台账)=0  全局开关=False`。
> `experience_replay` 于 15:04 立即判定、`regret` 直到 ~15:2x 才输出（行 4285）、`ensemble_weights` 行 6967 —— 中间即 LightGBM 重训刷屏 + 预测异常洪流（见根因）。

### B. 请求的 `classification / n_nonzero / signal_gate / admission_gate` 详情

⚠️ **本重活运行未落盘 bus，故其 gate1/gate2 的 classification/n_nonzero/verdict 无法取得**。
下表来自 **并行 cheap 运行**（15:22 写入 `logs/oc_apply_cheap/oc_apply_report.json`，非本次重活），**仅作近似参考**：

| 执行器 | signal_gate verdict | fdr_edge / perm_passed | admission_gate verdict | gate1_mde | n_nonzero | classification(overall) |
|--------|--------------------|------------------------|------------------------|-----------|-----------|--------------------------|
| experience_replay | BELOW_GATE | false / false | **NO_DATA** | 0.1458 | 0 | INCONCLUSIVE_LOW_POWER |
| regret | BELOW_GATE | false / false | BELOW_GATE (p_perm≈0.828, n=290) | 0.1458 | 20 | INCONCLUSIVE_LOW_POWER |
| ensemble_weights | BELOW_GATE | false / false | BELOW_GATE (p_perm≈0.828, n=290) | 0.1458 | 20 | INCONCLUSIVE_LOW_POWER |
| regime | BELOW_GATE | false / false | **NO_DATA** | 0.1458 | 0 | INCONCLUSIVE_LOW_POWER |
| orientation_head | BELOW_GATE | false / false | **NO_DATA** | 0.1458 | 0 | INCONCLUSIVE_LOW_POWER |

- 共同点：coverage≈0.298、n_periods=198、n_flagged=59、gate1_mde≈0.1458、SEA 预注册=0.02。
- 三态解读：`gate2_mde(0.623) > SEA(0.02)` 或 `NO_DATA` → 一律 **INCONCLUSIVE_LOW_POWER**（功效不足，**不是** NO_ACTIONABLE_EDGE）。与零分布一致：无可用 edge，但也未达「无 edge」的判别力。
- `regret / ensemble_weights` 的 gate2 有数据（`n_nonzero=20`），其余三者为 `NO_DATA`（因 `oc_effect_data.py` `_WEIGHT_FILES` 仅登记这两个执行器的候选权重）。

---

## 🚦 Go / No-Go 决策

**No-Go —— 仅针对「以本次门二重活输出作为可信、可复现的验证产物」。**

- 依据：请求的核心证据 `oc_apply_prod/oc_apply_bus.jsonl` **根本未生成**；运行路径在异常洪流下靠均匀回退产出退化配对差，且无硬上限跑到 44.7min。该路径**不能**作为门二可信证据。
- 对「**本次动作是否安全（零生产变更）**」：**Go（安全面通过）**。

---

## 🧩 根因 5 Why

### 链一：bus 产物未落盘
1. 为何没有 `oc_apply_prod/oc_apply_bus.jsonl`？→ 本次运行进程从未调用 `OcBus.flush()`。
2. 为何没调用 flush？→ 15:03:39 加载的 `scripts/run_oc_apply.py` 是**旧版**：OcBus 只在内存缓冲，脚本无 flush、也不写 `oc_apply_report.json`。
3. 为何加载旧版？→ 进程 15:03:30 启动，`importlib.exec_module` 在启动瞬间快照了当时磁盘上的脚本。
4. 为何磁盘上是旧版？→ `run_oc_apply.py` 的 flush/报告改造发生在 **15:22:10**（commit `67ba7b1` 15:24:53 之前），**晚于**本次启动。
5. 根因：**长生命周期进程 + 运行期修改并在途替换脚本** → 运行体与磁盘版本不一致，产物契约失效。（同类：`run_oc_apply_windowed.py` 15:08:36 被改成子进程+上限，同样对在跑进程无效。）

### 链二：病态慢 + 预测异常
1. 为何耗时 44.7min、且 15:25 后静默 ~22min？→ 门二对每个执行器逐期逐位置调用预测器做 held-out 配对回测。
2. 为何调用极慢？→ 每个位置预测抛异常并 `logger.exception(..., exc_info=True)` 打完整堆栈，接着走均匀回退，且段落内穿插 LightGBM 重训（`No further splits` 刷屏）。
3. 为何预测抛异常？→ `[EnhancedPredictor] 位置 {pos} 预测异常: float() argument must be a string or a real number, not 'dict'` —— 有 `dict` 被当作 float 传入（`src/core/models/enhanced_predictor.py:3201-3215`）。
4. 为何坏值沿用到门二？→ `except` 分支**吞掉异常并回退均匀分布**（`probabilities=[0.1]*top_k`, `fallback=True`, `contract_failure=True`），门二据此算配对差。
5. 根因：门二重活调用的预测入参与预测器签名不匹配（dict vs float）→ 每格退化 → 配对差趋 0（`n_nonzero` 失真/偏小）→ **结果既慢又无判别价值**。

---

## ⚠️ 运维风险清单（按严重度）

| 级别 | 风险 | 说明 |
|------|------|------|
| 🟠高 | 验证不可审计 | 重活未落盘 bus，关键分辨率数据无从复核（本次已被迫借用 cheap 运行数据） |
| 🟠高 | 重活弱可复现 + 退化输出 | 预测异常回退使 gate2 配对差退化；即便落盘也不可信 |
| 🟡中 | 资源占用 | 7907MB 单机上 44.7min 重活、内存一度 80%；无上限（v1） |
| 🟡中 | 并发改动时序风险 | 运行期改了 windowed/run_oc_apply 两脚本并提交，在跑进程用旧码 → 版本漂移 |
| 🟡中 | 产物契约不一致 | 报告 schema 随版本变化（旧含 `test_window`，新含 `status/max_seconds/tail`） |
| 🟢低 | 日志噪声 | LightGBM 告警与堆栈洪流淹没关键信息 |
| 🟢低 | 静默窗口 | 22min 无输出易被误判为挂死 |

---

## ✅ 行动清单（按优先级排序）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | 常规验证改用**已提交的「廉价门二」**（`raw_model_scores` 重组、零拟合、秒级），重活仅作低频抽查 | Rex / 开发者 | P0 | 下一周期前 |
| 2 | 重活一律走**子进程 + `--max-seconds`**（当前 v2 默认 600s）并**显式落盘 bus**；确认产物 schema 稳定 | 开发者 | P0 | 本周 |
| 3 | 定位门二调用中 `dict` 误传为 float 的入参（`src/core/models/enhanced_predictor.py:3201-3215` 上游调用点），修根因而非依赖均匀回退 | Cody / 开发者 | P1 | 本周 |
| 4 | 长运行进程与在途改码隔离：重活启动前锁定脚本版本（或复制造型），并在 windowed_report 记录所用脚本 md5 | 开发者 | P2 | 两周内 |

---

## 🔄 回滚方案

- 本次验证为**纯只读**：`applied=0`、台账未创建、无任何生产预测/权重写入 → **无需回滚**。
- 如后续启用真实 apply：`logs/oc_promotion_ledger.jsonl` 为可回滚审计台账，按行删除即可撤销（但仍不直接改生产预测）。

---

## ⚠️ 待完善 / 已知局限

- **本次重活运行的 gate1/gate2 明细（classification/n_nonzero/verdict）无法取得**（bus 未落盘）；报告 B 表数据源自**并行 cheap 运行**，属近似参考，**不等价于**重活结果。
- cheap 门二的 `p_perm` 用原始单位、双门 α 口径（constants vs signal_gate 双源）未在本次范围内复核。
- 未执行任何复现实验（遵守只读约束）；"dict 误传" 的确切上游调用点尚待第 3 条行动项定位。

---

## 📚 数据来源 & 成员产出索引

- Rex（SRE 工程师）：独立运维 Go/No-Go 评估（SEV=SEV4 非事故 / SEV3 工具链缺陷；No-Go；核验清单；两条 5 Why；风险与行动项）。
- 主理人 Zhen（工程督导）：执行采集与汇编；trust-but-verify 纠正——本次运行实为**无上限的 v1**（报告 schema 含 `test_window`、缺 `status/max_seconds/tail`），600s 上限仅在 15:08 之后的 v2 生效。
- 证据文件：
  - `logs/oc_apply_prod/windowed_report_20261014_150331.json`（rc=0, elapsed=2681.7s）
  - `/tmp/oc_windowed_run.log`（守卫 decision、5 执行器结果、零变更校验）
  - `logs/oc_apply_cheap/oc_apply_report.json` + `oc_apply_bus.jsonl`（并行 cheap 运行，15:22）
  - `src/core/observability/oc_control.py`（`_classify`/`_gate2_mde_raw`/`apply_promotion`/`OC_APPLY_ENABLED=False` @139）
  - `src/core/observability/oc_effect_data.py`（`_WEIGHT_FILES` 仅 regret/ensemble_weights）
  - `src/core/observability/oc_window_guard.py`（重活禁止窗 [22:30, 07:00)）
  - `src/core/models/enhanced_predictor.py:3201-3215`（预测异常 → 均匀回退）
  - git：`67ba7b1`(15:24:53) / `3a1586d`(15:08:36) / `1c6edd6`(14:53:50) / `8c293ff`(14:44:09)

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
