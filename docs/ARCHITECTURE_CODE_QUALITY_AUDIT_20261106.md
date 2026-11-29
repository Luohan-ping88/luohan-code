# PL5 架构与代码质量评估报告

- **评估对象**：`F:\PL5`（排列五分析与预测系统）
- **评估日期**：2026-11-06
- **评估方式**：只读静态分析；未修改任何代码、配置或数据
- **仓库状态**：分支 `fix/dtz-stage1-nonhotpath`，工作区共 30 个未提交改动，其中 26 个 `models/*.json`、1 个 `config/scheduler_config_v8.json`（运行态回写，非本次改动）

---

## 0. 结论摘要

| 维度 | 结论 |
|---|---|
| 结构 | 单机 Python 3.12 日循环系统，`main.py` 统一入口，`AutoSchedulerV8` 是唯一执行器，按 30 个注册任务、16 步主链执行 |
| 规模 | Python 840 个文件 / 239,787 行；含文档、脚本、测试共 1,230 个文本文件 / 285,731 行 |
| 架构 | 分层清晰（app → core → data），但 `auto_scheduler_v8.py`（9,923 行）是事实上的“上帝类”，承担编排、训练、验证、预测、报告、观测六类职责 |
| 质量门禁 | **当前不通过**：`big_file_gate --check` 阻断 5 个文件（最大 `auto_scheduler_v8.py` 超基线 +2,996 行）；`ruff check src scripts` 报 341 条 |
| 测试 | 231 个测试文件 / 2,623 个 `test_*` 函数（约 5.09 万行），数量充足；但 `.coverage` 仅覆盖 2 个文件，CI 的 `--cov-fail-under=80` 无法从现有产物证实 |
| 性能 | 特征工程单周期实测约 1,444s（18.6%，51 次调用，见 [engineer.py](file:///F:/PL5/src/core/features/engineer.py#L2367)）；8 处独立 `FeatureEngineer()` 实例导致内存缓存几乎不跨任务命中 |
| 部署 | **Docker 部署链路与文档口径冲突**：镜像启动归档层 `src/ai/api.py`、健康检查依赖未安装的 `curl`、且 `.dockerignore` 排除了运行时必需的 `config/model_config.yaml` |
| 主要风险 | 巨型文件/巨型函数带来的变更风险；重复特征计算；相对路径日志；状态与配置回写 Git 跟踪文件；门禁与文档漂移 |

**总体判断**：工程化配套（文档、门禁脚本、状态契约、原子写）明显高于一般个人项目，但“治理文档先行、实现收敛滞后”。当前最该做的不是再写规范，而是把 CI 门禁修绿、把调度器与特征工程两处热点拆开并消除重复计算。

---

## 1. 评估方法与覆盖范围

### 1.1 实际执行的只读操作

| 操作 | 目的 |
|---|---|
| `Get-ChildItem` / 递归统计 | 目录、文件数、体积 |
| Python AST 遍历（临时脚本，存放于 `%TEMP%`） | Python 文件行数、超长函数、`src` 包级导入图、循环依赖 |
| `python -m ruff check src scripts --statistics` | 复现 CI lint 门禁 |
| `python scripts/lint/big_file_gate.py --check` | 复现 CI 大文件门禁 |
| 只读打开 `.coverage`（SQLite `mode=ro`） | 覆盖率产物真实覆盖范围 |
| `git status` / `git ls-files` / `git check-ignore` | 密钥是否入库、运行态回写 |
| 阅读核心文件（见 1.3） | 架构、职责边界、代码质量 |

### 1.2 未覆盖 / 无法确认

- 未执行 `pytest`（会写入 `tests/test.log`、`.pytest_cache`、可能的运行态文件），因此**真实覆盖率与用例通过率未验证**。
- 未构建 Docker 镜像、未启动服务，运行时行为未验证。
- 未逐行阅读 `logs/`（约 1.2GB）、`results/`（785 个文件）、`models/`（135MB）中的历史产物。
- 未审计 `data/users.db` 内的账号数据与哈希强度。
- 未对 `scripts/`（301 个文件）逐个审查，仅做模式扫描与抽样。

### 1.3 重点阅读的文件

`main.py`、`pl5_daily.py`、`src/app/auto_scheduler_v8.py`（头部/任务注册/依赖图/关键任务段）、`src/app/analyze_and_send.py`（主函数起点）、`src/core/features/engineer.py`（入口与缓存/向量化函数）、`src/core/data/collector.py`（更新与回退链）、`src/core/models/enhanced_predictor.py`（结构抽样）、`src/core/config.py`、`src/core/utils/logger.py`、`src/app/auto_scheduler_v8.py` 依赖图、`.github/workflows/ci-cd.yml`、`Dockerfile`、`.dockerignore`、`requirements*.txt`、`config/workflow_config.json`、`config/module_policy.yaml`、`config/scheduler_config_v8.json`、`docs/architecture/ARCHITECTURE.md`、`docs/DOCUMENTATION_INDEX.md`、`scripts/lint/big_file_gate.py`、`scripts/lint/big_file_baseline.json`、`ruff.toml`、`pytest.ini`、`README.md`。

---

## 2. 项目整体结构

### 2.1 技术栈与入口

| 项 | 事实 | 依据 |
|---|---|---|
| 语言/运行时 | Python 3.12（`pyproject.toml` target py312；本机 3.12.9） | [pyproject.toml](file:///F:/PL5/pyproject.toml#L9) |
| 科学计算 | numpy 2.4.4 / pandas 2.3.3 / scipy / scikit-learn 1.8.0 / lightgbm 4.6.0 / hmmlearn | [requirements.txt](file:///F:/PL5/requirements.txt#L12-L20) |
| Web/服务 | FastAPI + uvicorn（仅用于 `src/ai/api.py` 等实验层） | [requirements.txt](file:///F:/PL5/requirements.txt#L26-L28) |
| 调度 | `schedule` 库 + Windows 计划任务 `PL5_DailyCycle` | [README.md](file:///F:/PL5/README.md#L12-L18) |
| 主入口 | `main.py`（train / predict / analyze / schedule / status） | [main.py](file:///F:/PL5/main.py#L357-L418) |
| 日循环入口 | `pl5_daily.py` 通过 `runpy` 伪装命令行启动 `main.py` | [pl5_daily.py](file:///F:/PL5/pl5_daily.py#L28-L41) |
| 唯一执行器 | `AutoSchedulerV8`，注册 30 个任务、主链 16 步 | [auto_scheduler_v8.py](file:///F:/PL5/src/app/auto_scheduler_v8.py#L826-L895) |
| 数据形态 | CSV/文本 + 约 43 个 JSON 状态文件 + `pickle` 模型/任务历史；无业务数据库（`data/users.db` 仅认证） | [config.py](file:///F:/PL5/src/core/config.py#L24-L52) |
| 前端 | `frontend/login.html`、`dashboard.html`（静态页面，合计 56.8KB） | 目录扫描 |
| 原生加速 | `cpp_core/`（pybind11），但 `src/` 无任何引用 | 全仓 `rg` + [module_policy.yaml](file:///F:/PL5/config/module_policy.yaml#L7-L38) |

### 2.2 代码规模分布（已排除 venv、.git、_archive、backups、日志/结果等产物目录）

| 目录 | 文件数 | 行数 | 说明 |
|---|---:|---:|---|
| `src/` | 276 | 115,012 | 生产核心代码 |
| `scripts/` | 301（其中 291 个 `.py`） | 66,771 | 部署、诊断、审计、研究脚本（体量接近 src 的一半） |
| `tests/` | 231 | 50,937 | 231 个文件、2,623 个测试函数 |
| `docs/` | 99 | 15,231 | 架构、审计、设计、部署文档 |
| `workflows/` | 170 | 8,500 | 运行态 JSON 工作流记录（epoch 命名），非源码 |
| `experiments/` | 42 | 7,615 | 实验脚本 |
| `monitor/` | 13 | 4,622 | 进程守护/哨兵 |
| `config/` | 26 | 3,137 | 配置 + 治理清单 |
| `health/` | 16 | 1,860 | 健康快照产物 |
| `frontend/` | 2 | 1,777 | 登录/看板静态页 |
| `cpp_core/` | 8 | 1,326 | C++/pybind11，未被 `src` 引用 |
| 根目录散落 | 42 | 8,767 | 6 个入口脚本 + 15 份 SDD/审查 `.md` + 1 份 1.1MB `.docx` |
| **文本合计** | **1,230** | **285,731** | — |
| **其中 Python** | **840** | **239,787** | — |

`src/` 内部分布（递归统计）：

| 子包 | 文件 | 行数 |
|---|---:|---:|
| `src/core` | 189 | 69,964 |
| `src/app` | 8 | 12,680 |
| `src/ai` | 33 | 12,652（声明归档，但仍被测试引用） |
| `src/tools` | 9 | 9,025 |
| `src/agents` | 15 | 5,896 |
| `src/research` | 12 | 3,674 |
| `src/utils` | 4 | 874 |
| `src/platforms` | 2 | 222 |

### 2.3 目录与模块划分（事实分层）

```
Windows 计划任务（每日 23:16）
  └─ pl5_daily.py  →  main.py  →  src/app/auto_scheduler_v8.py（唯一执行器）
        ├─ src/app/analyze_and_send.py、email_sender.py      应用层
        ├─ src/core/{data,features,models,evaluation,adaptive,analysis,fusion,...}
        ├─ src/core/{monitoring,observability,state_registry,workflow}
        ├─ src/research、src/platforms（研究/产物总线，主链可调用）
        ├─ src/agents、src/tools、src/ai（实验/归档，README 禁止生产导入）
        └─ data/（CSV）+ models/（pkl + ~43 个 JSON 状态）+ logs/ + results/
```

### 2.4 依赖与构建

- **三套依赖源**：`requirements.txt`（运行时，精确版本）、`requirements-lock.txt`（CI 使用）、`config/requirements.txt`（宽松下界，且包含 `faiss-cpu`、`chromadb`、`langchain`、`pymc` 等未在生产使用或与 numpy 2.x 不兼容的包）。三者口径不一致。
- **无标准打包**：`pyproject.toml` 只有 black/isort 配置，没有 `[project]`、`dependencies`、`[tool.pytest]` 或 `[tool.mypy]`，因此无法 `pip install -e .`，所有入口依赖 `sys.path.insert`。
- **CI**：`.github/workflows/ci-cd.yml` 仅在 `push/PR → main` 触发；当前分支 `fix/dtz-stage1-nonhotpath` 不受门禁约束。
- **部署**：`Dockerfile` 单镜像 + `docker-compose.yml`；镜像内启动的是 `src/ai/api.py`（见 4.4）。

### 2.5 数据层与配置

- 数据为**文件型单机存储**：`data/raw/pl5_history.txt`（364KB）、`data/processed/pl5_processed.csv`（265KB），每次 `update_data()` 全量加载/写回；无数据库、无 ORM、因此无传统 N+1 问题。
- 状态文件约 43 个 JSON（`models/*.json`），由 `config/state_registry.yaml`（15KB）登记 writer/reader/cadence/原子性；实现层有 [atomic_io.py](file:///F:/PL5/src/core/utils/atomic_io.py)。
- 配置存在**四套并行入口**：`src/core/config.py`（常量 + `ModelConfig`）、`src/core/config_effective.py`（合并快照）、`config/scheduler_config_v8.json`、`config/config.json`。`config/config.json` 同时含 `system/scheduler/prediction/model/data/cpp_core` 六段，与 `model_config.yaml`、`system_config.json` 有重叠。
- 产物体量（实测）：`logs/` 1,199.6MB / 1,297 文件；`results/` 13.4MB / 785 文件；`models/` 135.4MB；`data/archive/` 7.2MB / 329 文件。

---

## 3. 架构评估

### 3.1 分层与职责边界

**做得好的部分**

- 有明确的入口分层：CLI（`main.py`）→ 应用编排（`src/app`）→ 领域能力（`src/core`）→ 数据（`data/`），并配 `config/module_policy.yaml` 划分 `production_trees` / `experimental_trees`。
- 状态与配置有“契约化”意识：`state_registry.yaml`、`config_effective.py` + 生效快照、`monitoring/cycle_invariants.py`、`monitoring/health_aggregator.py`。
- 特征契约（训练保存列、预测对齐）已在 `main.py` 与 `analyze_and_send` 中落实，避免了历史上 RFE 漂移问题。

**主要问题**

1. **`AutoSchedulerV8` 承担了 6 类职责**：任务注册/依赖门控、数据获取、训练、样本外验证、预测、邮件与观测。文件 9,923 行，注册 30 个任务，主链 16 步；其中 `task_final_prediction` 单函数 642 行（[auto_scheduler_v8.py](file:///F:/PL5/src/app/auto_scheduler_v8.py#L7370)），`task_train` 537 行（[L3163](file:///F:/PL5/src/app/auto_scheduler_v8.py#L3163)），`run_full_pipeline` 411 行（[L6938](file:///F:/PL5/src/app/auto_scheduler_v8.py#L6938)）。
2. **任务注册用字符串 + `getattr` 运行时解析**（[L550-L655](file:///F:/PL5/src/app/auto_scheduler_v8.py#L550-L655)）。出发点是为了避免“误删 def 导致构造期崩溃”，但代价是静态分析无法校验任务存在性，只能靠启动自检兜底。
3. **两套依赖定义并存**：模块级 `TASK_DEPENDENCIES`（仅 5 个任务，[L83-L89](file:///F:/PL5/src/app/auto_scheduler_v8.py#L83-L89)）与实例级 `_build_task_dependencies()`（30 个任务，[L847-L897](file:///F:/PL5/src/app/auto_scheduler_v8.py#L847-L897)）。前者实际只是历史残留，容易被误读为真源。
4. **文档与实现漂移**：`README.md:14` 与 `ARCHITECTURE.md` 均称“26 任务依赖图”，实际注册 30 个、依赖 30 个键、主链 16 步。
5. **`src/app/analyze_and_send.py` 单函数 1,260 行**（[L545](file:///F:/PL5/src/app/analyze_and_send.py#L545)），`email_sender.generate_html_report` 375 行（[L206](file:///F:/PL5/src/app/email_sender.py#L206)）——应用层同样缺少拆分。
6. **`src/core/self_learning.py` 5,587 行**，`apply_suggestion` 565 行（[L4633](file:///F:/PL5/src/core/self_learning.py#L4633)），`auto_apply_suggestions` 230 行（[L5276](file:///F:/PL5/src/core/self_learning.py#L5276)）。

### 3.2 模块耦合与循环依赖

基于 AST 的 `src` 包级导入图（`src/a/b` 粒度）：

- **唯一的包级循环**：`src/core/knowledge_graph` ↔ `src/core/knowledge_graph_tech_collection`（两个文件互相导入）。建议把共享的数据结构/常量下沉到第三个模块，打断环。
- **最大扇出**：`src/app/auto_scheduler_v8` 直接导入 **25 个 core 子包**（adaptive、analysis、config、config_effective、data、detection、evaluation、evidence_guard、features、feedback_learning、fusion、knowledge_graph、learning、models、monitor、monitoring、observability、self_learn_guidance、self_learn_loop、self_learning、state_registry、strategy_evaluator、training、utils、workflow，另加 platforms/research）。这使调度器成为全系统耦合中心，任何 core 子包改名/改签名都影响它。
- **跨层反向依赖（认知负担）**：
  - `src/core/features/engineer.py` 导入 `src/core/monitoring`（领域层依赖观测层）。
  - `src/core/observability/oc_control` 导入 `src/core/adaptive`，`oc_effect_data` 导入 `core/strategy_evaluator`（观测层反向依赖业务层）。
  - `src/core/self_learning` 导入 8 个 core 子包。
  这些不构成环，但使“core 内部可以任意互引”成为惯例，未来易演化为循环。
- **`sys.path.insert` 绕过包管理**：`src/app/auto_scheduler_v8.py:34-35` 在**已经导入 `src.app.*` 之后**才插入路径（[L19-L35](file:///F:/PL5/src/app/auto_scheduler_v8.py#L19-L35)）；`src/core/knowledge_graph_tech_collection.py:265`、`src/core/self_learning.py:3970/4120/4220`、`src/agents/*`、`src/tools/direction_card_rdd_join.py:30` 也有同类操作。这说明运行依赖调用方的 cwd/`PYTHONPATH`，而非包自身可导入。

### 3.3 公共抽象是否合理

| 抽象 | 评价 |
|---|---|
| `src/core/config.py` | 合理提供 `ROOT_DIR` 与目录常量；但 `setup_logging` 已废弃仍保留，`ModelConfig` 与 `config_effective` 职责重叠 |
| `src/core/utils/logger.py` | 统一日志器设计完整（轮转、Windows 文件锁兜底、结构化日志）；但路径用相对 `Path("logs")`，见 4.3 |
| `src/core/utils/errors.py` + `StructuredLogger` | 错误分类与恢复策略已有，但全仓仅部分采纳（见 5.3） |
| `src/core/utils/atomic_io.py` | 原子写 JSON，方向正确 |
| `src/core/features/FeatureCacheManager` | 设计有 LRU + TTL，但实例级缓存导致跨任务失效（见 4.2） |
| `src/core/workflow/IntelligentWorkflowOrchestrator` | 与调度器职责重叠（任务链状态、依赖），已出现“两套任务链状态表”的同步问题（[L899-L909](file:///F:/PL5/src/app/auto_scheduler_v8.py#L899-L909)） |

### 3.4 扩展性与部署方式

- **扩展性**：新增任务需同时改 `custom_tasks`、`_registry`、`deps`、`_build_task_map` 的 gated 插入逻辑，并处理 `task_dependencies` 过滤；接入成本高，且没有任务级单元测试模板。新增特征组需改 `FeatureConfig.DEFAULT_CONFIG` + dispatch 映射（[engineer.py L2331-L2338](file:///F:/PL5/src/core/features/engineer.py#L2331-L2338)），相对容易。
- **部署**：生产实际是 Windows 计划任务 + 本地 venv；Docker 仅是另一条未验证路径，且与主链不匹配（见 4.4）。无多实例并发设计，靠 `.scheduler_run_lock` 文件锁与进程守护保证单实例。

### 3.5 当前架构的主要风险点

1. 单点巨型编排器：调度、算法、报告耦合，任何改动回归面极大。
2. 任务依赖门控只有启动自检，没有“依赖图完整性/无环”静态测试（未发现对应测试）。
3. 运行态写回 Git 跟踪的 `config/scheduler_config_v8.json`（`git status` 已显示 modified），配置与状态混用，回滚/审计困难。
4. 实验层 `src/ai`（12,652 行）仍被 7 个测试文件引用（共 20 处），与 README“禁止生产导入/归档”声明不完全一致。

---

## 4. 性能评估

> 说明：以下均来自静态阅读与仓库内既有实测注释，非本次运行压测；标注“待验证”的需实测确认。

### 4.1 已量化的热点

| # | 位置 | 现象 | 影响 | 优化方向 |
|---|---|---|---|---|
| P1 | [engineer.py L2367](file:///F:/PL5/src/core/features/engineer.py#L2367) 注释 + [L2846/L3127/L3222/L7429/L8042/L8206/L8651/L9469](file:///F:/PL5/src/app/auto_scheduler_v8.py#L2846) | 特征工程单周期实测 **1,444.3s，占 18.6%，共 51 次调用**；调度器内 8 处 `FeatureEngineer()` 各自新建实例 | 每次实例新建都重置 `FeatureCacheManager`，跨任务缓存命中率接近 0；重复计算是最大可控开销 | 进程级单例 + 以 `_fp_md5` 为键的磁盘/内存两级缓存；同一周期内复用 collector/engineer/predictor |
| P2 | [engineer.py L108-L122](file:///F:/PL5/src/core/features/engineer.py#L108-L122) | `_vectorized_rolling_polyfit_trend` 名为向量化，实际 `for i in range(window-1, n)` 逐行切片 + `np.polyfit` | O(n·w) Python 循环，n≈数千、多窗口 × 5 位置时显著 | 用闭式最小二乘斜率（rolling 的 Σx、Σy、Σxy、Σx² 组合）完全向量化 |
| P3 | [engineer.py L124-L140](file:///F:/PL5/src/core/features/engineer.py#L124-L140) | `_vectorized_omission` 双层循环 `for v in range(10): for i in idx` | 单特征 O(10·n) Python 循环 | 用 `groupby`/`rolling` 计数或一次性向量化缺席长度 |
| P4 | [analyze_and_send.py L580](file:///F:/PL5/src/app/analyze_and_send.py#L580) | 报告任务里再次 `collector.update_data()`（新实例，实例缓存失效），而调度器上游 `data_fetch` 已取过数据 | 每周期重复一次网络抓取 + 全量解析 + CSV 写回；网络异常时还会走本地/备份回退链 | 传递已取好的 DataFrame 或落盘版本号；collector 缓存改为进程级/版本键 |
| P5 | [collector.py L318-L417](file:///F:/PL5/src/core/data/collector.py#L318-L417)、[L91](file:///F:/PL5/src/core/data/collector.py#L91) | 网络抓取带线性退避重试（默认 3 次、`time.sleep`） | 上游失败时单个任务可阻塞数十秒；`src/` 内 `time.sleep` 24 处 | 重试加抖动/上限；对“数据已新鲜”直接跳过网络 |
| P6 | `src/` 统计 | `subprocess` 9 处、`time.sleep` 24 处、`joblib.Parallel` 6 处 | 子进程/并行在 Windows 上有启动与序列化成本，且 `main.py` 注释记录过 loky 嵌套死锁（[main.py L274-L296](file:///F:/PL5/main.py#L274-L296)） | 收敛并行入口为单一 executor；禁止任务内再嵌套 `Parallel` |

### 4.2 空间与 IO

- **全量加载**：`update_data()` 每次读全量 CSV/文本；当前数据仅 ~300KB，影响小，但属于随期数线性增长的 O(N) 模式。
- **日志/结果膨胀（实测）**：`logs/` **1,199.6MB / 1,297 文件**，`results/` 13.4MB / 785 文件，`data/archive/` 7.2MB / 329 文件。`system.log` 有 10MB×5 轮转，但其他按周期产物无保留策略，仓库内会持续增长。
- **JSON 的重复读**：`auto_scheduler_v8.py` 内多处直接 `json.load` / `json.loads(path.read_text())` 读取配置、锁、状态与数据摘要（如 [L1175](file:///F:/PL5/src/app/auto_scheduler_v8.py#L1175)、[L1231](file:///F:/PL5/src/app/auto_scheduler_v8.py#L1231)、[L1286](file:///F:/PL5/src/app/auto_scheduler_v8.py#L1286)、[L1365](file:///F:/PL5/src/app/auto_scheduler_v8.py#L1365)、[L2521](file:///F:/PL5/src/app/auto_scheduler_v8.py#L2521)、[L2663](file:///F:/PL5/src/app/auto_scheduler_v8.py#L2663)、[L2725](file:///F:/PL5/src/app/auto_scheduler_v8.py#L2725)），缺少统一的状态读取/缓存层。单个文件 KB 级，不构成瓶颈，但一致性靠调用方自觉。
- **模型体积**：`models/` 135.4MB，`enhanced_predictor.py` 每次 `load_models()` 全量反序列化；预测与验证任务各自加载，可合并。

### 4.3 同步阻塞与路径问题

- `logger.py` 使用相对路径 `Path("logs")`（[L20-L22](file:///F:/PL5/src/core/utils/logger.py#L20-L22)），与 `config.py` 的绝对 `ROOT_DIR`（[config.py L25-L39](file:///F:/PL5/src/core/config.py#L25-L39)）口径冲突。若从其他 cwd 启动（例如计划任务未设置工作目录、或 `python F:\PL5\main.py` 在 `C:\` 下执行），日志会写到 `C:\logs`，且 `main.py` 的 `check_environment()` 仍会判定 `data/models/logs` 缺失并就地创建。这是**可复现的运行时隐患**（静态确认路径逻辑，实际 cwd 待验证）。
- `auto_scheduler_v8.py` 模块导入后立刻做 `sys.path.insert`（[L34-L35](file:///F:/PL5/src/app/auto_scheduler_v8.py#L34-L35)），说明包导入顺序依赖外部环境。

### 4.4 部署链路问题（阻断级）

- [Dockerfile L45](file:///F:/PL5/Dockerfile#L45) 的 `CMD ["python", "src/ai/api.py"]` 启动的是 README 明令禁止生产使用的**归档寄生层**（[README.md L40-L43](file:///F:/PL5/README.md#L40-L43)）。
- [Dockerfile L41-L42](file:///F:/PL5/Dockerfile#L41-L42) 的 `HEALTHCHECK` 使用 `curl`，而 `python:3.12-slim` 默认不含 `curl`，健康检查会持续失败。
- [.dockerignore L38](file:///F:/PL5/.dockerignore#L38) 排除了 `config/model_config.yaml`；[L24-L30](file:///F:/PL5/.dockerignore#L24-L30) 排除了 `data/*` 与 `models/*`。容器内既无模型配置也无数据/模型，即使换成正确入口也无法完成训练/预测。
- 结论：**Docker 镜像不是当前系统的可运行部署物**；真实部署是 Windows 计划任务 + 本地 venv（[README.md L12-L18](file:///F:/PL5/README.md#L12-L18)）。应二选一：修好镜像，或明确标注 Docker 仅实验并移出主文档。

### 4.5 可度量的优化点（建议按顺序验证）

1. 特征工程复用：目标把 51 次调用降到 ≤ 5 次（每周期一次 + 少量不同配置）；按注释口径可节省约 1,000s+/周期（**待压测**）。
2. 消除报告任务的重复数据抓取：每周期减少 1 次网络请求 + 1 次全量解析 + 1 次 CSV 写。
3. 向量化 polyfit / omission：用 `scripts/benchmark/decision_latency.py` 或现有 `@track_performance` 打点，对比单函数耗时（**待实测**）。
4. 产物保留策略：`logs/`、`results/`、`data/archive/` 按周期/大小归档，目标把工作区压到 <200MB。

---

## 5. 可维护性评估

### 5.1 重复代码与超长文件

- 超长文件（>1,000 行）共 **23 个**，头部清单：`auto_scheduler_v8.py` 9,923、`self_learning.py` 5,587、`engineer.py` 3,149、`application_tools.py` 2,837、`ai/api.py` 2,332、`strict_scoring.py` 2,279、`scripts/daily_check.py` 2,222、`enhanced_predictor.py` 6,201。
- 超长函数：`analyze_and_send` 1,260、`task_final_prediction` 642、`apply_suggestion` 565、`extract_all_features` 546、`task_train` 537、`run_full_pipeline` 411、`task_feedback_learning` 410、`generate_html_report` 375。
- 重复语义模块（`config/module_policy.yaml` 自认）：
  - `src/core/monitor`（2 个文件：`calibration_drift_guard`、`entropy_drift_monitor`）与 `src/core/monitoring`（8 个文件）命名近似，职责易混。
  - `archive_candidates` 列出的 5 项全部仍存在（[module_policy.yaml L41-L46](file:///F:/PL5/config/module_policy.yaml#L41-L46)）：`src.ai.agents`、`src/tools/orchestrator`、`src.core.models.predictor`、`predictor_v9`、`workflow.task_dependency_manager`。
  - `src/ai`（12,652 行）与 `src/agents`（5,896 行）功能重叠。
- 入口重复：根目录同时有 `main.py`、`pl5_intelligent_system.py`（562 行独立实现）、`launch_simple.py`、`pl5_launcher.py`、`start_sentinel.py`。除 `main.py`/`pl5_daily.py` 外，其余用途需在 README 中显式标注。

### 5.2 命名与目录一致性

- `src/core` 下 30 个子包，命名基本语义化，但存在 `monitor`/`monitoring`、`knowledge`/`knowledge_graph`、`learning`/`self_learning`/`self_learn_*` 三组近似命名，边界需靠文档解释。
- `scripts/` 301 个文件，包含 `test_*.py` 命名的 CLI 脚本（`pytest.ini` 因此必须 `norecursedirs = scripts`，[pytest.ini L12-L15](file:///F:/PL5/pytest.ini#L12-L15)）。测试脚本与运维脚本混放，命名约定失效。
- 文档 15 份 SDD Spec 平铺根目录（v1.1→v6、重构、审查、规范、docx 1.1MB），虽有 `docs/DOCUMENTATION_INDEX.md` 分类，但根目录可读性差。

### 5.3 错误处理与日志

- **广度异常捕获过多**：`src/` 内 `except Exception` 共 **1,244 处**，其中 `auto_scheduler_v8.py` 241 处、`self_learning.py` 78、`enhanced_predictor.py` 70、`analyze_and_send.py` 37。多数带 `logger.error/warning`，少数直接 `pass`（约 20 处“except + pass”模式）。
- **`print` 仍有 216 处**（`src/` 内），与“统一日志器”约定冲突；`main.py` 自身在 `cmd_train/cmd_predict` 里用 `logger` 是对的，但子模块未完全迁移。
- **正面**：`src/core/utils/errors.py` 已有 `PL5BaseError`/`ConfigError`/`DataError`/`NetworkError`/`RecoveryStrategy`/`StructuredLogger`，`collector.py` 也做了分级回退（网络 → 本地 → 备份，[L661-L717](file:///F:/PL5/src/core/data/collector.py#L661-L717)），说明体系存在，只是执行不统一。
- 小瑕疵：`main.py` 的静默异常日志把行号硬编码为 `main.py:L263`/`L269`（[L287](file:///F:/PL5/main.py#L287)、[L294](file:///F:/PL5/main.py#L294)），代码移动后会失真。

### 5.4 类型与接口约束

- 使用 `from __future__ import annotations` 与 `str | None` 等新语法，部分函数有类型标注；但无 `mypy`/`pyright` 配置，无 CI 类型检查。
- `analyze_and_send` 等入口函数的可选参数（如 `verification_results=None`、`precomputed_predictions=None`）未使用 `Optional[...]` 标注（[L545](file:///F:/PL5/src/app/analyze_and_send.py#L545)），类型检查器无法提示 None 分支，属于已知类型债。
- 任务处理器签名、状态 JSON 结构均未用 `TypedDict`/`dataclass` 约束，跨模块靠字典键约定。

### 5.5 测试覆盖

- 数量：231 个文件、2,623 个 `test_*`，测试代码 50,937 行，test:src 行数比 ≈ 0.44，属健康区间。
- 分布：`tests/unit` 193 个文件，`tests/` 根 33，`integration` 3，`e2e` 1，`performance` 1。**端到端只有 1 个文件**，与 16 步主链不匹配。
- CI 要求 `--cov=src --cov-fail-under=80`（[ci-cd.yml L60](file:///F:/PL5/.github/workflows/ci-cd.yml#L60)），但仓库内 `.coverage`（SQLite，只读查询）**只登记了 2 个文件**（`src/core/models/enhanced_predictor.py`、`src/core/self_learning.py`），说明该产物来自一次局部运行，不能作为 80% 门禁已通过的证据（**真实覆盖率待验证**）。
- 除覆盖率外，未发现“任务依赖图无环/主链完整”的契约测试，也未发现 Docker 构建测试。

### 5.6 配置与密钥管理

**正面**：

- `.env`、`config/email_config.json`、`config/.jwt_secret`、`config/.secrets_salt` 均被 `.gitignore` 覆盖（`git check-ignore` 逐一确认，[.gitignore L76/L79/L85/L160](file:///F:/PL5/.gitignore#L76)），`git ls-files` 未发现它们入库。
- `config/email_config.json` 的 `auth_code` 为空，未硬编码真实口令。
- 模型反序列化使用受限 `RestrictedUnpickler`（[enhanced_predictor.py L5688](file:///F:/PL5/src/core/models/enhanced_predictor.py#L5688)），数据源已切 HTTPS（[config.py L64-L67](file:///F:/PL5/src/core/config.py#L64-L67)）。

**风险**：

- 运行时把 `last_completed_period`、`skip_recovery` 等状态写回 `config/scheduler_config_v8.json`（`git status` 已显示 modified），配置与状态混淆；若靠 Git 回滚配置会连带回滚进度。
- `config/config.json` 与 `config/model_config.yaml`、`system_config.json`、`scheduler_config_v8.json` 存在键重叠，`config_effective.py` 只做合并快照，未做冲突消解（冲突仅记录）。
- `.env.example` 与 `.env` 的键是否一致、密钥轮换流程，文档未覆盖（未发现 `docs/security-governance.md` 的具体轮换步骤，仅存在该文件）。

### 5.7 文档完备度

- **强项**：`docs/DOCUMENTATION_INDEX.md` 明确区分“活性文档 / 设计记录 / 历史审计”，`docs/architecture/ARCHITECTURE.md` 标注了历史设计稿，`docs/CODE_WIKI.md` 被声明为事实单源；`state_registry.yaml`、`stats_policy.yaml`、`module_policy.yaml` 是机器可读治理清单。
- **弱项**：根目录 15 份版本化 SDD（v1.1/v2.0/v2.1/v3/v3.1/v4/v5/v6、重构、审查、编码规范、docx），与 `docs/` 的活性文档并存；`README.md` 的“26 任务”与实际 30 个不一致；Docker/部署文档与 `Dockerfile` 不一致。

---

## 6. 潜在问题清单（按严重程度）

### 阻断（P0）

| ID | 位置 | 现象 | 影响 | 修复方向 |
|---|---|---|---|---|
| B1 | [ci-cd.yml L33-L38](file:///F:/PL5/.github/workflows/ci-cd.yml#L33-L38)、[big_file_baseline.json](file:///F:/PL5/scripts/lint/big_file_baseline.json) | 实测 `big_file_gate --check` 退出码 1：`auto_scheduler_v8.py` 9,923（基线 6,927，+2,996）、`enhanced_predictor.py` 6,201（+1,404）、`self_learning.py` 5,587（+1,268）、`engineer.py` 3,149（+336）、`advanced_sequence.py` 2,326（+50） | 合并到 main 会被 CI 阻断；“只减不增”纪律已失效，基线过期 | 二选一：拆分文件后同步基线；或在 `big_file_whitelist.txt` 逐条写明理由并更新基线。同时补一条“基线不得长期落后”的提醒 |
| B2 | [ci-cd.yml L28-L30](file:///F:/PL5/.github/workflows/ci-cd.yml#L28-L30) + `ruff.toml` | 实测 `ruff check src scripts` 报 **341** 条：E402 172、I001 58、W292 34、E702 27、E701 10、E401 9、F401 8、F841 8、E741 7、F541 3、E731 2、RUF100 2、W291 1 | CI lint 必红，门禁失去信号价值 | 先 `ruff check --fix`（103 条可自动修），再按目录分批治理 E402（多为 `sys.path.insert` 后导入，建议先修导入结构） |
| B3 | [Dockerfile L41-L45](file:///F:/PL5/Dockerfile#L41-L45)、[.dockerignore L24-L38](file:///F:/PL5/.dockerignore#L24-L38)、[README.md L40-L43](file:///F:/PL5/README.md#L40-L43) | 容器启动归档层 `src/ai/api.py`；`HEALTHCHECK` 用未安装的 `curl`；镜像排除 `config/model_config.yaml`、`data/*`、`models/*` | 镜像必然 unhealthy/不可用；与“唯一执行器 + Windows 计划任务”的实际部署口径冲突 | 若保留 Docker：改用 `python main.py` 入口、安装 `curl` 或换 Python 健康探针、把 `model_config.yaml` 与最小数据纳入镜像；若不需要：删除 Docker 交付物并在文档中标注“非生产路径” |

### 高（P1）

| ID | 位置 | 现象 | 影响 | 修复方向 |
|---|---|---|---|---|
| H1 | [auto_scheduler_v8.py](file:///F:/PL5/src/app/auto_scheduler_v8.py#L93) | 9,923 行、30 个注册任务、16 步主链、6 类职责；单函数最长 642 行 | 变更回归面极大；新人无法在单文件内定位；评审成本高 | 按职责拆包：`scheduler/chain.py`（注册/依赖/执行）、`scheduler/tasks/{data,train,verify,predict,report,observe}.py`；先冻结现状再增量搬迁 |
| H2 | [analyze_and_send.py L545](file:///F:/PL5/src/app/analyze_and_send.py#L545) | 单函数 1,260 行（1,808 行文件） | 报告生成、模型加载、HTML 拼装、邮件发送不可单测；改动易破坏邮件 | 拆为 `build_analysis_context` / `render_report` / `send` 三步；HTML 模板外置（`jinja2` 或 `string.Template`） |
| H3 | [auto_scheduler_v8.py L2846-L9469](file:///F:/PL5/src/app/auto_scheduler_v8.py#L2846) | 8 处独立 `FeatureEngineer()`；实测单周期 51 次特征工程、1,444s（18.6%） | 周期时长与算力浪费；缓存形同虚设 | 引入 `FeatureEngineer` 单例（进程级）+ 以输入指纹为键的持久缓存；同周期共享 DataFrame；用 `@track_performance` 统计命中率 |
| H4 | [logger.py L20-L22](file:///F:/PL5/src/core/utils/logger.py#L20-L22) | 日志目录用相对 `Path("logs")`，与 `config.ROOT_DIR` 绝对口径不一致 | 从非项目根 cwd 启动时日志写到别处；`system.log` 轮转、审计脚本全找不到 | 改为 `from src.core.config import LOGS_DIR`（或注入 base dir），并加一条“cwd 无关”的单元测试 |
| H5 | [ci-cd.yml L60](file:///F:/PL5/.github/workflows/ci-cd.yml#L60) + 仓库 `.coverage` | 门禁要求 80% 覆盖率，但现有 `.coverage` 仅 2 个文件；CI 只在 main 触发；当前分支不受约束 | “覆盖率 80%”无法证实，质量结论失真；分支合并前无门禁 | 在 CI 里打印真实 `coverage report`；把门禁改为“相对基线不下降”；为 `fix/*` 分支开启 PR 门禁 |
| H6 | [scheduler_config_v8.json](file:///F:/PL5/config/scheduler_config_v8.json) + `git status` | 运行态字段（`last_completed_period`、`skip_recovery`）写回 Git 跟踪的配置文件；工作区另有 26 个 `models/*.json` 长期 modified | 配置与状态混淆，回滚/审计/环境隔离困难 | 状态迁移到 `models/` 或 `logs/` 的专用状态文件；配置文件只读，启动时校验哈希；把运行态文件移出 Git 跟踪 |

### 中（P2）

| ID | 位置 | 现象 | 影响 | 修复方向 |
|---|---|---|---|---|
| M1 | `src/core/knowledge_graph.py` ↔ `src/core/knowledge_graph_tech_collection.py` | AST 检出唯一包级循环 | 导入顺序敏感，易触发部分初始化 | 抽取共享常量/数据结构到 `knowledge_graph_types.py`，两边只单向依赖 |
| M2 | [module_policy.yaml L41-L46](file:///F:/PL5/config/module_policy.yaml#L41-L46) | 5 个 `archive_candidates` 全部仍存在；`src/core/monitor` 与 `monitoring` 语义近似 | 误改/误导入风险；维护者需读策略文件才知道哪份是生产实现 | 按清单逐项确认后归档；在包 `__init__` 加弃用告警；合并 `monitor` 到 `monitoring` |
| M3 | `cpp_core/`（1,326 行 + `.pyd`） | `src/` 对 `cpp_core` 零引用，仅 `scripts/utility/run_smoke.py` 做探针；`config.json` 仍留 `cpp_core.enabled` | 死代码与构建负担；文档宣称“C++ 加速层”与实际不符 | 确认后删除或明确标注“实验”；从架构图移除“加速层”或标注未接线 |
| M4 | `src/` 全域 | `except Exception` 1,244 处；`print` 216 处；约 20 处 `except ...: pass` | 真实错误被吞，排障依赖日志字符串；结构化错误体系未落地 | 在 CI 加“禁止新增 broad except / print”增量门禁（仓库已有 `scripts/lint/check_no_new_broad_except.py`，应接入 CI） |
| M5 | `logs/`、`results/`、`data/archive/` | 实测 1.2GB / 785 文件 / 329 文件，无统一保留策略 | 磁盘与备份成本；审计检索变慢 | 增加按周期/大小的清理任务；把产物根目录加入每日巡检；对 `results/*.json` 做归档压缩 |
| M6 | `requirements.txt` / `requirements-lock.txt` / `config/requirements.txt` / `pyproject.toml` | 三套依赖口径；`config/requirements.txt` 含未使用且可能冲突的 `faiss-cpu/chromadb/langchain/pymc`；`pyproject` 无 `[project]` | 环境不可复现；CI 与本地/镜像可能装出不同环境 | 以 lock 为唯一真源；删除或标注 `config/requirements.txt`；补 `[project]` + 可选依赖分组 |
| M7 | [README.md L40-L43](file:///F:/PL5/README.md#L40-L43) + `tests/test_ai_system.py` 等 | 声明 `src/ai` 归档且禁止生产导入，但 7 个测试文件、20 处引用它；`src/ai/api.py` 仍是 Docker 入口 | “归档”语义不成立；CI lint 作用域又排除 `src/ai`，形成监管盲区 | 明确 `src/ai` 定位（要么真归档并迁移测试，要么降级为“实验但可测试”并纳入 lint） |
| M8 | [README.md L14](file:///F:/PL5/README.md#L14)、`docs/architecture/ARCHITECTURE.md` | 文档称 26 任务，实际注册 30、依赖 30、主链 16 | 运维/审计口径不一致 | 用脚本从 `_registry` 生成任务清单写入文档，CI 校验文档与代码一致 |
| M9 | 根目录 `pl5_intelligent_system.py`、`launch_simple.py`、`pl5_launcher.py`、`start_sentinel.py` | 根目录 6 个 `.py` 脚本并存，README 只讲 `main.py` 与 `pl5_daily.py` | 误启动旧实现；排障分叉 | 在 README 标注每个入口用途/状态；旧入口移入 `_archive/` |

### 低（P3）

| ID | 位置 | 现象 | 影响 | 修复方向 |
|---|---|---|---|---|
| L1 | `data/processed/tmp4jn8xoy0` | 0 字节临时文件残留 | 轻微噪声 | 清理；写入逻辑确保 `finally` 删除 |
| L2 | [main.py L287/L294](file:///F:/PL5/main.py#L287) | 日志文本硬编码 `main.py:L263/L269` | 行号失真，误导排障 | 用 `logger.exception` 或 `%s` 传 `__lineno__` 不可行时改为不带行号 |
| L3 | `cpp_core/*.pyc`（312/313） | 源码目录内提交/残留解释器缓存 | 版本混乱 | 从仓库移除 `.pyc`，加入 `.gitignore` |
| L4 | `.env`（`JWT_SECRET` 已设置） | 密钥仅靠单文件、无轮换记录 | 泄露后无法审计轮换 | 在 `docs/security-governance.md` 增加轮换步骤与责任人 |

---

## 7. 改进建议（按优先级与成本）

### 阶段一：让门禁恢复可信（1–3 天，低成本，先做）

1. **修绿 lint**：`ruff check src scripts --fix` 处理 103 条可自动修；剩余 E402（172 条）按目录治理——重点是 `scripts/` 的 `sys.path.insert` 模式，改为在文件头一次性设置或在 `conftest`/包入口统一处理。
2. **大文件门禁二选一**：要么 `python scripts/lint/big_file_gate.py --snapshot` 更新基线并写明“基线更新理由”，要么在 `scripts/lint/big_file_whitelist.txt` 逐条豁免；**不要**让 CI 长期红着。
3. **接入已有增量门禁**：`scripts/lint/check_no_new_broad_except.py` 已在仓库但未在 CI，加入 `ci-cd.yml`，阻止 `except Exception` 与 `print` 继续增长。
4. **CI 分支策略**：把 `pull_request` 的 `branches: [main]` 改为对所有目标分支生效（或至少覆盖 `fix/*`），否则门禁只保护一条线。

### 阶段二：消除可量化的性能浪费（约 1 周，中成本）

5. **特征工程单例化 + 指纹缓存**：[engineer.py L2417](file:///F:/PL5/src/core/features/engineer.py#L2417) 已有 `cache_key`，把缓存从实例提升为进程级（或在磁盘 `models/feature_cache/{fp}.parquet` 持久化），并在 `auto_scheduler_v8.py` 的 8 处 `FeatureEngineer()` 改为共享实例。验收：单周期 FE 调用次数从 51 降到 ≤5，`@track_performance` 日志对比。
6. **复用数据帧**：`analyze_and_send` 与 `task_send_report` 接收上游 DataFrame/版本号，不再 `update_data()`；collector 缓存改为“数据版本键”，见 [collector.py L643-L647](file:///F:/PL5/src/core/data/collector.py#L643-L647)。
7. **向量化两个热点函数**：[engineer.py L108-L140](file:///F:/PL5/src/core/features/engineer.py#L108-L140)，用闭式 rolling 公式替换 Python 循环，并加微基准。

### 阶段三：拆分巨型结构（2–3 周，较高成本，分批）

8. **调度器拆分（只搬不改）**：先按“任务处理器”切出 `src/app/scheduler/tasks/`，`auto_scheduler_v8` 保留注册、依赖、执行三件事；每搬一个任务补一个“输入契约 + 依赖门控”的单元测试。优先搬 `task_final_prediction`（642 行）与 `task_train`（537 行）。
9. **报告函数拆分**：`analyze_and_send` 按“取数/推理/渲染/发送”四段拆函数，HTML 外置模板；`generate_html_report`（375 行）同步模板化。
10. **状态与配置解耦**：把 `last_completed_period`、`skip_recovery` 等运行态字段迁出 `config/*.json`，配置只读并加启动哈希校验；同步更新 `state_registry.yaml`。

### 阶段四：治理与部署收口（持续）

11. **部署二选一**：修 Docker（入口/健康检查/必需配置）或删除并标注；在此之前不要把 Docker 写进“生产部署”路径。
12. **依赖单源**：以 `requirements-lock.txt` 为准，删除 `config/requirements.txt` 中的未使用重型包；补 `[project]` 元数据。
13. **文档自动生成**：任务清单、状态清单从代码/`state_registry.yaml` 生成，CI 校验 README/ARCHITECTURE 中的数字。
14. **产物保留策略**：`logs/`、`results/`、`data/archive/` 加周期清理与压缩。

---

## 8. 保留的不确定项（待验证）

| 项 | 为什么无法确认 | 验证方式 |
|---|---|---|
| 真实测试覆盖率是否 ≥80% | 未运行 pytest；仓库 `.coverage` 只覆盖 2 个文件 | `pytest --cov=src --cov-report=term-missing`（会写测试日志/缓存） |
| 单周期真实耗时与 FE 占比 | 1,444s/18.6% 来自代码内注释，非本次实测 | 用 `logs/` 中 `@track_performance` 输出或 `scripts/benchmark/decision_latency.py` 实测 |
| FeatureCacheManager 的实际命中率 | 仅静态确认“每个任务新建实例”，未观测运行时 | 在 `cache.get` 命中/未命中处加计数并跑一个周期 |
| 从非根 cwd 启动时的日志落点 | 静态确认 `Path("logs")` 相对路径；实际计划任务的 WorkDir 未知 | 在 `C:\` 下执行 `python F:\PL5\main.py status`，检查 `C:\logs` |
| Docker 镜像构建/启动结果 | 未执行 `docker build`；`curl` 缺失为静态推断 | `docker build` + `docker run`，观察健康状态 |
| `logs/` 内是否有未处理的高频错误 | 1.2GB、1,297 文件未逐份分析 | 抽样 grep `ERROR|Traceback|BLOCKED` |
| `data/users.db` 的账号安全 | 未读取表结构与哈希算法 | 只读打开 SQLite 检查 schema 与哈希前缀 |
| `scripts/` 301 个脚本的实际使用率 | 仅模式扫描，未逐文件确认入口 | 结合 Git 近期提交与计划任务清单交叉核对 |
| `src/ai` 是否真的零生产引用 | README 声明零引用，但测试有 20 处引用、Docker 入口直接运行它；动态导入未全查 | 运行时 `sys.modules` 快照 + 全仓字符串搜索 |

---

## 附录 A：复现命令（全部只读）

```powershell
# 规模统计（AST + 文本行数）
# 临时脚本见 %TEMP%\pl5_audit.py，输出 %TEMP%\pl5_audit.json
python %TEMP%\pl5_audit.py

# Ruff 门禁
python -m ruff check src scripts --statistics

# 大文件门禁
python scripts/lint/big_file_gate.py --check

# 覆盖率产物范围（只读 SQLite）
python -c "import sqlite3;c=sqlite3.connect(r'file:F:/PL5/.coverage?mode=ro',uri=True);print(c.execute('select distinct file_id from line_bits').fetchone())"

# 密钥是否入库
git ls-files | Select-String -Pattern '\.env|secret|email_config'
git check-ignore -v .env config/email_config.json config/.jwt_secret config/.secrets_salt
```

## 附录 B：关键规模与阈值对照

| 指标 | 当前值 | 参考阈值/基线 |
|---|---|---|
| 最大文件 | `auto_scheduler_v8.py` 9,923 行 | 门禁基线 6,927（已超 +2,996） |
| 最大函数 | `analyze_and_send` 1,260 行 | 无门禁；建议 ≤200 行 |
| `except Exception` | 1,244 处（`src/`） | 无门禁；建议新增代码零增长 |
| `print` | 216 处（`src/`） | 无门禁 |
| Ruff 错误 | 341 条 | CI 要求 0 |
| 测试函数 | 2,623 个 / 231 文件 | — |
| 已知覆盖率产物 | 2 个文件 | CI 要求 80% |
| 日志目录 | 1,199.6MB / 1,297 文件 | 无保留策略 |
| `models/` | 135.4MB | 无保留策略 |

---

**报告结论**：该项目已经具备“可运行、可观测、可审计”的骨架，文档和治理清单是显著优势；当前最紧迫的不是新增能力，而是**修复已失效的质量门禁（B1/B2）**、**把 Docker 从生产叙事中摘除或修好（B3）**、**消除特征工程的重复计算（H3）**，再分批拆分 `auto_scheduler_v8` 与 `analyze_and_send`。完成前三项即可在没有大重构的前提下，显著降低变更风险与周期成本。
