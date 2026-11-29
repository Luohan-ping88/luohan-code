# PL5 排列五机器学习预测系统 — 全面重构与优化 SDD Spec

> **文档版本**: v1.0  
> **产出日期**: 2026-09-06  
> **状态**: 待评审  
> **基线版本**: git tag `baseline-2026-08-25` (commit `ce53576`)

---

## 1. 项目/功能概述

### 1.1 功能名称

PL5 系统全面重构与优化（PL5 System-Wide Refactoring & Optimization）

### 1.2 一句话目标

对 PL5 排列五机器学习预测系统进行全面解析与重构，消除阻断性 BUG、清理技术债务、加固安全防护、统一架构实现，将系统健康评分从 0/100 提升至可部署水平，同时不改变现有 6 模型融合预测核心业务逻辑。

### 1.3 业务背景

PL5 是一个排列五彩票号码预测系统，基于 6 模型融合（Stacking + HMM + Copula + BSTS + Mamba + iTransformer），通过 16 步日循环流水线完成「数据采集 → 特征工程 → 模型训练 → 融合预测 → 邮件推送 → 闭环反馈」全链路自动化。

**当前系统状态**（截至 2026-08-31 审计基线）：

| 维度 | 当前状态 | 目标状态 |
|------|----------|----------|
| 健康评分 | 0/100（3 fail / 3 warn / 3 pass） | ≥ 80/100 |
| 阻断性 BUG | 4 项（T-01~T-04） | 0 项 |
| 问题总量 | 831 项（P0:401 / P1:98 / P2:311 / P3:21） | P0 = 0，P1 ≤ 10 |
| Ruff Lint | 388 个（F401:266 / F841:60 / F541:55 / F811:5） | 0 个 |
| 测试通过率 | 0 passed / 13 文件全 error | ≥ 90% |
| 安全风险 | 26 个（pickle:21 / 不安全load:2 / 不安全下载:2 / SQL注入:1 / 无超时:1） | High 级 = 0 |
| 宽泛异常捕获 | ~963 处 `except Exception` | 增量为零，存量渐进清理 ≤ 300 |

**核心矛盾**：系统业务逻辑设计严谨（四重门验证、walk-forward 边缘检测、i.i.d. 基线对照），但工程质量严重落后——阻断性 BUG 导致修复脚本无法运行，388 个 Lint 问题导致 CI 持续失败，明文授权码暴露在配置文件中，~963 处宽泛异常吞噬了错误可观测性。

---

## 2. 功能范围 In-Scope / Out-of-Scope

### 2.1 ✅ In-Scope — 本次需要实现的功能清单

#### P0 阻断级修复（必须最先完成）

| 编号 | 修复项 | 涉及文件 | 问题来源 |
|------|--------|----------|----------|
| F-01 | 修复 `train_test_split` 注入顺序错误导致 NameError | `src/core/models/enhanced_predictor.py` | T-01 |
| F-02 | 修复正则反向引用错误导致策略1永不匹配 | 修复脚本中策略匹配正则 | T-02 |
| F-03 | 修复 `ModelFileLock` 为空操作，实现真正的文件锁 | `src/core/models/` 下文件锁实现 | T-03 |
| F-04 | 移除多脚本兜底策略导致假修复验证通过 | 修复脚本验证逻辑 | T-04 |

#### P0 Lint 清理（快速改善路径）

| 编号 | 修复项 | 方法 | 预期减少 |
|------|--------|------|----------|
| L-01 | 清理 266 个 F401 未使用导入 | `ruff check --fix src/` 自动清理 | P0 -266 |
| L-02 | 清理 60 个 F841 未使用变量 | 逐文件审查删除或加 `_` 前缀 | P0 -60 |
| L-03 | 修复 55 个 F541 f-string 无占位符 | 转为普通字符串 | P0 -55 |
| L-04 | 修复 5 个 F811 重定义 | 删除重复定义 | P0 -5 |

#### P0 测试修复

| 编号 | 修复项 | 涉及文件 |
|------|--------|----------|
| T-05 | 修复 `tests/conftest.py` 夹具导入错误 | `tests/conftest.py` |
| T-06 | 修复 13 个测试文件的导入/语法/夹具错误 | `tests/unit/*.py` |
| T-07 | 确保 `pytest` 全量运行无 error | 全部测试文件 |

#### P1 安全加固

| 编号 | 修复项 | 涉及文件 | 安全编号 |
|------|--------|----------|----------|
| S-01 | pickle 序列化改为 joblib + RestrictedUnpickler 白名单扩展 | `models/*.pkl` 生成路径 | B301 ×21 |
| S-02 | PyTorch `torch.load` 改为 `weights_only=True` | `src/core/rl/` 下加载逻辑 | B614 ×2 |
| S-03 | HuggingFace 下载改为本地缓存 + 校验 | `src/ai/models/` | B615 ×2 |
| S-04 | SQL 查询参数化，消除字符串拼接 | `src/core/knowledge_graph.py` | B608 ×1 |
| S-05 | 所有 `requests.get()` 添加超时参数 | `src/core/data/collector.py` 等 | B113 ×1 |
| S-06 | 配置文件中的 QQ 邮箱授权码迁移至 `.env` 环境变量 | `config/email_config.json`、`config/model_config.yaml` | 凭据暴露 |

#### P1 代码质量

| 编号 | 修复项 | 涉及文件 |
|------|--------|----------|
| Q-01 | 消除 LSTM 特征训练集预测泄漏（`fit` 用训练数据做特征工程） | `src/core/features/engineer.py` |
| Q-02 | 统一原子写入实现到 `src/core/utils/atomic_io.py`，删除 3 处副本 | `auto_scheduler_v8.py`、`continuous_review.py`、`strategy_evaluator.py` |
| Q-03 | 清理废弃代码：`pl5_intelligent_system.py` 移除或标记不可达 | `pl5_intelligent_system.py` |
| Q-04 | 清理 RL 实验性死代码或添加明确门控文档 | `src/core/rl/` |
| Q-05 | 清理 `auto_scheduler_v8.py` 废弃 `run()` 方法 | `src/app/auto_scheduler_v8.py` |
| Q-06 | 宽泛异常捕获渐进式改造（新增为零，存量分批消化） | 全局 `except Exception` |

#### P2 架构优化

| 编号 | 优化项 | 涉及范围 |
|------|--------|----------|
| A-01 | 跨工作区进程隔离方案加固（进程身份校验 + 文件指纹自检） | `pl5_daily.py`、`monitor/pl5_guard.py`、`pl5_launcher.py` |
| A-02 | 内存安全并行度策略统一化（消除散落的 `build_safe_env()` 副本） | 全局并行度控制 |
| A-03 | C++ 核心编译状态检测与自动回退日志增强 | `cpp_core/pl5_core.py` |
| A-04 | 配置管理统一化：消除 `config.json` 与 `model_config.yaml` 中重复配置项 | `config/` 全部 |

#### P2 可维护性

| 编号 | 优化项 | 涉及范围 |
|------|--------|----------|
| M-01 | 关键模块添加类型标注（`engineer.py`、`enhanced_predictor.py`、`auto_scheduler_v8.py`） | 核心模块 |
| M-02 | 每日检查报告 `scripts/daily_check.py` 集成 P0 清零验证 | `scripts/daily_check.py` |
| M-03 | 生成系统架构文档（模块依赖图 + 数据流图） | `docs/` |

### 2.2 ❌ Out-of-Scope — 明确列出本次不实现的内容

| 编号 | 排除项 | 排除理由 |
|------|--------|----------|
| X-01 | 新增预测模型（如 Transformer 替代、新增基学习器） | 本次聚焦质量修复，不改业务逻辑 |
| X-02 | 修改 6 模型融合权重或融合策略 | 融合逻辑经四重门验证，改动需独立科研流程 |
| X-03 | 更换数据源（17500.cn → 其他源） | 数据采集逻辑正常，不在优化范围 |
| X-04 | 前端仪表盘重构或新建 | 前端非核心路径，暂无明确需求 |
| X-05 | AI API 服务（`src/ai/`）功能扩展或重构 | API 服务为附属系统，不影响核心预测链路 |
| X-06 | Docker/CI-CD 流水线改造 | CI 配置已存在且可用，本次只确保本地通过 |
| X-07 | 数据库迁移（SQLite → PostgreSQL 等） | 知识图谱 SQLite 满足当前需求 |
| X-08 | 深度模型（Mamba/iTransformer）的推理确定性修复 | 已有 `DEEP_MODEL_CODE_VERSION` 指纹机制，旧 pkl 需强制重建属于运维操作而非代码修改 |
| X-09 | 知识图谱（`knowledge_graph.py`）Schema 变更 | 属性图结构稳定，不改 |
| X-10 | 新增 Feature Flag 系统或配置中心 | 当前配置管理足够，过度设计 |
| X-11 | 性能基准测试自动化 | 属于后续迭代 |
| X-12 | 将 `pl5_daily.py` 隐身启动机制完全移除 | 跨工作区进程扫描器仍存在，移除会导致进程被杀；仅在 A-01 中加固 |

---

## 3. 需求与行为规约

### 3.1 主流程

系统优化主流程按优先级串行推进，每个阶段完成后执行每日检查验证：

```
Phase 1: 阻断级修复
  │
  ├─ Step 1.1  修复 T-01: train_test_split 顺序错误
  │            → enhanced_predictor.py 中 fit_position_models() 的数据分割逻辑
  │            → 确保 fit 在 transform 之前，消除信息泄漏
  │
  ├─ Step 1.2  修复 T-02: 正则反向引用错误
  │            → 修正策略匹配正则的命名/编号反向引用语法
  │            → 确保策略1可正常匹配
  │
  ├─ Step 1.3  修复 T-03: ModelFileLock 空操作
  │            → 实现基于 OS 文件锁的互斥机制
  │            → Windows 用 msvcrt.locking，POSIX 用 fcntl.flock
  │
  ├─ Step 1.4  修复 T-04: 假修复验证通过
  │            → 移除兜底/降级策略中的"验证通过"短路
  │            → 确保验证步骤严格执行
  │
  └─ Gate 1   验证: daily_check.py 执行，确认 4 项 BUG 不再复现
               ──────────────────────────────────────
Phase 2: Lint 清理
  │
  ├─ Step 2.1  执行 `ruff check --fix src/ scripts/ tests/`
  │            → 自动清理 F401（266 个未使用导入）
  │
  ├─ Step 2.2  逐文件审查 F841（60 个未使用变量）
  │            → 删除无用变量或加 `_` 前缀
  │
  ├─ Step 2.3  修复 F541（55 个 f-string 无占位符）
  │            → 转为普通字符串
  │
  ├─ Step 2.4  修复 F811（5 个重定义）
  │            → 删除重复定义
  │
  └─ Gate 2   验证: `ruff check src/ scripts/ tests/` 返回 0 问题
               ──────────────────────────────────────
Phase 3: 测试修复
  │
  ├─ Step 3.1  修复 conftest.py 夹具导入错误
  │            → 确保 mock 数据生成器、Predictor mock 等夹具可正常导入
  │
  ├─ Step 3.2  逐文件修复 13 个测试文件的 error
  │            → 修复导入路径（src 模块名变更后的同步）
  │            → 修复 API 签名变更后的调用
  │            → 修复夹具作用域问题
  │
  └─ Gate 3   验证: `pytest tests/ -v` 无 error，pass ≥ 90%
               ──────────────────────────────────────
Phase 4: 安全加固
  │
  ├─ Step 4.1  pickle → joblib + RestrictedUnpickler 白名单扩展
  │            → 审查所有 pickle.load/pickle.dump 调用点
  │            → 改用 joblib.load/joblib.dump（已内置 RestrictedUnpickler）
  │            → 扩展白名单类列表
  │
  ├─ Step 4.2  torch.load → weights_only=True
  │            → src/core/rl/ 下所有模型加载
  │
  ├─ Step 4.3  HuggingFace 下载 → 本地缓存 + 校验
  │            → 预下载模型到本地，加载时校验哈希
  │
  ├─ Step 4.4  SQL 参数化查询
  │            → knowledge_graph.py 中所有 execute() 调用改为参数化
  │
  ├─ Step 4.5  HTTP 请求添加超时
  │            → 所有 requests.get/post 添加 timeout 参数
  │
  ├─ Step 4.6  配置敏感信息迁移
  │            → email_config.json 中 auth_code → 环境变量 PL5_EMAIL_AUTH_CODE
  │            → model_config.yaml 中 auth_code → 环境变量
  │            → 添加 .env.example 示例
  │
  └─ Gate 4   验证: `bandit -r src/ -c .bandit.yaml` High 级 = 0
               ──────────────────────────────────────
Phase 5: 架构优化与代码质量
  │
  ├─ Step 5.1  统一原子写入到 atomic_io.py
  │            → 删除 auto_scheduler_v8.py 中 _atomic_write_json() 副本
  │            → 删除 continuous_review.py 中 _atomic_write_json() 副本
  │            → 删除 strategy_evaluator.py 中 _atomic_write_json() 副本
  │            → 全部改为 from src.core.utils.atomic_io import atomic_write_json
  │
  ├─ Step 5.2  LSTM 特征泄漏修复
  │            → engineer.py 中 fit/transform 分离
  │            → 确保特征选择不在训练集上做 fit
  │
  ├─ Step 5.3  废弃代码清理
  │            → pl5_intelligent_system.py 标记不可达或移除
  │            → auto_scheduler_v8.py run() 方法移除
  │            → RL 死代码添加门控文档或移除
  │
  ├─ Step 5.4  宽泛异常渐进改造
  │            → 新增 except Exception 必须有 CI 门禁（已有 check_no_new_broad_except.py）
  │            → 存量分批改为具体异常类型或添加明确处理逻辑
  │
  └─ Gate 5   验证: daily_check.py 全量执行，确认 P0=0、P1≤10
               ──────────────────────────────────────
Phase 6: 验收与文档
  │
  ├─ Step 6.1  全量 daily_check.py 执行
  ├─ Step 6.2  生成最终健康评分报告
  └─ Step 6.3  产出架构文档 + 接口文档
```

### 3.2 分支场景 / 异常边界场景

#### 3.2.1 修复过程中引入新问题

| 场景 | 触发条件 | 处理方式 |
|------|----------|----------|
| Lint 修复导致导入缺失 | `ruff --fix` 删除的导入被其他模块隐式依赖 | 运行 `pytest` + `python main.py status` 验证；缺失导入立即恢复并标记 `# noqa: F401` |
| 测试修复暴露真实 BUG | 修复导入后测试逻辑断言失败 | 记录为新 BUG，加入待跟踪列表；不在本轮修复（防止范围蔓延） |
| 安全加固导致功能不可用 | RestrictedUnpickler 白名单遗漏了必要的类 | 扩展白名单，记录该类的安全评估理由 |
| 原子写入统一后行为不一致 | `atomic_io.py` 的实现与原副本有细微差异 | 对比三处副本的实现差异，取最严格的实现作为统一版本 |

#### 3.2.2 依赖异常

| 场景 | 触发条件 | 处理方式 |
|------|----------|----------|
| 可选依赖缺失 | xgboost/torch/openai/copulae 未安装 | 保持现有受保护导入（`try/except ImportError`），不改逻辑 |
| C++ 核心未编译 | `cpp_core/pl5_core.py` 的 `import` 失败 | 保持现有回退机制，增加日志告警 |
| 数据源不可达 | 17500.cn 返回 403/超时 | 不影响优化工作；确认 collector.py 的重试逻辑正常 |

#### 3.2.3 重复请求 / 并发修复冲突

| 场景 | 触发条件 | 处理方式 |
|------|----------|----------|
| 多 Agent 并行修改同一文件 | Task 拆解时多个 Task 涉及同一文件 | 通过目标文件清单预检，确保无文件级冲突；有冲突时串行执行 |
| Git 基线被意外修改 | 工作区在修复期间有其他人提交 | 每次修复前 `git status` 检查工作区干净；不干净时暂停 |
| 修复脚本重复执行 | 同一修复脚本被多次运行 | 修复脚本须幂等（可重复执行不报错） |

#### 3.2.4 空输入 / 非法参数

| 场景 | 触发条件 | 处理方式 |
|------|----------|----------|
| daily_check.py 无目标目录 | 工作区为空 | 脚本已有目录存在性检查，返回明确错误 |
| ruff 无匹配文件 | `src/` 不存在 | ruff 返回 exit code 0，daily_check 记录为 skip |
| bandit 扫描路径无效 | `src/` 被删除或重命名 | bandit 返回错误，daily_check 记录为 fail |

### 3.3 输入定义

本 Spec 的"输入"为 PL5 代码库当前状态，以下为关键输入字段定义：

| 字段 | 类型 | 必填 | 说明 | 示例值 |
|------|------|------|------|--------|
| `codebase_path` | `str` | 是 | 代码库根路径 | `F:\PL5` |
| `git_baseline` | `str` | 是 | Git 基线 tag | `baseline-2026-08-25` |
| `src_dir` | `str` | 是 | 核心源码目录 | `F:\PL5\src` |
| `tests_dir` | `str` | 是 | 测试目录 | `F:\PL5\tests` |
| `scripts_dir` | `str` | 是 | 脚本目录 | `F:\PL5\scripts` |
| `config_dir` | `str` | 是 | 配置目录 | `F:\PL5\config` |
| `models_dir` | `str` | 是 | 模型存储目录 | `F:\PL5\models` |
| `data_dir` | `str` | 是 | 数据目录 | `F:\PL5\data` |
| `python_executable` | `str` | 是 | Python 解释器路径 | `F:\PL5\venv\Scripts\python.exe` |
| `daily_check_script` | `str` | 是 | 每日检查脚本路径 | `F:\PL5\scripts\daily_check.py` |
| `ruff_config` | `str` | 否 | Ruff 配置（pyproject.toml 中已有） | - |
| `bandit_config` | `str` | 否 | Bandit 配置 | `F:\PL5\.bandit.yaml` |
| `pytest_config` | `str` | 否 | Pytest 配置 | `F:\PL5\pytest.ini` |
| `env_file` | `str` | 否 | 环境变量文件（安全加固后新增） | `F:\PL5\.env` |

### 3.4 输出定义

#### 3.4.1 修复后的代码库

修复完成后，代码库应满足以下结构约束（不新增/删除顶层目录）：

```
F:\PL5/
├── src/                    # 核心源码（修改后，无 F401/F841/F541/F811）
├── tests/                  # 测试代码（修复后，pytest pass ≥ 90%）
├── scripts/                # 脚本工具（daily_check.py 集成 P0 验证）
├── config/                 # 配置文件（敏感信息迁移至 .env）
├── monitor/               # 监控模块（进程隔离加固）
├── cpp_core/               # C++ 核心（回退日志增强）
├── docs/                   # 文档（新增架构文档）
│   └── architecture.md     # 【新增】系统架构文档
├── .env.example            # 【新增】环境变量示例
├── .env                    # 【新增】实际环境变量（不入 git）
└── ...                     # 其他目录不变
```

#### 3.4.2 验收报告结构

每个 Phase 完成后产出验收报告（JSON 格式），字段定义如下：

```json
{
  "phase": "Phase 1: 阻断级修复",
  "completed_at": "2026-09-06T12:00:00+08:00",
  "git_commit": "abc1234",
  "fixes_applied": [
    {
      "id": "F-01",
      "description": "修复 train_test_split 顺序错误",
      "files_modified": ["src/core/models/enhanced_predictor.py"],
      "lines_changed": 42,
      "verification": "pytest tests/unit/test_predictor.py -v --tb=short"
    }
  ],
  "gate_result": {
    "daily_check_score": 25,
    "p0_count": 397,
    "p1_count": 98,
    "p2_count": 311,
    "p3_count": 21,
    "health_items": {
      "git_health": "pass",
      "ruff_lint": "fail",
      "black_format": "warn",
      "pytest": "fail",
      "bandit": "warn",
      "credential_scan": "pass",
      "ast_bug_patterns": "pass",
      "import_health": "pass",
      "dependency_consistency": "pass"
    }
  },
  "regression_notes": "无新引入问题"
}
```

#### 3.4.3 最终健康评分报告

全部 Phase 完成后，最终输出报告字段：

| 字段 | 类型 | 说明 | 目标值 |
|------|------|------|--------|
| `health_score` | `int` | 综合健康评分（0-100） | ≥ 80 |
| `p0_count` | `int` | P0 阻断级问题数 | 0 |
| `p1_count` | `int` | P1 高优问题数 | ≤ 10 |
| `ruff_issues` | `int` | Ruff Lint 问题总数 | 0 |
| `pytest_pass_rate` | `float` | 测试通过率 | ≥ 0.90 |
| `bandit_high` | `int` | Bandit High 级问题数 | 0 |
| `broad_except_count` | `int` | 宽泛异常捕获存量 | ≤ 300 |
| `credential_exposure` | `bool` | 配置文件中是否仍有明文凭据 | false |

---

## 4. 架构 & 技术约束

### 4.1 技术栈

| 维度 | 技术选型 | 版本 | 状态 |
|------|----------|------|------|
| 编程语言 | Python | 3.12 | ✅ 已确认 |
| 数值计算 | numpy | 2.4.4 | ✅ 已确认 |
| 数据处理 | pandas | 2.3.3 | ✅ 已确认 |
| 科学计算 | scipy | 1.17.1 | ✅ 已确认 |
| 机器学习 | scikit-learn | 1.8.0 | ✅ 已确认 |
| 梯度提升 | lightgbm | 4.6.0 | ✅ 已确认 |
| 时序模型 | hmmlearn | 0.3.3 | ✅ 已确认 |
| Copula 模型 | copulae | (requirements-lock.txt) | ✅ 已确认 |
| 调度 | schedule | 1.2.2 | ✅ 已确认 |
| 系统监控 | psutil | 7.2.2 | ✅ 已确认 |
| Web 框架 | fastapi | 0.136.1 | ✅ 已确认 |
| ASGI | uvicorn | 0.45.0 | ✅ 已确认 |
| HTTP | requests | 2.33.1 | ✅ 已确认 |
| 环境配置 | python-dotenv | 1.2.2 | ✅ 已确认 |
| 模型序列化 | joblib | 1.5.3 | ✅ 已确认（替代直接 pickle） |
| 高性能核心 | C++ + pybind11 | (待用户确认编译环境) | ⚠️ 待确认 |
| 可选-梯度提升 | xgboost | (受保护导入) | ✅ 已确认 |
| 可选-深度学习 | torch | (受保护导入) | ✅ 已确认 |
| 可选-LLM | openai | (受保护导入) | ✅ 已确认 |
| 可选-向量DB | faiss-cpu / chromadb | (受保护导入) | ✅ 已确认 |
| 代码规范 | ruff | (dev) | ✅ 已确认 |
| 安全扫描 | bandit | (dev) | ✅ 已确认 |
| 测试框架 | pytest | 9.1.1 (dev) | ✅ 已确认 |

### 4.2 数据库 / 存储

| 存储类型 | 位置 | 用途 | 优化约束 |
|----------|------|------|----------|
| SQLite | `knowledge_graph/graph.db` | 知识图谱属性图（nodes/edges 表） | SQL 参数化（S-04） |
| SQLite | `data/users.db` | AI API 层用户数据库 | 不在本次范围 |
| pickle/joblib | `models/*.pkl` | 模型序列化 | 改为 joblib + RestrictedUnpickler（S-01） |
| JSON | `config/*.json`、`models/*.json`、`logs/*.json` | 配置/状态/预测结果 | 原子写入统一化（Q-02） |
| CSV | `data/processed/pl5_processed.csv` | 处理后数据 | 不变 |
| TXT | `data/raw/pl5_history.txt` | 原始开奖数据（7712 行） | 不变 |
| JSONL | `logs/research_ledger.jsonl` | 科研台账（append-only） | 不变 |

### 4.3 外部依赖

| 依赖 | 类型 | 用途 | 优化约束 |
|------|------|------|----------|
| 17500.cn | HTTP 数据源 | 排列五开奖历史 | 添加超时参数（S-05） |
| QQ SMTP | 邮件服务 | 预测报告发送 | 授权码迁移至环境变量（S-06） |
| OpenAI API | LLM 服务（可选） | AI 工具系统 | HTTPS 白名单已有，不变 |
| GitHub Actions | CI/CD | 持续集成 | 不变 |
| Codecov | 覆盖率上报 | 测试覆盖率 | 不变 |
| Docker Hub | 容器化 | 部署 | 不变 |
| Windows 任务计划 | 系统调度 | 日循环触发 | 不变 |

### 4.4 编码约束

#### 4.4.1 目录约束

- **禁止新增顶层目录**：优化工作在现有目录结构内完成
- **例外**：`docs/architecture.md` 和 `.env.example` 为本次必要新增
- **禁止移动文件**：不改变现有文件的目录位置（避免大规模导入路径修改）

#### 4.4.2 命名约束

- 保持现有命名风格（`snake_case` 函数/变量，`PascalCase` 类名）
- 修复脚本命名：`scripts/_fix_<编号>.py`（如 `_fix_T01_train_test_split.py`）
- 验证脚本命名：`scripts/_verify_<编号>.py`

#### 4.4.3 禁止项

| 禁止项 | 理由 |
|--------|------|
| 禁止新增 `except Exception` 宽泛捕获 | CI 已有门禁 `check_no_new_broad_except.py` |
| 禁止在配置文件中硬编码密钥/授权码/密码 | 安全红线 |
| 禁止使用 `pickle.load()` 直接反序列化不受信文件 | RCE 风险，须用 RestrictedUnpickler |
| 禁止 `requests.get()` 不带 `timeout` 参数 | 资源耗尽风险 |
| 禁止 SQL 字符串拼接查询 | SQL 注入风险 |
| 禁止在修复过程中修改 6 模型融合权重/策略逻辑 | Out-of-Scope |
| 禁止引入新第三方依赖 | 本次是减法不是加法 |
| 禁止跳过 daily_check.py 验证直接提交 | 每步修复必须有验证 |

#### 4.4.4 性能约束

| 约束 | 阈值 | 理由 |
|------|------|------|
| 内存峰值 | ≤ 2.0 GB（warning: 1.8 GB） | 8GB 物理内存约束 |
| 单次训练超时 | ≤ 配置值（system_config.json 中 5 阶段超时） | 现有约束不变 |
| 并行线程数 | 动态 1-4（`build_safe_env()` 已有逻辑） | 内存安全 |
| Lint 检查耗时 | ≤ 30 秒 | `ruff check src/` 全量 |
| 全量测试耗时 | ≤ 5 分钟 | `pytest tests/ -v` |

#### 4.4.5 安全约束

| 约束 | 实现 |
|------|------|
| 模型反序列化 | RestrictedUnpickler 白名单 + joblib |
| HTTP 请求超时 | 所有 `requests.*` 调用必须传 `timeout` |
| SQL 参数化 | 所有 `cursor.execute()` 使用占位符 `?` |
| 凭据管理 | `.env` + `python-dotenv`，不入 git |
| JWT 密钥 | 已有 `.jwt_secret`，不变 |
| LLM 端点 | HTTPS 白名单验证已有，不变 |

---

## 5. 已做出的关键技术决策

### 5.1 已锁定决策

| 编号 | 决策项 | 选定方案 | 理由 | 替代方案（未选） |
|------|--------|----------|------|------------------|
| D-01 | 修复策略 | 基于 git 基线 `baseline-2026-08-25` 增量修复 | 基线已建立且工作区干净，增量提交可追溯 | 全量重写（破坏性太大） |
| D-02 | 修复顺序 | P0 阻断 → P0 Lint → P0 测试 → P1 安全 → P1/P2 质量/架构 | 阻断级不修复则后续验证无法运行 | 并行全量修复（依赖未解决会冲突） |
| D-03 | Lint 自动修复 | `ruff check --fix src/` | 266 个 F401 可安全自动删除 | 手动逐个删除（效率极低） |
| D-04 | pickle 安全方案 | joblib + RestrictedUnpickler 白名单扩展 | RestrictedUnpickler 已有基础设施，joblib 兼容 pickle 格式且更安全 | 全量改用 safetensors（过度改造） |
| D-05 | 配置敏感信息迁移 | `.env` + `python-dotenv` | 项目已有 python-dotenv 依赖，零新增依赖 | HashiCorp Vault（过度设计） |
| D-06 | 原子写入统一 | `src/core/utils/atomic_io.py` 已有实现，直接采用 | 三处副本与其实现等价，取已有统一版本 | 重新设计接口（无必要） |
| D-07 | 文件锁实现 | OS 级文件锁（Windows: `msvcrt.locking`，POSIX: `fcntl.flock`） | 跨平台、进程级互斥、无需新依赖 | 数据库锁（引入新依赖） |
| D-08 | 测试修复策略 | 修复导入/语法/夹具错误，不修改测试断言逻辑 | 断言是测试的核心，修改断言等于跳过验证 | 重写测试（范围蔓延） |
| D-09 | 宽泛异常改造 | 新增为零（CI 门禁已有）+ 存量分批消化至 ≤ 300 | 963 处一次性改完风险极高，分批可控 | 一次性全改（引入回归风险） |
| D-10 | 废弃代码处理 | 标记不可达 + 添加文档说明，不物理删除 | 废弃代码可能被 `process_guardian` 作为兜底引用，物理删除需确认调用链 | 直接删除（可能破坏兜底逻辑） |

### 5.2 待决策项（需用户确认）

| 编号 | 待决策项 | 候选方案 | 影响范围 | 决策依赖 |
|------|----------|----------|----------|----------|
| P-01 | C++ 核心是否需要重新编译 | A: 重新编译并验证 / B: 保持回退到 Python | `cpp_core/`、特征计算性能 | 需确认是否有 C++ 编译环境（MSVC/g++） |
| P-02 | `pl5_intelligent_system.py` 处理方式 | A: 物理删除 / B: 保留标记不可达 / C: 移至 `backup/` | `process_guardian.py` 兜底逻辑 | 需确认 process_guardian 是否仍引用 |
| P-03 | RL 模块处理方式 | A: 物理删除全部 RL 代码 / B: 保留但添加门控文档 / C: 提取为独立分支 | `src/core/rl/`、融合逻辑 | 需确认是否有后续 RL 研究计划 |
| P-04 | 跨工作区进程扫描器是否仍存在 | A: 仍存在，维持隐身方案 / B: 已移除，可简化 | `pl5_daily.py`、`monitor/` 全部 | 需确认 `E:\pailiewu-01` 工作区状态 |
| P-05 | 修复提交粒度 | A: 每个 Task 一个 commit / B: 每个 Phase 一个 commit | Git 历史 | 需确认用户对提交粒度的偏好 |
| P-06 | 是否需要补充类型标注 | A: 全量标注 / B: 仅核心模块 / C: 不标注 | 工作量、可维护性 | 需确认用户对类型标注的优先级 |
| P-07 | 配置统一化程度 | A: 消除全部重复配置 / B: 仅消除敏感配置 / C: 不动 | `config/` 全部 | 需确认是否接受配置文件结构调整 |

---

## 6. 任务拆解

以下 Task 支持多 Agent 并行开发，按依赖关系分为 6 个 Phase。同一 Phase 内无文件冲突的 Task 可并行执行。

### Phase 1: 阻断级修复（串行，必须先完成）

#### Task 1.1: 修复 train_test_split 顺序错误（F-01）

| 维度 | 内容 |
|------|------|
| **职责** | 修复 `enhanced_predictor.py` 中 `fit_position_models()` 的 `train_test_split` 调用顺序，消除 NameError 和信息泄漏 |
| **目标文件** | `src/core/models/enhanced_predictor.py` |
| **前置依赖** | 无（第一个修复） |
| **验收** | `pytest tests/unit/test_predictor.py -v` 无 NameError；LSTM 特征 fit 在 transform 之前 |
| **预估** | 小（定位+修复约 2 小时） |

#### Task 1.2: 修复正则反向引用错误（F-02）

| 维度 | 内容 |
|------|------|
| **职责** | 修复策略匹配正则的反向引用语法，确保策略1可正常匹配 |
| **目标文件** | `scripts/` 下修复脚本中的正则表达式 |
| **前置依赖** | 无 |
| **验收** | 正则匹配测试通过；策略1不再返回空结果 |
| **预估** | 小（约 1 小时） |

#### Task 1.3: 修复 ModelFileLock 空操作（F-03）

| 维度 | 内容 |
|------|------|
| **职责** | 实现 OS 级文件锁（Windows `msvcrt.locking` / POSIX `fcntl.flock`），替代当前空操作 |
| **目标文件** | `src/core/models/` 下文件锁实现文件 |
| **前置依赖** | 无 |
| **验收** | 并发训练时文件锁生效；单进程不死锁；`pytest` 相关测试通过 |
| **预估** | 中（约 3 小时） |

#### Task 1.4: 修复假修复验证通过（F-04）

| 维度 | 内容 |
|------|------|
| **职责** | 移除修复脚本中的兜底/降级策略，确保验证步骤严格执行 |
| **目标文件** | `scripts/` 下验证脚本 |
| **前置依赖** | Task 1.1, 1.2, 1.3（先修复真实 BUG 再修验证逻辑） |
| **验收** | 验证脚本在 BUG 未修复时正确报 fail；修复后正确报 pass |
| **预估** | 小（约 1 小时） |

### Phase 2: Lint 清理（Task 2.1 先行，其余可并行）

#### Task 2.1: 自动清理 F401 未使用导入（L-01）

| 维度 | 内容 |
|------|------|
| **职责** | 执行 `ruff check --fix src/ scripts/ tests/` 自动清理 266 个 F401 |
| **目标文件** | `src/`、`scripts/`、`tests/` 全部 Python 文件 |
| **前置依赖** | Phase 1 完成 |
| **验收** | `ruff check src/ scripts/ tests/ --select F401` 返回 0 |
| **预估** | 极小（自动化，约 10 分钟） |

#### Task 2.2: 清理 F841 未使用变量（L-02）

| 维度 | 内容 |
|------|------|
| **职责** | 逐文件审查 60 个 F841，删除无用变量或加 `_` 前缀 |
| **目标文件** | `src/`、`scripts/`、`tests/` 中 F841 报告的文件 |
| **前置依赖** | Task 2.1 完成（避免 `--fix` 覆盖手动修改） |
| **验收** | `ruff check src/ scripts/ tests/ --select F841` 返回 0 |
| **预估** | 中（约 3 小时） |

#### Task 2.3: 修复 F541 f-string 无占位符（L-03）

| 维度 | 内容 |
|------|------|
| **职责** | 将 55 个无占位符的 f-string 转为普通字符串 |
| **目标文件** | `src/`、`scripts/`、`tests/` 中 F541 报告的文件 |
| **前置依赖** | Task 2.1 完成 |
| **验收** | `ruff check src/ scripts/ tests/ --select F541` 返回 0 |
| **预估** | 小（约 1 小时，可半自动化） |

#### Task 2.4: 修复 F811 重定义（L-04）

| 维度 | 内容 |
|------|------|
| **职责** | 删除 5 个重复定义 |
| **目标文件** | F811 报告的文件 |
| **前置依赖** | Task 2.1 完成 |
| **验收** | `ruff check src/ scripts/ tests/ --select F811` 返回 0 |
| **预估** | 极小（约 30 分钟） |

### Phase 3: 测试修复（依赖 Phase 2）

#### Task 3.1: 修复 conftest.py 夹具（T-05）

| 维度 | 内容 |
|------|------|
| **职责** | 修复 `tests/conftest.py` 中的导入/夹具定义错误 |
| **目标文件** | `tests/conftest.py` |
| **前置依赖** | Phase 2 完成（Lint 清理后导入路径正确） |
| **验收** | `pytest tests/conftest.py --co` 可正常收集夹具 |
| **预估** | 中（约 2 小时） |

#### Task 3.2: 修复 13 个测试文件错误（T-06）

| 维度 | 内容 |
|------|------|
| **职责** | 逐文件修复 13 个测试文件的导入/语法/夹具/API 签名错误 |
| **目标文件** | `tests/unit/*.py`（13 个文件） |
| **前置依赖** | Task 3.1 完成 |
| **验收** | `pytest tests/unit/ -v` 无 error |
| **预估** | 大（约 6-8 小时，可拆分给多 Agent 并行，每个 Agent 负责 3-4 个文件） |

#### Task 3.3: 全量测试验证（T-07）

| 维度 | 内容 |
|------|------|
| **职责** | 执行全量 `pytest tests/ -v`，确保 pass ≥ 90% |
| **目标文件** | 无修改，仅验证 |
| **前置依赖** | Task 3.2 完成 |
| **验收** | `pytest tests/ -v` pass rate ≥ 90%，无 error |
| **预估** | 小（约 1 小时） |

### Phase 4: 安全加固（Task 间无文件冲突，可并行）

#### Task 4.1: pickle → joblib + RestrictedUnpickler（S-01）

| 维度 | 内容 |
|------|------|
| **职责** | 审查所有 `pickle.load/pickle.dump` 调用点，改为 `joblib.load/joblib.dump`；扩展 RestrictedUnpickler 白名单 |
| **目标文件** | `src/core/models/enhanced_predictor.py`、`src/core/models/` 下各模型文件、`src/core/utils/` 下序列化工具 |
| **前置依赖** | Phase 3 完成（测试基线建立后才改安全逻辑） |
| **验收** | `bandit -r src/ --select B301` 返回 0；模型加载/保存功能正常 |
| **预估** | 中（约 4 小时） |

#### Task 4.2: torch.load 安全化（S-02）

| 维度 | 内容 |
|------|------|
| **职责** | `src/core/rl/` 下所有 `torch.load()` 添加 `weights_only=True` |
| **目标文件** | `src/core/rl/` 下模型加载文件 |
| **前置依赖** | 无（与 Task 4.1 无文件冲突） |
| **验收** | `bandit -r src/ --select B614` 返回 0 |
| **预估** | 小（约 1 小时） |

#### Task 4.3: HuggingFace 下载安全化（S-03）

| 维度 | 内容 |
|------|------|
| **职责** | HuggingFace 模型下载改为本地缓存 + 哈希校验 |
| **目标文件** | `src/ai/models/` 下 HF 模型加载文件 |
| **前置依赖** | 无 |
| **验收** | `bandit -r src/ --select B615` 返回 0 |
| **预估** | 中（约 2 小时） |

#### Task 4.4: SQL 参数化（S-04）

| 维度 | 内容 |
|------|------|
| **职责** | `knowledge_graph.py` 中所有 `cursor.execute()` 改为参数化查询 |
| **目标文件** | `src/core/knowledge_graph.py` |
| **前置依赖** | 无 |
| **验收** | `bandit -r src/ --select B608` 返回 0；知识图谱 CRUD 功能正常 |
| **预估** | 小（约 1 小时） |

#### Task 4.5: HTTP 请求超时（S-05）

| 维度 | 内容 |
|------|------|
| **职责** | 全局搜索 `requests.get(`、`requests.post(`，添加 `timeout` 参数 |
| **目标文件** | `src/core/data/collector.py`、`src/ai/tools/` 下 HTTP 调用文件 |
| **前置依赖** | 无 |
| **验收** | `bandit -r src/ --select B113` 返回 0 |
| **预估** | 小（约 1 小时） |

#### Task 4.6: 配置敏感信息迁移（S-06）

| 维度 | 内容 |
|------|------|
| **职责** | `email_config.json` 和 `model_config.yaml` 中的 `auth_code` 迁移至 `.env`；创建 `.env.example`；修改读取逻辑为 `os.getenv()` |
| **目标文件** | `config/email_config.json`、`config/model_config.yaml`、`src/app/email_sender.py`、`src/core/config.py`、新建 `.env.example` |
| **前置依赖** | 无 |
| **验收** | `grep -r "auth_code" config/` 不返回明文值；邮件发送功能正常 |
| **预估** | 小（约 1 小时） |

### Phase 5: 架构优化与代码质量（部分可并行）

#### Task 5.1: 统一原子写入（Q-02）

| 维度 | 内容 |
|------|------|
| **职责** | 删除 `auto_scheduler_v8.py`、`continuous_review.py`、`strategy_evaluator.py` 中的 `_atomic_write_json()` 副本，改为 `from src.core.utils.atomic_io import atomic_write_json` |
| **目标文件** | `src/app/auto_scheduler_v8.py`、`src/research/continuous_review.py`、`src/core/strategy_evaluator.py` |
| **前置依赖** | Phase 4 完成 |
| **验收** | `grep -rn "_atomic_write_json" src/` 仅出现在 `atomic_io.py` 定义处；功能正常 |
| **预估** | 小（约 1 小时） |

#### Task 5.2: LSTM 特征泄漏修复（Q-01）

| 维度 | 内容 |
|------|------|
| **职责** | `engineer.py` 中确保特征 `fit` 在 `transform` 之前，不在训练集上做 `fit` |
| **目标文件** | `src/core/features/engineer.py` |
| **前置依赖** | Phase 3 完成（有测试基线） |
| **验收** | 特征工程的 fit/transform 分离；`pytest tests/unit/test_feature_engineer.py` 通过 |
| **预估** | 中（约 3 小时） |

#### Task 5.3: 废弃代码清理（Q-03, Q-04, Q-05）

| 维度 | 内容 |
|------|------|
| **职责** | `pl5_intelligent_system.py` 标记不可达；`auto_scheduler_v8.py` 的 `run()` 移除；RL 模块添加门控文档 |
| **目标文件** | `pl5_intelligent_system.py`、`src/app/auto_scheduler_v8.py`、`src/core/rl/` |
| **前置依赖** | 待决策项 P-02、P-03 确认 |
| **验收** | 废弃代码有明确标记；`grep -rn "DEPRECATED" ` 能定位；无运行时调用 |
| **预估** | 小（约 2 小时） |

#### Task 5.4: 宽泛异常渐进改造（Q-06）

| 维度 | 内容 |
|------|------|
| **职责** | 将 ~963 处 `except Exception` 分批改为具体异常类型或添加明确处理逻辑；目标降至 ≤ 300 |
| **目标文件** | 全局（按模块分批） |
| **前置依赖** | Phase 3 完成（有测试保护才改异常逻辑） |
| **验收** | `grep -rn "except Exception" src/ | wc -l` ≤ 300；CI 门禁 `check_no_new_broad_except.py` 通过 |
| **预估** | 大（约 8-12 小时，按模块拆分给多 Agent 并行） |

#### Task 5.5: 进程隔离加固（A-01）

| 维度 | 内容 |
|------|------|
| **职责** | 加固 `pl5_daily.py` 的隐身机制；增强 `pl5_guard.py` 的文件指纹自检；确保 `pl5_launcher.py` 的 DETACHED 进程启动可靠 |
| **目标文件** | `pl5_daily.py`、`monitor/pl5_guard.py`、`pl5_launcher.py` |
| **前置依赖** | 待决策项 P-04 确认 |
| **验收** | 日循环可正常启动；看门狗自检通过；无进程被杀 |
| **预估** | 中（约 3 小时） |

#### Task 5.6: 内存安全统一化（A-02）

| 维度 | 内容 |
|------|------|
| **职责** | 消除散落的 `build_safe_env()` 副本，统一到单一实现 |
| **目标文件** | 需全局搜索 `build_safe_env` 定位所有副本 |
| **前置依赖** | Phase 3 完成 |
| **验收** | `grep -rn "def build_safe_env" src/` 仅返回一处定义；并行度控制正常 |
| **预估** | 中（约 2 小时） |

#### Task 5.7: C++ 核心检测增强（A-03）

| 维度 | 内容 |
|------|------|
| **职责** | `cpp_core/pl5_core.py` 回退逻辑增加结构化日志（INFO: C++ 核心未编译，回退到 Python 实现） |
| **目标文件** | `cpp_core/pl5_core.py` |
| **前置依赖** | 待决策项 P-01 确认 |
| **验收** | C++ 未编译时日志输出明确告警；Python 回退功能正常 |
| **预估** | 小（约 1 小时） |

#### Task 5.8: 配置去重（A-04）

| 维度 | 内容 |
|------|------|
| **职责** | 消除 `config.json` 与 `model_config.yaml` 中的重复配置项（如 top_k、HMM 组件数等），确定单一配置源 |
| **目标文件** | `config/config.json`、`config/model_config.yaml`、`src/core/config.py` |
| **前置依赖** | 待决策项 P-07 确认 |
| **验收** | 每个配置项仅在一处定义；`config.py` 读取逻辑正常 |
| **预估** | 中（约 2 小时） |

### Phase 6: 验收与文档

#### Task 6.1: 全量 daily_check.py 执行

| 维度 | 内容 |
|------|------|
| **职责** | 执行 `python scripts/daily_check.py`，生成最终健康评分报告 |
| **目标文件** | 无修改，仅验证 |
| **前置依赖** | Phase 1-5 全部完成 |
| **验收** | 健康评分 ≥ 80；P0 = 0；P1 ≤ 10 |
| **预估** | 小（约 30 分钟） |

#### Task 6.2: 架构文档产出（M-03）

| 维度 | 内容 |
|------|------|
| **职责** | 产出 `docs/architecture.md`，包含模块依赖图、数据流图、16 步日循环时序图 |
| **目标文件** | 新建 `docs/architecture.md` |
| **前置依赖** | Phase 5 完成 |
| **验收** | 文档覆盖所有核心模块；含 Mermaid 图表 |
| **预估** | 中（约 2 小时） |

#### Task 6.3: daily_check.py P0 验证集成（M-02）

| 维度 | 内容 |
|------|------|
| **职责** | 在 `daily_check.py` 中增加 P0 清零专项检查项 |
| **目标文件** | `scripts/daily_check.py` |
| **前置依赖** | Phase 1-5 完成 |
| **验收** | daily_check 报告中包含 P0 专项检查；P0 > 0 时报 fail |
| **预估** | 小（约 1 小时） |

### 任务依赖关系总览

```
Phase 1 (串行)
  Task 1.1 ─┐
  Task 1.2 ─┤
  Task 1.3 ─┤
            ├─ Task 1.4
            └─ Gate 1
                  │
Phase 2 (2.1先行, 2.2/2.3/2.4 并行)
  Task 2.1 ──┬─ Task 2.2
             ├─ Task 2.3
             └─ Task 2.4
                   └─ Gate 2
                         │
Phase 3 (串行)
  Task 3.1 ── Task 3.2 ── Task 3.3 ── Gate 3
                                          │
Phase 4 (全并行, 无文件冲突)
  Task 4.1 ┐
  Task 4.2 ┤
  Task 4.3 ┤
  Task 4.4 ├─ Gate 4
  Task 4.5 ┤
  Task 4.6 ┘
            │
Phase 5 (部分并行)
  Task 5.1 ┐
  Task 5.2 ├ (独立)
  Task 5.3 ├ (依赖 P-02, P-03)
  Task 5.4 ├ (大任务, 可拆分)
  Task 5.5 ├ (依赖 P-04)
  Task 5.6 ├ (独立)
  Task 5.7 ├ (依赖 P-01)
  Task 5.8 ┘ (依赖 P-07)
            └─ Gate 5
                  │
Phase 6 (串行)
  Task 6.1 ── Task 6.2 ── Task 6.3
```

### 并行开发分配建议

| Agent | 负责 Task | 理由 |
|-------|-----------|------|
| Agent A | Task 4.1 + Task 5.1 + Task 5.2 | 模型层相关，文件集中 |
| Agent B | Task 4.4 + Task 4.5 + Task 5.6 | 工具层相关，文件集中 |
| Agent C | Task 4.2 + Task 4.3 + Task 5.7 | 可选依赖相关，文件集中 |
| Agent D | Task 4.6 + Task 5.8 | 配置相关，文件集中 |
| Agent E | Task 5.4 | 宽泛异常改造（大任务，独立 Agent） |
| Agent F | Task 5.3 + Task 5.5 | 废弃代码 + 进程隔离（待决策确认后） |

---

## 7. 验收标准（可量化，通过/不通过）

### 7.1 正常流程验收

| 编号 | 验收项 | 量化标准 | 验证命令 | 通过/不通过 |
|------|--------|----------|----------|-------------|
| V-01 | 阻断性 BUG 清零 | 4 项 BUG（T-01~T-04）全部修复，不再复现 | `python scripts/daily_check.py` 中 AST BUG 模式检查 = pass | 通过: 0 项复现 / 不通过: ≥1 项复现 |
| V-02 | Ruff Lint 清零 | F401=0, F841=0, F541=0, F811=0 | `ruff check src/ scripts/ tests/` exit code = 0 | 通过: 0 问题 / 不通过: ≥1 问题 |
| V-03 | 测试通过率 | pass rate ≥ 90%，error = 0 | `pytest tests/ -v --tb=line` | 通过: ≥90% pass, 0 error / 不通过: <90% 或有 error |
| V-04 | Bandit High 清零 | High 级问题 = 0 | `bandit -r src/ -c .bandit.yaml` | 通过: High=0 / 不通过: High≥1 |
| V-05 | 凭据暴露清零 | 配置文件中无明文授权码/密钥/密码 | `grep -rn "auth_code\|password\|secret\|api_key" config/ --include="*.json" --include="*.yaml" \| grep -v "getenv\|os.environ\|placeholder\|example"` | 通过: 0 匹配 / 不通过: ≥1 匹配 |
| V-06 | 原子写入统一 | `_atomic_write_json` 仅在 `atomic_io.py` 中定义 | `grep -rn "def _atomic_write_json" src/` | 通过: 仅 1 处 / 不通过: ≥2 处 |
| V-07 | 宽泛异常存量 | `except Exception` ≤ 300 处 | `grep -rn "except Exception" src/ \| wc -l` | 通过: ≤300 / 不通过: >300 |
| V-08 | 健康评分 | ≥ 80/100 | `python scripts/daily_check.py` 输出 health_score | 通过: ≥80 / 不通过: <80 |
| V-09 | P0 问题清零 | P0 = 0 | daily_check 报告 p0_count | 通过: 0 / 不通过: ≥1 |
| V-10 | P1 问题收敛 | P1 ≤ 10 | daily_check 报告 p1_count | 通过: ≤10 / 不通过: >10 |

### 7.2 异常流程验收

| 编号 | 验收项 | 量化标准 | 验证方法 | 通过/不通过 |
|------|--------|----------|----------|-------------|
| V-11 | 数据源不可达时系统不崩溃 | collector.py 超时后返回明确错误，不抛未捕获异常 | 模拟 17500.cn 返回 403/超时，检查日志 | 通过: 有明确错误日志 / 不通过: 未捕获异常 |
| V-12 | 模型文件损坏时安全加载 | RestrictedUnpickler 拒绝非白名单类，不执行任意代码 | 构造恶意 pkl 文件，尝试加载 | 通过: 拒绝并报错 / 不通过: 执行了恶意代码 |
| V-13 | 并发训练文件锁生效 | 两个进程同时训练时，第二个进程等待而非覆盖 | 启动两个训练进程，检查文件锁行为 | 通过: 第二进程等待 / 不通过: 并发写入冲突 |
| V-14 | 内存超限时降级 | 内存 > 1.8GB 时触发 warning，> 2GB 时降级并行度 | 模拟内存压力，检查告警和并行度调整 | 通过: 告警+降级 / 不通过: 无告警或 OOM |
| V-15 | Lint 修复不引入回归 | `ruff --fix` 后 `pytest` 无新增失败 | `ruff check --fix src/` → `pytest tests/ -v` | 通过: 无新增失败 / 不通过: 新增失败 |

### 7.3 代码质量验收

| 编号 | 验收项 | 量化标准 | 验证方法 | 通过/不通过 |
|------|--------|----------|----------|-------------|
| V-16 | 无新增宽泛异常 | CI 门禁通过 | `python scripts/lint/check_no_new_broad_except.py` | 通过: exit 0 / 不通过: exit 1 |
| V-17 | Black 格式化 | 全部文件符合 black 规范 | `black --check src/ scripts/ tests/` | 通过: 0 文件需修改 / 不通过: ≥1 文件需修改 |
| V-18 | isort 排序 | 全部导入符合 isort 规范 | `isort --check src/ scripts/ tests/` | 通过: 0 文件需修改 / 不通过: ≥1 文件需修改 |
| V-19 | Git 工作区状态 | 每次提交后工作区干净 | `git status` | 通过: clean / 不通过: dirty |
| V-20 | 无调试残留 | 无 `breakpoint()`、`print(`（非 logger）、`# TODO` 临时标记 | `grep -rn "breakpoint()\|^\s*print(" src/ \| grep -v "logger\|test"` | 通过: 0 匹配 / 不通过: ≥1 匹配 |

### 7.4 单元测试要求

| 编号 | 验收项 | 量化标准 | 验证方法 | 通过/不通过 |
|------|--------|----------|----------|-------------|
| V-21 | 预测器测试 | `test_predictor.py` 全部 pass | `pytest tests/unit/test_predictor.py -v` | 通过: 100% pass / 不通过: 有 fail |
| V-22 | 特征工程测试 | `test_feature_engineer.py` 全部 pass | `pytest tests/unit/test_feature_engineer.py -v` | 通过: 100% pass / 不通过: 有 fail |
| V-23 | 数据采集测试 | `test_data_collector.py` 全部 pass | `pytest tests/unit/test_data_collector.py -v` | 通过: 100% pass / 不通过: 有 fail |
| V-24 | 自学习决策测试 | `test_self_learning_decision.py` 全部 pass | `pytest tests/unit/test_self_learning_decision.py -v` | 通过: 100% pass / 不通过: 有 fail |
| V-25 | 策略注入门测试 | `test_strategy_injection_gate.py` 全部 pass | `pytest tests/unit/test_strategy_injection_gate.py -v` | 通过: 100% pass / 不通过: 有 fail |
| V-26 | ML 管线不变量测试 | `test_ml_pipeline_invariants.py` 全部 pass | `pytest tests/unit/test_ml_pipeline_invariants.py -v` | 通过: 100% pass / 不通过: 有 fail |
| V-27 | 统一错误处理测试 | `test_unified_error_handler.py` 全部 pass | `pytest tests/unit/test_unified_error_handler.py -v` | 通过: 100% pass / 不通过: 有 fail |
| V-28 | 性能监控测试 | `test_performance_monitor.py` 全部 pass | `pytest tests/unit/test_performance_monitor.py -v` | 通过: 100% pass / 不通过: 有 fail |

---

## 8. 文档产出要求

### 8.1 接口文档

修复完成后须产出/更新以下接口文档：

| 文档 | 位置 | 内容 |
|------|------|------|
| 系统架构文档 | `docs/architecture.md` | 模块依赖图（Mermaid）、数据流图、16 步日循环时序图、6 模型融合架构图 |
| API 接口文档 | `docs/api_reference.md` | `main.py` CLI 命令说明、`src/ai/api.py` RESTful 端点说明、`daily_check.py` 输出格式说明 |
| 配置文档 | `docs/configuration.md` | 所有配置文件字段说明、环境变量清单（`.env`）、配置项与代码的映射关系 |
| 安全文档 | `docs/security.md` | RestrictedUnpickler 白名单清单、文件锁机制说明、凭据管理规范、HTTP 超时策略 |

### 8.2 代码注释要求

| 注释类型 | 要求 | 覆盖范围 |
|----------|------|----------|
| 模块级 docstring | 每个模块文件顶部有 docstring，说明模块职责 | `src/` 全部 `.py` 文件 |
| 类级 docstring | 每个 class 有 docstring，说明用途和关键属性 | `src/` 全部 class |
| 公共方法 docstring | public 方法有 docstring，说明参数、返回值、异常 | `src/` 全部 public 方法 |
| 修复标注 | 每处修复添加 `# FIX: <编号> <描述>` 注释 | 所有修复点 |
| 安全标注 | 安全相关修改添加 `# SECURITY: <说明>` 注释 | S-01~S-06 修复点 |
| 废弃标注 | 废弃代码添加 `# DEPRECATED: <替代方案>` 注释 | Q-03~Q-05 修改点 |

### 8.3 调用示例

#### 8.3.1 daily_check.py 调用示例

```bash
# 全量检查
python scripts/daily_check.py

# 指定输出目录
python scripts/daily_check.py --output reports/daily/

# 仅运行特定检查项
python scripts/daily_check.py --checks ruff,pytest,bandit
```

#### 8.3.2 Lint 修复调用示例

```bash
# 自动修复 F401
ruff check --fix src/ scripts/ tests/

# 检查特定规则
ruff check src/ --select F401,F841,F541,F811

# 生成报告
ruff check src/ scripts/ tests/ --output-file reports/lint/ruff_report.txt
```

#### 8.3.3 安全扫描调用示例

```bash
# Bandit 全量扫描
bandit -r src/ -c .bandit.yaml

# 仅检查特定编号
bandit -r src/ --select B301,B614,B615,B608,B113

# 生成 JSON 报告
bandit -r src/ -c .bandit.yaml -f json -o reports/security/bandit_report.json
```

#### 8.3.4 测试调用示例

```bash
# 全量测试
pytest tests/ -v --tb=short

# 仅单元测试
pytest tests/unit/ -v

# 带覆盖率
pytest tests/ -v --cov=src --cov-report=html

# 特定测试文件
pytest tests/unit/test_predictor.py -v --tb=long
```

#### 8.3.5 系统启动调用示例

```bash
# 单次日循环（生产入口）
venv/Scripts/python.exe pl5_daily.py schedule --once

# CLI 入口
python main.py train
python main.py predict
python main.py analyze
python main.py schedule --once
python main.py status

# AI API 服务
python src/ai/api.py
```

#### 8.3.6 安全加固后环境变量示例

```bash
# .env 文件内容
PL5_EMAIL_AUTH_CODE=your_auth_code_here
PL5_DATA_SOURCE_URL=http://data.17500.cn/pl5_asc.txt
PL5_API_PORT=8000
PL5_JWT_SECRET=your_jwt_secret_here

# 代码中读取
import os
from dotenv import load_dotenv
load_dotenv()
auth_code = os.getenv("PL5_EMAIL_AUTH_CODE")
```

---

## 【Spec 疑问清单】

以下问题需要您确认后才能进入代码实现阶段：

### Q1: 优化范围确认

**问题**：您说的"全面的重新解析"和"最优优化方案"，是否等同于本 Spec 中定义的 6 个 Phase（阻断修复 → Lint 清理 → 测试修复 → 安全加固 → 架构优化 → 验收文档）？还是您有其他维度的优化期望（如预测准确率提升、日循环耗时缩短、邮件报告美化等）？

**影响**：决定 In-Scope/Out-of-Scope 的边界。

---

### Q2: 预测核心逻辑是否可动

**问题**：本 Spec 将"修改 6 模型融合权重/策略"列为 Out-of-Scope（X-02）。但 LSTM 特征泄漏修复（Q-01）会间接影响预测结果。您是否接受这种"修复工程质量问题导致预测结果变化"的情况？

**影响**：如果不可接受，Q-01 需要移出 In-Scope 或需要额外的预测一致性验证。

---

### Q3: C++ 核心编译环境

**问题**：`cpp_core/` 目录有 pybind11 绑定代码和 `build_cpp.bat` 构建脚本。当前 C++ 核心是否已编译？是否有 MSVC 或 g++ 编译环境？是否需要在本次优化中重新编译并验证？

**影响**：决定 Task 5.7（A-03）的工作范围和 P-01 决策。

---

### Q4: 跨工作区进程扫描器状态

**问题**：记忆中记载 `pl5_daily.py` 和 `monitor/pl5_guard.py` 的隐身机制是为了规避兄弟工作区 `E:\pailiewu-01` 的全局进程扫描器。该扫描器是否仍然存在？如果已移除，隐身机制可以简化。

**影响**：决定 Task 5.5（A-01）的工作范围和 P-04 决策。

---

### Q5: 废弃代码处理方式

**问题**：`pl5_intelligent_system.py`（562 行）已标记废弃但仍被 `process_guardian.py` 作为兜底默认值引用。您希望：
- A: 物理删除，同时修改 `process_guardian.py` 的兜底逻辑
- B: 保留并标记不可达，添加明确文档
- C: 移至 `backup/` 目录

**影响**：决定 Task 5.3（Q-03）的实现方式和 P-02 决策。

---

### Q6: RL 模块处理方式

**问题**：`src/core/rl/` 下的 DQN/PPO/bandit 模块当前为实验性死代码（`fit_rl_online()` 无调用方，`is_trained` 恒 False，通过环境变量门控默认关闭）。您是否有后续 RL 研究计划？
- A: 有计划，保留但添加门控文档
- B: 无计划，物理删除
- C: 不确定，暂时保留

**影响**：决定 Task 5.3（Q-04）的实现方式和 P-03 决策。

---

### Q7: Git 提交粒度

**问题**：您希望修复过程中的 Git 提交粒度是：
- A: 每个 Task 一个 commit（细粒度，约 25 个 commit）
- B: 每个 Phase 一个 commit（中粒度，6 个 commit）
- C: 全部修复后一个 commit（粗粒度，1 个 commit）

**影响**：决定 P-05 决策和 Git 历史可追溯性。

---

### Q8: 类型标注优先级

**问题**：核心模块（`engineer.py` 2823 行、`enhanced_predictor.py` 4728 行、`auto_scheduler_v8.py` 6749 行）是否需要补充类型标注？这会显著增加工作量但提升可维护性。

**影响**：决定 P-06 决策和 Task 规模。

---

### Q9: 配置统一化程度

**问题**：当前 `config.json` 和 `model_config.yaml` 中存在重复配置项（如 `top_k=8`、HMM 组件数等）。您是否接受在本次优化中消除这些重复，确定单一配置源？这可能需要调整 `config.py` 的读取逻辑。

**影响**：决定 Task 5.8（A-04）的工作范围和 P-07 决策。

---

### Q10: 测试修复中暴露的真实 BUG

**问题**：修复测试导入错误后，可能暴露测试断言失败（即真实业务逻辑 BUG）。本 Spec 的策略是"记录为新 BUG，不在本轮修复"。您是否接受这种策略？还是要求本轮一并修复？

**影响**：如果要求一并修复，Phase 3 的工作量和时间可能显著增加。

---

### Q11: 宽泛异常改造目标值

**问题**：本 Spec 将宽泛异常存量目标设为 ≤ 300（从 ~963 降下来）。您是否接受这个目标值？还是要求更低（如 ≤ 100）或更高（如 ≤ 500，优先保证不引入回归）？

**影响**：决定 Task 5.4 的工作量和 V-07 验收标准。

---

### Q12: 健康评分目标值

**问题**：本 Spec 将最终健康评分目标设为 ≥ 80/100。您是否接受这个目标？还是要求更高（如 ≥ 90）或更低（如 ≥ 60，优先完成阻断修复即可）？

**影响**：决定 V-08 验收标准和整体优化深度。

---

### Q13: 是否需要 Docker 化验证

**问题**：项目已有 `Dockerfile` 和 `docker-compose.yml`。是否需要在本次优化中验证 Docker 构建/运行是否正常？

**影响**：如果需要，增加一个 Docker 验证 Task。

---

### Q14: 并行 Agent 数量

**问题**：本 Spec 建议最多 6 个并行 Agent（Phase 4/5）。您的环境是否支持这么多并行 Agent？还是希望限制为更少的数量？

**影响**：决定 Task 并行度和整体执行时间。

---

### Q15: 优化完成后的后续计划

**问题**：本次优化完成后，您是否有后续计划（如新增模型、预测准确率优化、系统迁移等）？这会影响本次优化中"为未来预留"的工作量分配。

**影响**：决定废弃代码保留/删除的倾向性，以及架构优化的前瞻程度。

---

> **等待您的评审、修改和确认。确认后进入代码实现阶段。**
