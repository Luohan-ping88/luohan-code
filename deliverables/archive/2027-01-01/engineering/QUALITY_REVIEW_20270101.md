# PL5 结构与质量梳理 · 2027-01-01 夜轮（落地轨 eng/quality-20270101）

- 基线：远端 `main` = `b4ceb3fe9eb64eaac31c1fcd55d471f7dcce624d`（动手前 `git ls-remote` 复核，与实测 HEAD 一致）
- 分支/提交：`eng/quality-20270101` → `84cfdf5`
- 方法：全树 AST 度量（函数长度、`except` 分布）+ 逐段读码（`main.py` 全 543 行、`auto_scheduler_v8.py` 主链段）+ 实测（微基准、真实数据 fit、干净克隆安装）
- 规模口径：`src/` 157,856 行（`*.py`），入口层 `main.py` 543 行，`src/app/auto_scheduler_v8.py` 6,378 行

---

## 一、前 5 条（按风险×收益排序）

| # | 问题 | 影响 | 优先级 | 依据 |
|---|---|---|---|---|
| 1 | `EnhancedPL5Predictor.predict` 单函数 1,140 行，内部 27 个 `try` **全部**配宽泛 `except Exception` | 生产推理主链上任何编程错误（`AttributeError`/`TypeError`）都被吞掉并静默走默认分支，预测照旧"成功"输出；改一处需读千行，无法局部测试 | **P0** | `src/core/models/enhanced_predictor.py:2810-3949`（AST 实测 try=27 / if=49 / except=27 / broad=27） |
| 2 | 宽泛 `except` 棘轮门在**基线即红**：1848 > 基线 1843（`scripts` 476 vs 471） | 该门禁已失去"拦住新增"的能力：任何新增宽泛 handler 都会被既有超支掩盖，CI 红灯成为常态噪声 | **P1** | `gate_broad_except.log`、`gate_broad_except_pristine_baseline.log`（在 b4ceb3f 纯净树复现，exit=1） |
| 3 | Mamba SSM 前向的逐时间步 Python 循环（卷积双层循环 + 状态扫描 `np.outer`/临时数组/`append`）| 全量训练段栈顶热点；真实 7,826 期 `fit` 单 epoch 30.0 s，20 epoch 段 ≈600 s，占日循环最大单项 | **P1（本轮已落地）** | 原 `src/core/models/mamba_predictor.py:108-135`；实测见 `bench_20270101.log` |
| 4 | `[silent-except] file:Lnn` 定位标记 **41/42 行号漂移**（仅 1 处准确） | 该标记的设计目的是"排障可直接跳行"，现在跳到的都是无关代码，等于把排障锚点变成误导；`main.py` 里已标到 `L263/L269`，实际在 `L392/L399` | **P1** | 全树扫描：42 条标注，41 条 `file:Lnn` 与实际行不符；样例 `main.py:392,399`、`src/core/adaptive/signal_gate.py:789(标304)` |
| 5 | 配置与运行态边界不齐：`config/` 27 个文件中 3 个零引用、多个运行态写入点仍直写 Git 跟踪的 `config/`，且写入非原子 | 模板与运行态混放 ⇒ 配置"哪个文件生效"不可审计、崩溃可留下半截 JSON、`git status` 被运行态污染（`runtime_vcs_gate` 只覆盖 `data/`+`models/`） | **P1** | `config/` 清单 + `src/app/auto_scheduler_v8.py:417-421`（`save_workflow_config` 裸 `open("w")`、零调用方）；零引用：`config/alert_rules.json`、`config/stats_policy.yaml`、`config/training_status.json` |

---

## 二、主链路段（`main.py` / `src/app/auto_scheduler_v8.py`）

### 2.1 `main.py`（入口层，543 行）

| 问题 | 影响 | 建议 | 优先级 | 依据 |
|---|---|---|---|---|
| `[silent-except] main.py:L263 / L269` 行号错误（真实在 392/399） | 日志把人指向错误位置；且该字段与 logger 自带的 `[file:Lnn]` 冗余 | 删除硬写的 `file:Lnn`，统一用 formatter 自动位置（见 §五 建议） | P1 | `main.py:392`、`main.py:399` |
| `check_environment()` 同一份 5 项字典写两遍 | 改一处漏一处即成"自愈后仍报失败/反之" | 抽 `_env_checks()` 局部函数复用 | P2 | `main.py:40-46` 与 `main.py:70-76` |
| `_resolve_contract_feature_cols()` 在生产入口已无调用方，仅被单测引用 | 与 `build_training_frame`（P0-1 单一真源）重复的第二套契约净化逻辑长期滞留 | 删除并把单测改到 `training_frame` 口径 | P2 | 定义 `main.py:83-117`；唯一引用 `tests/unit/test_offline_mode_20261229.py:95` |
| `cmd_schedule` 收尾用 `os._exit` 硬退出，atexit 不执行 | 缓冲日志可能丢失；已用两段 `try/except` 手工补偿锁与 loky，属"用注释维持正确性" | 加退出前 `logging.shutdown()`，或把 `_release_run_lock` 迁到 `finally` | P2 | `main.py:384-401` |
| `cmd_train` / `cmd_predict` 的契约对齐与保存守卫各自重复一遍 | 两条命令与主链三套口径，历史上已因不一致产出 186 列模型 | 收敛到 `training_frame` + `_save_models_guarded` 单点 | P2 | `main.py:186-213`、`main.py:263-306` |

### 2.2 `src/app/auto_scheduler_v8.py`（6,378 行，big_file 基线 6,891 ⇒ -513）

| 问题 | 影响 | 建议 | 优先级 | 依据 |
|---|---|---|---|---|
| 构造函数内串起 7 类 I/O 副作用（`load_config`/`mkdir(config)`/`snapshot_effective_config`/`load_workflow_config`/`init_orchestrator`/`init_time_scheduler`/`_build_task_map`/`load_current_status`） | 无法在不触盘、不起线程的前提下构造调度器 ⇒ 主链不可单测，只能整机跑 | 抽 `bootstrap()` 显式调用，构造函数只赋值 | P1 | `auto_scheduler_v8.py:209-268`（`mkdir` 在 `:216`） |
| `save_workflow_config()` 直接 `open(..., "w")` 写 Git 跟踪的 `config/workflow_config.json`，无原子替换、无异常兜底、**零调用方** | 死代码 + 危险样板：谁复用就带进"半截 JSON 污染配置模板" | 删除；若确有需要，走 `src/core/utils/atomic_io.py:92 atomic_write_json` 并写 `data/runtime/`（与 `save_config()` `:369-375` 同口径） | P1 | `auto_scheduler_v8.py:417-421` |
| `_build_task_map` 274 行、`_run_prediction_verification` 256 行、`task_pre_sale_prediction` 222 行、`task_prediction_preview` 222 行 | 单函数承载十余条分支与 5-8 处内联 `try/except`，回归难、审查不可读 | 按"取数/特征/预测/落盘/门控"四段拆到 `src/app/tasks/`（`task_final_prediction` `:4405-4408` 已是正确样板） | P1 | `:598-871`、`:4977-5232`、`:4536-4757`、`:5860-6081` |
| 原子写 JSON 各写一份：`atomic_io.py` 已有公共实现，另有 3 处私有副本 | 三份实现的 fsync/异常语义不一致，审计时无法一处加固 | 统一到 `src/core/utils/atomic_io.py` | P2 | `src/core/adaptive/sum_tail_strategy.py:172`、`src/core/learning/replay_gate.py:178`、`src/core/features/contract_guard.py:277` vs `src/core/utils/atomic_io.py:92` |

---

## 三、模型推理热点（实测优先，非估算）

| 观测 | 数值 | 依据 |
|---|---|---|
| `SelectiveSSMCore.forward`（L=30, d_model=128） | 0.719 ms → **0.462 ms**（1.56×）；配对 TOST n=30 实测 **1.622×** | `bench_20270101.log`、`gate_grading_20270101.json` |
| `MambaBlock.forward` | 0.891 ms → **0.575 ms**（1.55×） | 同上 |
| 真实 7,826 期 `fit(epochs=1)` | 30.02 s → **21.67 s（1.39×）**，`loss` 差 **0.000e+00**，`predict_proba` 逐位相同 | `bench_20270101.log` |
| 单次 `predict` 生产口径 | 0.4 s（12-31 实测），已非瓶颈 | 12-31 `PROFILING_20261231.md` |
| `_layer_norm` 占比 | 28.0 µs / 0.575 ms = **4.4%**；且基线**已是** `axis=-1` 整表归约 | `mamba_predictor.py:192-195`、`:307-310`；`bench_20270101.log` |

**结论（修正上一轮归因）**：上一轮"把 `_layer_norm` 改为 `axis=-1` 可带来 3–10× 训练加速"不成立——
该改法在基线（`b4ceb3f`）以及上轮仓库（`4573488`）中都**已经存在**，属空操作；真正逐时间步的开销在
`SelectiveSSMCore.forward` 的两处循环。本轮按后者落地，收益 1.39×(真实路径)–1.62×(核层)。

**剩余优化空间（下一轮，按收益排序）**：

| 建议 | 预期 | 风险 | 依据 |
|---|---|---|---|
| 训练批次内**批量扫描**（h 由 `(D,N)` 扩为 `(B,D,N)`，一次前向吃 32 条样本） | 再省 30–50%（当前 numpy 调用开销占 forward ≈60%） | 中（需保持逐位等价，回归面覆盖 15 条等价测试） | `forward` 内 30 步 × 4 次 numpy 调用 |
| `_discretize` 的 `np.exp` 占 forward ≈32%（`mamba_predictor.py:87-96`） | 预分配缓冲可省一次 480 KB 临时数组 | 低 | 分段实测：`_get_dt` 0.021 ms / 离散化 0.150 ms / 全 forward 0.467 ms |
| `parallel=True` 在 5 核以上机器开启（12-31 为省 CPU 关掉） | 位置级并行 | 低 | 12-31 `PROFILING_20261231.md` §建议 2 |

---

## 四、配置与运行态耦合

| 问题 | 影响 | 建议 | 优先级 | 依据 |
|---|---|---|---|---|
| 运行态写入点仍直写 Git 跟踪的 `config/`（`workflow_config.json`），而 `save_config()` 已正确写 `data/runtime/` | 双口径：同一类"运行态覆盖"存在两条落点，排障时要猜 | 所有运行态写调用 `save_scheduler_overrides`/`atomic_write_json` → `data/runtime/` | P1 | `auto_scheduler_v8.py:213, 369-375, 417-421`；`src/core/runtime_config.py:31-70` |
| `config/` 混放模板与"事实台账"：`mechanism_events.json`（机制变更台账）、`training_status.json`（状态快照） | 配置目录熵增，"配置=可回滚模板"的边界失效；台账随运行变化却与配置同仓 | 台账类迁 `data/`（如 `data/ledgers/`），`config/` 只留模板 | P1 | `src/core/analysis/mechanism_event_ledger.py:37`；`config/mechanism_events.json` |
| 3 个零引用配置文件：`alert_rules.json`、`stats_policy.yaml`、`training_status.json` | 死配置误导后续开发（改它不生效），且每次审计都要重新排查 | 删除或补引用点/标注归档 | P2 | 全树 `grep -rl` 命中 0（见 `broad_except_per_file_current.json` 同批扫描脚本输出） |
| `config/` 各文件被 41–58 处代码以**字面量路径**直接引用（`config.json` 41 处、`scheduler_config_v8.json` 58 处） | 路径一改全树散点；无单一配置访问层 ⇒ 默认值/优先级不可审计 | 建 `src/core/config/registry.py` 单点解析 + 启动打印 effective 快照（`config_effective.py` 已有雏形，可收口） | P2 | `src/core/config_effective.py`、`auto_scheduler_v8.py:248-262` |

---

## 五、门禁与工程卫生

| 问题 | 影响 | 建议 | 优先级 | 依据 |
|---|---|---|---|---|
| 宽泛 `except` 棘轮基线超支 5 条（`scripts`：`prediction_archive.py`、`check_prediction_archive_continuity.py`、`run_daily_core.py`、`process_metrics_snapshot.py`、`preflight_check.py` 各 +1） | 门禁红 → 团队对红灯脱敏，棘轮事实失效 | 定点收敛这 5 条（加日志后收窄类型），**不得** `--update-baseline` 上调 | P1 | 逐文件对账见 `broad_except_per_file_current.json` vs `..._prev_round.json`；当前 1848 / 基线 1843 |
| `[silent-except] file:Lnn` 标记无守卫，41/42 已漂移 | 见前 5 条第 4 项 | 两条路：(a) 删掉硬写行号（logger 已自动带 `[file:Lnn]`）；(b) 加守卫测试：AST 校验每条标记的 `Lnn` 等于该 `logger` 调用行号，一次性修完后防再漂移 | P1 | 全树 42 条，准确 1 条 |
| `requirements.txt:28 uvicorn==0.45.0` 在当前索引不存在（最高 0.44.0），`requirements-lock.txt:139` 同值 | **干净环境 `pip install -r requirements.txt` 直接失败**（pip 整单回滚），新机/新 CI 无法按文档装环境 | 降到可用版本或把 `fastapi/uvicorn` 移入 `requirements-optional.txt`（Web 层非主链必需） | P1 | `pip install --dry-run -r requirements.txt` → `No matching distribution found for uvicorn==0.45.0`；13/14 个运行时 pin 均可获取 |

---

## 六、本轮已落地 / 未落地

**已落地（1 项，P1 性能）**：`src/core/models/mamba_predictor.py` 两处逐时间步循环向量化 +
`tests/unit/test_mamba_forward_equivalence.py`（15 条，逐位等价 + 同 seed 复现 + `_layer_norm` 语义锁定）。
逐位等价（`np.array_equal`，`seq_len∈{1,2,3,4,7,30,64}` 与 Block/Predictor 三层）⇒ 回滚只需 revert 一个提交，无数据迁移。

**本轮有意不做（理由）**：
- 前 5 条第 1 项（`predict` 1,140 行拆分）：需跨模块设计与回归窗口，属结构性重构，应在架构师方案下单独一轮做，本轮强行拆会把"低风险小步"变成高风险。
- 第 2 项（宽泛 except 5 条）：涉及其他轮次/他人负责的 `scripts/` 文件，且需逐条判断该处到底该收窄到哪种异常；只做"删 5 条注释式收敛"是刷分，不做。
- 第 4 项（42 条标记）：一次性机械整改 41 处需配套守卫测试，适合单独一轮（本轮已给出守卫方案）。
