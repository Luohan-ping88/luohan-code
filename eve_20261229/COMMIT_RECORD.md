# 2026-12-29 eve 工程轨道 · 提交与回滚点

| 项 | 值 |
|---|---|
| 工作树 | `/home/trae/pl5-eve-20261229/wt-eng` |
| 分支 | `eng/quality-eve-20261229`（**未合并 main**，保留在 eng 分支） |
| 基线 | `ea79b63ec43b52b6ad3989d839a589ee1a073335`（合并后 main） |
| 提交 1 | `4baaa68e3dfec5c07152cb633b018e8ccd85ba24` 主改动（L1 缓存 / L2 入库门禁 / L3 CI 修复 + lint 归零） |
| 提交 2 | `4a12a68fafa723343dfc6ab79844c0b06fde468d` 校准证据指针补登 |
| 提交 3 | `52ef35f` 收尾（L4 宽泛 except 棘轮修绿 1866→1841 + 抽离 `selection_pipeline.py` 解 big_file BLOCK + W2 平凡解核查） |
| 提交 4 | `ecbc167` 报告口径校正（净减 25 = 16 收窄 + 2 结构改写 + 7 degrade 收敛） |
| HEAD | `ecbc167`（`git symbolic-ref -q HEAD` = `refs/heads/eng/quality-eve-20261229`，非 detached） |
| bundle | `/home/trae/pl5-archive/2026-12-29/engineering/eng-eve.bundle`（36 326 093 B，`git bundle verify` 通过，含 `ecbc167` 全历史） |
| 回滚点 | `git reset --hard ea79b63`（四个提交均为本轮新增，无中间态） |
| 工作树状态 | `git status --short` = 0 行；`data/`+`models/` 零改动 |

## 提交 1 净变更

```
 .github/workflows/ci-cd.yml                        |  M  (+9)
 scripts/audit/gate_calibration_20261229.py         |  A  (595)
 scripts/lint/runtime_vcs_gate.py                   |  A  (219)
 scripts/lint/runtime_vcs_baseline.json             |  A  (379 条路径)
 src/core/features/selection_cache.py               |  A  (247)
 src/core/features/engineer.py                      |  M  (缓存接入 _select_features)
 src/core/utils/degrade.py                          |  M  (删无效 noqa)
 src/app/auto_scheduler_v8.py                       |  M  (兼容再导出补 noqa: F401)
 scripts/run_daily_core.py                          |  M  (f-string 清理)
 scripts/build_golden_vectors_20261229.py           |  M  (未用 import/变量 + import 排序)
 tests/unit/test_selection_cache_20261229.py        |  A  (14 例)
 tests/unit/test_feature_selection_cache_integration_20261229.py | A (5 例)
 tests/unit/test_runtime_vcs_gate_20261229.py       |  A  (22 例)
 deliverables/eve_20261229/**                       |  A  (报告 + 校准 JSON + 5 份 metrics)
```

## 未推送说明

本沙箱无 GitHub 凭据，**未执行 push**。只读核对：`git ls-remote origin main` = 
`ea79b63ec43b52b6ad3989d839a589ee1a073335`（与本地基线一致，说明合并后的 main 已在远端）。
本轨道分支 `eng/quality-eve-20261229`（`4a12a68`）**未推送**，按要求保留在 eng 分支、未合并 main。
如需落地：`git fetch /home/trae/pl5-archive/2026-12-29/engineering/eng-eve.bundle eng/quality-eve-20261229`
后在有权环境推送该分支。

## 门禁状态（提交后复跑）

| 门禁 | 结果 |
|---|---|
| `ruff check src scripts` | All checks passed |
| `ci-cd.yml` 严格 YAML 解析 | PARSE_OK |
| `big_file_gate --check` | **PASS**（`engineer.py` 2266，基线 2279 → −13） |
| `am_gate --check` | PASS |
| `runtime_vcs_gate --check` | OK 379 == 基线 |
| `check_no_new_broad_except.py --check` | **OK 1841 < 1843**（src 1281 / scripts 471 / monitor 89；基线未下调） |
| 受影响 13 测试文件 | 449 passed（20.3 s） |
| 主链冒烟 | `import src.app.auto_scheduler_v8` = IMPORT_OK；`main.py --help` rc=0 |

## 提交 3 净变更

```
 src/app/pipeline_parts.py                     |  M  (15 收窄 + 1 try/finally + 7 收敛 degrade)
 src/app/_scheduler_task_handlers.py           |  M  (4 处 json 读取收窄)
 src/core/models/inference_stages.py           |  M  (可选深度模型已知失败面)
 src/core/features/engineer.py                 |  M  (改为调用 selection_pipeline，-13 行)
 src/core/features/selection_pipeline.py       |  A  (151 行)
 scripts/build_golden_vectors_20261229.py      |  M  (2 处 subprocess 收窄)
 scripts/audit_gate_lock.py                    |  M  (3 处，含 psutil.Error)
 deliverables/eve_20261229/**                  |  M/A (报告更新 + W2 核查 JSON/脚本)
```

## W2 完整性核查结论（提交 3 附带）

`w2_matrix_recurrence.py` **不存在**「目标=预测子」缺陷：
滞后下界全为 1、`k=0` 已排除、恒等递推是被检验而非默认接受（翻转 1 比特即判不相容）、
真实数据 5 组满列秩且 `z∈[-1.31,1.31]` 与 iid 不可区分。
**命题 19 的整类否证无需降级或重跑**。证据：`metrics/w2_trivial_solution_audit.json`。
