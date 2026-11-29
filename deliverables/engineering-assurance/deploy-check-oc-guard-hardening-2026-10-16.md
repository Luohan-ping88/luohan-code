# OC apply 守卫纵深加固（ADR-05）— 部署前检查 Go/No-Go

**日期**：2026-10-16
**工作流**：工作流 4（部署前检查 / Go-No-Go）
**参与成员**：Archi（系统架构师）、Tessa（测试专家）、Cody（代码审查师）、Rex（SRE 工程师）
**主理人/实施**：甄宇航（Zhen，工程督导）——依 ADR-05 落地编码并执行三件套
**授权依据**：客户已完全授权修复 2026-10-16 巡检报告所列问题项
**改动性质**：纯 `.py`，不改生产主路径；默认**下一周期 22:00 加载**
**冻结快照**：`sha256` 见 §6（复核前后两次一致）

---

## 📌 TL;DR（执行摘要）

- **整体结论**：巡检报告 3 项缺陷（F1/F2/F3）已全部落地修复，另按代码审查建议收口 4 项加固（F4）。三项验证（编译 / 定向回归 / 部署前冒烟）+ 巡检复跑**全绿**，生产产物零漂移。
- **严重度分布**：🔴严重 0 项 / 🟠高 0 项 / 🟡中 0 项（审查提出的 3 条 🟡 **已由 F4 收口**）/ 🟢低 2 项（已知局限，见 §9）。
- **阻塞 / 非阻塞**：**0 阻塞**。判定 **GO（可让 22:00 加载）**；**commit 为人类决定项**——项目红线（O-78）禁止自动提交工作树，本次未自动 commit，已给出可一键执行的提交方案（§8）。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 **通过（GO）** |
| 阻塞项数量 | **0** |
| 关键行动项 | 4 条（1 条需人类一句话放行的 commit；3 条为后续观察/立项） |
| 建议下一步 | ① 由审核确认员决定是否按 §8 方案做**独立原子提交**；② 下一轮 OC 巡检确认 rc=0 与 `blocked_by` 字段出现；③ 观察 22:00 加载后主链无异常 |

---

## 🔧 修复项与落地对照（F1 / F2 / F3 + F4）

| 项 | 原缺陷（证据） | 落地修复 | 位置 |
|----|---------------|---------|------|
| **F1** 🟠 | `apply_promotion` 把 `apply_enabled` 入参直接当 effective ⇒ **显式传 `True` 即旁路** `OC_APPLY_ENABLED` 最终闸门 | `requested = OC_APPLY_ENABLED if apply_enabled is None else bool(apply_enabled)`；`effective = bool(OC_APPLY_ENABLED and requested)` ⇒ **显式入参只能再收敛，永不放开**；新增 `apply_enabled_requested`（意图）与 `blocked_by`（被哪道门拦下） | `oc_control.py:547-548`、`:574`、`:580` |
| **F1′** 🟠 | 写回点仅信任上层 fold | `_write_back_actuator` 入口**独立直查** `OC_APPLY_ENABLED`，**在 `mkdir` 之前**返回（被拒连 `logs/` 都不建）——跨层纵深 | `oc_control.py:482-491`（`mkdir` 在 `:501`） |
| **F2** 🟢 | `assert applied_count == 0` 被 `python -O` 剥离 ⇒ 零写回校验静默失效（假绿） | 抽成纯函数 `_zero_write_violations(...)` + 显式分支 + **非零退出码 2** | `run_oc_apply.py:64-89`、`:203-208` |
| **F3** 🟡 | `bus.flush()` / report 写盘两处 `except Exception: pass` ⇒ 可审计面静默退化 | stderr 留痕 + **退出码 3** | `run_oc_apply.py:181-194` |
| **F4a** 🟡 | （审查指出）零写回判据只看「台账是否存在」⇒ 已存在台账被**追加**时漏报 | 升级为**字节数判据**：新建 / 追加（字节变化）/ 删除 全部捕获 | `run_oc_apply.py:64-89` |
| **F4b** 🟡 | （审查指出）写回自身抛错时 `blocked_by=None`，需下钻 `detail.write_back.error` | 缺省回退 `blocked_by = "write_failed"` | `oc_control.py:562` |
| **F4c** 🟡 | （审查指出）「全局 OFF + anti 同现」组合无契约用例 | 新增 2 个契约锁用例 | `tests/unit/test_oc_guard_hardening.py` |

**退出码契约（新增文档化）**：`0`=全绿 · `2`=零写回违约（红线，优先级最高）· `3`=巡检自身产物落盘失败。`run_oc_apply.py:17-24`。

**`blocked_by` 取值域与优先级**：`double_gate` > `anti_conservative` > `OC_APPLY_ENABLED`，成功写回为 `None`，写回抛错为 `write_failed`。

---

## ✅ 检查清单逐项打勾（工作流 4 正文）

> 全部对**冻结快照**（08:29 后）实测；Rex 独立复跑，量值一致。

| # | 检查项 | 命令 | 实测 | 判定 |
|---|--------|------|------|------|
| 1 | 语法编译 | `py_compile`（oc_control / run_oc_apply / 2 测试 / `__init__`） | `PY_COMPILE_OK` | ✅ |
| 2 | 定向回归 | `pytest test_observability_center.py test_oc_gate_regression_locks.py test_oc_guard_hardening.py -q` | **56 passed**（基线 43 + 新增 13） | ✅ |
| 3 | 部署前冒烟 | `scripts/pre_deploy_smoke.py` | **exit 0**，6 节全绿（含 ⑥ OC 双门离线不变量） | ✅ |
| 4 | OC 巡检复跑 | `run_oc_apply.py --provider file --out logs/oc_apply_cheap` | **rc=0**、`双门通过数 0`、`实际写回(台账) 0` | ✅ |
| 5 | 全局开关 | `oc_control.py:140` + 运行时读 | `OC_APPLY_ENABLED = False`（代码级硬编码，无 env 读取面） | ✅ |
| 6 | 未用 `--apply` / `--force` | 命令原文 + `grep force` | 本次未加；`run_oc_apply.py` **根本无 `--force` 参数** | ✅ |
| 7 | 台账未被创建 | `ls logs/oc_promotion_ledger.jsonl` | **不存在**（运行前后两次） | ✅ |
| 8 | 生产产物零漂移 | `md5sum models/observability_center_state.json` | 前后恒 `75c6b85a58cfbd3c689f6cbb85df60a0` | ✅ |
| 9 | 无新 import `monitor.*` | `grep -nE "^\s*(import\|from)\s+monitor"` | **NONE** | ✅ |
| 10 | 唯一写回点 | `grep -rn _write_back_actuator` | 生产调用点仅 `oc_control.py:557`（`apply_promotion` 内） | ✅ |
| 11 | 主链影响面 | `grep` 调用关系 | 主链 `auto_scheduler_v8.py` 仅 `emit_span`，**不调用** `apply_promotion`；生产调用点仅 `pre_deploy_smoke.py:196`（硬写 False）与 `run_oc_apply.py:161` | ✅ |
| 12 | 字段语义变更下游 | `grep ["apply_enabled"]` | 唯一消费点 `run_oc_apply.py:174`（仅打印）；无程序化消费者 | ✅ |
| 13 | ruff（只读，禁 `--fix`） | `ruff check --output-format=concise` | 目标集 3 项告警（全为既有 `E402/I001`）；**本次改动行零新增**；新测试文件 0 告警 | ✅ |

---

## 🔐 安全风险

| 严重度 | 项 | 结论 |
|--------|----|------|
| 🟢 低 | `OC_APPLY_ENABLED` 保持 `False` | 本加固在开关 OFF 期处于**惰性态**：即便逻辑出错，最坏结果仍是"不写台账" = 默认行为，**无爆点**（fail-safe，只收紧不放宽）。 |
| 🟢 低 | 门二代理统计量 / 门一乐观下界 | 与本次改动正交，未触碰（属上游批次与既有设计现状，见 §9）。 |
| — | 绕守卫路径 | **未发现**。逐面排查：`apply_enabled=True` 旁路（已封）、`_write_back_actuator` 直调（已加闸）、`run_oc_apply.py --apply`（只叠加）、`run_oc_apply_windowed.py --force`（`windowed:62-63` 子进程**不带 `--apply`**，无写路径）、其它写台账路径（全仓仅一处）、env 放开（无匹配）。 |

---

## 🧪 测试覆盖 & CI 状态

- **定向回归**：`pytest` 三文件 **56 passed / 0 failed / 0 error**，O-8 生产零写入哨兵 `硬失败项 0`。基线（改动前）43 passed。
- **新增 13 个回归锁**（`tests/unit/test_oc_guard_hardening.py`）：
  - F1 纵深：`test_f1_api_depth_global_off_blocks_explicit_true`（含 `double_gate_passed is True` 关键断言，防桩失效假绿）、`test_f1_global_on_and_explicit_true_writes_ledger`（正对照，防"恒拦"）
  - F1 入口硬闸：`test_f1_write_back_actuator_entry_hard_gate`（不预建 `logs/` ⇒ 证明硬闸早于 `mkdir`）、`positive_control`
  - F1 契约：`blocked_by` 优先级（A/B/C 三态）、全局OFF+anti 组合、`write_failed` 标签
  - F2：helper 五态（干净 / 计数非零 / 新建 / 追加 / 删除）、`main` dry-run rc=0、违约 rc=2 两条（含"绕过计数直接落盘"场景）
  - F3：`bus.flush` 失败、report 写盘失败 ⇒ stderr 留痕 + rc=3
- **既有测试迁移**：`test_observability_center.py` 4 个"期望写台账"用例补 `monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)`（语义收紧后的正确姿势，非改行为）；另补 2 处 `blocked_by` 断言。
- **未跑全量 pytest**：仓库全量约 1641 用例、实测 >900s（超预算门，属在册 O-82），本轮按测试专家方案**只跑定向**。

---

## ⚖️ Go / No-Go 决策

| 目标 | 判定 | 依据 / 条件 |
|------|------|------------|
| **可让 22:00 加载** | ✅ **GO** | 检查清单 13/13 全绿；纯 `.py`；主链无调用耦合；语义只收紧；产物零漂移。**条件**：加载前 4 文件 sha256 不变且 `OC_APPLY_ENABLED` 仍为 `False`。 |
| **可否 commit** | ✅ **GO（有条件）** | 见 §8。**条件**：只提交 OC 变更集（**严禁 `git add -A`**），作独立原子提交；提交后**不等于上线**（开关 OFF ⇒ 惰性）。 |
| **真实 apply（改生产预测）** | ⚪ **NO-GO（by design）** | 双门未过 + 开关 OFF ⇒ 本就不应写回。 |

**当前 22:00 主链影响**：**零**。改动为 `.py` 文件级变更，下一周期 22:00 新进程加载 bytecode 才生效；生效后语义仅**收得更紧**，不可能放宽写回。

---

## ↩️ 回滚方案

⚠️ **不可用 `git checkout HEAD -- <file>` 整体回滚**：`oc_control.py` / `run_oc_apply.py` / `test_observability_center.py` **同时含上游未提交的 OC 批次**（ADR-01 功效标注、gate_health 桥接、台账 schema 等），整体回退会**连带丢弃该批工作**；且 `backups/` 内无这两文件的历史副本。

| 优先级 | 手段 | 说明 |
|--------|------|------|
| 1（最优） | 先按 §8 把 OC 变更集做成**一次独立 commit** ⇒ 回滚 = `git revert <sha>` | 一行、干净、可审计 |
| 2（未提交时） | **hunk 级手工回退**，只撤 ADR-05 三处、保留上游批次 | 见下 |
| 3（上线后） | 因**无热加载**，回滚需等到下一周期 22:00 生效；22:00 前回滚 = 改文件即可 | — |

**hunk 级回退清单**：
- `oc_control.py`：删 `:482-491` 硬闸块；`apply_promotion` 把 `:547-548` 折回旧式单行赋值，并移除 `:562/565/567/569/574/580` 的 `blocked_by` 与 `apply_enabled_requested` 相关分支/字段（**保留** `anti_conservative` / `gate_health`——属上游批次）。
- `run_oc_apply.py`：`:64-89` 字节数版 helper 回退为存在性版；`:208` `return 2` 回退；`:181-194` 的 F3 留痕回退为 `pass`。
- 测试：删除 `tests/unit/test_oc_guard_hardening.py`；回退 `test_observability_center.py` 的 4 处 monkeypatch 与 2 处断言。

> 因 `OC_APPLY_ENABLED=False`，即便回滚不彻底，最坏结果仍是"不写台账"（默认行为）——**无爆点**。

---

## ✅ 行动清单（按优先级排序）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | **决定是否 commit**：若同意，按 §8 只提交 OC 变更集（10 个路径）作独立原子提交；⛔ 严禁 `git add -A`（会连带 148 modified + 12 untracked 的无关漂移） | 审核确认员（人工） | **P0（唯一待决项）** | 下一决策窗 |
| 2 | 下一轮 OC 巡检确认 rc=0、`blocked_by` 字段出现在 report/bus；若出现 `[FAIL] bus.flush()…`/`rc=3` 或台账被创建 ⇒ 立即上报 | 自动化 7c053462 | P1 | 10-17 07:10 |
| 3 | 观察 22:00 加载后主链 L0–L8 无异常（重点：`pre_deploy_smoke` 在部署闸门处 exit 0） | 自愈层 + 06:30 核验 | P1 | 10-17 06:30 |
| 4 | 立项：门二覆盖面（`_WEIGHT_FILES` 仅 2/5 执行器）+ 门二 MDE 设计锚接线（`calibrate_gate_null` 同源）——本次**明确不做**，避免范围蔓延 | Archi / 人工 | P3 | 立项后 |

---

## ⚠️ 待完善 / 已知局限

- **未自动 commit（红线）**：项目铁律（O-78）规定「不得自动 commit 工作树」。工作树实测 **148 modified / 12 untracked**，其中 139+ 项与本加固无关（含多会话遗留改动）。已给出精确的 10 路径提交方案（§8），等待人工放行。
- **工作树的 OC 变更集不可再细分**：`oc_control.py` 等文件同时承载上游未提交的 OC 批次（ADR-01 功效标注 / gate_health 桥接 / 台账 schema）；本 ADR-05 改动**无法**从该批中干净剥离（`git add -p` 为交互式，自动化不适用）。故提交单位应为**整个 OC 变更集**。
- **`run_oc_apply.py` 的产物仍为覆盖写**：`OcBus(..., mode="w")` 与 `oc_apply_report.json` 每次运行整体覆盖 ⇒ 跨轮比对需先拷贝快照（自动化记忆已记录该手法）。**本次未改**（避免新增产物文件、保持改动面收敛）。
- **门二为代理统计量**：`mde_source.gate2` 自标「折中实现、待接线」；3 个执行器（experience_replay / regime / orientation_head）门二结构性 `NO_DATA`（功效为零）。与本次改动正交，**未触碰**。
- **门一为乐观下界**：闭式 MDE 未计入 FDR/置换代价 ⇒ `INCONCLUSIVE_LOW_POWER` 只会更保守。**未触碰**。
- **全量 pytest 未跑**：受 O-82 预算门限制（>900s），本轮只跑定向；若需全量回归须先解决预算门。

---

## 📦 §8 提交方案（待人工放行；主理人**未执行**）

**提交单位**（10 路径，一个原子提交）：

```
scripts/run_oc_apply.py
scripts/run_oc_apply_windowed.py
src/core/observability/oc_collectors.py
src/core/observability/oc_control.py
src/core/observability/oc_effect_data.py
src/core/observability/oc_runtime.py
src/core/observability/oc_state.py
src/core/observability/oc_window_guard.py
tests/unit/test_observability_center.py
tests/unit/test_oc_guard_hardening.py        # 新增
```

**建议提交信息**：

```
fix(observability): ADR-05 OC apply 守卫纵深加固（全局闸门 AND 入参 + 唯一写回点硬闸 + 去 assert/去静默）

- apply_promotion: effective = OC_APPLY_ENABLED AND requested（显式入参只能再收敛，不可旁路）
- _write_back_actuator: 执行层硬闸（mkdir 前返回），跨层纵深
- run_oc_apply: 退出码契约 0/2/3；_zero_write_violations 字节数判据替代 assert（消除 -O 假绿）
- 去静默：bus.flush / report 落盘失败留痕 + rc=3
- 新增 tests/unit/test_oc_guard_hardening.py（13 用例）
```

**执行前须复核**：§6 的 4 文件 sha256 未变、`OC_APPLY_ENABLED` 仍 `False`、§1 的 #1–#4 复跑全绿。

### 🔎 为何不能只提交 4 个文件（SRE 曾建议 4 文件方案——**已证否**）

SRE 原建议「只提交本加固涉及的 4 文件，便于 `git revert`」。经复核，**该方案会使提交后的仓库树不自洽**，证据如下：

| 证据 | 内容 |
|------|------|
| 已提交（HEAD）的 `src/core/observability/oc_runtime.py:20` | 常量为 `_RUNTIME_DEGRADED_LOG`（**无** `_PATH` 后缀） |
| 本次将提交的 `tests/unit/test_observability_center.py:333` | `monkeypatch.setattr(oc_runtime, "_RUNTIME_DEGRADED_LOG_PATH", deg)` |
| ⇒ 后果 | 只提交 4 文件 ⇒ 已提交树中该常量不存在 ⇒ `test_oc_runtime_degraded_trace_on_write_failure` **AttributeError 直接红** |
| 附加证据 | 该重命名是**刻意**的（`oc_runtime.py` 工作树注释：常量须以 `_PATH` 结尾才能被 `tests/conftest.py` 的 O-8 生产写路径反射隔离，否则全量 pytest 会真实追加生产 `logs/oc_bus_runtime.jsonl`——2026-10-14 实测踩过） |

**结论**：OC 变更集的 10 个路径**必须作为一个原子提交整体移动**（同批还包括：`oc_state.py` 的 `atomic_write_json` 原子写、`oc_collectors/oc_effect_data/oc_window_guard` 的 `# noqa` 清理等）。建议采纳 §8 的 10 路径方案；若坚持 4 文件方案，须先补做「提交后自洽性」验证（在当前 HEAD 树上叠加 4 文件跑定向 pytest）。

---

## 📚 数据来源 & 成员产出索引

- **Zhen（主理人 / 实施）**：依 ADR-05 落地 F1/F2/F3 编码；按 Cody 审查建议补 F4；执行三件套 + 巡检复跑；冻结 sha256 采集与一致性复核。
- **Archi（系统架构师）原始产出**：**ADR-05** —— effective 开关语义（全局 AND 入参）、**跨层纵深**优于同层重复读常量的论证与替代方案取舍、`_write_back_actuator` 入口硬闸形状、`_zero_write_violations` 纯函数化、退出码契约 `0/2/3`、API 契约破坏性分析（签名不变 / 语义收紧 / 新增只读字段）、受影响调用方逐点判定、风险表 R1–R7、明确「不做」清单（不放开开关、不引入 env、不动窗口守卫、不扩门二）。
- **Tessa（测试专家）原始产出**：受影响用例清单（M1–M4 必改 + 保持绿清单）、4 条主锁 + 2 条 F3 静默锁的断言规格、`import scripts.run_oc_apply as probe` 导入模式确认、**验证四件套命令与阈值**、回归陷阱（`-O` 剥离 assert / monkeypatch 绑定错位 / 桩与真实门耦合 / O-8 哨兵 / `--out` 必指 tmp）。
- **Cody（代码审查师）原始产出**：**事后 diff 审查 = Approve**。7 问逐条结论（绕守卫面逐项排查无残留；`apply_enabled` 语义变更无程序化消费者；`blocked_by` 优先级与全局OFF+anti 组合；零写回判据的「追加」残余缺口；F3 不过度且未误升级 `bus.emit` fail-open；新测试假绿风险排查）。3 条 🟡 非阻断建议 → 已由 F4 全部收口。
- **Rex（SRE 工程师）原始产出**：**部署检查清单 11 项 + Go/No-Go**（安全面 / commit / 真实 apply 三栏判定）、SEV 评估（无生产影响，不评 SEV）、生产影响面结论（主链无调用耦合）、文件级回滚方案（含同批未提交警示）、上线后 6 项观察点、冻结快照 sha256。另：复核期发现工作树 08:29 被改动并主动作废首轮结果、要求冻结后重测（该改动即本文 F4，已确认属主理人有意为之）。
- **关键文件**：
  - `src/core/observability/oc_control.py`（`:140` 开关硬编码 / `:468-500` 唯一写回点+硬闸 / `:503-580` `apply_promotion`）
  - `scripts/run_oc_apply.py`（`:17-24` 退出码契约 / `:61` LEDGER_REL / `:64-89` helper / `:148-216` main 尾部）
  - `tests/unit/test_oc_guard_hardening.py`（新增 13 用例）
  - `tests/unit/test_observability_center.py`（4 处 monkeypatch + 2 处 blocked_by 断言）
  - 上游依据：`deliverables/engineering-assurance/deploy-check-oc-apply-cheap-2026-10-16.md`

### 🔒 §6 冻结快照 sha256（复核前/后一致）

| 文件 | sha256 |
|------|--------|
| `src/core/observability/oc_control.py` | `534d10e28627d42cc603185ebc0c59ec3e66c8da721b01624d61be1c3ff5bcc8` |
| `scripts/run_oc_apply.py` | `dc45c415012e6483a2fa1733bd7404f5f682bfe1d28812ca9ff1a4a55f69fa10` |
| `tests/unit/test_oc_guard_hardening.py` | `06eca8af2ebb9f72fb01546f6ae6f4943cf5c750e081fef889a3031cb8ac1e89` |
| `tests/unit/test_observability_center.py` | `9546df6055ebe6fe24effd608ff1375eb858ea3581c1b10c87e9ec8f9abeb2a4` |

---

## 🚀 §10 执行记录（2026-10-16 10:36 已按建议执行）

审核确认员已授权执行，主理人按 §8 方案完成 **OC 变更集整批原子提交**。

| 项 | 值 |
|----|----|
| 提交 | `d89b9a3` （`d89b9a32ba89244f976fd917a10e02674344551e`） |
| 分支 | `fix/dtz-stage1-nonhotpath`（**仅本地，未 push**） |
| 变更规模 | **10 files changed, 847 insertions(+), 68 deletions(-)** |
| 提交前快照复核 | 4 文件 sha256 与 §6 **完全一致**（冻结未被破坏） |
| 提交前备份 | `backups/oc_hardening_20261016/oc_changeset.patch`（1048 行）+ `test_oc_guard_hardening.py` 副本（`backups/` 已在 `.gitignore:73` 忽略，不污染工作树） |
| 工作树规模 | **161 → 151**（148 M + 13 ?? → **139 M + 12 ??**）；暂存区已清空 |
| HEAD 中开关 | `oc_control.py:140 OC_APPLY_ENABLED = False`（提交后仍 False） |

### 提交时刻四件套（提交前 + 提交后各跑一遍，均绿）

| 项 | 提交前 | 提交后 |
|----|--------|--------|
| py_compile | ✅ OK | — |
| 定向 pytest | ✅ **56 passed** | ✅ **56 passed** |
| `pre_deploy_smoke.py` | ✅ **exit 0** | ✅ **exit 0** |
| OC 巡检 | ✅ **rc=0 / applied 0 / 台账未创建** | ✅ **rc=0 / applied 0 / 台账未创建** |

### ⛔ 边界遵守确认
- **仅提交 10 个 OC 路径**，未触碰其余 **139 modified + 12 untracked** 的无关漂移（**未使用 `git add -A`**）。
- **未 push**（项目约定：git 仅本地）。
- **未放开** `OC_APPLY_ENABLED`（提交后仍为 `False`）；本次提交使加固进入**惰性待生效**状态，生效点为**下一周期 22:00 加载**。

### ↩️ 一键回滚

```bash
git revert d89b9a3        # 最干净：整批撤销本次加固
# 或（未 push，仅本地回退提交指针，保留工作树）
git reset --soft HEAD~1
```

> 备份补丁亦可用于 hunk 级手工回退：`backups/oc_hardening_20261016/oc_changeset.patch`。

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。


