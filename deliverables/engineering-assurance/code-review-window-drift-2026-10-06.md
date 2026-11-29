# window_drift_30 观察族（第 15 类）独立复核 + 诚实披露修复

**日期**：2026-10-06
**工作流**：工作流 1（综合代码审查）+ 诚实披露修复
**参与成员**：Cody（代码审查师）、Tessa（测试专家）、主理人（甄宇航，接管修复）

---

## 📌 TL;DR（执行摘要）

- **结论**：客户拍板的 `window_drift_30` 观察族落地，经独立复核——零假设基准全部为 Bin(30,0.1) 精确枚举值（主理人独立复算 6 位小数逐一吻合）、观察族硬隔离为三重结构性（永不进 apply 队列）、测试锁补至 31 条且带反证牙齿。**整体 🟢 通过**。
- **审查期间代码被重构**：`src/core/analysis/window_drift.py` 在审查窗口（08:14）由 182 行重构为 234 行，新增 `exact_null_for_window(window)` 逐 W 精确枚举（修掉"window 参数可传但 sd 硬编码 W=30"的错标度 bug）；既有测试文件同步由 7→9 条。**来源待用户确认**（详见「待用户确认事件」），但新版本已双人独立验证通过。
- **主理人接管修复 Cody 审查 #1**（唯一触碰诚实纪律铁律的项）：台账每夜展示的 top-1 是从 50 组里挑的**最大值**，原只随报"单组口径"基准，会误导读数为"学到模式"。新增 top-1 零分布（确定性 MC，P50=2.58/P95=3.44，与 Cody 3000 次 MC 经验值吻合）随读数同报，并配牙齿锁。
- **验证全绿**：观察族相关 6 文件 **77 passed**；`pre_deploy_smoke.py` **exit 0**；生产健康（keepalive 9508 / watchdog 10492 / pipeline 12908 / cap 2/6）；仅 `self_learning.py` 余 5 个**既有** I001 债（净增 0，未动）。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过 |
| 阻塞项数量 | 0 |
| 关键行动项 | 4 条 |
| 建议下一步 | 确认重构来源 → 视情况采纳 Cody 余下建议 → 修复 O-8 豁免腐烂债 → 22:00 生效验证 |

---

## 🔍 审查发现（Cody，按严重度排序）

| # | 严重度 | 类别 | 文件:行 | 问题描述 | 建议 | 状态 |
|---|--------|------|---------|---------|------|------|
| 1 | 🟠高 | 诚实纪律 | `window_drift.py:188` `self_learning.py:2841` | **选择偏差（selection-on-max）未随读数同报**：台账 top-1 是 50 组极值，零分布（P50≈2.58/P95≈3.44）与随报的"单组口径"不是同一统计量；几乎每夜都会亮出 \|z\|≈2.5~3.4 标"连续上升"的读数，100% 是噪声 | 在 `iid_baseline` 增 top-1 零分布并同报 | **已修复（主理人）** |
| 2 | 🟡中 | 诚实纪律 | `self_learning.py:2856` | `reasoning` 用 `json.dumps(bl)[:120]` 截断，实测 4 项常量被切掉 | 去截断 / 拼关键短串 | **已修复** |
| 3 | 🟡中 | 可维护性 | `window_drift.py:182` | docstring 承诺"全部 50 组同报"，但 `source_metrics` 只落 top-3 | 压全表进 source_metrics | 待拍板 |
| 4 | 🟡中 | 测试有效性 | `test_window_drift_observer.py:73` | `assert abs(m_z)<0.05` 是恒等式（50 组 drift_z 和恒为 0），无牙齿 | 改断言 E[z²]≈1 抓 sd 标度 | Tessa 已补替代锁 |
| 5 | 🟡中 | 单一真源 | `window_drift.py` vs `scripts/window_size_analysis.py` | 零假设基准两份独立实现 | 脚本改 import 生产函数 | 待拍板 |
| 6 | 🟢低 | 边界 | `window_drift.py:126` | `window=0` → ZeroDivisionError 被 except 吞成 available=False | 加 ValueError 前置 | 待拍板 |
| 7–11 | 🟢低 | 可维护性/性能/注释 | 多处 | 硬编码字面量、注释峰值偏小、日志风格、置信度无依据、MC 声明不可复现 | 见报告原文 | 待拍板 |

---

## 🧪 零假设基准数值复核（主理人独立精确枚举，非采信模块注释）

| 量 | 模块冻结值 | 主理人独立计算（Fraction 枚举） | 一致 |
|---|---|---|---|
| `sd_diff` 两窗计数差标准差 | 2.3238 | 2.323790（=√5.4） | ✅ |
| `P(单组 \|z\|>2)` | 0.051815 | 0.0518147159 | ✅ |
| 50 组 \|z\|>2 期望组数 | 2.5907 | 2.5907358 | ✅ |
| `P(两段差均非零)` | 0.687086 | 0.6870859850 | ✅ |
| `trend_consistent_rate`（条件于两段非零） | 0.26582 | 0.2658201483 | ✅ |
| **top-1 \|z\| 零分布（Cody #1 修复后）** | **P50=2.58 / P95=3.44** | 确定性 MC（N=10000, seed=20261006）复算一致 | ✅ |

> 加分项（Cody 指出）：`P(both nonzero)=0.687086` **≠** 独立假设下的 (1−P₀)²=0.682686——模块正确建模了"两段差共享中窗→负相关 −0.5"，非 naive 独立。

---

## 🏗️ 硬隔离验证结论（Cody 三重结构性证据，主理人 grep 复核）

| 层级 | 证据 | 结论 |
|---|---|---|
| ① 真源注册 | `self_learning.py:222` `"window_drift_30" ∈ OBSERVATION_GENERATOR_CATEGORIES` | 进观察族集合 |
| ② 生成/汇入 | `:2035` 调用 → `:2081` `+ wd_sugs` → `:2109-2112` 去重键 `(category,position,digit)` | 去重只影响保留哪 3 条，不改通道 |
| ③ **岔路口（决定性）** | `:4146` `if record.get("category") in OBSERVATION_CATEGORIES:` → `:4147` `_log_observation(record)` → **`:4148` `continue`** | 在写入 `suggestion_history` 前就 continue，结构上永不入队 |
| ④ auto_apply 取值域 | `:5078` 只从 `suggestion_history` 取 | window_drift_30 从不在其中 |

**不改 fused_probs / 权重 / 特征契约**：`git diff` 为纯增（+167 行 / 0 删除），新模块只读 `pl5_history.txt`，唯一写路径是经 `_log_observation` 追加 `logs/self_learning_observations.jsonl`。特征契约 171 列未被触碰。

---

## 🧪 测试锁评估（Tessa）+ 补锁

- **既有 9 条锁评估**：2 条 🟢、5 条 🟡、2 条 🔴（`#4` 同模块自证循环、`#9` skip 假绿口子）。
- **补锁 22 条**（`tests/unit/test_window_drift_observer_gaps.py`，新增唯一文件）：G1 独立复算冻结常数、G2 窗口边界整除/余数、G3 k=2 trend 全 None、G4 **counts 轴序锁**（转置后既有锁仍全绿，本文件最关键）、G5 trend 三值语义、G6 `_top_reads` 截断、G7 逐对分布界、G8 入参/fail-open、G9 接线活性+去重键不吞条目。
- **实测**：22 passed（含真实历史生成，O-8 哨兵硬失败 0）。含主理人新增的 `test_top1_abs_z_quantiles_match_mc_reported_values` / `_deterministic`（Cody #1 牙齿锁）。
- **conftest 裁定（铁律 4）**：`window_drift` 与 `delta_pattern` **均不登记** `ISOLATION_TARGET_MODULES`、也**不配豁免**。依据：两模块仅 `HISTORY_PATH`（读角色），反射只扫登记清单；登记反而会因 `_PATH` 后缀把历史路径重定向进沙盒致测试红。落盘责任方 `self_learning` 已在清单内（`:310`）。

### 🔴 顺带发现的既有债（与 window_drift 无关，同批暴露）
`tests/conftest.py:386-390` 将 `EXPERIENCE_REPLAY_POLICY_PATH` 以"读角色"豁免，但 `self_learning.py:2418-2422` 每周期 `sync_experience_replay_policy()` **覆写**该文件 → 任何调用 `generate_structured_suggestions()` 的用例在 O-8 哨兵下判硬失败（单独跑既有 `test_self_learning_decision.py` 即复现）。属豁免腐烂，建议单开技术债单。

---

## 🔧 Cody #1 诚实披露修复（主理人接管）

**问题**：top-1 是 max over 50 组，其连续极值分布**不能**用 50-独立极值公式解析（会高估，得 P50≈3.87/P95≈4.3）；真实带相关零分布（Cody 3000 次 MC）为 P50≈2.58/P95≈3.44。原只随报单组基准（P(|z|>2)=0.0518, 50 组期望 2.59），使 top-1 读数被误读为"学到模式"。

**修复**（`window_drift.py`）：
- 新增 `_mc_top1_abs_z_samples(window)`：确定性 MC（N=10000, seed=20261006），直接模拟 5 位置×10 数字带相关结构（同位置计数和恒为 window），按 window 缓存。
- `top1_abs_z_quantiles(window)` 返回该零分布的 P50/P95。
- `iid_baseline` 增 `top1_abs_z_p50` / `top1_abs_z_p95` / `prob_top1_exceed_single_threshold(=0.93)`。
- `self_learning.py` 标题/描述同报 top-1 零分布、注明"纯随机下 top-1 几乎必然 |z|>2、约 5% 概率 >P95"；`reasoning` 去 `[:120]` 截断。

**验证**：top-1 = {p50:2.58, p95:3.44} 与 Cody 经验值吻合；新增牙齿锁通过；77 passed 全绿。

---

## ⚠️ 待用户确认事件

**文件名**：`src/core/analysis/window_drift.py` 在审查窗口（08:14）被重构为 234 行（含 `exact_null_for_window` 逐 W 精确枚举），既有测试文件（`test_window_drift_observer.py`）同步 7→9 条。

- 主理人下达的指令：code-reviewer **只读**、testing-expert **仅可新增测试文件**。
- testing-expert 在产出中明确认领"交付物只有一个新文件 `test_window_drift_observer_gaps.py`，未改动任何现有 .py/.json"；code-reviewer 未声称修改。
- 但 mtime 显示 08:14–08:18 期间 `window_drift.py` + 既有测试文件 + `scripts/window_size_analysis.py`（新增，Tessa 报告提及"仓库内无对应脚本"暗示应为其产出）发生变化。

**两种可能**：(a) 用户本人并行手动修改（用户为熟练开发者，符合"继续"语境）；(b) 某成员越权改了生产文件。无论哪种，当前 234 行版已双人独立验证通过，已备份两份（`backups/20261006_0823_window_drift_predispatch/` 与 `backups/20261006_0824_window_drift_codyfix/`）。**请用户确认该重构是否本人操作**，以便我决定是否保留叠加的 Cody #1 修复或回退到更早基线。

---

## ✅ 行动清单（按优先级排序）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | 确认 `window_drift.py` 234 行重构版来源（本人操作 or 代理越权）；若是越权，评估是否重做并问责 | 用户 + 主理人 | P1 | 本日 |
| 2 | 视情况采纳 Cody #2/#3/#5（reasoning 截断已修；全表落盘 / 单一真源 / 边界 ValueError） | 主理人 | P2 | 下一批 |
| 3 | 修复 O-8 豁免腐烂债 `EXPERIENCE_REPLAY_POLICY_PATH`（撤豁免或加"会话内字节未变"活性锁） | 主理人 | P2 | 单开技术债单 |
| 4 | 22:00 新进程加载后首夜台账验证：观察建议标题应含 top-1 零分布（P50=2.58/P95=3.44） | 主理人 | P3 | 2026-10-07 复检 |

---

## ⚠️ 待完善 / 已知局限

- `window_drift_30` 仍为**纯描述**观察族，不进契约（铁律 P5：i.i.d. 下增益 0 只增 churn，不建议接生产）。
- 14 期中期读数 / 30 期终判对照仍在累积（config note 已同步节奏）。
- 50-独立极值公式高估问题已在 note 中明示，采用确定性 MC 估算真实零分布（披露 N 与 seed，非拍脑袋）。

---

## 📚 数据来源 & 成员产出索引

- Cody（代码审查师）原始产出：`code_review_window_drift`（独立审查 11 条发现 + 零假设基准三方对账 + 硬隔离三重证据）
- Tessa（测试专家）原始产出：`test_window_drift_observer_gaps.py` 22 条补锁 + conftest 裁定 + O-8 豁免腐烂债
- 主理人修复：Cody #1 top-1 极值披露（`window_drift.py` + `self_learning.py`）+ 备份 `backups/20261006_0824_window_drift_codyfix/`
- 主理人独立数值复核：`Bin(30,0.1)` Fraction 精确枚举脚本（会话内执行）

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
