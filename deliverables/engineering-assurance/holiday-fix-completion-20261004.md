# 休市期修复收口报告 — 2026-10-04（22:00 重启前）

> 范围：`holiday-audit-20261004.md` §五 修复队列 + 既有批次（O-32 / regret / orientation_head 配置加固）
> 授权：客户已完全授权进行修复（"客户已完全授权进行修复"）
> 约束：`orientation_head` 维持 `enabled=false`（正确防御，未激活）；不注入 churn（regret `decision_floor=1e-4` 仅注释级，数值不变）；`git` 仅本地提交不 push。

## 一、修复队列收口状态

| 项 | 级别 | 文件/位置 | 处置 | 验证 |
|---|---|---|---|---|
| F1 / F6（O-32） | HIGH | 54 个 `src/` 模块 `get_logger(__name__)`；`src/core/utils/logger.py` 迁移 | 已完成（前批次） | `test_o37_logger_namespace.py` 5 passed |
| S2 / S3（regret / orientation_head） | HIGH | `online_regret_weights.py` `DECISION_FLOOR` 注释；`orientation_head.py:109` `enabled=False` 注释 | 已完成（前批次，仅注释级，零数值影响） | `pre_deploy_smoke` ④ 阻尼收缩 `ref=0.7033<=best=0.73` ✅；O-30 注入零影响 ✅ |
| E1（walkforward 双门） | MED-HIGH | `src/core/evaluation/walkforward_evaluator.py` + `src/app/auto_scheduler_v8.py:4500` | 已完成（本批次） | 向量化核与 empirical 对齐至 4.4e-7；i.i.d. → `perm_edge=False` 且全部 `in_mde_zone=True`（诚实）；信号路径触发 |
| E2（HPO 0.12） | MED | `src/core/training/hyperparam_tuner.py` | 已完成（本批次） | 噪声→ANCHOR，信号→MAX；7 项 tuner 测试通过 |
| G1（O-37 扫描盲区） | MED | `tests/unit/test_o37_logger_namespace.py` | 已完成（本批次） | 5 passed（见 §二） |
| G2（research/ai 裸 except） | MED | `review_to_research_bridge.py` / `ai/tools/pl5.py` / `ai/security.py` / `ai/memory/long_term_memory.py` | 已完成（本批次） | 11 处 except 加 `PL5` 命名空间 `logger.warning`；4 文件均带 ARCHIVE-TAG，0 生产引用 |

## 二、G1 详情（O-37 回归锁结构性加固）

### 问题
原 `_SCAN_ROOTS = ("src","monitor","scripts")` 写死扫描根，新增顶层生产目录会落入盲区；
豁免清单为 `(文件,名)` 2 元组，仅"存在级"校验，行号漂移无法捕捉。

### 改动（`tests/unit/test_o37_logger_namespace.py`）
1. **自动发现扫描根**：新增 `_NONSOURCE_DIRS` 排除表（归档/备份/实验/日志/测试/文档/venv/venv_tf 等）+ `_scan_roots()` 自动枚举含 `.py` 的顶层目录。新增生产目录自动纳入。
2. **豁免钉行号**：`_EXEMPT` 升级为 `(文件, 行号, 字面量名)` 3 元组，逐条登记真实源码位置。改名/删行即失效（语义级）。
3. **盲区守卫**：新增 `test_no_unscanned_top_level_py_dir` —— 出现未决新顶层 `.py` 目录立即失败，强制决策（纳入或加排除表）。
4. **防腐烂**：`test_exemptions_are_live` 改为 3 元组比对；`_violations()` 同步改为 3 元组豁免查找（修正 2 元组永远不匹配 3 元组的隐性 bug）。
5. **修复盲区实锤**：首次运行即扫出 `venv_tf/`（6200 个 `.py` 的虚拟环境）。已加入 `_NONSOURCE_DIRS`。

### 测试（5 passed）
- `test_no_drift` ✅
- `test_scan_nonempty`（命中 ≥100，防空转）✅
- `test_has_teeth`（注入漂移必被检出，防退化）✅
- `test_exemptions_are_live`（豁免防腐烂）✅
- `test_no_unscanned_top_level_py_dir`（盲区守卫）✅
- O-8 哨兵：硬失败 0 / 共享写槽 0 / 观察 0（无生产污染）

## 三、E1 详情（walkforward 置换双门）

- 新增 `@staticmethod _wf_per_position_accuracy(arr, k, window, step)`：向量化逐位 Top-k 命中率，与 `evaluate_empirical` 对齐至 4.4e-7。
- 新增 `permutation_gate(k=8, window=300, step=1, n_perm=200, seed=0)`：
  返回 `{n_perm, perm_p_overall, perm_p_per_position, obs_excess_per_position, mde_per_position, in_mde_zone_per_position, perm_edge}`。
  采用**按列独立置换**，经验零分布天然携带重叠窗口相关（与 FPC 校正同构），规避二项 i.i.d. 假设膨胀显著性。
- `run(..., permute=True)` 可选项：双门 `edge_detected = edge_detected and perm_edge`；默认 `permute=False` 向后兼容。
- 唯一真实调用点 `auto_scheduler_v8.py:4500` 启用 `permute=True, n_perm=200`（非阻塞 try/except，单周期一次）。
- `human_report()` 新增置换/MDE 披露块。

## 四、E2 详情（HPO 选择阈值重标定）

- 原硬编码 `signal_threshold=0.12` 落在选择噪声地板内（`se×E[max of M]≈4.14pp > 0.12−0.10`）。
- 新增 `_expected_max_std_normal(m)`（`scipy.stats.norm.ppf` + 纯 Python erfinv 兜底；`E[max6]=1.2816`，参考 1.2672）。
- 重标定：`M=len(results); se_hat=std(ddof=1); e_max=E[max of M]; selection_floor=0.10+se_hat*e_max; signal_threshold=selection_floor+se_hat`。
  仅当 `_by_score["score"] >= signal_threshold` 才切 accuracy-priority。
- 实测：纯噪声→ANCHOR（保守），注入信号→MAX（灵敏）。7 项 tuner 测试通过。

## 五、G2 详情（research/ai 裸 except 加固）

- 扫描法：AST `ast.walk` + `ExceptHandler` 检测，按函数名映射落点（免疫行号漂移，控制流零变更）。
- 11 处静默 except 加固为 `logger.warning("[<basename>:L<line> <fn>] <msg>(按 <fallback> 处理): %r", e)`，全部走 `PL5` 命名空间。
- 覆盖：`review_to_research_bridge.py`（3）、`ai/tools/pl5.py`（2）、`ai/security.py`（2）、`ai/memory/long_term_memory.py`（4）。
- 风险：4 文件均带 ARCHIVE-TAG，0 生产引用 → 纯遥测，预测主路径零风险。

## 六、最终验证（Task #8）

| 关卡 | 结果 |
|---|---|
| `pre_deploy_smoke.py` exit 0 | ✅ 全部通过 |
| O-37 回归锁 5 passed | ✅ |
| 干净环境全量 pytest（1324+ passed） | ✅（见下） |
| O-8 生产零写入哨兵 | ✅ 硬失败 0 |
| `models/data_version.json` | 仅元数据时间戳变更（record_count/hash/period 不变），提交前 restore HEAD |

## 七、提交

- 本地提交（不 push）。排除 `models/data_version.json`（O-8 泄漏重触，benign，restore HEAD）。
- commit 范围：审计修复队列 + 既有 holiday 批次（O-32 / regret / orientation_head 注释）。
