# PL5 排列五预测系统 — 系统全面重新解析与最优优化方案 SDD Spec v5.0

> **文档版本**: v5.0
> **修订时间**: 2026-09-13（对工作区当前文件实测后全新解析）
> **状态**: 待评审（评审轮次 2~4：贯穿自学习专项审查/产出-消费深查/硬限审计 → IN-11~16、D-11~D-22、Task-12~16、V-18~V-28、Q-10~Q-18；评审轮次 6：贯穿「方向卡四重门死锁审查」→ IN-18、D-26~D-27、Task-18、V-32~V-34、Q-24~Q-25，报告见 `docs/audit/self_learning_audit_20260913.md` §11）
> **解析口径**: 全部结论均来自 **2026-09-13 对 F:\PL5 工作区现行文件的实测**，统一采用「**默认口径**（ruff.toml 生效、可作 CI 门禁）」与「**盘点口径**（`--select ALL`，用于债务盘点）」双口径，避免二次歧义：
> - `venv/Scripts/ruff` 0.16.0 实测：**默认口径 src=3（全为 RUF100）／scripts=0**；全规则口径 **src=34,818 项 / scripts=13,084 项**
> - `venv/Scripts/bandit` 1.9.4（`-c .bandit.yaml`）实测：**HIGH=0 / MEDIUM=0 / LOW=68**（B311×49 / B603×7 / B607×6 / B105×5 / B110×1）
> - `pytest tests/unit` 实测：**388 passed / 1 skipped / 0 failed（126.93s）**；完整套件收集 613（v4 记录全量 `611 passed / 2 skipped / 0 failed`，本期复跑见 Q-06）
>
> **与 v4 的关系声明**: 本文**不是 v4 的增量补丁**。v4（同日早些基线）与现行工作树存在**系统性差异**，v4 的部分前提已被证伪/过时，本文以现行文件为唯一事实源重新解析：
>
> | v4 声明（同日） | 2026-09-13 现行工作树实测 | 结论 |
> |---|---|------|
> | ruff src=762 / scripts=656（"子集口径"） | **该子集口径已无法复现**；默认口径 src=3、scripts=0 | ❌ 过时 |
> | `config.json:33` 明文 HTTP | `config.json:33` = `https://data.17500.cn/pl5_asc.txt`，与 `src/core/data/config.py` HTTPS 一致 | ✅ 已闭环 |
> | B008 40 项 / RUF012 97 项 | **均 0**（`--select B008/RUF012` → All checks passed） | ✅ 已清零 |
> | daily_check 评分口径待修（A-01/A-04） | `scripts/daily_check.py:90-135` **已落地**（P0 仅限 E9/pytest/凭据/高危；pytest 失败评分封顶 50） | ✅ 已实施 |
> | 工作区 33 modified / 140 untracked | **分支 `fix/dtz-stage1-nonhotpath` 无任何提交，720 文件全部 staged**（`git diff main` 显示 333 文件差异） | ⚠️ 状态演化，待决策基线上交 |

---

## 1. 项目/功能概述

### 1.1 功能名称

PL5 系统全面重新解析与最优优化 v5.0（基于 2026-09-13 现行工作树实测的新解析基线）

### 1.2 一句话目标

以现行工作树实测为唯一事实源，完成**系统结构重解析**（生产业务链 / 寄生框架 / 工具层三态厘清）、**质量基线重测量**（默认口径 vs 盘点口径双基线）、**优化杠杆重排序**（从"数字清零"转向"口径正式化 + 结构治理 + 基线固话"），输出可评审、可并行执行、验收可量化的 SDD Spec v5。

### 1.3 业务背景

PL5 是排列五彩票号码预测系统：**6 模型融合**（Stacking + HMM + Copula + BSTS + Mamba + iTransformer，`base_weights=[0.25, 0.15, 0.15, 0.10, 0.15, 0.20]`）经 **16 步日循环流水线**（跨午夜窗口）完成「数据采集→特征工程→模型训练→融合预测→邮件推送→闭环反馈」；signal_gate（BH-FDR + 置换检验，默认关）、walk-forward 策略评估、iid_breakout_monitor 六透镜、知识图谱与自学习（QL / shadow-track / self-learn-guidance）构成自适应闭环。

**生产入口链（已实测）**:
`pl5_daily.py`（隐名包装，`runpy.run_path("main.py")`，规避跨工作区进程扫描误杀）→ `main.py`（`schedule --once`）→ `AutoSchedulerV8.run_full_pipeline()` → 16 步主链；`pl5_launcher.py` 负责 keepalive + watchdog + 周期触发。

**16 步主链任务名**（`src/app/auto_scheduler_v8.py:617-700` grep 实证）：

```
data_fetch → reconcile_archive → evaluation → optimization → training → self_evolve →
incremental_training → first/second/third_prediction_verification →
deep_strategy_optimization → prediction_preview → final_prediction →
final_prediction_verification → pre_sale_prediction → send_report
```

可选插链：`continuous_review`（默认开，可插 data_fetch 后或 send_report 前，`auto_scheduler_v8.py:637-647`）、`research_sweep` / `signal_gate_sweep` / `horizon_drift_sweep`（默认关，按 `scheduler_config_v8.json` 开关插链）。

**系统结构三态（重解析核心结论）**：

| 态 | 构成 | 规模 | 契约关系 |
|----|------|------|----------|
| A. 生产业务链 | `src/app/`（调度与发送）、`src/core/`（数据/特征/模型/自学习/知识图谱/评估，161 个 py）、`src/tools/`（编排与工具）、`src/agents/`、`src/research/`（continuous_review） | 约 200+ 文件 | 日循环热路径唯一入口，驱动 16 步主链 |
| B. 寄生框架层 | `src/ai/`（api/security/performance/orchestrator/agents/tools，41 个 py） | 41 文件 | **仅被自身、tests、scripts 引用，生产链零引用**；README 却将其描述为「AI核心服务系统」→ 文档失真（见 §2 X 与 §5 D-04） |
| C. 工具/巡检层 | `scripts/`（daily_check、pre_cycle_deep_audit、utility/auto_backup 等） | 656 项 lint（盘点口径） | 质量巡检/运维脚本 |

**巨型文件 TOP**（实测行数）：`auto_scheduler_v8.py` 6168、`enhanced_predictor.py` 4228、`self_learning.py` 3764、`application_tools.py` 2470、`engineer.py` 2462、`api.py(ai)` 1949、`advanced_sequence.py` 1898、`security.py(ai)` 1670、`orchestrator.py(tools)` 1487、`continuous_review.py` 1195、`knowledge_graph.py` 1142、`strategy_evaluator.py` 1140。

**自学习子系统现状（专项审查摘要，2026-09-13 实测）**: 自学习共有三条生产落地通道——方向卡 L1 软偏置、经验再平衡（ensemble_weights）、经验回放策略权重；实测仅「经验再平衡（SUG-3A7DFBA7）」真实改变过生产融合权重（09-08，stacking 0.25→0.2236），另两条通道 **0 次生产落地**（方向卡近三日 110/110 张 `BELOW_GATE` 全拒；经验回放「提权门」饱和型判据数学不可达、只降不升）。门控死板与硬编清单（G-1~G-6 / H-1~H-7）见 §5 D-11~D-15，证据固化于 `docs/audit/self_learning_audit_20260913.md`（Task-14）。

**产出-消费可达性深查（评审轮次 3，报告同源）**: 全量 14 类建议产出中仅 **1 类闭环进生产**（ensemble_weights）；参数通道半闭环但**值每周期不累积**（`old=100/requested=130/final=120` 三日同值，SUG-* 实测）；5 类观察型建议（changepoint/polarization/direction_arbiter/regime/local_state_kinetics）**无 apply 分支（断头路）**；fusion_action 影子化（policy 已写 choice=blend 但生产不消费）；短窗建议与实时直连双轨；详见 `docs/audit/self_learning_audit_20260913.md` §2 可达矩阵与 §5 影响评估，Spec 侧落地为 IN-14/15、D-16~D-20、Task-15、V-24~V-26。

---

## 2. 功能范围 In-Scope / Out-of-Scope

### 2.1 In-Scope — 本次需要实现的功能清单

| 编号 | 项 | 说明 | 依据/目标 |
|------|----|------|-----------|
| IN-01 | **git 基线提交与仓库卫生** | 现行分支 720 文件全 staged 未提交 → 决策并完成基线 commit；补充 `.gitignore`（scratch 日志 `_dtz_*`、`__probe__*.log`、临时 Spec 副本等） | 消除"无提交分支"状态，后续 Task 有可回滚基线 |
| IN-02 | **lint 口径正式化** | ruff.toml 增补 `[lint] select` 定义"工程启用规则集"；默认口径 src 3 项 RUF100 清零 → `ruff check src/ scripts/` = 0 | 把已实测近乎干净的默认基线固化为门禁 |
| IN-03 | **CI 工具链对齐** | 现行 `.github/workflows/ci-cd.yml` 跑 flake8/black/isort/bandit，与本地 ruff 双轨 → 决策统一到 ruff（或两轨保留，见 Q-04） | 消除 CI 与本地口径不一致 |
| IN-04 | **回归验证与基线固话** | `pytest tests/unit`（已实测 388+1）保持全绿；bandit HIGH/MEDIUM=0 保持；全量 pytest 按 Q-06 决策复跑确认 611/0/0 | 所有后续改动以本基线为回归锚 |
| IN-05 | **lint 债务盘点报告（盘点口径）** | 对 `--select ALL` 的 34,818+13,084 项按规则族分类（RUF001/2/3 unicode ≈ 2 万级、D 文档族 ≈ 5 千级、ANN 注解族 ≈ 2 千级、Q/COM 风格族等），产出 `docs/audit/lint_debt_inventory_*.md`，**只盘点不强行清零** | 为未来规则取舍提供数据依据 |
| IN-06 | **精选风险族清理（待 Q-03）** | 盘点口径下 TRY300≈168 / TRY400≈191 / SIM108≈22（src）等真实可改条目，按"是否纳入启用集"决策后清理 | 可执行、低风险、语义保持 |
| IN-07 | **结构治理：巨型文件职责图** | 对 6 个 >1800 行主链文件产出区段职责图 + 常量提取/去重**轻重构**（不拆文件） | 降低导航成本，为未来拆分留文档基础 |
| IN-08 | **双系统与文档失真治理（待 Q-05）** | `src/ai` 归档标注（保留测试）；同步修正 README / docs/CODE_WIKI 中对「AI核心服务系统」的失真描述，使文档与生产链事实一致 | 消除双系统并存造成的认知误导 |
| IN-09 | **配置单源清单** | 对 config/ 下 9 套配置文件（config/scheduler_config_v8/system_config/model_config/workflow_config/watchdog_config/alert_rules/guardian_config/training_status）梳理"配置项 → 读取方"清单 | 已确认 HTTPS 闭环后，补文档化 |
| IN-10 | **测试加固（可选优先级低）** | 针对核心链缺口补少量单测：Feature Contract 特征对齐、预测 top_k 口径、调度状态机（见 §6 Task-10） | 提高核心回归覆盖 |
| IN-11 | **自学习门控死门修复（待 Q-10）** | 经验回放「提权门」由饱和型判据改为非饱和口径（现 boost 需 n≥12002 数学不可达）；方向卡稳态降载（连续全拒窗口后降频采样，消除产卡空转开销） | 专项审查 G-2 / G-1 |
| IN-12 | **自学习阈值收敛 + A/B 生命周期（待 Q-11）** | `_TOP8_*`（0.74/0.77/0.25）散落阈值收敛到 `direction_guidance` 配置块单一来源；`scripts/phase2_ab_gate.py` 增 TTL/自动 evaluate；SUG-3A7DFBA7 已生效权重复核（out-of-sample 战绩 → rollback 结论） | 专项审查 G-3 / G-6 |
| IN-13 | **自学习专项审计报告固化** | 将本轮审查三通道核实 + G/H 清单落盘 `docs/audit/self_learning_audit_20260913.md` | 审查证据留档（评审轮次 2 已完成） |
| IN-14 | **参数通道值固化复核（待 Q-14）** | 核查 `research_to_training_bridge` 在日循环的真实生效（L2562-2585/L3719-3725）；定位"old 恒=100、值不累积"根因；新增单测断言"应用后下一周期 current 同步" | 评审轮次 3 · P-1 |
| IN-15 | **断头路建议类别治理 + fusion_action 显式影子化（待 Q-15/Q-16）** | 5 类观察型建议（changepoint/polarization/direction_arbiter/regime/local_state_kinetics）移出"待应用"面归入观测报告（或逐一接 apply，待 Q-15）；fusion_action 维持影子并加显式晋级开关（待 Q-16） | 评审轮次 3 · P-4/P-5 |
| IN-16 | **硬限/硬顶参数化与多源阈值收并（待 Q-17/Q-18）** | 按 G/C/D/E 四分类治理：G 类护栏（S8 单步 20%/累计 60%、EPS 0.05/0.10、调整界、×5/×0.3）加配置通道；C 类天花板评审校准（短窗 conf 封顶 0.75、0.74/0.77 带）；D 类死门删除或显式化；多源阈值收并（admission_gate N_PERM_MIN=200/FDR_ALPHA=0.05 vs scheduler_config n_perm=300/alpha=0.05 双源合一） | 评审轮次 4 · 硬限审计 |
| IN-18 | **方向卡四重门可达性修复（待 Q-24/Q-25·评审轮次 6）** | 结构性死锁：BH-FDR 全量 m≥11 时 EDGE 数学不可达（今日 m=104 → q₁≥0.52）。① `n_perm` 200→2000（成本忽略）；② FDR 族按「knob×位置」分组；③ 检测/准入分层语义（"检出未确认"→ OBSERVED_NOT_CONFIRMED 观测归口）；④ 配置期可达性校验（`m/(n_perm+1)≥α` 即 fail-closed） | 死锁闭式证明见报告 §11 |
| IN-19 | **历史/近期权重治理（待 Q-26/Q-27·评审轮次 7）** | 现状"历史主导+有界近期补偿"（训练层近期 20 期影响仅 ≈0.28%、特征长期窗口主导、blend≤0.20 封顶）。治理方向=提升"检出真实结构突变时近期决定权"而非无条件近因偏置：T-1 time_weight_alpha 调校（0.2→候选 0.5~1.0，先 A/B）；T-2 滚动训练窗口选项；T-3 merit 战绩加近期窗口版；T-4 blend alpha_max 参数化；T-5 变化感知语义固化 | 报告 §12 |

### 2.2 Out-of-Scope — 明确列出本次不实现的内容

| 编号 | 排除项 | 排除理由 |
|------|--------|----------|
| X-01 | `--select ALL` 全量债务清零（34,818+13,084） | 主体为 docstring/注解/unicode 风格类，治理成本远高于收益；**只盘点不清理** |
| X-02 | 新增/调整预测模型、6 模型融合权重或融合策略 | 核心业务不变，权重调整需独立科研流程 |
| X-03 | 解除 `enhanced_predictor.py:2319` 段 3 短路与主链排序变更 | ARCH 铁律：永久禁止 / 只做旁路挂点 |
| X-04 | 巨型文件**文件级拆分** | 影响主链崩溃恢复语义与 6168 行调度器稳定性，需独立评审（本期仅职责图+轻重构） |
| X-05 | 更换数据源/采集逻辑、SQLite→PostgreSQL、知识图谱 Schema 变更 | 数据链路与存储现状正常 |
| X-06 | RL 功能扩展、K5 训练通道开启、随机种子全局策略化、signal_gate 默认开启 | 独立改进项，保持默认 OFF |
| X-07 | 前端重构、Docker 部署、性能基准自动化、`src/ai` 内新功能 | 现有基础设施够用，后置迭代 |
| X-08 | 模型/特征版本物理清理（models/ 47 项）、`knowledge_graph/graph.db` 二进制入库决策 | 数据治理与二进制策略，需保守处理，仅记录现状（延续 v4 Q-09/Q-10） |
| X-09 | `log_manager.py` 5 处 print 改 logger | 2026-09-09 警示牌铁律：会触发日志轮转无限递归事故，维持 print + 白名单标注 |
| X-10 | 业务报告生成（预测报告、daily 日报内容本身） | 本 Spec 只产出工程治理报告，不改变业务输出 |
| X-11 | 解除 `hard_set_enabled` / `k5_training_enabled` 恒 false 的硬编豁免 | 客户铁律：L2 硬覆盖与 K5 训练通道本期禁用，仅文档化（专项 H-1/H-2） |
| X-12 | 自学习内部算法重构（QL / shadow-track 策略、FDR-BH 校正确认水平调整） | 算法层变更需独立科研流程，本期仅治理门控与生命周期，不改算法 |

---

## 3. 需求与行为规约

### 3.1 主流程

```
Phase 0  基线决策与提交（IN-01）: git 基线 commit + .gitignore 补充
   +-- Gate 0: 分支有提交、工作区未跟踪 < 20
Phase 1  lint 政策落地（IN-02/03）: ruff.toml [lint] select 定稿 + src 默认口径清零(3→0) + CI 对齐
   +-- Gate 1: 默认口径 src/scripts = 0
Phase 2  回归验证（IN-04）: unit 388+1 保持 + bandit 高危 0 保持 + 全量 pytest 复跑(依 Q-06)
   +-- Gate 2: 与基线一致（0 failed）
Phase 3  盘点与精选清理（IN-05/06）: lint 债务盘点报告 + TRY/SIM 族按 Q-03 决策清理
   +-- Gate 3: 盘点报告产出；若实施清理，pytest 回归
Phase 3b 自学习治理（IN-11/12/13，待 Q-10/Q-11）: 经验回放判据改写 + 方向卡降载 + 阈值收敛 + A/B TTL + SUG 复核 + 专项报告固化
   +-- Gate 3b: 自学习通道不再有「数学不可达死门」；A/B 具备生命周期；专项报告落盘
Phase 4  结构治理（IN-07/08/09）: 巨型文件职责图 + src/ai 归档标注 + README 修正 + 配置单源清单
   +-- Gate 4: 职责图覆盖 ≥6 巨型文件；文档与事实一致；配置清单覆盖 9 文件
Phase 5  测试加固与终验（IN-10）: 补测（可选）+ Gate 1~4 全量复验 + 交付报告
   +-- Gate 5: 全部验收项 V-01~V-23 通过（V-10/V-13/V-17/V-18~V-22 按对应 Q 决策为 N/A）
```

### 3.2 分支场景 / 异常边界场景

| 场景 | 触发条件 | 预期行为 |
|------|----------|----------|
| git 基线提交失败/冲突 | 720 文件 staged 与 main 历史差异不明 | 提交前人工确认基线口径（Q-02）；冲突区以主链文件优先，先只读分析后写 |
| 默认口径清零后新增回归 | 后续 lint 政策改动触发新 RUF100 | 以 `ruff check --output-format=json` 留痕；增量规则逐条评审 |
| `[lint] select` 引入爆炸 | 启用集开得过大（如含 D/ANN）导致新增数千项 | 启用集 = 默认 + 明确收益族（如 I001, UP, PERF, G2）；D/ANN 不启用（Q-01） |
| CI 改 ruff 后 flake8/black 遗留 | isort/black 与 ruff format 格式冲突 | 决策二选一不可并存；若 Q-04=保留双轨，CI 两轨各明确口径 |
| 全量 pytest 复跑 > 14 min | 无 timeout 插件截断误报（v4 Q-04 教训） | 按 Q-06 策略：分片跑 / 装 pytest-timeout / 以 unit+集成子集为准 |
| src/ai 归档引发 import 断裂 | tests/scripts 引用被删模块 | 归档前全量引用 grep（`import src.ai` / `from src.ai`），同步调整或保留桩 |
| README 修正夸大/失真 | 描述与实际行为不符 | 以实测调用链为准，逐条修订后 grep 复核 |
| TRY/SIM 清理误改语义 | try-else / ternary 改写改变控制流 | 每处人工审 diff；仅接受语义等价改写（无等价把握置 noqa+理由） |
| 配置清单遗漏读取方 | grep 未覆盖动态 import | 清单标注"静态 grep + 动态 import 双检"口径，缺漏项人工补录 |

### 3.3 输入定义

| 输入项 | 类型 | 必填 | 说明 | 示例 |
|--------|------|------|------|------|
| 审查基线文件树 | git+fs | 是 | 现行工作区全部内容 | 分支 `fix/dtz-stage1-nonhotpath`（0 提交、720 文件 staged、vs main 333 文件差异） |
| ruff 默认口径 | binary | 是 | `venv/Scripts/ruff 0.16.0 check src/ scripts/`（ruff.toml 生效） | src=3 RUF100 / scripts=0 |
| ruff 盘点口径 | binary | 是 | `ruff check --select ALL --output-format=concise` | src=34,818 / scripts=13,084 |
| bandit 口径 | binary | 是 | `venv/Scripts/bandit 1.9.4 -r src -c .bandit.yaml` | HIGH=0 / MEDIUM=0 / LOW=68 |
| pytest 口径 | binary | 是 | venv python -m pytest（无 pytest-timeout） | unit: 388 passed / 1 skipped；全量收集 613 |
| 任务链事实 | code | 是 | auto_scheduler_v8.py 16 步 + 插链开关 | §1.3 |
| 需求澄清项 | decision | 是 | 疑问清单 Q-01~Q-09 | 见文末 |

### 3.4 输出定义

| 输出项 | 类型 | 说明 | 示例 |
|--------|------|------|------|
| Spec v5.0 | .md | 本八段式 Spec + 疑问清单 | `PL5_系统全面重新解析_SDD_Spec_v5.md` |
| git 基线提交 | commit | Phase 0 完成依据 | `git log` 出现基线 commit（含 720 文件） |
| ruff 政策定稿 | toml | ruff.toml `[lint] select` + 逐条理由 | `docs/audit/ruff_policy_<date>.md` |
| lint 债务盘点报告 | .md | 默认+盘点双口径分类统计 | `docs/audit/lint_debt_inventory_<date>.md` |
| 巨型文件职责图 | .md | ≥6 个 >1800 行主链文件区段职责 | `docs/audit/big_file_map_<date>.md` |
| 配置单源清单 | .md | 9 套配置 → 读取方 | `docs/audit/config_sources_<date>.md` |
| Gate 验证报告 ×5 | .md | 各 Gate 命令输出 | `docs/audit/gate_verification_v5_*.md` |
| 交付报告 | .md | 全部修复与遗留清单 | `docs/audit/delivery_v5_<date>.md` |

---

## 4. 架构 & 技术约束

### 4.1 技术栈（2026-09-13 实测确认；未列项待 Q-01）

| 层 | 技术 | 版本 | 状态 |
|----|------|------|------|
| 语言 | Python | 3.12.9（venv 实测） | 已确认 |
| Lint（本地） | ruff | 0.16.0（venv，**验收口径**） | 已确认；规则集定稿待 Q-01 |
| Lint（CI） | flake8 / black / isort（.github/workflows/ci-cd.yml） | 与本地 **双轨不一致** | 待 Q-04 |
| 安全扫描 | bandit | 1.9.4，`.bandit.yaml`（skip B101/B301/B403/B404） | 已确认 |
| 测试 | pytest | 9.x（无 pytest-timeout 插件，`--timeout` 不可用） | 待 Q-06 |
| ML | scikit-learn / PyTorch / TensorFlow（Keras） | requirements-lock.txt | 已确认 |
| Web | FastAPI（仅 `src/ai/api.py`，**非生产链引用**） | — | 已确认（双系统） |
| 数据库 | SQLite3（知识图谱 `knowledge_graph/graph.db`、`data/users.db`） | 内置 | 已确认 |
| 日志 | logging 统一；`log_manager.py` 例外（警示牌 print 铁律） | — | 已确认 |
| 调度 | auto_scheduler_v8（自研：任务注册/自愈/历史） | 源内 6168 行 | 已确认 |

### 4.2 数据库 / 存储

| 存储 | 用途 | 访问方式 | 约束 |
|------|------|----------|------|
| SQLite | 知识图谱 nodes/edges/properties、users.db | sqlite3（`check_same_thread=False`） | graph.db 二进制入库策略待 Q-07；B608 已参数化 |
| JSONL | merit_ledger / direction_cards / 经验回放 | 惰性迭代 | 时间戳带 +08:00（DTZ Stage-1 已落地）；分页防 OOM |
| .pkl | 模型序列化 | RestrictedUnpickler/SafeUnpickler | 禁止裸 pickle（已达标，防回潮） |
| .json | 配置/状态/台账（models/ 内 12+ 状态文件） | atomic_write_json | 统一原子写 + 时间戳规范 |
| .txt | `data/raw` 原始数据（pl5_asc.txt 等） | 文件 I/O | 不变 |
| .db 数据文件 | `data/users.db` | sqlite3 | 业务数据与工程代码分离 |

### 4.3 外部依赖

| 依赖 | 用途 | 约束 |
|------|------|------|
| `https://data.17500.cn/pl5_asc.txt` | 数据源（`data/config.py` DATA_SOURCES + `config/config.json:33` **已统一 HTTPS**） | HTTPS 主源 + 内容校验回退语义保持 |
| smtp.qq.com | 邮件推送（`src/app/analyze_and_send.py`） | 凭证仅 .env，禁入库 |
| HuggingFace | 模型下载（hf.py） | revision 锁定（B615 已落地） |
| 跨工作区进程扫描器（E:\pailiewu-01） | 「PL5 标识符」进程误杀 | `pl5_daily.py` 隐名入口铁律：不得在命令行暴露 main.py 等标识符 |
| 本地 venv | ruff/bandit/pytest 运行环境 | 验收锁定 venv 口径 |

### 4.4 编码约束

| 约束 | 规则 | 理由 |
|------|------|------|
| 目录 | 生产链改动限定 `src/app|core|tools|agents|research`；归档目标 `docs/archive/`（Q-05 决策后）；审计报告 `docs/audit/` | 增量原则 |
| 命名 | snake_case 函数 / PascalCase 类 / UPPER_SNAKE 常量 | PEP 8 |
| 禁止项 | 裸 pickle/load、`eval/exec`、无留痕 `except Exception: pass`、模块级 basicConfig、裸 `datetime.now()`（统一 `now_utc8()`）、print 代替 logger（log_manager.py 警示牌例外） | 安全/可观测/可复现 |
| noqa 规范 | 必须附理由；禁止空 noqa；RUF100 清零保证 | 防屏蔽滥用 |
| ruff 纪律 | 默认口径 CI 门禁；`--unsafe-fixes` 禁用，人工复核 diff | 防静默语义漂移 |
| 性能 | 单函数 ≤ 200 行、圈复杂度 ≤ 15（后续推进，非本期硬门禁） | 可维护性 |
| 安全 | 敏感文件 0o600；API 错误不泄露 str(e)；凭据仅 .env | 防护 |
| 文件互斥 | 同一文件同一时刻仅一个 Task 修改（§6 声明） | 并行安全 |
| commit 规范 | 每个 Task 独立 commit，message 标注 Spec 编号（`feat(IN-02): ...`） | 可追溯 |

---

## 5. 已做出的关键技术决策

| 编号 | 决策项 | 决策 | 理由 | 状态 |
|------|--------|------|------|------|
| D-01 | 分析口径 | 采用**默认口径 + 盘点口径双轨**，废弃 v4 的"子集口径"（762/656 无法复现，避免第三次歧义） | 默认口径可作门禁（已近零），盘点口径给出真实债务规模 | 已确认 |
| D-02 | 数据源协议 | 统一 HTTPS（`config.json` 与 `data/config.py` 已一致），保持"HTTPS 主源 + HTTP 内容校验回退" | v4 C-03 已闭环，仅文档化 | 已确认 |
| D-03 | 评分口径 | 沿用 daily_check 修正后的严重级别分类（P0 仅 E9/pytest 失败/凭据泄露/高危带安全项） | `scripts/daily_check.py:90-135` 已落地，勿回退 | 已确认 |
| D-04 | `src/ai` 双系统 | 不删除，倾向「归档标注 + 保留测试引用 + README 失真修正」 | 有测试基线，盲目删除有回归风险 | 待 Q-05 |
| D-05 | 巨型文件 | 本期仅职责图 + 常量/去重轻重构，**不做文件级拆分** | 6168 行调度器拆分影响崩溃恢复语义 | 已确认 |
| D-06 | 全量债务（ALL 口径） | 不设清零目标，只产出盘点报告后决策规则启用集 | 34,818+13,084 主体为 D/ANN/unicode 风格类，成本收益不成立 | 已确认 |
| D-07 | 测试基线 | unit `388 passed / 1 skipped`（实测）为回归锚；全量 `611/2/0/0` 待 Q-06 复跑策略 | v4 记录与今日 unit 实测完全吻合 | 已确认 |
| D-08 | CI 工具链 | 倾向统一到 ruff（check + format），待 Q-04 拍板；若保留双轨则各轨断明 | 消除 flake8/black/isort vs ruff 双轨噪声 | 待 Q-04 |
| D-09 | 附加规则族 | 盘点口径下 TRY300≈168 / TRY400≈191 / SIM108≈22 列入"候选启用集"，按 Q-03 决策是否治理 | 语义等价可改，价值中等 | 待 Q-03 |
| D-10 | 可选插链默认值 | `k5_training_enabled=false`、`signal_gate.enabled=false`、`research_sweep/horizon_drift` 默认关、`continuous_review` 默认开 | ARCH 成本守卫，本期不动 | 已确认 |
| D-11 | 经验回放提权门（专项 G-2/H-5） | 由「饱和型 by_model 判据（boost 需 n≥12002 数学不可达，只降不升）」改为**非饱和口径判据**（如按位置独立 Top-8 命中 vs 0.80 基线），使提权理论可达；降权门保持有界 | 专项实测 `experience_replay_policy.json` decisions=[] 且自带不可达自证 | 待 Q-10 |
| D-12 | 方向卡稳态降载（专项 G-1） | 连续 N 周期 100% `BELOW_GATE` 且卡内 `n_primary_significant=0` 时，产卡降频为每日 1 批次并留痕；恢复条件：任一周期检出显著信号 | 近三日 110/110 全拒，每日 09:33 产 110 卡零落地属纯开销 | 待 Q-10 |
| D-13 | 阈值收敛（专项 G-3/H-7） | `_TOP8_WARN_BELOW=0.77 / _TOP8_ALERT_BELOW=0.74 / _TOP8_STD_HIGH=0.25` 自 self_learning.py 散落常量收敛到 `direction_guidance` 配置块单一来源，自学习与巡检报告同源读取 | 实测稳态 top8≈0.75 永久 <0.77 → 慢性"轻度退化"假警示；常量散落 6+ 处 | 待 Q-11 |
| D-14 | A/B 生命周期（专项 G-6） | `scripts/phase2_ab_gate.py` 增 TTL：超过 `MIN_DAYS_PER_ARM` 未 evaluate 时自动输出评估报告并提示 `pause/promote`，不允许无限期 `running` | 实测 `phase2_ab_experiment.json` 自 08-24 `running` 20 天未 evaluate/promote/pause | 待 Q-11 |
| D-15 | SUG-3A7DFBA7 权重复核 | 对已生效 5 天的经验再平衡权重（stacking 0.25→0.2236）做 out-of-sample 战绩复核；无改善则触发 rollback，改善则给出下一轮建议 | 验证 C2 通道有效性与 09-08 建议正确性 | 待 Q-11 |
| D-16 | 参数通道值固化复核（评审轮次 3 · P-1） | 先查后修：确认 `research_to_training_bridge`（L2562-2585/L3719-3725，`research_lock_enabled=true`）在日循环真实生效；定位 generator 与训练读取的 ModelConfig 不同源（"old 恒 100"根因）；补"值累积"单测 | 实测 `self_learning_param_changes.jsonl` 三日同值（old=100/req=130/final=120）；`research_to_training_bridge.py:11` 声明 tuner 每轮覆盖陷阱 | 待 Q-14 |
| D-17 | 观察型建议断头路治理（P-4） | 5 类无 apply 分支建议（changepoint/polarization/direction_arbiter/regime/local_state_kinetics）统一归入"观测报告"分类（suggestion_status=observation），从 auto_apply 候选面移出；short_window_break 建议同转观测 | 达矩阵：以上类别仅入 counterfactual_ledger"仅记录" | 待 Q-15 |
| D-18 | fusion_action 显式影子化（P-5） | 保持"不覆盖生产预测"（客户 2026-08-24 语义），文档显式标注"影子决策仅进报告"；新增"影子→生产"显式晋级开关（复用 A/B promote 门），杜绝"形同虚设"误读 | `window_winners_fusion.py:12` 默认影子；policy 已写 blend 但生产不消费 | 待 Q-16 |
| D-19 | 短窗双轨归整（P-4 辅） | 保留 `enhanced_predictor.py:2458` 实时直连 blend（诚实低频）；建议面 short_window_break 转观测报告，不再参与 auto_apply | 达矩阵 L-6 证据 | 待 Q-15 |
| D-20 | 记账与断言强化（P-7） | counterfactual_ledger（RDD 机理）保留；补"参数值未固化"断言监控（apply 后下一周期 current 必须同步）与方向卡双门通过率日报 | P-1/P-2 配套 | 随 Task-15 |
| D-21 | 硬限分类治理（评审轮次 4 · IN-16） | G 类护栏参数化（S8 单步/累计、EPS、调整界、×5/×0.3 → `direction_guidance` 或新 `self_learning_limits` 配置块，保留默认值）；C 类天花板评审校准（短窗 conf 封顶 0.75、0.74/0.77 带）；D 类死门删除或显式化（承接 D-12/D-18）；E 类去硬化模式固化为代码规范 | 硬限审计四分类清单 | 待 Q-17 |
| D-22 | 多源阈值收并（评审轮次 4） | `admission_gate`（constants.py N_PERM_MIN=200/FDR_ALPHA=0.05）与 `scheduler_config_v8.json`（n_perm=300/alpha=0.05）双源合一为单一真源，禁止散点 | 双门阈值两处来源并存，属进化多源硬化痕迹 | 待 Q-18 |
| D-26 | 四重门可达性修复（评审轮次 6·报告 §11，待 Q-24） | C+D 组合：`n_perm`→2000；FDR 族按「knob×位置」分组（组内 m'<100）；检测/准入分层语义；配置期 `m/(n_perm+1)≥α` 可达性校验 fail-closed | 死锁①闭式证明：m≥11 即不可达，今日 m=104 | 待 Q-24 |
| D-27 | "检出未确认"观测归口（评审轮次 6，待 Q-25） | 监测器检出但未过准入的卡显式标注 `OBSERVED_NOT_CONFIRMED`，进 `self_learning_observations.jsonl`，不再静默 BELOW_GATE | 当日卡 breakout_detected=true 但全拒 | 待 Q-25 |
| D-28 | 变化感知式近期加权（评审轮次 7·报告 §12，待 Q-26） | T-1~T-3：time_weight_alpha 调校/指数衰减选项（经 model_config，先 A/B 后生产）；rolling_train_window 选项（默认关）；merit by_model 增近期窗口版统计并作为经验回放消费源 | 训练层近期 20 期影响 ≈0.28%；i.i.d. 下无条件近因偏置=放大噪声 | 待 Q-26 |
| D-29 | 近期影响上限参数化 + 语义固化（评审轮次 7，待 Q-27） | T-4/T-5：短窗 blend `alpha_max=0.20` 参数化（高置信结构突变可放宽至 0.30）；"平静期长基线 + 变化期近期决定权"写入架构文档，近期加权仅可经结构突变/双门信号触发 | blend 0.20 封顶属 G 类护栏；客户命题与 ARCH 铁律（变化感知器）的落点 | 待 Q-27 |

---

## 6. 任务拆解（支持多 Agent 并行）

> 互斥原则：同一文件同一时刻仅一个 Task 触碰。Task-02 与 Task-06 涉及 src 相同子包时按「目录分区」错峰串行。

| Task | 职责 | 目标文件清单 | 前置依赖 | 互斥声明 |
|------|------|--------------|----------|----------|
| **Task-01** | git 基线提交 + .gitignore 补充（IN-01，需 Q-02 决策） | 全库（基线 commit）；`.gitignore` | 无 | 唯一写 git 的 Task |
| **Task-02** | ruff 政策落地：ruff.toml `[lint] select` 定稿 + src 默认口径 3 项 RUF100 清零 + 政策文档（IN-02） | `ruff.toml`；src 中 3 处 noqa 残留文件；`docs/audit/ruff_policy_<date>.md` | Task-01 | ruff.toml 唯一持有 |
| **Task-03** | CI 对齐（IN-03，待 Q-04） | `.github/workflows/ci-cd.yml`；`pyproject.toml`（black/isort 残留清理） | Task-02 | CI 文件唯一持有 |
| **Task-04** | lint 债务盘点报告（IN-05，盘点口径分类统计） | `docs/audit/lint_debt_inventory_<date>.md`（含 RUF001/2/3、D、ANN、Q、COM812 等族计数与样本） | Task-02 | 只读 src/scripts |
| **Task-05** | 回归验证（IN-04）：unit 全跑 + bandit 复扫 + 全量 pytest 复跑（依 Q-06 策略） | `reports/`、`docs/audit/pytest_full_recheck_<date>.md` | Task-02 任一完成 | 只读测试区 + 写报告 |
| **Task-06** | 精选风险族清理（IN-06，待 Q-03）：TRY300/TRY400/SIM108 语义等价改写或 noqa+理由 | src/**（按 Q-03 圈定的模块分区） | Task-02（同文件与 Task-02 串行） | 与 Task-02/04/07 文件互斥 |
| **Task-07** | 巨型文件职责图 + 轻结构（IN-07） | `auto_scheduler_v8.py` / `enhanced_predictor.py` / `self_learning.py` / `application_tools.py` / `engineer.py` / `advanced_sequence.py` + `docs/audit/big_file_map_<date>.md` | Task-01 | 主链文件唯一持有 |
| **Task-08** | 双系统处置（IN-08，待 Q-05）：src/ai 归档标注 + 引用核对 | `src/ai/**`（标注/归档）、README.md、docs/CODE_WIKI.md | Task-01 | 与 Task-02 的 src/ai 子任务串行 |
| **Task-09** | 配置单源清单 + 仓库卫生（IN-09） | `config/*.json` + 读取方 grep；`docs/audit/config_sources_<date>.md` | Task-01 | config/ 只读 + 写文档 |
| **Task-10** | 测试加固（IN-10，可选）：Feature Contract 对齐 / top_k 口径 / 调度状态机单测 | `tests/unit/test_feature_contract.py`、`test_prediction_alignment.py`、`test_scheduler_state.py`（≤3 个新文件） | Task-05 | tests/ 新增文件，不碰既有 24 个 unit 文件 |
| **Task-11** | 终验与交付（Gate 1~5 + 交付报告） | `docs/audit/gate_verification_v5_*.md`、`docs/audit/delivery_v5_<date>.md` | 全部 Task（Task-10 可缺省） | 收尾 |
| **Task-12** | 自学习门控死门修复（IN-11，待 Q-10，专项 G-2/G-1）：经验回放提权判据改写为非饱和口径 + 方向卡稳态降载 | 经验回放判据生成方（experience_replay_policy 产出端）、`src/core/self_learn_guidance/`（卡批次逻辑）；新增单测 | Task-05 | self_learn_guidance 包唯一持有；与 Task-08 文件互斥 |
| **Task-13** | 阈值收敛 + A/B 生命周期 + SUG 复核（IN-12，待 Q-11，专项 G-3/G-6）：阈值收归 `direction_guidance` 配置块；`phase2_ab_gate` 增 TTL/自动 evaluate；SUG-3A7DFBA7 战绩复核报告 | `src/core/self_learning.py`（常量区）、`config/scheduler_config_v8.json`、`scripts/phase2_ab_gate.py`、`docs/audit/sug_3a7dfba7_review_<date>.md` | Task-05 | self_learning.py 与 Task-02/06/07 串行错峰 |
| **Task-14** | 自学习专项审计报告固化（IN-13） | `docs/audit/self_learning_audit_20260913.md`（三通道核实 + G/H 清单证据） | 无（可并行） | 只读 + 写报告 |
| **Task-15** | 参数通道固化 + 断头路治理（IN-14/15，待 Q-14/Q-15/Q-16，评审轮次 3 P-1/P-4/P-5）：research_to_training_bridge 生效核验 + "值累积"单测；观察型建议归类观测报告；fusion_action 显式影子化+晋级开关 | `src/core/self_learning.py`（generator/apply/分类）、`src/research/research_to_training_bridge.py`、`src/core/fusion/window_winners_fusion.py`、`config/scheduler_config_v8.json`、tests 新增 | Task-05 | self_learning.py 同上错峰；bridge/window_winners 各自唯一持有 |
| **Task-16** | 硬限参数化 + 多源阈值收并（IN-16，待 Q-17/Q-18，评审轮次 4）：G 类护栏迁入配置块（保留默认值）、C 类天花板评审记录、D 类死门删除/显式化、N_PERM/FDR 双源合一 | `src/core/self_learn_guidance/constants.py`、`admission_gate.py`、`src/core/self_learning.py`（S8 常量区）、`config/scheduler_config_v8.json`、tests 新增 | Task-05 | constants/admission_gate 与 Task-12/15 串行错峰 |
| **Task-18** | 方向卡四重门可达性修复（IN-18，待 Q-24/Q-25，评审轮次 6·报告 §11）：n_perm→2000、FDR 族按 knob×位置分组、OBSERVED_NOT_CONFIRMED 分层语义、配置期可达性校验 fail-closed；新增"构造最强信号仍可达"与"m≥阈值即告警"单测 | `src/core/self_learn_guidance/admission_gate.py`、`guidance_bridge.py`（run_admission_for_cards）、`constants.py`、`config/scheduler_config_v8.json`、tests 新增 | Task-05 | admission_gate/guidance_bridge 与 Task-12/16 串行错峰 |
| **Task-19** | 历史/近期权重治理（IN-19，待 Q-26/Q-27，评审轮次 7·报告 §12）：time_weight_alpha 调校通道 + A/B 实验注册、rolling_train_window 选项（默认关）、merit 近期窗口统计、blend alpha_max 参数化、变化感知语义入 ARCH 文档 | `config/model_config.yaml`（time_weight 键）、`src/core/models/enhanced_predictor.py`（fit 权重/blend 参数）、`src/core/learning/experience_replay.py`（近窗统计）、`scripts/phase2_ab_gate.py`（新实验）、docs/architecture | Task-05 | enhanced_predictor 与 Task-07 串行错峰 |

**依赖关系图**

```
Task-01 基线
   ├─► Task-02 ─┬─► Task-03 ──┐
   │            ├─► Task-04 ──┤
   │            └─► Task-06 ──┴─► Task-05 回归 ─► Task-11 终验
   ├─► Task-07 ──────────────────────► Gate 4
   ├─► Task-08 ──► Gate 4（需 Q-05）
   ├─► Task-09 ──► Gate 4
   ├─► Task-12 ──► Gate 3b（需 Q-10）
   ├─► Task-13 ──► Gate 3b（需 Q-11）
   ├─► Task-15 ──► Gate 3b（需 Q-14/15/16）
   ├─► Task-16 ──► Gate 3b（需 Q-17/18）
   ├─► Task-18 ──► Gate 3b（需 Q-24/25）
   ├─► Task-19 ──► Gate 3b（需 Q-26/27）
   └─► Task-10 ★（可选）──► Gate 5 补测
```

---

## 7. 验收标准（可量化，通过/不通过）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-01 | git 基线提交存在 | `git log --oneline` | 分支存在一条基线 commit（含原 720 staged 文件）；`git status --short` 未跟踪 < 20 |
| V-02 | 默认口径清零 | `venv/Scripts/ruff check src/ scripts/` | 0 errors（现 src=3 → 清为 0） |
| V-03 | ruff 政策定稿 | `ruff.toml` `[lint] select` 存在 + 政策文档 Q-01 逐条记录 | select 明确（默认 + 选定收益族），无 D/ANN 等黑洞族 |
| V-04 | CI 与本地口径一致（或双轨断明） | CI run 一次 | ruff 步通过；若 Q-04=双轨，flake8 与 ruff 各出独立明确口径 |
| V-05 | unit 回归保持 | `pytest tests/unit -q` | ≥ 388 passed / 0 failed（skipped 允许 1） |
| V-06 | 全量 pytest 复跑 | 按 Q-06 策略 | 0 failed / 0 errors（与 611/2/0/0 基线一致） |
| V-07 | bandit 高危保持 | `bandit -r src -c .bandit.yaml` | HIGH=0 / MEDIUM=0（LOW ≤ 68 允许） |
| V-08 | 债务盘点报告 | 报告存在且含双口径统计与分类 | 覆盖默认 3 项 + ALL 48k 项分类（unicode/D/ANN/风格 4 族） |
| V-09 | 巨型文件职责图 | 报告存在且覆盖 | ≥ 6 个 >1800 行主链文件，每文件 ≥ 5 个区段标注（职责+函数名） |
| V-10 | src/ai 处置落地（若 Q-05=归档） | 归档后 `python -c "import src.app.auto_scheduler_v8"` + 引用 grep | 无 ImportError；`src/ai` 生产引用 = 0 声明与实测一致 |
| V-11 | 文档真实一致 | grep README 中的生产调用链 | README/CODE_WIKI 不再称生产链依赖 src/ai |
| V-12 | 配置单源清单 | 清单覆盖 9 套配置 | 每套配置列出 ≥ 1 个读取方（grep 实证） |
| V-13 | 新增测试通过（若 Task-10） | `pytest tests/unit/test_feature_contract.py ...` | 3 个新模块全绿 |
| V-14 | 仓库卫生 | `git status --short` | 无 `_dtz_*` / `__probe__*.log` / 临时 Spec 副本入库 |
| V-15 | 无调试残留 | grep `breakpoint\|\bpdb\b`（白名单外） | 0 |
| V-16 | 交付报告 | 报告存在 | 全部修复项、遗留项（X-01~X-12）、待决项（Q-01~Q-13 关闭状态）清单齐全 |
| V-17 | 预测流程不回归 | `python main.py predict --help` / dry-run（依 Q-09 决策是否纳入） | 命令无报错（完整 dry-run 需拉取数据，若 Q-09=否则 V-17 N/A） |
| V-18 | 经验回放提权门可达（专项 G-2，若 Q-10=修复） | 新判据单测「构造提权可行用例」；grep 不得残留"不可达/12002 闭式死门"说明 | 提权门理论可达且有单测通过；降权门保持有界 |
| V-19 | 方向卡稳态降载生效（专项 G-1，若 Q-10=修复） | 模拟连续全拒窗口 → 产卡频率降为每日 1 批次且日志留痕；恢复路径单测 | 降载与恢复单测均通过 |
| V-20 | 阈值收敛单一来源（专项 G-3，若 Q-11=修复） | grep self_learning.py 及巡检脚本 0.74/0.77/0.25 字面量 | 0 处裸常量，全部改读 `direction_guidance` 配置块 |
| V-21 | A/B 生命周期（专项 G-6，若 Q-11=修复） | `scripts/phase2_ab_gate.py status/evaluate` 触发 TTL 检查 | 超过 `MIN_DAYS_PER_ARM` 未 evaluate 自动输出评估报告并提示 pause/promote |
| V-22 | SUG-3A7DFBA7 复核报告（若 Q-11=复核） | 报告存在且含 out-of-sample 对比与 rollback 结论 | `docs/audit/sug_3a7dfba7_review_<date>.md` |
| V-23 | 自学习专项审计报告落盘（IN-13） | 文件存在且与本文档专项结论一致 | `docs/audit/self_learning_audit_20260913.md` |
| V-24 | 参数值固化断言（评审轮次 3 · P-1，若 Q-14=查修） | 新增单测：apply 后下一周期 `current` 值同步（不再 old=100 反复） | 断言单测通过；根因报告产出 |
| V-25 | 断头路类别治理落地（P-4，若 Q-15=观测化） | grep 建议面不再出现观察类 pending auto-apply；counterfactual 记录 observation 标记 | 5 类观察建议全部转观测报告；short_window_break 建议同归观测 |
| V-26 | fusion_action 显式影子化（P-5，若 Q-16=影子+晋级开关） | 文档标注影子语义；晋级开关存在且需 A/B promote 才写生产态 | 文档 + 开关单测通过 |
| V-27 | 硬限 G 类参数化（评审轮次 4，若 Q-17=参数化） | grep self_learning/constants 的 S8/EPS/调整界/×5/×0.3 字面量 | 均改读配置块且默认值保持一致；单测"配置可修改护栏"通过 |
| V-28 | 多源阈值收并（评审轮次 4，若 Q-18=收并） | grep `N_PERM_MIN\|n_perm\|FDR_ALPHA\|alpha` 于 admission_gate 与自学习路径 | 单一真源引用；无第二处独立常量 |
| V-32 | 四重门可达性实证（评审轮次 6，若 Q-24=修复） | 单测"构造完美最强信号（观测均值压过全部置换）"仍可达 EDGE；运行 09 月产卡统计 EDGE>0 | EDGE>0 且无"m≥阈值即告警"触发 |
| V-33 | 可达性校验 fail-closed（评审轮次 6） | 配置期 `m/(n_perm+1)≥α` 计算入启动校验 | 超限时拒绝放行并告警 |
| V-34 | OBSERVED_NOT_CONFIRMED 归口（若 Q-25=观测化） | 检出未确认卡写入 self_learning_observations.jsonl 且不进 BELOW_GATE 静默面 | 观测台账可查、计数与每日卡数一致 |
| V-35 | 近期加权 A/B 验证（评审轮次 7，若 Q-26=实施） | time_weight_alpha 调校注册为新 phase2 实验；treatment 与 control Top-8 对照报告 | 报告产出后按结果决定生产值；无未经 A/B 的直接改权 |
| V-36 | merit 近期窗口统计落地（若 Q-26=实施） | by_model 含全历史与近期窗口（如 100 期）双口径 | 经验回放消费近期口径且留痕 |

---

## 8. 文档产出要求

### 8.1 文档清单

| 文档 | 范围 | 格式 | 时机 |
|------|------|------|------|
| ruff 政策文档 | 启用规则集 + 逐条理由 + 排除族 | docs/audit/ruff_policy_date.md | Phase 1 |
| lint 债务盘点报告 | 双口径分类统计 + 规则族样本 | docs/audit/lint_debt_inventory_date.md | Phase 3 |
| 巨型文件职责图 | 6 个巨型文件区段职责 | docs/audit/big_file_map_date.md | Phase 4 |
| 配置单源清单 | 9 套配置 → 读取方 | docs/audit/config_sources_date.md | Phase 4 |
| Gate 验证报告 ×5 | 各 Gate 命令输出 + 判定 | docs/audit/gate_verification_v5_n.md | 各 Phase |
| 全量 pytest 复跑记录 | 分片/时长/误报防护结论 | docs/audit/pytest_full_recheck_date.md | Phase 2 |
| 交付报告 | 修复/遗留/待决全清单 | docs/audit/delivery_v5_date.md | Phase 5 |
| 自学习专项审计报告 | 三通道落地核实 + G-1~G-6/H-1~H-7 清单证据 | docs/audit/self_learning_audit_20260913.md | Phase 3b |
| SUG-3A7DFBA7 复核报告 | 已生效权重 out-of-sample 战绩与 rollback 结论 | docs/audit/sug_3a7dfba7_review_date.md | Phase 3b |
| A/B evaluate 输出 | TTL 触发或人工 evaluate 的评估与晋级建议 | logs/phase2_ab_metrics.jsonl + 报告 | Phase 3b |

### 8.2 代码注释

| 约束 | 规则 |
|------|------|
| 模块 docstring | 新建/大改文件必须有 |
| 公共方法 | Args/Returns/Raises，类型注解保持 |
| 安全修复 | 注明风险与缓解 |
| noqa/nosec | 置于报错行 + 一行理由；RUF100 保证零无效 noqa |
| 为什么注释 | 写「为何改」，尤其结构性与语义改写处（Task-06/07） |

### 8.3 调用示例（验收命令，全部 venv 口径）

```powershell
# Gate 0 - 基线提交
git add -A && git commit -m "chore(IN-01): baseline snapshot 2026-09-13"

# Gate 1 - 默认口径清零
venv\Scripts\ruff check src/ scripts/
# 期望: 0 errors（含清理 3 处 RUF100 之后）

# Gate 1 - 盘点口径（只盘点不清零）
venv\Scripts\ruff check src/ scripts/ --select ALL --output-format=concise
# 期望: 数字与基线一致（34,818 / 13,084），无新增

# Gate 2 - 回归
venv\Scripts\python -m pytest tests\unit -q          # ≥388 passed / 0 failed
venv\Scripts\bandit -r src -c .bandit.yaml -q        # HIGH=0 / MEDIUM=0

# Gate 4 - 引用核对（src/ai 生产引用应为 0）
rg -n "src\.ai|from src.ai" src/app src/core src/tools src/agents
rg -n "auto_scheduler_v8" src/ai

# Gate 5 - 交付
git status --short        # 未跟踪 < 20，无 _dtz_* / __probe__*
```

---

## Spec 疑问清单（v5.0）

对当前需求与现状，需要您拍板/确认的点（按优先级排序）：

**Q-01（最高优先）：ruff 正式启用规则集**
现状：ruff.toml 无 `[lint] select`，默认口径 src=3/scripts=0（近零）；盘点口径 34,818+13,084 项。
建议方案：`[lint] select` = 默认规则 + 明确收益族（如 `E,F,DTZ,BLE001,UP,RUF,B,PERF,SIM,G2,TRY,ASYNC` 中**逐一评审选入**）；**D 文档族、ANN 注解族不启用**。请确认：(a) 是否按此落地 select？(b) 启用集的权威出处（文档评审 vs 我直接拟定）？

**Q-02：git 基线提交策略**
现状：当前分支 `fix/dtz-stage1-nonhotpath` **0 提交**，720 文件全部 staged（vs main 差 333 文件）；main 分支 HEAD=54d93d5。
请确认：(a) 在当前分支执行 `git commit` 作为 v5 基线？(b) 还是重开干净分支（如 `main-based` 或 `spec/v5`）提交？(c) 或者先将 diff 交给您人工审定 333 个文件差异再提交？

**Q-03：TRY300/TRY400/SIM108（≈380 项）是否纳入本期治理**
现状：盘点口径下 src 中 TRY300≈168 / TRY400≈191 / SIM108≈22，语义等价可改。
请确认：(a) 纳入"候选启用集"并清理（人工审 diff）(b) 本期不治理，仅盘点记录 (c) 仅修改其中高风险可自动化的子集。

**Q-04：CI 工具链是否统一到 ruff**
现状：CI（ci-cd.yml）跑 flake8/black/isort/bandit，本地则用 ruff（ruff.toml 已存在、black/isort 配置在 pyproject.toml），存在双音差。
请确认：(a) CI 改为 ruff（check + format）并删除 flake8/black/isort 步？(b) 双轨保留，但两口径各断明？(c) 本期不动 CI？

**Q-05：`src/ai` 双系统处置（延续 v4 Q-05）**
现状：src/ai 41 文件仅被自身/tests/scripts 引用，生产链零引用；README 失真描述。
请确认：(a) 归档标注（`docs/archive/` 或源内 `deprecated` 标记）+ README 修正（推荐）？(b) 删除含测试？(c) 保留现状仅修文档？

**Q-06：全量 pytest 复跑策略**
现状：unit 已实测 388+1 全绿（126.93s）；收集 613，全量预计 ~14 min；无 pytest-timeout 插件（v4 曾出现 900s 截断误报）。
请确认：(a) Phase 2 全量复跑一次并写记录（一次性 ~14 min）？(b) 只以 unit+integration 子集（>400 用例）作为本期回归锚，全量留给 CI？(c) 是否顺带引入 pytest-timeout？

**Q-07：数据治理边界（延续 v4 Q-09/Q-10）**
现状：models/ 47 项堆积；`knowledge_graph/graph.db` 二进制在 git 中变动。
请确认：本期维持"只记录不清理"（Spec X-08 口吻）？或要求补充一份"模型/特征版本与 graph.db 处置建议"侧写报告（不执行，仅出方案）？

**Q-08：实施节奏**
请确认：逐 Gate 汇报（每个 Phase 完成即汇报，高风险点人工确认）vs 整段实施后一次性汇报？

**Q-09：预测流程回归是否纳入本期验收**
现状：V-17 的完整验证需执行 `main.py predict` 拉取实时数据与加载模型（较长且依赖网络）。
请确认：(a) 纳入（dry-run 对比 top_k 不变性）（b) 本期验收限于工程项，预测回归由既有 CI/日循环承担（推荐，V-17 置 N/A）？

### Q-10：自学习门控死门修复深度（专项 G-2/G-1，新增）
现状：经验回放「提权门」为饱和型 by_model 判据，boost 数学不可达（需 n≥12002 样本），通道只降不升且 decisions 恒空；方向卡近三日 110/110 张 `BELOW_GATE`，每日产卡纯开销。
请确认：(a) 判据改写为非饱和口径（D-11）+ 方向卡稳态降载（D-12），均推荐？(b) 仅加告警/文档、不动逻辑？(c) 只做降载不做判据改写？

### Q-11：阈值收敛 + A/B 生命周期 + SUG 复核（专项 G-3/G-6，新增）
现状：0.74/0.77/0.25 散落常量（稳态 top8≈0.75 贴近 0.77 警示线致慢性假警示）；A/B 实验自 08-24 `running` 20 天无 evaluate/promote/pause；SUG-3A7DFBA7 权重已生效 5 天未复核。
请确认：(a) 全做（D-13 阈值收敛 + D-14 A/B TTL + D-15 SUG 复核，推荐）？(b) 部分执行（请指定）？(c) 全后置？

### Q-12：硬编豁免项是否维持（专项 H-1/H-2，新增）
现状：`hard_set_enabled` 代码级恒 false、`k5_training_enabled=false` 属有意铁律（L2/K5 本期禁用）。
请确认：维持现状仅文档化（推荐，Spec X-11 口吻）？还是允许改配置化（变更铁律需另行评审）？

### Q-13：专项报告落盘
现状：评审报告已落盘 `docs/audit/self_learning_audit_20260913.md`（v1，含四次矩阵 + 影响评估）。
请确认：报告结构与深度是否满足？（不满足请在评审意见中指明增补方向）

### Q-14：参数通道值固化复核方式（评审轮次 3 · 新增）
现状：`self_learning_param_changes.jsonl` 显示真实建议三日同值（old=100/req=130/final=120），值不累积；`research_to_training_bridge.py:11` 声明存在"tuner 覆盖 model_config.yaml"历史陷阱（已由 bridge 修复）。
请确认：(a) 允许动代码定位根因（只读排查 + 补断言单测，推荐，D-16）？(b) 只排查出报告不改代码？(c) 后置？

### Q-15：断头路建议类别治理（评审轮次 3 · 新增）
现状：5 类观察建议（changepoint/polarization/direction_arbiter/regime/local_state_kinetics）+ short_window_break 建议均无 apply 分支，仅入"仅记录"。
请确认：(a) 统一转"观测报告"分类（推荐，低风险，D-17/D-19）？(b) 为每类逐一新增 apply 分支（高风险）？(c) 本期不动仅记录？

### Q-16：fusion_action 处理方式（评审轮次 3 · 新增）
现状：policy 已写 choice=blend（SUG-473B01F9）但生产预测不消费（纯影子）。
请确认：(a) 保持影子 + 显式晋级开关（推荐，D-18）？(b) 本期接入生产预测（需独立评审）？(c) 仅文档标注？

### Q-17：硬限参数化范围（评审轮次 4 · 新增）
现状：G 类护栏（S8 单步 20%/累计 60%、EPS 0.05/0.10、各调整界、重训阈值 ×5/×0.3）均为无配置通道的字面量；C 类天花板（短窗 conf 封顶 0.75、0.74/0.77 告警带）贴近稳态。
请确认：(a) G 类全部迁入配置块（保留默认值）+ C 类出校准评审记录（推荐，D-21）？(b) 仅迁移 S8 与 EPS 两项高优先护栏？(c) 本期只出清单不改代码？

### Q-18：多源阈值收并（评审轮次 4 · 新增）
现状：`admission_gate`（constants.py N_PERM_MIN=200 / FDR_ALPHA=0.05）与 `scheduler_config_v8.json`（n_perm=300 / alpha=0.05）双源并存，属不同调用簇。
请确认：(a) 统一为单一真源（constants.py 或配置块），scheduler_config 改读引用（推荐，D-22，需合并确认 200 vs 300 归谁）？(b) 不动，仅审计记录？

### Q-24：四重门修复口径（评审轮次 6 · 新增）
现状：BH-FDR 全量 m≥11 时 EDGE 数学不可达（今日 m=104→q₁≥0.52）；"假设越多越过不了"已闭式证明。
请确认：(a) C+D 组合（建议：n_perm→2000 + FDR 按 knob×位置分组 + 检测/准入分层 + 可达性校验 fail-closed）？(b) 仅提 n_perm？(c) 仅分组 BH？(d) 仅分层语义？

### Q-25：检测/准入分层后的观测归口（评审轮次 6 · 新增）
现状：监测器 `breakout_detected=true` 但准入恒拒，二者结论分裂且"检出未确认"被静默化。
请确认：检出未确认卡是否落 `OBSERVED_NOT_CONFIRMED` 进 `self_learning_observations.jsonl`（与 OBSERVATION_CATEGORIES 同规，推荐）？还是维持现状仅增强日志？

### Q-26：训练/战绩层近期通道实施授权（评审轮次 7 · 新增）
现状：训练层近期 20 期影响 ≈0.28%（time_weight_alpha=0.2 温和斜坡从未调校）；merit 战绩为全历史统计；近期敏感主要靠序列模型（seq_length=20）与短窗 blend（≤0.20 封顶）。
请确认：(a) 授权 T-1~T-3（alpha 调校先 A/B、滚动训练窗口选项、merit 近期窗口版，推荐）？(b) 仅做 alpha 调校 A/B？(c) 本期只出评审记录不动代码？

### Q-27：变化感知语义固化（评审轮次 7 · 新增）
现状：客户命题与 ARCH 铁律的融合点是"平静期长基线 + 变化期近期决定权"；近期加权只应经结构突变/双门信号触发，禁止无条件近因偏置（i.i.d. 下近因多为噪声）。
请确认：(a) T-4/T-5（blend alpha_max 参数化 + 语义入架构文档，推荐）？(b) 仅文档化不动参数？

---

> **文档结束**
>
> **相对 v4 的核心变化**：① 全新实测基线（v4 子集口径 762/656 已不复现，改为默认 3+0 / 盘点 34,818+13,084 双口径）；② 新增"生产链 / 寄生框架 / 工具层"三态结构解析；③ 确认 v4 多项优先级假设已闭环（HTTPS、B008/RUF012 清零、评分口径落地），优化重心从"清零数字"转向"口径正式化 + 基线固话 + 结构治理"；④ git 状态从"33 modified/140 untracked"演化为"分支 0 提交、720 文件全 staged"，基线提交成为 Phase 0；⑤ 并入「智能自学习系统专项审查」（评审轮次 2）：三通道落地核实 C1/C2/C3 + 门控死板清单 G-1~G-6 + 硬编清单 H-1~H-7，新增 IN-11~13、D-11~D-15、Task-12~14、V-18~V-23、Q-10~Q-13；⑥ 并入「产出-消费可达性深查」（评审轮次 3）：14 类建议仅 1 类闭环、参数值不累积、5 类断头路、fusion_action 显式影子化，新增 IN-14~15、D-16~D-20、Task-15、V-24~V-26、Q-14~Q-16；⑦ 并入「硬限/硬顶固化审计」（评审轮次 4）：G 护栏无配置通道 / C 天花板 / D 死门 / E 已去硬化 四分类 + N_PERM/FDR 多源并存，新增 IN-16、D-21~D-22、Task-16、V-27~V-28、Q-17~Q-18；⑧ 并入「方向卡四重门死锁审查」（评审轮次 6）：BH-FDR 全量 m≥11 即数学不可达（今日 m=104），建议 n_perm→2000 + 分组 BH + 分层语义 + 可达性校验，新增 IN-18、D-26~D-27、Task-18、V-32~V-34、Q-24~Q-25；⑨ 并入「历史 vs 近期数据权重审查」（评审轮次 7）：训练层近期影响 ≈0.28%、六层近期机制清单、变化感知式加权方案 T-1~T-5，新增 IN-19、D-28~D-29、Task-19、V-35~V-36、Q-26~Q-27。评审报告随轮次累积于 `docs/audit/self_learning_audit_20260913.md`。
>
> 请优先确认 **Q-01（ruff 规则集）、Q-02（git 基线提交）、Q-04（CI 对齐）**——它们决定 Phase 0/1 的直接动作；自学习专项 **Q-10~Q-18 与 Q-24~Q-27** 决定 Phase 3b 动作。确认后按 Task-01 → Gate 0 → Gate 1 顺序进入实现阶段。