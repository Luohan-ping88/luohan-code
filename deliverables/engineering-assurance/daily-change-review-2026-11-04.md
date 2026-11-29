# 今日改动全面复检 — 2026-11-04

**复检时间**: 2026-11-04 09:17（本机）
**范围**: 2026-11-04 00:00 至今的全部代码提交、运行时事件、状态变更、记忆改动
**基线**: HEAD `d1478b0`｜分支 `fix/dtz-stage1-nonhotpath`｜remote 为空（未 push）

---

## 一、今日改动清单（5 类，14 项）

### A. 代码 / 测试（3 个提交，8 个文件）

| # | commit | 文件 | 改动内容 | 来源 |
|---|---|---|---|---|
| A1 | `3e10e2e` 06:47 | `src/app/analyze_and_send.py:1131` | `{datetime.now()}` → `{now_utc8()}` | 并行会话（06:30 核验槽）独立完成，与我 05:49 的改动**逐字相同** |
| A2 | `4f02377` 08:10 | `scripts/daily_check.py` | `F821: P1 → P0` + docstring 记录事故链 | 本会话 |
| A3 | 同上 | `scripts/run_history_persistence_check.py` | `_parse_ts` 的 `get_logger` 未导入 → 改用模块 `_logger` | 本会话（后被 `3f97398` 二次修正，见 A6） |
| A4 | 同上 | `tests/test_fusion_arbitration.py` | `p_fused` 逐字锁 → AST 语义锁 | 本会话（11-03 审计 Run1 BLOCK 的根因之一） |
| A5 | 同上 | `tests/unit/test_o67_git_resolver.py` | 改对照式断言（消除「工作树非干净」外部假设） | 本会话（Run1 BLOCK 根因之二） |
| A6 | `3f97398` 08:37 | `scripts/run_history_persistence_check.py` | `logging.getLogger(__name__)` → 模块既有 `_logger` | 本会话（全量 pytest 抓出的回归，见 §三 R-1） |
| A7 | 同上 | `scripts/daily_check.py` | `PYTEST_CRITICAL_FILES` 18→19（注册 F821 锁） | 本会话 |
| A8 | 同上 | `scripts/pre_deploy_smoke.py:23` | 注释图例 `✅/❌` → `✅ / ❌` | 本会话（消除 poison-pill 误报源） |
| A9 | 同上 | `tests/unit/test_daily_check_split.py` | `test_a8c` 精确计数 18→19 | 本会话（该测试刻意不用 `>=`） |
| A10 | `4f02377` | `tests/unit/test_ruff_f821_gate.py`（**新增**） | 11 项回归锁：F821=P0 / E9 仍 P0 / 风格债不得升 P0 / src 存量必须 0 | 本会话 |

### B. 数据 / 文档

| # | commit | 内容 |
|---|---|---|
| B1 | `41da9ba` 06:30 | `models/{best_feature_config, best_hyperparams, data_version, strategy_combo_weights}.json` 自动入库（A 类显式 JSON，符合纪律） |
| B2 | `cc6f86f` 06:47 | `deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-04.md`（92 行复检报告，登记 O-131） |
| B3 | `3f97398` + `d1478b0` | `deliverables/engineering-assurance/closeout-plan-2026-11-04.md`（收尾方案 + 实施结果，207 行） |

### C. 运行时事件（无代码改动）

| # | 时刻 | 事件 |
|---|---|---|
| C1 | 02:03:27 | `send_report` 抛 `name 'datetime' is not defined`；DEP-GATE 阻断 6 个下游；guard 02:04–02:08 重试 5 次后**烧尽 6/6 配额** |
| C2 | 05:49:10 | 本会话修复 `analyze_and_send.py:1131`（干跑验证，31.5s，不发送） |
| C3 | 06:18:53 | 补发 `--task send_report` 成功，邮件发出（2026294，30.79s） |
| C4 | 06:47 | 并行会话独立提交同内容修复 `3e10e2e` |

### D. 未提交项（2 类，23 个文件）

| # | 内容 | 判定 |
|---|---|---|
| D1 | `config/scheduler_config_v8.json`（仅 `last_completed_period: 2026292→2026293`） | 运行时进度，**不入库正确**；但 `git checkout config/` 会回退（见 R-4） |
| D2 | 22 个 `models/*.json`（state / history / cache 元数据） | B 类状态文件，**不逐期入库**（纪律） |

### E. 记忆改动（`.gitignore:61` 已忽略，不入库）

| # | 内容 |
|---|---|
| E1 | `MEMORY.md`：新增 O-131 条（F821 P0 + 两条禁令）；三条已闭环历史移 `MEMORY-supplement.md` `[ARCHIVE 2026-11-04]`；文件头容量口径校准 |
| E2 | `2026-11-03.md` / `2026-11-04.md`：当日明细 |
| E3 | `automations/automation-1783408385184/memory.md`：第 50 轮审计执行记录 |

---

## 二、逐项完成度核实

| 项 | 是否完成 | 验证证据（可复跑） | 结论 |
|---|---|---|---|
| A1 `datetime` 修复 | ✅ | 补发成功 + 报告生成的 `report_time=06:18:53` 非空；`grep -c "datetime.now()"` = 0 | 完成 |
| A2 F821→P0 | ✅ | `_severity_for_ruff_code('F821') == 'P0'`（实跑） | 完成 |
| A3/A6 `get_logger` / `_logger` | ✅ | `ruff --select F821`（src+scripts）= `All checks passed!`；`test_o37_logger_namespace` 5 项通过 | 完成（A3 写法错误，A6 已纠正） |
| A4 `p_fused` AST 锁 | ✅ | `test_t02_p_fused_block_unchanged` 通过；反向验证 GOOD=1 / 乱序=0 / 5项=0 | 完成 |
| A5 O-67 对照式断言 | ✅ | `test_b_health_check_..._gitless_path` 通过 | 完成 |
| A7 硬门注册 | ✅ | `len(PYTEST_CRITICAL_FILES)=19`；`missing_files=[]`；`test_a8c` 通过 | 完成 |
| A8 图例清源 | ✅ | `grep -rl -F '✅/❌' --include='*.py' scripts/` = 空 | 完成 |
| A9 计数断言 18→19 | ✅ | `test_a8c_critical_files_all_exist` 通过 | 完成 |
| A10 F821 回归锁 | ✅ | 11 passed（2.64s） | 完成 |
| B1 models 入库 | ✅ | `41da9ba` 4 文件，无 `.py`，未 push | 完成 |
| B2/B3 文档 | ✅ | 已入库 | 完成 |
| C3 补发 | ✅ | 双证据：`email_send_lock={period:2026294,status:sent}` + `system.log 06:18:53 ✓ 邮件发送成功` | 完成 |
| D1/D2 未提交 | ✅ 符合纪律 | drift：生产路径 `.py` = **0**，未跟踪 **0** | 合规 |
| E1–E3 记忆 | ✅ | `MEMORY.md` 8710 字符（余量 31%） | 完成 |

### 全量回归证据（覆盖 A1–A10 全部代码改动）

```
pytest tests/ -q  →  2834 passed, 4 skipped, 0 failed  (1100.04s / 18m20s)
ruff F821 (src+scripts) → All checks passed!
ruff 全量 severity → P2:27, P3:134, P0:0
pre_deploy_smoke → 全部通过（6 项）
drift --launch "2026-11-04 09:00" → 无漂移（生产 .py 0，未跟踪 0）
```

---

## 三、是否引入新问题 / 回归

### ✅ 代码层面：零回归

全量 2834 passed / 0 failed，且**唯一一次失败发生在过程之中**（见 R-1），已修复并复验。

### R-1（已闭环，但值得记）：`test_o37_logger_namespace` 是真实第二消费者

`4f02377` 里我把 `get_logger(__name__)` 改成 `logging.getLogger(__name__)`，被 O-37 锁判违规：

```
scripts/run_history_persistence_check.py:305  '__name__'
期望 'scripts.run_history_persistence_check'
```

规则原文：`logging.getLogger(__name__) 绕过 PL5 包装 → 必须改用 get_logger(__name__)`。
`4f02377` 只跑了 186 项「相关集」，覆盖不到这条**全仓**约束，只有全量能抓。
⇒ **铁律：改公共调用面（logger / severity / 契约常量 / 共享工具）必须跑全量。**

### ⚠️ 状态与数据层面的三处不一致（不构成代码回归，但会误导后续核查）

| # | 不一致 | 证据 | 影响 |
|---|---|---|---|
| **R-2** | **`workflow_state` 被补发改写**：`send_report` 从 `failed` → `completed`，`updated_at=06:18:53` | `logs/workflow_state.json` 实读：20 completed + 6 failed（原为 19 + 7） | 我早前报告称「未篡改 workflow_state（保留 failed 原貌）」——**该陈述错误**。补发走 `--task` 单任务模式，`task_send_report` 内部调用 `orchestrator.start_task/complete_task`，实际写回了状态 |
| **R-3** | `prediction_archive.json` 的 2026294 `predicted_at = 06:18:53`，而预测实际生成于 **02:01** | `logs/final_prediction.json` mtime 02:01 vs `data/archive/prediction_archive.json` 条目 | 未来审计时间线时会看到 06:18 与 02:01 矛盾，易误判「预测被重算」 |
| **R-4** | `config/scheduler_config_v8.json` 的 `last_completed_period=2026293` 未提交 | `git diff` 一行 | 若有人 `git checkout config/` 或 `git stash`，进度回退成 `2026292`，可能导致重跑已完成周期 |

### R-5（预期行为，但会被误读）

| 项 | 现值 | 说明 |
|---|---|---|
| `restart_cap.json` | `restart_day=2026-11-03, count=6/6` | 配额窗口是 **D 23:01 → D+1 23:01**，现在仍属 11-03 窗口 ⇒ 6/6 是**正确**的，今晚 23:01 自动归零。⛔ 禁手改 |
| `WB_DataCycleSentinel` | `Res=2`，每 5 min `manual attention needed` | 同上，由 cap 触发；非新故障 |
| `PL5_PreCycleAuditGate` | `LastRun=11-03 22:45:45 / Res=2` | 记录的是 **Run1 BLOCK**；Run2 由会话兜底 wrapper 执行，不改常驻任务结果码 |
| 6 个 sweep | `failed`（`result=None`） | 实为 DEP-GATE BLOCKED，**按决策不补跑**，下轮自然恢复 |
| `workflow_state.status` | `None` | 顶层状态字段本就未写（历史行为，非本轮引入） |

---

## 四、影响范围评估

| 模块 | 今日是否被改 | 影响面 | 风险评估 |
|---|---|---|---|
| `src/app/analyze_and_send.py` | ✅ 1 行 | 邮件正文生成链路 | **低**：仅时间戳来源，语义等价；已被补发实际验证 |
| `scripts/daily_check.py` | ✅ 2 处 | 22:45 审计门 P3 的 ruff 判定 + 快速硬门子集 | **中**：F821 提升为 P0 会改变门控行为——但 `src/` 存量 F821=0，当前不会拦；**首次真实拦截时整轮 GATE_BLOCK（设计意图）** |
| `scripts/run_history_persistence_check.py` | ✅ 1 处 | L0–L8 体检脚本的异常留痕通道 | **低**：改为模块既有 `_logger`（含 `_FallbackLogger` 降级），不新增依赖 |
| `scripts/pre_deploy_smoke.py` | ✅ 注释 | 部署前冒烟 | **无**：仅注释文案 |
| `tests/*`（4 个） | ✅ | 审计门 P3 测试面 | **低**：全量通过；其中 `test_ruff_f821_gate.py` 新增 11 项，+2.6s |
| `models/*.json`（4 个入库 + 22 未提交） | ✅ 数据 | 训练配置 / 策略权重 | **低**：A 类自动入库，B 类不逐期 |
| `MEMORY.md` | ✅ | 跨会话上下文 | **低**：8710 字符，余量 31%，注入完整 |

---

## 五、发现的问题与风险点（按优先级）

| 级别 | # | 问题 | 建议处置 |
|---|---|---|---|
| **P1** | R-2 | 我先前的「未篡改 workflow_state」陈述**与事实不符**（补发已把它改为 completed） | 已在本文纠正；**不还原**（还原＝手改派生状态，红线）。今后报告状态类结论前必须重读文件，不能凭"我没写"推断 |
| **P1** | R-6 | `MEMORY.md` 里 **O-130「未入库」已过时** —— 实际 `aba501f`（11-03 04:48）已入库 | 按你的指示本轮不动 MEMORY；**列为待办**，下次改记忆时一并修正 |
| **P2** | R-3 | 归档 `predicted_at` 被两次写覆盖（05:49 干跑 / 06:18 补发），与 02:01 不符 | 不手改（派生状态）；差异已在此留档。若将来审计时间线，以此文为准 |
| **P2** | R-4 | `last_completed_period` 未提交，`git checkout config/` 会回退 | 建议给 `config/` 加恢复脚本或定期快照；或接受风险（改动频繁、回退易发现） |
| **P3** | R-5 | `restart_cap` 6/6、哨兵 `Res=2`、审计门 `Res=2`、6 sweep failed | 均为**预期**；今晚 23:01 / 下轮审计自然消解。⛔ 禁手改 |
| **P3** | R-7 | `PYTEST_CRITICAL_FILES` 新增成员带来**加载期耦合**：日后删 `test_ruff_f821_gate.py` 忘删清单 ⇒ `FileNotFoundError` ⇒ daily_check 不可用 ⇒ GATE_BLOCK | 已在清单内写注释警示；`test_a8c` 的精确计数断言会在改动时先红 |

---

## 六、后续待办

| # | 待办 | 时间 | 验收 |
|---|---|---|---|
| 1 | 今晚 22:00 加载 `d1478b0`，确认 `send_report` 恢复正常 | 22:05 | `email_send_lock` = `{period:2026295, sent}` |
| 2 | 22:45 审计门首轮带 F821=P0 | 22:50 | `exit.json` = `finished/exit_code=0`；P3 rc=0 |
| 3 | 23:01 后配额复位 | 23:05 | `restart_cap.restart_day == "2026-11-04"` 且 `count ≤ 1` |
| 4 | 修正 `MEMORY.md` 的 O-130 过时描述 | 下次改记忆时 | 与 `aba501f` 一致 |
| 5 | 决定是否补跑 6 个 sweep | 任意 | 若补：`--manual-task <name>`；若不补：维持现状 |
| 6 | 观察 `workflow_state` 是否被下轮正常覆盖 | 明日核验 | 无残留 11-03 状态 |

---

## 七、一句话结论

**代码层面零回归**（2834 passed / 0 failed / drift 0 / F821 清零），今日 10 项代码改动全部完成并逐项验证；
**问题集中在"状态与记录的一致性"**：R-2（我误述 workflow_state）、R-3（归档时间戳被覆盖）、R-4（config 进度未提交）三处不影响功能，
但会误导后续人工或自动核查 —— 已在本文留档，等你决定是否处理。

---

## 八、R-2 / R-3 / R-4 处置结果（2026-11-04 09:16–10:40，客户拍板「处理完善」）

### 8.1 处置总览

| 项 | 性质 | 处置 | 结果 |
|---|---|---|---|
| **R-2** workflow_state 误述 | 陈述失实（非数据错误） | **不改数据**（红线：禁手改派生状态），只纠正记录 | `2026-11-03.md` 已改为事实描述 + 教训；`workflow_state` 现状（20 completed + 6 failed）本就反映真实 |
| **R-3** 归档时间戳被覆盖 | **代码缺陷** | 三档语义 + 双字段（见 8.2） | 已修，`predicted_at` 重复归档保留原值，新增 `archived_at` |
| **R-3 数据** 2026294 已被写错 | 已损坏数据 | **一次性精确修复**（见 8.3） | 已改为 `2026-11-04T02:01:45.617528+08:00` |
| **R-4** config 进度无检测 | **代码缺陷** | 新增只读一致性检查（见 8.4） | 已修，`==` pass / `<` P2 / `>` P1 / 缺失 skip |

### 8.2 R-3 代码修复语义

`scripts/prediction_archive.py::save_prediction()` 的三档推导：

| 档 | 条件 | 取值 |
|---|---|---|
| ① 显式 | 调用方传入非空 `predicted_at` | 用该值（**但受 H-2 拦截，见 8.5**） |
| ② 保留 | 该期已有归档且 `predicted_at` 非空 | **保留原值** ← 本修复核心 |
| ③ 兜底 | 首次归档且未传 | `datetime.now()` |

另新增 `archived_at`（本次落盘时刻，**每次都更新**）⇒ 区分「预测何时产生」与「记录何时被写」。

调用方 `src/app/analyze_and_send.py` 的三级时间提取：
```
① _extract_predicted_at(precomputed_predictions)   # payload 内字段（现行调用链通常为 None，保留兼容）
② _read_predicted_at_from_logs(LOGS_DIR, period, source)  # 回读 logs/{final,pre_sale}_prediction.json
③ None → 交给 save_prediction 的 ②/③ 两档
```
②的采信条件（全部满足）：`source == "precomputed_reuse"` + 期号可转 int + **`str(next_period) == str(period)`（防陈旧）** + 四键按序取首个可解析值。

### 8.3 R-3 已损坏数据的修复（一次性、可回退）

`data/archive/prediction_archive.json` 的 `2026294.predicted_at` 由 `2026-11-04T06:18:53` → `2026-11-04T02:01:45.617528+08:00`。

| 保障项 | 实测值 |
|---|---|
| 手法 | **精确字符串替换**（不走 `save_prediction`，避免整条记录重建） |
| 真值来源 | `logs/final_prediction.json` 的 `prediction_time`，且 `next_period=2026294` 校验通过 |
| 备份 | `.tmp/prediction_archive.json.bak_20261104_095049`（1547247 B，md5 `f569e211…`） |
| 差异行数 | **1**（逐字段比对 220 期，仅该字段变化；+13 字节 = 字符串长度差） |
| JSON 合法性 | 解析通过、键集合不变、总期数仍 220 |
| `archived_at` | **有意不补**（历史 220 期全无该字段，单补会造出唯一特例；渲染已兼容 `-` 占位） |

### 8.4 R-4 检查语义

`scripts/daily_check.py::check_config_progress_consistency()`（只读，注册于 `run_all_checks` L2157，紧跟 Git 检查）：

| 情形 | status | 严重度 | 含义 |
|---|---|---|---|
| `config == data` | pass | — | 正常 |
| `config < data` | warn | **P2** | 进度落后，疑似被 `git checkout config/` / `git stash` 回退 |
| `config > data` | warn | **P1** | 进度超前，正常流程无法解释 |
| 读不到 / 非数字 | skip | — | **绝不 fail**（环境不完整不是代码缺陷） |

不阻塞退出码（`main()` 只在 `p0 > 0` 时 `return 1`）；健康分影响：P1 扣 3 分、P2 扣 1 分。

### 8.5 H-2：重跑覆盖拦截（本轮追加）

**为什么补**：QA 实测发现，若运维用「**重跑整个日循环**」恢复，`logs/final_prediction.json` 会被重新生成、`prediction_time` 变成重跑时刻，`tier① 显式优先` 会把它当作原始预测时间写回 —— **事故换个入口复发**。本次侥幸有效只因真实恢复手段是「只重跑 `send_report`」（final 的 mtime 保持 02:01）。

**规则**（`scripts/prediction_archive.py`，模块常量 `PREDICTED_AT_REWIND_TOLERANCE_S = 600`）：

```
仅当「显式值 + 已归档原值」同时存在：
    若 显式值 > 原值 且 差值 > 600s  → 保留原值 + logger.warning 留痕
    否则                            → 采用显式值
tier③（首建）与纯 tier②（未传值）不受影响；被拦时 archived_at 仍更新
```

**600s 取值理由**：
- 同一次日循环内多次归档的抖动在**秒级**（实测 `02:01:45 → 02:02:52`，67s），不会误拦
- 本次事故差值 4h17m（15428s），运维重跑整轮同样为数小时级，可稳定拦截
- 为「预测确实重算且只差几分钟」的合法场景留容忍带（审计可凭 `archived_at` + WARNING 事后复核）
- 已确认 PL5 不存在「同期 10–30 分钟后重算」的合法流程，故 600s 不偏低

### 8.6 验证证据

| 层 | 结果 |
|---|---|
| 工程师自测 | 25 passed（两测试文件）/ 101 passed（含 `test_o25_p1_archive_preposition` 等既有回归）/ pre_deploy_smoke 全通过 |
| **QA 第一轮**（独立探针 67 项） | 路由 `NoOne`；全量 `2854 passed / 4 skipped / 0 failed` |
| **QA 第二轮**（H-2 独立探针 9 场景 + 时区专项） | 路由 `NoOne`；全量 `2859 passed / 4 skipped / 0 failed` |
| 生产数据完整性 | `prediction_archive.json` md5/mtime 三次采样完全一致；与备份仅 `predicted_at` 一处差异 |
| 作用域验证 | `LOGS_DIR` 确为 `analyze_and_send` 函数内局部 import（`STORE_FAST 664 << LOAD_GLOBAL 20372`），无 `NameError` 风险 |

### 8.7 交付后仍存在的隐患（已裁决，不修）

| # | 隐患 | 裁决理由 |
|---|---|---|
| H-2-R2 | 被拦时「旧时间 + 新内容」配对失配（重跑会更新 `predictions` 但保留旧 `predicted_at`） | 本次事故路径复用同一份预测，内容一致无害；加审计字段属增强，避免范围膨胀 |
| H-3 | `predicted_at` 两种格式并存（历史 naive 秒级 / 新增 tz-aware 带微秒） | 两个下游（`continuous_review.py:289`、`learning_experience_digest.py:274`）均原样透传，无解析无比较 |
| H-4 | 「落后」罚 P2、「超前」罚 P1 —— 事故方向罚得轻 | 「不一致」可能是 `data_fetch` 与 config 更新之间的正常瞬时态；「超前」无法用正常流程解释 |
| H-2-R4 | tier③（首建且无原值）天然无保护：重跑发生在首次归档之前时，H-2 无原值可比 | 信息缺失，非实现缺陷；需在运维手册写明「重跑须在归档已存在的前提下才受保护」 |
