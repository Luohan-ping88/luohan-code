# 云端仓库回归测试覆盖补齐（2026-12-12）

## 1. 工作目录校验结果

| 校验项 | 证据 | 结果 |
|---|---|---|
| 执行目录 | `cd F:\cloud\luohan-code` | 通过 |
| 仓库根 | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code` | 通过 |
| 分支基线 | 开工时 `HEAD == origin/main == 8e480a3`；推送后对齐为 `7c51006` | 通过 |
| 工作目录护栏 | `python scripts/guard/workdir_boundary.py` → `{"ok": true, "root": "F:\\cloud\\luohan-code", "expected_root": "F:\\cloud\\luohan-code", "staged_count": 0, "errors": []}` | 通过 |

- 未读取、修改、创建、删除 `F:\PL5` 下任何文件；未在 `F:\PL5` 执行 git 命令。
- 未提交 `data/`、`models/`、`logs/` 运行态改动（日循环产物保持工作区未提交，不随本轮测试提交入库）。

## 2. 审查的提交（2026-12-02 ~ 2026-12-12 非文档提交）

| 提交 | 主题 | 对应测试 | 结论 |
|---|---|---|---|
| `10dc0a3` | fix(calibration): 对账后自动重拟合校准矩阵，根治 47.7 天过期 | 自带 3 例 `TestRefitDefault`（success / not_ready / corrupt） | **有缺口**：生产接线（`_scheduler_task_handlers.py` 1720-1733）无 handler 级覆盖；`fit_exception`（287-289）、`save_failed`（294）分支未覆盖；且既有 `gap_ok=True` 用例会无参调用 `refit_default()` 写入生产 `models/calibration_matrix.json` → **本轮补齐** |
| `8715f91` | fix(fusion): R-N4 min-floor 对 identity 透传豁免 | 既有融合测试（2 例） | 已覆盖；本轮复跑通过 |
| `ecdbdeb` | fix(observability): M2 影子退化裁决无效日志降 WARNING | `test_shadow_invalid_log_severity.py`（5 例） | 纯函数判定全覆盖；handler 内日志分级接线（1389-1396）遗留（见 12-11 报告） |
| `228b0aa` | fix(predict): 温度化数字偏置重校准恢复 Top8 响应 | `test_digit_bias_recalibration*.py`（21 例） | 12-11 轮已补至模块 100% |
| `b97ee21` | fix(archive): 新增内部断号升级为对账 FAIL | `test_reconcile_*` + handler 接线（12-10 轮） | 已覆盖 |
| `4b9c6a6` / `271d817` / `ddd2aea` | fix(archive): 断号告警降噪 / 内部空洞检测 / 断号闸门 fail_task | `test_reconcile_archive_handler_gap_gate.py` 等 | 已覆盖 |
| `0e2eea5` | chore(quality): 清理源码乱码 + 编码卫生守卫 | 既有编码守卫测试 | 已覆盖（非新增生产逻辑） |
| `23bd497` | chore(gitignore): 纳入 `.trae/skills` | — | 配置变更，无需测试 |
| 其余 `docs(report)` / `test(...)` 提交 | 报告与测试 | — | 文档或已入库测试 |

## 3. 覆盖率前后对比

- 工具口径：pytest + pytest-cov，`--cov=src --cov-report=term-missing:skip-covered`，语句覆盖率；仅定向跑相关用例，未跑全量长耗时套件。
- 基线测量 commit：`8e480a3`（本轮开工 `origin/main`，已含 `10dc0a3` 自带 3 例 `refit` 测试，未含本轮 5 例新增）。
- 补测后测量 commit：`7c51006`（本轮测试提交，已推送并与本地对齐）。
- 测量用例集：`tests/unit/test_calibration_matrix.py` + `tests/unit/test_reconcile_archive_handler_gap_gate.py`。

| 文件 | 基线（8e480a3） | 补测后（7c51006） | 说明 |
|---|---|---|---|
| `src/core/models/calibration_matrix.py` | 77%（174 语句，miss 40） | **79%（174 语句，miss 36）** | `287-289`（`fit_exception`）、`294`（`save_failed`）从 missing 列表消除；`refit_default`（273-295）现 **100% 覆盖** |
| `src/app/_scheduler_task_handlers.py` | 11%（910 语句，定向范围） | 11%（910 语句，定向范围） | 整模块百分比不变（语句基数大），但 missing 区间由 `1558-1683` 直接跳至 `1751`，证明 **1684-1750 已覆盖**，其中含本次接线分支 `1724-1733` |

## 4. 新增测试与结果

本轮新增 5 例（2 例矩阵 + 3 例 handler 接线），均断言真实行为契约与具体返回值，未修改任何生产逻辑。

**`tests/unit/test_calibration_matrix.py`（TestRefitDefault，+2 例）**
- `test_fit_exception_returns_reason_and_keeps_file`：archive 为合法 JSON 但非 dict（`[1,2,3]`）→ `_collect_samples` 抛 `AttributeError`（不被 `fit_from_archive` 仅捕的 `OSError/JSONDecodeError` 捕获）→ 命中 `refit_default` 的 `fit_exception` 分支（287-289），断言 `ok=False`、`reason` 以 `fit_exception:` 开头且含 `AttributeError`、**不落盘**。
- `test_save_failure_returns_save_failed`：monkeypatch `CalibrationMatrix.save` 返回 `False` → 命中 294，断言 `reason == "save_failed"`、含 `meta`、**不得用残缺结果覆盖**（输出文件不存在）。

**`tests/unit/test_reconcile_archive_handler_gap_gate.py`（+3 例 + 夹具隔离）**
- 夹具层在 `calls` 中默认 monkeypatch `src.core.models.calibration_matrix.refit_default` 为成功桩，**隔离所有既有 `gap_ok=True` 用例，避免无参调用写入生产矩阵**（消除 `10dc0a3` 引入的 O-8 生产零写入隐患）。
- `test_refit_success_logs_info_and_completes`：stub 返回 `ok=True` → 断言恰好调用 1 次、`complete_task`（非 `fail_task`）、日志含「校准矩阵已重拟合」与 `n_periods`。
- `test_refit_not_ok_logs_warning_and_still_completes`：stub 返回 `ok=False, reason=not_ready` → 断言主链仍 `complete_task` 不 fail、日志含「校准矩阵重拟合未落盘」与 `not_ready`。
- `test_refit_exception_is_swallowed_and_completes`：stub 抛 `RuntimeError("calib disk full")` → 断言异常被吞、主链仍 `complete_task`、日志含「校准矩阵重拟合失败」与异常消息。

**执行结果**
- 两文件合计 `36 passed`（19 矩阵 + 17 handler），用时 1.86s。
- O-8 生产零写入哨兵：`硬失败项 0 / 共享写槽追加 0 / 观察 0`。
- `ruff check` 两文件：`All checks passed!`。
- 未发现生产缺陷；未修改生产逻辑。

## 5. 提交 SHA

- 测试提交：`7c51006` — `test(calibration): 覆盖 refit_default 降级分支与对账后自动重拟合接线契约（2026-12-12）`（2 files：`tests/unit/test_calibration_matrix.py`、`tests/unit/test_reconcile_archive_handler_gap_gate.py`），已推送 `main`，本地 `HEAD == origin/main` 对齐。
- 推送方式：`git push` HTTPS 在凭据交互阶段不可用（无 SSH 私钥、`gh` 未安装），按任务要求改用 GitHub 接口 `push_files` 写入，随后 `git fetch origin main` + `git reset --soft origin/main` 对齐；对齐后 `git diff origin/main` 对两测试文件无实际差异，`git status` 干净。
- 本报告提交：紧随测试提交的文档提交；远端 HEAD 以 `git rev-parse origin/main` 实测为准。

## 6. 未覆盖遗留项

1. `src/core/models/calibration_matrix.py` 遗留 missing（历史，非本轮新增）：`72-73`、`94-96`、`109`、`135-136`、`150`、`177`、`220-222`、`238-244`、`246-253`、`266`、`305-313`（`load_default` 多分支）、`318-327`（`__main__` CLI）。
2. `src/app/_scheduler_task_handlers.py` 其余任务函数（`27, 50-197, 211-463, ...` 等）整模块覆盖率 11%，为既有遗留；本轮仅闭合对账接线分支。
3. `task_direction_admission_shadow` 日志分级接线（1389-1396，来自 `ecdbdeb`）仍需 M2 影子卡 + 回测器完整夹具，成本高，列遗留（见 12-11 报告）。
4. 本轮仅做定向 pytest + coverage，未执行全量长耗时套件，也未采集全仓覆盖率。
