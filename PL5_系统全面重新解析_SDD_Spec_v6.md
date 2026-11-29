# PL5 排列五预测系统 — 系统全面重新解析与最优优化方案 SDD Spec v6.0

> **文档版本**: v6.0
> **修订时间**: 2026-09-15
> **状态**: 待评审
> **解析口径**: 全部结论来自 **2026-09-15 对 F:\PL5 工作区现行文件（HEAD=16c6c59）的实测**，与长期记忆/历史缓存无关；量化基线统一使用 venv 口径（Python 3.12.9 / ruff 0.16.0 / bandit 1.9.4 / pytest 9.1.1）。
>
> **与 v5 的关系声明**: 本文**不是 v5 的补丁**。v5（2026-09-13）的 Phase 0–4 已在实现阶段大部分落地（ruff 政策、CI 对齐、lint 债务盘点、src/ai 归档标注、自学习 P-1~P-7/O-8、RVR 审计闭环），本文基于**实施后的现行工作树**重新解析，是 v6 新基线：
>
> | 维度 | v5 基线（09-13） | v6 实测（09-15） | 结论 |
> |------|------|------|------|
> | ruff 默认口径 | src=3（RUF100）/ scripts=0 | **src=0 / scripts=0（All checks passed）** | ✅ 已清零 |
> | bandit | HIGH=0 / MEDIUM=0 / LOW=68 | HIGH=0 / MEDIUM=0 / LOW=69 | ✅ 维持 |
> | pytest tests/unit | 388 passed / 1 skipped | **421 passed / 1 skipped**（+33 用例） | ✅ 提升 |
> | git 分支 | 0 提交、720 文件全 staged | **7 提交（09-14/15）；工作区 835 项变更（493A/211AM/125??/3D/3MM）** | ⚠️ 新恶化 |
> | 巨型文件 | auto_scheduler_v8 6168 行 | **6927 行（+759，+12.3%）** | ⚠️ 持续膨胀 |
> | CI | flake8/black/isort 双轨 | **已统一 ruff（`ruff check src scripts`）** | ✅ 已落地 |
> | ruff.toml | 无 [lint] select | **select=E4,E7,E9,F,I,W,RUF100；ignore=D,ANN** | ✅ 已落地 |
> | config | 9 套 json | **11 套 json** | ⚠️ 需增量 |

---

## 1. 项目/功能概述

### 1.1 功能名称

PL5 系统全面重新解析与最优优化 v6.0（2026-09-15 实施阶段后新基线的全量重解析）

### 1.2 一句话目标

以 2026-09-15 现行工作树为唯一事实源，在**质量门禁全绿（ruff=0 / bandit 0/0 / unit 421 通过）**的既成基线上，把优化重心从"清零数字"转向"**结构治理（巨型文件膨胀遏制）+ 工程纪律（git 基线收口）+ 门禁强化（防回潮）**"，输出可评审、可并行、验收可量化的 SDD Spec v6。

### 1.3 业务背景

PL5 是排列五彩票号码预测系统：**6 模型融合**（Stacking + HMM + Copula + BSTS + Mamba + iTransformer，`base_weights=[0.25,0.15,0.15,0.10,0.15,0.20]`）经 **16 步日循环流水线**完成「数据采集→特征工程→模型训练→融合预测→邮件推送→闭环反馈」。16 步主链任务名（`auto_scheduler_v8.py` L602-647 实测，与 v5 一致）：

```
data_fetch → reconcile_archive → evaluation → optimization → training → self_evolve →
incremental_training → first/second/third_prediction_verification →
deep_strategy_optimization → prediction_preview → final_prediction →
final_prediction_verification → pre_sale_prediction → send_report
```

可选插链：`continuous_review`（默认开，可插 data_fetch 后或 send_report 前）、`research_sweep` / `signal_gate_sweep` / `horizon_drift_sweep`（默认关）。

**系统结构（2026-09-15 实测）**：

| 态 | 构成 | 规模（实测） | 契约关系 |
|----|------|------|----------|
| A. 生产业务链 | `src/app`(5) `src/core`(161) `src/tools`(9) `src/agents`(16) `src/research`(12) `src/platforms`(2) `src/utils`(4) | 209 文件 / 95,357 行 | 日循环热路径唯一入口 |
| B. 寄生框架层 | `src/ai`（api/security/performance/orchestrator 等） | 41 文件 / 14,033 行 | **生产引用=0（grep 复核通过）**；README 已归档声明 |
| C. 工具/巡检层 | `scripts/`（daily_check、pre_cycle_deep_audit、utility 等） | 132 文件 | 巡检/运维 |

**本期重解析核心发现（相对 v5）**：

1. **巨型文件持续膨胀（最高优先风险 S-01）**：6 个巨型文件两日内全部正增长——`auto_scheduler_v8.py` 6168→**6927**（+759）、`enhanced_predictor.py` 4228→**4797**、`self_learning.py` 3764→**4319**、`application_tools.py` 2470→**2837**、`engineer.py` 2462→**2813**、`advanced_sequence.py` 1898→**2276**（+19.9%）。v5 的"职责图+轻重构"未遏制增长，结构债务增速 > 清偿速度。
2. **git 工作区卫生恶化（G-01）**：835 项变更未收口（493 A / 211 AM / 125 ?? / 3 D / 3 MM）；**211 项处于"已 staged 提交后又修改"的半提交态（AM）**，破坏"提交即快照"语义，任何回滚/基线操作失去参照。
3. **质量门禁全绿（Q-01~Q-03）**：ruff 默认口径 0、bandit HIGH/MEDIUM=0、unit 421 passed/1 skipped——v5 的 Phase 1/2 目标已达成，风险从"数字清零"转移为"**防回潮**与**覆盖深度**"。
4. **自学习专项部分落地（L-01）**：P-1 research_lock 启用、P-2~P-7 可达性修复、O-8 台账清源、audit-gate RVR 闭环均已提交（git log 实证）；v5 Q-10~Q-18 剩余项状态待用户确认（见疑问清单 Q-04/Q-05）。
5. **根目录 40 个 scratch 文件（G-02）**：`_dtz_*`、`_orig_*`、`_fix_*`、`54d93d5`、`__probe__.log` 等分析残留未纳入 .gitignore。

---

## 2. 功能范围 In-Scope / Out-of-Scope

### 2.1 In-Scope — 本次需要实现的功能清单

| 编号 | 项 | 说明 | 依据/目标 |
|------|----|------|-----------|
| IN-01 | **git 基线收口与仓库卫生** | 835 项变更按四类收口：(a) 已完成修复的 staged 内容补提交为基线 commit；(b) 211 项 AM 差异复核后补齐提交；(c) 125 项 untracked 甄别（业务文件入库 / scratch 文件 gitignore）；(d) 40 个 scratch 文件（`_dtz_*`/`_orig_*`/`_fix_*`/`54d93d5`/`__probe__.log`）加入 .gitignore 并清理 | 消除"无干净基线"状态，后续 Task 有可回滚锚点；G-01/G-02 |
| IN-02 | **巨型文件增量拆分治理** | 采用"**区段冻结 + 增量拆分**"：识别 6 个巨型文件的稳定区段（如 auto_scheduler_v8 的注册/执行/自愈/历史四大区），将可独立逻辑**搬迁**到新子包（`src/app/scheduler/`），**只搬迁不改逻辑**；同时建立"新代码强制外迁"纪律——老文件后续**只减不增**；不改动主链崩溃恢复语义 | S-01；延续 v5 X-04 的保护目标，但把"不拆分"升级为"受控拆分" |
| IN-03 | **CI 门禁强化** | 新增两级门禁：巨型文件行数门禁（>阈值变更阻断并提示拆分，阈值见 Q-03）+ AM 半提交门禁（`git diff --cached --name-only` 与 `git status` 交叉检测）；提交信息规范校验 | 防 S-01/G-01 回潮；低成本高纪律收益 |
| IN-04 | **质量基线固话与补测** | ruff=0 / bandit 0/0 / unit ≥421 作为回归锚；补充调度器关键路径单测（任务注册顺序、依赖门控、失败自愈、is_missed 标记）| 防回潮；Q-02 |
| IN-05 | **自学习专项遗留收口（待 Q-04/Q-05）** | 逐项确认 v5 Q-10~Q-18 状态（已实施/取消/后置），未完成项按决策实施或明确后置并有跟踪 | L-01；与 `self_learning_audit_20260913.md`、`recheck_v5_round5_20260914.md` 对齐 |
| IN-06 | **编码规范单一权威落地** | 评审《PL5 Python 编码规范报告 v1.0》，定稿后作为 ruff 政策、注释、提交规范、安全红线的唯一引用源，固化到 CI/文档 | 用户新需求；Q-07 |
| IN-07 | **配置与文档增量更新** | config 11 套 json 的"配置项→读取方"清单增量（v5 为 9 套）；README/文档失真复核；产出《遗留状态总表》| C-01；持续一致性 |

### 2.2 Out-of-Scope — 明确列出本次不实现的内容

| 编号 | 排除项 | 排除理由 |
|------|--------|----------|
| X-01 | `--select ALL` 全量债务清零（盘点口径 34,818+13,084） | 主体为 D/ANN/unicode 风格类，成本远高于收益；只盘点不清理（双口径铁律） |
| X-02 | 新增/调整预测模型、6 模型融合权重或融合策略 | 核心业务不变，权重调整需独立科研流程 |
| X-03 | 解除 `enhanced_predictor.py` 段 3 短路与主链排序变更 | ARCH 铁律：永久禁止 |
| X-04 | 巨型文件**一次性文件级拆分**（本轮仅受控增量拆分） | 一次性拆分影响崩溃恢复语义与 6927 行调度器稳定，需独立评审 |
| X-05 | 更换数据源/采集逻辑、SQLite→PostgreSQL、知识图谱 Schema 变更 | 数据链路与存储现状正常 |
| X-06 | RL 功能扩展、K5 训练通道开启、随机种子全局策略化、signal_gate 默认开启 | 独立改进项，保持默认 OFF |
| X-07 | 前端重构、Docker 部署变更、`src/ai` 内新功能 | 现有基础设施够用，后置迭代 |
| X-08 | 业务报告内容本身（预测报告、daily 日报文本） | 本 Spec 只产出工程治理，不改变业务输出 |
| X-09 | `log_manager.py` 5 处 print 改 logger | 2026-09-09 警示牌铁律：会触发日志轮转无限递归事故 |
| X-10 | 解除 `hard_set_enabled` / `k5_training_enabled` 恒 false 硬编豁免 | 客户铁律（P-8 已文档化：`docs/audit/p8_k5_l2_exemption_maintained.md`） |

---

## 3. 需求与行为规约

### 3.1 主流程

```
Phase 0  基线收口（IN-01）: 835 项变更四类收口 + scratch 清理 + .gitignore 补充
   +-- Gate 0: 工作区变更 = 0（或已申报的待决 < 10）；已有可回滚基线 commit
Phase 1  结构治理（IN-02）: 巨型文件区段识别 → 搬迁映射 → 增量拆分（只搬不改）
   +-- Gate 1: auto_scheduler_v8.py 行数不再增长；新模块单测通过；主链 dry-run 不回归
Phase 2  门禁强化（IN-03）: CI 增行数门禁 + AM 门禁 + 提交规范校验
   +-- Gate 2: 构造超标用例 → CI 正确阻断；门禁脚本本地实测通过
Phase 3  质量固话（IN-04）: 基线回归 + 调度器关键路径补测
   +-- Gate 3: ruff=0 / bandit 0/0 / unit ≥ 421（0 failed）
Phase 4  自学习收口（IN-05，待 Q-04/Q-05）: 状态总表 + 按决策实施
   +-- Gate 4: Q-10~Q-18 逐项有明确状态；若实施则对应单测通过
Phase 5  编码规范落地（IN-06）: 规范报告定稿 → CI/文档引用固化
   +-- Gate 5: 规范与 ruff.toml/pytest.ini/ci-cd.yml 引用一致
Phase 6  终验交付: Gate 0~5 全量复验 + 交付报告 + 遗留状态总表
   +-- Gate 6: 验收项 V-01~V-16 全部通过（按 Q 决策置 N/A 者除外）
```

### 3.2 分支场景 / 异常边界场景

| 场景 | 触发条件 | 预期行为 |
|------|----------|----------|
| 基线收口冲突 | 835 项中 AM 差异与既有提交语义冲突 | 按"已完成修复优先"复核差异；冲突区以主链文件为准，先只读分析后写 |
| 拆分搬迁回归 | 新子包引入 ImportError / 循环导入 | 搬迁前 `grep` 全量引用并生成映射表；搬后入口冒烟 + unit 回归 |
| 拆分破坏崩溃恢复 | 搬迁改动任务状态机语义 | **只搬迁不改逻辑铁律**；涉及状态机区段不搬（保留原位加区段标记） |
| 行数门禁误报 | 合法大文件（如模型卡）被拦 | 门禁白名单机制 + 人工评审豁免（每条留痕） |
| AM 半提交回潮 | 提交后又改同一文件 | CI/本地 pre-commit 检测阻断；规范文档明令禁止 |
| 自学习项状态不明 | Q-10~Q-18 部分无审计结论 | 以 `self_learning_audit_20260913.md` + `delivery_v5_selflearn_20260913.md` 为准归类，缺失项标"待决策"入状态总表 |
| 全量 pytest 耗时 | 无 pytest-timeout，全量约 14 min | 回归锚以 tests/unit 为准（已实测 156.7s）；全量按既有 CI/日循环承担 |
| scratch 文件复活 | 新分析再次产生 `_dtz_*` 等 | .gitignore 覆盖模式 + 收口报告复查 `git status --short` |

### 3.3 输入定义

| 输入项 | 类型 | 必填 | 说明 | 示例 |
|--------|------|------|------|------|
| 基线文件树 | git+fs | 是 | 现行工作区 HEAD=16c6c59 全部内容 | 分支 `fix/dtz-stage1-nonhotpath`，7 提交 |
| git 工作区状态 | git | 是 | 835 项变更四分类（A/AM/??/D/MM） | 493 A / 211 AM / 125 ?? |
| ruff 默认口径 | binary | 是 | `ruff check src/ scripts/`（ruff.toml 生效） | 0 errors |
| bandit 口径 | binary | 是 | `bandit -r src -c .bandit.yaml -q` | HIGH=0 / MEDIUM=0 / LOW=69 |
| pytest 口径 | binary | 是 | `pytest tests/unit -q` | 421 passed / 1 skipped |
| 巨型文件行数 | 实测 | 是 | 6 个巨型文件当前行数与区段识别 | auto_scheduler_v8=6927 行 |
| 历史审计结论 | doc | 是（引用） | self_learning_audit / recheck_v5_round5 / delivery_v5 | 仅作状态归类依据，**不作代码事实** |
| 需求澄清项 | decision | 是 | 疑问清单 Q-01~Q-08 | 见文末 |

### 3.4 输出定义

| 输出项 | 类型 | 说明 | 示例 |
|--------|------|------|------|
| Spec v6.0 + 疑问清单 | .md | 本八段式 Spec | `PL5_系统全面重新解析_SDD_Spec_v6.md` |
| Python 编码规范报告 | .md | 编码规范单一权威源 | `PL5_Python编码规范报告_v1.md` |
| 基线收口报告 | .md | 835 项四类收口清单与回滚锚点 | `docs/audit/git_baseline_20260915.md` |
| 巨型文件拆分映射 | .md | 区段→新模块映射 + 引用清单 | `docs/audit/big_file_split_map_<date>.md` |
| 门禁脚本 | .py/.yml | 行数门禁 + AM 门禁 | `.github/workflows/ci-cd.yml` 增步 |
| 遗留状态总表 | .md | 自学习 Q-10~Q-18 逐项状态 | `docs/audit/open_items_20260915.md` |
| 交付报告 | .md | 全部修复/遗留/待决清单 | `docs/audit/delivery_v6_<date>.md` |

---

## 4. 架构 & 技术约束

### 4.1 技术栈（2026-09-15 venv 实测）

| 层 | 技术 | 版本 | 状态 |
|----|------|------|------|
| 语言 | Python | 3.12.9（venv；系统 3.13.13 仅作旁路） | 已确认 |
| Lint（本地+CI 同一口径） | ruff | 0.16.0，`select=E4,E7,E9,F,I,W,RUF100`，`ignore=D,ANN` | 已确认；扩展规则集待 Q-02/编码规范评审 |
| 安全扫描 | bandit | 1.9.4，`-c .bandit.yaml` | 已确认 |
| 测试 | pytest | 9.1.1（无 pytest-timeout） | 已确认 |
| 格式化 | black（line-length=100, py312）/ isort | pyproject.toml | 已确认（非 CI 门禁） |
| ML | scikit-learn / PyTorch / TensorFlow(Keras) | requirements-lock.txt | 已确认 |
| Web | FastAPI（仅 `src/ai/api.py`，非生产链） | — | 已确认（双系统，归档态） |
| 数据库 | SQLite3（knowledge_graph/graph.db、data/users.db） | 内置 | 已确认 |
| 调度 | auto_scheduler_v8（自研） | 源内 **6927 行**（本期拆分对象） | 已确认 |
| CI | GitHub Actions：`ruff check src scripts`（main push/PR） | — | 已确认（v5 Q-04 已闭环） |

### 4.2 数据库 / 存储（沿用 v5，本期不新增）

SQLite（graph.db/users.db）、JSONL（merit_ledger/direction_cards/经验回放，时间戳带 +08:00）、.pkl（仅 RestrictedUnpickler/SafeUnpickler）、.json（原子写 atomic_write_json）、data/raw .txt。**禁止裸 pickle，禁止裸 datetime.now()（统一 now_utc8()）**。

### 4.3 外部依赖

- 数据源 `https://data.17500.cn/pl5_asc.txt`（HTTPS 主源 + 内容校验回退）
- smtp.qq.com 邮件推送（凭证仅 .env，禁入库）
- HuggingFace 模型下载（revision 锁定）
- 跨工作区进程扫描器：`pl5_daily.py` 隐名入口铁律（不得在命令行暴露 main.py 等标识符）
- venv 为唯一验收环境

### 4.4 编码约束（2026-09-15 实测固化）

| 约束 | 规则 | 依据 |
|------|------|------|
| 目录 | 生产链改动限定 `src/app|core|tools|agents|research|platforms|utils`；新子包 `src/app/scheduler/`（IN-02）；审计报告 `docs/audit/` | 增量原则 |
| 命名 | snake_case / PascalCase / UPPER_SNAKE；禁拼音、禁内置名遮蔽 | PEP 8 + 编码规范报告 |
| 禁止项 | 裸 pickle/load、eval/exec、空 noqa、无留痕 `except: pass`、模块级 basicConfig、print 代替 logger（log_manager.py 例外）、`--unsafe-fixes` | 安全/可观测 |
| ruff 纪律 | 默认口径 CI 门禁；noqa 必须带理由；RUF100=0 | 防屏蔽滥用 |
| 性能/结构 | 老巨型文件**只减不增**（新增代码强制外迁）；单函数 ≤200 行、圈复杂度 ≤15（后续推进） | 遏制 S-01 |
| 安全 | 敏感文件 0o600；API 错误不泄露 str(e)；凭据仅 .env；网络请求带超时 | 防护 |
| 文件互斥 | 同一文件同一时刻仅一个 Task 修改 | 并行安全 |
| 提交 | 禁止 AM 半提交态；每个 Task 独立 commit，message 标注 Spec 编号 | 可追溯 |

---

## 5. 已做出的关键技术决策

| 编号 | 决策项 | 决策 | 理由 | 状态 |
|------|--------|------|------|------|
| D-01 | v6 基线口径 | 以 2026-09-15 HEAD=16c6c59 为唯一事实源；v5 实施成果（ruff 政策、CI 对齐、P-1~P-7/O-8、RVR 闭环）作为**既成事实**纳入基线，不回退 | 避免"重复审计已审计项"，聚焦增量风险（S/G/Q/C/L） | 已确认 |
| D-02 | 巨型文件治理策略 | 从"职责图+轻重构"升级为"**区段冻结 + 增量拆分**"：稳定逻辑搬迁至新子包（只搬不改），老文件只减不增，状态机与崩溃恢复区段不搬（原位标注） | 两日 +10~20% 膨胀证明原策略未遏制增长；一次性拆分风险过高（延续 X-04 保护） | 已确认 |
| D-03 | 行数门禁 | CI 对超阈值巨型文件变更阻断并提示拆分；白名单+人工评审豁免机制（每条留痕）；阈值见 Q-03 | 从工具层强制"只减不增"纪律 | 待 Q-03 |
| D-04 | git 收口 | 835 项四类收口（staged 补齐提交 / AM 差异复核 / untracked 甄别 / scratch 清理），收口后建立唯一基线 commit；分支策略见 Q-01 | 消除"无干净基线"与 AM 半提交态 | 待 Q-01 |
| D-05 | 质量锚定 | ruff=0 / bandit 0/0 / unit ≥421（0 failed）为回归锚；新增调度器关键路径断言测试（任务注册顺序、依赖门控、自愈、is_missed） | 门禁全绿后防回潮 + 补覆盖深度 | 已确认 |
| D-06 | 编码规范单一权威 | 以《PL5 Python 编码规范报告 v1.0》为唯一编码规范源，评审定稿后 ruff.toml/pytest.ini/ci-cd.yml/提交规范统一引用 | 用户新需求；消除规范散落 | 待评审（Q-07） |
| D-07 | 自学习遗留 | 不重复审计已完成的 P-1~P-8；v5 Q-10~Q-18 余项**先出状态总表再按决策实施**（逐项：已实施/取消/后置+跟踪） | 已有 3 份审计/交付报告，避免重复劳动 | 待 Q-04/Q-05 |
| D-08 | 配置增量 | config 11 套清单增量更新（v5 9 套 + email_config 2 套），不重写既有 config_sources_20260912.md，出增量附录 | 持续一致性 | 已确认 |

---

## 6. 任务拆解（支持多 Agent 并行）

> 互斥原则：同一文件同一时刻仅一个 Task 触碰。Task-02 与 Task-01 的文件区（src vs git 全库）通过"Task-01 收口完成后 Task-02 才启动"串行；Task-02 内部按子包分区并行。

| Task | 职责 | 目标文件清单 | 前置依赖 | 互斥声明 |
|------|------|--------------|----------|----------|
| **Task-01** | git 基线收口与仓库卫生（IN-01，需 Q-01）：835 项四类收口 + scratch 清理 + .gitignore 补充 + 基线 commit | 全库（收口 commit）；`.gitignore`；`docs/audit/git_baseline_20260915.md` | 无 | **唯一写 git 的 Task** |
| **Task-02** | 巨型文件增量拆分（IN-02）：auto_scheduler_v8 区段识别与搬迁映射 → 新建 `src/app/scheduler/` 子包（只搬不改）→ 入口冒烟 | `src/app/scheduler/**`（新）；`auto_scheduler_v8.py`（搬迁+标注）；`docs/audit/big_file_split_map_<date>.md`；tests 新增 | Task-01 | 主链文件唯一持有 |
| **Task-03** | CI 门禁强化（IN-03，需 Q-03）：行数门禁 + AM 半提交门禁 + 提交规范校验 | `.github/workflows/ci-cd.yml`；`scripts/lint/big_file_gate.py`（新）；`scripts/lint/am_gate.py`（新） | Task-01 | CI 与 scripts/lint 唯一持有；与 Task-02 无文件重叠 |
| **Task-04** | 质量回归与补测（IN-04）：基线全量回归 + 调度器关键路径单测 | `tests/unit/test_scheduler_chain.py`、`test_scheduler_recovery.py`（新，≤2 文件）；`docs/audit/pytest_baseline_20260915.md` | Task-02 | tests/ 新增，不碰既有 27 个 unit 文件 |
| **Task-05** | 自学习遗留收口（IN-05，需 Q-04/Q-05）：状态总表 + 未完成项按决策实施（对应单测） | `docs/audit/open_items_20260915.md`；按决策触及 `src/core/self_learning.py`、`config/scheduler_config_v8.json` 等（区间限定） | Task-04 | 与 Task-02 的 self_learning 区段串行错峰 |
| **Task-06** | 编码规范落地（IN-06，需 Q-07）：规范报告评审定稿 → ruff.toml/pytest.ini/ci-cd.yml 引用固化 | `PL5_Python编码规范报告_v1.md`（评审修订）；`ruff.toml`（如需）；`docs/audit/coding_standards_landing_<date>.md` | Task-03 | ruff.toml 唯一持有；与 Task-03 的 CI 文件串行 |
| **Task-07** | 配置与文档增量（IN-07）：config 11 套清单增量附录 + README 复核 + 遗留状态总表 | `docs/audit/config_sources_20260915_append.md`；README.md（如失真复核需修）；`docs/audit/open_items_20260915.md` | Task-01 | config/ 只读 + 写文档 |
| **Task-08** | 终验与交付（Gate 0~5 复验 + 交付报告） | `docs/audit/gate_verification_v6_*.md`；`docs/audit/delivery_v6_<date>.md` | 全部 Task | 收尾 |

**依赖关系图**

```
Task-01 基线收口
   ├─► Task-02 拆分 ──► Task-04 回归 ──┐
   │                                   ├─► Task-08 终验（Gate 0~5）
   ├─► Task-03 门禁 ──► Task-06 规范 ──┤
   ├─► Task-07 配置/文档 ──────────────┤
   └─► Task-05 自学习收口（Q-04/Q-05）─┘
```

---

## 7. 验收标准（可量化，通过/不通过）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-01 | git 基线存在且工作区干净 | `git log --oneline -3` + `git status --short` | 存在基线 commit（含原 835 项）；`git status --short` 变更 < 10（仅申报待决） |
| V-02 | scratch 清理 | `git status --short` + `ls _dtz_* _orig_* 54d93d5 __probe__.log` | 根目录无 scratch 残留；.gitignore 覆盖其模式 |
| V-03 | 巨型文件停止增长 | `wc -l auto_scheduler_v8.py` 前后对比 | 拆分后行数 ≤ 6927 且不再增长；新子包承载全部新增逻辑 |
| V-04 | 拆分后主链不回归 | `pytest tests/unit -q` + 入口冒烟 `python -c "import src.app.auto_scheduler_v8"` | 0 failed；无 ImportError；16 步任务注册顺序断言通过 |
| V-05 | 行数门禁生效 | 构造超阈值分支推 CI（或本地跑门禁脚本） | CI/脚本正确阻断并给出拆分提示；白名单豁免有留痕 |
| V-06 | AM 门禁生效 | 构造"提交后又改"场景跑门禁 | 门禁检测到 AM 半提交态并阻断 |
| V-07 | ruff 默认口径保持 | `ruff check src/ scripts/` | 0 errors |
| V-08 | bandit 保持 | `bandit -r src -c .bandit.yaml -q` | HIGH=0 / MEDIUM=0 |
| V-09 | 单元测试基线上浮 | `pytest tests/unit -q` | ≥ 421 passed / 0 failed（含新增调度器测试） |
| V-10 | 调度器关键路径单测 | `pytest tests/unit/test_scheduler_chain.py tests/unit/test_scheduler_recovery.py` | 覆盖任务注册顺序/依赖门控/失败自愈/is_missed 断言全绿 |
| V-11 | 自学习状态总表（若 Q-04=出表） | 总表存在 | Q-10~Q-18 逐项有"已实施/取消/后置+跟踪"，与 3 份审计报告一致 |
| V-12 | 自学习实施项回归（若 Q-05=实施） | 对应单测 + grep 残留检查 | 实施项单测全绿；无死门/断头路残留（按决策范围） |
| V-13 | 编码规范定稿 | 报告存在 + 引用固化 | `PL5_Python编码规范报告_v1.md` 定稿；ruff.toml/ci-cd.yml 引用其规则集 |
| V-14 | 配置清单增量 | 增量附录存在 | 覆盖 11 套 config，每套 ≥1 读取方（grep 实证） |
| V-15 | 无调试残留 | grep `breakpoint\|\bpdb\b`（白名单外） | 0 |
| V-16 | 交付报告 | 报告存在 | 修复/遗留（X-01~X-10）/待决（Q-01~Q-08 关闭状态）清单齐全 |

---

## 8. 文档产出要求

### 8.1 文档清单

| 文档 | 范围 | 格式 | 时机 |
|------|------|------|------|
| Python 编码规范报告 v1 | 编码规范单一权威源（风格/惯用法/安全红线/门禁/提交规范） | `.md` | Phase 5（待评审 Q-07） |
| git 基线收口报告 | 835 项四类收口清单 + 回滚锚点 | `docs/audit/git_baseline_20260915.md` | Phase 0 |
| 巨型文件拆分映射 | 区段→新子包映射 + 引用清单 + 不搬区段理由 | `docs/audit/big_file_split_map_<date>.md` | Phase 1 |
| 质量基线记录 | pytest/ruff/bandit 实测输出 | `docs/audit/pytest_baseline_20260915.md` | Phase 3 |
| 自学习遗留状态总表 | Q-10~Q-18 逐项状态 | `docs/audit/open_items_20260915.md` | Phase 4 |
| 门禁脚本 | big_file_gate.py / am_gate.py | `.py` | Phase 2 |
| Gate 验证报告 ×6 | 各 Gate 命令输出 + 判定 | `docs/audit/gate_verification_v6_*.md` | 各 Phase |
| 交付报告 | 修复/遗留/待决全清单 | `docs/audit/delivery_v6_<date>.md` | Phase 6 |

### 8.2 代码注释

- 新建/大改文件必须有模块 docstring；公共方法 Args/Returns/Raises + 类型注解保持。
- 安全修复注明风险与缓解；`noqa`/`nosec` 置于报错行 + 一行理由；RUF100 零残留。
- 写"为何改"注释（尤其 Task-02 搬迁与 Task-05 语义改写处）。
- 以上细节以《PL5 Python 编码规范报告 v1.0》§6、§10 为准。

### 8.3 调用示例（验收命令，全部 venv 口径）

```powershell
# Gate 0 - 基线收口核验
git log --oneline -3          # 存在基线 commit
git status --short            # 变更 < 10（无 _dtz_* / _orig_* / 54d93d5 / __probe__.log）

# Gate 1 - 拆分后主链冒烟
venv\Scripts\python -c "import src.app.auto_scheduler_v8; print('ok')"
get-content src\app\auto_scheduler_v8.py | measure-object -Line   # 行数 <= 6927

# Gate 2 - 门禁本地自测
venv\Scripts\python scripts\lint\big_file_gate.py --check
venv\Scripts\python scripts\lint\am_gate.py --check

# Gate 3 - 质量基线
venv\Scripts\ruff check src\ scripts\          # 0 errors
venv\Scripts\bandit -r src -c .bandit.yaml -q  # HIGH=0 / MEDIUM=0
venv\Scripts\python -m pytest tests\unit -q    # >= 421 passed / 0 failed

# Gate 5 - 规范落地核验
grep -n "select" ruff.toml                      # 与编码规范报告 §5 一致
```

---

## Spec 疑问清单（v6.0）

对当前需求与现状，需要您拍板/确认的点（按优先级排序）：

**Q-01（最高优先）：git 基线收口策略**
现状：分支 `fix/dtz-stage1-nonhotpath` 已有 7 个提交（09-14/15），但工作区仍有 835 项变更（493 A / 211 AM / 125 ?? / 3 D / 3 MM），其中 211 项处于 AM 半提交态。
请确认：(a) 在当前分支将 835 项按四类收口并作一个"v6 基线"commit（推荐）？(b) 重开干净分支（如 `main` 合并后新建 `spec/v6`）再收口？(c) 先输出完整四类清单交您人工审定后再提交？

**Q-02：巨型文件拆分范围与深度**
现状：6 个巨型文件两日膨胀 10~20%（auto_scheduler_v8 6927 行最严重）；v5 曾定"不拆分"（X-04）。
请确认：(a) 本期仅拆分 `auto_scheduler_v8.py`（区段冻结+增量拆分，推荐）？(b) 同时拆 `enhanced_predictor.py`/`self_learning.py`？（c) 维持不拆，只加"只减不增"纪律与门禁？

**Q-03：巨型文件行数门禁阈值**
现状：CI 拟增加行数门禁，阈值待定。
请确认：(a) >4000 行阻断并提示拆分（覆盖 TOP6 中 5 个，推荐）？(b) >5000 行（仅 auto_scheduler_v8/enhanced_predictor）？(c) >3000 行（覆盖 TOP6 全部，最严格）？

**Q-04：v5 疑问清单 Q-10~Q-18 的当前状态**
现状：git log 实证 P-1（research_lock）、P-2~P-7（可达性修复）、O-8（台账清源）、RVR 闭环已提交；`delivery_v5_selflearn_20260913.md`、`recheck_v5_round5_20260914.md` 存在。
请确认：Q-10~Q-18（经验回放提权门、方向卡降载、阈值收敛、A/B TTL、SUG 复核、断头路治理、fusion_action 影子化、硬限参数化、N_PERM/FDR 收并）中哪些**已完成**、哪些**取消/后置**？还是由我按现有审计报告逐项核实后出"状态总表"供您确认（推荐后者）？

**Q-05：自学习遗留未完成项是否纳入本期**
接 Q-04：若存在"已定方案但未实施"项（如经验回放提权门非饱和化、方向卡降载），是否纳入本期 Task-05 实施？
请确认：(a) 仅出状态总表，实施后置（保守）？(b) 状态总表 + 低风险项一并实施（推荐）？(c) 全部实施？

**Q-06：交付格式确认**
现状：本项目全部 Spec/审计报告均为 `.md`（v2~v5、docs/audit 15+ 份）；本次 Spec v6 与《Python 编码规范报告》按项目惯例落盘为 `.md`。
请确认：(a) 维持 `.md`（推荐，便于评审与版本 diff）？(b) 需同时提供 `.docx` 转换版？

**Q-07：《Python 编码规范报告》的定位**
现状：报告 v1.0 已产出（含风格/惯用法/安全红线/门禁/提交规范 11 章）。
请确认：(a) 作为独立交付物评审定稿后，Spec/CI 引用为唯一权威源（推荐）？(b) 并入本 Spec 第 8 章作为附件不再单独评审？(c) 内容需增删（请在评审意见中指明）？

**Q-08：实施节奏**
请确认：逐 Gate 汇报（每个 Phase 完成即汇报，高风险点如基线收口/拆分人工确认）vs 整段实施后一次性汇报？

---

> **文档结束**
>
> **相对 v5 的核心变化**：① 新基线（09-15 HEAD=16c6c59 全量实测）；② v5 实施成果确认为既成事实（ruff 政策、CI 对齐、P-1~P-8 落地），不再重复审计；③ 风险重心从"数字清零"（已全绿）转向"巨型文件膨胀遏制（S-01）+ git 基线收口（G-01）+ 门禁防回潮"；④ 巨型文件策略从"不拆分"升级为"区段冻结 + 增量拆分（只搬不改）"；⑤ 新增编码规范单一权威源（用户新需求）；⑥ 自学习余项以"状态总表 + 按决策实施"收口。
>
> 请优先确认 **Q-01（基线收口）、Q-02（拆分范围）、Q-06（交付格式）**——它们决定 Phase 0/1 动作与交付形态；**Q-04/Q-05（自学习余项）** 决定 Phase 4 范围。确认后按 Task-01 → Gate 0 → Gate 1 顺序进入实现阶段。