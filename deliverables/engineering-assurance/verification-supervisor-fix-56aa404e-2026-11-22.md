# 全量回归与修复验证报告 — commit 56aa404e

- **验证对象**：`56aa404e43eb43f1f74461588fb37aa3f2aca7a0`（fix(supervisor): 修复熔断空转/no_edge字段/OC依赖边并补齐回归测试）
- **验证人**：严过关（QA，fresh eyes，未复用任何前序复检结论）
- **验证时间**：2026-11-22 12:16 – 12:38（+0800）
- **环境**：`F:/PL5/venv/Scripts/python.exe`（Python 3.12.9 / pytest 9.1.1），Windows
- **纪律声明**：全程未修改任何生产代码或配置；所有场景测试落在 `F:/PL5/.tmp/`，传 `--root` 指向临时目录，未写生产 models/logs（O-8 硬失败项=0，见 §2、§5）。

---

## 1. 验收结论

**PASS_WITH_CAVEAT** —— 本次修复的 6 项声称全部经实跑证据确认生效（P0-D 熔断闭环已从"空转"变为真实累积并触发，P1-J 判定量字段语义正确，P1-A OC 依赖边、P2-C ISO fallback、P2-K 原子写、文档口径订正均核验通过），全量回归**无任何新增失败**；唯一失败项 `test_o116_sentinel_alpha_budget.py::test_exit_code_is_owned_by_primary_arm_only` 为改动前既有、与监督子系统无交集的既有失败。Caveat 仅在于该既有失败未消失（详见 §6）。

---

## 2. 全量回归原始输出

**命令**：
```
cd /f/PL5 && CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000 \
  F:/PL5/venv/Scripts/python.exe -m pytest -q
```

**收集数**：`collected 3506 items`（修复前基线 3497 = 3491 passed + 1 failed + 5 skipped；本次 +9 正好对应 commit 新增的 9 条测试）。

**尾部原始行（原文粘贴）**：
```
【O-8 生产零写入哨兵】硬失败项 0 / 共享写槽追加 4 / 观察 13
  [warn] models/cache/.cache_metadata.json size 453661->455700
  [warn] 新增文件 models/cache/00/0073c72e376f8f867facc65fa3a0e6ae.cache (1628B)
  ...（共 12 条 cache [warn]，均为测试缓存写入）...
  [live] logs/cycle_sentinel.log size 3358552->3359388
  [live] logs/pl5_guard.log size 22693558->22696058
  [live] logs/system.log size 4989387->5017217
  [live] models/alert_state.json size 66538->66538

================================== FAILURES ===================================
_________________ test_exit_code_is_owned_by_primary_arm_only _________________
tests\unit\test_o116_sentinel_alpha_budget.py:117: in test_exit_code_is_owned_by_primary_arm_only
    assert saw_divergence, (
E   AssertionError: 30 个种子内未出现『次级命中而主臂未命中』——无法证明收紧真的生效，测试判据需要重新设计（可能 γ 选得过大，主臂恒命中）
E   assert False
=========================== short test summary info ===========================
FAILED tests/unit/test_o116_sentinel_alpha_budget.py::test_exit_code_is_owned_by_primary_arm_only - AssertionError: 30 个种子内未出现『次级命中而主臂未命中』——无法证明收紧真的...
==== 1 failed, 3500 passed, 5 skipped, 3617 warnings in 1270.35s (0:21:10) ====
PYTEST_EXIT=1
```

**对比与判定**：
| 指标 | 修复前基线 | 本次 | 判定 |
|---|---|---|---|
| failed | 1 | 1 | ✅ 无新增失败 |
| passed | 3491 | 3500 | ✅ +9 = 新增 9 条测试全过 |
| skipped | 5 | 5 | ✅ 一致 |
| 唯一失败项 | O-116 同条 | O-116 同条 | ✅ 既有、未回归 |
| O-8 生产零写入硬失败 | 0 | 0 | ✅ 达标 |

**9 条新增测试实跑结果（全部 PASSED，从完整日志逐条核对）**：
- `TestCycleGap::test_iso_timestamp_fallback` PASSED [12%]
- `TestPendingSinceContinuity::test_new_entry_keeps_pending_since_when_prev_pending` PASSED [13%]
- `TestPendingSinceContinuity::test_new_entry_resets_pending_since_on_terminal_prev` PASSED [13%]
- `TestPendingSinceContinuity::test_consecutive_exec_escalates_and_trips_breaker` PASSED [13%]
- `TestPendingSinceContinuity::test_interrupted_exec_keeps_bad_count` PASSED [13%]
- `TestNoEdgeStreakSource::test_fdr_edge_true_but_edge_not_detected_counts_no_edge` PASSED [13%]
- `TestNoEdgeStreakSource::test_legacy_state_falls_back_to_fdr_edge` PASSED [13%]
- `test_auto_action_sweep_wiring.py::TestInsertion::test_oc_depends_on_both_supervision_tasks` PASSED [15%]
- `test_supervisor_sweep_wiring.py::TestInsertion::test_oc_depends_on_both_supervision_tasks` PASSED [93%]

**失败项归因**：`git diff 56aa404e^ 56aa404e --name-only | grep -i o116` → 无输出，即 O-116 测试文件**不在**本次 commit 改动列表；报错为"30 个种子内未出现次级命中而主臂未命中"的**测试判据/随机种子统计问题**，与熔断/no_edge/OC 依赖/原子写均无交集，属改动前既有失败，不构成回归。

---

## 3. 攻击型测试有效性验证（mutation-style）

**方法**：`git worktree add --detach .tmp/mut_worktree 56aa404e`（隔离副本，绝不污染生产工作区），先确认目标测试在**未变异**时全绿（6 passed），再逐项改回旧逻辑跑测试，观察是否变红。

### 变异 1 — P0-D `pending_since` 连续性
- **改动**：`_new_entry` 中 `pending_since` 由"沿用上条 pending 起点"改回旧逻辑 `"pending_since": exec_cycle,`
- **命令**：`pytest -q tests/unit/test_action_verifier.py::TestPendingSinceContinuity`
- **结果**：**3 failed, 1 passed**（变红，守卫有效）：
  - `test_new_entry_keeps_pending_since_when_prev_pending` → `AssertionError: 上条 pending 时起点被重置 ⇒ 攻击用例应红`
  - `test_consecutive_exec_escalates_and_trips_breaker` → `AssertionError: assert 'pending' == 'ineffective'`
  - `test_interrupted_exec_keeps_bad_count` → `assert 0 == 1`
- **解读**：修复被移除后，pending 状态永远无法升级为 ineffective、bad 不累积，正是前次复检发现的"熔断空转"根因 —— 测试精准捕获。

### 变异 2 — P1-J `no_edge_streak` 判定量来源
- **改动**：`verify_and_learn` 中判断条件由 `evidence.get("edge_detected", evidence.get("fdr_edge"))` 改回旧逻辑 `evidence.get("fdr_edge")`
- **命令**：`pytest -q tests/unit/test_action_verifier.py::TestNoEdgeStreakSource`
- **结果**：**1 failed, 1 passed**（变红，守卫有效）：
  - `test_fdr_edge_true_but_edge_not_detected_counts_no_edge` → `AssertionError: fdr_edge=True 不应掩盖 edge_detected=False`
  - （`test_legacy_state_falls_back_to_fdr_edge` 仍绿，符合预期 —— 老文件无 edge_detected 时本就回退 fdr_edge）
- **解读**：修复被移除后，诊断量 fdr_edge=True 会掩盖判定量 edge_detected=False，导致无 edge 不被计数 —— 测试精准捕获。

### 工作区清洁确认
```
git worktree remove --force .tmp/mut_worktree && git worktree prune
git worktree list        → F:/PL5 56aa404 [fix/dtz-stage1-nonhotpath]   （仅主工作区）
git status --porcelain（变异后）与变异前 diff → STATUS IDENTICAL
git diff --stat -- '*.py' 'config/*.yaml' → 空（生产工作区 tracked 源码/配置与 HEAD 完全一致）
```
仅存既有的 `models/*.json`（30 项，测试产物）与 untracked deliverables；**生产工作区未被变异测试污染**。

> 备注：变异基线运行时 O-8 哨兵曾报 1 项 `data/users.db` 新增 —— 经核查为新 checkout 的 worktree 中该文件初始不存在、由 fixture 重建所致；生产仓 `data/users.db` 自 10-14 即存在（全量回归 O-8 硬失败=0 佐证），与修复无关。

---

## 4. 端到端场景证据（临时目录 `.tmp/qa_e2e_56aa404e/`）

脚本 `.tmp/qa_e2e_56aa404e.py`，全部产物落在临时目录，日志 `.tmp/qa_e2e_56aa404e.log`。

### 4a) 熔断闭环为真（核心目标，真实 CLI 跑 10 周期）
`incremental_retrain` 连续执行，每周期推进 `super_learning_state.last.cycle`，调用真实 `scripts/supervisor/run_auto_action.py --root <tmp> --mode apply`（生产 config 只读）。观测 `auto_action_verify_state.json` / `auto_action_state.json`：

```
周期        status       consecutive_bad  pending_since  breaker_open  guard_closed  decision  skip
2026311     (无上条执行)  —                 —              —             True          execute   —
2026312     pending      0                 2026311        False         True          execute   —
2026313     ineffective  1                 2026311        False         True          execute   —
2026314     pending      1                 2026313        False         True          execute   —
2026315     ineffective  2                 2026313        False         True          execute   —
2026316     pending      2                 2026315        False         True          execute   —
2026317     ineffective  3                 2026315        True          False         blocked   circuit_open
2026318     pending      3                 2026317        True          False         blocked   circuit_open
2026319     ineffective  4                 2026317        True          False         blocked   circuit_open
2026320     pending      0                 2026319        False         True          execute   —  ← 自动复位
ASSERT OK: bads=[0, 1, 1, 2, 2, 3, 3, 4, 0]
ASSERT OK: 熔断打开周期=[2026317, 2026318, 2026319]
ASSERT OK: 仲裁 blocked 周期=[2026317, 2026318, 2026319]
ASSERT OK: 执行 circuit_open 周期=[2026317, 2026318, 2026319]
```
**结论**：`consecutive_bad` 随无效执行真实累积（0→1→2→3→4）、达阈值 3 熔断打开、仲裁输出 `blocked`、执行跳过 `skipped=circuit_open`；经过 `reset_after_cycles=3` 后在 2026320 自动复位（bad=0、guard closed、恢复 execute）。**前次复检证明修复前不生效的 P0-D，本次已确认真修复。**

### 4b) 正常场景（信号门刷新 → continue ok）
`validate_signal`，信号门状态在执行后刷新、`edge_detected=True`：
```
verify: status=verified detail=信号门重评估已落盘 verdict=EDGE
guard: all_closed=True open_actions=[]
arbiter: decision=execute final=validate_signal will_execute=True
execute: executed=True result=ok detail=信号门重评估 verdict=EDGE fdr_edge=True
ASSERT OK: 正常闭环 verified + guard closed + execute ok
```
（为保持 hermetic，此场景在 4a 同一批模块入口上注入轻量 signal_runner stub；verify→guard→仲裁→执行调用的是同一套生产代码路径。）

### 4c) 原子写检查（P2-K）
```
OK snapshot:            logs/supervisor_snapshot.json           bytes=152   无.tmp残留
OK auto_action_state:   models/auto_action_state.json           bytes=1397  schema=pl5.auto_action/1.2        无.tmp残留
OK verify_state:        models/auto_action_verify_state.json    bytes=934   schema=pl5.auto_action_verify/1.0  无.tmp残留
OK auto_action_ledger:  logs/auto_action_ledger.jsonl           追加 10 行(10 周期)，每行可解析
OK auto_action_verify_ledger: logs/auto_action_verify_ledger.jsonl 追加 10 行(10 周期)，每行可解析
```
三个 JSON 完整可解析（非半截文件）、schema 正确、无 `.tmp` 残留；两条 jsonl 台账逐周期正常追加 —— 与 `atomic_io.atomic_write_text`（写临时文件→flush→fsync→`os.replace`）实现一致。

---

## 5. 静态一致性

### 5a) `config/state_registry.yaml` atomic 与 readers 声明（3 true / 3 false）
| state | atomic | 实际写方式 | 核验 |
|---|---|---|---|
| supervisor_snapshot | true (L508) | `build_supervisor_report.py:612` 改 `atomic_write_text` | ✅ |
| auto_action_state | true (L518) | `run_auto_action.py:145` 改 `atomic_write_text` | ✅ |
| auto_action_verify_state | true (L548) | `run_auto_action.py:99` 改 `atomic_write_text` | ✅ |
| auto_action_ledger | false (L528) | `open("a")` 追加 | ✅ |
| auto_action_directive | false (L538) | `path.write_text` | ✅ |
| auto_action_verify_ledger | false (L558) | `open("a")` 追加 | ✅ |

readers 订正核验：
- `supervisor_snapshot` readers 新增 `scripts.supervisor.run_auto_action` → 代码 `run_auto_action.py:79 snapshot = _read_json(args.snapshot_path)` 确为读点；`src.app.auto_scheduler_v8` 读点在 `auto_scheduler_v8.py:4792`（回读快照摘要）。✅
- `auto_action_verify_ledger` readers 改为 `[]` → 全仓 grep 确认该文件仅被写（append）及作为子进程参数传入，无任何内容读点。✅

### 5b) 配置 mode="apply" 未被改动
```
git diff 56aa404e^ 56aa404e --name-only | grep -i config  → 仅 config/state_registry.yaml
git diff 56aa404e^ 56aa404e --name-only | grep scheduler_config → 无输出
scheduler_config_v8.json L311: "mode": "apply"  （HEAD 与工作区一致）
```
✅ `scheduler_config_v8.json` 不在 commit 改动列表，`closed_loop_auto_action.mode="apply"` 保持原样；P0-F/P1-H 的文档口径订正仅涉及 md 文档与 docstring（`optimization-summary-2026-11-22.md`、`action_arbiter.py:1`、`run_auto_action.py:1`、`auto_scheduler_v8.py:4824/4828`），未触及运行配置。

### 5c) Ruff 静态检查（8 个改动 .py 文件）
```
F:/PL5/venv/Scripts/python.exe -m ruff check \
  scripts/supervisor/build_supervisor_report.py \
  scripts/supervisor/run_auto_action.py \
  src/app/auto_scheduler_v8.py \
  src/core/supervisor/action_arbiter.py \
  src/core/supervisor/action_verifier.py \
  tests/unit/test_action_verifier.py \
  tests/unit/test_auto_action_sweep_wiring.py \
  tests/unit/test_supervisor_sweep_wiring.py
→ All checks passed!  (RUFF_EXIT=0)
```
✅

---

## 6. 遗留问题

1. **既有失败 1 项（非本次引入）**：`tests/unit/test_o116_sentinel_alpha_budget.py::test_exit_code_is_owned_by_primary_arm_only` —— 报错"30 个种子内未出现次级命中而主臂未命中，测试判据需要重新设计（可能 γ 选得过大）"。该文件不在 `56aa404e` 改动列表，属改动前既有失败，与监督子系统无交集。修复前基线同样为此 1 项失败，本次未新增、未恶化。**建议**：由 O-116 归属方另行处理测试判据/种子设计，不阻塞本次监督修复验收。

2. **除上述外无遗留问题**：P0-D / P1-J / P1-A / P2-C / P0-F/P1-H / P2-L / P2-K 七项声称均经实跑或静态核验通过，无其他新增失败、无生产写入、无工作区污染。

---

## 附：证据文件索引
- 全量回归日志：`.tmp/full_regression_56aa404e.log`
- 端到端脚本与日志：`.tmp/qa_e2e_56aa404e.py`、`.tmp/qa_e2e_56aa404e.log`
- 变异前后工作区状态快照：`.tmp/status_before_mutation.txt`、`.tmp/status_after_mutation.txt`（diff 为空）
- 本报告：`deliverables/engineering-assurance/verification-supervisor-fix-56aa404e-2026-11-22.md`
