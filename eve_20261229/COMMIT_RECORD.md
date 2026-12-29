# 2026-12-29 eve 工程轨道 · 提交与回滚点

| 项 | 值 |
|---|---|
| 工作树 | `/home/trae/pl5-eve-20261229/wt-eng` |
| 分支 | `eng/quality-eve-20261229`（**未合并 main**，保留在 eng 分支） |
| 基线 | `ea79b63ec43b52b6ad3989d839a589ee1a073335`（合并后 main） |
| 提交 1 | `4baaa68e3dfec5c07152cb633b018e8ccd85ba24` 主改动（L1 缓存 / L2 入库门禁 / L3 CI 修复 + lint 归零） |
| 提交 2 | `4a12a68fafa723343dfc6ab79844c0b06fde468d` 校准证据指针补登 |
| HEAD | `4a12a68`（`git symbolic-ref -q HEAD` = `refs/heads/eng/quality-eve-20261229`，非 detached） |
| bundle | `/home/trae/pl5-archive/2026-12-29/engineering/eng-eve.bundle`（36 309 433 B，`git bundle verify` 通过，含 4a12a68 全历史） |
| 回滚点 | `git reset --hard ea79b63`（两个提交均为本轮新增，无中间态） |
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
| `ruff check src scripts` | All checks passed（前 7 errors） |
| `ci-cd.yml` 严格 YAML 解析 | PARSE_OK（前 PARSE_FAIL line 28 col 41） |
| `big_file_gate --check` | PASS |
| `am_gate --check` | PASS |
| `runtime_vcs_gate --check` | OK 379 == 基线 |
| `check_no_new_broad_except.py --check` | **FAIL：1866 > 1843（+23，既有欠账，未动基线）** |
