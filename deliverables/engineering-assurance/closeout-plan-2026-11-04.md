# PL5 事故收尾与完善 · 执行方案

**编制时间**: 2026-11-04 08:30（本机时间）
**适用对象**: 2026-11-04 02:03 `send_report` 事故（O-131）之后的全量收尾
**当前基线**: HEAD `4f02377`｜分支 `fix/dtz-stage1-nonhotpath`｜remote 为空（未 push）
**关联文档**: `deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-04.md`（06:47 核验槽）

---

## 一、现状基线（全部实测，非记忆）

| 项 | 实测值 | 判定 |
|---|---|---|
| HEAD | `4f02377`（08:10:48） | ✅ 本次修复已入库 |
| 未提交改动 | 1 个 `config/scheduler_config_v8.json` + 22 个 `models/*.json` | ✅ 均为运行时状态（见 R-7） |
| `ruff check src/` | 161 项：**P0 = 0** / P2:27 / P3:134 | ✅ 提升 P0 后未收紧闸门 |
| 新回归锁注册 | ❌ **未**进 `PYTEST_CRITICAL_FILES`（现 18 项，不含新测试） | ⚠️ 待补 |
| O-131 长记忆 | ❌ 仅在当日 memory，**未**进 `MEMORY.md` | ⚠️ 待补 |
| poison-pill 复发面 | 3 个文件含 `✅ / ❌`，其中活跃脚本仅 `scripts/pre_deploy_smoke.py:23` | ⚠️ 待补 |
| `restart_cap.json` | `restart_day=2026-11-03` / `count=6/6` | ✅ **预期行为**（见 R-5） |
| `WB_DataCycleSentinel` | `Res=2`，每 5 min 一条 `manual attention needed` | ✅ **预期行为**（同上） |
| 三件套 | guard 3824 / keepalive 3552 在位，无 pipeline（本轮已收口） | ✅ 健康 |
| 审计门 | `LastRun=11-03 22:45:45` / `Res=2` / `Next=11-04 22:45:45` | ⚠️ Res=2 是 Run1 BLOCK 的历史记录（R-9） |
| 两份报告 md5 | `email_2026294.html` ≠ `prediction_2026294_report.html` | ✅ 非重复，正常 |

---

## 二、待落实事项与优先级

### P0 — 阻塞收尾（今天必须完成）

| # | 事项 | 依据 | 动作 | 风险 |
|---|---|---|---|---|
| **P0-1** | **补跑全量 pytest** | 本次 severity 改动后只跑了 9 文件 186 项；核验槽的 2461 passed 发生在该改动**之前** | `venv/Scripts/python.exe -m pytest tests/ -q --tb=short`（约 400–1100s），设 `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000` | 若有测试硬断言 `F821 → P1`，会红；那说明还有第二个消费者未同步 |
| **P0-2** | `scripts/pre_deploy_smoke.py:23` 图例改分隔 | 与已修文件同源，改它必踩 hook 误报 | 把 `✅ / ❌` 改为 `✅ / ❌`（不改语义） | 顺序依赖 R-3：**必须先改 hook 或先只改图例不提交** |
| **P0-3** | O-131 写入 `MEMORY.md` | 长记忆真源缺失 ⇒ 下轮会话不知道 F821 已提 P0，可能"修复"回去 | 在 `MEMORY.md` §0 增一条（含 `daily_check.py` 行号、`4f02377`、P0 语义） | 注入上限 12.6KB，需精简而非堆叠 |

### P1 — 应做（影响下一轮观测与复发）

| # | 事项 | 依据 | 动作 | 风险 |
|---|---|---|---|---|
| **P1-1** | 新回归锁注册进 `PYTEST_CRITICAL_FILES` | 关键子集是"改坏一根就污染生产决策"的快速硬门；F821 门控属此类 | 在 `scripts/daily_check.py` 清单加 `tests/unit/test_ruff_f821_gate.py`（2.6s） | ⚠️ **双刃剑**：清单是**加载期存在性断言**，日后删测试必须同步删清单，否则 `FileNotFoundError` ⇒ daily_check 整体不可用 ⇒ GATE_BLOCK（MEMORY 有两次实证） |
| **P1-2** | ~~真修 hook~~ → **改为清图例源**（实测结论） | 原假设「hook 有 bug」**不成立**。实测：GNU `grep -F '//❌'` 命中 0，`git grep -F '//❌'` 命中 1，而 `MSYS_NO_PATHCONV=1 git grep -F` 返回 rc=1（正确）⇒ **Git Bash(MSYS2) 把以 `//` 开头的参数当 UNC 路径折叠成 `/`**，hook 的 `PILL` 实际变成 `/❌`，因此误判 emoji 图例 `✅ / ❌` | 清图例源（`✅ / ❌` 加空格）；**不改 hook**（属 VS Code 扩展托管，改之破坏扩展）。剩余命中（11-01 历史审计报告）用扩展自带 override 通道放行 | hooks 不入库，换机后行为一致（因为根因在调用方不在 hook） |
| **P1-3** | 今晚三段观测排班 | 修复的真正验收在生产 | 22:00 加载 / 22:45 审计门 / 23:01 配额复位，三段各查一次 | 无人值守则只能次日回看日志 |

### P2 — 可延后

| # | 事项 | 结论 |
|---|---|---|
| P2-1 | 6 个 sweep 补跑 | **不做**。影子/观测类，缺一轮不改变生产决策；下轮自然恢复；与 06:30 核验槽结论一致 |
| P2-2 | 归档副本图例（`results/architecture_audit_20260905/export/...`） | **不动**。历史审计证据，改动即篡改留痕 |

---

## 三、容易遗漏的关键点与潜在风险

> 这一节是本方案的核心。每条都附了**为什么容易漏**与**漏了会怎样**。

### R-1（最高）全量 pytest 是唯一未验证面

已跑的是 **9 个文件 186 项**（我挑的相关集）。核验槽 06:47 那次的 `2461 passed` 跑在 `_severity_for_ruff_code` 改动**之前**。
severity 映射是**全局函数**，`check_ruff` 的结果会进入报告评分与增量评分（`_prev_score_counts` 对比上期 P0/P1 计数）。任何依赖 P1 计数的断言都会受影响。
**漏了会怎样**：带未知回归进入 22:45 审计门，P3 阶段才暴露，届时推迟整轮日循环。

### R-2 `PYTEST_CRITICAL_FILES` 是加载期断言，不是普通清单

MEMORY 有两次实证：**退役测试未同步删除** ⇒ 模块加载期 `FileNotFoundError` ⇒ daily_check 整个不可用 ⇒ P3 失败 ⇒ GATE_BLOCK。
**漏了会怎样**：加进去容易，日后删测试忘了删清单，22:45 闸门直接炸。**所以加的时候必须同时写一句"删除测试时同步删清单"的注释。**

### R-3 鸡生蛋：改 `pre_deploy_smoke.py` 就要提交，提交又踩 hook

`pre_deploy_smoke.py:23` 含 `✅ / ❌`，hook 会误判 ⇒ 提交被拒 ⇒ 提示语还说"文件含 poison pill"（误导）。
**正确顺序**：先修 hook（P1-2）→ 再改图例 → 再提交。**反过来会卡在提交环节**，且容易误判为"文件真有问题"。

### R-4 hook 在 `.git/hooks/`，不入库

`core.hooksPath` 未设置，用的是本地 `.git/hooks/pre-commit`。
**漏了会怎样**：换机、`git clone` 新副本、或某次 `git init` 后，误报立即复发，且没有任何代码记录说明原因。

### R-5 `restart_cap` 白天 6/6 + 哨兵每 5 min 报错，是**预期**，不是新故障

配额窗口是 **「D 23:01 → D+1 23:01」**（`pl5_proc_utils.py` `_restart_cap_key`，`LAUNCH_BOUNDARY_HOUR=23`）。
现在 08:30 仍属窗口 `2026-11-03`，count=6/6 ⇒ guard 与哨兵报"cap reached / manual attention needed"**完全正确**，今晚 23:01 自动归零。
**漏了会怎样**：任何人只看"ERROR 计数"或"Sentinel Res=2"会把预期行为当成新事故，做出多余干预（比如手改 `restart_cap.json` —— 那是红线）。

### R-6 F821 提 P0 是**延迟生效**的防护

它不会自己触发，只在**下次有人引入未定义名**时炸。届时整轮 GATE_BLOCK（设计意图：宁可推迟，不带病跑）。
**漏了会怎样**：某天有人加了个 F821，22:45 闸门 BLOCK，第一反应是"闸门坏了/太严"，然后去降级 —— 正好把刚修好的防护拆掉。

### R-7 `config/scheduler_config_v8.json` 的 `last_completed_period` 是运行时进度，不入库正确但脆弱

实测 diff 只有一行：`2026292 → 2026293`。
**漏了会怎样**：若有人 `git checkout config/` 或 `git stash`，进度会回退成 `2026292`，可能导致重跑已完成周期。

### R-8 `prediction_archive.json` 的 2026294 `predicted_at` 已被改写

干跑（05:49）与补发（06:18）两次归档把 `predicted_at` 更新为 `06:18:53`，而预测实际生成于 **02:01**。
**漏了会怎样**：未来审计"预测时间线"时会看到 06:18 与 `final_prediction.json` 的 02:01 矛盾，误判为"预测被重算"。

### R-9 审计门 `LastTaskResult = 2` 是 Run1 的历史记录

Run2 由会话兜底 wrapper 执行，**不改常驻任务结果码**。
**漏了会怎样**：把 `Res=2` 读成"今天闸门又失败了"，重复排查。

### R-10 两份 HTML 同大小（34809B）但不是同一份

md5 不同（`fa930bfd…` vs `1276d205…`），分别对应邮件正文与报告页。
**漏了会怎样**：按体积判"重复归档"后误删其中一份。

---

## 四、验收标准（每条都可执行、可判定）

### P0 验收

| # | 验收命令 | 期望值（判 PASS） | 判 FAIL 的处置 |
|---|---|---|---|
| **P0-1** | `venv/Scripts/python.exe -m pytest tests/ -q --tb=short` | `0 failed`；`passed ≥ 2461`；`skipped ≤ 4` | 逐条定位；若断言 `F821 == P1` 则说明有第二消费者，按"新增同步"原则改测试并复跑 |
| **P0-2** | `git grep -n -F -e '✅ / ❌' -- scripts/pre_deploy_smoke.py` | **无输出**（空） | 检查是否漏改 L23 |
| **P0-3** | `grep -c "O-131" .workbuddy/memory/MEMORY.md` | `≥ 1`，且含 `4f02377` 与 `F821.*P0` 两个关键词：`grep -E "O-131" MEMORY.md \| grep -c "4f02377"` = 1 | 补写；同时确认 MEMORY.md 体积 `< 12600` 字符（注入上限） |

### P1 验收

| # | 验收命令 | 期望值 | 判 FAIL 的处置 |
|---|---|---|---|
| **P1-1** | `python -c "from scripts.daily_check import PYTEST_CRITICAL_FILES as C; print('tests/unit/test_ruff_f821_gate.py' in C)"` | `True` | 确认清单已改，且**加载不报错**（import 成功即证明文件存在） |
| **P1-2** | 制造临时副本验证：在 `.tmp/_pilltest/` 放一个含 `✅ / ❌` 的文件并 `git add` 试提交（dry-run 用 `--dry-run` 不适用，改用 `git commit --allow-empty` + 临时文件） | 提交**成功**，不再报 poison pill | 回退 hook 改动，保留"改图例"这条绕过路径 |
| **P1-3** | 22:05 / 22:50 / 23:05 三次快照 | ①22:45 审计 `exit.json` 出现 `finished/exit_code=0`；②主链 PID `create_time ≥ 23:01`；③`restart_cap.json` 的 `restart_day == "2026-11-04"` 且 `count ≤ 1`；④`email_send_lock.json` `period=2026295 / status=sent` | 按审计门三真源（进程+锁+exit.json）判活，禁凭日志冻结判卡死 |

### 全局收口验收（一条命令）

```bash
cd /f/PL5 && \
  git log -1 --format='%h' && \
  venv/Scripts/python.exe -m ruff check src/ --select F821 --output-format=concise && \
  venv/Scripts/python.exe -c "from scripts.daily_check import _severity_for_ruff_code as f; assert f('F821')=='P0'; print('F821_GATE_OK')" && \
  git grep -c -F -e '✅ / ❌' -- scripts/ || true
```

**判定**：`4f02377`（或其后继）＋ `All checks passed!` ＋ `F821_GATE_OK` ＋ 图例计数为空（`scripts/` 下）。

---

## 五、建议执行顺序（含时间窗）

| 阶段 | 事项 | 时间窗 | 理由 |
|---|---|---|---|
| ① 立即 | P1-2 修 hook → P0-2 改图例 → 提交 | 现在（09:00 前） | 顺序不可倒（R-3）；避开 22:56–23:25 |
| ② 立即 | P0-1 全量 pytest | 与①并行或紧随（约 7–18 min） | 唯一未验证面，越早暴露越好 |
| ③ 随后 | P1-1 注册关键子集 + P0-3 写 MEMORY.md | ①②通过后 | 依赖 P0-1 的结论；MEMORY 改动要控体积 |
| ④ 今晚 | P1-3 三段观测 | 22:00 / 22:45 / 23:01 | 生产验收，无法提前 |
| ⑤ 次日 | 回看 `restart_cap` 归零 + 审计门 `Res` 是否翻转 | 08:00 前后 | 确认 R-5/R-9 的预期成立 |

**红线提醒**：
- ⛔ 不 push（remote 为空，仅本地）
- ⛔ 禁 `git add -A`；逐个文件 add
- ⛔ 禁 `--no-verify` 跳过 hook
- ⛔ 禁手改 `restart_cap.json` / `workflow_state.json`（派生状态真源）
- ⛔ 改 `.py` 必跑 `pre_deploy_smoke` + 相关 pytest + `tests/unit/test_production_write_isolation.py`
- ⛔ 避开 22:56–23:25 做任何代码改动

---

## 六、不做项（明确记录，防反复讨论）

| 项 | 理由 |
|---|---|
| 6 个 sweep 补跑 | 影子/观测类，缺一轮不改变生产决策；下轮自然恢复；与 06:30 核验槽结论一致 |
| 归档副本图例修改 | 历史审计证据，改动即篡改留痕 |
| `models/*.json` 提交 | B 类状态文件，纪律：不逐期入库 |
| 回填 `prediction_archive.json` 的 `predicted_at` | 派生状态真源，禁手改；差异已在 R-8 记录 |
| 降级 F821 的 P0 级别 | 那是本次修复的核心，降级即复现事故 |

---

## 七、实施结果（2026-11-04 08:10–08:56 实测）

| 事项 | 状态 | 实测结果 |
|---|---|---|
| **P0-1** 全量 pytest | ✅ | 首跑 **1 failed / 2833 passed / 4 skipped**（唯一失败=`test_o37_logger_namespace::test_no_drift`，正是本次改动引入）→ 修复 → 终跑 **2834 passed / 4 skipped / 0 failed**（1100.04s） |
| **P0-2** 图例清源 | ✅ | `scripts/pre_deploy_smoke.py:23` + 本文档 6 处 → `✅ / ❌` |
| **P0-3** O-131 入 MEMORY | ✅ | 已进 §0 顶部；顺带**纠正一处误判**：`wc -c` 是字节，注入上限单位是**字符**（10-29 记录 15036 chars），原文约 8400 字符本未超 |
| **P1-1** 硬门注册 | ✅ | `PYTEST_CRITICAL_FILES` 18→19；同步 `test_a8c` 精确计数断言（该测试刻意不用 `>=`） |
| **P1-2** 修 hook | ⚠️ **偏离原计划** | 根因不在 hook（MSYS2 参数折叠），改为清图例源；见 §二 P1-2 行 |
| **P1-3** 今晚三段观测 | ⏳ | 时间未到（22:00 / 22:45 / 23:01） |
| **P2-1** sweep 补跑 | ⏭️ | 按计划不做 |

### R-1 预警成真（本轮最高价值发现）

`tests/unit/test_o37_logger_namespace.py::test_no_drift` 是 F821 修复的**真实第二消费者**：
`logging.getLogger(__name__)` 被 O-37 锁**明令禁止**（绕过 PL5 包装 ⇒ 渲染标签会漂移），
而 `4f02377` 只跑了 9 文件 186 项「相关集」，覆盖不到这条全仓约束。

⇒ **铁律：改动公共调用面（logger / severity 映射 / 契约常量 / 共享工具）必须跑全量，
相关集不足以放行。** 本次若非补跑全量，该违规会在 22:45 审计门 P3 才暴露。

### 提交记录

| commit | 内容 |
|---|---|
| `4f02377` | F821 P1→P0 + 三处修复（5 文件，+242/−25） |
| `3f97398` | 收尾：硬门注册 + logger 命名空间合规 + 图例去误报（5 文件，+185/−5，含本文档） |

**最终态**：HEAD `3f97398`｜未提交仅 1 config + 22 models（运行时 churn）｜drift 生产 .py = **0**、未跟踪 **0**
