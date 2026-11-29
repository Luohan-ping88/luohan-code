# PL5 排列五机器学习预测系统 — 系统全面重新解析与最优优化方案 SDD Spec v4.0

> **文档版本**: v4.0
> **修订时间**: 2026-09-13（对工作区最新代码实测核验后全新解析）
> **状态**: 待评审（本文为全新全面重新解析，非 v3.1 的增量修订）
> **核验口径**: 全部结论来自 **2026-09-13 对 F:\PL5 工作区当前文件（含若干新提交）的实测**：ruff 0.16.0 实测 `src=762`、`scripts=656`；bandit 1.9.4 实测 `HIGH=0 / MEDIUM=0 / LOW=68(src复扫)`（09-12 日报口径 LOW=93）；pytest 实测**收集 613**、`tests/unit` 实测 `388 passed / 1 skipped / 0 failed`、**全量实测 `611 passed / 2 skipped / 0 failed / 0 errors`（时长 14'01"）——09-12 日报「通过 0 / 失败 4」系误报（非真实失败，见 §1.4 与 Q-04）**；得分工具 `scripts/daily_check.py` 09-12 报告健康评分 **0/100**（P0=132 主要来自 F401/I001 被归为 P0 的评分口径问题）。
> **前置文档**: v3.1（`PL5_系统全面重新解析_SDD_Spec_v3.1.md`，其 Phase 1/2/3 治理已部分落地，见 §1.4 核验）、v3.0、v2.0、`docs/PRD_selflearn_guided_training_20260911.md`、`docs/ARCH_selflearn_guided_training_20260911.md`
>
> **本文定位声明**: 用户需求为「对整个系统进行全面的重新解析，并提供最优优化方案」。本文不是对 v3.1 的修补，而是**以 2026-09-13 代码现状为基线**的全面重构级 Spec：重新定义系统结构事实、重新测量质量基线、重新设计优化路径，并给出比「逐文件 lint 清零」更高杠杆的优化（评分口径修复、ruff 自动修复批、巨型文件结构治理、双系统死代码处置、配置多源合一）。

---

## 1. 项目/功能概述

### 1.1 功能名称

PL5 系统全面重新解析与最优优化 v4.0（基于 2026-09-13 最新代码的完整结构解析与新优化方案）

### 1.2 一句话目标

以 2026-09-13 实测基线为准，把系统从「ruff 1418 项(6600src+scripts)、健康评分 0/100、pytest 日报与实测不一致」的状态，经「评分口径修正 + ruff 机械修复批 + 结构型重构 + 死系统处置」四条杠杆，拉升到「ruff ≤ 450（机械类清零）、健康评分 ≥ 85、pytest 全绿、无新增高危」的可信交付水平，同时产出系统结构解析与长期架构路线图。

### 1.3 业务背景

PL5 是排列五彩票号码预测系统：**6 模型融合**（Stacking + HMM + Copula + BSTS + Mamba + iTransformer，`base_weights=[0.25, 0.15, 0.15, 0.10, 0.15, 0.20]`）经 **16 步日循环流水线**（22:00 锚点 → 次日 20:15 锚点，跨午夜窗口）完成「数据采集→特征工程→模型训练→融合预测→邮件推送→闭环反馈」；signal_gate（BH-FDR + 置换检验）、walk-forward 策略评估、六透镜 iid_breakout_monitor、知识图谱与自学习（QL / shadow-track / self-learn-guidance）子系统构成自适应闭环。

日循环主链 16 步任务名（实测 `src/app/auto_scheduler_v8.py:688-705`）：

```
data_fetch → reconcile_archive → evaluation → optimization → training → self_evolve →
incremental_training → first/second/third_prediction_verification →
deep_strategy_optimization → prediction_preview → final_prediction →
final_prediction_verification → pre_sale_prediction → send_report
```

可选插链任务：`research_sweep`（默认关）、`continuous_review`（**默认开**，纯观测，插 send_report 前）、`signal_gate_sweep`（默认关）、`horizon_drift_sweep`。已注册任务 20 个（2026-08-31 从 28 降为 20，删除 8 个无触发路径的额外优化任务）。

### 1.4 v3.1 治理效果核验（2026-09-13 实测）

git log（HEAD 起倒序）：`078b1ca DTZ Stage-1 (non-hotpath)` → `54d93d5 BLE001 fallbacks + P-05b S110` → `7207e4c time_utils + unit tests` → `a02527d B-04/05 Gate2 noqa` → `d49f868 C-11 VulnerabilityScanner 去重` → `01d9f34 BLE001 834 处 noqa` → `f29c8d3 P-05a/b 留痕` → `f009ed5 P-10 F841` → `4724618 P-09 F401` → `b2959c4 P-01~03 安全清零`。

| v3.1 声明 | 2026-09-13 实测 | 结论 |
|-----------|----------------|------|
| Phase 1 安全 P-01~P-03 HIGH/MEDIUM 清零 | bandit HIGH=0 / MEDIUM=0 ✅；LOW 残留 68~93（B311 49 / B603 7 / B607 6 / B105 5 / B110 1） | ✅ 达成 |
| P-09 F401 清零（白名单除外） | **未达成**：ruff `F401=132`（src）+ 不确定 scripts 侧 | ❌ 部分 |
| P-10 F841 清零 | ruff 统计无 F841 | ✅ 达成 |
| P-05a/b S110 清零 | 09-12 日报仍列 `guidance_bridge.py:574` 静默异常（疑与 noqa 行号漂移有关，需复核）；`log_manager` 5 处 print 为警示牌刻意设计 | ⚠️ 复核 |
| C-11 VulnerabilityScanner 去重 | 已删（commit d49f868） | ✅ 达成 |
| BLE001 834 处 noqa | ruff 无 BLE001 报出（noqa 全量落地） | ✅ 达成 |
| DTZ 时区统一 | `src/core/utils/time_utils.py` 已建（`now_utc8/to_utc8/parse_iso_aware`）；Stage-1 non-hotpath 已提交。**裸 `datetime.now()` 残留需复核** | ⚠️ 阶段完成 |
| ruff 总量 ≤ 300 | **未达成**：src=762 + scripts=656 = **1418** | ❌ 差距大 |
| pytest 全量全绿 | **2026-09-13 全量实测 `611 passed / 2 skipped / 0 failed / 0 errors`（14'01"）**；09-12 日报「通过 0 / 失败 4」经同口径复跑证伪——为 daily_check 报告期输出截断/解析误报，非真实测试失败 | ✅ 达成（误报已澄清） |

**核心新事实（本轮解析关键增量）**：
- v3.1 的「清零」多数是好消息，但**真正占满 762 的大头不是 P0 安全项，而是机械类**:`I001 unsorted-imports 145`、`F401 unused-import 132`、`RUF012 mutable-class-default 97`、`RUF013 implicit-optional 72`、`B008 function-call-in-default-arg 40`、`RUF059 29`、`G201 26`、`UP031 24`、`PERF102 17`……其中 **315 项 `--fix` 可自动修复**（另有 190 项 unsafe-fix）。→ 这是「机械修复批」的第一杠杆。
- **daily_check 健康评分 0/100 的根因不是代码全烂，而是评分口径**：`score = 100 - P0*10 - P1*3 - P2*1 - P3*0.5`，而 F401/I001 的 132+145 项被计入 **P0「阻断性」** → 直接扣成负数钳 0。➡️ **修正严重级别分类即可让评分反映真实健康度**（真实 P0 应为语法错误/测试失败/凭据泄露）。
- daily_check 09-12 报告 pytest「通过 0 / 失败 4」与实测 `tests/unit 388 passed / 1 skipped / 0 failed` **矛盾**：疑为全量执行超时（900s 上限）被截断，或 4 个失败集中在非 unit 层（integration/perf/e2e）。→ 需全量复跑定位（本 Spec 已后台复跑，结论见 Q-04）。

---

## 2. 功能范围 In-Scope / Out-of-Scope

### 2.1 In-Scope — 本次需要实现的功能清单

#### Phase 1: 机械修复批（ruff --fix 可自动项，最高杠杆）

| 编号 | 修复项 | 实测量级 | 说明 |
|------|--------|----------|------|
| M-01 | **I001 unsorted-imports 清零** | 145（src）+ 若干（scripts） | `ruff check src/ --select I001 --fix`；需按「文件互斥」分区批量执行（§6），每批后 pytest 回归 |
| M-02 | **F401 unused-import 清零** | 132（src，白名单 `src/core/rl/__init__.py` 除外） | 与 v3.1 P-09 承接：核实清扫后仍残留的 132 处分布（疑含 scripts 与新增模块），逐目录清零 |
| M-03 | **其余 `--fix` 可自动项**（UP*/RUF*/SIM*/PERF*/C40*/PLW* 等） | 315 fixable 总量内 | 分 `--fix` 安全项与 `--unsafe-fixes` 项两批；unsafe 批需人工复核语义（如 UP006/UP045 注解改写） |
| M-04 | **RUF100 unused-noqa 修正** | 11 | 机械清理无效 noqa，恢复 noqa 纪律 |

**Gate 1**: `ruff check src/ --select I001,F401,RUF100` = 0；`ruff --fix` 机械项全清；pytest 回归全绿。

#### Phase 2: 结构型修复批（需人工/半自动，杠杆第二高）

| 编号 | 修复项 | 实测量级 | 说明 |
|------|--------|----------|------|
| S-01 | **RUF012 mutable-class-default（97 项）** | 97 | `class A: x = []` → `x: list = field(default_factory=list)`／`None` 惰性初始化；分模块治理 |
| S-02 | **RUF013 implicit-optional（72 项）** | 72 | `def f(x: str = None)` → `Optional[str]` / `str \| None`；UPS045 族联动 |
| S-03 | **B008 function-call-in-default（40 项）** | 40 | `def f(x: dict = {})` → 默认 `None` + 函数内初始化；**潜在真实运行时坑**（可变默认共享状态） |
| S-04 | **G201/LOG015 日志规范（29 项）** | 26+3 | `logger.error(exc, ...)` → `logger.exception(...)`；根 logger 调用 → 模块 logger |
| S-05 | **UP031 printf 格式化（24 项）** | 24 | `%` 格式化 → f-string / logger 内联参数 |
| S-06 | **PERF 性能类（17+2 项）** | 17+2 | PERF102 循环内 dict 构造、PERF402 手工复制；低风险语义保持 |
| S-07 | **其余人工项**（ASYNC230 阻塞调用 ×10、PLW1510 subprocess ×6、SIM 家族、B023/B033/LOG015/TRY* 等） | ~90 | 按模块分组人工修复或加 noqa 附理由 |

**Gate 2**: `ruff check src/ --statistics` ≤ 450；`ruff check scripts/ --statistics` ≤ 200；机械类（F401/I001/RUF012/RUF013/B008）= 0；pytest 全绿。

#### Phase 3: 评分口径与巡检工具修复（杠杆关键——「0/100 是口径问题」）

| 编号 | 修复项 | 说明 |
|------|--------|------|
| A-01 | **修正 daily_check 严重级别分类** | F401/I001/RUF*/UP*/SIM* 由「P0 阻断」降为 P2/P3（真实 P0 仅：语法错误、pytest 失败、凭据泄露、高危安全项）；写入 `SEVERITY` 映射表 |
| A-02 | **pytest 全量复跑与 4-fail 溯源** | 后台/分批复跑 `tests/`，定位 09-12「0 通过/4 失败」根因（疑超时截断或 integration 层失败）；修复或归类留档 |
| A-03 | **BUG 模式检测去误报** | `log_manager.py` 5 处 print 异常加入白名单（警示牌刻意设计，§2.2 X-03）；`guidance_bridge.py:574` 静默异常复核（noqa/S110 断言）；`experience_replay.py:708` assert 改显式 if+raise |
| A-04 | **健康评分验证** | `score = 100 - P0*10 - P1*3 - P2*1 - P3*0.5` 在修正口径后达到 ≥ 85；并加「pytest 未运行或失败则评分封顶 50」的硬性守卫 |

**Gate 3**: `scripts/daily_check.py` 评分 ≥ 85；报告 P0=0 且 P0 计数口径与分类表一致；BUG 模式 8 项中 ≥ 6 项消除或白名单化。

#### Phase 4: 双系统死代码与配置多源治理（结构级优化，需决策后执行）

| 编号 | 修复项 | 说明 |
|------|--------|------|
| C-01 | **`src/ai` 子系统处置**（待 Q-05） | 实测 `src/ai`（api/security/performance/orchestrator/tools/agents）**仅被自身、测试、scripts 引用，不被生产业务链（pl5_daily → auto_scheduler → src/core）引用**；决策：归档 `docs/archive/misc/`（保留测试）或保留现状标注。若归档需同步改动 tests 引用 |
| C-02 | **巨型文件结构治理**（待 Q-06） | `auto_scheduler_v8.py 6169 行`、`enhanced_predictor.py 4230 行`、`self_learning.py 3765 行`、`application_tools.py 2471 行`、`engineer.py 2462 行`、`api.py 1951 行`、`advanced_sequence.py 1898 行`：与 v3.1 Q-03 承接，本期先「常量/去重/区段标记」轻重构 + 生成模块职责图，不强行文件拆分（拆分列为下期） |
| C-03 | **配置多源合一与不一致修复** | 现有 `config.json` / `scheduler_config_v8.json` / `system_config.json` / `model_config.yaml` / `workflow_config.json` / `watchdog_config.json` 并存；**实测 `config.json:33` 仍为 `http://data.17500.cn/pl5_asc.txt` 明文 HTTP，与 `src/core/config.py:63-66` 的 HTTPS `DATA_SOURCES` 不一致** → 统一 HTTPS 并与 data collector 双源回退校验对齐；整理配置清单文档（不改 Schema，待 Q-07） |
| C-04 | **仓库卫生** | 工作区 33 个已修改 + 140 个未跟踪文件（含 v2/v3/v3.1 Spec 副本、`54d93d5` 无扩展名文件等）：建立 `.gitignore` 补充（scratch 日志 `_dtz_*`、`__probe__*.log`、临时 Spec 副本）并确认基线提交策略（待 Q-08） |

**Gate 4**: 配置单源引用覆盖率 ≥ 95%；`.gitignore` 生效后工作区未跟踪 < 20；巨型文件职责图产出。

#### Phase 5: 测试与最终验证

| 编号 | 修复项 | 说明 |
|------|--------|------|
| T-01 | 新增/扩充单元测试覆盖机械修复批关键路径 | 如 B008 可变默认改造点、RUF012 类级默认值改造点抽查 |
| T-02 | `tests/unit/test_time_utils.py` 维持（DTZ 向后兼容回归） | 已存在（commit 7207e4c），保持全绿 |
| T-03 | 全量 pytest 复跑并给出分段时间表 | Q-04 决策是否安装 pytest-timeout |
| T-04 | daily_check 评分 ≥ 85 白盒验证 | 见 A-04 |

### 2.2 Out-of-Scope — 明确列出本次不实现的内容

| 编号 | 排除项 | 排除理由 |
|------|--------|----------|
| X-01 | 新增预测模型、调整 6 模型融合权重或融合策略 | 核心业务不变，权重调整需独立科研流程 |
| X-02 | 解除 `enhanced_predictor.py:2319` 段 3 短路 | ARCH §0 铁律：永久禁止 |
| X-03 | `log_manager.py` 5 处 print 改 logger | 2026-09-09 警示牌：会触发日志轮转无限递归事故；维持 print + 警示牌注释（列入 BUG 白名单） |
| X-04 | 更换数据源 / 改采集逻辑（除 C-03 的 URL 一致性修复） | 数据链路正常 |
| X-05 | SQLite→PostgreSQL 数据库迁移 | SQLite 满足需求 |
| X-06 | 知识图谱 Schema 变更 | 属性图稳定 |
| X-07 | 16 步日循环重排 / 步骤依赖图修改 | ARCH 铁律：只做旁路挂点 |
| X-08 | `auto_scheduler_v8.py` / `enhanced_predictor.py` 等**文件级拆分** | 待 Q-06 决策；本期仅轻重构+职责图 |
| X-09 | 错误类三套体系强制合并 | 待 v3.1 Q-04 决策延续，本期不做 |
| X-10 | RL 功能扩展 / 随机种子全局策略化 / K5 训练通道开启 | 独立改进项；K5 保持默认 OFF |
| X-11 | 新增 Feature Flag / Docker / CI-CD / 前端重构 | 现基础设施够用 |
| X-12 | 性能基准测试自动化 | 后置迭代 |
| X-13 | 模型/特征版本物理清理（models/ 47 项、feature_versions 堆积） | 属数据治理，需保守策略（待 Q-09） |
| X-14 | 知识图谱 graph.db 二进制变更入库决策 | 待 Q-10 |

---

## 3. 需求与行为规约

### 3.1 主流程

```
Phase 1 机械修复批（M-01~M-04，按文件互斥分区并行 ruff --fix）
   +-- Gate 1: I001/F401/RUF100=0 + 机械 fixable 清 315 项 + pytest 回归
Phase 2 结构型修复批（S-01~S-07，按规则族分组，模块级并行）
   +-- Gate 2: ruff src ≤ 450 / scripts ≤ 200 + 机械族=0 + pytest 全绿
Phase 3 评分口径与工具修复（A-01~A-04）
   +-- Gate 3: daily_check 评分 ≥ 85 + P0 分类口径一致 + BUG 模式清理
Phase 4 双系统与配置治理（C-01~C-04，决策先行）
   +-- Gate 4: 配置单源 ≥ 95% + 仓库卫生 + 职责图产出
Phase 5 测试与验收（T-01~T-04）
   +-- Gate 5: 全量 pytest 全绿 + ruff 达标 + 评分 ≥ 85 + 无新增高危
```

### 3.2 分支场景 / 异常边界场景

| 场景 | 触发条件 | 预期行为 |
|------|----------|----------|
| ruff --fix 大量改动 | 机械批与人工未提交改动冲突 | 修复前基线提交/暂存；每模块独立 commit，冲突区人工裁定（见 Q-08） |
| --unsafe-fixes 误改 | UP006/UP045 注解、RUF code 类重写 | 禁默认启用；人工逐项审核 diff 后合入 |
| B008 可变默认已在运行期共享 | 实测多数为 `{}`/`[]`/set 类型形参 | 统一改为 None + 初始化；单测覆盖「两次调用不共享状态」 |
| RUF012 类级可变默认被实例引用 | 类级 list/dict 被 mock 或序列化 | 改 factory 后全量 pytest + 抽样审计引用点 |
| pytest 全量超时 | >900s 被 `daily_check` 截断 | 2026-09-13 实测 14'01" 内完成，无超时；daily_check 侧若再超时可 A-02 分批复跑；q-04 决策是否安装 pytest-timeout |
| pytest 全量「失败 4」误报 | 09-12 日报显示通过 0/失败 4 | **已证伪**：09-13 同口径全量实测 611/2/0/0 全绿；报错根因为 report 输出截断/解析（grab 正则抓到不完整片段），非真实失败 |
| daily_check 评分口径修正后下降 | P0 分类收紧后真实 P0 暴露 | 以「分类表正确性」优先，不以「分高」为目标；真实 P0 必须清零 |
| 配置 URL 修改破坏采集 | HTTPS 双源回退逻辑 | 保持「HTTPS 主源 + HTTP 内容校验回退」既有语义，仅统一声明 |
| 归档 src/ai 引发 import 断裂 | tests/scripts 引用被删模块 | 归档前全面引用来清理，同步调整引用或放 `docs/archive/` 保留 |
| F401 删除误伤重导出 | `__init__.py` 或驱动类隐式引用 | 白名单机制（rl/__init__.py 已开先例），删除前 Grep 引用校验 |

### 3.3 输入定义

| 输入项 | 类型 | 必填 | 说明 | 示例 |
|--------|------|------|------|------|
| 审查基线文件树 | git+fs | 是 | 工作区当前全部内容（含最新 10 个 commit 后状态） | `git status --short`（33 modified / 140 untracked） |
| ruff 口径 | binary | 是 | venv/Scripts/ruff **0.16.0**（PATH 0.15.7 口径不同，锁定 venv） | `ruff check src --statistics` = 762 |
| bandit 口径 | binary | 是 | venv/Scripts/bandit **1.9.4**，必须 `-c .bandit.yaml` | HIGH=0 / MEDIUM=0 / LOW=68~93 |
| pytest 口径 | binary | 是 | venv/Scripts/python -m pytest；无 pytest-timeout 插件 | 收集 613 |
| daily_check 报告 | file | 是 | 最近一次 09-12（评分 0/100 基线） | `reports/daily/daily_check_2026-09-12.md` |
| 任务链事实 | code | 是 | auto_scheduler_v8.py custom_tasks 16 步 | §1.3 |
| 需求澄清项 | decision | 是 | 疑问清单 Q-01~Q-12 | 见文末 |

### 3.4 输出定义

| 输出项 | 类型 | 说明 | 示例 |
|--------|------|------|------|
| 本 Spec v4.0 | .md | 8 部分 + 疑问清单 | `PL5_系统全面重新解析_SDD_Spec_v4.md` |
| 修复后代码 | .py | 就地增量修改（不新建业务模块；例外：无） | 各目标文件 |
| ruff 机械批验证 | log | 每模块 ruff --fix 前后 diff 与统计 | `docs/audit/ruff_mech_<date>.log` |
| 配置单源清单 | .md | 配置项 → 唯一引用方 | `docs/audit/config_sources_<date>.md` |
| 巨型文件职责图 | .md | 6169/4230/3765/2471/2462 行文件区段职责 | `docs/audit/big_file_map_<date>.md` |
| Gate 验证报告 | .md | 每 Gate 通过与否与命令输出 | `docs/audit/gate_verification_v4_<n>.md` |
| daily_check 终验 | .md | ≥ 85 证明 | `reports/daily/daily_check_<date>.md` |

---

## 4. 架构 & 技术约束

### 4.1 技术栈（实测确认；未列项待 Q-01）

| 层 | 技术 | 版本 | 状态 |
|----|------|------|------|
| 语言 | Python | 3.12.9（venv 实测） | 已确认 |
| Lint | ruff | **0.16.0（venv，验收口径）**；ruff.toml 无 `[lint] select` → 默认全规则 | 待确认 Q-01 |
| 安全扫描 | bandit | 1.9.4，`.bandit.yaml`（skip B101/B301/B403/B404） | 已确认 |
| 测试 | pytest | 9.1.1（无 pytest-timeout，`--timeout` 不可用） | 待确认 Q-04 |
| ML | scikit-learn / PyTorch / Keras | requirements-lock.txt | 已确认 |
| 框架 | 无生产 Web 框架需求（src/ai/api.py 为 FastAPI 但非业务链引用） | — | 已确认 |
| 数据库 | SQLite3（知识图谱） | 内置 | 已确认 |
| 日志 | logging；**log_manager.py 例外（警示牌保留 print）** | 统一规范 | 已确认 |
| 调度 | auto_scheduler_v8（自研，任务注册/自愈/历史） | 源内 | 已确认 |

### 4.2 数据库 / 存储

| 存储 | 用途 | 访问方式 | 约束 |
|------|------|----------|------|
| SQLite | 知识图谱 nodes/edges/properties | sqlite3（`check_same_thread=False` 已有） | graph.db 在 git 中变动（Q-10）；B608 已参数化（位置已修） |
| JSONL | merit_ledger / direction_cards / 经验回放 | 惰性迭代 | 时间戳带时区（TZ Stage-1 已落地）；分页防 OOM |
| .pkl | 模型序列化 | RestrictedUnpickler/SafeUnpickler | 禁止裸 pickle（已达标，防回潮） |
| .json | 配置/状态/台账 | atomic_write_json | 统一原子写 + 时间戳规范 |
| .txt | pl5_history.txt 原始数据 | 文件 I/O | 不变 |

### 4.3 外部依赖

| 依赖 | 用途 | 约束 |
|------|------|------|
| data.17500.cn | 数据源 | **HTTPS 统一（C-03：config.json 仍写 HTTP，需对齐 config.py HTTPS + 内容回退校验）** |
| smtp.qq.com | 邮件推送 | 凭证仅 .env |
| HuggingFace | 模型下载（hf.py） | B615 revision 锁定已落地（P-02 commit b2959c4） |
| 本地 venv | ruff/bandit/pytest 运行环境 | 验收锁定 venv 口径 |

### 4.4 编码约束

| 约束 | 规则 | 理由 |
|------|------|------|
| 目录 | 现有 src/scripts 内增量；归档目标 `docs/archive/`（若 C-01 决策） | 增量原则 |
| 命名 | snake_case 函数 / PascalCase 类 / UPPER_SNAKE 常量 | PEP 8 |
| 禁止项 | 裸 pickle/load、`eval/exec`、无留痕 `except Exception: pass`、print 代替 logger（**log_manager.py 除外：警示牌优先**）、模块级 basicConfig、裸 `datetime.now()`（统一 `now_utc8()`）、可变类型作默认参数/类默认值（本轮 S-01/S-03 根治） | 安全/可观测/可复现 |
| noqa 规范 | 必须附理由；禁止空 noqa；RUF100 清零保证 | 防屏蔽滥用 |
| ruff --fix 纪律 | 机械批按模块分区执行；**unsafe-fixes 默认禁用**，人工复核 diff 后合入 | 防静默语义漂移 |
| 性能 | 单函数 ≤ 200 行、圈复杂度 ≤ 15（后续推进）；热路径优先 | 可维护性 |
| 安全 | 敏感文件 0o600；API 错误不泄露 str(e)；凭据仅 .env | 防护 |
| 文件互斥 | 同一文件同一时刻仅一个 Task 修改（§6 声明） | 并行安全 |
| commit 规范 | 每修复独立 commit，message 标 Spec 编号（`fix(M-01): ...`） | 可追溯 |
| 工作区基线 | 前置 `git add -A && git commit` 基线快照（**待 Q-08**） | 33 modified / 140 untracked 需先入库 |

---

## 5. 已做出的关键技术决策

| 编号 | 决策项 | 决策 | 理由 | 状态 |
|------|--------|------|------|------|
| D-01 | lint 验收口径 | 锁定 venv/Scripts/ruff 0.16.0；**若 Q-01 认可则 ruff.toml 补 `[lint] select=[E,F,DTZ,BLE001,UP,RUF,B,PERF,SIM,ASYNC,TRY,...]`** | 1418 vs 300 不可验收 | 待确认 Q-01 |
| D-02 | 优化杠杆排序 | 先机械修复批（−315）→ 结构批（−600）→ 评分口径（0/100→真实分） | 以最小回归风险换最大数量下降 | 已确认 |
| D-03 | 评分口径优先 | daily_check 0/100 主因是 F401/I001 被计 P0，先修口径再修代码 | 修复口径避免「改代码陪评分」的失真目标 | 已确认 |
| D-04 | 时区口径 | 全系统 `Asia/Shanghai`，naive 视为东八区，落盘带 `+08:00`；复用 time_utils | 22:00 结算与跨年推算依赖 | 已确认（Stage-1 落地） |
| D-05 | 双系统 src/ai 态度 | **不删除**，初始决策「归档标注 + 保留测试引用」，最终待 Q-05 | 有测试基线，盲目删除有回归风险 | 待确认 Q-05 |
| D-06 | 巨型文件 | 本期轻重构（常量提取/去重/区段标注）+ 职责图，**不做文件级拆分** | 拆分影响主链崩溃恢复语义，需独立评审（v3.1 Q-03 延续） | 待确认 Q-06 |
| D-07 | 配置治理 | 统一 HTTPS 声明 + 配置清单文档；**不合并 Schema** | B608/回退逻辑已稳定 | 待确认 Q-07 |
| D-08 | BLE001 手法 | 沿用 noqa+理由（已落地 834 处），不回溯 | 治理成本已沉没，回归风险高 | 已确认 |
| D-09 | 测试基线 | **全量实测 `611 passed / 2 skipped / 0 failed / 0 errors`（2026-09-13，14'01"）**；09-12 日报「4 failed」已证伪为报告截断误报。此基线即 Gate 5 回归基准 | 已确认 |
| D-10 | K5/信号门控默认值 | `k5_training_enabled=false`、`signal_gate.enabled=false`（默认 OFF）保持 | ARCH 成本守卫 | 已确认 |

---

## 6. 任务拆解（支持多 Agent 并行）

> 互斥原则：同一文件同一时刻仅一个 Task 触碰；每个 Task 以「模块分区」为互斥边界。Phase 1/2 可按模块再拆 4~6 个并行子任务。

| Task | 职责 | 目标文件 | 前置依赖 | 文件互斥声明 |
|------|------|----------|----------|--------------|
| **Task-01** | 基线快照 + 仓库卫生基线（C-04 先行段） | `git add -A && commit`（待 Q-08）；补充 `.gitignore`（`_dtz_*`、`__probe__*.log`、临时 Spec、`54d93d5` 类杂项） | 无 | 全库只读，仅写 .gitignore |
| **Task-02** | ruff 机械批 — src 区 I001/F401 族 | src/**（按子目录分 4 个子任务：src/ai、src/app、src/core/a-l、src/core/m-z、src/tools 等） | Task-01 | 与 Task-03 不重叠（分区不同） |
| **Task-03** | ruff 机械批 — scripts 区 + 其余 fixable（UP*/SIM*/PERF*/RUF* ~165 项） | scripts/**、src 剩余 | Task-01 | 不与 Task-02 重叠目录 |
| **Task-04** | 结构批 S-01 RUF012（97）+ S-03 B008（40）可变默认根治 | 按模块分布 src/core/** | Task-02（避开同文件改动） | 与 Task-02 同文件需串行：先 Task-02 后 Task-04 |
| **Task-05** | 结构批 S-02 RUF013（72）+ UP045 联动 + S-07 人工项（SIM/TRY/ASYNC/PLW） | 按模块分布 src/** | Task-02 | 同上 |
| **Task-06** | 结构批 S-04 日志规范（G201/LOG015 29）+ S-05 UP031（24）+ S-06 PERF（19） | 全库按模块 | Task-02 | 同上 |
| **Task-07** | 评分口径 A-01 + 分类表 + A-03 BUG 白名单（log_manager 5 处、guidance_bridge:574 复核、experience_replay:708 assert） | scripts/daily_check.py；src/core/utils/log_manager.py（白名单标注）；guidance_bridge.py；experience_replay.py | Task-01 | daily_check.py 唯一持有；guidance_bridge 与 Task-05 避让 |
| **Task-08** | pytest 复跑溯源 A-02 + T-01 机械批回归测试 | tests/**；doc：4-fail 溯源报告 | Task-02~06 任一完成 | 只读测试区+写报告 |
| **Task-09** | 配置治理 C-03 + 配置清单 | config/config.json（URL 对齐）；docs/audit/config_sources_*.md | Task-01 | config/ 唯一持有 |
| **Task-10** | 双系统处置 C-01（待 Q-05） | src/ai/**（归档标注）等 | Q-05 决策 | 与 Task-02 src/ai 子任务串行（先机械批后归档） |
| **Task-11** | 巨型文件职责图 C-02 + 轻重构 | auto_scheduler_v8.py / enhanced_predictor.py / self_learning.py / application_tools.py / engineer.py / api.py | Task-01 | 主链文件唯一持有；与 Task-02~06 对应文件互斥（串行） |
| **Task-12** | 收尾验证 Gate 1~5 + 最终报告 T-03/T-04 | reports/**、docs/audit/gate_verification_v4_*.md | 全部 | 收尾 |

**依赖关系图**

```
Task-01 基线
   ├─► Task-02 ─┬─► Task-04 ─┐
   │            ├─► Task-05 ─┼─► Gate 2 ─► Task-12 Gate 2~5 验收
   │            └─► Task-06 ─┤
   ├─► Task-03 ──────────────┘
   ├─► Task-07 ──► Gate 3 ───────────► Task-12
   ├─► Task-08 ──► Gate 5（pytest 全绿）
   ├─► Task-09 ──► Gate 4
   ├─► Task-10 ──► Gate 4（需 Q-05）
   └─► Task-11 ──► Gate 4（需 Q-06）
```

---

## 7. 验收标准（可量化，通过/不通过）

### Phase 1 / 2（Gate 1 / Gate 2）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-01 | I001 清零 | `venv/Scripts/ruff check src/ --select I001` | 0 |
| V-02 | F401 清零（白名单除外） | `ruff check src/ --select F401` | 0（白名单注明） |
| V-03 | RUF100 清零 | `ruff check src/ --select RUF100` | 0 |
| V-04 | RUF012 清零 | `ruff check src/ --select RUF012` | 0 |
| V-05 | RUF013 / UP045 清零 | `ruff check src/ --select RUF013,UP045` | 0 |
| V-06 | B008 清零且无共享可变默认回归 | 静态 0 + 新增单测覆盖「调用间状态不共享」 | 0 + 单测通过 |
| V-07 | G201/LOG015/UP031/PERF102 清零 | `ruff check src/ --select G201,LOG015,UP031,PERF102` | 0 |
| V-08 | ruff src ≤ 450 | `ruff check src/ --statistics` | ≤ 450 项 |
| V-09 | ruff scripts ≤ 200 | `ruff check scripts/ --statistics` | ≤ 200 项 |
| V-10 | noqa 附理由率 100% | 抽查 20 处含 RUF100 审计 | 0 空 noqa |
| V-11 | 机械批后 pytest 回归 | 改动模块相关测试 + unit 全跑 | 0 failed |

### Phase 3（Gate 3）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-12 | daily_check 评分 ≥ 85 | `venv/Scripts/python scripts/daily_check.py` | ≥ 85/100 |
| V-13 | 评分口径一致性 | 报告 P0 计数与分类表一致；F401/I001 不再出现在 P0 | 口径对照通过 |
| V-14 | 真实 P0 清零 | 报告中 P0 类 = 0 | 0 |
| V-15 | BUG 模式 ≤ 2 | 报告中 BUG 模式项 | ≤ 2（且均带理由） |
| V-16 | pytest 全量全绿 | **2026-09-13 实测基线 `611 passed / 2 skipped / 0 failed / 0 errors`（14'01"）**已建立；Gate 5 复跑对齐基线 | 0 failed / 0 errors（与基线一致） |

### Phase 4（Gate 4）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-17 | 配置 HTTTPS 统一 | grep `http://data.17500.cn` 于 src/config | 0（全 HTTPS） |
| V-18 | 配置清单覆盖 | `slot config_sources 清单` 覆盖表单所列 6 配置 | 100% |
| V-19 | 仓库卫生 | `git status --short` | 未跟踪 < 20，无 `_dtz_*`/`__probe__*` |
| V-20 | 巨型文件职责图 | `docs/audit/big_file_map_*.md` 存在且覆盖 >400 行文件 | 覆盖 ≥ 20 文件 |
| V-21 | src/ai 处置落地（若 Q-05=归档） | 归档后 import 健康检查 | 无 ImportError |

### 全量

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-22 | bandit 新增 HIGH/MEDIUM=0 | `bandit -r src -c .bandit.yaml` | HIGH=0 / MEDIUM=0（保持） |
| V-23 | ruff 总量 src+scripts ≤ 650 | 上表求和 | ≤ 650（自 1418 → −54%） |
| V-24 | 预测结果不变性 | `pl5_daily.py --dry-run` 修复前后对比 | top_k 集合差异 0 |
| V-25 | 日循环主链完整 | `pl5_daily.py --dry-run` | 16 步全完成 |
| V-26 | commit 可审查 | `git log` | 每 Task 独立 commit 带 Spec 编号 |
| V-27 | 无调试残留 | grep breakpoint/pdb/print（白名单外） | 0 |
| V-28 | 无回潮 | 重扫 Phase 1/2 已清规则 | 各 0 |

---

## 8. 文档产出要求

### 8.1 接口文档

| 文档 | 范围 | 格式 | 时机 |
|------|------|------|------|
| 配置单源清单 | 6 配置 → 引用方 | docs/audit/config_sources_date.md | Phase 4 |
| 巨型文件职责图 | >400 行 20+ 文件区段职责 | docs/audit/big_file_map_date.md | Phase 4 |
| 机械批验证日志 | ruff --fix diff 与统计 | docs/audit/ruff_mech_date.log | Phase 1 |
| Gate 验证报告 ×5 | 各 Gate 命令输出 | docs/audit/ | 各 Gate |
| daily_check 评分证明 | ≥ 85 | reports/daily/ | Phase 5 |
| 最终交付报告 | 全部修复与遗留清单 | 交付总结 | Phase 5 |

### 8.2 代码注释

| 约束 | 规则 |
|------|------|
| 模块 docstring | 新建/大改文件必须有 |
| 公共方法 | Args/Returns/Raises |
| 安全修复 | 注明风险与缓解 |
| noqa/nosec | 置于报错行 + 一行理由 |
| 为什么注释 | 写「为何改」（尤其结构性重构） |

### 8.3 调用示例

```python
# 机械批验证（venv 0.16.0 口径）
venv/Scripts/ruff check src/ --select I001,F401,RUF012,RUF013,B008 --statistics
venv/Scripts/ruff check src/ --fix   # 仅允许安全 fix 项

# B008 根治范式（禁可变默认，S-03）
def fetch_task(task_id: str, options: dict | None = None) -> Task:
    opts = options or {}            # 每次调用独立
    ...

# RUF012 根治范式（类级可变默认，S-01）
@dataclass
class TaskHistory:
    records: list[dict] = field(default_factory=list)   # 不共享实例

# G201 日志范式（S-04）
try:
    result = engine.run(task)
except Exception:
    logger.exception("run failed for %s", task.name)    # 带 traceback

# 评分口径验证
venv/Scripts/python scripts/daily_check.py    # 预期健康评分 >= 85

# 决策验证
venv/Scripts/bandit -r src -c .bandit.yaml    # HIGH=0 / MEDIUM=0 保持
git status --short                             # 未跟踪 < 20
```

---

## Spec 疑问清单（v4.0）

### Q-01: ruff 验收口径与规则子集（最高优先，沿用 v3.1 Q-01）
**现状**：venv 0.16.0 src=762 / scripts=656；ruff.toml 无 `[lint] select`，默认全部规则生效。
**需确认**：(1) 验收是否锁定 venv 0.16.0？(2) 是否接受在 ruff.toml 补 `[lint] select` 规则子集（排除非目标规则）？补子集后「≤450」目标成立；(3) 若不补子集坚持全默认规则，则目标应为「全默认规则下 ≤ 某阈值」，请拍板阈值。

### Q-02: 机械修复批的执行方式
**现状**：315 项 `--fix` 可自动修复（另 190 unsafe-fix）。
**需确认**：(a) 接受 ruff --fix 批量自动改（按模块分区、每区独立 commit）？(b) unsafe-fixes 是否允许（人工逐项审核后）？还是**全部人工改**（工作量估计高 5~8 倍）？

### Q-03: daily_check 评分口径修正是否认可
**现状**：评分 0/100 的根因是 F401(132)/I001(145) 被 daily_check 归为 P0「阻断性」（`score=100-P0*10-...` 直接扣负）。
**需确认**：认可「F401/I001/RUF*/UP*/SIM* 归入 P2，真实 P0 仅限语法错误/测试失败/凭据泄露/高危」的分类修正？修正后评分天然回升（预计 60~90 区间），是否以 ≥ 85 为验收线？

### Q-04: pytest 全量复跑结论（**已实测消解，具结**）
**现状与结论**：2026-09-13 全量实测 **`611 passed / 2 skipped / 0 failed / 0 errors`（14'01"，exit 0）**。09-12 日报「收集 613 / 通过 0 / 失败 4」**经同口径复跑证伪**：`daily_check` 的 pytest 计数来自 `_parse_pytest_summary` 正则抓取，当 pytest 输出被重定向/缓冲截断或执行被 900s 上限提前终止时，`grab` 抓到不完整片段 → 假失败报告（`run_cmd` timekills 或 stdout 截断导致只有「4 failed」片段而没有「passed」计数）。
**需要确认的剩余小项**：(a) 是否仍安装 pytest-timeout 插件以根除 daily_check 侧误报？（可选，非阻塞，不影响验收基线）(b) A-02 相应降级为「日常巡检防误报加固」（可选项），裁判口径以实测基线与 §7 V-16 为准？

### Q-05: src/ai 子系统（API/安全/性能/工作流框架）处置
**现状**：实测 src/ai 仅被自身、tests、scripts 引用，**生产业务链零引用**；README 却把它描述为「AI核心服务系统」（双系统并存）。
**需确认**：(a) 归档到 `docs/archive/`（保留测试、加显式 deprecated 标注）？(b) 删除（含测试）？(c) 保留现状？若归档，tests 引用需同步调整，是否接受？

### Q-06: 巨型文件治理深度
**现状**：auto_scheduler_v8 6169 行、enhanced_predictor 4230、self_learning 3765、application_tools 2471、engineer 2462、api 1951、advanced_sequence 1898。
**需确认**：(a) 本期仅轻重构+职责图（推荐，风险低）；(b) 还是其中 1~2 个文件允许晚期文件级拆分（需明确拆分边界与主链回归策略）？(c) 完全不动？

### Q-07: 配置多源策略
**现状**：6 套配置并存；`config.json:33` 明文 HTTP 与 `src/core/config.py:63-66` HTTPS 不一致。
**需确认**：(a) 仅统一 HTTPS + 输出配置清单（推荐）；(b) 或启动 Schema 合并专项（范围大，建议下期）？(c) 数据源回退（HTTPS 主源 + HTTP 内容校验回退）语义是否保持不变？

### Q-08: 工作区基线提交策略
**现状**：33 modified + 140 untracked（含多份旧 Spec、`54d93d5` 杂项文件）。
**需确认**：(a) 前置 `git add -A && git commit` 建立基线快照？(b) 未跟踪杂项（旧 Spec、临时日志）是否需要先归档/删除再提交？(c) 还是保持现状、直接叠加新改动？

### Q-09: 模型/特征版本堆积处置
**现状**：models/ 47 项（含 pkl、feature_versions、model_backups、cache、vector_index）。
**需确认**：本期是否做「保守清理」（仅清除失效/过期备份，保留可回滚版本）？还是完全不碰（数据治理后置，本期仅记录现状）？

### Q-10: knowledge_graph/graph.db 二进制变更如何处置
**现状**：`knowledge_graph/graph.db` 在 git 工作树中被标记修改，二进制 diff 不可审。
**需确认**：加入 .gitignore（仅保留初始化种子）？还是继续入库？

### Q-11: 验收数值微调
**现状**：本文 V-23 目标 ruff 总量 ≤ 650（自 1418 降 54%）；v3.1 原目标 ≤ 300。
**需确认**：若 ruff.toml 补 select 子集，本文目标是否可进一步收紧到 ≤ 300？还是以当前 650 为保守基线？

### Q-12: 实施节奏
**需确认**：逐 Gate 汇报推进（每个 Phase 完成即汇报，高风险点人工确认）vs 整段实施后一次性汇报？

---

> **文档结束**
>
> **相对 v3.1 的核心变化**：全新解析基线（2026-09-13 实测）；新增「评分口径 0/100 根因诊断」；新增 ruff 机械修复批（315 fixable）作为第一杠杆；新增 src/ai 双系统死代码处置决策点；新增配置 HTTPS 不一致事实与治理；巨型文件治理从「待决策」提升为显式 Task-11；验收目标按新基线重设。
>
> 请优先确认 **Q-01（ruff 口径）、Q-04（pytest 复跑）、Q-08（基线提交）**——它们决定 Phase 1 的实施动作与全部验收数字。确认后按 Task-01 → Gate 1 顺序进入代码实现阶段。