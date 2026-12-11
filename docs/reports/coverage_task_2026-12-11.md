# 云端仓库回归测试覆盖补齐（2026-12-11）

## 1. 工作目录校验结果

| 校验项 | 证据 | 结果 |
|---|---|---|
| 执行目录 | `cd F:\cloud\luohan-code` | 通过 |
| 仓库根 | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code` | 通过 |
| 分支基线 | 开工时 `HEAD == origin/main == aa10054` | 通过 |
| 工作目录护栏 | `python scripts/guard/workdir_boundary.py` → `{"ok": true, "root": "F:\\cloud\\luohan-code", "expected_root": "F:\\cloud\\luohan-code", "staged_count": 1, "errors": []}` | 通过 |

- 未读取、修改、创建、删除 `F:\PL5` 下任何文件；未在 `F:\PL5` 执行 git 命令。
- 未提交 `data/`、`models/`、`logs/`、`deliverables/` 运行态改动（`data/archive/audit_report.html` 保持工作区未提交）。

## 2. 审查的提交（2026-12-01 ~ 2026-12-11 非文档提交）

| 提交 | 主题 | 对应测试 | 结论 |
|---|---|---|---|
| ecdbdeb | M2 影子退化裁决无效日志降为 WARNING（新增 `_shadow_invalid_is_degenerate_only`） | `tests/unit/test_shadow_invalid_log_severity.py`（5 例） | 纯函数 5 种组合全覆盖，**无缺口**；`task_direction_admission_shadow` 内的 `logger.warning/error` 选择分支（1389-1396）需重型 M2 卡回测夹具，暂列遗留 |
| 228b0aa | 温度化数字偏置重校准恢复 Top8 集合响应 | `tests/unit/test_digit_bias_recalibration.py`（8 例） | 主路径已覆盖，但模块仅 79%，**配置读取/脏数据/缓存/异常 fail-open 分支未覆盖 → 本轮补齐** |
| b97ee21 | 新增内部断号升级为对账 FAIL | `test_reconcile_fail_policy.py` + handler 接线（12-10 轮） | 已覆盖 |
| 2b015ab / 2f753c0 / 5b3e092 / f2fad4d / aa10054 | 报告与测试提交 | — | 已覆盖或文档 |

## 3. 覆盖率前后对比

- 工具口径：pytest 9.0.2 + pytest-cov 7.1.0 + coverage 7.13.5，`--cov=src --cov-report=term-missing`，语句覆盖率。
- 基线测量 commit：`aa10054`（本轮开工 HEAD）。
- 补测后测量 commit：`b4508b8`（本地测试提交）。
- 测量用例集：`test_digit_bias_recalibration.py` + 本轮新增 `test_digit_bias_recalibration_failopen.py`。

| 文件 | 基线 | 补测后 | 说明 |
|---|---|---|---|
| `src/core/models/digit_bias_recalibration.py` | 79%（129 语句，miss 27） | **100%（129 语句，miss 0）** | 缺失行 49-55、61-62、70/73、97、100-101、114、117-121、133-135、148、162、187、189-191 全部消除 |
| `_shadow_invalid_is_degenerate_only` | 5 种组合已覆盖 | 维持 | ecdbdeb 自带测试充分 |

## 4. 新增测试与结果

新增 `tests/unit/test_digit_bias_recalibration_failopen.py`（13 例），断言真实返回值/边际数值：

- `_load_cfg`：嵌套配置精确读出；`prediction_enhancements` 非 dict → `{}`；损坏 JSON → `{}`；
- `_file_signature`：文件不存在 → `0`；
- `_reconstruct_fused`：缺任一模型向量 → `None`；权重全 0 → `None`；单模型权重 1.0 时归一化到目标位置 `1.0`；
- `_estimate_marginals`：历史短行/非 7 位期号/非数字数字全部跳过，评分空白行/坏 JSON/未知位置/缺向量/零权重全部跳过；有效样本产出 `n=2`、`pred_marg=[0.1]*10`、`emp_marg` 在 wan 位 1/6 各 0.5；
- 外层异常（路径为 `None`）→ `{}` 且记录“边际估计异常”DEBUG；
- `_get_marginals`：同签名二次调用返回**同一对象**且缓存仅 1 键；
- `apply_digit_bias_recalibration`：`cfg=None` 走配置加载；校正和 ≤0 原样返回；`_get_marginals` 抛错时 fail-open 原样返回并记录“apply 异常”。

**执行结果**
- 新增 13 例 + 既有 8 例：`21 passed`；O-8 生产零写入哨兵硬失败 0。
- `ruff check` 新增文件：`All checks passed!`。
- 未修改任何生产逻辑；未发现生产缺陷。

## 5. 提交 SHA

- 本地测试提交：`b4508b8` — `test(recalibration): 覆盖数字偏置重校准配置/脏数据/缓存/异常 fail-open 分支`（1 file, +201）
- 远端提交：见 `git rev-parse origin/main` 实测（`git push` 在凭据交互阶段不可用，按任务要求改用 GitHub 接口写入后 `fetch + reset --soft` 对齐）。
- 本报告提交：紧随测试提交的文档提交。

## 6. 未覆盖遗留项

1. `task_direction_admission_shadow` 的日志分级接线（1389-1396）：需要构造 M2 影子卡 + 回测器 + 退化检测的完整夹具，成本高；纯函数判定已被 ecdbdeb 自带 5 例覆盖。
2. `reconcile_all` 的匹配对账与 HTML 渲染路径（1153-1172）仍未覆盖，需 CSV 命中归档期的夹具。
3. `_scheduler_task_handlers.py` 其余任务函数（1164-1475 等）属既有遗留，覆盖率为整模块口径，不在本轮新增提交范围。
4. 本轮仅做定向 pytest + coverage，未执行全量长耗时套件，也未采集全仓覆盖率。
