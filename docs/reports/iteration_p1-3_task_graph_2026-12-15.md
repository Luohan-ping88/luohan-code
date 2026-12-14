# 2026-12-15 P1-3 任务图契约测试 执行报告（第三十五轮）

> 唯一工作副本：`F:\cloud\luohan-code`（git 根目录 `F:\cloud\luohan-code`，`main`）。
> 本地 `F:\PL5` 本轮未读取、未修改、未执行任何命令。
> 数值来源：仓库外只读脚本 `F:\cloud\_sync\r32_task_graph.py`、pytest 输出、`logs/` 运行态与配置；缺失项如实标注。

## 一、本轮选择依据

第 8 节队列在 P2 主线（P2-10 / P2-11 / P2-12）已闭环后，剩余项按序为 P1-1 向量化 → **P1-3 任务图契约** → P1-2 缓存 → P2-4 切 active → P2-5 形态特征跟踪 → P2-10 观察尾款 → P0-6-续 untrack 取证。

选 **P1-3** 的理由（不是"顺手挑简单的"）：

1. `run_full_pipeline` 严格按 `custom_tasks` 顺序执行，而 `DEP-GATE` 只按「上游失败」阻断，**不会等待未完成依赖**。任务图被静默破坏时（少一步 / 成环 / 依赖排在消费方之后）表现为"任务跳过或被阻断"，不显式报错。
2. 既有 `tests/unit/test_scheduler_chain.py` 锁的是 `orchestrator.__init__` 中的**静态旧图副本**（含 `extra_training` / `hyperparameter_tune` 等已删除任务，缺 `reconcile_archive` / `self_evolve`），且对未知任务直接跳过 → 对真实 29 步主链**没有锁定力**。
3. 本轮零生产代码改动，可整文件回滚，符合"影子/可回滚优先"。

## 二、实测证据（仓库外只读脚本 `r32_task_graph.py`）

用真实 `config/scheduler_config_v8.json` 重建主链与依赖图（不写任何仓库文件）：

| 项 | 实测值 |
|---|---|
| 主链步数 | **29** |
| 与线上 `logs/scheduler_v8_status.json::task_chain` 对照 | **逐项相等（equal=True）** |
| 处理器覆盖 | 29/29 在 `task_map`（`_registry` 33 项；未挂链 4 项：`learning_digest` / `lateral_supply` / `signal_pool` / `param_bank`） |
| 依赖键集合 = 主链集合 | 是（无多余、无缺失） |
| 环（DFS 三色） | **0** |
| 依赖指向已关闭任务 | **0** |
| 依赖晚于消费方（顺序违约） | **0** |
| 孤儿任务（除 `data_fetch`） | **0** |

重建出的 29 步（实测顺序）：

```
data_fetch -> process_monitor -> reconcile_archive -> continuous_review -> evaluation
-> optimization -> training -> self_evolve -> incremental_training
-> first/second/third_prediction_verification -> deep_strategy_optimization
-> prediction_preview -> final_prediction -> final_prediction_verification
-> pre_sale_prediction -> research_sweep -> send_report -> signal_gate_sweep
-> horizon_drift_sweep -> oc_decision_sweep -> direction_admission_shadow
-> learning_artifact_sweep -> lockbox_sweep -> learning_contract
-> supervisor_sweep -> auto_action_sweep -> observability_center_sweep
```

**当日日循环佐证（12-15 01:00:07 → 04:58:48，29/29 成功）**：`logs/cycle_timing.json` 逐任务耗时显示 29 个任务全部真实执行，顺序与上表一致（`total_sec=14324.2`；training 9361.4s、evaluation 1066.6s、三次预测验证 891.4/885.9/895.1s、send_report 21.2s）。归档 256 期（2026070–2026335）。

## 三、变更内容

新增 [tests/unit/test_task_graph_contract.py](file:///F:/cloud/luohan-code/tests/unit/test_task_graph_contract.py)（30 例，纯内存构造，`orchestrator=None` ⇒ 不读写任何运行态文件）：

| 组 | 断言 |
|---|---|
| 存在性（4 例） | 生产配置**恰好 29 步且顺序固定**；全关闭配置退化为 16 步核心链；全开启配置 30 步（含 `lateral_supply`）；插入锚点（`process_monitor` 紧跟 `data_fetch`、`continuous_review` 紧跟 `reconcile_archive`、`research_sweep` 紧跟 `send_report` 之前、`observability_center_sweep` 收尾） |
| 处理器覆盖（2 例） | 主链每步都可解析到处理器（缺失即触发启动自检拒绝启动） |
| 依赖图（15 例） | 生产 / 全开 / 全关三套配置 × 五项不变量：键集合等于主链、无悬空依赖、无环、依赖早于消费方、无孤儿 |
| 图语义（3 例） | `send_report` 仅依赖 `pre_sale_prediction`；`learning_contract` 依赖 `self_evolve`+`evaluation` 且在其后；`observability_center_sweep` 晚于 `supervisor_sweep`/`auto_action_sweep`（O-111② `pipeline.healthy` 结构性恒 False 防线） |
| 负对照（6 例） | 人为构造环 / 顺序倒置 / 丢处理器 / 悬空依赖 / 孤儿 / 删链 —— 检查器必须报错，证明门有区分力（非恒真） |

分析文档新增 7.37 节，第 8 节队列第 4 项划掉。

## 四、验证结果

| 项 | 命令 | 结果 |
|---|---|---|
| 新契约 | `pytest tests/unit/test_task_graph_contract.py -q` | **30 passed / 0 failed**（1.81s） |
| 调度相关单测 | `pytest test_scheduler_chain + test_workflow_orchestrator + test_v8_lateral_tasks_guard + test_o109_self_evolve_state_wiring + 新契约 -q` | **72 passed / 0 failed**（3.99s） |
| 聚焦回归 | `pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py tests/e2e/test_full_pipeline.py -q` | **23 passed / 0 failed**（119.91s，927 warnings） |
| 静态检查 | `ruff check tests/unit/test_task_graph_contract.py` | All checks passed |
| 大文件门 | `python scripts/lint/big_file_gate.py --check` | PASS（无增长、无新巨文件） |
| 工作目录边界 | `python scripts/guard/workdir_boundary.py` | `{"ok": true, ...}` |
| 全量 unit / 覆盖率 | 未执行 | 本轮仅新增测试文件，无生产代码改动；全量约 18 分钟，未纳入本轮 |

## 五、三件套

- **等价性**：零生产代码改动。主链 29 步与线上 `task_chain` 逐项相等；当日日循环 29/29 成功、顺序与契约一致。
- **聚焦回归**：上述 72 passed + 23 passed，全部通过。
- **一键回滚**：删除 `tests/unit/test_task_graph_contract.py` 即完全回退（无配置键、无生产调用点、无落盘）。

## 六、诚实声明

本轮是**可维护性 / 正确性护栏**，不改变任何预测数值、排序、权重、门控与调度时点，**不构成预测能力提升证据**。PL5 近 IID，信号上限仍约 +0.4~0.8pp top1。

同时如实说明：本轮盘点**未发现**任务图缺陷（五项不变量实测全通过），因此没有"修复"可交付；契约测试的价值在于把当前正确结构固定住，防止后续改链静默退化。

## 七、下一轮队列（建议顺序）

1. **P1-1 `pl5_basic_patterns` 组向量化**（0.534s / +137 列）：先逐函数计时定位热点，再委托 `src/core/adaptive/pl5_basic_features`，附等价性（列名/数值逐位一致）。
2. **P1-2 `FeatureEngineer` 进程级复用/缓存键含数据指纹**：先影子统计命中率，再切换。
3. **P2-4 `degenerate_model_guard` 影子→active 评审**：需活证据（KL<0.01 模型剔除后融合 NLL/top-k 不退化）达到样本门槛。
4. **P2-5 / P2-10 观察尾款**：形态特征与特征发现按 ~500 期节奏影子重跑，过三门才议接入。
5. **P0-6-续 untrack 可行性只读取证**：证明全新 clone 可运行（data 可重抓 / models 可重训 / 归档可由日志重建）后再动。

**复现命令**：`$env:PYTHONPATH='F:\cloud\luohan-code'; python F:\cloud\_sync\r32_task_graph.py`。
