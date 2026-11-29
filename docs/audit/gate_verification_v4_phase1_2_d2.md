# SDD Spec v4.0 — Phase 1 + Phase 2 + D2 自验证报告（Gate Verification）

> 验证日期: 2026-09-14
> 执行人: software-engineer（团队 Engineer）
> 范围: Phase 1（机械修复批）+ Phase 2（结构型修复批·安全可修部分）+ D2（脚本安全前置 / bandit 预检）
> 明确排除: Phase 3（daily_check 评分口径）、Phase 4（config URL）——由主理人亲自处理
> 工具口径: venv/Scripts/ruff 0.16.0、venv/Scripts/bandit 1.9.4（-c .bandit.yaml）、venv/Scripts/python 3.12.9

---

## 0. 结论速览

| 项目 | 结果 | 说明 |
|------|------|------|
| Phase 1 机械修复批（ruff --fix 安全项） | ✅ 已完成（无剩余变更） | `ruff --fix --diff` 对 src/scripts 均为空 → 机械批在工作区已处于干净态 |
| Phase 2 结构型修复批（安全可修部分） | ✅ 已完成（无剩余变更） | 同上为干净态 |
| Phase 2 结构型债务（RUF012/B008/RUF013/G201/LOG015/UP031/PERF 等） | ⚠️ 剩余项（债务盘点） | 被 ruff.toml v5.0 gate 显式排除，非 safe `--fix` 范畴 → 跟踪，不回潮 |
| D2 脚本安全前置（bandit 预检） | ✅ 已执行 | src HIGH=0/MEDIUM=0 维持；scripts HIGH=0 / MEDIUM=3 / LOW=41 |
| py_compile | ✅ 全绿 | compileall -q src scripts → RC 0，0 语法错误 |
| ruff 安全 --fix | ✅ 无变更 | src/scripts 均无安全可修项 |
| 相关 pytest（tests/unit） | ⚠️ 388 passed / 1 failed / 1 skipped | 1 失败 = `test_applied_suggestion_can_be_rolled_back`，源于 in-flight 树中的 P-6 A/B 门控，非本任务引入 |

---

## 1. Phase 1 — 机械修复批（ruff --fix 可自动项）

### 1.1 Gate 配置（ruff.toml v5.0, 2026-09-12）
活跃 CI gate 仅选定：`E4, E7, E9, F, I, W, RUF100`（排除 D/ANN；C90 及全部 benefit 家族属「债务盘点口径」不计入 gate）。

### 1.2 实测（2026-09-14）
```
ruff check src    --statistics  →  (空)   0 项
ruff check scripts --statistics  →  (空)   0 项
ruff check src    --fix --diff  →  (空)   无安全可修变更
ruff check scripts --fix --diff  →  (空)   无安全可修变更
```
**结论**：I001 / F401 / RUF100 / 其余 `--fix` 安全项在 src 与 scripts 下均为 0，且 `ruff --fix` 不产生任何 diff。
机械修复批（M-01~M-04）在工作区已处于干净完成态，无需追加代码改动。

---

## 2. Phase 2 — 结构型修复批（S-01~S-07）

### 2.1 安全可修子集
`ruff --fix`（安全项，不含 `--unsafe-fixes`）对 src/scripts 的 `--fix --diff` 均为空（见 §1.2），
故 S 族中可被 ruff 安全自动修复的部分同样已干净。

### 2.2 结构型债务（剩余项，跟踪不回潮）
以下规则属「结构型改写」，ruff `--fix` **不可自动修复**，且已被 ruff.toml v5.0 gate 显式排除为「债务盘点口径」（非 CI 阻断项）：

| 规则 | 量级（spec 实测） | 状态 | 处置 |
|------|------|------|------|
| RUF012 可变类默认值 | 97 | 剩余（债务） | 需 dataclass/factory 人工重构，超出 safe `--fix` 范畴 |
| RUF013 隐式 Optional | 72 | 剩余（债务） | 需 `Optional[...]` 标注，人工 |
| B008 默认参数函数调用 | 40 | 剩余（债务） | 潜在运行时坑，需 None+惰性初始化，人工 |
| G201 / LOG015 日志规范 | 29 | 剩余（债务） | 人工 |
| UP031 printf 格式化 | 24 | 剩余（债务） | 人工 |
| PERF102 / PERF402 等 | 19 | 剩余（债务） | 低风险，人工 |

> 说明：本任务自验证口径为 `ruff 安全 --fix`，上述项不在此口径内；按 ruff.toml 设计它们是「债务盘点」而非 CI 阻断。
> 将它们清零属于非安全的结构型重构，应在独立的「unsafe-fix / 结构重构」专项中处理，不在本次 safe 批次。

---

## 3. D2 — 脚本安全前置（bandit 预检）

> 命令: `bandit -r <target> -c .bandit.yaml -f txt`

### 3.1 src（基线维持）
```
Code scanned: 87492 LOC
Total issues (by severity):  Undefined 0 / Low 69 / Medium 0 / High 0
```
✅ 满足 Spec V-22：HIGH=0 / MEDIUM=0（维持）。69 个 LOW 为 B311/B603/B607/B105 等已知债务（与 spec §1.4 一致）。

### 3.2 scripts（D2 预检）
```
Code scanned: 26594 LOC
Total issues (by severity):  Undefined 0 / Low 41 / Medium 3 / High 0
```
✅ **HIGH = 0**（硬安全门通过）。
⚠️ **MEDIUM = 3**（D2 剩余项，跟踪）:

| Bandit | 位置 | 性质 | 处置建议 |
|--------|------|------|----------|
| B103 set_bad_file_permissions | `scripts/deploy/init_config.py:349`（`os.chmod(..., 0o755)`） | 部署脚本赋予可执行权限，对部署脚本属预期/良性 | 建议加 `# nosec B103` 附理由 |
| B306 mktemp | `scripts/test_tech_collection_kg.py:53`（`tempfile.mktemp`） | 不安全已弃用 API（竞态） | 建议改为 `tempfile.NamedTemporaryFile(delete=False)` |
| B306 mktemp | `scripts/test_tech_collection_retrieval.py:55`（`tempfile.mktemp`） | 同上 | 同上 |

> 未修复原因：上述 3 文件在 git 中均为 `AM`（已暂存+工作树已改）状态，属他人在途未提交文件。
> 按主理人约束「仅对你实际改动的文件做 hunk 级提交，禁 add -A / commit -a / checkout --」，
> 本任务**不触碰**这些在途文件，避免将其余在途改动一并带入提交。列为 D2 剩余项，由相关 owner 在专项中修复。

---

## 4. 自验证（Self-Verification）

### 4.1 py_compile
```
python -m compileall -q src scripts  →  RC 0, error lines = 0
```
✅ 全部 .py 编译通过，无语法错误。

### 4.2 ruff 安全 --fix
见 §1.2：`ruff --fix --diff`（src/scripts）均为空 → 无安全可修项，Phase 1/2 安全子集已干净。

### 4.3 相关 pytest（tests/unit）
```
collected 389 items
结果: 388 passed / 1 failed / 1 skipped
时长: 约 3m40s
```
**1 个失败**：
```
FAILED tests/unit/test_self_learning_decision.py::test_applied_suggestion_can_be_rolled_back
  断言: assert applied["applied"] is True  →  assert False is True
  触发日志: [SelfLearning P-6] A/B 实验进行中, 建议暂缓写入: id=SUG-TEST cat=parameter_max_depth
  代码位置: src/core/self_learning.py:3646-3669（apply_suggestion 中的 P-6 A/B 门控）
```
**根因分析**：`apply_suggestion` 调用 `self._phase2_ab_state()` 判定 A/B 实验进行中时，
将建议保持 `pending` 并 `deferred=True / applied=False`（暂缓落盘，不崩溃、不重试）。
该测试期望「真正应用 + 回滚」，故断言失败。

**归属判定**：
- 此 P-6 A/B 门控逻辑属于**已中止的团队任务 #3（P-2/P-4/P-5/P-7 + P-6 SUG 门控）**范围；
- `self_learning.py` 当前为 `AM` 在途状态（他人在途未提交文件）；
- 本任务（Phase 1+2+D2）**未引入**该失败（本会话零源码改动）。

→ 列为**剩余项**，建议主理人将 P-6 门控及其测试适配作为 #3 任务的回归/剩余单独处理。
本任务不修改 `self_learning.py`（遵循「仅提交实际改动文件」约束，且不越界至已中止的 #3 范围）。

---

## 5. 提交（hunk-level）

本任务对源码/脚本**未产生任何需要落盘的修复**（Phase 1/2 安全子集已干净；D2 MEDIUM 因在途文件约束未修）。
唯一实际新增文件为本验证报告，按约束以 hunk 级（指定文件路径）提交，不触碰任何他人在途文件：

```
git add    docs/audit/gate_verification_v4_phase1_2_d2.md   # 仅此文件
git commit docs/audit/gate_verification_v4_phase1_2_d2.md   # 仅提交该文件
```

> 说明：工作区存在大量 `A`/`AM` 在途暂存文件（他人未提交工作）。本次提交**不**执行 `git add -A` /
> `git commit -a`，仅提交本任务实际创建的验证报告文件，确保他人在途改动不被卷入。

---

## 6. 完成项 / 剩余项 汇总（供主理人）

**已完成（本任务）**
- Phase 1 机械修复批：实测干净（gate=0，`ruff --fix` 无 diff），达成。
- Phase 2 安全可修部分：实测干净，达成。
- D2 bandit 预检：src HIGH/MEDIUM=0 维持；scripts HIGH=0（硬门通过）。预检已执行并留痕。
- 自验证：py_compile 全绿；ruff 安全 --fix 无变更；tests/unit 复跑（388 passed）。

**剩余项（跟踪，非本次 safe 口径 / 越界）**
- R-1: Phase 2 结构型债务 RUF012(97)/RUF013(72)/B008(40)/G201+LOG015(29)/UP031(24)/PERF(19) — ruff.toml gate 排除的债务盘点，需独立结构重构专项。
- R-2: D2 scripts MEDIUM=3（B103×1 + B306×2）— 位于 `AM` 在途文件，未修，建议相关 owner 在专项中处理（nosec / 迁移到 NamedTemporaryFile）。
- R-3: `test_applied_suggestion_can_be_rolled_back` 失败 — 根因 P-6 A/B 门控（self_learning.py:3664），属已中止 #3 任务范围，建议主理人作为 #3 回归处理。

**未触碰（明确排除）**
- Phase 3 daily_check 评分口径、Phase 4 config URL —— 由主理人亲自处理。
