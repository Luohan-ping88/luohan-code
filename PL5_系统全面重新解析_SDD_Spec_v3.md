# PL5 排列五机器学习预测系统 — 系统全面重新解析与优化 SDD Spec v3.0

> **文档版本**: v3.0
> **产出日期**: 2026-09-12
> **状态**: 待评审
> **审查基线**: git commit `ed9f7b7`（fix(backup): 消除备份静默成功 + 同名目录碰撞）
> **审查粒度**: 系统全量（src 250 文件 / 108,963 行 + scripts 182 文件）基于运行事实（daily_check / ruff / pytest / bandit 实测）重新解析
> **前置文档**:
> - `PL5_全面代码审查_SDD_Spec_v2.md` v2.0（2026-09-07，基线 4731478，多数 Critical/Major 项已在 09-07~09-12 提交落地）
> - `PL5_系统全面重构优化_SDD_Spec.md` v1.0（2026-09-06，已过时）
> - `docs/PRD_selflearn_guided_training_20260911.md` + `docs/ARCH_selflearn_guided_training_20260911.md`（自学习指导训练，已实现）
>
> **数据真实性声明**：本文档全部数字以 2026-09-12 对 HEAD `ed9f7b7` 的实际测量为准（`venv/Scripts/ruff`、`venv/Scripts/python -m pytest`、bandit、daily_check 报告交叉核对），不沿用记忆与旧报告。与 v2 Spec / 简报不符处以实测为准并标注。

---

## 1. 项目/功能概述

### 1.1 功能名称

PL5 系统全面重新解析与优化 v3.0（PL5 System-Wide Re-Analysis & Optimization v3.0）

### 1.2 一句话目标

以 2026-09-12 全量实测事实为基线，将系统从「健康评分 0/100、ruff 1861 项、P0 阻断 28+」的工程债状态拉升到「健康评分 ≥ 85、ruff 全量 ≤ 300、P0 清零、测试全绿」的可信交付水平，同时收口 shadow-track 与 self-learn-guidance 两条新功能线的质量缺口。

### 1.3 业务背景

PL5 是排列五彩票号码预测系统：**6 模型融合**（Stacking + HMM + Copula + BSTS + Mamba + iTransformer，`base_weights=[0.25, 0.15, 0.15, 0.10, 0.15, 0.20]`）通过 **16 步日循环流水线**完成「数据采集 -> 特征工程 -> 模型训练 -> 融合预测 -> 邮件推送 -> 闭环反馈」全链路自动化；signal_gate（BH-FDR + 置换检验）、walk-forward 策略评估、六透镜 iid_breakout_monitor、知识图谱与自学习子系统构成自适应闭环。

**演进历史**（git 基线 `baseline-2026-08-25` 后 30 个提交）：

| 阶段 | 时间 | 关键动作 | 状态 |
|------|------|----------|------|
| v1.0 Spec | 09-06 | 全面重构优化 Spec（F-01~F-04 / L-01~L-04 / Q-01 等） | 多数已落地 |
| v2.0 Spec | 09-07 | 7 维度代码审查，242 项问题（C-01~C-25 / M-01~M-88 / T-01~T-16） | **多数已在 09-07~09-12 提交中落地**（实测核验见 §1.4） |
| 质量修复期 | 09-08~09-09 | `1b74eee` 测试套件全面修复 + 3 处生产真 bug；`6f0567d` 快照 93 文件 5886 行生产改动与单测 | 已完成 |
| shadow-track | 09-09 | `45201ec` 影子赛道基础设施（Leg A 采集 + Leg B 写回），默认全 OFF | 已完成 |
| 预测管线升级 | 09-10 | `c272a14` 变化感知后验混合；`8c8a392` 训练层温和时间权重；`88314de/fef53de` 范式二监测校准 | 已完成 |
| self-learn-guidance | 09-11 | PRD + ARCH（方向卡 DirectionCard / StateSignature / AdmissionGate / 软偏置），`9db41b7/d889709/ed77374` 代码落地，L1 软偏置已启用（`soft_bias_enabled=true`） | 已完成 |
| P0 止血 | 09-11~09-12 | `1a50430/0a41e7a` 知识图谱归零止血 + F821 族清零；`9b5a295` 静默异常留痕 + F821 清零；`6ca3cc1` F841 收口；`ed9f7b7` 备份静默成功消除 | 已完成 |

### 1.4 v2 Spec 落地核验结果（2026-09-12 实测）

| v2 编号 | 内容 | 核验结论 |
|---------|------|----------|
| C-01~C-05 | pickle RCE 消除 | ✅ 已落地（RestrictedUnpickler/SafeUnpickler/迁移垫片，`feature_selector.py:200`、`orchestrator.py:242` 注释确认） |
| C-10 | 安全扫描目录限制 | ✅ 已落地（`security.py:1640-1644` 白名单根目录校验） |
| C-11 | VulnerabilityScanner 重复定义删除 | ❌ **未完成**：`security.py` 仍有 **2 处** `class VulnerabilityScanner`（L1647 / L1944） |
| C-12~C-13 | SecretsManager 盐持久化 / PBKDF2 | ✅ 已落地（`config/.secrets_salt` 未跟踪文件存在） |
| C-14~C-16 | RL 历史填充 / bsts 权重键 / hit 判断 | ✅ 已落地（`enhanced_predictor.py:4407-4418` 迁移垫片；`"bayesian"` 仅存于迁移垫片注释） |
| C-17~C-20 | STRATEGYY 拼写 / basicConfig / print→logger / direction | ⚠️ 部分：STRATEGYY 0 匹配；basicConfig 已注释化；`knowledge_graph.py` 已 logger 化；`self_learning.py:2370` 仍读 `info.get("direction")`（v2 主张改 `"trend"`，**口径待确认**，见疑问 Q-08） |
| C-21~C-25 | 分母 / 目录副作用 / HTTPS / HTML XSS / eval | ✅ 已落地（`test_ai_system.py` 已改 AST 求值器） |
| M-01~M-88 | Major 修复 | ⚠️ 大部已随 09-07~09-12 提交落地；剩余集中在 M-48 错误类统一、M-51 `auto_scheduler_v8.py` 拆分、D-14/D-15 等**待决策项** |
| 测试套件 | 601+ 用例 | ✅ 09-12 实测 `604 收集 / 603 通过 / 2 跳过 / 0 失败 / 0 错误`（e2e/integration/performance 全绿） |

---

## 2. 功能范围 In-Scope / Out-of-Scope

### 2.1 In-Scope — 本次需要实现的功能清单

#### Phase 1: P0 阻断清零（对应 daily_check P0 28 项 + BUG 模式 18 项）

**1A. 安全 High/Medium 清零（4 项）**

| 编号 | 修复项 | 涉及文件:行 | 风险 |
|------|--------|-------------|------|
| P-01 | `alerting.py` MD5 弱哈希（B324）：`hashlib.md5` 改 `usedforsecurity=False` 显式声明或换 SHA-256（丢弃安全用途） | src/core/monitoring/alerting.py:36 | 弱哈希 |
| P-02 | HuggingFace `from_pretrained` 未锁 revision（B615 ×2），加 `revision` 参数 + 本地缓存哈希校验 | src/ai/models/hf.py:29,30 | 供应链投毒 |
| P-03 | `knowledge_graph.py` 字符串拼接 SQL（B608）参数化 | src/core/knowledge_graph.py:166 | SQL 注入 |
| P-04 | 其余 109 项 Bandit LOW 分批降噪（B105 'bearer'/'None' 误报加 noqa 附理由、B403/B404/B311 确认语境） | 全库 | 降噪 |

**1B. 静默异常与异常吞没清零（BUG 模式 18 项）**

| 编号 | 修复项 | 涉及文件:行 |
|------|--------|-------------|
| P-05 | `except Exception: pass` 补留痕（11 处） | auto_scheduler_v8.py:2771 / signal_gate.py:304 / super_learning.py:142 / direction_arbiter.py:391 / shadow_gate_registry.py:54,115 / shadow_track_registry.py:147 / knowledge_graph_tech_collection.py:148 / guidance_bridge.py:115,565 / experiment_runner.py:327 |
| P-06 | 异常处理 `print` 改 logger（6 处） | log_manager.py:82,99,206,244,398 / pl5_process_identity.py:313 |
| P-07 | assert 运行时校验改显式 raise（1 处） | experience_replay.py:695 |
| P-08 | `enhanced_predictor.predict()` 异常静默回退旧预测（`prediction_cache.get_latest()`）补日志告警与 contract_failure 标注 | enhanced_predictor.py:2757-2773 |

**1C. 死代码与未用符号清零（F401/F841/残留）**

| 编号 | 修复项 | 说明 |
|------|--------|------|
| P-09 | F401 未用导入清零（37+ 处，PATH ruff 口径） | 含 model_registry.py:8、feature_selector.py:198、shadow_track 系列 F401 等 |
| P-10 | F841 未用变量清零（3+ 处） | enhanced_elimination_predictor.py:120（y_val）已部分修复；api.py 1945/2130/2294 复查 |
| P-11 | `pl5_intelligent_system.py` 废弃转发脚本落地（D-14 决策后执行） | 见疑问 Q-02 |

#### Phase 2: BLE001 宽泛异常治理（834 处，最大技术债）

| 编号 | 修复项 | 说明 |
|------|--------|------|
| B-01 | BLE001 全量分类扫描：自动分三档（可精化 / 需留痕 / 合理保留） | 输出 `docs/audit/ble001_classification_20260912.md` 分类台账 |
| B-02 | 可精化档（估计 ≥ 60%）：替换为具体异常类型或 `except (TypeError, ValueError, KeyError)` | 逐文件提交，每文件独立 commit |
| B-03 | 需留痕档：`except Exception as e: logger.warning/exception(...)` | 禁止裸 pass |
| B-04 | 合理保留档：补 `# noqa: BLE001` + 行内/尾部理由注释（说明为何宽捕获、失败影响、恢复策略） | noqa 必须携带理由，禁止空 noqa |
| B-05 | `knowledge_graph.py` / `engineer.py` / `enhanced_predictor.py` 高频热路径优先治理 | 优先级：热路径 > 冷路径 |

#### Phase 3: 时区与时序正确性统一（DTZ 族 456+ 项）

| 编号 | 修复项 | 说明 |
|------|--------|------|
| TZ-01 | `datetime.now()` / `datetime.utcnow()` 等无时区调用（DTZ005 456 + DTZ003/006/007 10）统一为 `datetime.now(ZoneInfo("Asia/Shanghai"))` | 系统时区口径 东八区，全系统唯一 |
| TZ-02 | 新增 `src/core/utils/time_utils.py`：`now_utc8()` / `parse_iso_aware()` / `to_utc8()` 三个幂等工具 | 禁止再出现裸 datetime 构造 00:00 无时区 |
| TZ-03 | 落盘时间戳（suggestion_history / direction_cards / merit_ledger / 各类 jsonl）补齐时区后缀 | 保证跨周期可比 |
| TZ-04 | `performance_monitor.py` 基线更新与 `analyze_and_send.py` 期号推算（跨年）复核时区边界 | 防止 22:00 结算错位 |

#### Phase 4: 新功能线质量收口（shadow-track + self-learn-guidance）

| 编号 | 修复项 | 说明 |
|------|--------|------|
| N-01 | `self_learn_guidance` 模块补齐静默异常留痕（guidance_bridge.py:115,565）+ 模块级 docstring + 公共方法 Args/Returns | 新模块 1714 行须一次做对 |
| N-02 | `shadow_track` 系列（shadow_track / registry / adjudicator / gate_registry / adapters）补齐注释与异常留痕 | shadow_gate_registry.py:54,115 等 |
| N-03 | **确认 L1 软偏置启用后的可观测性**：`direction_cards` 台账、rollback_token、单周期失效自动机已达到 ARCH §0 要求 | 设计守卫 `scripts/validate_shadow_track_design.py` 28/28 已绿，纳入回归 |
| N-04 | `feature_strategy_manifest.json` 消费方补齐或显式标记悬挂（ARCH 核实的悬挂能力） | 见疑问 Q-10 |
| N-05 | 反事实台账（counterfactual_ledger）与成本守卫（K5 训练通道）启用状态复核 | `k5_training_enabled=false` 默认 OFF 保持不变 |

#### Phase 5: 测试与工程验证（使 0/100 -> ≥ 85）

| 编号 | 修复项 | 说明 |
|------|--------|------|
| T-01 | 新增 `tests/unit/test_time_utils.py`：时区工具幂等/边界 | DTZ 整改的回归护栏 |
| T-02 | 新增 BLE001 回归抽查：热路径 5 个模块的异常路径单测 | 防无理由 noqa 回潮 |
| T-03 | `tests/test_p0_zero_change.py` 扩展：P0 项全量断言 | 已有框架，扩表 |
| T-04 | daily_check 报告恢复可解析：修复昨晚 pytest「4 失败」误报与「无发现问题」占位（09-12 实测已全绿，需核对该 4 个历史失败用例归属） | scripts/daily_check.py |
| T-05 | 健康评分目标：`daily_check` 9 项检查 ≥ 8 项 pass，评分 ≥ 85/100 | 白盒验收 |

### 2.2 Out-of-Scope — 明确列出本次不实现的内容

| 编号 | 排除项 | 排除理由 |
|------|--------|----------|
| X-01 | 新增预测模型、替换 6 模型、调整融合权重或融合策略 | 预测核心业务逻辑不变，权重调整需独立科研流程 |
| X-02 | 解除 `enhanced_predictor.py:2319` 段 3 短路（`_strategy_weights`） | ARCH §0 铁律：永久禁止，先修 SG-17 基线口径再谈段 4 |
| X-03 | 更换数据源（17500.cn）或改采集逻辑 | 数据链路正常 |
| X-04 | 前端仪表盘重构 / API 功能扩展 | 非核心路径，仅修安全漏洞 |
| X-05 | 数据库迁移（SQLite -> PostgreSQL） | SQLite 满足现需求，不平衡 |
| X-06 | 知识图谱 Schema 变更 | 属性图结构稳定 |
| X-07 | 16 步日循环重排 / 步骤依赖图修改 | ARCH 铁律：只做旁路挂点，不做主链重构 |
| X-08 | auto_scheduler_v8.py 6731 行**文件级拆分**（M-51 拆分决策未通过前不执行） | 高风险，先内部重构（常量提取/去重），文件拆分待疑问 Q-03 确认 |
| X-09 | 错误类三套体系（error_handler / errors / unified_error_handler）强制合并 | 需 Q-01 决策；本期仅清理致命拼写与基本Config |
| X-10 | RL（强化学习）功能扩展 | C-14 已修填充，不扩算法能力 |
| X-11 | pl5_daily.py 隐身启动完全移除 | 跨工作区进程扫描器仍存在（X-10 v2 同款） |
| X-12 | 随机种子全局策略化（v2 D-08 遗留） | 影响预测结果不变性验收，属独立改进项，本期仅保留现状 |
| X-13 | 新增 Feature Flag 系统 / Docker / CI-CD 改造 | 现有基础设施够用 |
| X-14 | 性能基准测试自动化 / 大规模重构 | 后置迭代 |
| X-15 | `self_learning.py:2370` direction 字段强行改名 | 口径未确认前不动生产行为（见 Q-08） |

---

## 3. 需求与行为规约

### 3.1 主流程

系统优化按 Phase 串行 + Task 内并行，每个 Phase 完成后执行验证门控：

```
Phase 1: P0 阻断清零（P-01 ~ P-11）    -- 1A 安全(4) / 1B 异常留痕(7) / 1C 死代码(3)，三组并行
   |
   +-- Gate 1  验证: ruff F/E9/S 类 0 + bandit HIGH/MEDIUM 0 + BUG 模式 0 + pytest 全绿
   |
Phase 2: BLE001 治理（B-01 ~ B-05）     -- 分类台账先行，随后按模块并行
   |
   +-- Gate 2  验证: BLE001 <= 90（降幅 >= 89%）+ noqa 附理由抽查 100% + pytest 全绿
   |
Phase 3: 时区统一（TZ-01 ~ TZ-04）      -- 工具函数先行，全库替换随后
   |
   +-- Gate 3  验证: DTZ* 族 0 + 时间戳带时区抽样 100% + pytest 全绿
   |
Phase 4: 新功能线收口（N-01 ~ N-05）    -- 与 P-05 的 shadow/guidance 留痕合并复核
   |
   +-- Gate 4  验证: 新模块 ruff 0 + 设计守卫 28/28 + K5 保持 OFF
   |
Phase 5: 测试与评分（T-01 ~ T-05）      -- 依赖前四阶段
   |
   +-- Gate 5  验证: daily_check 评分 >= 85/100 + 全量抓取核对
```

### 3.2 分支场景 / 异常边界场景

| 场景 | 触发条件 | 预期行为 |
|------|----------|----------|
| 自动修复与人工修复冲突 | `ruff --fix` 批量改到某文件后，该文件又被人肉修改 | 每文件先 `git stash`/分支隔离，修复独立 commit，禁止混合提交 |
| BLE001 分类争议 | 同一 catch 既像可精化又像合理保留 | 台账标注「待评审」，标记 `# noqa: BLE001 # REVIEW` 而非强行改 |
| 时区替换破坏比较逻辑 | 修复后某断言比较 aware/naive datetime 抛 TypeError | `time_utils` 提供 `to_utc8()` 归一，单测覆盖混用时序 |
| 软偏置 L1 启用后某周期全部卡被拒 | 所有卡 `gate_verdict != EDGE_DETECTED` | 台账留 `rejected` 行，主链零变化，不告警不中断 |
| 模型预测异常触达回退 | `predict()` 抛异常且无缓存 | 记录 contract_failure + 告警邮件，不返回空预测 |
| 依赖版本漂移（ruff 0.15.7 vs 0.16.0） | PATH 与 venv 的 ruff 版本不一致导致计数差 1861 vs 82 | 验收以 `venv/Scripts/ruff`（0.16.0）对齐 daily_check 口径，pyproject 明确 `select` |
| 重复巡检/重复修复 | 同一问题两个 Task 并行处理 | 文件级互斥：同一文件仅一个 Task 持有（见任务表「文件互斥」列） |
| 历史 daily_check 4 失败用例 | 定位到历史失败用例文件 | 先跑 `pytest --lf` 确认归属，属已修复则关闭 issue 并留档 |

### 3.3 输入定义

| 输入项 | 类型 | 必填 | 说明 | 示例 |
|--------|------|------|------|------|
| 审查基线 commit | str | 是 | 当前 HEAD | `ed9f7b7` |
| 项目根路径 | str | 是 | PL5 根目录 | `F:\PL5` |
| ruff 版本与配置 | str + file | 是 | 验收口径锁定 venv 0.16.0；select 配置写入 pyproject | `venv/Scripts/ruff --version` -> 0.16.0 |
| daily_check 报告 | file | 是 | 最近一次每日检查 | `reports/daily/daily_check_2026-09-11.md` |
| BLE001 分类台账 | file | 产出 | Phase 2 前置 | `docs/audit/ble001_classification_20260912.md` |
| v2 Spec | file | 是 | 已确认项继承 | `PL5_全面代码审查_SDD_Spec_v2.md` |
| ARCH/PRD（self-learn-guidance） | file | 是 | 新功能线契约 | `docs/ARCH_selflearn_guided_training_20260911.md` |
| git 工作区状态 | git status | 是 | 54 修改 + 40 未跟踪需先入库 | 修复前 `git status` 干净或已 stash |

### 3.4 输出定义

| 输出项 | 类型 | 说明 | 示例 |
|--------|------|------|------|
| 本 SDD Spec v3.0 | .md | 8 部分 + 疑问清单 | `PL5_系统全面重新解析_SDD_Spec_v3.md` |
| 修复后代码 | .py | 就地增量修改 | `src/core/monitoring/alerting.py`（改后） |
| BLE001 分类台账 | .md | 834 项三档分类 | `docs/audit/ble001_classification_20260912.md` |
| 时区工具 | .py | 幂等工具模块 | `src/core/utils/time_utils.py` |
| Gate 验证报告 | .md | 每 Gate 通过与否 | `docs/audit/gate_verification_v3_<n>.md` |
| daily_check 全绿输出 | .md | 评分 >= 85 证明 | `reports/daily/daily_check_<date>.md` |

---

## 4. 架构 & 技术约束

### 4.1 技术栈

| 层 | 技术 | 版本 | 状态 |
|----|------|------|------|
| 语言 | Python | 3.12+（venv 3.13.13 亦可） | 已确认 |
| ML 框架 | scikit-learn / PyTorch / Keras | requirements-lock.txt 锁定 | 已确认 |
| 数据处理 | pandas / numpy | 锁定 | 已确认 |
| Web | FastAPI / Uvicorn | requirements.txt | 已确认 |
| 数据库 | SQLite3（知识图谱） | Python 内置 | 已确认 |
| Lint | ruff | **0.16.0（venv，验收口径）** vs 0.15.7（PATH）版本漂移 | **待用户确认**（Q-01） |
| 安全扫描 | bandit | .bandit.yaml | 已确认 |
| 测试 | pytest 9.1.1 + pytest-cov | venv | 已确认；无 pytest-timeout（全量超时请注意） |
| 日志 | logging（禁止 print） | 统一规范 | 已确认 |

### 4.2 数据库 / 存储

| 存储 | 用途 | 访问方式 | 约束 |
|------|------|----------|------|
| SQLite | 知识图谱 nodes/edges/properties | sqlite3 | B608 参数化；`check_same_thread=False` 已有 |
| JSONL | 经验回放 merit_ledger / direction_cards | 惰性迭代 | 时间戳带时区；分页防 OOM |
| .pkl | 模型序列化 | RestrictedUnpickler/SafeUnpickler | 禁止裸 pickle（已达标，防回潮） |
| .json | 配置/状态/台账 | atomic_write_json | 统一原子写；新增时间戳规范 |
| .txt | 原始数据 pl5_history.txt | 文件 I/O | 不变 |

### 4.3 外部依赖

| 依赖 | 用途 | 约束 |
|------|------|------|
| 17500.cn | 数据源 | HTTPS/内容校验已落地（保持） |
| smtp.qq.com | 邮件推送 | 凭证仅 .env |
| HuggingFace | 模型下载 | **B615 需 revision 锁定 + 缓存哈希校验（P-02）** |
| Google DNS | 本机 IP 获取 | 已移除（v2 M-05 已落地） |

### 4.4 编码约束

| 约束 | 规则 | 理由 |
|------|------|------|
| 目录 | 在现有 src/ 结构内增量修改；新增仅 `src/core/utils/time_utils.py` 与 self_learn_guidance 既有包 | 增量原则 |
| 命名 | snake_case 函数变量 / PascalCase 类 / UPPER_SNAKE 常量 | PEP 8 |
| 禁止项 | 裸 `pickle.load/dump`、`eval/exec`、`except Exception: pass`（无留痕）、`print` 代替 logger、模块级 basicConfig、裸 `datetime.now()` 无时区 | 安全/可观测/可复现 |
| noqa 规范 | 任何 `# noqa` 必须携带说明；禁止空 noqa / 全局禁用 | 防 lint 屏蔽滥用 |
| 性能 | 单函数 <= 200 行、圈复杂度 <= 15；O(n²) 需注释或向量化 | 可维护性 |
| 安全 | 敏感文件 0o600；API 错误不泄露 str(e)；凭据仅 .env | 防护 |
| 文件互斥 | 同一文件同一时刻仅一个 Task 修改（任务表声明） | 并行安全 |
| commit 规范 | 每次修复独立 commit，message 注明 Spec 编号（如 `fix(P-05): ...`） | 可追溯 |

---

## 5. 已做出的关键技术决策

| 编号 | 决策项 | 决策 | 理由 | 状态 |
|------|--------|------|------|------|
| D-01 | lint 验收口径 | 以 `venv/Scripts/ruff` 0.16.0 为准（对齐 daily_check），将 select 子集显式写入 pyproject.toml，消除 0.15.7/0.16.0 计数漂移 | 计数差异 1861 vs 82 不可验收 | 待确认（Q-01） |
| D-02 | BLE001 治理策略 | 三档分类台账（精化/留痕/保留+noqa 理由），禁止一刀切 | 834 处含大量热路径，粗暴替换有回归风险 | 已确认 |
| D-03 | 时区口径 | 全系统仅用 `Asia/Shanghai`（UTC+8），naive 一律视为东八区，落盘带 `+08:00` | 期号 22:00 结算与跨年推算依赖本地时区语义 | 已确认 |
| D-04 | C-11 VulnerabilityScanner | 删除 L1647 第一个定义，保留 L1944 第二个（功能完整版） | 与 v2 结论一致，实测两处并存 | 已确认 |
| D-05 | 硬编码安全修复（P-01） | `alerting.py` 的 MD5 用于**一致性指纹**（非安全）→ `hashlib.md5(usedforsecurity=False)` | 保留性能且消除 B324 | 已确认 |
| D-06 | 新功能线态度 | 不关闭 shadow-track / self-learn-guidance 功能，只补质量缺口 | 功能已按 PRD/ARCH 验收启用 | 已确认 |
| D-07 | 测试基线 | 09-12 实测 603 pass / 2 skip / 0 fail 定为回归基线；历史「4 失败」单独核销 | 防回归且澄清误报 | 已确认 |
| D-08 | 训练侧 K5 通道 | 保持默认 OFF，本期仅留痕不启用 | ARCH 成本守卫约束 | 已确认 |
| D-09 | `auto_scheduler_v8.py` 拆分 | 本期不拆文件，仅内部重构（特征列常量提取、去重） | M-51 拆分需 Q-03 决策，禁止擅自行动 | 待确认 |
| D-10 | 错误类统一 | 本期仅清致命问题，不强合并三套体系 | 合并影响全库导入路径，独立决策 | 待确认 |
| D-11 | 随机种子策略 | 本期不全局引入（沿用现状） | 与 V-37 预测不变性验收的种子矛盾需先澄清（Q-11） | 待确认 |

---

## 6. 任务拆解

| Task | 职责 | 目标文件 | 前置依赖 | 并行度 / 文件互斥 |
|------|------|----------|----------|-------------------|
| **Task-01** | P0 安全清零（P-01~P-04）：MD5、HF revision、SQL 参数化、LOW 降噪 | alerting.py / hf.py / knowledge_graph.py / 全库含 B4xx noqa | 无 | 与 02/03/04 并行；不与任何任务共用文件 |
| **Task-02** | 异常留痕 + print→logger（P-05~P-07） | auto_scheduler_v8.py / signal_gate.py / super_learning.py / direction_arbiter.py / shadow_gate_registry.py / shadow_track_registry.py / knowledge_graph_tech_collection.py / guidance_bridge.py / experiment_runner.py / log_manager.py / pl5_process_identity.py / experience_replay.py | 无 | 与 Task-04 并行时 guidance_bridge/shadow_* 按 N-02 合并执行，**文件互斥** |
| **Task-03** | 死代码清零（P-09~P-11） | model_registry.py / feature_selector.py / api.py / shadow_track*.py / enhanced_elimination_predictor.py | 无 | 与 Task-04 触碰 api.py，需串行或分支 |
| **Task-04** | 新功能线收口（N-01~N-05） | self_learn_guidance/ 8 文件、shadow_track 系列、config/scheduler_config_v8.json | 无 | 与 Task-02 合并文件批次 |
| **Task-05** | BLE001 分类台账（B-01） | 全库 834 处扫描 → docs/audit/ble001_classification_20260912.md | Task-01~04 任一完成后可启动 | 只读扫描，不互斥 |
| **Task-06** | BLE001 治理实施（B-02~B-05） | 全库按台账模块分组 | Task-05 | 按模块拆分 6~8 个子任务并行，子任务间文件不重叠 |
| **Task-07** | 时区工具与全库替换（TZ-01~TZ-04） | 新建 time_utils.py；全库 DTZ 调用点；落盘时间戳 | 无 | 独立全库并行；与 Task-06 无文件重叠 |
| **Task-08** | C-11 去重 + v2 遗留收尾（D-04/D-09 内部重构） | security.py / auto_scheduler_v8.py（仅内部）| 无 | 独立 |
| **Task-09** | 测试补充（T-01~T-04） | tests/unit/test_time_utils.py 等；scripts/daily_check.py 修复 | Task-02/05/07 完成后 | 依赖前序代码稳定 |
| **Task-10** | 全量验证与评分（T-05 + Gates 1~5 报告） | reports/daily/*、docs/audit/gate_verification_v3_*.md | 全部 | 收尾串行 |

**依赖关系图**

```
Task-01 安全  ------\
Task-02 留痕  ------+---> Gate 1 ---+--> Task-05 台账 --> Task-06 BLE001 --> Gate 2
Task-03 死代码 -----/                |
Task-04 新功能线 ---/                |
Task-07 时区  ------------------------+---> Task-07 完成 --> Gate 3
Task-08 遗留  ------------------------+
                                      +--> Task-09 测试 --> Task-10 评分 --> Gate 5
（Task-05 只读可在 Gate 1 前并行启动扫描）
```

---

## 7. 验收标准（可量化，通过/不通过）

### Phase 1 验收（Gate 1）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-01 | Bandit HIGH 清零 | `venv/Scripts/bandit -r src/ -c .bandit.yaml` | HIGH = 0 |
| V-02 | Bandit MEDIUM 清零或逐项带理由 | 同上 + noqa 抽查 | MEDIUM = 0（含 noqa 附理由） |
| V-03 | BUG 模式 18 项清零 | daily_check「BUG 模式检测」 | 0 项 |
| V-04 | 无 `except Exception: pass` 无留痕 | `grep -rnE "except Exception.*:\s*$" + 下一行 pass | 扫描无「裸 pass」组合 |
| V-05 | 无 `print` 替代 logger（异常路径） | 每日 BUG 检测 | 0 项 |
| V-06 | assert 运行时校验清零 | `grep -rn "assert " src/`（非 `__debug__` 包装） | 0 处运行时断言（测试文件除外） |
| V-07 | F401/F841 清零（src/ + scripts/） | `venv/Scripts/ruff check src/ scripts/ --select F401,F841` | 0 |
| V-08 | pytest 全绿 | `venv/Scripts/python -m pytest tests/ -q` | 0 failed / 0 errors（跳过忽略） |

### Phase 2 验收（Gate 2）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-09 | BLE001 分类台账完整 | 台账行数 + 三档覆盖 834 项 | 100% 覆盖无遗漏 |
| V-10 | BLE001 余量 <= 90 | `venv/Scripts/ruff check src/ --select BLE001` | <= 90（降幅 >= 89%） |
| V-11 | noqa 附理由 100% | 抽查 20 处 `# noqa: BLE001` | 每处含理由注释，0 空 noqa |
| V-12 | 热路径 5 模块优先治理 | 台账标注优先级完成 | 优先级 P0 档 100% 处理 |

### Phase 3 验收（Gate 3）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-13 | DTZ* 族清零 | `venv/Scripts/ruff check src/ --select DTZ` | 0 |
| V-14 | time_utils 单测通过 | `pytest tests/unit/test_time_utils.py` | 100% pass |
| V-15 | 落盘时间戳带时区 | 抽样 10 个 json/jsonl 时间字段 | 100% 含 +08:00 或 Z |
| V-16 | 无裸 `datetime.now()`/`utcnow()` | `grep -rnE "datetime\.(now|utcnow)\(\)" src/` | 0（time_utils 内部除外） |

### Phase 4 验收（Gate 4）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-17 | self_learn_guidance 无 lint（默认子集） | `venv/Scripts/ruff check src/core/self_learn_guidance/` | 0 |
| V-18 | shadow_track 系列无 lint（默认子集） | `venv/Scripts/ruff check src/core/analysis/shadow_*` | 0 |
| V-19 | 设计守卫全绿 | `venv/Scripts/python scripts/validate_shadow_track_design.py` | 28/28 |
| V-20 | K5 训练通道保持 OFF | `config/scheduler_config_v8.json` | `k5_training_enabled=false` |
| V-21 | L1 软偏置可观测台账 | `logs/direction_cards/` 最新日期文件存在且含合规模板 | ANY 卡或 rejected 行 |

### Phase 5 / 全量验收（Gate 5 + 通用）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-22 | daily_check 健康评分 >= 85 | `venv/Scripts/python scripts/daily_check.py` | 评分 >= 85/100 |
| V-23 | 全量 ruff 余量 <= 300 | `venv/Scripts/ruff check src/`（0.16.0 口径） | <= 300（自 1861 降幅 >= 84%） |
| V-24 | Critical/Major 无新增 | Phase 完成后重扫 bandit + BUG | 0 新增 |
| V-25 | 预测结果不变性 | 修复前后 `pl5_daily.py --dry-run` 对比 top_k | top_k 集合差异 <= 1（仅时区/日志类改动时差异应为 0） |
| V-26 | 日循环可完整执行 | `pl5_daily.py --dry-run` | 16 步全完成 |
| V-27 | git 提交可审查 | `git log --oneline` | 每 Task/编号独立 commit，message 带 Spec 编号 |
| V-28 | 无调试残留 | `grep -rn "breakpoint()\|pdb\." src/` | 0 |
| V-29 | 历史 4 失败核销 | `pytest --lf` + daily_check 历史比对 | 4 用例已修复或明确归类 |
| V-30 | 无新增强制回归 | `pytest tests/ -q` | 与 09-12 基线 603 通过一致或增加 |

---

## 8. 文档产出要求

### 8.1 接口文档

| 文档 | 范围 | 格式 | 产出时机 |
|------|------|------|----------|
| time_utils 使用说明 | now_utc8/parse_iso_aware/to_utc8 三个函数 | docstring + README 段 | Phase 3 |
| BLE001 分类台账 | 834 项三档 + 理由 | docs/audit/ | Phase 2 启动前 |
| Gate 验证报告 ×5 | 各 Gate 命令输出 | docs/audit/gate_verification_v3_<n>.md | 各 Gate |
| 最终评审报告 | 全部修复与遗留清单 | 交付总结 | Phase 5 |

### 8.2 代码注释

| 约束 | 规则 |
|------|------|
| 模块级 docstring | 新建/大改文件必须有，列出职责与关键类 |
| 公共方法 docstring | Args / Returns / Raises |
| 安全注释 | 安全修复注明风险与缓解 |
| noqa 理由注释 | 每条 noqa 必须一行说明 |
| 为什么注释 | 非显然修改写「为何改」而非「改了啥」 |

### 8.3 调用示例

```python
# time_utils 使用（唯一时区入口）
from src.core.utils.time_utils import now_utc8, parse_iso_aware, to_utc8

ts = now_utc8()                      # 2026-09-12T08:17:37+08:00
dt = parse_iso_aware("2026-09-12 22:00:00")  # naive 视为东八区
assert to_utc8(dt).tzinfo is not None

# BLE001 合理保留范式（禁止裸 pass）
try:
    model = load_model(path)
except Exception as e:  # noqa: BLE001 -- 模型格式多样，加载失败统一走重建路径
    logger.warning("model load failed, will rebuild: %s", e)
    model = build_default()

# MD5 一致性指纹（非安全用途）
import hashlib
fp = hashlib.md5(data, usedforsecurity=False).hexdigest()

# HuggingFace revision 锁定
from_pretrained(model_id, revision="v1.2.0", local_files_only=False)

# 决策验证
venv/Scripts/ruff check src/ --select DTZ,BLE001,F401,F841 --statistics
venv/Scripts/python -m pytest tests/ -q
venv/Scripts/python scripts/daily_check.py
```

---

## Spec 疑问清单

以下问题需要用户逐条确认后，方可进入代码实现阶段：

### Q-01: ruff 版本口径（影响全部验收数字）
**问题**：`venv/Scripts/ruff` 为 0.16.0，对 `src/` 实测 1861 项（BLE001 834 / DTZ005 456 / RUF012 97 / RUF013 73 / I001 64 / B008 40 / G201 26 ...）；PATH 中的 ruff 0.15.7 对同样输入仅报 82 项（E402 203 总口径 355 含 scripts）。两版本默认规则集差异导致「ruff 清零」无法定义。
**需确认**：
1. 验收口径锁定 venv 0.16.0（与 daily_check 一致）是否认可？
2. pyproject.toml 是否接受显式 `select` 子集（如 `E,F,DTZ,BLE001,UP,RUF,B` 等），将「未选中的规则」排除在验收外，还是要求「全部默认规则 0」？
3. 若选全部默认规则，1861 -> 0 需接受更大工作量与回归风险，是否接受？

### Q-02: pl5_intelligent_system.py 处置（D-14 延续）
**问题**：v2 D-14 建议替换为 3 行转发脚本。该文件已标废弃但保留兜底入口。
**需确认**：替换为转发脚本 / 直接删除 / 继续保留现状？

### Q-03: auto_scheduler_v8.py 拆分（M-51/D-15）
**问题**：6731 行单文件是最大架构债，但拆分高风险。
**需确认**：
1. 本期仅内部重构（常量/去重），文件拆分推迟到独立迭代——是否认可？
2. 若坚持拆分，目标模块结构（scheduler_core / task_handlers / strategy_fusion / verification）是否采纳？

### Q-04: 错误类体系统一（M-48/D-07）
**问题**：三套错误类体系并存是 v2 遗留 Major，但统一需改全库导入路径。
**需确认**：本期是否执行统一？以 `error_handler.py` 为基类 + re-export 兼容，还是完全跳过？

### Q-05: 测试覆盖率目标
**问题**：v2 设 60% 通过率目标已达成（603/604）；实际「代码覆盖率」未测量（pytest-cov 已装）。
**需确认**：本期是否引入覆盖率门槛（如 `--cov` >= 60%）？还是维持通过率口径？

### Q-06: daily_check 健康评分目标
**问题**：当前 0/100 主要由 ruff（1861）、bandit、BUG 模式拉低；其中 ruff 大头 BLE001/DTZ 无法一夜清零。
**需确认**：目标定为「评分 >= 85/100」还是「9 项检查 >= 8 项 pass」？两者不同等价。

### Q-07: 预测结果不变性 vs 随机种子（D-11）
**问题**：V-25 要求预测结果差异 <= 1；但 v2 D-08 随机种子策略若执行会改变模型初始化路径，与不变性天然冲突。
**需确认**：本期保守策略（种子不动、不变性严格 0 差异）是否认可？种子策略整体推迟？

### Q-08: self_learning.py direction 字段
**问题**：v2 C-20 主张 `mk.get("direction")` 改为 `"trend"`；但 09-12 实测 `self_learning.py:2370` 仍为 `info.get("direction", "mixed")` 且 daily_check 已不报错——疑似该字段另有消费方，或 v2 改法已被新功能（direction_arbiter 第 11 类）合法占用。
**需确认**：该字段保持现状（若为 direction_arbiter 合法输出）/ 仍按 v2 改 `trend`？

### Q-09: shadow-track 功能演进
**问题**：shadow-track 默认全 OFF，Leg B 写回是 warn-only。功能完整度与是否应纳入本期验收 V-19 守卫。
**需确认**：本期保持 OFF + 守卫回归，是否认可？还是要求启用某项？

### Q-10: feature_strategy_manifest.json 悬挂
**问题**：ARCH 核实：`emit_training_manifests` 产出后无任何生产消费方（悬挂文档）。
**需确认**：补消费方（工作量 2~3 天）/ 标记悬挂不处理 / 加入 Out-of-Scope？

### Q-11: 历史 4 个 pytest 失败
**问题**：09-11 daily_check 报「604 收集 / 602 通过 / 4 失败」，报告正文却写「无发现问题」（占位 bug）；09-12 实测已全绿（603 通过 / 2 跳过 / 0 失败）。
**需确认**：是否认可按「历史误报/已修复」核销（T-04 会修复报告占位 bug）？origin 4 个失败用例是否需要逐一溯源？

### Q-12: 已有两份旧 Spec 文件处置
**问题**：`PL5_系统全面重构优化_SDD_Spec.md`（v1）与 `PL5_全面代码审查_SDD_Spec_v2.md`（v2）仍在仓库。
**需确认**：保留作历史 / 归档到 docs/archive / 删除？（推荐保留 + 归档）

### Q-13: noqa 政策
**问题**：BLE001 与 Bandit LOW 多项客观上属误报或合理设计（如 `B105 'None'`、`B403 import pickle 但仅白名单使用`）。
**需确认**：接受「noqa + 理由注释」方式保留，还是强制代码级规避（改写实现消除告警）？

### Q-14: 时区口径固定为东八区
**问题**：所有时区修复将写死 `Asia/Shanghai`。若机器时区变更（如迁移服务器），代码与 cron 将错位。
**需确认**：写死东八区（简单，当前唯一部署）还是读取环境变量（如 `PL5_TZ`，默认 Asia/Shanghai）？

### Q-15: 实施节奏
**问题**：v1/v2 实施均被任务中途停止（历史卡点：requirementwrite 失败、用户手动终止）。
**需确认**：本次从 Gate 1（P0）开始逐 Gate 推进并每 Gate 汇报，还是整段实施后一次性汇报？

---

> **文档结束**
>
> 本 Spec v3.0 为评审就绪状态。请逐条审阅 8 部分结构与 15 个疑问清单；确认后按 Task-01 → Gate 1 顺序进入代码实现阶段。疑问 Q-01（ruff 口径）与 Q-15（节奏）建议优先确认，因为它们影响全部验收数字与实施方式。