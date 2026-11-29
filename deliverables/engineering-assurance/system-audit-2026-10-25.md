# PL5 系统深度审计 · 模块协同性与状态一致性

> 审计时间：2026-10-25 08:50　|　范围：`src/`（325 个 .py）、`scripts/`（278）、`monitor/`（13）、新增 `data_quality_gate`
> 方法：ast 导入图（826 文件／23.8 万行）+ 状态文件新鲜度扫描 + 检测器调用链核对
> 结论口径：只判"是否协同"，不评价模型效果（后者见 `prediction_quality_audit`）
> **修复状态见 `system-audit-fixes-2026-10-25.md`（A1/A2/A7 已修，A4/A8 已出登记表）**

---

## 一、现状分析

### 1.1 架构：中心-放射 + 长尾

| 层次 | 事实 | 判断 |
|---|---|---|
| 高扇入核心 | `utils.logger` 扇入 **146**、`time_utils` **104**、`features.engineer` **66**、`data.collector` **57**、`core.config` **56** | ✅ 基础层收敛良好，日志/配置/时间只有一份 |
| 事实上的枢纽 | `adaptive.signal_gate` 扇入 **36（生产 27）**，被 7 个 `pl5_*` 研究模块 + 研究桥 + 指南桥 + `oc_control` 直接 import | ⚠️ 检测器同时充当"公共库"，改动爆炸半径极大（O-104 已实证） |
| 长尾 | `src/` 324 个模块：**活 247 / 孤立 41 / 包入口 36**（登记表 `module-registry-2026-10-25.csv`；⚠️ 见文末「勘误」）：`ai/*` 30+、`agents/*` 13、`adaptive/pl5_*` 7、`rl/*` 4、`curriculum/*` 4、`policies/*` 5、`cache/*` 2、`training/*` 3 | ❌ 死子系统仍在目录里，与活代码同级 |
| 脚本层 | `scripts/` **278 个：被引用 81 / 探针(零引用) 43 / 零引用待确认 154**（登记表 `script-registry-2026-10-25.csv`） | ⚠️ 其中一部分只被复检 prompt/文档引用（`_recheck_*.py`），形成"代码里找不到调用者、流程却依赖它"的隐性契约 |

### 1.2 流程：主链清晰，但"产出→消费"多处断链

| 环节 | 事实 |
|---|---|
| 主链 | 24 个任务，`auto_scheduler_v8` 统一编排；config-gated + 非阻断是共识（`signal_gate`/`horizon_drift`/`process_monitor` 均如此） |
| 同一指标多实现 | **过程监控三份实现**：① 主链 `task_process_monitor`（150/150/300）→ `results/process_monitor_<date>.json`；② `daily_check.check_process_monitor`（同样 150/150/300）**重新算一遍**，不读①的产物；③ `scripts/process_monitor_report.py` **写同一个文件名**（调度器注释自称"双写"，用 `writer` 字段区分） |
| 状态产生即终点 | `results/` 12 个非日期状态文件 **100% 停更 >30 天**；`models/` 43 个状态文件 **13 个（30%）停更 >30 天**（`pl5_*_state.json` 约 71 天，正好对应那 7 个孤立模块） |
| 观测中心 | `models/observability_center_state.json` 5 天未刷新，**根因 = 唯一写者 `scripts/build_observability_center.py` 没有任何调用者**（全仓仅其自身 docstring 提到自己）；而审计 §3.7 曾把它当判据 |
| 一等监视线 | `information_sentinel.py` 未接任何调度，只在 AI 复检轮手动跑 ⇒ 监视线依赖"人/AI 记得跑" |

### 1.3 可观测性：信号多、口径不统一

| 信号源 | 回答的问题 | 覆盖 |
|---|---|---|
| `pl5_guard`（60s） | 进程活着吗 | 主链存活 |
| `cycle_sentinel`（5min） | 周期在跑吗 | 同上，粒度更粗 |
| `daily_check`（P3） | 代码/数据健康吗 | **健康评分长期 0/100（16 轮）** ⇒ 红灯疲劳 |
| `process_monitor` | 分布漂移了吗 | 但产出无消费者（见 1.2） |
| `data_quality_gate`（10-25 新增） | 数据还是那份数据吗 | ✅ **唯一形成闭环的新件**：JSON → `daily_check` → 报告 |

> 结论：**"能看见"不等于"能协同"**。现有 5 个信号各自定义健康，没有单一系统健康视图；P3 恒 0 分说明评分模型本身已失效。

### 1.4 已经协同得不错的部分（避免只讲问题）

- 基础层单一：日志、时间、原子写、安全 pickle 都是唯一实现，扇入 19–146。
- 门控范式统一：`config-gated + fail-open + 非阻断 + 落台账` 已成事实标准（`signal_gate`/`horizon_drift`/`learning_artifact_sweep`）。
- 10-25 新增的数据面体检是**唯一"生产→契约 JSON→消费者→报告"全链路闭环**，可作为后续接线的样板。

---

## 二、问题清单

| ID | 问题 | 关键证据 | 严重度 |
|---|---|---|---|
| **A1** | 过程监控三实现、双写同一产出 | `auto_scheduler_v8.py:4424/4454`（自述双写）；`daily_check.py:1671`（重算不读产物）；`process_monitor_report.py` 同文件名 | 🔴 高 |
| **A2** | 观测中心状态文件陈旧，写者无人调用 | `build_observability_center.py` 全仓零调用；`models/observability_center_state.json` built_at=10-20 | 🔴 高 |
| **A3** | 产出即终点：大量报告/状态无消费者 | `results/` 12/12 停更 >30 天；`models/` 13/43 停更；过程监控 JSON 无人读 | 🔴 高 |
| **A4** | **41 个**模块零生产引用（勘误前误报 140），死子系统与活代码同级 | 修正版 ast 导入图（含相对 import）；`pl5_*_state.json` 冻结 71 天与孤立模块对应 | 🟠 中高 |
| **A5** | `signal_gate` 检测器兼公共库，扇入 27 | 7 个 `pl5_*` + 研究桥 + 指南桥 + OC 全依赖；O-104 一次改口径打满重启配额 | 🟠 中高 |
| **A6** | 统计原语重复实现 | CUSUM 散布 **6 个文件**（`process_monitor` / `direction_arbiter` / `machine_bias_detection` / `process_monitor_report` / `render_machine_bias_report` / `uniform_baseline_verification`）、chi2 **8 个**、SPRT **3 个**（`information_sentinel`/`learning_artifact_observatory`/`prediction_quality_audit`）；α=0.05 散落 12+ 模块 | 🟠 中高 |
| **A7** | 健康评分长期 0/100 | P1 6×3 + P2 62 + P3 155×0.5 的扣分算术；连续 16 轮 | 🟠 中高 |
| **A8** | 脚本层 65% 零引用，部分只被 prompt 引用 | 183/278；`_recheck_model_layer_state.py` 等只在复检提示词里 | 🟡 中 |
| **A9** | 任务状态只记"跑没跑"，不记"产出是否可用" | `workflow_state` 只有 status；邮件真伪要靠 `grep + lock` 双证据 | 🟡 中 |
| **A10** | 180 个文件注入 `sys.path`；双 Python 环境（venv / venv_tf 6200 文件） | 模块身份依赖 cwd；误用解释器会静默改变行为 | 🟡 中 |

---

## 三、根因说明

| 根因 | 说明 | 对应问题 |
|---|---|---|
| **R1 追加式生长，无回收机制** | 每来一个需求就新增模块/脚本，验收停在"能跑出结果"，从不问"谁还会用"。三个月后孤儿自然沉淀为 43% | A3 A4 A8 |
| **R2 检测器没有统一契约** | 虽有 `src/core/detection/framework.py`，但它自己就是孤立的。于是每个检测器自带阈值、自带报告格式、自带 state 文件，无法互相比较 | A5 A6 |
| **R3 以"文件"作集成点，无 state registry** | 谁写、谁读、多久该刷新，全靠口头约定；文件老化没有任何机制报警（直到人工发现） | A2 A3 A9 |
| **R4 消费侧缺位** | 设计文档写到"产出 X"，没写到"谁在什么时点读 X、读不到怎么办"。10-25 补的 `data_quality_gate` 正是因为补了消费侧才闭环 | A1 A3 A9 |
| **R5 健康口径分裂** | guard/sentinel/daily_check/OC 各自定义"健康"，P3 又是复合扣分，任何单点红灯都不代表系统真有问题 ⇒ 红灯疲劳，真信号被淹 | A7 |

---

## 四、改进建议（按优先级）

### P0 —— 本月，低成本高收益（都不改预测主链）

| # | 动作 | 验收 |
|---|---|---|
| 1 | **过程监控单一真源**：`daily_check.check_process_monitor` 优先读**最新的** `results/process_monitor_<date>.json`，并用 `history_last_period` 与当前 `pl5_history` 末行期号比对——一致才复用，不一致（数据已更新）才回退重算；`process_monitor_report.py` 改为只读不写 | 同一期内两条路径结论逐字段一致；主链不再出现双写；口径切换后 `daily_check` 的「过程监控」仍 pass |
| 2 | **OC 状态定性**：要么把 `build_observability_center.py` 挂到主链尾（`learning_artifact_sweep` 之后），要么明确降级为人工工具并从所有判据里移除（10-25 已把 §3.7 切到 `logs/oc_learning_artifacts.json`，剩收尾） | 判据不再指向无人刷新的文件 |
| 3 | **模块清单登记**（只读盘点，不动代码）：输出 `src/` 每个模块的 owner / 消费者 / 最后被引用时间，把 140 个孤儿分三类：删除 / 归档 / 待接线 | 产出一张 CSV + 处置建议，供你逐条拍板 |
| 4 | **健康评分修复**：先算清 P3 扣分算术（为何恒 0），把"恒红"改成"分级 + 只对新增问题计分" | 评分能在正常日给出非 0 值 |

### P1 —— 本季度

| # | 动作 | 验收 |
|---|---|---|
| 5 | **统计原语下沉** `src/core/stats/`（psi/kl/cusum/chi2/sprt/permutation 各一份），检测器只调不实现 | 替换前后同一输入逐位一致（等价性测试）再删旧实现 |
| 6 | **检测器统一契约**：`detect(history) -> {status, n, thresholds, evidence, mde}`，统一落 `logs/detectors/<name>.json`；接线与否由一张配置表决定 | 新检测器接入只需实现契约 + 登记，不改主链 |
| 7 | **消费侧强制项**：新报告必须在文档里写"消费者 / 读取时点 / 读不到怎么办"，否则不予合入 | 评审清单加一条 |
| 8 | **脚本归档**：183 个零引用脚本按"一次性探针 / 被 prompt 引用 / 待接线"分类，前者移入 `_archive/` | `scripts/` 数量降到 120 以内 |

### P2 —— 半年

| # | 动作 |
|---|---|
| 9 | 双环境治理：`venv_tf` 加 README 标注"仅离线实验"，启动脚本硬校验解释器路径 |
| 10 | 逐步消除 `sys.path` 注入（180 处），改为可安装包或统一 `PYTHONPATH` 入口 |

---

## 五、一句话结论

**基础层是协同的（日志/配置/门控范式统一），检测层是各自为政的（三份过程监控、5 处 CUSUM、140 个死模块），状态层是断链的（产出即终点、写者无人调用）。**
问题不在"有没有做"，而在"做完没人接"——这与 10-25 补数据面体检时暴露的规律完全一致：**补上消费者，模块才成为系统的一部分。**

---

## 勘误（2026-10-25 09:20）

首版审计的导入图**未解析相对导入**（`from .x import y`，`level>=1`）：`ast.ImportFrom.module`
只给出 `"x"`，而模块表键名是 `"src.core.pkg.x"`，两者匹配不上 ⇒ 这类引用被整片漏计。

修正后重算（`fix` 后重跑同一脚本）：

| 指标 | 首版（错） | 修正后 |
|---|---:|---:|
| 活模块 | 163 | **247** |
| 孤立模块 | 94 | **41** |
| 仅测试引用 | 30 | （并入孤立/活，按测试引用单独标注） |
| 疑似动态 | 1 | 归入孤立并标注 |

**影响**：首版"140 个孤儿 / 43%"的说法作废，正确数是 **41 个（12.7%）**。
处置清单已重做（`disposal-plan-2026-10-25.md`），并且首批归档从原计划 24 个缩到 **6 个**——
原因之一是 `src/agents/orchestrator.py` 与 `src/core/training/__init__.py` 通过相对 import 依赖了那些模块，
按原计划移动会**直接打断主链**。

**教训**：写静态分析工具时，"孤儿"这类结论必须先证明"零引用"，而**相对导入是默认写法**，
漏它等于把依赖图砍掉一半。以后任何"X 个模块无人用"的结论，都要先拿一个已知被引用的相对导入模块做阳性对照。
