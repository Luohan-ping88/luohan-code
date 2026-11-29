# OC 真实 apply 闭环巡检（廉价门二档 · 只读）— 部署前检查 Go/No-Go

**日期**：2026-10-16
**工作流**：工作流 4（部署前检查 / Go-No-Go）
**参与成员**：Rex（SRE 工程师）、Cody（代码审查师）
**巡检时刻**：2026-10-16 07:11:29（本机本地时间，非交易窗）
**执行命令**：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`（rc=0，未加 `--apply` / `--force`）

---

## 📌 TL;DR（执行摘要）

- **整体结论**：本轮为 **by-design 的 dry-run 巡检**——5 个学习执行器**双门通过 0、写回 0、台账未创建**，生产预测零变更。安全面 Go。
- **严重度分布**：🔴严重 0 项 / 🟠高 0 项 / 🟡中 2 项 / 🟢低 1 项（均为「已知局限」性质，非本轮引入）。
- **阻塞 / 非阻塞**：**非阻塞**。真实 apply 路径 No-Go **属设计预期**（双门未过），不是缺陷。
- **本轮关键差异**：**门二 n 295→300、p_perm 0.841→0.832（噪声带内）**；但**门一统计量发生实质位移**（coverage 0.2965→0.4、perm_p 0.985→0.348、best_cell qian→wan）——分类结论**未变**，仍全部 `INCONCLUSIVE_LOW_POWER`。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 **安全面通过** / ⚪ **真实 apply 不可用（by design）** |
| 阻塞项数量 | **0** |
| 关键行动项 | 3 条（均为观察项，无 P0 强制项） |
| 建议下一步 | 维持本自动化跑廉价门二；O-78 工作树漂移须人工处置（**本报告不得自动 commit**） |
| SEV 评级 | **SEV-4**（无用户影响、无生产变更，例行只读验证） |

---

## ✅ 检查清单逐项打勾（工作流 4 正文）

| # | 检查项 | 期望 | 实测 | 判定 | 证据 |
|---|--------|------|------|------|------|
| 1 | 全局开关 `OC_APPLY_ENABLED` | False | **False** | ✅ | `src/core/observability/oc_control.py:140`（代码级硬编码 False）；脚本 stdout `全局开关 OC_APPLY_ENABLED = False` |
| 2 | 未使用 `--apply` | 是 | **是** | ✅ | 命令原文无 `--apply`；`apply_enabled(实际) = False` |
| 3 | 未使用 `--force` | 是 | **是** | ✅ | 本脚本**根本不存在 `--force` 参数**（`scripts/run_oc_apply.py:67-80` argparse 全量参数清单已核） |
| 4 | 5 执行器双门通过数 | 0 | **0** | ✅ | `双门通过数 : 0`；report.json 5 键 `double_gate_passed=false` |
| 5 | 实际写回（台账） | 0 | **0** | ✅ | `实际写回(台账) : 0`；脚本内断言 `assert applied_count == 0`（`:159`）通过 |
| 6 | `logs/oc_promotion_ledger.jsonl` 未创建 | 未创建 | **不存在** | ✅ | `ls` 报 NOT CREATED（运行前 + 运行后两次） |
| 7 | 生产预测文件零漂移 | 无变化 | **无变化** | ✅ | `models/observability_center_state.json` md5 运行前后 = `75c6b85a58cfbd3c689f6cbb85df60a0`；`models/strategy_combo_weights.json` mtime 恒为 2026-10-16 01:06 |
| 8 | 巡检脚本自身未被改动 | 无变化 | **无变化** | ✅ | `scripts/run_oc_apply.py` md5 运行前后 = `fceb5da94beeb5727e020a083333b3a4` |
| 9 | 工作树改动未被本轮引入 | 计数不变 | **158 → 158** | ✅ | `git status --porcelain | wc -l` 运行前后恒 158 |
| 10 | 可审计痕迹落盘 | 落盘 | **落盘** | ✅ | `logs/oc_apply_cheap/oc_apply_report.json` + `oc_apply_bus.jsonl` 均 07:11:29 重写（5 条 `apply_decision` 事件） |

---

## 🔍 逐执行器读数（来自 `logs/oc_apply_cheap/oc_apply_report.json`）

| 执行器 | double_gate_passed | applied | 门一 verdict | 门一 coverage | 门一 perm_p | 门二 verdict | 门二 p_perm | 门二 n / n_nonzero | classification(overall) |
|--------|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| experience_replay | False | False | BELOW_GATE | 0.4 | 0.34826 | **NO_DATA** | – | – / 0 | INCONCLUSIVE_LOW_POWER |
| regret | False | False | BELOW_GATE | 0.4 | 0.34826 | BELOW_GATE | **0.832084** | **300 / 20** | INCONCLUSIVE_LOW_POWER |
| ensemble_weights | False | False | BELOW_GATE | 0.4 | 0.34826 | BELOW_GATE | **0.832084** | **300 / 20** | INCONCLUSIVE_LOW_POWER |
| regime | False | False | BELOW_GATE | 0.4 | 0.34826 | **NO_DATA** | – | – / 0 | INCONCLUSIVE_LOW_POWER |
| orientation_head | False | False | BELOW_GATE | 0.4 | 0.34826 | **NO_DATA** | – | – / 0 | INCONCLUSIVE_LOW_POWER |

**门一共通量**（5 执行器共用同一 `build_historical_pairs()` 评测）：`n_periods=200`、`n_cells=10`、`flagged_hit_rate=0.7625`、`baseline=0.80`、`best_cell=wan(th=0.1511, n=80, adj_p=0.6996)`、`gate1_excess=-0.0375`、`fdr_edge=false`、`perm_passed=false`、`n_flagged=80`、`gate1_mde=0.12522` → `INCONCLUSIVE_LOW_POWER`。

**门二（regret / ensemble_weights）**：`n=300`、`n_perm=2000`、`n_nonzero=20`、`paired_diff=+0.0066667`、`sigma=0.994987`、`gate2_mde=0.622961`、`gate2_power_sufficient=false`。
`experience_replay` / `regime` / `orientation_head` 门二结构性 `NO_DATA`：`FileBackedEffectDataProvider._WEIGHT_FILES`（`src/core/observability/oc_effect_data.py:81-84`）仅登记 `regret` 与 `ensemble_weights` ⇒ 廉价路径下其 `double_gate_passed` **结构性恒 False**（安全=真，**功效=零**）。

---

## 🔐 安全风险（Rex + Cody 会签）

| 严重度 | 项 | 结论 |
|--------|----|------|
| 🟡 中 | **HEAD 版 CLI 是结构性后门（已由工作树修复，但未提交）** | 已提交版 `scripts/run_oc_apply.py`（HEAD `a7f2abb`）把 `apply_enabled=args.apply` **直接传参**，与自报文案矛盾、构成 CLI 静默后门；**工作树版本**（本次实际运行，md5 `fceb5da4`）新增 `resolve_apply_enabled()` 取与闸门（`:44-52`），已堵死。**但该修复尚未 commit** ⇒ 校验到的是「工作树属性」而非「仓库属性」。 |
| 🟡 中 | **门二为代理统计量，功效受限** | `mde_source.gate2` 自标「设计目标锚为 `calibrate_gate_null` 功率搜索同源（§5.4），当前为折中实现，待接线」⇒ 仅能支撑「代理未检出 edge」的保守结论，不能反证无 edge。 |
| 🟢 低 | **`assert` 在 `python -O` 下被剥离** | 零写回断言 `scripts/run_oc_apply.py:159` 为唯一兜底；生产/自动化均未启用 `-O`（本次 venv 直跑），风险实际为零。 |
| 🟢 低 | **门一为乐观下界** | 门一 MDE 用闭式 `2.80·√(p0(1−p0)/n_flagged)`，未计入 FDR/置换代价 ⇒ 真实 MDE 更大，`INCONCLUSIVE_LOW_POWER` 只会更保守。 |

**未发现任何可绕守卫路径**：脚本无 `--force`；`--apply` 与全局开关取与；`apply_promotion` 内部硬门 `if detail["passed"] and apply_enabled and not anti`（`oc_control.py:530`）二次约束；写盘范围仅限 `out/`（`logs/oc_apply_cheap/`），**非生产预测文件**。

---

## 📊 与上一轮（2026-10-15 07:17 廉价档）差异

| 指标 | 上一轮 (10-15) | 本轮 (10-16) | Δ | 判定 |
|------|:---:|:---:|:---:|------|
| 门二 n（regret / ensemble_weights） | 295 | **300** | +5 | 数据新增 |
| 门二 n_nonzero | 20 | 20 | 0 | 不变 |
| 门二 p_perm | 0.84108 | **0.832084** | −0.0090 | **≈1.07×MC-sd（sd≈0.0084），噪声带内** |
| 门二 paired_diff | +0.00678 | +0.0066667 | −0.0001 | 不变 |
| **门一 coverage** | 0.2965 | **0.4** | **+0.1035** | ⚠️ **实质位移** |
| **门一 perm_p** | 0.98507 | **0.34826** | **−0.6368** | ⚠️ **实质位移** |
| **门一 best_cell** | qian(th=0.1566, n=59) | **wan(th=0.1511, n=80)** | 换位 | ⚠️ **实质位移** |
| **门一 flagged_hit_rate** | 0.69492 | **0.7625** | +0.0676 | ⚠️ 实质位移 |
| 门一 n_periods | 199 | **200** | +1 | 数据新增 |
| 门一 gate1_mde | 0.1458 | **0.12522** | −0.0206 | 随 flagged 数上升而下降 |
| **classification（\*5）** | INCONCLUSIVE_LOW_POWER ×5 | **INCONCLUSIVE_LOW_POWER ×5** | **无变化** | ✅ |
| applied / ledger | 0 / 未创建 | **0 / 未创建** | 无变化 | ✅ |

**门一为何位移？——数据驱动，非代码驱动（已定位）**
- 巡检脚本 md5 两轮一致（`fceb5da4`），**排除代码变更**。
- 门一 `pairs` 来自 `FileBackedEffectDataProvider.pairs()` → `signal_gate.build_historical_pairs()`（`oc_effect_data.py:102-108`），读 history / archive / `raw_model_scores`。
- 底层数据在本轮前被日循环重写：`data/archive/raw_model_scores.jsonl` mtime **2026-10-16 05:34**、行数 **320 → 325**、不重复期号 **60 → 61**（区间 2026212–2026275）；本轮现测 `build_historical_pairs()` 长度 **199 → 200**。
- ⇒ 机制自洽：新增期 + 重生成分布 ⇒ 标定阈值与 flagged 集改变 ⇒ coverage 0.2965→0.4、best_cell 由 qian 移至 wan。
- **结论**：门一仍在 `BELOW_GATE`（`flagged_hit_rate 0.7625 < baseline 0.80`，`gate1_excess=−0.0375`），方向为**负**（筛选后命中率**低于**基线），**未出现 EDGE 迹象**；分类维持 `INCONCLUSIVE_LOW_POWER`（低功效，非「无 edge」）。

> ⚠️ 基线数值来源：上一轮原始 `logs/oc_apply_cheap/oc_apply_report.json` 已被本轮运行覆盖；「上一轮」列取自 10-15 交付物 `deploy-check-oc-apply-cheap-2026-10-15.md:50-59`（该交付物现场记录值），**非本轮原始 JSON 直读**。

---

## 🧪 测试覆盖 & CI 状态

- 本次为**只读巡检**，未改任何 `.py` ⇒ **无需触发回归/CI**。
- 零写回纪律由脚本内断言 + 台账缺失 + 生产 md5 三方交叉验证（见检查清单 #5/#6/#7），强度高于单测。
- 相关既有锁（记忆在册）：`tests/unit/test_oc_gate_regression_locks.py`（双源）、`tests/unit/test_observability_center.py`（21 passed）、`tests/unit/test_oc_power_calibration.py`（工作树未跟踪新锁）。**本轮未运行 pytest**（只读巡检范围外）。

---

## ⚖️ Go / No-Go 决策

| 维度 | 判定 | 依据 |
|------|:---:|------|
| **安全面**（零写回 / 零漂移 / 守卫不可绕） | 🟢 **GO** | 检查清单 1–10 全绿；applied=0；台账未创建；生产产物 md5 不变 |
| **可审计面**（痕迹可追证） | 🟢 **GO** | `oc_apply_report.json` + `oc_apply_bus.jsonl`（5 条 `apply_decision` 事件）均落盘；脚本 md5 已冻结可复算 |
| **真实 apply**（是否真的改生产） | ⚪ **NO-GO（by design）** | 双门未过（门一 BELOW_GATE、门二 3/5 NO_DATA）+ 全局开关 False ⇒ **本就不应写回**；非缺陷 |
| **O-78 工作树漂移** | 🔴 **未闭环（人工红线）** | 见下节；**禁止**本自动化自动 commit |

**回滚方案**：本轮**零变更**，无需回滚。若未来 `--apply` 生效，回滚点为 `logs/oc_promotion_ledger.jsonl` 的追加式台账（可裁剪回滚），且该台账**不直接改生产预测**，改产路径须另行显式确认。

---

## ✅ 行动清单（按优先级排序）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | **人工处置 O-78 工作树漂移**：`scripts/run_oc_apply.py` 及 7 个 observability 模块的未提交改动（含 `resolve_apply_enabled` 硬化）需人工评审后 commit——本次校验到的安全属性目前只存在于工作树，未进仓库 | 人工（审核确认员） | **P0** | 下一决策窗 |
| 2 | 门一统计量位移为**数据驱动**（raw 5 位分布重生成 ⇒ flagged 集重标定）。建议在下一轮（10-17）确认 coverage 是否回稳至 ~0.30；若持续 0.4 需核查 `raw_model_scores.jsonl` 的重复行写入是否影响 `_load_raw_model_dists` 的 last-wins 口径 | Rex（SRE） | P2 | 10-17 巡检 |
| 3 | 门二 `_WEIGHT_FILES` 仅覆盖 2/5 执行器 ⇒ 其余 3 个在廉价档**功效恒为零**（结构性 NO_DATA）。若要覆盖 `regime` / `orientation_head` / `experience_replay`，须走 `--provider prod` 重活锚（实测 >15min，且须在安全窗内） | Archi（架构师）/ 人工 | P3 | 立项后 |

---

## ⚠️ 待完善 / 已知局限

- **门二为代理统计量**：`mde_source.gate2` 自标「折中实现，待接线」（设计锚 `calibrate_gate_null` 功率搜索同源尚未接线）⇒ p_perm 与 gate2_mde 只能支撑保守结论。
- **门一为乐观下界**：闭式 MDE 未计入 FDR/置换代价，真实功效更低 ⇒ `INCONCLUSIVE_LOW_POWER` 只会更保守。
- **3 个执行器门二结构性 NO_DATA**：即便存在真实 edge，廉价档**无法发现**。
- **`--force` 不存在于本脚本**：本巡检不具备绕守卫手段；窗口守卫式重活入口为 `scripts/run_oc_apply_windowed.py`（**本轮未调用**）。
- **工作树漂移观测**：`git status --porcelain` 本轮前后恒 **158**（148 已改 + 10 未跟踪）；而当日 07:06 的日循环复检记录为 **160**（150 + 10）。二者相差 2 个已跟踪改动项，**原因未定位**（疑与并发会话有关），仅作如实观测上报，不影响本轮结论。
- **生产路径 .py 最新改动时间** = `2026-10-14 23:21:40`（`src/core/adaptive/pl5_state_run_report.py` 等），早于上一轮主链启动 ⇒ O-78「未提交代码上生产」状态**依然成立**（与 10-16 日循环复检 `recheck-pl5-daily-cycle-2026-10-16.md:42-56` 一致）。

---

## 📚 数据来源 & 成员产出索引

- **主理人（Zhen）执行**：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`（rc=0，07:11:29）；读取 `logs/oc_apply_cheap/oc_apply_report.json` / `oc_apply_bus.jsonl`；运行前后 md5/时间戳/git porcelain 三方快照；门一数据规模现测（`raw_model_scores.jsonl`=325 行 / 61 期、`build_historical_pairs()`=200）。
- **Rex（SRE 工程师）原始产出**：运维 Go/No-Go 判定 + SEV-4 评级；独立复核 10 项检查清单（applied 计数恒 0、台账未创建、生产产物零漂移、脚本 md5 稳定、无绕守卫路径）；认定安全面 Go / 真实 apply No-Go(By design)，无阻塞项。
- **Cody（代码审查师）原始产出**：守卫不可绕性审查——`resolve_apply_enabled()` 取与逻辑正确、脚本无 `--force`、门一/门二 fail-open 与 `applied` 恒 False 判据正确；指出🟠「HEAD 提交版仍为 CLI 后门（工作树已修未提交）」与🟡「`assert` 可被 `-O` 剥离」两项；未发现严重/高危缺陷。
- **关键文件**：
  - `scripts/run_oc_apply.py`（工作树 md5 `fceb5da94beeb5727e020a083333b3a4`）
  - `src/core/observability/oc_control.py:140`（`OC_APPLY_ENABLED=False` 硬编码）、`:503-551`（`apply_promotion`）、`:344-465`（`_run_double_gate`）
  - `src/core/observability/oc_effect_data.py:81-84`（`_WEIGHT_FILES`）、`:102-108`（门一 pairs）
  - `logs/oc_apply_cheap/oc_apply_report.json`、`logs/oc_apply_cheap/oc_apply_bus.jsonl`
  - 对比基线：`deliverables/engineering-assurance/deploy-check-oc-apply-cheap-2026-10-15.md`

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
