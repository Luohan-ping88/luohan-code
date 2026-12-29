# PL5 代码结构与质量梳理 · 2026-12-29

> 范围：入口 `main.py`、主链 `src/app/auto_scheduler_v8.py`（含 `_scheduler_task_handlers.py`、
> `_task_graph.py`、`tasks/`）、`src/core`（data/features/models/evaluation/email）、
> `config/`、`monitor/`。
> 明确排除：`src/ai/`、`_archive/`、`results/`、`tmp/`、`workflows/`、根目录带日期的 SDD/审查文档。
> 方法：AST 扫描 + 人工阅读关键路径 + 本轮实测（7823 期真实数据一次训练/预测）。

---

## 一、量化基线

| 指标 | 数值 | 说明 |
|---|---|---|
| `src/app/auto_scheduler_v8.py` | 6 723 行 / 108 函数 | 16 个函数 ≥120 行；`run_full_pipeline` 单函数 **467 行** |
| `src/app/_scheduler_task_handlers.py` | 1 920 行 / 16 函数 | 7 个 ≥120 行 |
| `src/core/models/enhanced_predictor.py` | 4 709 行 / 55 函数 | `predict` **1 251 行**、`fit` 457 行 |
| `src/core/features/engineer.py` | 2 276 行 | `extract_all_features` **548 行** |
| `src/` 中 `except Exception` | **1 318** 处 | 其中 49 处带 `[silent-except]` 留痕标记 |
| 裸 `except:` | 2 处 | |
| 测试文件 | 361 个 | 但缺少文档化的「快速子集」命令 |
| 主链步数 | 16 步 | 评估目标 45 分钟；深度策略优化历史曾 9.6 小时 |

---

## 二、问题清单（问题 → 影响 → 建议 → 优先级）

### P0-1 手动入口与生产链的「特征选择双真源」
- **问题**：`main.py:169` / `main.py:232` 调 `extract_all_features(..., select_top=None)`，
  而生产 `src/app/tasks/training.py:83` 用 `select_top=171 + RFE + honor_contract=True`。
  本轮实测：手动入口产出 **1669–1691 列**，生产契约是 **171 列**。且旧实现的列集包含
  `date`（字符串），直接触发 `ValueError: could not convert string to float: '2004-11-14'`
  ——本轮 `python main.py train` 的真实失败原因。
- **影响**：手动入口要么崩溃，要么产出与生产契约不一致的模型；若绕过守卫会覆盖生产模型。
- **建议**：抽 `resolve_training_frame(df)`（返回 feats/cols/meta）供 `main.py` 与
  `task_train` 共用；`select_top` 只从 `best_feature_config.json` 或契约快照读取。
- **本轮处置**：已修 `date` 泄漏（`main.py:101/252/261`），并加单测
  `tests/unit/test_offline_mode_20261229.py::test_resolve_contract_feature_cols_excludes_date`。
  双真源合并仍留待下轮（未做，避免一次性改动过大）。
- **优先级**：**P0**

### P0-2 契约快照缺失时守卫静默失效
- **问题**：`main.py:_save_models_guarded` 以 `latest.json.feature_count` 为期望值；云端副本
  `models/feature_versions/` 只有空的 `history.json`，`expect=0` ⇒ 守卫直接放行 1669 列模型。
- **影响**：云端与生产模型不可互换；契约守卫在最需要时（无快照）最弱。
- **建议**：`expect==0` 且 `best_feature_config.select_top>0` 时改为 **fail-loud**
  （需显式 `--allow-no-contract`）；或从 `best_feature_config` 生成最小契约。
- **优先级**：**P0**（需产品决策，未擅自改）

### P1-1 调度器上帝类与超长函数
- **问题**：`auto_scheduler_v8.py` 6 723 行、`run_full_pipeline` 467 行，混合了锁、续跑、
  依赖门控、任务槽位、异常分类、状态落盘、指标上报 7 类职责。
- **影响**：改动一处需读 400+ 行上下文；历史事故（回调链重复执行、幽灵 pending）都源于此。
- **建议**：已见正确方向（`_task_graph.py` 单一真源、`tasks/*` 薄壳化），继续把
  `run_full_pipeline` 拆为 `RunLock` / `TaskRunner` / `StatusWriter` 三个可单测单元。
- **优先级**：**P1**

### P1-2 异常吞没面过大
- **问题**：`src/` 中 1 318 处 `except Exception`，49 处 `[silent-except]` 留痕；部分分支
  `return True`（如 `task_self_evolve` 设计为「永不阻断」）。
- **影响**：失败被降级为 INFO/WARNING，日循环显示「20/20 成功」而实际空转（历史 O-41 事故）。
- **建议**：统一 `degrade(task, exc)` 助手：写结构化 `degraded` 状态 + 计数器 + 退出码影响；
  禁止新增无留痕 `except Exception`（ruff 自定义规则或 CI grep 门）。
- **优先级**：**P1**

### P1-3 配置多源与重复加载
- **问题**：`config/config.json`、`scheduler_config_v8.json`、`workflow_config.json`、
  `model_config.yaml` 键空间重叠；`auto_scheduler_v8.py` 内 27 处 `json.load/yaml.safe_load`，
  各自带默认值分支（`_use_default_config` 等）。
- **影响**：默认值与磁盘值漂移（同值字面量曾在 4 处手抄，2026-11-14 才统一）；
  排障时无法确定「实际生效值」。
- **建议**：单一 `config_loader` + JSON Schema 校验 + 生效快照（已有
  `logs/effective_config.json`，应升级为唯一读入口）。
- **优先级**：**P1**

### P1-4 单步无超时、重任务阻塞交付
- **问题**：`run_full_pipeline` 对任务槽位等待 6 小时（`_task_slot_wait(timeout_sec=21600)`），
  无单任务执行超时；`deep_strategy_optimization` 在历史中达 9.63 小时。
- **影响**：任一步骤挂起即整周期不交付；「先交付后观测」的排序约束靠注释而非机制保证。
- **建议**：为每类任务配置 `timeout_sec` 与 `on_timeout=SKIP_AND_MARK_DEGRADED`；
  把 `send_report` 的依赖缩短到 `final_prediction`（已部分如此），并用契约测试锁定。
- **优先级**：**P1**

### P1-5 超长函数导致分支不可测
- **问题**：`EnhancedPL5Predictor.predict` 1 251 行、`fit` 457 行、
  `FeatureEngineer.extract_all_features` 548 行。
- **影响**：融合/校准/退化守卫等 10+ 个分支无法独立单测；改一处回归面巨大。
- **建议**：按「模型推理 → 校准 → 权重 → 融合 → 后处理」拆为 5 个纯函数，输入输出用
  dataclass 固定；优先拆 `predict`（它是最热路径，也是本轮 OOS 评估的瓶颈）。
- **优先级**：**P1**

### P2-1 采集落盘非原子
- **问题**：`collector.update_data` 直接 `to_csv(processed_file)`，无 tmp+rename；
  `data/raw/pl5_history.txt` 末行无换行（实测 7793 行、最后一条无 `\n`）。
- **影响**：进程被杀时留下截断 CSV；下游 `load_processed_data` 可能读到半行。
- **建议**：写临时文件后 `os.replace`；解析时容忍末行无换行（当前已容忍，但应加测试）。
- **优先级**：**P2**

### P2-2 无网络环境下无显式降级开关
- **问题**：本轮前无 `PL5_OFFLINE`；无网时每个任务都要 3 次重试 + 退避，错误信息误导。
- **本轮处置**：已实现 `PL5_OFFLINE=1`（`collector.py:_offline_mode`），跳过网络、
  来源标注 `local_offline`、`is_fresh_data_for_cycle` 接受离线来源；含 8 个单测。
- **优先级**：**P2（已完成）**

### P2-3 测试套件无「快速子集」口径
- **问题**：361 个测试文件，e2e/performance 与单元混跑；无文档化的分钟级冒烟命令。
- **建议**：在 `pytest.ini` 固化 `smoke` marker（`-m "unit and not slow"`），CI 与本地同口径。
- **优先级**：**P2**

### P3-1 仓库噪音
- **问题**：`scripts/` 下大量 `_` 前缀一次性脚本；根目录 12 份 SDD/审查文档；`data/users.db`
  归档层 SQLite 仍在仓库内。
- **建议**：一次性脚本迁 `scripts/_legacy/`，根目录文档迁 `docs/archive/`。
- **优先级**：**P3**

---

## 三、本轮已实施改动（落地轨道）

| 编号 | 改动 | 文件 | 证据 |
|---|---|---|---|
| L1 | 手动入口剔除 `date` 非数值列（训练/预测三处） | `main.py` | 单测 `test_resolve_contract_feature_cols_excludes_date`；`main.py train` 不再报 float 转换错 |
| L2 | 离线模式 `PL5_OFFLINE`，来源标注 `local_offline`，新鲜度判据兼容 | `src/core/data/collector.py` | 单测 8 项全过；O-8 生产零写入哨兵 0 硬失败 |
| L3 | 日循环核心六段执行器（采集→特征→训练→样本外→预测→报告） | `scripts/run_daily_core.py` | 本轮真实执行，产物见 `results/daily_run_*.json` 与运行报告 |
| L4 | 探索轨道产出（命题/实验/路线图/原型） | `deliverables/radical_20261229/` | 4 组可复现实验 JSON + 命题数值核对 |

**轨道说明**：L1–L3 属**落地轨道**，已过门控（单测 + O-8 零写入 + 真实运行）；
L4 属**探索轨道**（独立分支 `research/radical-20261229` 的产出目录，不受门控约束，
负结果照常归档）。
