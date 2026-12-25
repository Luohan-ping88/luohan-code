# PL5 项目资料归档 · 索引（2026-12-15 → 2026-12-25）

> 归档生成日：2026-12-25　｜　范围：2026-12-15 至今（含头尾两日）
> 归档原则：**只读汇总**。源仓库与共享目录均未改动；所有条目保留原始格式（Markdown / HTML / JSON / TXT / patch 不转码、不重排）。
> 总览：[overview.html](overview.html)　｜　缺失说明：[missing.md](missing.md)　｜　完整包：[pl5-archive-full.zip](pl5-archive-full.zip)

---

## 0. 来源与范围

| 编号 | 来源 | 访问方式 | 取用内容 |
|---|---|---|---|
| S1 | 仓库 `Luohan-ping88/luohan-code`（挂载于 `/workspace/luohan-code-g51p5033`，HEAD `7a78f72` = `origin/main`，2026-12-25 11:24） | 只读 | `docs/reports`、`docs/audit`、`deliverables`、`models` 实验证据 JSON |
| S2 | 共享目录 `/home/trae/pl5-round-2026-12-24`（12-24 只读轮重建树，分支 `round-2026-12-24`，HEAD `e60bcfc`） | 只读 | `deliverables` 夜间报告与日循环日志、`docs/audit` 理论文档、`models` 实验证据、`logs/` 日志样本 |
| S3 | 共享目录 `/home/trae/pl5-push-20261224` | 只读 | 12-24 轮未推送补丁包（3 个 patch）与 bundle 说明 |

**关于"仓库只有 1 个提交"**：S1 是压缩导入的快照（`git log` 仅 `7a78f72`），因此"版本升级与推送记录"不能从 S1 的 commit 序列复原；完整提交序列（`a1d610b` 12-15 → `e60bcfc` 12-23）取自 S2 的 `repo/.git`，12-25 的推送状态取自 S1 的 `HEAD` 与 `origin/main` 比对。两类来源在下方逐条标注，不混用。

**分类口径**

- ①**系统优化升级**：结构评审、代码改动与 P0/P1 修复、质量门禁、版本升级与推送记录。
- ②**日循环运行**：每轮运行报告、关键日志、目标期号、成功步骤数、异常与重试。
- ③**理论与算法创新**：形式化定义、命题与证明、可复现实验设计。
- ④**实验证据**：③对应的落盘 JSON（固定种子、可复核）。

同一轮既含 ① 又含 ② 时，**文件不拆分、按主归属归入一类**，另一类在索引中以"参见"指向，避免同一份原报告出现两个副本。

---

## 1. 按日期索引

| 日期 | 轮次性质 | ① 系统优化升级 | ② 日循环运行 | ③ 理论创新 | ④ 实验证据 |
|---|---|---|---|---|---|
| 2026-12-15 | 定时任务 + 覆盖补齐 + 任务图契约（第 35 轮） | [覆盖补齐报告](01-系统优化升级/2026-12-15/coverage_task_2026-12-15.md)、[P1-3 任务图契约](01-系统优化升级/2026-12-15/iteration_p1-3_task_graph_2026-12-15.md) | [定时任务 bf3b2c9a 执行报告](02-日循环运行/2026-12-15/scheduled_task_bf3b2c9a_2026-12-15.md) | — | — |
| 2026-12-16 / 12-17 | 仅覆盖类测试提交（`8b86767`、`6ff5ef2`） | 无报告（见 missing.md） | 无报告 | — | — |
| 2026-12-18 / 12-19 | 无提交、无报告 | — | — | — | — |
| 2026-12-20 | 夜间自主迭代（补丁接收 + P0 修复 + 创新） | [夜间报告 20261220](01-系统优化升级/2026-12-20/PL5_夜间自主迭代报告_20261220.md)、[预测内核实证审计 HTML](01-系统优化升级/2026-12-20/PL5_预测内核实证审计_20261220.html) | [日循环关键日志与栈取证](02-日循环运行/2026-12-20/PL5_日循环_20261220_关键日志与栈取证.txt) | [开奖过程在线监测理论](03-理论与算法创新/draw_process_monitor_theory_20261220.md) | [监测实验 JSON](04-实验证据/draw_process_monitor_experiment.json)、[在线台账 JSON](04-实验证据/draw_process_monitor.json) |
| 2026-12-21 | 夜间自主迭代（P0-1…P0-4 修复） | [夜间报告 20261221](01-系统优化升级/2026-12-21/PL5_夜间自主迭代报告_20261221.md) | [日循环关键日志 20261221](02-日循环运行/2026-12-21/PL5_日循环_20261221_关键日志.txt) | [重启混合 e-process 理论](03-理论与算法创新/restart_mixture_theory_20261221.md) | [RME 实验 JSON](04-实验证据/restart_mixture_experiment.json) |
| 2026-12-22 | 夜间自主迭代（多重检验口径 + 阶段预算 + 两道门） | [夜间报告 20261222](01-系统优化升级/2026-12-22/PL5_夜间自主迭代报告_20261222.md) | [日循环关键日志 20261222](02-日循环运行/2026-12-22/PL5_日循环_20261222_关键日志.txt) | [通道级 e 值与流级 α-分配门理论](03-理论与算法创新/evalue_stream_gate_theory_20261222.md) | [e 值实验 JSON](04-实验证据/evalue_fdr_experiment.json) |
| 2026-12-23 | 仅 12-22 报告的补记提交（`752734e`、`6d09150`、`e60bcfc`） | 并入 12-22 报告（见 missing.md） | 无独立日志 | — | — |
| 2026-12-24 | 只读结构梳理轮 + 夜间修复轮（6 结论 / P0×3 / P1×4） | [结构质量分析](01-系统优化升级/2026-12-24/PL5_结构质量分析_20261224.md)、[夜间报告 20261224](01-系统优化升级/2026-12-24/PL5_夜间自主迭代报告_20261224.md)、[推送包 3 个 patch](01-系统优化升级/2026-12-24/推送包/) | 云端**未实跑**（启动条件 dry-run 核验，见 12-24 报告 §4） | [技能可识别性 SIB 报告](03-理论与算法创新/skill_identifiability.md) | [SIB 证据 JSON](04-实验证据/skill_identifiability.json)、[守护日志样本](02-日循环运行/运行日志样本/cycle_sentinel_20261224.log) |
| 2026-12-25 | 版本口径修复（`7a78f72`，V10.4） | 提交摘要见 §2.7；无独立报告 | 无 | — | — |

---

## 2. ① 系统优化升级 — 逐轮明细

### 2.1 2026-12-15（第 35 轮，定时任务轮）

- **覆盖补齐**（[coverage_task_2026-12-15.md](01-系统优化升级/2026-12-15/coverage_task_2026-12-15.md)）：审查近 10 天并入 `main` 的非文档提交，判定 `f8e0c96`（O-35 告警补 caller）兜底分支未覆盖 → 补 2 例；`1d2dc92`（6 处 `[silent-except]` 降级）运行时分支零覆盖 → 补 8 例。起始 HEAD `fe79f61`。
- **任务图契约**（[iteration_p1-3_task_graph_2026-12-15.md](01-系统优化升级/2026-12-15/iteration_p1-3_task_graph_2026-12-15.md)）：以 `config/scheduler_config_v8.json` 重建主链，实测 **29 步**、与线上 `logs/scheduler_v8_status.json::task_chain` 逐项相等、29/29 有处理器；旧 `test_scheduler_chain.py` 锁的是静态旧图副本，对真实主链无锁定力。零生产代码改动。
- 对应提交：`ae8361e`（覆盖 6 处降级分支）、`fe79f61`（P1-3 契约）、`f8e0c96`（O-35 caller）、`2b2d461` / `545fa52`（当日报告）。

### 2.2 2026-12-20（夜间轮，补丁接收 + 结构评审 + P0/P1）

[PL5_夜间自主迭代报告_20261220.md](01-系统优化升级/2026-12-20/PL5_夜间自主迭代报告_20261220.md)｜[PL5_预测内核实证审计_20261220.html](01-系统优化升级/2026-12-20/PL5_预测内核实证审计_20261220.html)

- 基线 `01dbf8c`（= 当时 `origin/main`）；`0001-feat-evaluation.patch` 以 `git am --3way` 一次通过：**22 文件 / +3885 −53**，落点 `9a8434d`。
- 新增 10 个模块：`proper_scoring_gate` / `regime_policy` / `information_channel_audit` / `hypothesis_miner` / `coverage_optimizer` / `no_signal_gate` / 3 个 audit 脚本 / 2 个测试。
- 结构评审：**P0 ×2（已修）、P1 ×6、P2 ×4**，均带 `文件:行` 证据。
- 全量回归：**4062 passed / 32 failed / 22 skipped**，O-8 生产零写入硬失败 0；32 项均为环境既有（Windows 盘符、flock、numpy 只读数组）。
- 推送：无 GitHub 凭据，`git push origin HEAD:main` 失败 → 按预案导出 patch + 文件清单到共享目录（该目录现已不可找回，见 missing.md）。

### 2.3 2026-12-21（夜间轮，P0 修复）

[PL5_夜间自主迭代报告_20261221.md](01-系统优化升级/2026-12-21/PL5_夜间自主迭代报告_20261221.md)

- 接收上一轮 4 个未推送提交（`01dbf8c → 23fa5d6 → 1ce20e7 → 362dc7e → 3c9fd06`，零冲突）。
- **P0-1** 报警无出口 → 接 `notify_draw_process_alarm`（边沿触发 + 恢复 resolve）；**P0-2** 特征配置双源漂移（22 组 vs 21 组）→ 登记 + 排除集对齐；**P0-3** 测试硬编码 `F:/PL5`（3 文件 5 处）→ 仓库根相对路径；**P0-4** `signal_gate` 扇入 31 > 上限 30 → 回落 facade。
- 量化基线：`src/` 358 文件 / 146,538 行；`auto_scheduler_v8.py` 6,891 行；`except Exception` 1,343 处；ruff（CI 口径）0 error；覆盖率 45.15%。
- 推送：无凭据 → 导出 **10 个补丁**并在干净 worktree 自验证零冲突。

### 2.4 2026-12-22（夜间轮，多重检验口径 + 阶段预算 + 两道门）

[PL5_夜间自主迭代报告_20261222.md](01-系统优化升级/2026-12-22/PL5_夜间自主迭代报告_20261222.md)

- **N-1（P0）**：`hypothesis_miner` 每批 120 个强相关通道用 BH，PRDS 不可证；实测"至少一次假 survivor" = 0.90（BH）/ 0.57（BY）/ 0.00（流级门）→ 新增通道级 e 值 + e-BH + 流级 α-分配门，**影子统计**不改判定口径。
- **P1-3** 18 个 `config/*.json` 无结构约束 → `config_schema` 单一实现 + CI 棘轮；**P2-1** `evaluation` 45min / 30 窗口两处硬编码 → 阶段预算 + 心跳收口 `stage_budgets`；**P2-3** 盘符字面量 259 处 → 棘轮门。
- 本轮代码/文档提交 8 个（`2a3c0ea`…`5a04d97`），连同上一轮恢复的 10 个，`01dbf8c..HEAD` 共 18 个。
- 推送：`origin/main` 仍停 `01dbf8c`，无凭据 → `git format-patch` 全量导出 + 新 worktree 重放 **17/17 零冲突**、`ruff` 全通过、四道门 PASS、关键回归 151 passed；自验证中发现并修复 `def2bd4`（盘符门跳过自身用例）。

### 2.5 2026-12-24 只读轮（结构质量分析）

[PL5_结构质量分析_20261224.md](01-系统优化升级/2026-12-24/PL5_结构质量分析_20261224.md)

- 对象：重建树 `/home/trae/pl5-round-2026-12-24/repo`，分支 `round-2026-12-24`，HEAD `e60bcfc`（`01dbf8c` + 18 个补丁）；**只读，未改任何代码/配置**。
- 5 条结论：C1 生产契约锁 `CONTRACT_LOCK.json` 不在仓库 → 云端与生产行为分叉（每次日循环动态特征验证 115.41 min、`select_top` 被覆写 171→50/100）；C2 `select_top` 20 文件 130 处、契约解析无单一真源；C3 任务图/配置 4 份副本，漏登记即 `task_handler is None → SKIPPED`；C4 宽泛 `except` 棘轮门未接 CI，基线 1,345，真正"无声吞掉" 311 处（23.6%）；C5 `auto_scheduler_v8` 98 个方法中 63 个（3,218 行 / 50%）从未在任何测试出现，且无 per-file 覆盖率基线。

### 2.6 2026-12-24 夜间轮（修复 + 门禁 + 创新）

[PL5_夜间自主迭代报告_20261224.md](01-系统优化升级/2026-12-24/PL5_夜间自主迭代报告_20261224.md)｜[推送包/](01-系统优化升级/2026-12-24/推送包/)

- 基线 `babe859`。6 条结论 C1–C6；问题清单 **P0 ×3 / P1 ×4 / P2 ×2**。
- 已实施：① guard/sentinel 启动闭环接 `cycle_recovery.run()` 终态机（`RESTARTED`/`SKIPPED`/`ESCALATED`，新增退出码 5）；② 配额 override 审计持久化（`_audit_fields()`）；③ `test_restart_cap.py` 契约显式化 + 新增 3 条；④ 宽泛 `except` 全树棘轮接 CI（基线固化 **1,845**）；⑤ `launch_detached()` 启动单源化；⑥ 自愈层依赖表补登记（O-81 当场抓到的缺口）。
- 验证：`ruff` 全通过、`big_file_gate`/`am_gate` PASS、`test_restart_cap` 14 passed、`test_cycle_recovery` 10 passed、`test_skill_identifiability` 17 passed；全量 **4056 passed / 38 failed / 22 skipped / 2 errors**，用 `babe859` worktree 对照确认 **本轮未新增失败**。
- 版本/推送：本地提交 `492376b`（补丁 0001）→ `a26fe0c`（报告补全，0002）→ `f6c02cb`（去掉文件尾空行使 `git diff --check` 清零，0003）。`git push` 报 `could not read Username`、`gh auth status` 未登录、SSH 22 超时 ⇒ **推送阻塞**，产物落 `/home/trae/pl5-push-20261224/`（3 patch + `luohan-code-f6c02cb.bundle`，31.7 MB）。

### 2.7 2026-12-25（版本口径修复，已推送）

- 提交 `7a78f72`（2026-12-25 11:24:32 +0800）`fix(email): 邮件版本改为跟随当前代码，不再回显上次训练的旧值`。
- 现象：升级 V10.4 后邮件仍显示 V10.3。根因：邮件"模型版本"取 `logs/training_info.json` 的 `model_version`，而该值是**上次训练时**写入的。
- 改动：新增 `src/core/utils/version_display.py`（展示口径 = `src.__version__` 派生的 `SYSTEM_VERSION`，旧值存 `model_version_recorded`）；`src/__init__.py` 增 `SYSTEM_VERSION`（当前 `__version__ = "10.4.0"` → 展示 `V10.4`）；`reporting.py` 与 `analyze_and_send.py` 两条链路同源归口；+5 条测试。
- 推送状态：S1 `HEAD` = `origin/main` = `7a78f72` ⇒ **已推送成功**（与前几轮"无凭据"形成对比；该轮无独立轮次报告，见 missing.md）。

---

## 3. ② 日循环运行 — 逐轮明细

| 日期 | 入口 | 起止 | 墙钟 | 目标期号 | 成功步骤 | 异常 / 重试 |
|---|---|---|---|---|---|---|
| 2026-12-15 | 计划任务 `bf3b2c9a`（Windows） | 00:00:18 起，约 25 min 收口 | — | 报告未单列（归档 2026070–2026334，254/255 reconciled） | 引用 12-14 补跑记录：**29/29**，失败/超时为空 | `|ERROR|` 0；WARNING 4 条（M2 影子退化 2、熔断 1、O-35 权重清空 1）；无重试记录 |
| 2026-12-20 | `python pl5_daily.py schedule --once`（Linux 沙箱） | 23:48:16 → 00:24（人工终止） | — | 未到达预测步骤（数据入库至 **2026340**；按序列下一期应为 2026341，报告未明示，属推算） | **3 步可达**：`data_fetch` ✓（7815 条）、`continuous_review` ✓（20.2 s，预警 1 条）、`evaluation` 长跑 | `MODEL_LOAD` 失败 **2 次**（`models/enhanced_predictor_v10.pkl` 不存在）并重试 1 次；`evaluation` 在 `mamba_predictor.fit` 占满 CPU，>35 min，`py-spy` 栈取证后终止 |
| 2026-12-21 | `pl5_daily.py schedule --once` | 2026-12-21 23:21:11 → 12-22 02:49:11 | **12,479.3 s** | **2026342** | **29/29 SUCCESS**（主链 29 / 复用 0 / 槽位超时 0 / 失败 0 / 依赖阻断 0） | 邮件 `[F-06]` 凭据无效 → **按预期降级**阻断发送，预测落盘 `results/prediction_2026342_report.txt/.html`；采集 7,816 条 → 解析失败 0 → 处理后 7,794 条 |
| 2026-12-22 | `pl5_daily.py schedule --once` | 2026-12-22 23:30:52 → 12-23 03:28:02 | **14,230.3 s** | **2026343** | **29/29 SUCCESS**（主链 26 / 复用回调链 3 / 失败 0 / 依赖阻断 0） | 邮件 `[F-06]` 同前；阶段预算实测 `evaluation` 31.09 min（target 45）、`feature_experiments` 115.41 min（target 120）、`strategy_optimization` 2.68 min（target 30）；上游 429 未复现 |
| 2026-12-24 | 云端**未实跑** | dry-run 23:24:37 | — | 周期窗口键 `2026-12-24` | 启动条件核验：`pipeline_pid=null`、`cycle_done=false`、审计门未持锁、配额 0/6 → 决策 `launch`；任务图 29 节点全有 handler、`deps` 29 节点 | 说明：Linux 云端无 `venv/Scripts/python.exe`，整轮启动会在解释器预检 fail-closed 并落 `ESCALATED`（设计行为）；真实拉起由生产 Windows 计划任务负责 |

**运行日志样本**：[cycle_sentinel_20261224.log](02-日循环运行/运行日志样本/cycle_sentinel_20261224.log)（12-24 重建树内的哨兵日志 6 行，含两次 `GUARD-START`、GPU 不可用、影子模块旁路）。生产机 `logs/` 未入仓，见 missing.md。

---

## 4. ③ 理论与算法创新

| 文档 | 主题 | 关键结论 |
|---|---|---|
| [draw_process_monitor_theory_20261220.md](03-理论与算法创新/draw_process_monitor_theory_20261220.md) | 开奖过程在线监测（e-process + CUSUM） | 命题 1–4 形式化与证明、误报率标定、变点检出延迟、真实 7815 期扫描；定位从"再拟合"转向"装校准好的探测器" |
| [restart_mixture_theory_20261221.md](03-理论与算法创新/restart_mixture_theory_20261221.md) | 重启混合 e-process（RME） | 解决"变点很晚时单 e-process 的检出延迟随 T 线性恶化"；以影子统计接入 `PositionMonitor` |
| [evalue_stream_gate_theory_20261222.md](03-理论与算法创新/evalue_stream_gate_theory_20261222.md) | 通道级 e 值 + e-BH + 流级 α-分配门 | 处理多重检验 FDR 承诺与跨期累积（段内相依、PRDS 不可证）；实验 E4：60 期全零、m=120、reps=30 → BH 0.90 / BY 0.57 / 流级门 0.00 |
| [skill_identifiability.md](03-理论与算法创新/skill_identifiability.md) | 技能可识别性边界（SIB） | 三条互校口径（正态设计式 / 精确二项判定 / Stein 大偏差下界）+ SPRT 序贯 + 多重检验税；n=7794 时 Top-1 MDE 0.86 pp；样本外 6 个模型 Top-1 全部 `UNDERPOWERED` |

---

## 5. ④ 实验证据（落盘 JSON）

| 文件 | 对应文档 | 关键字段 / 摘要 |
|---|---|---|
| [draw_process_monitor_experiment.json](04-实验证据/draw_process_monitor_experiment.json) | 开奖过程监测 | `generated_at 2026-12-20T23:31:15`、`seed 20261220`、`runtime_sec 34.4`、α=0.01、bets 5 档、`E1_false_alarm_calibration`（500 次模拟 / 400 期，α=0.05 实测 FPR 0.016） |
| [draw_process_monitor.json](04-实验证据/draw_process_monitor.json) | 同上（在线台账） | 逐期监测台账，增量式、不随历史长度线性增长 |
| [restart_mixture_experiment.json](04-实验证据/restart_mixture_experiment.json) | RME | 固定种子 `20261221` 的重启混合实验输出 |
| [evalue_fdr_experiment.json](04-实验证据/evalue_fdr_experiment.json) | e 值 + e-BH | E4 全零模拟：BH / BY / 流级门的 family-wise 假 survivor 概率对比 |
| [skill_identifiability.json](04-实验证据/skill_identifiability.json) | SIB | `n 7794`、α=0.05、power=0.8，MDE 表（p0=0.1 时 `mde_exact 0.00863`、δ=1pp 需 5728 期、δ=5pp 需 253 期） |

> 前两份证据在 S1 与 S2 中同时存在且字节一致；`restart_mixture_experiment.json` 与 `evalue_fdr_experiment.json` **仅存于 S2**（S1 快照中缺失），已在 missing.md 记明。

---

## 6. 归档清单（25 个原始文件 + 3 个说明文件 + 1 个完整包）

| # | 归档路径 | 字节 | SHA256 前 16 位 | 原始来源 |
|---|---|---:|---|---|
| 1 | `01-系统优化升级/2026-12-15/coverage_task_2026-12-15.md` | 10,598 | `0f5a2087149c4521` | S1 `docs/reports/` |
| 2 | `01-系统优化升级/2026-12-15/iteration_p1-3_task_graph_2026-12-15.md` | 7,256 | `0828a146f7c3bbbe` | S1 `docs/reports/` |
| 3 | `01-系统优化升级/2026-12-20/PL5_夜间自主迭代报告_20261220.md` | 22,770 | `0546e0405e508e77` | S1 `deliverables/` |
| 4 | `01-系统优化升级/2026-12-20/PL5_预测内核实证审计_20261220.html` | 38,255 | `6ff7c36a535a5198` | S1 `deliverables/` |
| 5 | `01-系统优化升级/2026-12-21/PL5_夜间自主迭代报告_20261221.md` | 18,416 | `c42dc754789a3314` | S2 `repo/deliverables/` |
| 6 | `01-系统优化升级/2026-12-22/PL5_夜间自主迭代报告_20261222.md` | 27,016 | `9b350091c53aceed` | S2 `repo/deliverables/` |
| 7 | `01-系统优化升级/2026-12-24/PL5_夜间自主迭代报告_20261224.md` | 18,212 | `dc4be7e7ee5da9d8` | S1 `deliverables/` |
| 8 | `01-系统优化升级/2026-12-24/PL5_结构质量分析_20261224.md` | 41,092 | `df7c5c26425ac508` | S2 根目录 |
| 9 | `01-系统优化升级/2026-12-24/推送包/0001-fix-guard-override-except.patch` | 110,635 | `87d8b2d5c04c633a` | S3 |
| 10 | `01-系统优化升级/2026-12-24/推送包/0002-docs-report-2026-12-24.patch` | 3,347 | `a1f63e134b7878ae` | S3 |
| 11 | `01-系统优化升级/2026-12-24/推送包/0003-style-report-git-diff-check.patch` | 1,706 | `76eccb4c76be5653` | S3 |
| 12 | `02-日循环运行/2026-12-15/scheduled_task_bf3b2c9a_2026-12-15.md` | 9,949 | `c77a2ce546d3b579` | S1 `docs/reports/` |
| 13 | `02-日循环运行/2026-12-20/PL5_日循环_20261220_关键日志与栈取证.txt` | 7,167 | `701583b70ca2c9a5` | S1 `deliverables/` |
| 14 | `02-日循环运行/2026-12-21/PL5_日循环_20261221_关键日志.txt` | 9,321 | `2c6a81d4e5bf3038` | S2 `repo/deliverables/` |
| 15 | `02-日循环运行/2026-12-22/PL5_日循环_20261222_关键日志.txt` | 6,764 | `99e19e6cb4717579` | S2 `repo/deliverables/` |
| 16 | `02-日循环运行/运行日志样本/cycle_sentinel_20261224.log` | 724 | `d69a9dbdc53db8ac` | S2 `repo/logs/` |
| 17 | `03-理论与算法创新/draw_process_monitor_theory_20261220.md` | 12,035 | `8ec198730db4fb22` | S1 `docs/audit/` |
| 18 | `03-理论与算法创新/restart_mixture_theory_20261221.md` | 9,204 | `3be002af1169cbf6` | S2 `repo/docs/audit/` |
| 19 | `03-理论与算法创新/evalue_stream_gate_theory_20261222.md` | 15,885 | `12a13223e40d208a` | S2 `repo/docs/audit/` |
| 20 | `03-理论与算法创新/skill_identifiability.md` | 2,446 | `060a46135e82db70` | S1 `deliverables/skill_identifiability_20261224/` |
| 21 | `04-实验证据/draw_process_monitor_experiment.json` | 6,821 | `f593f3d562e6962e` | S1 `models/` |
| 22 | `04-实验证据/draw_process_monitor.json` | 26,534 | `93569385425f2b85` | S1 `models/` |
| 23 | `04-实验证据/restart_mixture_experiment.json` | 12,089 | `aa9269b120bb5b0c` | S2 `repo/models/` |
| 24 | `04-实验证据/evalue_fdr_experiment.json` | 3,581 | `e78aa408beec527f` | S2 `repo/models/` |
| 25 | `04-实验证据/skill_identifiability.json` | 6,246 | `efa17794484ba056` | S1 `deliverables/skill_identifiability_20261224/` |

说明文件：`index.md`（本文件）、`overview.html`（总览）、`missing.md`（缺失与不可找回）。完整包：`pl5-archive-full.zip`（28 个条目：25 个原始文件 + 本索引 + 总览 + 缺失说明；不含 31.7 MB bundle）。

---

## 7. 使用与边界说明

- 所有原始文件均为**逐字节复制**（`shutil.copy2` 保留 mtime），未做 Markdown/HTML 转换、未压缩换行、未改动编码。
- HTML 报告（[预测内核实证审计](01-系统优化升级/2026-12-20/PL5_预测内核实证审计_20261220.html)）为自包含单文件，无外部依赖，可直接打开。
- patch 文件为 `git format-patch` 原件，二进制安全；应用方式见各轮报告"复现命令"章节（`git am --3way` 按编号顺序）。
- 本归档**未写入生产台账、未读取任何凭据文件**（`config/.secrets_salt`、`.env`、`email_config` 均未打开）；源仓库 tracked 文件零改动。
- 缺失轮次与文件的原因见 [missing.md](missing.md)，其中区分"沙箱回收不可找回"与"原始来源本身未产出"两类，避免把"没写"误读成"丢了"。
