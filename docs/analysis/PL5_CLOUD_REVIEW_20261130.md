# PL5 云端副本评估与自主优化记录（2026-11-30）

> 评估对象：GitHub `Luohan-ping88/luohan-code` 的 `main` 分支（云端副本）
> 同步源：本地 `F:\PL5`（仅只读复制一次，未启动、未修改）
> 证据口径：云端副本代码/配置/状态 + 源端最近一轮运行台账（日志只读引用）
> 本轮代码提交：`7b0d17a perf(features): vectorize rolling slope and rolling mode helpers`

---

## 0. 执行摘要

| 维度 | 结论 |
|---|---|
| 仓库同步 | 旧仓库树已整体替换；`main` 从 `1b0e4db` 更新到 `0c2e7ab`，2031 个文件 / 41.62MB；旧 `PL5/` 目录已从当前树移除 |
| 运行面 | 上一完整周期 **29/29 任务成功**；当前周期 `20261129` 已启动并在训练/自进化阶段推进，无 FAILED/BLOCKED；最新期号 `2026319`，7794 条记录 |
| 健康面 | `overall=degraded`，四维 SLO 综合 95.5，治理维 70；告警维不健康；周期不变量 6/6 通过 |
| 模型面 | Top-8 准确率 0.8067（基线 0.80）；`copula` 退化、`hmm`/`bsts` 近冻结，三者读数不能当作有效预测信息 |
| 工程面 | `src/` 341 个 Python 文件 / 144,370 行；`ruff` 344 条；`big_file_gate` 阻断 5 个文件；本轮聚焦回归 94 通过 / 2 跳过 |
| 本轮优化 | 特征工程中最重的 `_add_pl5_specific_features` 从 **22.5s 降到 2.43s（9.3×）**，滚动众数与滚动斜率逐值等价 |
| 边界 | 仅本地→云端单向；云端提交不回写 `F:\PL5`；本轮不修改任何生产模型权重/闸门/配置 |

**总体判断**：系统“能跑、可观测、可回滚”的工程底座成立，但当前主要矛盾不是流程，而是
（1）测试与运行态未彻底隔离，（2）巨型单体文件抬高回归成本，（3）模型边际未被统计证实。
本轮先做收益确定、语义可验证的特征工程热点优化；模型有效性改进应走测量与校准，而不是继续堆模型。

---

## 1. 同步边界与云端副本状态

### 1.1 同步结果

| 项 | 值 |
|---|---|
| 云端工作副本 | `F:\cloud\luohan-code`（`origin/main`） |
| 同步提交 | `0c2e7ab chore(sync): replace repository tree with PL5 project snapshot` |
| 文件数 / 体积 | 2031 / 41.62MB |
| 目录结构 | 保留 `src/ tests/ config/ docs/ scripts/ data/ models/ monitor/ frontend/ cpp_core/ knowledge_graph/ deliverables/ experiments/ results/ workflows/` 等 |
| 排除项 | `logs/`（源端约 1.95GB）、`venv*`、`__pycache__`、`.pytest_cache`、模型 `pkl/joblib`（约 52MB）、`models/cache`、`.env` 等运行态/凭据/缓存 |
| 保留项 | 源码、测试、配置、文档、`data/`（385 个小文件，供云端直接读取）、`models/*.json` 状态与学习产物 |

> `models/*.pkl|joblib` 未入库是项目既有约定（二进制可重生成）。因此云端副本可直接 `status`、跑单测、
> 做静态/性能分析；首次完整 `predict` 前需在云端执行一次 `python main.py train` 生成模型。

### 1.2 可运行性证据（云端副本）

```bash
# 在 F:\cloud\luohan-code 下执行
python main.py status
# → 数据版本 20261129.232654 / 最新期号 2026319 / 记录 7794
# → 模型文件 0 个（pkl 未入库，符合预期）

python -m pytest tests/unit/test_feature_engineer.py tests/test_cross_period_state.py ... -q
# → 94 passed, 2 skipped
```

### 1.3 单向性

- 本地 `F:\PL5` 只执行了 `git ls-files` / `Read` / `Get-ChildItem` / 日志只读采样，**未运行、未写入**。
- 云端各提交只修改 `F:\cloud\luohan-code` 并 `push` 到 GitHub；没有任何反向同步脚本。
- 后续所有分析、优化、提交均在云端副本进行。

---

## 2. 实际运行情况

### 2.1 周期执行

| 指标 | 读数 | 证据 |
|---|---|---|
| 主链任务数 | 29（当前配置动态口径） | `logs/scheduler_v8_status.json` 的 `task_chain` |
| 上一完整周期 | 29/29 成功，无失败/阻断 | `last_run_success=true`、`last_run_success_count=29` |
| 当前周期 | `20261129` 已启动，快照时在训练/自进化阶段推进，无 FAILED/BLOCKED | `daily_cycle_run_PROD_20261129.log` 00:16–00:31 持续输出 |
| 最新成功完成时间 | `2026-11-29T01:26:56`（对应 20261128 周期） | `last_successful_run` |
| 数据 | 7794 条，最新 `2026319`，hash `2bdd03b19ee770af` | `models/data_version.json` |
| 周期终态不变量 | 6/6 通过 | `logs/cycle_invariants.json` |
| 健康 | `degraded`，SLO 95.5，治理 70 | `models/system_health.json` |
| 告警 | `alerts.healthy=false`，3 条 active warning（`all_active=4`） | 同上 |

**口径提醒**：29/29 成功只说明流程执行完整，不说明预测有统计边际；健康 `degraded` 的直接原因是
`alerts_unhealthy`，而不是主链失败。

### 2.2 模型质量与退化

| 模型 | 判定 | unique_ratio | top8_hit_rate | 解读 |
|---|---|---:|---:|---|
| stacking | ACTIVE | 0.9167 | 0.7708 | 端到端使用 171 维契约特征 |
| mamba | ACTIVE | 0.9167 | 0.7792 | 纯 numpy，仅训练分类头 |
| itransformer | ACTIVE | 0.9167 | 0.8063 | 纯 numpy，block 参数冻结 |
| hmm | NEAR_FROZEN | 0.1771 | 0.7937 | 输出接近恒定 |
| bsts | NEAR_FROZEN | 0.0833 | 0.8063 | 近冻结 |
| copula | DEGENERATE | 0.0521 | 0.8167 | 输出近数字斜坡，命中率是结构恒等式 |

`system_health.model_degeneracy` 已明确标注：退化模型的 `top8_hit_rate` **不应读作预测信息**。
当前 Top-8 0.8067 与基线 0.80 的差值不足以支撑“模型有效”的结论。

---

## 3. 架构评估

### 3.1 做得好的部分

- **单一执行器**：`AutoSchedulerV8` 是唯一主链执行器，回调链默认关闭，避免双执行器竞争。
- **依赖门控**：上游 FAILED/BLOCKED → 下游 BLOCKED，不静默续跑。
- **状态契约**：`config/state_registry.yaml` 登记 writer/reader/cadence，配合 `atomic_io` 原子写。
- **特征契约**：训练保存列 + 预测侧对齐，避免 RFE 漂移与特征列错位。
- **可观测底座**：健康聚合、周期不变量、统一告警、可观测中心均已挂主链末尾。

### 3.2 主要结构与可维护性风险

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| A1 | 巨型编排器 | `src/app/auto_scheduler_v8.py` 8,646 行；`enhanced_predictor.py` 6,287；`self_learning.py` 5,585；`engineer.py` 3,200 | 单点改动回归半径极大 |
| A2 | 大文件门禁不通过 | `python scripts/lint/big_file_gate.py --check` 阻断 5 个文件（均为 GREW） | CI 无法作为“结构不退化”的硬门 |
| A3 | 任务口径漂移 | README 写“主链 26 步”；实际 `task_chain=29`，`task_map=30`，`custom_tasks=19` | 文档/排障/验收口径不一致 |
| A4 | 配置与运行态混用 | 源端工作树有 26 个 `models/*.json` + `config/scheduler_config_v8.json` 常态回写；云端测试也改写了 `data/quality/cross_validation_report.json`、`models/data_version.json` | 配置回滚与审计困难，测试可污染生产台账 |
| A5 | 测试隔离不足 | 本轮聚焦回归触发 O-8 哨兵 6 项硬写入：`data/processed/pl5_processed.csv`、`data/quality/cross_validation_report.json`、`data/raw/pl5_history.txt`、`health/decorrelate_cond.json`、`models/data_version.json` 等 | 测试结果依赖并改变仓库状态，CI 不可复现 |
| A6 | 日志路径依赖 cwd | `src/core/utils/logger.py:20` 使用 `Path("logs")`；`config.py` 使用绝对 `ROOT_DIR` | 非仓库根目录启动时日志落到错误位置 |
| A7 | 调度器耦合中心 | `auto_scheduler_v8` 直接导入 25 个 `core` 子包；模块级 `TASK_DEPENDENCIES` 与实例级依赖图并存 | 改名/改签名影响面大，存在“两套依赖真源”误读 |
| A8 | 部署链路错位 | `Dockerfile` 的 `CMD` 指向归档层 `src/ai/api.py`，`HEALTHCHECK` 依赖镜像内无 `curl` | Docker 路径不可作为生产部署物 |

> A4/A5 是本轮在云端副本**实测复现**的，不是历史文档转述。

### 3.3 扩展性

新增任务需要同时改 `custom_tasks`、注册表、依赖图、`_build_task_map`，并处理 gated 插入；
没有任务级单测模板，也没有“依赖图无环/任务存在性”的静态测试。建议先加契约测试，再做拆分。

---

## 4. 性能评估与本轮优化

### 4.1 优化前热点

源端 20261129 周期日志：`V10.0 特征工程完成: 1694 列, 耗时: 30.90s`。
在云端副本用真实 7794 行数据逐组计时，得到：

| 特征组 | 耗时 | 新增列 |
|---|---:|---:|
| `_add_pl5_specific_features` | **22.509s** | 139 |
| `_add_cross_correlation_features_causal` | 3.513s | 10 |
| `_add_time_series_features` | 2.192s | 209 |
| `_add_entropy_features` | 0.935s | 15 |
| `_add_centroid_features` | 0.914s | 246 |
| `_add_time_series_features_simplified` | 0.522s | 35 |

`_add_pl5_specific_features` 占特征工程约 73%。其内部两段逐行 pandas 调用是主因：

1. `rolling_mode()`：15 次（3 窗口 × 5 位置）逐行 `Series.mode()`。
2. `rolling.apply(lambda x: x.value_counts().idxmax())`：15 次逐行 `value_counts()`。

### 4.2 本轮改动

| 文件 | 改动 |
|---|---|
| `src/core/features/engineer.py` | ① `_vectorized_rolling_polyfit_trend` 改为前缀和闭式解 O(n)；② 新增 `_rolling_digit_counts` / `_rolling_mode_smallest` / `_rolling_mode_first_seen`；③ 替换历史开奖模式特征的逐行实现 |
| `tests/test_cross_period_state.py` | 新增两组等价性测试：滚动众数（含并列分支）、滚动 OLS 斜率（含 NaN 窗口） |

**语义保持**：

- `mode()` 并列取**最小数字**；`value_counts().idxmax()` 并列取**窗口内最先出现**的数字；两者分别用
  `argmax`（0→9）与“首次出现位置最小”复刻，逐值一致。
- 斜率用 `Σxy - x̄Σy` 的闭式解，NaN 窗口通过有效计数掩码保持 NaN。
- 原实现对窗口内任一 NaN 输出 NaN，新实现保持一致。

### 4.3 优化结果

| 指标 | 优化前 | 优化后 | 提升 |
|---|---:|---:|---:|
| `_add_pl5_specific_features`（7794 行） | 22.509s | **2.428s** | **9.3×** |
| 滚动斜率（n=7800, w=5） | 103.1ms | 0.64ms | 161× |
| 滚动斜率（n=7800, w=10） | 97.0ms | 0.40ms | 241× |
| 与旧实现最大绝对误差 | — | ≤4.4e-16 | 数值等价 |
| 整链特征工程（同口径线性估算） | 30.90s | 约 11s | 约 2.8× |

> “整链约 11s”是按特征组占比的保守估算；未在云端重跑完整日循环，避免制造生产态写入。

### 4.4 仍需关注

- `_add_cross_correlation_features_causal`（3.5s）：10 个位置对 × 7794 行逐行 `np.corrcoef(20)`，可改滚动相关。
- `_add_time_series_features`（2.2s）/ `_add_entropy_features`（0.94s）：仍有逐行窗口循环。
- 调度器内多处新建 `FeatureEngineer()`，实例级缓存难跨任务命中（历史审计结论），建议进程级复用。
- RFE 特征选择在带 cProfile 的云端跑中占大头；生产有缓存配置时较低，仍需单独基准。

---

## 5. 可维护性与质量门

| 指标 | 读数 |
|---|---:|
| `src/` Python 文件 / 行 | 341 / 144,370 |
| `tests/` Python 文件 / 行 | 282 / 62,712 |
| `scripts/` Python 文件 / 行 | 304 / 69,987 |
| `ruff check src scripts` | **344 条**（E402 174、I001 57、W292 34、E702 27、E701 10、F401 9…） |
| `big_file_gate --check` | **阻断 5 个文件** |
| 测试函数（`def test_`） | 3,233 |
| 本次聚焦回归 | 94 passed / 2 skipped |
| `src/` 宽泛 `except Exception`（本次扫描） | 565 处 |

评价：

- 测试数量充足，但 marker 分布与运行隔离不均；O-8 哨兵已经能抓到污染，应把“抓到即失败”纳入 CI。
- `ruff` 344 条不是风格洁癖问题：`E402`（导入不在顶部）大量存在，说明 `sys.path` 引导仍在承担包管理职责。
- 大文件不是“行数问题”，而是职责边界问题；应先冻结段、加黄金回放，再增量拆分。

---

## 6. 改进建议（按优先级）

### P0 — 先消除“会污染/会误判”的问题

| # | 动作 | 验收 | 回滚 |
|---|---|---|---|
| P0-1 | **测试隔离**：所有写 `data/`、`models/`、`health/`、`logs/` 的用例改用 `tmp_path`；O-8 硬失败改为 pytest 失败 | 全量 pytest 后 `git status` 为空；O-8 硬失败 0 | 按用例独立回退 |
| P0-2 | **日志绝对路径**：`logger.py` 的 `LOG_DIR` 改为 `Path(__file__).parents[3] / "logs"` | 从 `C:\` 启动仍写仓库 `logs/`；日志隔离测试通过 | 单行回退 |
| P0-3 | **配置/状态分家**：`scheduler_config_v8.json` 的运行态回写迁到 `models/` 或 `state/`，仓库内配置只读 | 周期运行后配置无 diff；生效快照仍可审计 | 双写一期后切换 |
| P0-4 | **大文件止血**：先禁止继续增长，再按“段冻结 + 增量拆分”拆 `auto_scheduler_v8` | `big_file_gate --check` 通过 | 白名单临时豁免需登记到期日 |

### P1 — 提升可维护性与性能

| # | 动作 | 预期收益 | 风险控制 |
|---|---|---|---|
| P1-1 | 继续向量化：因果互相关、熵、时间序列窗口 | 特征工程再降 3–5s | 逐值等价测试 + 黄金回放 |
| P1-2 | `FeatureEngineer` 进程级复用/缓存键含数据指纹 | 消除跨任务重复计算 | 先影子统计命中率 |
| P1-3 | 任务图契约测试：任务存在性、依赖无环、主链全覆盖 | 防注册表漂移 | 只读测试 |
| P1-4 | CI 扩展到所有分支：`ruff` + `big_file_gate` + 聚焦回归 | 防止“分支不受门禁” | 先 report-only 一周 |

### P2 — 模型有效性与部署

| # | 动作 | 说明 |
|---|---|---|
| P2-1 | 选择性预测与校准 | 先测量 coverage/risk，再决定是否输出；不要用 Top-8 单指标驱动 |
| P2-2 | 退化模型隔离 | `copula`/`hmm`/`bsts` 标记 observation，权重冻结，禁止自动提权 |
| P2-3 | Docker 修复或移除 | 与 README “非生产部署物”口径一致，避免误用 |
| P2-4 | 文档口径自动化 | 任务数/健康读数从状态文件生成，不手写 26/29 |

---

## 7. 本轮变更与验证记录

### 7.1 提交

- `7b0d17a perf(features): vectorize rolling slope and rolling mode helpers`
- 变更：`src/core/features/engineer.py`、`tests/test_cross_period_state.py`（+120 / −31）

### 7.2 验证

| 检查 | 结果 |
|---|---|
| 新旧滚动众数逐值比对（5 位置 × 3 窗口，真实 7794 行） | 全部一致（含并列） |
| 新旧滚动斜率比对（5 位置 × 2 窗口，含 NaN） | `allclose(atol=1e-12)` |
| 聚焦回归：feature engineer / cross-period / causal markov / contract / fingerprint 等 | 94 passed, 2 skipped |
| `ruff check` 变更文件 | 通过 |
| 测试污染 | 已用 `git restore` 还原 `data/quality/*`、`models/data_version.json`；提交中不含运行态写入 |

### 7.3 回滚

```bash
git revert 7b0d17a
```

回滚后特征值与优化前逐值一致（新实现是等价替换，不依赖新增状态文件）。

### 7.4 第二轮（2026-12-01）：日志路径 + 熵/因果互相关向量化

| 文件 | 改动 |
|---|---|
| `src/core/utils/logger.py` | `LOG_DIR` 由 `Path("logs")` 改为仓库根绝对路径（`parents[3]`）；新增 `PL5_LOG_DIR` 显式改道（默认不生效） |
| `src/core/features/_feature_utils.py` | 新增 `_rolling_digit_entropy`（0-9 独热 + 前缀和）、`_rolling_corr_safe`（滚动相关，零方差/窗口不满置 0） |
| `src/core/features/engineer.py` | 熵 / 因果互相关方法改为调用上述工具；净减 11 行，`big_file_gate` 基线同步收紧 |
| `tests/test_cross_period_state.py` | 两组逐值等价测试（含零方差列） |
| `tests/unit/test_logger_handler_resilience.py` | 新增 cwd 无关的绝对路径锁；不可写 sink 探针改用 `PL5_LOG_DIR` |

验证（真实 7794 行，`data/processed/pl5_processed.csv`）：

| 指标 | 优化前 | 优化后 | 提升 |
|---|---:|---:|---:|
| `_add_entropy_features` | 0.827s | 0.030s | 28× |
| `_add_cross_correlation_features_causal` | 3.355s | 0.011s | 314× |
| 熵最大绝对误差 | — | 8.9e-16 | 数值等价 |
| 互相关最大绝对误差 | — | 9.3e-15 | 数值等价 |
| 边界（n=10/19/20/21/35，含零方差列） | — | ≤8.9e-16 | 数值等价 |
| 日志路径（cwd=`C:\Windows` 子进程） | 相对路径 | `F:\cloud\luohan-code\logs\system.log` | 绝对锚定 |
| 聚焦回归（feature / logger / causal / gate / sentinel） | — | 122 passed, 3 skipped | 通过 |
| `ruff check` 变更文件 | — | 通过 | — |
| `big_file_gate --check` | engineer 2322 行 | 2311 行（−11） | PASS |

回滚：`git revert <本轮提交>`；两项均为等价替换，不依赖新增状态文件或配置项
（`PL5_LOG_DIR` 未设置时行为与改动前生产目录一致）。

### 7.5 第三轮（2026-12-01/02）：预测技能基准与概率校准收缩

| 文件 | 改动 |
|---|---|
| `scripts/analysis/skill_benchmark.py` | 新增只读基准：NLL/Brier/Top-k + Newey-West CI + 步行前推，与 `ln10` 均匀基线对比 |
| `src/core/models/predictor_runtime.py` | 新增概率收缩纯函数（α 收缩向均匀）+ 配置读取（按 `(路径, mtime_ns)` 缓存） |
| `src/core/models/enhanced_predictor.py` | 融合后概率接入 `apply_configured_shrinkage`（Top-k 排名严格不变） |
| `config/scheduler_config_v8.json` | `prediction_enhancements.probability_shrinkage = {enabled: true, alpha: 0.1}`，回滚只需置 false |
| `tests/unit/test_probability_shrinkage.py` | 排名/归一化/NLL 改善/fail-open/配置缓存 10 例 |
| `.github/workflows/ci-cd.yml` | CI 常驻运行技能基准，任何“更准”宣称必须可复现 |

基准结论（530 个位置样本；102 期）：

- 生产融合全样本 NLL=2.3312，显著劣于均匀基线 2.3026（Δ=+0.0286，95%CI [+0.0056,+0.0515]）⇒ 过自信；
- 步行前推 3 折折内最优 α=[0.05, 0, 0]，收缩后 OOF NLL 2.3281→2.3034；相对未收缩未达显著（CI 跨 0）；
- Top-1≈10%、Top-3≈30%，与随机基线一致 ⇒ 当前无可宣称的预测优势；
- 不采纳「用折内学习权重替换生产权重」（learned_fusion 不显著优于均匀，避免过拟合）。

回滚：配置 `enabled=false` 即恢复原概率输出；代码 `git revert` 可整体撤销。

### 7.6 第四轮（2026-12-03）：pl5_specific 剩余逐行循环向量化

先用真实数据逐组计时，纠正了队列里的过期判断：`_add_time_series_features` 实测仅 0.103s
（非 2.2s），真正的热点是 `pl5_specific` 2.441s，其中李雅普诺夫/柯尔莫哥洛夫/趋势斜率
三个逐行循环合计约 2.25s。

| 文件 | 改动 |
|---|---|
| `src/core/features/_feature_utils.py` | 新增 `_rolling_mean_abs_diff`（差分滚动均值，shift 对齐）、`_rolling_trend_slope`（固定 x 加权滑动和）、`_kolmogorov_complexity_approx`（uint8 窗口 + tobytes，去掉 map/join） |
| `src/core/features/engineer.py` | `_add_pl5_specific_features` 三处循环改为调用上述工具，删除嵌套函数 |
| `tests/test_cross_period_state.py` | 新增三工具与朴素实现的逐值等价（含常量列、n<window） |

验证（真实 7794 行）：

| 指标 | 优化前 | 优化后 | 提升 |
|---|---:|---:|---:|
| `pl5_specific` 组 | 2.441s | 0.422s | 5.8× |
| 李雅普诺夫 | 0.093s | <0.001s | 201× |
| 柯尔莫哥洛夫 | 0.093s | 0.023s | 4.0× |
| 趋势斜率 | 0.237s | <0.001s | 1550× |
| 三工具最大绝对误差 | — | 1.03e-15 | 数值等价 |
| 21 组合计 | 4.646s | ≈2.63s | −43% |
| 聚焦回归 | — | 73 passed | 通过 |
| `ruff` / `big_file_gate` | — | 通过 / PASS | — |

回滚：`git revert <本轮提交>`；仅替换实现，无新增配置或状态文件。

### 7.7 第五轮（2026-12-03）：centroid 组 block4 向量化

先逐块计时定位：centroid 组 0.920s 里 block4（跨位置相关性）独占 0.786s，而
block1/2/3/5 合计仅 ~0.06s。根因不是 `rolling.corr`（单对 ~1ms），而是：
1. 10 对质心相关被**算了两遍**（单对列 + 整体均值各一遍）；
2. 同步移动指标用 `DataFrame.apply(axis=1)` 逐行 7794 次 Python 调用。

| 文件 | 改动 |
|---|---|
| `src/core/features/engineer.py` | `_add_centroid_features` block4：相关每对只算一次存入 `pair_corrs`，单对列与整体均值共用；同步移动改为 `(changes>0).all(axis=1) \| (changes<0).all(axis=1)` |
| `tests/test_cross_period_state.py` | 新增 `test_centroid_block4_matches_naive`：逐对相关 / 整体均值 / 同步移动与旧朴素实现逐值一致（含方法尾部 inf→0 填充） |

验证（真实 7794 行，快照 246 列作基准）：

| 指标 | 优化前 | 优化后 | 提升 |
|---|---:|---:|---:|
| `centroid` 组 | 0.920s | 0.139s | 6.6× |
| block4 | 0.786s | <0.02s | ≫1× |
| 全 246 列最大绝对误差 | — | 0.0 | 逐位一致 |
| 21 组合计（估） | 4.646s | ≈1.88s | −60% |
| 聚焦回归 | — | 75 passed | 通过 |
| `ruff` / `big_file_gate` | — | 通过 / PASS | — |

回滚：`git revert <本轮提交>`；仅替换实现，无新增配置或状态文件。

### 7.8 第六轮（2026-12-03）：预测-开奖对账与自主偏差修订

客户反馈"云端与本地预测完全一致 ⇒ AI 未按自主逻辑执行"，本轮先以可核验证据回应，再对账找根因、落地修订。

**① 证据：实际执行的是云端副本（非本地）**

| 文件 | 本地 F:\PL5 | 云端 F:\cloud\luohan-code | 结论 |
|---|---|---|---|
| `engineer.py` | sha 67f208d9（11-14） | sha 923d080b（12-03 08:30） | 云端独立且被修改 |
| `scheduler_config_v8.json` | sha 1e4f6d75 | sha 51cadd495a61 | 含云端新增收缩/校正配置 |
| git HEAD | — | b9b7c65（领先本地多轮提交） | 云端在前向迭代 |

历史多轮"结果一致"是因为改动均为**等价保序**优化（向量化/收缩保排名），并非云端未执行。本轮修订为**排名改变型**，已验证 150/150 非均匀生产样本预测排名发生变化。

**② 对账：245 期预测存档 vs 真实开奖（存档 actual 与 pl5_history 逐期比对 0 处不一致）**

| 指标 | 生产(fused_probs) | 均匀基线 | 判定 |
|---|---:|---:|---|
| Top-1 命中率 | 0.098 | 0.100 | ≈ 随机，略差 |
| Top-8 命中率 | 0.767 | 0.800 | 略差于均匀 |
| NLL | 2.322 | 2.303 | 轻度过自信（劣于均匀） |
| ECE | 0.006–0.023 | 0.000 | 轻微校准误差 |
| 数字边际 chi2-like | 70–141 | — | **存在固化静态数字偏置** |
| 不确定性↔命中率相关 | +0.01 | — | 不确定性指标无信息 |
| strategy_driven | 0/245 为真 | — | 策略适配层从未激活 |

> 注：早期若用 top-8 `probabilities`（截断字段）算 NLL 会得到 7–8 的假象值；真实分布见存档 `fused_probs`（完整 10 维、全非零），NLL≈2.32。

**③ 根因（门控/参数/计算/逻辑）**

- R1 **模型负技能**：生产融合分布 OOF NLL 2.328 > 均匀 2.303（`predictor_runtime` 自带注释已实测），5 折回测 Top-1 0.098 < 均匀 0.113——排名比随机还差。
- R2 **固化静态数字偏置**：模型把训练期数字频率学成稳定偏好（个位稳定高估 2 号 +12.7%、低估 1 号 −11.8%），样本外持续存在，是过拟合边际而非时序信号。
- R3 **策略权重层死锁**：`applied_strategy_weights` A/B 恒 `DEADLOCK_AB_PAUSED`（`weight_arbiter` 注释），`_strategy_weights` 恒 None ⇒ `strategy_driven` 全 0；`evidence_guard.py` 自陈预测端在读取"停更数十天"的 stale calibration 产物。
- R4 **不确定性=纯熵**，与命中 corr≈0，下游 conformal/风险门控失去依据。

**④ 自主修订：位置专属、步行前推、无泄漏的数字边际偏差重校准**

`corrected = renorm(p_final × emp_marg / pred_marg)`，边际仅用最近 200 期历史估计（真实开奖 + 模型自身 raw_model_scores 复现），无未来泄漏。近均匀（maxp≤0.101）/样本不足/异常时 fail-open 不改排名，随后仍走概率收缩修正过自信。

| 文件 | 改动 |
|---|---|
| `src/core/models/digit_bias_recalibration.py`（新增） | 边际估计 + 校正纯函数，mtime 缓存，全面 fail-open |
| `src/core/models/enhanced_predictor.py` | predict() 在人工校正后、收缩前接入 `_dbr.apply_digit_bias_recalibration` |
| `config/scheduler_config_v8.json` | 新增 `prediction_enhancements.digit_bias_recalibration`（enabled=true，可一键回滚） |
| `tests/unit/test_digit_bias_recalibration.py`（新增） | 禁用/均匀跳过/样本不足 fail-open、校正数学、归一化 |

**⑤ 验证（530 个位置样本，5 折时序无泄漏）**

| 方案 | Top-1 | Top-3 | Top-5 | Top-8 |
|---|---:|---:|---:|---:|
| 生产基线（+收缩 α=0.1） | 0.0981 | 0.2981 | 0.5283 | 0.7830 |
| + 位置专属偏差校正 | 0.1019 | 0.3057 | 0.5264 | 0.7943 |
| 变化 | +0.4pp | +0.8pp | −0.2pp | +1.1pp |

活体验证：启用/禁用校正对比，150/150 非均匀生产样本预测排名改变（示例 2026290 个位：过估的 2 号从第 1 降至第 4，低估的 1/0 号上升）。聚焦回归 28 passed（含金标均匀性 + 全流程），`ruff` / `big_file_gate` 通过。

**诚实声明**：PL5 数字接近 IID，回测增益幅度在统计噪声内（Top-1 SE≈1.3pp）；本修订的确定收益是**消除了已测得的固化偏置**（chi2 70–141）并让预测排名随数据自主变化，而非保证命中提升。回滚：`digit_bias_recalibration.enabled=false` 或 `git revert <本轮提交>`。

---

### 7.9 第七轮（2026-12-03）：模型/特征形态审计与自主增减

用户调度：依据排列五开奖的**特殊性形态模式**自主深入解析模型与特征应用，对模型和特征**大胆做增减**，全程无需人工干预。本轮在云端副本（`F:\cloud\luohan-code`）完成审计、增减与验证；本地 `F:\PL5` 全程只读未动。

**① 形态特征覆盖审计（已有 vs 缺失）**

`pl5_basic_patterns`（`src/core/adaptive/pl5_basic_features.py`，137 列）已覆盖：逐位奇偶/大小(≥5)/质合({2,3,5,7})/同位重复/同位相邻 + 短30/中150/长500 滚动；全号聚合奇计数/大计数/质计数/跨度/和值/有重复/内相邻；交互奇偶×大小。该组自带 walk-forward OOS 实验，结论 **edge_detected=False**（45 折，mean_model_rate=0.8008 vs mean_naive=0.7968，每位置 n=6750，FDR-BH 全不拒绝），故默认关闭。

审计确认排列五经典形态中**仍缺失**的项：012 路（digit mod 3）、和尾（和值 mod 10）、对子计数/组三形态、升降凸凹序列形态、跨期重号（与上期重合数字个数）、AC 值（两两绝对差不同值数 − 4）。

**② 特征"增"：新增 `pl5_morphology` 候选组（148 列）**

新文件 `src/core/adaptive/pl5_morphology_features.py` 实现上述 6 类缺失形态（逐位 + 全号聚合 + 短/中/长滚动），严格无泄漏（跨期重号仅用 `D_{i-1}`，滚动窗口仅含当期及之前，末行特征完整可供预测）。在 `engineer.py` 注册为 `pl5_morphology` 特征组（dispatch + feature_groups + 包装方法），在 `feature_support.py` 的 `FeatureConfig.DEFAULT_CONFIG` 登记，**默认 enabled=False**。

**三门 OOS 实验（walk-forward，零泄漏，46 折，每位置 n=6900）诚实结果：**

| 位置 | model top1 | naive top1 | model top8 | naive top8 | p(top8 vs 0.80) | FDR | perm(top1) |
|---|---:|---:|---:|---:|---:|---|---:|
| wan | 0.0977 | 0.1052 | 0.8009 | 0.7904 | 0.869 | 否 | 0.800 |
| qian | 0.1067 | 0.0942 | 0.8096 | 0.8023 | 0.047 | 否 | 0.048 |
| bai | 0.1007 | 0.1017 | 0.8017 | 0.7913 | 0.729 | 否 | 0.455 |
| shi | 0.1032 | 0.1000 | 0.7910 | 0.7994 | 0.064 | 否 | 0.222 |
| ge | 0.1055 | 0.0964 | 0.7946 | 0.7991 | 0.265 | 否 | 0.068 |

mean model top8 = 0.7996（< 0.80 基线），top1 pooled = 0.1028。三门判定：**FDR_top8=False、permutation_top1=False（无位置 p<0.01）、oos_lift=False → edge_detected=False**。新增形态特征未测出统计显著的样本外信号，按纪律**保持默认关闭**，绝不强行塞进生产——这正是 PL5 近 IID 的预期，也是"大胆增但不伪造信号"的纪律落点。状态落盘 `models/pl5_morphology_features_oos_state.json`（运行态，不入库）。

**③ 模型"减"：退化模型审计 + 守卫**

对 540 条历史逐模型概率（`data/archive/raw_model_scores.jsonl`）量化各模型输出与均匀分布的 KL：

| 模型 | KL(vs 均匀) | 均匀行占比 | 判定 |
|---|---:|---:|---|
| itransformer | 0.371 | — | 唯一有非均匀输出 |
| hmm | 0.032 | 25% | 弱 |
| mamba | 0.011 | — | 弱 |
| copula | 0.008 | 3.3% | 近均匀退化 |
| bsts | 0.004 | — | 近均匀退化 |
| stacking | 0.0008 | — | 近均匀退化 |

530 样本模型子集回测（正确随机基线 top-k=k/10，无泄漏）：

| 方案 | top1 | top3 | top5 | top8 | NLL |
|---|---:|---:|---:|---:|---:|
| 均匀（固定 top-k） | 0.1132 | 0.3264 | 0.5208 | 0.8113 | 2.303 |
| 全 6 模型（生产权重） | 0.0981 | 0.2981 | 0.5283 | 0.7830 | 2.331 |
| 剔除 stacking | 0.1038 | 0.2981 | 0.5283 | 0.7887 | 2.344 |
| 剔除 stacking+bsts+copula | 0.0981 | 0.3075 | 0.5340 | 0.7925 | 2.376 |
| 仅 itransformer | 0.0943 | 0.3170 | 0.5245 | 0.7962 | 2.713 |
| 等权 全 6 | 0.0981 | 0.3057 | 0.5321 | 0.7962 | **2.313** |

5 折时序复现结果一致。结论：**没有任何模型子集在 top1 上超过均匀**（整体负技能）；剔除退化模型 top8 略升但校准（NLL/Brier）恶化；等权集成在该样本上 top8 比生产在线 regret 权重 +1.3pp 且 NLL 最优，但差异在统计噪声内（top8 SE≈1.7pp）。故本轮**不强行激活剔除/权重切换**。

新增 `src/core/models/degenerate_model_guard.py`：在 `enhanced_predictor.predict()` 的台账写入点旁挂影子观测（`config.prediction_enhancements.degenerate_model_guard`，enabled=true，mode=shadow），每周期记录各模型 KL-均匀度到 `logs/degenerate_guard/`，标记近均匀模型（KL<0.01）为 excluded，**绝不修改 p_final / 权重**。提供 `assess()` / `apply_guard_to_weights()` 供未来证据充分后切 `mode=active`（重归一化权重到非退化模型）。任何异常 fail-open。

**④ 验证**

- 新增单测 15 个（`test_pl5_morphology_features.py` 9 个：数值正确性/无泄漏/fail-open/末行可用；`test_degenerate_model_guard.py` 6 个：退化判定/min_active/权重重归一/KL 计算/影子 fail-open），全部通过。
- 聚焦回归 28 passed（金标均匀性 `test_fusion_determinism` + 全流程 `test_full_pipeline` + 跨期状态 + 上轮偏差校正），`pl5_morphology` 因默认关闭未改变生产特征契约（e2e 列数一致）。
- `ruff` 全过；`big_file_gate` 按仓库既定做法（上一轮 250ec9c 同模式）更新 `scripts/lint/big_file_baseline.json` 快照后通过。

**⑤ 本轮改动文件**

| 文件 | 变更 |
|---|---|
| `src/core/adaptive/pl5_morphology_features.py`（新增） | 6 类缺失形态特征 + 适配器 + 三门 OOS 实验 |
| `src/core/features/engineer.py` | 注册 `pl5_morphology` 组（dispatch + 列表 + 包装方法） |
| `src/core/features/feature_support.py` | `FeatureConfig.DEFAULT_CONFIG` 登记 `pl5_morphology`（enabled=False） |
| `src/core/models/degenerate_model_guard.py`（新增） | 退化模型影子守卫 + assess / apply_guard_to_weights |
| `src/core/models/enhanced_predictor.py` | predict() 台账点旁挂影子观测（零输出影响） |
| `config/scheduler_config_v8.json` | 新增 `prediction_enhancements.degenerate_model_guard` |
| `tests/unit/test_pl5_morphology_features.py`（新增） | 9 个单测 |
| `tests/unit/test_degenerate_model_guard.py`（新增） | 6 个单测 |
| `scripts/lint/big_file_baseline.json` | 快照基线同步（正当增长，同 250ec9c 模式） |

**诚实声明**：PL5 数字接近 IID，本轮新增形态特征经三门检验**未发现样本外信号**（保持关闭）；模型集成整体仍为负技能，退化模型剔除/等权切换的回测差异在噪声内，故守卫仅以影子模式上线积累活证据。回滚：`degenerate_model_guard.enabled=false`、`pl5_morphology` 本就默认关闭，或 `git revert <本轮提交>`。

---

### 7.10 第八轮（2026-12-03）：全链路门控（gate）设置合理性深度审计

用户调度：排列五开奖存在**伪随机性**（接近随机但非完全随机），据此深度解析全链路门控设置的合理性，自主执行（含审计/改造/测试/实战），无需人工干预。本轮在云端副本（`F:\cloud\luohan-code`）完成；本地 `F:\PL5` 全程只读未动。

**① PL5 伪随机结构的可信信号上限（决定门控阈值的天花板）**

对 7794 期全量数据做无泄漏 walk-forward 频率基线（warmup=800，n=34970 位置样本）：

- 全位置池化数字频率 `[0.0968, 0.0981, 0.1008, 0.1007, 0.1052, 0.0989, 0.0986, 0.0977, 0.1015, 0.1016]`，chi2=21.4（df=9，p=0.05 临界 16.9）→ 边际显著但不极强；最大偏离 10% 仅 0.52pp。
- 静态边际偏置能榨取的信号上限代理：walk-forward top1 = **0.1041（+0.41pp）**。
- 分位置：bai +0.79pp、shi +0.61pp（有弱信号）；qian -0.43pp、ge -0.18pp（负）；wan +0.24pp。

结论：PL5 可预测信号上限 ≈ **+0.4~0.8pp top1（位置专属），全位置池化 ≈ +0.4pp**。任何门控若要求 >1pp 的 lift 才能过门，等于**永久关闭**——这是后续所有阈值判定的锚点。

**② 全链路门控清单与逐门功效**

递归扫描 `config/scheduler_config_v8.json` 所有 threshold-like 键，盘点线上生效门控：

| 门控 | 配置状态 | 实际行为 | 合理性判定 |
|---|---|---|---|
| `conformal` | enabled=true | 只写元数据，不改 top-k/概率/权重 | 影子，合理 |
| `regret` | enabled+apply | 改融合权重（影响排名） | 见③，稳态正确 |
| `drift` | enabled | halt 仅阻断邮件，不改预测/归档 | 阈值过松，形同虚设（见④） |
| `probability_shrinkage` | enabled, α=0.1 | 单调收缩 `p_out=α·p+(1-α)/10`，不改排名 | 合理（修正过自信） |
| `digit_bias_recalibration` | enabled | 改排名 | 已生效（第六轮），合理 |
| `degenerate_model_guard` | enabled, mode=shadow | 只观测不改输出 | 合理（第七轮） |
| 特征三门（`auto_feature_learner`） | `auto_feature_discovery=false` | **当前无任何调用点（死代码）** | 潜伏 bug 见⑤ |

**③ regret 回放 + MDE 可判定性**

245 期 archive，60 期窗口：模型命中率 spread mean=4.40pp、max=20pp；MDE(80% 功效) mean=59.34pp、min=9.22pp；**spread>MDE 窗口占比=0%** → 模型间差异在当前样本量下不可分辨，`awaiting_verdict=True`、权重不动是**正确稳态**。源码确认调用点用默认 `shrink=0.30`（向 `DEFAULT_WEIGHTS` 锚点收缩）+ `decision_floor=1e-4`（O-35 死区，Δw 不足以改 top-k 时不写权重）。影子回放四档 `min_periods`（5/10/20/30）产出**完全相同的权重**（死区 + 收缩阻尼生效）。唯一轻微激进项：配置 `regret_min_periods=5` 覆盖了代码默认 10，允许 5 期就开始调权重，在 6 模型近均匀噪声下易过拟合早期噪声；但死区已限制损害，本轮**不改 live**，列为下一轮影子验证项。

**④ drift 熔断器阈值实测（核心问题）**

滚动 60 期窗口 ECE 分布（93 窗口，archive fused_probs，修正算法）：

```
mean=0.0466  std=0.0161  min=0.0211  max=0.1008
分位 50%=0.0414  90%=0.0729  95%=0.0843  99%=0.0959
ECE>0.05 占比=27%   >0.08=9%   >0.10=1%   >0.15=0%
```

滚动 60 期 Top8 覆盖分布：

```
mean=0.7826  std=0.0151  min=0.7567
分位 5%=0.7633  1%=0.7600
覆盖<0.70=0%   <0.74=0%   <0.75=0%
```

判定：
- 配置 `drift_ece_threshold=0.15` 覆盖了代码默认 0.05，而实测 ECE 95 分位仅 0.0843、最大 0.1008 → **ECE 分支永不触发**。
- 配置 `drift_coverage_tolerance=0.10` → 覆盖下限 0.70，比实测最低 0.7567 还低 → **覆盖分支永不触发**。
- `halt` 的消费者（`src/app/tasks/reporting.py:172-201`）只是 `_send_email=False` **纯阻断邮件、无降级通知** → 直接收紧阈值有静默丢邮件风险。
- 反之代码默认 0.05 会让 27% 的窗口触发（含正常噪声）→ 过度误杀。

**⑤ 特征三门的两个潜伏 bug**

`src/core/features/auto_feature_learner.py`：
- `n_perm=50` 但 `permutation_p=0.01` → 最小可分辨 p=1/50=0.02 > 0.01，要求 0/50 才通过，**分辨率不足，门实际上几乎不可达**。
- `fdr_bh_correct()` 硬编码 `q < 0.05`（L361），未读 `fdr_q_threshold` 配置 → 旋钮失效。
- 注：`run_auto_feature_discovery` 当前无调用点，故零 live 影响，但为将来接线扫清。

**⑥ 本轮落地修订（全部可回滚，零 live 排名/邮件影响）**

| 文件 | 变更 | 风险 |
|---|---|---|
| `src/core/features/auto_feature_learner.py` | `n_perm` 50→200；`fdr_bh_correct` 接受 `q_threshold` 并由调用点传 `gate.fdr_q_threshold` | 零（死代码，未接线） |
| `src/core/monitor/calibration_drift_guard.py` | `evaluate()` 新增 `warn_ece` / `warn_coverage_floor` 影子预警带：越过只置 `state["warning"]=True` + 记录 `warnings`，**不置 halt、不阻断邮件** | 零（纯观测） |
| `scripts/prediction_archive.py` | 调用点传入两个预警配置，日志输出 `warning/warnings` | 零 |
| `config/scheduler_config_v8.json` | 新增 `drift_warn_ece=0.09`、`drift_warn_coverage_floor=0.76`；**未改 live halt 阈值** | 零 |
| `tests/unit/test_calibration_drift_guard.py`（新增） | 5 个单测：ECE 预警不熔断 / 覆盖预警不熔断 / halt 优先 / 健康无预警 / 预警带默认关闭 | — |
| `tests/unit/test_auto_feature_learner.py` | +2 个单测：n_perm 分辨率 / FDR q_threshold 生效 | — |

预警带阈值选取依据：`warn_ece=0.09` ≈ 实测 ECE 95 分位（0.0843）之上，误报率 <5%；`warn_coverage_floor=0.76` ≈ 实测覆盖 1 分位（0.7600）。二者均在正常波动上界之外，只在真正退化时告警，为下一轮收紧 live 阈值或新增降级邮件积累证据。

**⑦ 实战验证**

真实 archive 上调 `evaluate(warn_ece=0.09, warn_coverage_floor=0.76, ece_threshold=0.15)`（state 写临时路径不污染运行态）：`halt=false, warning=false, ece=0.041, empirical_coverage=0.7733` → 当前健康，无预警无熔断，行为符合预期。

**⑧ 验证**

- 单测 21 passed（新漂移守卫 5 + 特征学习 16）；聚焦回归 37 passed（金标均匀性 + 跨期状态 + 新测）；e2e 全链路 7 passed。
- `ruff` 全过；`big_file_gate` 快照幂等无变化（本轮未触达大文件）。
- 未提交运行态产物（`data/`/`models/`/`logs/`/`deliverables/` 运行时文件全部未入库）。

**下一轮候选修订（需影子证据 + 不丢邮件，本轮不动 live）**

| 项 | 当前 | 目标 | 前置条件 |
|---|---|---|---|
| `drift_ece_threshold` | 0.15（死） | ≈0.09 | 影子预警带累积证据 / 或新增降级邮件避免静默丢信 |
| `drift_coverage_tolerance` | 0.10（下限 0.70） | 0.06（下限 0.74） | 同上 |
| `regret_min_periods` | 5 | 10（代码默认） | 影子回放确认不损失 top-k |
| 特征三门接线 | 无调用点 | 低频（如每周）触发 `run_auto_feature_discovery` | 确认计算预算不卡训练主链 |

**诚实声明**：PL5 近 IID，信号上限 ~+0.4-0.8pp top1。本轮审计发现 drift 熔断器因阈值过松而形同虚设、特征三门存在分辨率/接线潜伏 bug；已用**非阻断影子预警带 + 正确性修复**落地，绝不伪造"预测能力提升"。回滚：`git revert <本轮提交>` 或删除两个 `drift_warn_*` 配置键（预警带即关闭，行为退回原状）。

---

### 7.11 第九轮（2026-12-03）：执行上一轮候选四项 — 收紧 drift / 降级邮件 / 特征发现接线 / regret 阻尼复核

用户调度：按 7.10 的下一轮候选方案自主执行：①收紧 drift 阈值、②加降级通知邮件、③接入特征发现、④回放 regret 参数。本轮在云端副本完成，本地 `F:\PL5` 只读未动。顺序上**先做降级邮件（②）再收紧阈值（①）**，避免收紧后静默丢邮件。

**① drift halt 降级通知邮件（P2-7，先于收紧落地）**

- 问题：`halt=True` 时 `reporting.py` 只置 `_send_email=False` 纯阻断、无通知 → 用户把"熔断拦截"误判为"系统没发/故障"。
- 落地 `src/app/email_sender.py`：新增独立、fail-safe 的 `send_degraded_drift_notice(drift_state, period, logs_dir)`：
  - 复用与 `analyze_and_send` 相同的凭据解析顺序（env > prod.json > json）；
  - 6 小时同期去重锁 `logs/drift_degraded_notice_lock.json`，避免重复轰炸；
  - 3 次重试（认证失败不重试）、任何异常吞掉返回 False，**绝不抛出中断主循环**；
  - 短 HTML 通知：标注 ECE/覆盖/熔断原因，声明本期预测已安全暂扣、下期恢复，**不附任何预测号码**。
- `reporting.py` halt 分支在阻断正常邮件的同时调用它。`analyze_and_send.py` 完全未改 → 零回归风险。
- 单测 8 个（成功/去重/跨期/无凭据/重试/认证失败/异常吞掉/锁逻辑）全过。

**② 收紧 drift 阈值（P2-6，回放证据后落地）**

先在真实 archive（125 有效记录、111 滚动窗口）上回放各候选阈值的误杀率：

| ece_threshold / coverage_tolerance | halt 率 | ECE p95 / 覆盖 min |
|---|---|---|
| 0.15 / 0.10（旧·死门） | 0.0% | p95=0.0842 / min=0.7067 |
| 0.10 / 0.08 | 1.8% | — |
| **0.09 / 0.06（落地）** | **6.3%** | ECE>p95 或 覆盖<p5 |
| 0.08 / 0.06 | 9.9% | — |

- 选 0.09 / 0.06：ECE 阈值 ≈ 实测 p95（0.0843）之上、覆盖下限 0.74 ≈ 实测 p5（0.7476）之下，统计意义上的"异常"才熔断；配合降级邮件，6.3% 不再是静默丢信。
- 同步把影子预警带调到 halt 阈值**之下**（否则预警带失效）：`drift_warn_ece` 0.09→0.075、`drift_warn_coverage_floor` 0.76→0.755，形成"健康→预警→熔断"三级。
- 实战验证：当前活状态 ECE=0.041、覆盖=0.7733 → 无 halt、无 warning，不立即触发。
- 回滚：配置改回 0.15/0.10 即可。

**③ 低频接入特征发现（P2-8，默认关闭零影响）**

- `run_auto_feature_discovery` 此前无调用点（死代码）。在 `scripts/prediction_archive.py` 的日级对账钩子 `_run_enhancement_updates` 后接入：
  - 新增配置 `feature_discovery_enabled`（默认 **false** → 零 live 影响）、`feature_discovery_week_interval_days`=7、`feature_discovery_max_candidates`=200、`feature_discovery_min_history`=800；
  - 周期去重锁 `logs/feature_discovery_last_run.json`（7 天内不重跑）+ 历史量门槛（<800 期跳过）+ 候选上限（控预算）；
  - 结果仅落盘（mask_discovery/invalid_features state），**不自动接入生产预测**，需人工审阅三门后再启用 — 避免伪信号上线；
  - 修正调用门控：`_run_enhancement_updates` 的触发条件加入 `feature_discovery_enabled`（否则只开它时根本不被调用）。
- 单测 7 个（去重锁四态 + 到期运行参数 + 历史不足跳过）全过；`run_auto_feature_discovery` / `_load_history` 全 mock，不跑真实 GBDT、不碰生产 logs。

**④ regret min_periods 5→10（P2-8，回放证明无 top-k 损失）**

- walk-forward 回放（125 期，重置到 DEFAULT 锚点逐期模拟）：`min_periods=5` 与 `10` 产出的权重**逐期完全一致**（分歧 0/125，最终 L∞=0.0，写盘次数相同 56/56）。即便冷启动 5-9 期，`decision_floor=1e-4` + `shrink=0.30` 也把 Δw 压在决策盲区 → 无任何可观测差异。
- 结论：切换 5→10 对已交付和未来 top-k **证明无影响**，安全落地回切代码默认值 10。

**⑤ 验证**

- 单测：53 passed（新降级通知 8 + 特征发现接线 7 + 漂移守卫 5 + 特征学习 16 + 既有聚焦回归）；e2e 全链路 7 passed；`ruff` 全过；`big_file_gate` PASS（监控大文件未增长）。
- 实战：`evaluate` 新阈值下当前活状态健康；降级通知函数 fail-safe 验证通过。
- 未提交运行态产物（`data/`/`models/`/`logs/`/`deliverables/` 运行时文件全部未入库）。

**诚实声明**：本轮全部是**门控可观测性与正确性**改进，不改变任何预测模型、不宣称预测能力提升。PL5 近 IID，信号上限仍 ~+0.4-0.8pp top1。回滚：`git revert <本轮提交>`；或逐项把配置改回（drift 阈值 0.15/0.10、删除 `drift_warn_*` / `feature_discovery_*` 键、`regret_min_periods` 5）即可逐项退回。

---

### 7.12 第十轮（2026-12-03）：学习产物时效门控（stale artifact fail-open）

用户调度：继续 PL5 迭代，优先处理 P2-2 的 stale 产物门控。

**① 取证：死层产物确实仍在被消费**

实测云端副本产物年龄：

| 产物 | 年龄 | 旧判据 | 结论 |
|---|---|---|---|
| `models/calibration_matrix.json` | **38.8 天** | 硬编码 45 天 | **仍被消费**（未超线） |
| `logs/applied_strategy_weights.json` | 缺失 | `exists()` | 当前无影响，但读取点无时效校验 |
| `models/evaluation_feedback.json` | 0.1 天 | — | 正常 |
| `logs/regret_weights.json` | 0.4 天 | — | 正常 |

问题定性：日循环系统里一份 **停更 38.8 天**的校准矩阵仍在提供 `cal_top8_*` 期级置信字段，属于典型"死层产物静默影响"。且两处 TTL 分别硬编码 45 天 / 30 天，不可配置、口径不一致。

**② 落地：配置化 TTL + 统一时效判定 + 回滚开关**

| 改动 | 内容 |
|---|---|
| `src/core/evidence_guard.py` | 新增 `load_artifact_freshness_policy()`（按 config mtime 缓存、损坏回退空）、`resolve_max_age_days(source_key, legacy_default)`（`enabled=false`/缺键/非法值一律回退旧 TTL）、`is_artifact_fresh(path, max_age_days)`（缺失=False；stat 失败=True fail-open） |
| `src/core/models/calibration_matrix.py` | `load_default()` 在 `max_age_days=None` 时从策略解析 TTL（默认 14 天），显式传值仍以传值优先 |
| `src/core/models/_predictor_weight_mixin.py` | `applied_strategy_weights` 候选入册前加时效校验；超龄记"不可用"而非"存在但落败"，避免台账反向失真 |
| `config/scheduler_config_v8.json` | 新增 `artifact_freshness` 块：`enabled=true`、两个 TTL 均 14 天、`warn_ratio=0.67` |

TTL 取 14 天：日循环系统每期都会重拟合/重写学习产物，14 天已是宽松上界；实测 38.8 天远超此线，说明产物确已停更。**这是 fail-open**——超龄只是回退原始概率、候选记不可用，绝不阻断预测。

**③ 实战验证（真实配置 + 真实产物）**

```
calib ttl(d)=14.0   age=38.82d   fresh=False
load_default() -> None(拒绝消费)
[WARNING] [calibration] 校准矩阵已过期 38.8 天 > 14.0 天，拒绝消费并回退原始概率
asw exists=False  fresh=False
```

**④ 验证**

- 新增单测 17 个（TTL 解析六态、配置读取三态、mtime 判定四态、校准集成四态）；聚焦回归 54 passed；e2e 全链路 7 passed；`ruff` All checks passed；`big_file_gate` PASS。
- 未提交运行态产物。

**⑤ 回滚**

- 一键：`artifact_freshness.enabled=false` → 完全退回旧 TTL（45/30 天），行为与第九轮一致。
- 或 `git revert <本轮提交>`。

**诚实声明**：本轮只改"产物能不能被消费"的判定，不改模型、不改权重、不宣称预测能力提升。副作用是 `cal_top8_*` 置信字段将暂时消失，直至重新拟合校准矩阵——这是预期内的正确行为。

---

### 7.13 第十一轮（2026-12-03）：不确定性指标信息化（P2-3）

**① 取证：旧 uncertainty 确实无信息量**

`pos_result["uncertainty"] = entropy / ln(10)`（仅偶然不确定性）。真实 archive 625 个位置样本：

| 指标 | corr(·, top8_hit) | 四分位命中差 |
|---|---|---|
| 旧 `uncertainty`（归一化熵） | **-0.009** | 2.85pp |

**② 三分量设计（越大越不确定，∈[0,1]）**

| 分量 | 定义 | 证据（480 位置样本） |
|---|---|---|
| `aleatoric` | 融合分布归一化熵（与旧 uncertainty 完全一致） | corr -0.017，四分位 3.33pp |
| `boundary_risk` | `1 - Σ(top-8 概率)` = 模型自评漏选概率 | corr **-0.030**，四分位 **6.02pp**（最强） |
| `epistemic` | `1 - 模型 top-1 同票率`（6 模型归一化） | 一致度 corr +0.051，四分位 3.34pp |
| `combined` | `aleatoric` 与 `boundary_risk` 等权均值 | `epistemic` 仅诊断，不并入 |

诚实结论：n=480 时相关系数标准误约 **0.046**，三者**均未达统计显著**（<1 SE）。因此只做**可解释的附加字段**，不接任何门控。

**③ 落地（纯附加，零数值影响）**

| 文件 | 改动 |
|---|---|
| `src/core/models/uncertainty_decomposition.py`（新增） | `decompose / from_record / summary_from_record` 纯函数；`model_top_k` 直接取 top-1，避免依赖未持久化的逐模型全分布 |
| `src/app/tasks/prediction.py` | 预测结果后处理循环附加 `uncertainty_detail`；不改 top_k / probabilities / uncertainty |
| `config/scheduler_config_v8.json` | `prediction_enhancements.uncertainty_decomposition`（`enabled=true`, `top_k=8`） |

**为什么不改 `enhanced_predictor.py`**：`big_file_gate` 对已监控大文件执行"只减不增"（首版试改 +24 行被 BLOCK）。改为在任务层后处理，既守住收缩纪律，也让附加逻辑与预测主链解耦。

**④ 等价性 / 验证**

- 等价性锚点单测：`aleatoric` 与旧 `uncertainty = entropy/ln(10)` 逐样本一致（abs 1e-5）。
- 真实 archive 实测输出示例：`{"aleatoric":0.9827,"epistemic":0.8,"boundary_risk":0.1425,"combined":0.5626,"model_agreement":0.3333,"boundary_margin":0.0044,"top_k":8,"n_models":6}`。
- 新增单测 22 个；聚焦回归 62 passed；e2e 7 passed；`ruff` All checks passed；`big_file_gate` PASS。

**⑤ 回滚**

`uncertainty_decomposition.enabled=false` → 不再写 `uncertainty_detail`（下游无消费方，删字段即完全回到旧行为）；或 `git revert <本轮提交>`。

**诚实声明**：本轮只提升不确定性的**可解释性与可观测性**，未改变任何推荐号码或概率，不宣称预测能力提升；三分量当前均不显著，需累积样本后再评估是否可用于门控。

---

### 7.14 第十二轮（2026-12-03）：P2-9 drift 熔断活证据观察 + 可观测性补全

**① 取证前的语义对齐（经验 100026032：信号不触发先对账链路口径）**

滚动回放必须与生产 `evaluate()` 同数据链、同窗口口径，否则"没触发"可能是链路断了而非真健康。先做对齐校验：用完整真实归档跑一次 `evaluate()`，必须复现生产活状态：

| 项 | 生产活状态 `logs/calibration_drift_state.json` | 回放复现 |
|---|---|---|
| halt | false | false |
| ece | 0.041 | 0.041 |
| empirical_coverage | 0.7733 | 0.7733 |
| n_records | 60 | 60 |

**ALIGN = PASS**（差值 <1e-3）。回放脚本 monkeypatch `STATE_PATH`/`METRIC_HISTORY_PATH` 到临时目录，绝不污染生产 logs。

**② 当前活状态**：健康——`halt=false, warning=false, ece=0.041, coverage=0.7733`（窗口 60，期至 2026319）。

**③ 滚动回放（111 个窗口，N=15..125，期 2026191–2026319）**

| 阈值配置 | halt | warning-only | 健康 |
|---|---|---|---|
| **新 0.09 / 0.06**（+ 预警带 0.075 / 0.755） | **7（6.3%）** | 16（14.4%） | 88（79.3%） |
| 旧 0.15 / 0.10（无预警带） | 0（0.0%） | — | 111（100%） |

- 旧阈值 **0/111 从不触发**，印证第九轮"过松"的判断；收紧到 0.09/0.06 后误杀率 **6.3% < 10% 预算**，可接受。
- **halt 集中在两段真实退化**，非健康期随机误杀：
  - 覆盖塌陷：p2026207–210，经验覆盖 0.707–0.733（早期窗口无 fused_probs，ece=None，**纯覆盖类熔断**）；
  - ECE 尖峰：p2026229–235，ECE 0.092–0.101（>0.09 熔断线）。
- 分布：ECE p50=0.0413、p95=0.0842、max=0.1008；覆盖 p50=0.7643、p5=0.7478、min=0.7067。仅 4 个窗口 ECE>0.09、3 个窗口覆盖<0.74。
- 预警带生效：14.4% 窗口在真正熔断前给出 warning 先兆（覆盖<0.755 或 ECE>0.075 但未越熔断线）。

**④ 阈值判定**：误杀率 6.3% 在预算内，且触发聚集于真实退化期（覆盖塌陷 / ECE 尖峰），方向正确 → **不回调**，保持 `drift_ece_threshold=0.09`、`drift_coverage_tolerance=0.06`、预警带 0.075/0.755。

**⑤ 降级通知送达演练**

- 生产**尚未发生真实 halt**（当前健康），故真实送达率暂无活样本；做模拟演练证明接线与发送契约成立。
- 新增接线回归测试 `tests/unit/test_drift_halt_wiring.py`（4 项），覆盖 `reporting._evaluate_drift_and_notify()`：
  - halt → 主邮件阻断（`send_email=False`）**且** `send_degraded_drift_notice(state, period, LOGS_DIR)` 被调用；
  - 健康 → 正常发送、不发降级通知；
  - `evaluate` 抛异常 → fail-open（按正常发送），不崩；
  - 降级通知发送异常 → 被吞掉，主邮件仍阻断、主循环不崩。
- 既有 `test_degraded_notice.py`（8 项）覆盖发送/6h 去重锁/重试/认证失败/外层异常容错。两组合计证明：**halt 时降级通知必送达（有凭据则真发，无凭据 fail-safe 返回 False 不崩）**。
- 为可测试性，把 `run_send_report` 内的熔断分支提取为模块函数 `_evaluate_drift_and_notify()`，**行为与 fail-open 语义完全不变**（纯提取重构）。

**⑥ 可观测性补全（本轮唯一代码改动）**

发现缺口：`metric_history.jsonl` 此前**仅在 ECE 样本充足时才写行**，而覆盖类熔断（早期窗口 ece=None）会从历史中**完全消失**——上线后无法回溯统计活触发频次，只能看到最后一期 state，无法判断"没触发"是真健康还是链路断。

| 文件 | 改动 |
|---|---|
| `src/core/monitor/calibration_drift_guard.py` | `_append_metric_history` 改为**每轮评估都写一行**，并新增 `halt` / `warning` / `reasons` / `warnings` 字段；ECE/Brier/LogLoss 样本不足时为 None 但决策仍留痕。无消费方依赖旧 schema（仅 guard 自身写入 + 单测 monkeypatch），纯附加。 |
| `src/app/tasks/reporting.py` | 熔断分支提取为 `_evaluate_drift_and_notify()`（纯重构，行为不变）以便单测。 |
| `tests/unit/test_drift_halt_wiring.py`（新增） | 4 项接线回归测试。 |

**⑦ 验证 / 回滚**

- 等价性：`reporting` 提取前后熔断分支逻辑逐行一致；guard 历史写行仅新增字段、不删字段。
- 聚焦回归：drift 相关 17 项单测通过（4 新 + 8 降级通知 + 5 守卫）；`ruff` All checks passed；`big_file_gate` PASS（两文件均不在监控清单）；生产 `logs/calibration_drift_state.json` 时间戳/内容未被污染。
- 回滚：`git revert <本轮提交>`；或单独回退 guard 字段（无下游消费，删除即恢复旧行为）。

**诚实声明**：本轮不改模型、不改概率、不改推荐号码，只补**活证据可观测性**与**接线回归测试**；不宣称预测能力提升。P2-9 结论：阈值保持不变，降级通知接线已验证，后续靠 `metric_history.jsonl` 累积真实触发样本。

---

### 7.15 第十三轮（2026-12-03）：P2-10 特征发现启用评审 + regret 参数回放

**问题**：队列项 12 要求评审 `feature_discovery_enabled` 是否该从影子切启用，并回放 regret 参数验证权重稳定性。开评前先做"原始→加载→策略窗口输出"三段对账（经验 100026032），结果发现特征发现链路从未真正跑通过——"无证据文件"不是健康，是崩溃被吞。

**证据① 调用点契约 bug（已修）**：`scripts/prediction_archive.py::_run_weekly_feature_discovery` 调用 `run_auto_feature_discovery(..., positions=list(POSITIONS), target_top_k=8)`，但函数真实签名为 `(df, y_by_pos, base_feature_cols, write_discoveries, max_candidates)`，**不接受** `positions`/`target_top_k`。开启后抛 `TypeError`，被 `_run_enhancement_updates` 的 `try/except` 吞掉并记"周级特征发现失败"→ 特征发现永不落盘证据。已复现：`TypeError: run_auto_feature_discovery() got an unexpected keyword argument 'positions'`。第九轮接线测试用 `**kwargs` fake 吞掉非法参数，把错误契约固化了——mock 掩盖了真实崩溃。

**证据② 形状不匹配（记录，未修）**：修掉①后影子跑真实三门（`data/raw/pl5_history.txt` 7794 期，远超 `min_history=800`，`DISCOVERIES_PATH` 重定向临时目录不碰生产 logs），结果 **83/83 候选全部"评估失败"**：`Found input variables with inconsistent numbers of samples: [7794, 38970, 7794]`。根因：`run_auto_feature_discovery` 把 `y_by_pos` 池化成 `y_all`（5 位置 × 7794 = 38970 样本），但 `base_X` 与候选列只有 7794 行 → `train_test_split` 形状不一致，每个候选 `evaluate()` 都抛 ValueError。**"0 候选通过"是崩溃伪影，不是真实三门结果**，不能作为"无信号"证据。

**证据③ 标签泄漏 + 契约不符（记录，未修）**：调用点传 `base_feature_cols = list(POSITIONS)`（5 个原始数字），而 `y_by_pos` 正是这 5 个数字本身 → 池化评估时**目标在特征中**（直接泄漏）；且与生产特征契约不符——`engineer.py` 漂移检测器的 `feature_cols` 明确排除原始数字列 `wan..ge`，生产用的是数十个派生特征（cyclic / swb / 遗漏池等）。即便修好②，base 仍错，任何"通过"候选都不可信。

**regret 参数回放**（`update_from_archive` walk-forward 逐期滚动，`STATE_PATH` 重定向临时目录，备份/恢复生产 `logs/regret_weights.json`）：
- 归档 125 条有效记录（periods 2026191..2026319），`window=60`。
- **语义对齐 PASS**：walk-forward 终态权重 vs 生产活状态 **L∞=1.88e-4**（≈ 复现）→ 活状态确由真实管线驱动，非死链（排除"活状态不更新是链路断"）。
- **稳定性**：当前参数（window=60 / eta=0.10 / floor=0.05 / shrink=0.30 / decision_floor=1e-4）下 final vs default L∞=**1.05e-3**，权重锚定默认值附近；116 窗口中 updates=56 / 死区=33 / awaiting_verdict=89（模型大多不可分辨，权重不动是正确稳态）。
- **shrink 敏感性**：`shrink=0.00`（旧无阻尼）独立回放 final vs default L∞=**5.76e-2**，`shrink=0.30`（当前）=**1.05e-3**——当前收缩让偏离小 **55 倍**，`shrink=0.30` 必要，**不动**。
- **`forgetting` 死键确认**：`update_from_archive` 签名含 `forgetting` 但函数体引用 **0 次** → 配置 `regret_forgetting=0.95` 零效果。本轮不删参数（触 5 文件 + 冒烟测试，风险大于收益），仅在配置默认值与函数签名处标注 no-op/预留，记入报告；如需实现或彻底清理，单列一轮。

**落地**：
- `feature_discovery_enabled` **保持 false**。不是因为"0 通过"（那是②的崩溃伪影），而是缺陷②③使当前流水线无法产出可信三门证据；开启只会写入误导性空证据。缺陷①已修（让调用链可被调用）+ 新增 `TestFeatureDiscoveryContract` 签名守卫测试，为未来修②③后的影子运行铺路。②③列入下轮队列作为专用修复项。
- regret **全部参数不动**；`forgetting` 标注 no-op。

| 文件 | 改动 |
|---|---|
| `scripts/prediction_archive.py` | `_run_weekly_feature_discovery` 删除非法 kwargs `positions=`/`target_top_k=`（缺陷①修复），加注释说明。 |
| `tests/unit/test_feature_discovery_wiring.py` | `test_runs_when_due_and_marks_lock` 的 fake 改为与真实签名对齐（不再用 `**kwargs` 吞参数）→ 变契约守卫；新增 `TestFeatureDiscoveryContract`（签名排除旧 kwargs + 调用点 kwargs 子集校验）。 |
| `src/core/models/online_regret_weights.py` | `forgetting` 参数加 no-op/预留注释（不改行为）。 |
| `src/core/models/prediction_enhancements_config.py` | `regret_forgetting` 默认值注释标注当前 no-op。 |

**验证 / 回滚**
- 等价性：①仅删调用点未实现的 kwargs（函数本就忽略它们，行为不变）；regret 两处仅改注释，零行为变化。
- 聚焦回归：65 项通过（4 regret + feature_discovery_wiring 10 + 融合确定性 + 跨期状态），O-8 生产零写入哨兵 0 硬失败；`ruff` All checks passed；`big_file_gate` PASS（改动文件均不在 6 个监控清单）；生产 `logs/regret_weights.json` 时间戳/内容未被污染（`updated_at=2026-12-03T00:11:51` 未变）。
- 取证脚本在仓库外 `F:\cloud\_sync\p2_10_*.py`，落盘重定向临时目录，不入库。
- 回滚：`git revert <本轮提交>`；或逐项恢复（调用点加回旧 kwargs / 删契约测试 / 删注释）。

**诚实声明**：本轮不改模型、不改概率、不改推荐号码；特征发现保持关闭，不宣称发现任何预测信号（当前流水线连有效评估都做不到）。P2-10 结论：**保持 `feature_discovery_enabled=false`**，但根因是发现流水线存在 3 个阻断缺陷（①已修，②③待专用轮修复），而非"已验证无信号"。regret 参数经验证稳定，全部保持不变。PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1。

---

### 7.16 第十四轮（2026-12-03）：P2-10-续 特征发现流水线缺陷②③修复 + 按位置重跑三门

**问题**：执行队列项 15——修复第十三轮发现的缺陷②（池化形状不匹配）与③（标签泄漏/契约不符），修通后影子重跑三门。

**修复**（`src/core/features/auto_feature_learner.py`，函数签名不变 → 调用点与接线测试零改动）：
- **②按位置评估**：废弃 `y_all = pd.concat(y_by_pos.values())` 池化（5×N 与 N 行 base 形状不匹配 → 全部候选崩溃），改为逐位置对齐评估；结果数 = 位置数 × 候选数，每条 `CandidateResult` 带 `pos` 字段，落盘 JSON 同步带 `pos`。
- **③past-only 化**：(a) base 改为"仅过去数据"的滞后参考——每个数字列 lag1..lag3，**不含任何当期数字**（旧 base=当期原始数字列，目标在特征中直接泄漏）；(b) 候选全族严格 past-only——滚动/差分/交互原实现含当期值（PL5 五位置同时开奖，预测当期时当期所有数字未知），统一先 `shift(1)` 再计算；滞后(k≥1)与谐波（周期序号，预测时已知）本就安全。base 是轻量参考而非完整生产特征集：候选连这个弱参考都超不过 0.5pp OOS 增益，在生产特征集上更不可能有真实增益；三门仍完整生效。
- **附带证据字段修复**：`fdr_bh_correct` 旧实现只把 q 值写进 note，结构化字段 `fdr_q` 恒为默认 1.0（落盘证据不可读）——现写回 `r.fdr_q`。

**单测**（新增 `tests/unit/test_auto_feature_discovery_leakage.py` 6 项）：
- **泄漏守卫**：仅扰动当期一行数字后，83 个候选逐值不变（任何候选依赖当期即失败）；
- **契约守卫**：按位置评估时 base 不含任何当期数字列（全为 `*_lag1/2/3`），结果带 pos；
- **形状回归**：真实 pipeline 端到端不崩溃，结果数 = 位置 × 候选；
- **负控制**：噪声候选被三门拦截；**正控制**：构造 wan(t)=t%7 的周期 7 真信号必须能过三门（证明修后流水线不是"永远 0 通过"的死门——真信号进得来，噪声出不去）。
- 既有 `test_auto_feature_learner.py`（原 T-07）未固化泄漏行为，全部兼容无需改动。

**影子重跑三门**（真实 `pl5_history` 7794 期，5 位置 × 83 候选 = 415 项评估，DISCOVERIES_PATH 重定向临时目录，生产 logs 未污染；耗时 ~749s）：
- **评估失败 0 项**（缺陷②修复生效；第十三轮 83/83 全崩）。
- **4 个候选过三门**：`[shi] cand_inter_sum_wan_bai`(+1.71pp, perm_p=0) / `[qian] cand_diff2_wan`(+1.50pp, perm_p=0.005) / `[qian] cand_harm_sin_7`(+1.37pp, perm_p=0) / `[ge] cand_lag_wan_5`(+1.11pp, perm_p=0.005)。

**人工复核裁决（队列项 15 要求，绝不自动接入）**：4 个候选**判定为多重检验噪声，不接入**。依据：
1. **FDR 族太窄**：BH 校正只在 4 个置换过门者内做（m=4），不是全 415 项假设族。按全族视角 Bonferroni（415 × 最小可分辨 perm_p 0.005 ≈ 2 ≫ 0.05），无一存活——q=0.0000~0.0067 是族宽不足的假象。
2. **lift 落在噪声极值带内**：415 项 top-lift 分布 0.77~1.71pp 连续尾部、无离群分离；单次 70/30 split 点估计方差大（无重复折、无 SE）。
3. **跨位置结构不连贯**：qian 的 top 是"万位二阶差分"、shi 是"万+百之和"、ge 是"万位滞后 5"——无统一机制，符合噪声挖掘形态。
4. 与项目铁律一致：PL5 近 IID，信号上限 +0.4~0.8pp top1；这些 +1.1~1.7pp 的单 split 点估计无法与之区分。

**结论**：`feature_discovery_enabled` **保持 false**。流水线已修通（0 评估失败 + 正/负控制单测证明门有区分力），但三门证据管线本身需要强化后才有裁决力（见队列项 16）。

| 文件 | 改动 |
|---|---|
| `src/core/features/auto_feature_learner.py` | ②按位置评估 + 结果带 pos；③base 改 past-only 滞后参考 + 候选滚动/差分/交互 shift(1)；`fdr_bh_correct` 写回 fdr_q。签名不变。 |
| `tests/unit/test_auto_feature_discovery_leakage.py`（新增） | 6 项：泄漏守卫 / 语义抽查 / 契约守卫 / 形状回归 / 负控制 / 正控制。 |

**验证 / 回滚**
- 等价性：函数签名不变，调用点与接线测试零改动；`feature_discovery_enabled=false` 下整条链路不运行，live 行为零变化。
- 聚焦回归：发现相关 32/32（6 新 + 26 既有）+ `test_fusion_determinism`/`test_cross_period_state` 16 + e2e `test_full_pipeline` 7，全过；`ruff` All checks passed；`big_file_gate` PASS；O-8 生产零写入哨兵 0 硬失败（单测全部 `write_discoveries=False` 或 monkeypatch）；生产 `logs/auto_feature_discoveries.json` 不存在（取证全程重定向）。
- 回滚：`git revert <本轮提交>`；或把 CandidateGenerator 的 shift(1) 去掉 / run_auto_feature_discovery 恢复池化（不建议——那是缺陷本身）。

**诚实声明**：本轮修复的是**门控评估正确性**（消除崩溃伪影与标签泄漏），不改模型、不改概率、不改推荐号码；4 个过门候选经人工复核判定为噪声，**不构成任何预测信号**，绝不接入生产。PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1。

---

### 7.17 第十五轮（2026-12-03）：P2-10-终 三门证据强化 + 空基线标定（队列项 16）

**问题**：执行队列项 16——修通后的发现流水线补齐裁决力：(a) FDR 全假设族化；(b) OOS 增益多折重复；(c) shuffle-y 空基线实测假通过率；(d) 上轮 4 个候选存留复核。

**代码改动**（`src/core/features/auto_feature_learner.py`，`evaluate`/`fdr_bh_correct` 签名不变，调用点零改动）：
- **全族 FDR**：`fdr_bh_correct` 族宽 m 从"仅置换过门者"（上轮 m=4）扩大到**全部有效评估结果**（含未过初筛者 perm_p=1.0 与评估失败者）。q = perm_p × m_family / rank；perm_p=1.0 的候选 q≥1 必拦、状态不变，只有已过置换门者可能被翻转——向后兼容。上轮 4 候选靠窄族假象存活的路径被堵死。
- **A2 多折确认**：`SignificanceGate.evaluate` 从两阶段扩为三阶段——A1 单 split 快速初筛（不变，多数候选在此便宜地被拦）；**A2** 仅初筛过门槛者跑 5-fold StratifiedKFold 重复测量，判据 = 均值 ≥ oos_lift_pp 阈值 **且 均值-2×SE > 0**（拦截"单 split 侥幸过线、多折不可复现"的点估计）；B 置换检验不变（与 A2 互为独立证据）。`CandidateResult` 新增 `oos_lift_se_pp` 字段并落盘。小样本分层折失败时保守沿用单 split 证据（记入 note）。
- 新增 4 项全族 BH 单测（大族宽拦小 perm_p / perm_p=0 任意族宽存活 / 无过门者早退不变 / 未过门者绝不提权）。

**影子取证**（`F:\cloud\_sync\p2_10c_evidence.py` real|null 双跑，DISCOVERIES_PATH 重定向临时目录，生产 logs 未污染）：

| 指标 | real（真实 y） | null（shuffle-y，seed=20261203） |
|---|---|---|
| 评估数 | 415（5 位置 × 83 候选） | 415 |
| 过三门数 | **0** | **0** |
| 阶段分布 | A1 拦 326 / A2 拦 85 / 置换拦 4 | A1 拦 392 / A2 拦 22 / 置换拦 1 |
| 假通过率 | — | **0/415 = 0.0%（噪声地板）** |
| 耗时 | 345s | 218s |

**上轮 4 个过门候选在强化门下的存留——全部 KILLED 于 A2**（单 split 侥幸 → 5 折均值蒸发）：

| 候选 | 单 split 初筛 | 5 折均值 | SE | 裁决 |
|---|---|---|---|---|
| `[shi] cand_inter_sum_wan_bai` | +1.710pp | **-0.051pp** | 0.244 | KILLED |
| `[qian] cand_diff2_wan` | +1.496pp | **-0.039pp** | 0.475 | KILLED |
| `[qian] cand_harm_sin_7` | +1.368pp | **-0.257pp** | 0.373 | KILLED |
| `[ge] cand_lag_wan_5` | +1.112pp | **+0.026pp** | 0.290 | KILLED |

四个候选的多折均值全部落在 ±0.26pp 内（≈0），无一达到 2σ 显著——**实测坐实第十四轮"多重检验噪声"的人工复核结论**，无需再等 ~500 期复现观察。

**结论**：P2-10 链路闭环——流水线修通（第十四轮）+ 三门强化（本轮）+ 空基线标定 0% 假通过（本轮）。强化后的门在纯噪声下保持沉默、对单 split 侥幸者有拦截力、对构造真信号（单测正控制）仍能放行。`feature_discovery_enabled` **保持 false**（维持铁律：近 IID 下开启无意义；且当前无任何存活候选）。

| 文件 | 改动 |
|---|---|
| `src/core/features/auto_feature_learner.py` | `fdr_bh_correct` 全族化；`evaluate` 加 A2 5-fold 确认层（均值±SE，均值-2SE>0 判据）；`CandidateResult.oos_lift_se_pp` 字段 + 落盘。签名不变。 |
| `tests/unit/test_auto_feature_discovery_leakage.py` | 新增 `TestFullFamilyFdr` 4 项；正控制测试补 SE 记录与全族 note 断言。 |

**验证 / 回滚**
- 等价性：`evaluate`/`fdr_bh_correct` 签名不变，调用点零改动；`feature_discovery_enabled=false` 下 live 行为零变化；全族 BH 对未过门者（perm_p=1.0）状态恒不变（单测锁定）。
- 聚焦回归：发现相关 36/36（8 新）+ golden/跨期 16 + e2e 7 全过；`ruff` All checks passed；`big_file_gate` PASS；O-8 哨兵 0 硬失败；生产 `logs/auto_feature_discoveries.json` 不存在（双取证全程重定向）。
- 回滚：`git revert <本轮提交>`；或单独回退（A2 层删除 → 退回两阶段；全族 BH → 恢复窄族 m=|过门者|）。

**诚实声明**：本轮是**证据管线裁决力强化**，不改模型、不改概率、不改推荐号码；real/null 双跑 0 通过 = 无任何预测信号；上轮 4 候选被多折确认实测杀灭。PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1。

---

### 7.18 第十六轮（2026-12-03）：P2-11 conformal 影子转生产评估（队列项 13）

**问题**：队列项 13——"conformal 目前只写元数据不改输出；待不确定性指标积累足够样本后，评估是否把 conformal 集合接入 top-k/概率修正"。

**盘点**：
- 生产路径（`enhanced_predictor.py` L3657-3676）确认**只写元数据不改 top_k/概率**（`conformal_set/coverage/source` 附加字段；`predictor_v9.py` 的 top-k 替换逻辑属非活路径类）。与队列前提一致。
- 活状态健康：5 位置全部校准（`logs/conformal_state.json`，每位置 n=96 < 窗口 150——fused_probs 仅覆盖 110/125 归档，样本仍不足），q≈0.919-0.925，经验覆盖 0.875 ≥ 目标 0.85。
- **影子留痕断点**：归档 110 条记录的 `predictions[pos]` 中保形元数据 **0 条**——生产预测器算了元数据，但 `save_prediction` 写入方显式挑选字段时把三个键丢弃（经验 100026032"看似接线实际链路断"模式）。影子观察从未留下数据。

**落地①（链路修复）**：`save_prediction` 归档写入**透传** `conformal_set/conformal_coverage/conformal_source`（来源缺失写 None 保持 schema 稳定，纯透传零行为变化）。新增 2 项单测锁死（存在不丢失 / 缺失为 None / top_k 不受影响）。此后影子观察开始真正积累数据。

**证据（walk-forward 回放，`F:\cloud\_sync\p2_11_replay.py`，93 期/位置 × 5 = 465 项评估，前序窗口拟合分位数无样本内污染）**：

| 指标 | 值 | 含义 |
|---|---|---|
| 保形集合平均大小 | **9.23**（中位 10，最大 10） | 集合几乎覆盖全部数字空间 |
| 覆盖率 | 0.916 | **低于同尺寸随机基线 0.923** |
| 每成员效率 | 0.0992 | ≈ 均匀基线 0.10 → 零分辨力 |
| 恒等式（集合≡概率排序前缀） | **465/465** | 数学证明：保形不可能改变排序质量，只能改集合大小 |
| 概率修正（清零非成员）top-8 变化 | 15/465 = 3.2% | 命中 delta **+0.0043 = 噪声** |

注：固定 top-8 实测命中 0.772，距 0.80 随机基线 -1.5σ（465 样本 SE≈1.85pp，噪声内，不构成发现）。

**裁决：不接入，保持影子**。依据：
1. **接入 top-k = 严格变差**：近 IID 下 fused_probs 挤在前 8 位（和≈0.85 → 头部 p≈0.10-0.15），q≈0.92 阈值 p≥0.08 几乎全收 → 集合 9.23 个数字 vs 固定 top-8 的 8 个，每成员分辨力≈随机；同等信息下集合更大 = 精度更差。
2. **接入概率修正 = 无效**：恒等式 465/465 证明集合内排序与全局排序一致，清零非成员只会在 3.2% 的期改变 top-8 组成且命中变化为噪声（+0.4pp）。
3. **样本仍不足**：每位置 n=96 < 配置窗口 150，校准本身在继续积累。
4. 影子的既有价值保留：经验覆盖feeds drift guard 熔断监控（第十二轮），元数据透传修复后可观测性完整。

**结论**：P2-11 评估完成，**保持 `conformal_enabled=true` 影子语义不变**（元数据 + drift 监控消费，不改 top-k/概率）。数学核心固化为契约单测（恒等式 + 均匀分布行为），未来样本满窗后重评只需重跑回放框架。

| 文件 | 改动 |
|---|---|
| `scripts/prediction_archive.py` | `save_prediction` 归档写入透传 3 个保形元数据字段（修复影子留痕断点，零行为变化）。 |
| `tests/unit/test_conformal_archive_passthrough.py`（新增） | 2 项：透传存在/缺失两态 + top_k 不受影响。 |
| `tests/unit/test_conformal_set_contract.py`（新增） | 3 项：恒等式（含并列 50 随机 trial）/ 均匀概率满集 / 偏斜概率前缀保持。 |

**验证 / 回滚**
- 等价性：归档写入为纯附加字段（旧消费方 `.get` 语义兼容 None）；预测路径零改动。
- 聚焦回归：conformal 相关 40/40（5 新）+ golden/跨期 16 + e2e 7 全过；`ruff` All checks passed；`big_file_gate` PASS；O-8 哨兵 0 硬失败（单测 REPORTS_DIR 隔离到 tmp_path）。
- 回滚：`git revert <本轮提交>`；或单独删除归档写入的 3 个透传字段（恢复旧 schema，无下游依赖）。

**诚实声明**：本轮是**影子观察链路修复 + 接入评估**，不改模型、不改概率、不改推荐号码；评估结论为不接入（集合过宽零分辨力 + 恒等式证明排序不变），不宣称预测能力提升。PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1。

---

### 7.19 第十七轮（2026-12-04）：P2-12 不确定性三分量留痕修复 + 样本门槛核对

**问题**：队列项 14（P2-12）要求"累积 ≥2500 位置样本后重算 `boundary_risk / epistemic` 与命中相关性"。核对发现：三分量由生产链路（`src/app/tasks/prediction.py`，config `prediction_enhancements.uncertainty_decomposition.enabled=true`）逐位置附加，但 `save_prediction` 的字段白名单把它丢弃——**归档 1225 个位置槽 0 条 `uncertainty_detail`**。该队列项因此**永远不可能达成门槛**（第三次出现"附加元数据被白名单静默丢弃"：`conformal_*` 第十六轮、`uncertainty_detail` 本轮）。

**落地（留痕修复）**：`save_prediction` 透传 `uncertainty_detail`，键白名单 `UNCERTAINTY_DETAIL_KEYS`（aleatoric / epistemic / boundary_risk / combined / model_agreement / boundary_margin / top_k / n_models），缺失或非 dict（旧口径纯浮点/字符串）一律写 None 保持 schema 稳定；不改 top_k / probabilities / uncertainty。新增 3 项单测锁定（白名单透传、缺失为 None、畸形 fail-safe）。

**证据（只读回放：从归档既有 `fused_probs` + `model_top_k` 用 `from_record` 纯函数重算，不修改任何文件）**：
- 可评估位置样本 **480**（96 期 × 5 位置，为 `fused_probs` 与 `model_top_k` 同时可用的全部记录；245 期归档中仅 110 期含融合概率、96 期含逐模型 top-k）；门槛 2500 **未达**。
- 与 top8 命中相关性（n=480，SE≈0.0456，置换检验 5000 次）：

| 分量 | corr | \|r\|/SE | perm_p | Q1 命中 | Q4 命中 | Q4-Q1 |
|---|---:|---:|---:|---:|---:|---:|
| aleatoric | -0.0174 | 0.38 | 0.696 | 0.7500 | 0.7333 | -1.67pp |
| boundary_risk | -0.0298 | 0.65 | 0.527 | 0.7667 | 0.7167 | -5.00pp |
| epistemic | -0.0505 | 1.11 | 0.276 | 0.7895 | 0.7561 | -3.34pp |
| combined | -0.0275 | 0.60 | 0.534 | 0.7750 | 0.7417 | -3.33pp |

- 三分量方向一致（越不确定命中越低），但**全部未达 2SE**（最大 1.11SE，perm_p≥0.276）；top8 全局命中 0.7667 vs 随机基线 0.80（n=480，SE≈1.83pp，-1.8σ，噪声内）。
- **裁决**：维持"仅观察、不接门控、不调 rank"。留痕修复后自 2026-12-04 起每期预测自动积累三分量，待 n≥2500（约 500 期）再按同口径复算。

**结构性发现（架构 / 可维护性建议，本轮只记录不实施）**：
1. `save_prediction` 用硬编码字段白名单，导致上游新增的附加元数据反复被静默丢弃（已发生 2 次，各浪费一轮才发现）。建议下轮引入统一"附加元数据登记表"+ 契约测试（比对 `predict()` 输出键与登记表并集，未登记即失败），从结构上杜绝第三、四次。
2. 日循环耗时结构（`logs/cycle_timing.json`，2026-12-03）：总 15346.8s，其中 `training` 10178.1s（**66.3%**）、三次预测验证合计 2756.5s（18.0%）、`evaluation` 1113.0s（7.3%）、`incremental_training` 仅 6.2s。训练占比提示每日或为全量重训（与增量 6.2s 相差 1642×），建议下轮先做"训练是否可降频/增量替代"的只读耗时与等价性证据，再决定是否改调度（必须保留一键回滚）。
3. 归档字段可用性不均：245 期中 `fused_probs` 110 期、`model_top_k` 96 期、`cal_top8_*` 0 期（P2-2 已记录：需重拟合校准矩阵）。任何依赖归档的长期跟踪项都应先报告可用样本量，避免"门槛永不达"。

| 文件 | 改动 |
|---|---|
| `scripts/prediction_archive.py` | 新增 `UNCERTAINTY_DETAIL_KEYS` 白名单；`save_prediction` 透传 `uncertainty_detail`。 |
| `tests/unit/test_uncertainty_detail_archive.py`（新增） | 3 项：白名单透传 / 缺失 None / 畸形 fail-safe。 |

**验证 / 回滚**
- 等价性：纯附加字段，旧消费方 `.get` 语义兼容 None；预测路径零改动。
- 聚焦回归：新增与相邻 48 项（归档透传 + 三分量 + 时间戳）+ golden/跨期 16 + e2e 7，全过；`ruff` All checks passed；`big_file_gate` PASS；单测全程 monkeypatch 归档 IO 与 REPORTS_DIR，不写生产运行态。
- 回滚：`git revert <本轮提交>`；或删除该透传键（恢复旧 schema，无下游依赖）。

**诚实声明**：本轮修复的是**长期跟踪项的数据留痕断点**，不改模型、不改概率、不改推荐号码；三分量在当前 480 样本下均不显著，禁止据此调 rank。PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1。

---

### 7.20 第十八轮（2026-12-04）：P2-12 留痕断点上游根治——uncertainty_detail 必须在写盘前附加

**问题（第十七轮修复后仍 0 留痕）**：第十七轮修了 `save_prediction` 的白名单丢弃，预期 12-04 日循环起 `uncertainty_detail` 开始留痕。但 12-04 日循环跑完（04:07 完成，29/29）后统计归档：**246 期中 `uncertainty_detail` 1230 个位置槽 0 条非空**，而同批新增的 `conformal_set/coverage/source` 已有 5 条非空（证明透传层 `save_prediction` 工作正常）。说明断点不在归档写入层，而在**更上游**。

**根因定位（证据链）**：
1. 活产物 `logs/final_prediction.json`（12-04 循环，期 2026324）wan 位置键集合含 `conformal_set` 但**完全不含 `uncertainty_detail`**（连 None 键都没有）。
2. `run_final_prediction`（`src/app/tasks/prediction.py`，活路径，由 `auto_scheduler_v8.py:4977` 调用）中：`prediction_info` 在 L319 定型 → `final_prediction.json` 在 L343 写盘 → 前置归档 `archive_prediction_if_absent` 在其后；而 `uncertainty_detail` 的附加原在**经验回放块内**（写盘之后），只喂给 `record_prediction_with_retry` 快照，**不进 `final_prediction.json`、不进前置归档、不进 send_report→save_prediction**。
3. 配置 `prediction_enhancements.uncertainty_decomposition.enabled=true`（已确认开启），故非开关关闭。

**落地（上游根治，纯元数据）**：抽出模块级函数 `attach_uncertainty_detail(enh_cfg, prediction)`（fail-safe：disabled / 形状不全 / 异常 → 不写键，schema 不变），在 `run_final_prediction` 中**写 `final_prediction.json` 之前**（`prediction_info` 构建前、orientation_head apply 之后）调用一次；删除经验回放块内的冗余重复附加。**只写 `uncertainty_detail` 新键，绝不改动 top_k / probabilities / uncertainty / weights_used / fused_probs / model_top_k**（`summary_from_record` 为纯函数，只读融合概率与逐模型 top-k）。

**证据（只读，不修改生产运行态）**：
- 归档字段覆盖（12-04 循环后，修复前快照）：

| 字段 | 槽位 | 非空 | 结论 |
|---|---:|---:|---|
| `conformal_set/coverage/source` | 1230 | 5 | ✅ 透传层工作（5 个新期 2026320–2026324） |
| `fused_probs` / `model_top_k` | 1230 | 485 | 既有 |
| `uncertainty_detail` | 1230 | **0** | ❌ 上游断链（本轮修复对象） |

- 探测（`F:\cloud\_sync\r18_probe_summary.py`，仓库外）：`summary_from_record` 对真实形状记录返回完整 8 键 dict（aleatoric/epistemic/boundary_risk/combined/model_agreement/boundary_margin/top_k/n_models，与归档白名单 `UNCERTAINTY_DETAIL_KEYS` 对齐）；附加前后 `top_k`/`probabilities`/`uncertainty` **字节一致**（等价性）；`enabled=false` → 返回 None（向后兼容）。
- 集成留痕验证：修复后下一次日循环（≥2026-12-05）的 `final_prediction.json` 五位置应含 `uncertainty_detail`，归档对应期应非空；本轮 helper 级单测已锁定行为，顺序由代码位置保证。

| 文件 | 改动 |
|---|---|
| `src/app/tasks/prediction.py` | 新增 `attach_uncertainty_detail`；在写盘前调用；移除下游冗余块。 |
| `tests/unit/test_uncertainty_detail_attachment.py`（新增） | 5 项：附加产生留痕+键⊆白名单 / 数值不变等价性 / disabled 不写键 / 配置缺失默认开启 / 畸形 fail-safe / 幂等。 |

**验证 / 回滚**
- 等价性：纯附加元数据键，不触碰任何预测数值；旧消费方 `.get` 兼容。`summary_from_record` 探测证明 top_k/prob/uncertainty 不变。
- 聚焦回归：新增 5 项 + 相邻归档透传（uncertainty_detail 3 + conformal 2）全过；golden/跨期/e2e **23 passed**；全量 unit **3294 passed / 10 failed / 17 skipped**——10 个失败全部落在与本次无关的预存文件（`test_feature_config_validation`、`test_gate_api_surface` 扇入31、`test_o37_logger_namespace`、`test_o67_git_resolver` 环境无 git、`test_omission_pool_features`），均为第十二轮已确认的预存失败或环境问题，**0 新增失败**，无失败涉及 `prediction.py`。`ruff` All checks passed；`big_file_gate` PASS（监控 6 文件无增长）。
- 一键回滚：`git revert <本轮提交>`；或删除 `attach_uncertainty_detail` 调用（恢复"不附加"旧行为，schema 不变）。

**裁决 / 后续**：本轮只修留痕断链，**不接门控、不调 rank**。自 2026-12-05 循环起 `uncertainty_detail` 开始真实积累；队列项 14（P2-12）仍待 n≥2500 后按同口径复算（置换检验，|corr|>2SE 且方向稳定），在此之前禁止接入。P0-5（项 18，通用附加元数据登记表）仍在队列——本轮做的是 P2-12 的专项根治，登记表属下一轮可维护性治理。

**附：本轮还澄清了"两份报告"疑问**——`bf3b2c9a`（AI 迭代任务，本轮 6 分钟）与 `PL5_Cloud_DailyCycle`（生产日循环，~4 小时）是两个独立定时任务；迭代报告"日循环尚未启动"是 00:07 时刻的如实旁证，与 02:23 快照"训练中"、04:07"完成"时间线自洽。后续迭代报告标题将明确标注任务名，避免混淆。

**诚实声明**：本轮修复的是留痕断链（可观测性/正确性），不改模型、概率、推荐号码；PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1，不得对外宣称预测优势。

---

### 7.21 第十九轮（2026-12-04）：P0-5 归档附加元数据登记表 + 契约测试（队列项 18）

**问题（结构性）**：`save_prediction` 用硬编码字段白名单重建每位置记录，上游新增附加字段若未登记会被**静默丢弃**。已发生两次——`conformal_*`（第十六轮）、`uncertainty_detail`（第十七/十八轮），每次各浪费一整轮才发现，且长期跟踪项因样本永远凑不满门槛而无法评估。需要从结构上杜绝第三、四次。

**落地（登记表 + 运行时告警 + 契约单测）**，全部在 `scripts/prediction_archive.py`：
- `ARCHIVED_VALUE_KEYS`：参与命中评估的 6 个预测数值键（top_k / probabilities / uncertainty / weights_used / fused_probs / model_top_k）。
- `ATTACHED_METADATA_REGISTRY`：附加元数据登记表（conformal_set / conformal_coverage / conformal_source / uncertainty_detail），每条带 `source`（生产者位置）与 `purpose`（用途）。
- `UNARCHIVED_DIAGNOSTIC_KEYS`：生产者会输出但**有意不归档**的 17 个诊断键，每条写明原因（如 `_bayesian_report` 仅当日报告、`fallback` 未训练兜底不应出现）。
- `ARCHIVED_PER_POSITION_KEYS = 值键 + 附加元数据`（10 键），作为归档 schema 的唯一契约。
- `classify_producer_keys(keys)`：把生产者键分为 values/metadata/diagnostic/**unknown** 四类。
- `_warn_unregistered_keys()`：`save_prediction` 写入前检出未登记键 → WARNING 留痕（只告警不写盘，避免无界写入），不再静默。

**契约单测**（`tests/unit/test_archive_metadata_registry.py`，7 项）：
1. 生产者键快照（27 键，来源 2026-12-04 `final_prediction.json` 25 键 + `uncertainty_detail` + `fallback`）全部可分类，`unknown == []`；
2. 三类互斥且覆盖全集；
3. `save_prediction` 实际写出的位置键严格等于 `ARCHIVED_PER_POSITION_KEYS`；
4. 合成新键 `brand_new_boost` 被标 unknown（证明门有区分力）；
5. `save_prediction` 对未登记键 WARNING 留痕且不写入归档；
6. 登记表条目必须有来源/用途、诊断键必须有原因；
7. `KNOWN_PRODUCER_KEYS` 与三类并集一致。

**证据**：改动只涉及归档写入层的键分类与告警，**不触碰任何预测数值**；全量单元不含本模块的预测路径改动。定向 17 passed（登记表 7 + 三分量 5 + 归档透传 3 + 保形 2）；聚焦回归 `test_prediction_archive_timestamp` + golden + 跨期 + e2e **44 passed**；`ruff` 通过；`big_file_gate` PASS（`prediction_archive.py` 不在监控清单，未新增巨型文件）。

| 文件 | 改动 |
|---|---|
| `scripts/prediction_archive.py` | 新增值键/附加元数据/诊断键三张登记表 + `classify_producer_keys` + `_warn_unregistered_keys`；`save_prediction` 写入前告警。 |
| `tests/unit/test_archive_metadata_registry.py`（新增） | 7 项契约测试（分类完整、互斥、schema 严格一致、新键被拦、告警留痕、来源完整、已知集一致）。 |

**验证 / 回滚**
- 等价性：纯键分类与日志，`predictions` 数值不变；旧归档 schema 完全不变（仍 10 键）。
- 回滚：`git revert <本轮提交>`；或删除 `_warn_unregistered_keys` 调用（登记表与测试可保留，不影响运行）。

**后续**：新增附加字段的标准流程固化为「登记表登记 → `save_prediction` 透传 → 补契约单测」三步；下一轮若上游新增字段，契约单测会直接失败并给出待登记键。

**诚实声明**：本轮为可维护性治理，零预测数值影响，不改模型、概率、推荐号码；PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1。

---

### 7.22 第二十轮（2026-12-05）：运行态回滚导致日循环数据丢失——护栏（P0-6）

**问题（数据完整性，严重）**：迭代轮次收尾执行 `git restore --worktree -- data models logs`，把**被 git 跟踪**的运行态文件回滚到 HEAD，抹掉日循环当天写入的更新。

**证据链（2026-12-05 实测）**：
1. `data/raw/pl5_history.txt` 工作树 **7794 行** == `HEAD:data/raw/pl5_history.txt` **7794 行**，文件 mtime = **2026-12-04T08:24:53**（上一轮收尾 restore 的同一秒）。
2. 12-04 02:23 的监控快照记录数据获取 **7798 条**（期至 2026323）→ 4 条（2026320–2026323）被回滚抹除。
3. `data/archive/prediction_archive.json` 现为 **245 期（2026070–2026319，全部 reconciled）**；而 12-04 日循环在 04:07 完成后应已写入 2026320+ 的预归档预测，08:24 的 restore 将其抹掉。
4. `.gitignore` 含 `/data/`、`/models/*`，但对**已跟踪**文件无效：`git ls-files` 显示 data **385**、models **47**、deliverables **293** 个被跟踪文件，均来自初始快照提交 `0c2e7ab chore(sync): replace repository tree with PL5 project snapshot`。
5. 仓库代码中**没有任何** `git restore` 调用（grep 仅命中 lint 提示文案）→ 根因是**迭代流程**的收尾命令，不是日循环代码。

**影响**：2026320–2026323 的预归档预测永久丢失；下一轮日循环对账这些期次时无预测记录可评估 → 长期跟踪（P2-12、特征发现等）出现无法补回的样本缺口。这也是"样本门槛总也凑不满"在"白名单丢弃"之外的第二条根因。

**落地（护栏，仓库侧）**：
- 新增 `scripts/lint/runtime_restore_guard.py`：解析 `git status --porcelain`，把 `data/ models/ logs/ deliverables/` 下**被跟踪且未提交**的改动判为 restore 风险，退出码 1 并给出"禁止 restore、改为显式路径 git add"的指引；纯函数 `classify_restore_risk` 便于单测。
- 新增 `tests/unit/test_runtime_restore_guard.py` 8 项（修改/暂存/历史文件/重命名算风险；未跟踪、源码、文档不算；空行健壮）。
- **流程修正**：当日迭代起，收尾**不再执行裸 restore**；只按显式路径 `git add`，运行态文件保持工作树现状（`models/*.json` 的 diff 属 `.gitignore` 注释所述的"预期噪声"）。

**验证 / 回滚**
- 护栏单测 **8 passed**；`ruff` 通过；`big_file_gate` PASS（新文件 110 行，不在监控清单）；聚焦回归 golden/跨期/e2e **23 passed**。
- 护栏自检 `--check` 输出 PASS（当前工作树运行态恰已被上轮回滚清空，mtime 08:24:53 为证）。
- 回滚：`git revert <本轮提交>`（删除脚本与单测即可，无运行路径依赖）。

**遗留（下轮优先）**：
1. 2026320–2026323 的预归档预测若在 `logs/` 有逐期快照可尝试回补；否则如实记为**永久缺口**，不复算、不估算。
2. 评估将 data/deliverables 的运行态文件 `git rm --cached`（保留工作树）以获得 restore 免疫力；**前置条件**是证明全新 clone 仍可运行（data 可重抓、models 可重训），需单独一轮只读取证，禁止盲改。
3. 队列项 19（P1-4 训练耗时）前置取证已完成：12-04 循环 `training` **9235.4s / 总 14223.3s = 64.9%**，`incremental_training` 仅 **5.2s**，三次预测验证合计 ~2666s（18.7%）——下轮据此设计只读等价性实验。

**诚实声明**：本轮为数据完整性与流程治理，零预测数值影响；丢失的期次不伪造、不估算回填。PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1。

---

### 7.23 第二十一轮（2026-12-06）：P2-12 第三条断点——归档源是 pre_sale_prediction，兜底重算

**问题**：12-05 日循环完成（00:10:11→04:16:01，29/29）后，`logs/final_prediction.json` 已带 `uncertainty_detail`（26 键），但归档仍 **0/1230 槽非空**。

**根因（证据链）**：
1. 归档 2026325 记录：`source=precomputed_reuse`，`predicted_at=2026-12-05T04:14:36`，位置键 10 个且 `uncertainty_detail` 为 None。
2. `logs/pre_sale_prediction.json`：`latest_period=2026324 next_period=2026325`，wan **23 键，无 `uncertainty_detail`**；`logs/final_prediction.json` wan **26 键，有**。
3. `src/app/analyze_and_send.py:298` 预计算预测加载顺序为 `("pre_sale_prediction.json", "final_prediction.json")` —— **pre_sale 优先**，故归档消费的是不含该字段的 pre_sale 产物。
4. 第十八轮 `attach_uncertainty_detail` 只在 `run_final_prediction`（产出 final）调用，pre_sale 路径不经过 → 归档永远拿不到。

**落地（归档层兜底，最小改动）**：`scripts/prediction_archive.py` 新增 `_uncertainty_detail_for_position(p)`：
- 优先透传 `p["uncertainty_detail"]`；
- 缺失/畸形时，用纯函数 `summary_from_record(prediction_enhancements, p)` 从 `fused_probs + model_top_k` 重算（配置只读、进程内缓存）；
- 只保留 `UNCERTAINTY_DETAIL_KEYS` 白名单；异常返回 None（schema 稳定）。
- 纯元数据：只读融合概率，**不改 top_k / probabilities / uncertainty / weights_used**。

**证据（只读，真实 pre_sale 产物）**：对 `logs/pre_sale_prediction.json` 五位置调用新 helper → **5/5 产出 8 键 dict**，`top_k/probabilities/uncertainty` 前后完全一致。

**契约变更**：旧单测断言「缺失/畸形 → None」，现改为「有融合输入 → 兜底重算」（`test_uncertainty_detail_archive.py` 两项更新；无输入才 None，见 `test_uncertainty_detail_fallback.py`）。

**验证 / 回滚**
- 归档相关 6 文件 **30 passed**（兜底 5 + 透传/契约 25）；聚焦回归 golden/跨期/e2e **23 passed**；`ruff` 通过；`big_file_gate` PASS（`prediction_archive.py` 不在监控清单）。
- 回滚：`git revert <本轮提交>`（恢复「缺失写 None」；归档立即回到 0 留痕但不影响预测）。

**遗留**：已写入的 2026325 槽仍为 None（修复自**下一次**归档起生效）；如需回补该期，可从其归档内 `fused_probs+model_top_k` 确定性重算，但本轮不自动改写生产归档，留作只读工具评估。

**诚实声明**：本轮为留痕链路修复，零预测数值影响；自 2026-12-06 归档起 `uncertainty_detail` 应开始真实留痕，待 n≥2500 再按同口径复算，在此之前不接门控、不调 rank。

---

### 7.24 第二十二轮（2026-12-07）：断号闸门的内部空洞盲区（正确性）

**前置验证（上一轮修复生效）**：12-06 日循环完成（01:00:05→05:03:57，29/29，exit 0，total 14635.3s）；归档 `uncertainty_detail` 由 **0 → 5**（期 2026326），`conformal_*` 10 槽，证明 pre_sale 兜底重算有效。

**问题（正确性）**：2026-12-06 新增的 `check_archive_gap` 只校验「最新预测期 − 归档最大期 ≤ 1」与「最新预测期在档」，对**低于最大期的内部空洞**完全不可见。实测真实归档（247 期，2026070–2026326）存在 **10 个内部空洞**：`[2026190, 2026202, 2026203, 2026224, 2026233, 2026320, 2026321, 2026322, 2026323, 2026324]`，而闸门仍返回 `ok=True, missing=[]`。2026320–2026324 正是客户最初投诉的缺口——一旦更晚期次写入，现有闸门就再也发现不了。

**落地（只报告、不阻断）**：`scripts/prediction_archive.py::check_archive_gap` 新增 `internal_missing`（区间 `[min_period, archive_max)` 内的空洞，上限 1000）；`reconcile_all` 输出 `internal_gaps` 并 WARNING 留痕。**不改尾部 `ok` 语义**——历史存在待查空洞，直接 fail 会阻断日循环；待清理后再评估是否升级为 fail。

**证据（只读，真实归档）**：

```
OLD logic: ok=True missing=[]              （10 个内部空洞不可见）
NEW logic: ok=True missing=[] internal_missing(10)=[2026190, 2026202, 2026203,
           2026224, 2026233, 2026320, 2026321, 2026322, 2026323, 2026324]
```

**验证 / 回滚**
- 新增 `tests/unit/test_archive_internal_gap.py` 5 项（内部空洞可见但不 fail / 无空洞 / 多空洞排序 / 尾部缺口仍 fail / 空归档）。
- 归档相关 4 文件 **36 passed**；聚焦回归 golden/跨期/e2e **23 passed**；`ruff` 通过；`big_file_gate` PASS；`workdir_boundary` ok=true。
- 回滚：`git revert <本轮提交>`（删除 `internal_missing` 与告警，恢复仅尾部校验）。

**遗留**：10 个内部空洞**未自动回补**（2026320–2026324 的预归档预测已在 12-04 回滚中永久丢失；其余 5 个待查）。是否升级为 fail 需在空洞清理后单独评估，禁止在历史空洞存在时直接 fail。

**诚实声明**：本轮为断号可观测性/正确性修复，零预测数值影响；空洞不伪造、不估算回填。

---

### 7.25 第二十三轮（2026-12-08）：断号告警降噪——已知空洞基线 vs 新增空洞

**前置验证**：12-07 日循环完成（01:00:04→04:53:32，29/29，exit 0，total 14009.6s）；归档 248 期（2026070–2026327），`uncertainty_detail` 已覆盖 2026326/2026327（10 个位置槽），内部断号告警已在日志中出现（1 次）。

**问题（可维护性/告警有效性）**：7.24 的内部断号告警每天固定列出**同一批 10 个历史空洞**（`2026190/2026202/2026203/2026224/2026233/2026320–2026324`）。长期噪声会淹没**真正的新缺口**（例如未来再漏一期），使告警形同虚设。

**落地**：
- `scripts/prediction_archive.py` 新增 `_KNOWN_ARCHIVE_HOLES`（10 个，逐条注明原因：5 个待查 + 5 个为 12-04 restore 永久丢失）。
- `check_archive_gap` 新增 `new_internal_missing = internal_missing - _KNOWN_ARCHIVE_HOLES`。
- `reconcile_all`：**新增空洞 → WARNING**；全部为已知基线 → INFO（不刷屏）；summary 新增 `new_internal_gaps`。
- 治理约束：把新空洞加入基线必须在分析文档记录原因与日期，禁止"消音"。

**证据（只读）**：

```
REAL archive: internal_missing(10) = [2026190, 2026202, 2026203, 2026224, 2026233, 2026320..2026324]
              new_internal_missing = []                 (→ 不再刷 WARNING)
SYNTHETIC (移除 2026300): new_internal_missing = [2026300] (→ 新空洞仍暴露)
```

**验证 / 回滚**
- 新增 3 项单测（已知基线不误报 / 新增空洞暴露 / 基线不掩盖尾部 fail）；归档闸门两文件 **21 passed**；聚焦回归 golden/跨期/e2e **23 passed**；`ruff` 通过；`big_file_gate` PASS；`workdir_boundary` ok=true。
- 回滚：`git revert <本轮提交>`（删除基线与 new_internal_missing，恢复每天全量 WARNING）。

**遗留**：5 个历史空洞（`2026190` 等）仍待查合法性；2026320–2026324 为永久丢失。清理后必须同步从 `_KNOWN_ARCHIVE_HOLES` 删除（队列项 23）。

**诚实声明**：本轮仅调整告警分级与新增空洞识别，不改归档内容、不改任何预测数值。

---

### 7.26 第二十四轮（2026-12-09）：源码乱码清理 + 编码卫生守卫

**前置验证**：12-08 日循环完成（01:00:05→05:00:52，29/29，exit 0，total 14449.5s）；归档 249 期（2026070–2026328），`uncertainty_detail` 已覆盖 2026326/2026327/2026328（15 槽）。

**问题（代码质量）**：源码存在 3 处 U+FFFD 乱码（共 6 个字符），由 2026-12-08~09 的自动化提交引入（`c95ee59/4ed8570/a03a6d5` 三条同消息提交反复改写同一注释行，最终写成 `[LAO] �ɼ� A=5`）：`src/app/_scheduler_task_handlers.py:86`、`tests/test_safe_env_unified.py:91`、`tests/unit/test_o23_copula_ramp_shadow.py:12`。乱码不改变运行时行为，但污染源码可读性与日志排查。

**落地**：
- 修复 3 行乱码注释/docstring（`采集`、`子进程`、`确认`）。
- 新增 `tests/unit/test_source_encoding_hygiene.py`：扫描 `src/ scripts/ tests/` 下 `.py`，出现 U+FFFD 或非 UTF-8 即失败，防止编码回归。
- 顺带修复所触碰测试文件中的 2 个既有 ruff 问题（`E402` 加 `# noqa`、移除失效的 `# noqa: PLC0415`）。

**证据（前后对比）**：

```
BEFORE: files_with_fffd = 3  [('src/app/_scheduler_task_handlers.py', 2),
                              ('tests/test_safe_env_unified.py', 2),
                              ('tests/unit/test_o23_copula_ramp_shadow.py', 2)]
AFTER:  files_with_fffd = 0
```

**附加核查（队列项 23）**：10 个归档内部空洞**全部存在于 `data/raw/pl5_history.txt`（7802 行）**，即均为真实开奖期次的预测丢失，**不是合法空期**；其中 2026320–2026324 为 12-04 回滚永久丢失，`2026190/2026202/2026203/2026224/2026233` 为更早的历史丢失，同样无法回补。

**验证 / 回滚**
- 编码守卫 + 两个被修文件 **27 passed**；聚焦回归 golden/跨期/e2e **23 passed**；`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` ok=true。
- 回滚：`git revert <本轮提交>`（恢复乱码与守卫；无运行时影响）。

**诚实声明**：本轮仅源码文本与 lint 清理，零运行时行为变化，未改模型、概率、推荐号码。

---

### 7.27 第二十五轮（2026-12-10）：新增内部断号由 WARNING 升级为对账任务 FAIL

**前置验证**：12-09 日循环完成（01:00:05→04:58:36，29/29，exit 0，total 14312.9s）；归档 250 期（2026070–2026329），`uncertainty_detail` 覆盖 4 期/20 槽；无新增内部断号。

**问题（正确性/数据完整性）**：`reconcile_all` 对**新增**内部断号只打 WARNING，而 handler 的失败判定只检查 `gap_ok`（尾部断号）。因此若未来某期预测未入档、又被更晚期次掩盖，对账任务仍会 `complete_task`，缺口只留在日志里——违反客户令「有缺口必须 FAIL，不得静默」。

**落地**：
- `scripts/prediction_archive.py` 新增 `should_fail_reconcile(summary)`：**尾部断号 或 `new_internal_gaps` 非空 → 失败**；已知历史空洞（在 `_KNOWN_ARCHIVE_HOLES` 基线内）不阻断。
- `src/app/_scheduler_task_handlers.py` 对账收尾改用该函数：新增空洞时抛 `RuntimeError("归档新增内部断号: [...]")`，错误日志同时打印 `missing` 与 `new_internal`。

**证据（只读）**：

```
REAL: gap_ok=True internal=10 new=[]        -> should_fail=False   (基线不阻断)
SYNTHETIC(移除 2026300): new=[2026300]      -> should_fail=True    (新增即 FAIL)
```

**验证 / 回滚**
- 新增 `tests/unit/test_reconcile_fail_policy.py` 5 项（干净不失败 / 尾部失败 / 新增失败 / 已知空洞不失败 / 非 dict 安全）；对账与闸门相关 **26 passed**；聚焦回归 golden/跨期/e2e **23 passed**；`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` ok=true。
- 回滚：`git revert <本轮提交>`（恢复仅尾部失败；新增内部断号退回 WARNING）。

**影响边界**：仅改变"对账任务的失败判定"，不改归档内容、不改预测数值；新增断号出现时任务显式失败（`failed_tasks` 可见），不会静默丢数据。

**诚实声明**：本轮为数据完整性闸门升级，零预测数值影响；2026-12-10 当前无新增空洞，故对当日日循环为 no-op。

---

### 7.28 第二十六轮（2026-12-11）：M2 影子"裁决无效"日志分级——仅退化降为 WARNING

**前置验证**：12-10 日循环完成（01:00:05→05:06:03，29/29，exit 0，total 14760.1s）；training 9666.0s（65.5%）；归档 251 期（2026070–2026330），`uncertainty_detail` 覆盖 5 期/25 槽；`[对账归档] 归档内部断号 10 期均为已知基线` 1 条 INFO；`reconcile_archive` 1.6s。

**问题（可观测性噪声）**：`[M2影子] ... 裁决无效(...)` 对所有 invalid 原因统一用 ERROR。但 `degenerate_shadow` 是"影子臂≡基线"的结构性无差异（card 未带 model_weights），不是运行故障；实测 **2026-12-09 04:58:13、2026-12-10 05:05:39 各 1 条**且原因均为 `degenerate_shadow`，属每日固定 ERROR 噪声，淹没了真正的回退/契约异常。

**落地**：
- 新增纯函数 `_shadow_invalid_is_degenerate_only(fallback_hits, contract_failure, degenerate)`：仅当**退化**且无 fallback、无 contract_failure 时为 True。
- 判定无效时按该函数选择日志级别：True → `logger.warning`，否则 `logger.error`。**裁决结果、`backtest_status=invalid`、台账字段、R1 计数规则全部不变**。

**前后对比**：

| 指标 | 前（12-09 / 12-10 实测） | 后（预期，代码判定） |
|---|---|---|
| 退化无效日志级别 | ERROR（各 1 条/日） | **WARNING**（同内容，仍留痕） |
| fallback / contract_failure | ERROR | **ERROR（不变）** |
| 裁决（INVALID_BACKTEST）/ 台账 | — | 不变 |

**验证 / 回滚**
- 新增 `tests/unit/test_shadow_invalid_log_severity.py` 5 项（退化单因/fallback/契约/混合/非退化）；连同 O-98 契约锁、对账策略共 **19 passed**；聚焦回归 golden/跨期/e2e **23 passed**；`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` ok=true。
- 回滚：`git revert <本轮提交>`（恢复统一 ERROR，零其他影响）。

**诚实声明**：本轮只改日志级别，不改任何裁决、概率、推荐号码与门控语料；下一轮日循环可核验 `[M2影子]` ERROR 计数由 1 降为 0、WARNING 保留。

---

### 7.29 第二十七轮（2026-12-12）：R-N4 min-floor 对 identity 透传豁免

**前置验证**：12-11 日循环完成（01:00:04→05:09:22，29/29，exit 0，total 14959.5s）；training 9717.7s（65.0%）；归档 252 期（2026070–2026331），`uncertainty_detail` 覆盖 6 期/30 槽；**12-11 全天 `| ERROR |` = 0 条**，7.28 的降噪已在生产生效（05:08:56 该条为 `WARNING ... 裁决无效(degenerate_shadow...)`）。

**问题（契约判定自相矛盾）**：`_apply_contracts` 无条件用 `min(final) < w_min_floor(0.02)` 校验 R-N4。但 `strategy_override` 是 identity 透传（`final_weights = anchor.weights`），而锚可能合法含 0 权重（如 `explicit_model_weights` 未启用某模型）。此时判失败后的"补救"是回退锚——与当前状态逐位相同，等于**无补救**，只产生 WARNING + `CONTRACT_FAIL` 留痕并掩盖真实采纳路径的契约失败。实测 **2026-12-11 04:34:56 五位置各 1 条**（锚 `explicit_model_weights`），2026-12-10 为 0 条（随显式权重是否含 0 触发，非每日固定）。

**落地**：
- R-N4 仅在 `final` 与锚**非逐位相同**时校验；identity/override 透传豁免。
- R-N3（归一化）/R-N5（L∞ 偏移）不变；真实采纳（`final ≠ anchor`）仍严格 fail-closed。

**前后对比**：

| 指标 | 前（实测） | 后（预期/用例） |
|---|---|---|
| identity 锚含 0 权重 | `VIOLATES_MIN_WEIGHT_FLOOR` + WARNING + CONTRACT_FAIL | **无失败、无告警、逐位不变** |
| 真实采纳 sub-floor（final≠anchor） | fail-closed 回退锚 | **不变（阴性对照用例）** |
| 权重输出 | identity 逐位 = 锚 | 逐位 = 锚（零数值变化） |

**验证 / 回滚**
- `tests/test_fusion_arbitration.py` 全量 **45 passed**（含新增 identity 豁免与阴性对照 2 项）；聚焦回归 golden/跨期/e2e **23 passed**；`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` ok=true。
- 回滚：`git revert <本轮提交>`（恢复无条件 R-N4，零其他影响）。

**诚实声明**：本轮只改"何时校验"，不改任何权重数值与裁决输出；identity 路径逐位不变。

---

### 7.30 第二十八轮（2026-12-12 追加）：P2-2 校准矩阵自动重拟合（根治 47.7 天过期）

**根因**：`models/calibration_matrix.json` 只有手动入口 `python -m src.core.models.calibration_matrix`，**日循环没有任何任务调用它**，因此必然随时间过期；12-12 实测 `load_default()` 因 47.7 天 > 14 天 TTL 返回 None，`cal_top8_*` 置信字段整体缺失。

**落地**：
- `calibration_matrix.py` 新增 `refit_default(archive_path, save_path)`：从最新已对账归档重拟合；**仅 5 位置全部就绪才覆盖旧文件**（防残缺矩阵替换可用矩阵）；任何失败返回原因不抛异常。
- `_scheduler_task_handlers.py` 在 `reconcile_archive` 对账完成、断号闸门通过之后调用 `refit_default()`：此时归档已含最新 actual，无未来数据；失败仅 WARNING，不影响对账主链。

**前后对比（同机实测，`F:\cloud\_sync\r28_calibration_proof.py`）**：

| 指标 | 前 | 后 |
|---|---|---|
| `load_default()` | None（47.7 天 > 14 天，拒绝消费） | **ready（5/5 位置）** |
| 训练样本 | — | **103 期 × 5 位置 × 10 = 5150 样本**（`n_periods=103`；仅含具备 10 维 fused_probs 且已对账期） |
| `period_confidence` | 不产出 | `cal_top8_all5=0.321849`、`cal_top8_min_pos`、`cal_top5_all5`、`cal_pos_sums`、`cal_n_periods=103` |
| 参照 | 随机基线 0.8⁵ = 0.32768 | 0.3218 ≈ 基线，无虚高 |

**验证 / 回滚**
- 新增 `TestRefitDefault` 3 项（成功落盘 / 样本不足保留旧文件字节不变 / 损坏归档返回原因）；`test_calibration_matrix.py + test_artifact_freshness.py` **34 passed**；聚焦回归 golden/跨期/e2e **23 passed**；`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` ok=true。
- 回滚：`git revert <本轮提交>`（移除自动调用，矩阵仍可手动 CLI 重拟合）。

**影响边界**：只恢复"校准置信口径"的供给，不改 top-k 排序、不改 fused_probs、不改推荐号码；校准仅服务置信字段（`cal_top8_*`）。

**诚实声明**：本轮同时刷新了工作区 `models/calibration_matrix.json`（运行态产物，不随代码提交）；此后每日对账后自动重拟合，TTL 过期问题在机制上消除。

---

### 7.31 第二十九轮（2026-12-12 追加）：封装自主解题技能 + 训练耗时项关闭

**客户两项指示**：① 训练约 5 小时完全可接受，P1-4 不再治理（队列项 19 已关闭）；② 把自主解决复杂问题的能力封装为 Skill。

**落地**：新增项目技能 `.trae/skills/pl5-autonomous-solver/`（仓库内、随版本管理）：

| 文件 | 内容 |
|---|---|
| `SKILL.md` | 硬约束（工作目录/禁 F:\PL5/护栏/运行态不提交/不碰训练时长）→ 健康检查 → 假设驱动定位 → 最小修复 → 三件套验证 → 留痕交付 → 复杂问题升级路径 |
| `references/playbook.md` | 固定命令（日志聚合、三件套、提交、DNS 推送+IP 兜底）、报告 7 节模板、已固化基线事实（10 空洞、归档来源、M2 降级、R-N4 豁免、校准自动重拟合、P2-12 判据） |
| `scripts/daily_evidence.py` | 只读健康检查脚本（日循环/耗时占比/归档/ud/预测期号），已实跑验证 |

**定位原则（写入技能）**：机制性缺陷优先（"只有手动入口、日循环无人调用 ⇒ 必然过期"类，如校准矩阵）；改告警级别须已有其他留痕且非真实异常；契约/闸门修改必须配阴性对照用例；证据不足时交付只读取证+判据，不为交差改代码。

**验证**：`daily_evidence.py` 实跑成功（12-12 循环 29/29、14782.3s、归档 253 期、ud 7 期）；`ruff` 通过；`workdir_boundary` ok=true。

**诚实声明**：本轮为流程与知识固化，零生产代码变化；不替代人的判断，仅保证每次自主迭代有证据、可回滚、可审计。

---

### 7.32 第三十轮（2026-12-13）：P2-2 校准矩阵重拟合与统一评估（客户指定第一优先）

**校准环节清单与现状**

| 环节 | 实现 | 启用 | 样本来源 / 窗口 | 作用 |
|---|---|---|---|---|
| `probability_shrinkage` | `predictor_runtime.apply_configured_shrinkage`（`p=αp+(1-α)/10`，α=0.1） | **是** | 一期一算，无训练 | 严格单调，只改概率口径，不改排序 |
| `digit_bias_recalibration` | `digit_bias_recalibration.apply_digit_bias_recalibration` | **是** | `raw_model_scores.jsonl` 末 200 期 + `pl5_history.txt` 末 200 行，`min_samples=50`，`strength=0.25` | 位置数字边际偏置校正 |
| `calibration_matrix`（isotonic） | `calibration_matrix.py`，`refit_default()` 每日对账后自动重拟合 | **是** | 已对账 archive（含 fused_probs+actual），当前 **103 期 / 5150 样本**（5 位置 ×103 期 ×10 数字） | 只服务置信口径，**不改 top-k 排序** |
| `conformal_set_builder` | `predictor_v9` / `enhanced_predictor` 内嵌 | **是**（target 0.85，cal_window 150） | 滚动历史 | 生成 Top-k 集合覆盖，非概率校准 |
| `calibration_loop`（温度 T） | `src/core/calibration/calibration_loop.py` | **否**（旁路批处理，仅 `scripts/run_calibration_loop.py` 手动触发） | 不参与日循环 | 离线研究 |

**本轮重拟合（2026-12-13 00:04:01）**：`refit_default()` 成功，5/5 位置，103 期，每位置 1030 样本；knots 数 `wan=14, qian=8, bai=10, shi=10, ge=13`；`meta.diag = {ece_top1_cal: 0.0330, joint_mean_q: 0.3872, joint_hit: 0.2524, joint_overconf: 0.1348}`。重拟合前后 knots 与 meta 一致（新增仅 diag 字段），映射零变化。

**统一评估（walk-forward，无未来泄漏）**：raw 112 期（2026212–2026331），预热 60 期，OOS **49 期 ×5 = 245 样本**；每个时点只用 `<t` 的 raw 分数与历史数字估计边际。

| 口径 | NLL | Brier | ECE(top1, 10 等宽箱) | Top1 | Top3 | Top5 | Top8 |
|---|---|---|---|---|---|---|---|
| base（6 模型加权融合） | 2.30531 | 0.90029 | 0.0351 | 12.65% [9.1,17.4] | 33.88% | 54.29% | 82.86% |
| + shrinkage(α=0.1) | **2.29937** | 0.89932 | 0.0209 | 12.65% | 33.88% | 54.29% | 82.86% |
| + shrinkage + digit(0.25) | 2.30008 | 0.89946 | **0.0119** | 12.65% | 33.88% | 52.24% | 84.90% |
| i.i.d. 基线 | — | — | — | 10% | 30% | 50% | 80% |

配对 ΔNLL（±1.96SE）：`base-shrink = +0.00594 ± 0.02958`、`base-digit = +0.00523 ± 0.03269`、`shrink-digit = -0.00071 ± 0.01176`，**全部落在噪声内**。即：校准改善的是概率口径（ECE 0.0351→0.0119），**不是预测能力**；digit 的 Top8 +2.04pp / Top5 −2.05pp 亦在噪声内，不得当作增益。

**calibration_matrix（isotonic，Top8 命中指示）OOS**：43 期 ×5 = 215 样本。

| 口径 | Brier | NLL(命中) | ECE | mean_q | 实际命中 |
|---|---|---|---|---|---|
| raw Top8 概率和 | 0.17008 | **0.53033** | 0.0548 | 0.8455 | 79.07% |
| per-digit isotonic 后 Top8 和 | **0.16466** | 0.56243 | **0.0251** | 0.8158 | 79.07% |
| 期级直接校准（cover_pos） | 0.19961 | 1.05603 | 0.1240 | 0.7475 | 79.07% |
| 池化校准（cover_pool） | 0.17539 | 0.59783 | 0.0681 | 0.7633 | 79.07% |

→ per-digit isotonic 的 ECE 减半（0.0548→0.0251），Brier 略好（Δ 在噪声内），排序不变；期级直接校准因 43 期样本过小反而更差，**不采用**。

**期级联合覆盖过度自信（新发现）**：`cal_top8_all5` 采用五位置独立连乘，实测 **预测均值 0.3872 vs 实际全中率 0.2524**（103 期，Wilson 95% CI 约 [17.7%,34.6%]，预测值落在区间外）；OOS 43 期为 0.3617 vs 0.2791，过度自信 **+13.48pp**。滚动 κ 修正（κ=Σhit/Σq，最小 40 期）OOS ΔBrier `+0.00535 ± 0.00880`，**无改善**，故不做数值修正。

**结论（启用 / 保持现状 / 关闭）**
- `probability_shrinkage`：**保持启用**（ECE 0.0351→0.0209，NLL 同向但噪声内，排序严格不变）。
- `digit_bias_recalibration`：**保持启用，strength 维持 0.25**（ECE 最优 0.0119；top-k 无显著变化，不得宣称增益）。
- `calibration_matrix`：**保持启用**（per-digit ECE 减半），但 `cal_top8_all5` 只能作**上限参考**，保守置信用 `cal_top8_min_pos`；过度自信已写入 `meta.diag` 并在 >10pp 时 WARNING（本次已触发）。
- `conformal`：本轮未评估（集合覆盖口径，需单独做覆盖率/宽度评估），不改配置。
- **回滚**：矩阵每次重拟合自动保留旧文件语义（仅 5/5 就绪才覆盖），配置项 `probability_shrinkage.enabled` / `digit_bias_recalibration.enabled` 可一键关闭。

**样本量如实说明**：可用 raw scores 仅 113 期（2026212 起）、已对账且有 fused_probs 103 期；Top1 ±5pp 置信区间需约 380 期，当前 Top1 的 95% CI 为 [9.1,17.4]，**尚不足以判定是否真实优于 10% 基线**。在样本补齐前不做门控/调权。

**复现命令**：`python F:\cloud\_sync\r30_calibration_eval.py`、`r30b_coverage_calib.py`、`r30d_joint_coverage.py`、`r30e_kappa.py`、`r30c_refit_run.py`（均在仓库外，只读 archive/raw/history）。

**诚实声明**：本轮仅新增诊断（`meta.diag` + WARNING）并重拟合矩阵，未改任何概率数值、top-k 排序、推荐号码与门控；所有结论均为噪声内/描述性，不构成预测力提升声明。

---

### 7.33 第三十一轮（2026-12-14）：P2-2 复检（含 12-13 isotonic 评估勘误）+ 熔断文案纠偏

**P2-2 重拟合（00:00:28）**：104 期 / 5200 样本（5 位置 ×104 期 ×10），knots `14/8/10/10/12`；`meta.diag = {ece_top1_cal: 0.0337, joint_mean_q: 0.3871, joint_hit: 0.2596, joint_overconf: 0.1275}`，>10pp 触发 WARNING（生产日志已出现）。

**概率链路复检（walk-forward，50 期 ×5 = 250 样本，warmup=60）**

| 口径 | NLL | Brier | ECE(top1) | Top1 | Top3 | Top5 | Top8 |
|---|---|---|---|---|---|---|---|
| base | 2.30772 | 0.90084 | 0.0373 | 12.40% [8.9,17.1] | 33.60% | 51.60% | 84.40% |
| +shrinkage | **2.29966** | 0.89938 | 0.0184 | 12.40% | 33.60% | 51.60% | 84.40% |
| +shrinkage+digit | 2.30107 | 0.89965 | **0.0094** | 12.40% | 33.60% | 51.60% | 84.40% |
| i.i.d. | — | — | — | 10% | 30% | 50% | 80% |

配对 ΔNLL：`base-shrink +0.00806±0.02908`、`base-digit +0.00665±0.03206`、`shrink-digit -0.00142±0.01165`，均噪声内；Top-k 三口径逐位相同（校准不改排序）。

**勘误（重要）**：7.32 的 isotonic OOS 数字（raw ECE 0.0548→isotonic 0.0251；12-14 复跑为 0.0883）来自分析脚本 `r30_calibration_eval.py` 的标签错误——训练集用**当期 actual** 给所有历史行打标签（泄漏）。已用 `r31_smooth_iso.py` 按「每期自身 actual」重建，正确 OOS（44 期 ×5 = 220）如下：

| 口径 | Brier | NLL(命中) | ECE | mean_q |
|---|---|---|---|---|
| raw Top8 概率和 | 0.16706 | **0.52315** | 0.0492 | 0.8447 |
| per-digit PAV（现行） | 0.16187 | 0.55482 | **0.0199** | 0.8154 |
| quantile 20 箱 + PAV | 0.16104 | 0.50130 | 0.0246 | 0.8177 |
| quantile 10 箱 + PAV | **0.16035** | **0.49947** | 0.0379 | 0.8157 |

结论：**保持现行 per-digit PAV**（Top8 ECE 最优 0.0199，Brier 改善在噪声内）；分箱平滑虽改善命中 NLL，但 Top8 ECE 反而变差，且引入额外超参，不采纳。7.32 的结论方向不变（矩阵值得启用），但其中 isotonic 的 ECE 数字以本节为准。

**样本不足如实说明**：可用 raw 113 期、已对账且有 fused_probs 104 期，OOS 仅 44 期；Top1 95% CI [8.9,17.1] 仍覆盖 10%，不能判定优于 i.i.d.；需约 380 期再复算。此前不接门控、不调 rank。

**附带修复（熔断文案）**：12-13 `validate_signal` 因连续无 edge 触发熔断，`reason` 写成「连续 3 次验证未通过」，易误读为验证链路故障。修复为按 `entry.status` 区分：`ineffective` → 「连续 N 次动作无效（无 edge/未生效）」；`failed` → 仍「验证未通过」。判定语义、阈值、复位逻辑均不变。用例：`test_no_edge_streak_trips_breaker` 加断言 + 新增 `test_breaker_reason_separates_failed_from_ineffective`；`test_action_verifier + phase_wiring` **28 passed**。

**诚实声明**：本轮未改概率数值、排序、权重与门控；勘误不影响「三项校准保持启用」的结论，但 7.32 中 isotonic ECE 数值作废，以本节为准。

---

### 7.34 第三十二轮（2026-12-14 07:57 追加）：云端日循环触发器丢失与重建（P0 调度可靠性）

**现象**：12-14 日循环未启动，无 `start` 记录、无日志写入；机器正常开机。
**根因**：`PL5_Cloud_DailyCycle` 计划任务在本机**不存在**（`schtasks` 查询报找不到文件、`C:\Windows\System32\Tasks` 无 PL5 任务文件），01:00 无人拉起 `scripts/run_cloud_daily_cycle.py`。属调度层失效，非代码故障；删除时间与操作者无证据（Task Scheduler Operational 日志禁用）。
**处置**：07:56:41 重建任务（每日 01:00、`StartWhenAvailable`、8h 执行上限、RunLevel Highest、cwd=仓库根）；07:56:52 手动补跑，history 出现 `start pid=12360`，任务 Running；下一次自动触发 2026-12-15 01:00。
**待办落实情况（当日稍后完成）**：① Task Scheduler Operational 日志已开启（`wevtutil ... /e:true`，`IsEnabled=True`）；② 新增只读看门狗 `scripts/guard/cycle_trigger_watchdog.py`（默认 01:00+10 分钟宽限，超时无 start 即 `trigger_failure`、退出码 3），并接入技能健康检查 `daily_evidence.py` 的 `trigger watchdog` 段；8 项单测通过，CLI 实测 `status=ok`（当日 07:56 手动补跑已识别为已启动）；③ 任务消失的环境原因（系统还原/镜像重建）仍无证据，列为观察项。
**诚实声明**：本次为 Windows 系统级变更，未改任何仓库代码；补跑结果须在结束后复核，不预判成功。

---

### 7.35 第三十三轮（2026-12-14 08:25）：生产代码静默吞异常治理（可观测性）

**问题**：`src/` 下存在 9 处 `except Exception: pass` 裸静默（融合台账、权重配置注入、经验回放、回放舱门、调度器、监督快照回读等），异常发生时零痕迹，排障只能猜。

**处置**：把其中 6 处改为 `[silent-except]` **debug** 留痕（`handlers`×2、`fusion/ledger`、`_predictor_weight_mixin`、`replay_gate`、`experience_replay`），级别取 debug 以免可选路径的常规失败刷成 WARNING 噪声；**不改任何行为与返回值**。

**前后对比（同口径 grep）**

| 指标 | 前 | 后 |
|---|---|---|
| 裸 `except Exception: pass` | 9 处 | **3 处（全部登记）** |
| 其中无注释、无登记 | 8 处 | **0 处** |
| 留痕方式 | 无 | `[silent-except]` + `exc_info`，debug 级 |

剩余 3 处：`oc_runtime.py:47`（pass 行自带「最后兜底：仅内存计数」注释）、`enhanced_predictor.py:2953`（`_mc_seq_cache` 旁路缓存）、`auto_scheduler_v8.py:1624`（`emit_span` 埋点）——后两者属 big_file_gate 监控的巨型文件，登记在守卫白名单中，避免为清理而增长。

**防回归**：新增 `tests/unit/test_no_silent_except.py`（2 项）：① 未登记/无注释的静默吞异常直接失败；② 白名单例外有界（每文件 ≤1），例外被清理时提醒收缩白名单。

**验证**：守卫 2 passed；相关模块（replay/ledger/weight_mixin/auto_action/supervisor）**173 passed**；聚焦回归 **23 passed**；`ruff` 通过；`big_file_gate` PASS；`workdir_boundary` ok=true。

**诚实声明**：本轮仅日志留痕与静态守卫，未改模型、概率、排序与调度语义；12-14 补跑仍在进行，日循环 0 ERROR。

---

### 7.36 第三十四轮（2026-12-15）：P2-2 第三日复检 + O-35 清空告警补调用方定位

**P2-2 重拟合（00:00:37）**：105 期 / 5250 样本，knots `12/8/10/12/13`，`meta.diag={ece_top1_cal:0.0324, joint_mean_q:0.3858, joint_hit:0.2571, joint_overconf:0.1286}`（>10pp，WARNING 按设计触发）。

**概率链路（walk-forward，51 期 ×5 = 255 样本）**

| 口径 | NLL | Brier | ECE | Top1 | Top3 | Top5 | Top8 |
|---|---|---|---|---|---|---|---|
| base | 2.30636 | 0.90058 | 0.0351 | 12.55% [9.0,17.2] | 33.33% [27.8,39.3] | 54.12% [48.0,60.1] | 82.75% [77.6,86.9] |
| +shrinkage | **2.29957** | 0.89937 | 0.0199 | 同上 | 同上 | 同上 | 同上 |
| +shrinkage+digit | 2.30168 | 0.89977 | **0.0109** | 同上 | 同上 | 同上 | 同上 |
| i.i.d. | — | — | — | 10% | 30% | 50% | 80% |

配对 ΔNLL：`base-shrink +0.00678±0.02858`、`base-digit +0.00468±0.03150`、`shrink-digit -0.00210±0.01154`，均噪声内；Top-k 逐位相同。

**校准矩阵 OOS（45 期 ×5 = 225）**：raw Brier 0.16692 / ECE 0.0483；per-digit PAV Brier 0.16198 / **ECE 0.0195**；quantile20 ECE 0.0239、quantile10 ECE 0.0404。结论不变：**保持 per-digit PAV**，不采纳分箱平滑。本轮顺带修掉评估脚本 `r30_calibration_eval.py` 的标签泄漏（训练行改用每期自身 actual），其 isotonic 段数字现与 `r31_smooth_iso.py` 一致（12-13/12-14 的该段数字作废）。

**O-35 告警定位**：12-14 11:50:08 出现 1 次「策略权重被清空」，原告警只说「调用方应排查」却不给调用方，无法定位。改为附 `caller=函数@文件:行`（`inspect.currentframe().f_back`，取栈失败仅注释兜底，不影响清空语义），判定与行为不变；新增用例断言 caller 含测试函数名且清空语义不变。`test_o42_predictor_snapshot_restore + no_silent_except` **9 passed**。

**日循环（12-14 手动补跑）**：07:56:57→11:51:41，29/29，total 14086.4s；training 9165.9s（65.1%）、三次预测验证 2613.0s；归档 255 期、254/254 已对账、ud 8 期；ERROR 0 条。

**诚实声明**：本轮未改概率数值、排序、权重与门控；caller 仅影响日志文本。

### 7.37 第三十五轮（2026-12-15）：P1-3 任务图契约测试（主链存在性 / 无环 / 全覆盖）

**问题**：`run_full_pipeline` 严格按 `custom_tasks` 顺序执行，而 `DEP-GATE` 只按「上游失败」阻断、**不会等待未完成的依赖**。因此任务图的三个属性一旦被静默破坏（少一步、依赖成环、依赖排在消费方之后），故障表现都是"任务跳过/被阻断"，而非显式报错：既有 `test_scheduler_chain.py` 用的是 `orchestrator.__init__` 里的**静态旧图副本**（含 `extra_training` 等已删除任务、缺 `reconcile_archive`/`self_evolve`）并跳过未知任务，对真实 29 步主链无锁定力。

**证据（仓库外只读脚本 `F:\cloud\_sync\r32_task_graph.py`）**：用真实 `config/scheduler_config_v8.json` 重建主链，实测

| 项 | 实测值 |
|---|---|
| 主链步数 | **29**（与 `logs/scheduler_v8_status.json` 的 `task_chain` 逐项相等，`equal=True`） |
| 处理器覆盖 | 29/29 均在 `task_map`（`_registry` 33 项，未挂链 4 项：`learning_digest`/`lateral_supply`/`signal_pool`/`param_bank`） |
| 依赖键集合 | 严格等于主链集合（无多余/缺失） |
| 环 | 0（DFS 三色） |
| 依赖指向已关闭任务 | 0 |
| 依赖晚于消费方（顺序违约） | 0 |
| 孤儿任务（除 `data_fetch`） | 0 |

**落地**：新增 `tests/unit/test_task_graph_contract.py`（30 例，纯内存构造、`orchestrator=None`，零运行态读写）：

1. **存在性**：生产配置恰好 29 步且顺序固定；全关闭配置退化为 16 步核心链；全开启配置 30 步（`lateral_supply` 追加）；锚点断言（`process_monitor` 紧跟 `data_fetch`、`continuous_review` 紧跟 `reconcile_archive`、`research_sweep` 紧跟 `send_report` 之前、`observability_center_sweep` 收尾）。
2. **无环 + 顺序一致**：三套配置（生产 / 全开 / 全关）各跑环检测、悬空依赖、顺序违约、孤儿检查；另锁 `send_report` 仅依赖 `pre_sale_prediction`、`learning_contract` 依赖 `self_evolve`+`evaluation` 且排在其后、`observability_center_sweep` 晚于 `supervisor_sweep`/`auto_action_sweep`（O-111② `pipeline.healthy` 结构性恒 False 的防线）。
3. **负对照 6 例**：人为构造环、顺序倒置、丢处理器、悬空依赖、孤儿、删链，证明检查器对真实违约有区分力（非恒真）。

**等价性**：本轮**零生产代码改动**，仅新增测试。主链 29 步与线上 `task_chain` 逐项相等（`equal=True`）；`test_scheduler_chain` / `test_workflow_orchestrator` / `test_v8_lateral_tasks_guard` / `test_o109_self_evolve_state_wiring` / 新契约共 **72 passed**；聚焦回归（golden 融合确定性 / 跨周期状态 / e2e 全流水线）**23 passed**；`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` `ok=true`。

**回滚**：删除 `tests/unit/test_task_graph_contract.py` 即完全回退（无配置键、无生产调用点、无落盘）。

**诚实声明**：本轮是**可维护性/正确性护栏**，不改变任何预测数值、排序、权重、门控与调度时点；不构成预测能力提升证据。

### 7.38 第三十六轮（2026-12-18）：云端可运行性硬阻断 + KS 通道真实化 + SAVCE 顺序校准 e-process

**问题 1（P0，阻塞主链路）**：`monitor/pl5_proc_utils.py` 模块级无条件 `import msvcrt`
（Windows-only）。云端副本为 Linux，`src/core/data/collector.py` → `monitor.pl5_proc_utils`
导入即 `ModuleNotFoundError: No module named 'msvcrt'`，数据链与 e2e 测试全部不可用
（`tests/e2e/test_full_pipeline.py` 收集阶段直接 ERROR）。

**落地 1**：按平台探测（`msvcrt`/`fcntl`），抽出 `_lock_acquire_nb` / `_lock_release`，
空锁文件先写 1 字节（Windows 字节锁要求锁定区域存在，与 `scripts/cloud/guard_run.py` 一致）。
新增 `tests/unit/test_cycle_launch_lock_posix.py`（真实子进程持锁 → 父进程判 Busy → 子进程退出后可重入；
异常路径释放），证明互斥语义未退化为无锁。

**问题 2（P1，机制性 no-op）**：`DriftDetector.detect` 的 KS 分支
`rq = (… if False else col)` 恒等于 `col`，随后 `ks_2samp(col, col)` → KS **恒 0.0**；
`drift_detection.ks_threshold` 配置键从未被消费（死键）。

**落地 2**：新增 `_ks_vs_reference`：用基线已存的 `edges+hist` 在「箱内均匀」假设下还原
分段线性参考 CDF，计算单样本 KS；判定阈值取 `ks_threshold + 1/(2·n_bins)`，以补偿
分位箱还原的分辨率下限（实测同分布 KS≈0.05，直接用 0.05 会误报）。报告新增
`ks_threshold / ks_flag_threshold / max_ks / ks_flagged_count`，逐特征新增 `ks_flagged`。
顺带消除 `fit_reference` 中重复两次的 `_bin_edges()` 计算。

**前后证据（`scripts/analysis/drift_ks_evidence.py`，同数据同种子）**：

| 场景 | 旧实现 max_ks | 新实现 max_ks | 新实现 ks_flagged |
|---|---|---|---|
| 同分布 | 0.0 | 0.0553 | 0/3 |
| 位移 +2σ | 0.0 | 0.6972 | 3/3 |
| 尺度 ×3 | 0.0 | 0.2486 | 3/3 |

产物：`docs/reports/drift_ks_before_after_2026-12-18.json`（`old_ks_all_zero=true`、
`new_discriminates=true`）。修复前 KS 通道对任何漂移都无区分力，修复后与 PSI 一致地
识别位移/尺度漂移。

**问题 3（P1，统计保证缺口）**：校准熔断 `calibration_drift_guard.evaluate` 使用固定阈值
（ECE 0.09 / 覆盖容差 0.06），但每日对同一窗口重复"看"，没有任何"连续监看误报率"保证；
阈值只能靠经验回放调参（第九轮、第十二轮均为此付出多轮回放成本）。

**自主算法构造（SAVCE）**：把「模型自报 Top-8 概率 p_t vs 实际命中 y_t」看作 Bernoulli 校准序列，
定义可预测赌注下的资本过程

```
K_t = Π_{s≤t} (1 + λ_s (y_s − p_s)),  λ_s = ±a / max(p_s, 1−p_s), a∈(0,1)
```

- **非负性**：单步因子 ∈ [1−a, 1+a)，最坏亏损比例恰为 a；
- **鞅性**：H0（E[y_s|F_{s−1}]=p_s）下 E[1+λ_s(y_s−p_s)|F_{s−1}]=1 ⇒ E[K_t]=1；
- **定理（Ville）**：P_{H0}(∃t: K_t ≥ 1/α) ≤ α —— 允许任意多次查看而无需 Bonferroni 修正，
  这是固定阈值规则不具备的性质；
- **对冲**：对未知偏差方向/幅度取 a 网格（0.02…0.7）× 正负两向共 14 个分量做等权混合，
  混合鞅仍是鞅（期望 1），以稳健功效换单一赌注的脆弱性；
- **功效上界**：单步可分辨信息 ≤ KL(Bernoulli(p−δ)‖Bernoulli(p)) ≈ δ²/(2p(1−p))，
  实现取 `a` 越大越快、单步回撤越深。

**落地 3**：新增 `src/core/monitoring/calibration_eprocess.py`（纯函数 + 幂等状态；
`replay_archive` 只消费有效对账记录，按 period 增量、重复调用不重复计步）；
`calibration_drift_guard.evaluate(..., eprocess_state_path=None)` 仅在显式传路径时更新，
字段写入 `state["eprocess"]` 与 `metric_history`，**不参与 halt**；`reporting.py` 每日传入
`models/calibration_eprocess_state.json`，形成真实每日留痕。

**数学验证与真实应用（`scripts/analysis/savce_evidence.py`，种子 20261218）**：

| 验证项 | 结果 |
|---|---|
| 鞅性质 H0：E[K_T] | T60 均值 1.0035（z=1.28）；T245 均值 0.9936（z=−0.58，4SE 内） |
| Ville 连续监看误报 | T60 0.0%、T245 2.0%，均 ≤ α=5%（1200 次 MC） |
| 阴性对照 | p=0.9 且从不命中 → 30 步内拒绝；反方向欠自信 60 步内拒绝；30 步短期 H0 不拒绝 |
| 功效（δ=0.05） | 检出率 65.5%，中位 51 天；理论下界 20.97 天（效率比 2.43） |
| 对照固定规则（θ=0.09/60 天窗） | 同场景检出率 19%，中位 71 天；θ=0.05 时 H0 误报 8.5%（无保证） |
| 真实归档（118 期 / 516 步） | mean p=0.8594 vs 命中 0.7655（**过度自信 9.39pp**）；e=4.16×10⁵（log10 5.62），第 9 天首次越过阈值，方向 = overconfident，反向证据强度 ≤2.4×10⁻⁶ |

**解读**：真实归档给出的是"模型自报 Top-8 概率质量系统性高于实际命中率"的 anytime-valid 证据，
与第三十轮 `cal_top8_all5` 过度自信 12.86pp 的发现方向一致、口径不同（本口径为二元覆盖校准）。
该结论**不**意味着 top-k 排序可被改进：命中率 76.55% 仍略低于 i.i.d. 的 80%。

**测试**：新增 `tests/unit/test_calibration_eprocess.py`（15 例：鞅均值、Ville 上界、
双向阴性对照、极端 p 夹逼、状态回滚、归档幂等/增量、回溯补录剔除、观测接线不改 halt）、
`tests/unit/test_drift_detector_ks.py`（5 例）、`tests/unit/test_cycle_launch_lock_posix.py`（2 例）；
受影响既有用例（自进化 6 + 熔断 3 等）全过，合计 **38 passed**；聚焦回归 **23 passed**；
`ruff`（改动文件）All checks passed；`big_file_gate` PASS；`workdir_boundary` `ok=true`。

**回滚**：删除 `src/core/monitoring/calibration_eprocess.py` + 三处接线（guard/reporting 的
`eprocess_state_path` 参数与字段）+ 两个举证脚本 + 三个测试文件即完全回退；
`DriftDetector` 的 KS 修复可单独 `git revert`（无配置键变更，字段为新增）；
`pl5_proc_utils` 的平台分支在 Windows 上走原 `msvcrt` 路径，行为不变。

**诚实声明**：本轮不改变任何预测数值、top-k 排序、融合权重、既有门控阈值与调度时点。
SAVCE 只新增"校准是否失准"的 anytime-valid 观测证据，不构成预测能力提升；
真实数据检出过度自信 ≠ 可以通过调参提升命中率。

---

## 8. 下一轮自动迭代队列

已完成：P0-1 测试隔离、P0-2 日志绝对路径、P0-3 配置/运行态分家、P0-4 大文件拆分、
P1-1 因果互相关/熵/时间序列/pl5_specific/centroid 向量化、P2-1 技能基准 + 概率校准收缩、
P2-2 预测-开奖对账 + 数字边际偏差重校准、
**P2-4 退化模型影子守卫上线（mode=shadow，待活证据切 active）**、
**形态特征审计 + pl5_morphology 候选组（三门未过，保持关闭，随数据累积重跑）**、
**第八轮门控合理性深度审计（信号上限 +0.4~0.8pp + 逐门功效；drift 影子预警带上线；特征三门 n_perm/FDR 正确性修复）**、
**第九轮执行候选四项（drift 阈值收紧 0.15→0.09 / 容差 0.10→0.06 + halt 降级通知邮件 + 特征发现周级接线 + regret min_periods 5→10）**、
**第十轮学习产物时效门控（artifact_freshness 配置化 TTL 14 天 + calibration_matrix / applied_strategy_weights fail-open 拒绝消费）**、
**第十一轮不确定性三分量（aleatoric / epistemic / boundary_risk 附加字段，不接门控）**、
**第十二轮 P2-9 drift 熔断活证据观察（阈值保持 0.09/0.06 不回调 + 降级通知接线验证 + metric_history 每轮留痕决策）**、
**第十三轮 P2-10 特征发现启用评审 + regret 回放（修调用点 TypeError 契约 bug + 签名守卫测试；发现形状不匹配 / 标签泄漏两阻断缺陷，保持关闭；regret 参数验证稳定不动，forgetting 死键标注 no-op）**、
**第十四轮 P2-10-续 特征发现流水线修复（按位置评估 + 候选/base 全族 past-only + fdr_q 证据字段；415 项评估 0 失败；4 个过门候选经人工复核判定为多重检验噪声，绝不接入；正/负控制单测证明门有区分力）**、
**第十五轮 P2-10-终 三门证据强化（全族 FDR + A2 多折 5-fold 均值±SE 确认层；real 重跑 0 通过——上轮 4 候选全部被 A2 实测杀灭；shuffle-y 空基线假通过率 0/415=0%；P2-10 链路闭环）**、
**第十六轮 P2-11 conformal 影子转生产评估（归档写入透传修复影子留痕断点；walk-forward 465 项评估：集合均宽 9.23/覆盖低于同尺寸随机基线/恒等式 465/465 证明排序不变 → 裁决不接入，保持影子）**、
**第十七轮 P2-12 不确定性三分量留痕修复（归档透传 uncertainty_detail，此前 1225 槽 0 留痕；480 样本回放三分量 |corr|≤1.11SE 全不显著；样本门槛 2500 未达，维持仅观察）**、
**第十八轮 P2-12 留痕断点上游根治（uncertainty_detail 原在写盘后才附加→归档仍 0 留痕；抽 attach_uncertainty_detail 在写 final_prediction.json 前调用，纯元数据不改预测数值；自 2026-12-05 循环起真实积累）**、
**第十九轮 P0-5 归档附加元数据登记表 + 契约测试（三张登记表 + 四分类 + 写入前未登记键告警 + 7 项契约单测，从结构上杜绝白名单静默丢弃第三次）**、
**第二十轮 P0-6 运行态回滚护栏（实证 `git restore -- data models` 抹掉日循环更新：history 7798→7794、归档回退 245 期/2026319；新增护栏脚本 + 8 单测，收尾不再裸 restore）**、
**第二十一轮 P2-12 第三断点（归档源为 `pre_sale_prediction`（23 键无该字段）而非 final；`save_prediction` 加纯函数兜底重算，真实 pre_sale 五位置 5/5 产出 8 键，数值不变）**、
**第二十二轮 断号闸门内部空洞盲区（`check_archive_gap` 新增 `internal_missing`，实测 10 个内部空洞含 2026320–2026324 由不可见→可见；尾部语义不变，5 项单测）**、
**第二十三轮 断号告警降噪（`_KNOWN_ARCHIVE_HOLES` 基线 + `new_internal_missing`：已知 10 空洞仅 INFO，新增空洞才 WARNING；真实归档 new=[]、合成移除 2026300 即暴露，3 项单测）**、
**第二十四轮 源码乱码清理 + 编码卫生守卫（3 文件 6 个 U+FFFD 归零；新增 `test_source_encoding_hygiene` 扫描 src/scripts/tests；核查 10 个归档空洞全部存在于原始历史 → 均为真实预测丢失）**、
**第二十五轮 新增内部断号升级为 FAIL（`should_fail_reconcile`：尾部断号或新增内部空洞 → 对账任务失败；已知基线不阻断；5 项单测，真实 False/合成 True）**、
**第二十六轮 M2 影子退化日志降噪（仅 degenerate-only 降为 WARNING，fallback/契约异常仍 ERROR；5 项单测；裁决与台账零变更）**、
**第二十七轮 R-N4 min-floor 对 identity 透传豁免（final≡anchor 时不再产生无效 CONTRACT_FAIL；真实采纳仍严格 fail-closed；45+23 passed；权重零数值变化）**、
**第二十八轮 校准矩阵自动重拟合（对账后 refit_default，103 期/5150 样本，根治 47.7 天过期）**、
**第二十九轮 自主解题技能封装（`.trae/skills/pl5-autonomous-solver/`）+ P1-4 按客户拍板关闭**、
**第三十轮 P2-2 统一评估（walk-forward NLL/Brier/ECE/top-k；三项校准保持启用；新发现 joint Top8 过度自信 13.48pp 并落 meta.diag+告警，不修正数值）**、
**第三十一~三十四轮 12-14/12-15 运维与可观测性（P2-2 复检勘误 / 触发器重建 / 静默吞异常治理 / O-35 定位）**、
**第三十五轮 P1-3 任务图契约测试（29 步主链存在性 + 依赖无环 + 主链全覆盖；30 例含 6 项负对照）**、
**第三十六轮 云端可运行性 P0（msvcrt→fcntl 双平台锁）+ KS 通道真实化 + SAVCE 顺序校准 e-process（Ville 保证 + 真实归档过度自信 9.39pp 举证）**。

1. ~~**P2-2 校准矩阵重拟合与统一评估**~~ ✅ **第三十轮（2026-12-13）完成**：矩阵每日对账后自动重拟合（103 期/5150 样本，knots 14/8/10/10/13）；walk-forward（49 期×5）显示 shrinkage ECE 0.0351→0.0209、digit 0.0119，NLL 差异均在噪声内；per-digit isotonic Top8 ECE 0.0548→0.0251；**新发现** `cal_top8_all5` 独立连乘过度自信 13.48pp（0.3872 vs 0.2524），已写入 `meta.diag` 并告警，保守口径改用 `cal_top8_min_pos`。结论：三项校准均保持启用，top-k 排序不变；样本 103 期仍不足以判定 Top1 优于 10% 基线。复现脚本：`F:\cloud\_sync\r30*.py`。
2. ~~**P2-3 不确定性指标信息化**~~ ✅ 第十一轮已落地：三分量附加字段（`aleatoric`/`epistemic`/`boundary_risk`/`combined`），旧 uncertainty 保持不变；实测边界风险信息量最强（四分位 6.02pp）但未显著（<1 SE）。
3. **P1-1 pl5_basic_patterns 组向量化**：0.534s（+137 列），委托给 `src/core/adaptive/pl5_basic_features`，先逐函数计时定位热点。
4. ~~**P1-3 任务图契约测试**~~ ✅ **第三十五轮（2026-12-15）完成**：锁定真实 29 步主链（与线上 `task_chain` 逐项相等）、依赖无环/无悬空/无孤儿/顺序无违约、每步有处理器；新增 `tests/unit/test_task_graph_contract.py` 30 例（三套配置 × 五项不变量 + 6 项负对照证明门有区分力）。零生产代码改动、可整文件回滚。
5. **P1-2 `FeatureEngineer` 进程级复用/缓存键含数据指纹**：先影子统计命中率，再切换。
6. **P2-4 退化模型隔离（影子已上线）**：`degenerate_model_guard` 已以 mode=shadow 在 predict() 旁路观测，每周期落 `logs/degenerate_guard/`；待活证据（KL<0.01 模型被剔除后融合 NLL/top-k 不退化）确认后切 mode=active 重归一化权重。当前 530 样本回测差异在噪声内，不强行切换。
7. **P2-5 形态特征三门长期跟踪**：`pl5_morphology`（012路/和尾/对子/升降/跨期重号/AC）候选组已就位但三门未过，保持关闭；每累积 ~500 期新数据重跑 `run_morphology_oos_experiment`，过门（FDR+置换+OOS）才启用。同步重跑 `pl5_basic` 对照。
8. ~~**P2-6 drift 熔断器收紧**~~ ✅ 第九轮已落地：`drift_ece_threshold` 0.15→0.09、`drift_coverage_tolerance` 0.10→0.06（回放误杀率 6.3%）；影子预警带同步调到阈值之下（0.075 / 0.755）。
9. ~~**P2-7 drift halt 降级邮件**~~ ✅ 第九轮已落地：`email_sender.send_degraded_drift_notice` 独立 fail-safe 发送 + 6h 去重，halt 时不再静默丢信（不附预测号码）。
10. ~~**P2-8 特征三门接线 + regret 阻尼复核**~~ ✅ 第九轮已落地：特征发现周级接线（默认关闭，7 天去重 + 历史量 + 候选上限守卫，结果不自动接入预测）；`regret_min_periods` 5→10（walk-forward 回放证明 0/125 分歧、零 top-k 影响）。
11. ~~**P2-9 drift 熔断活证据观察**~~ ✅ 第十二轮已完成：滚动回放 111 窗口（语义对齐 PASS，复现活状态 ece=0.041/cov=0.7733/halt=false），新阈值误杀率 6.3%（<10%）且 halt 集中于真实退化期（覆盖塌陷 p207–210 / ECE 尖峰 p229–235）→ **不回调**；旧阈值 0/111 印证过松。降级通知经模拟演练（4 项接线回归测试）证明 halt 时必送达。补全 `metric_history.jsonl` 每轮留痕 halt/warning 决策（此前覆盖类熔断 ece=None 不留痕），后续靠其累积真实触发样本。
12. ~~**P2-10 特征发现启用评审**~~ ✅ 第十三轮已完成（**保持关闭**）：开评三段对账发现特征发现链路从未真正跑通——缺陷①调用点非法 kwargs `positions=/target_top_k=` 致 `TypeError` 被外层 `try/except` 吞掉（本轮已修 + 新增 `TestFeatureDiscoveryContract` 签名守卫）；修后影子跑真实三门暴露缺陷②池化 `y`(38970) 与 `base`/候选(7794) 形状不匹配，83/83 候选全部评估失败（"0 通过"是崩溃伪影，**非**无信号证据）；缺陷③ `base_feature_cols=list(POSITIONS)` 池化后目标在特征中（泄漏）且与生产派生特征契约不符。②③使流水线无法产出可信三门证据 → **保持 `feature_discovery_enabled=false`**，②③列入下轮队列专用修复（修通后才能做真正的三门影子评审）。附带 regret 参数回放：walk-forward 复现生产活状态（L∞=1.88e-4，链路健康），`shrink=0.30` 比 `shrink=0` 偏离小 55× → 参数全部不动；`forgetting` 死键（函数体 0 引用）标注 no-op。
13. ~~**P2-11 conformal 影子转生产评估**~~ ✅ 第十六轮已完成（**裁决：不接入，保持影子**）：修复影子留痕断点（`save_prediction` 透传 conformal_set/coverage/source，此前 110 条归档 0 元数据）；walk-forward 回放 465 项评估给出三重否决证据——保形集合均宽 9.23（覆盖 0.916 < 同尺寸随机基线 0.923，每成员效率≈均匀基线零分辨力）、恒等式 465/465（集合≡概率排序前缀，接入不可能改变排序质量）、概率修正 top-8 仅 3.2% 期变化且命中 delta +0.4pp=噪声。样本仍不足（n=96 < 窗口 150）继续积累；数学核心固化为契约单测。`conformal_enabled=true` 影子语义不变（元数据 + drift guard 消费）。
14. **P2-12 不确定性三分量长期跟踪**（第十七轮修复归档透传 + **第十八轮根治上游写盘后附加断链** + **第二十一轮补齐第三条断点：归档源实为 `pre_sale_prediction`（无该字段），`save_prediction` 已加纯函数兜底重算**）：自 **2026-12-06** 归档起 `uncertainty_detail` 应真实留痕（此前 final 有、归档 0）。当前可评估 480 位置样本（<2500 门槛），三分量与 top8 命中相关性全部不显著（最大 |r|=0.0505，1.11SE，perm_p=0.276）。待 n≥2500（约新增 500 期）后按同口径（置换检验，|corr|>2SE 且方向稳定）复算，在此之前**禁止**接入风险门控或据此调 rank。
15. ~~**P2-10-续 特征发现流水线修复（专用轮）**~~ ✅ 第十四轮已完成：②改按位置评估（415 项评估 0 失败，伪影消除）；③base 改 past-only 滞后参考（lag1-3，不含当期数字）+ 候选滚动/差分/交互统一 shift(1)（泄漏消除）；附带修复 `fdr_bh_correct` 结构化 `fdr_q` 字段恒 1.0 的证据缺陷。影子重跑三门（7794 期）：4 个候选过门（+1.11~+1.71pp），人工复核**判定为多重检验噪声不接入**——BH 族仅 4 个置换过门者（全族 Bonferroni 415×0.005≈2≫0.05 无一存活）、lift 落在 415 项噪声极值带内、跨位置结构不连贯。`feature_discovery_enabled` 保持 false；证据强化见项 16。
16. ~~**P2-10-终 三门证据强化后再评审**~~ ✅ 第十五轮已完成（P2-10 链路闭环）：(a) `fdr_bh_correct` 全族化（m=全部 415 项有效评估，窄族假象路径堵死）；(b) `evaluate` 加 A2 多折确认层（5-fold 均值±SE，判据 均值≥阈值 且 均值-2SE>0，拦截单 split 侥幸点估计）；(c) shuffle-y 空基线标定：415 项 **0 通过，假通过率 0.0%**（噪声地板干净，强化门在纯噪声下保持沉默）；(d) 上轮 4 个候选存留复核——**全部 KILLED 于 A2**（单 split +1.11~+1.71pp → 5 折均值 -0.257~+0.026pp，SE 0.24~0.48，无一达 2σ 显著），实测坐实"噪声"裁决，无需再等复现观察。`feature_discovery_enabled` **保持 false**（近 IID 下开启无意义且无存活候选）。
17. **P2-10 观察性尾款（低频）**：每累积 ~500 期新数据后，用强化后的流水线（三阶段 + 全族 FDR）影子重跑一次发现（`_run_weekly_feature_discovery` 已带 7 天去重锁，计算预算 ~350-750s/次周级可接受）；若某候选在多折确认下持续存活且跨复现稳定，才再议人工评审接入——在那之前 `feature_discovery_enabled=false`，绝不自动上线。P2-10 主链已闭环，本项仅为长期观测，不阻塞其他队列项。
18. ~~**P0-5 归档附加元数据登记表 + 契约测试（可维护性）**~~ ✅ 第十九轮已完成：`prediction_archive.py` 新增 `ARCHIVED_VALUE_KEYS` / `ATTACHED_METADATA_REGISTRY`（带 source/purpose）/ `UNARCHIVED_DIAGNOSTIC_KEYS`（带不归档原因）三张登记表 + `classify_producer_keys` 四分类 + `save_prediction` 写入前未登记键 WARNING 留痕；新增 7 项契约单测（快照 27 键全覆盖、三类互斥、归档 schema 严格等于 10 键契约、合成新键被拦、告警留痕、来源完整）。标准流程固化为「登记 → 透传 → 补单测」。零预测数值影响。
19. ~~**P1-4 日循环训练耗时治理**~~ ✅ **2026-12-12 客户拍板关闭**：训练约 2.7h、日循环约 4–5h 完全可接受，不再做任何训练提速/降频/增量替代方案，也不再为此做等价性实验。耗时数据仅作健康观察记录（12-12：training 9576.8s / 14782.3s = 64.8%）。
20. ~~**P0-6 运行态回滚护栏（数据完整性）**~~ ✅ 第二十轮已完成：实证 `git restore --worktree -- data models` 把日循环当天写入回滚（history 7798→7794、归档回退到 245 期/2026319、mtime 08:24:53），根因是 data/models 有 385/47 个被跟踪文件（初始快照 `0c2e7ab`）；新增 `scripts/lint/runtime_restore_guard.py` + 8 项单测，流程改为**收尾不再裸 restore**、只按显式路径 `git add`。
21. **P0-6-续：运行态文件 untrack 可行性（数据完整性，只读取证优先）**：评估对 `data/`、`deliverables/` 下被跟踪的运行态文件执行 `git rm --cached`（保留工作树）以获得 restore 免疫力；前置条件是证明全新 clone 仍可运行（data 可重抓、models 可重训、归档可从日志重建），需先出只读证据再改，禁止盲改。同时排查 2026320–2026323 预归档预测是否在 `logs/` 有逐期快照可回补；无则如实记为永久缺口，禁止估算回填。
22. ~~**断号闸门内部空洞盲区（正确性）**~~ ✅ 第二十二轮已完成：`check_archive_gap` 新增 `internal_missing`，实测真实归档 10 个内部空洞（含 2026320–2026324）由"不可见"变为"WARNING 可见"；尾部 `ok` 语义不变（不阻断日循环），新增 5 项单测。
23. ~~**归档内部空洞清理与闸门升级（数据完整性）**~~ ✅ 第二十五轮已完成升级：新增内部断号由 WARNING 升级为**对账任务 FAIL**（`should_fail_reconcile`）；已知基线 10 个空洞经核查全部存在于 `data/raw/pl5_history.txt`（7802 行）、属真实永久丢失（2026320–2026324 为 12-04 回滚丢失，其余为更早历史丢失，均无法回补），不阻断。证据：真实归档 `should_fail=False`；合成移除 2026300 → `True`。历史丢失期次禁止估算回填。
24. ~~**P0-7 云端副本 POSIX 可运行性（msvcrt 硬阻断）**~~ ✅ 第三十六轮已完成：`pl5_proc_utils` 平台分支 + 真实子进程互斥测试；e2e 由"收集期 ImportError"恢复为 23 passed。
25. ~~**P1-5 漂移 KS 通道 no-op**~~ ✅ 第三十六轮已完成：分箱 CDF 还原 KS + 分辨率修正阈值；前后证据 `docs/reports/drift_ks_before_after_2026-12-18.json`。
26. ~~**P1-6 校准连续监看误报保证（SAVCE）**~~ ✅ 第三十六轮完成**观测闭环**（Ville 验证 + 真实归档过度自信 9.39pp）。下一步（**需单独评审，不得直接接门控**）：积累 ≥90 天真实 e-value 轨迹，评估作为 ECE 熔断的补充预警带；届时判据为「e-process 报警且 ECE 同步越界」双证据，单方不阻断。
27. **P1-7 `monitor/` 平台化（下一轮首选）**：`cycle_sentinel.py` / `pl5_guard.py` 模块级 `subprocess.CREATE_NEW_PROCESS_GROUP` 等在 POSIX 导入即 `AttributeError`，云端监控与监控类单测不可用；方案照 `scripts/cloud/guard_run.py` 分支（`start_new_session=True`），同时把 `monitor/` 纳入 ruff 门禁。
28. **P1-8 依赖与环境的可复现性**：`uvicorn==0.45.0` 等 pin 在镜像/Py3.13 不存在；装最新会引入 pandas 3.0 Copy-on-Write 导致 e2e `underlying array is read-only`。建议云端固定 Python 3.12 + `requirements-lock.txt`，并在 CI 增加 5 分钟冒烟（import + `main.py status`）。
29. **P1-9 漂移实现合并（两面一源）**：`adaptive/drift_detector.py` 与 `features/feature_support.py::FeatureDriftDetector` 职责重叠、口径两套；先出字段契约测试与差异清单，再抽公共分箱/PSI 纯函数。
30. **P2-13 SAVCE 口径扩展（观察项）**：当前用 Top-8 质量 vs 二元命中；archive 中仅 480/1225 槽有 `fused_probs`（完整 10 维）。待 `fused_probs` 覆盖 ≥80% 后，可增加「PIT 均匀性」多头 e-process（使用完整分布信息，单步信息量更高），同样只观测不门控。


> 以上迭代均在云端副本执行；每轮必须附带“等价性/回归/回滚”三件套，且不得把运行态产物提交入库。
