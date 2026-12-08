# 云端仓库回归测试覆盖补齐（2026-12-08）

## 1. 工作目录校验结果

| 校验项 | 证据 | 结果 |
|---|---|---|
| 执行目录 | `cd F:\cloud\luohan-code` | 通过 |
| 仓库根 | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code` | 通过 |
| 分支基线 | 开工时 `HEAD == origin/main == de886d0` | 通过 |
| 工作目录护栏 | `python scripts/guard/workdir_boundary.py` → `{"ok": true, "root": "F:\\cloud\\luohan-code", "expected_root": "F:\\cloud\\luohan-code", "staged_count": 1, "errors": []}` | 通过 |

- 未读取、修改、创建、删除 `F:\PL5` 下任何文件；未在 `F:\PL5` 执行 git 命令。
- 未提交 `data/`、`models/`、`logs/`、`deliverables/` 运行态改动；仅显式 `git add` 新增测试文件与报告。

## 2. 审查的提交（2026-11-28 ~ 2026-12-08 非文档提交）

| 提交 | 主题 | 对应测试 | 结论 |
|---|---|---|---|
| 4b9c6a6 | 断号告警降噪：已知空洞基线 vs 新增空洞 | `tests/unit/test_archive_internal_gap.py`（+3 例） | 仅覆盖 `check_archive_gap`；`reconcile_all` 分流日志与 `new_internal_gaps` 未覆盖 → **本轮补齐** |
| d539177 | 12-07 轮测试提交（断号闸门 fail_task 接线） | `test_reconcile_archive_handler_gap_gate.py` | 已覆盖 |
| 271d817 | 断号闸门补内部空洞检测 | `test_archive_internal_gap.py` | 已覆盖 |
| 1ad4a26 | 归档写后读回校验 + 断号闸门 | `test_archive_gap_and_write_verify.py` | 已覆盖 |
| 87a5919 | pre_sale 归档源兜底重算 uncertainty_detail | `test_uncertainty_detail_fallback.py` 等 | 已覆盖 |
| ae33ffd（12-06 轮） | 日循环入口主流程 / skill_benchmark 统计原语 | `test_run_cloud_daily_cycle_main.py`、`test_skill_benchmark_primitives.py` | 已覆盖 |
| 其余 12-06 前提交 | 特征发现、drift、保形、TTL、morphology 等 | 各对应 `tests/unit/test_*.py` | 已覆盖（12-06 轮审查） |

- 12-07 至 12-08 的其余提交（`c4cde8f`、`9e1cd03`、`4ad2af5`、`de886d0`）均为 `docs(report)`，不属于本轮审查范围。

## 3. 覆盖率前后对比

- 工具口径：pytest 9.0.2 + pytest-cov 7.1.0 + coverage 7.13.5，`--cov=scripts --cov-report=term-missing`，语句覆盖率。
- 基线测量 commit：`de886d0`（本轮开工 HEAD）。
- 补测后测量 commit：`a475e7f`（本地测试提交；远端等价提交 `0cbecef`，内容一致）。

| 文件 | 基线 | 补测后 | 关键变化 |
|---|---|---|---|
| `scripts/prediction_archive.py` | 41%（639 语句，miss 379） | 41%（639 语句，miss 377） | 缺失行 `1070`、`1077` 消除：`reconcile_all` 的“新增空洞 WARNING / 已知基线 INFO”两个分支已覆盖 |
| `check_archive_gap`（4b9c6a6 新增逻辑） | 已有测试覆盖 | 已有测试覆盖 | 基线过滤逻辑 12-08 提交已自带 3 例 |
| `reconcile_all` 降噪分流（1069-1080） | 0%（未覆盖） | 全覆盖 | 本轮新增 4 例 |

- 基线命令：`python -m pytest tests/unit/test_archive_gap_and_write_verify.py tests/unit/test_archive_internal_gap.py --cov=scripts --cov-report=term-missing` → 21 passed，`prediction_archive.py` 41%（miss 379）。
- 补测后命令：上述两文件 + `tests/unit/test_archive_gap_noise_routing.py` → 25 passed，`prediction_archive.py` 41%（miss 377）。

## 4. 新增测试与结果

新增 `tests/unit/test_archive_gap_noise_routing.py`（4 例），断言真实日志级别与摘要字段：

- 仅已知基线空洞（2026320-2026324）→ `new_internal_gaps == []`，无“新增归档内部断号”WARNING，INFO 含“均为已知基线”；
- 单个新增空洞 2026325 → `new_internal_gaps == [2026325]`，WARNING 文本含“新增归档内部断号 1 期”与期号，且 `gap_ok=True`（不阻断主链）；
- 已知 + 新增混合（缺 2026319/2026320-2026323/2026325）→ `internal_gaps` 6 项、`new_internal_gaps == [2026319, 2026325]`，WARNING 计数为 2；
- 尾部断号与新增内部空洞并存 → `gap_ok=False`、`gaps == [2026327, 2026328, 2026329, 2026330]`、`new_internal_gaps == [2026319, 2026325]`，ERROR “归档断号”仍在（内部空洞不掩盖尾部缺口）。

**执行结果**
- 新增用例独立运行：`4 passed`；O-8 生产零写入哨兵：硬失败 0。
- 与归档既有测试合并：`25 passed`。
- `ruff check` 新增文件：`All checks passed!`。
- 未修改任何生产逻辑；本轮未发现需要修复的生产缺陷。

## 5. 提交 SHA

- 本地测试提交：`a475e7f` — `test(archive): 覆盖断号告警降噪分流（已知基线 INFO / 新增空洞 WARNING）`（1 file, +113）
- 远端测试提交：`0cbecef` — 内容与 `a475e7f` 一致
  - 原因：`git push origin main` 再次在凭据交互阶段挂起超时（设备码认证不可用），按任务要求改用 GitHub 接口写入；
  - 对齐：`git fetch origin main` + `git reset --soft origin/main` 后，本地 `HEAD == origin/main == 0cbecef`，测试文件与远端一致（`git status` 无差异）。
- 本报告提交：紧随 `0cbecef` 的文档提交（远端 HEAD 以 `git rev-parse origin/main` 实测为准）。

## 6. 未覆盖遗留项

1. `scripts/prediction_archive.py` 整体仍为 41%：`reconcile_all` 的匹配渲染路径（1017-1040）、增强更新 `_run_enhancement_updates`（1099-1172）、导出/报告函数（1217-1419）等既有分支仍在覆盖范围外，不属本轮新增提交。
2. `_KNOWN_ARCHIVE_HOLES` 本身的清理/增补属运维流程（队列项 23），无代码行为可测，依赖分析文档登记。
3. 本轮仅做定向 pytest + coverage，未执行全量长耗时套件，也未采集全仓覆盖率。
