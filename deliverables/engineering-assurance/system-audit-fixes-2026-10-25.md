# 审计问题修复记录 · 2026-10-25

> 对应审计：`system-audit-2026-10-25.md`　|　本次 commit：`f6c68a4`（代码）+ 两个计划任务
> 原则：**只动能被验证的部分**；需要重构或删代码的项只出登记表，等拍板。

## 一、修复状态总览

| 问题 | 严重度 | 状态 | 证据 |
|---|---|---|---|
| **A1** 过程监控三实现/双写 | 🔴 高 | ✅ **已修** `f6c68a4` | 复用主链产物，0.1s（原 8.4s），结论逐字段一致 |
| **A2** OC 状态无人写 | 🔴 高 | ✅ **已修** | 新建 `PL5_ObservabilityCenter` 07:05；手动跑 2.3s，`built_at` 由 10-20 → 10-25 09:00 |
| **A7** 健康评分恒 0 | 🟠 中高 | ✅ **已修** `f6c68a4` | 存量分 0 → 40；新增「增量评分」行，可读出较上期增减 |
| **A3** 产出即终点 | 🔴 高 | 🟡 **部分修复** | 过程监控 + OC 状态已接消费；其余报告仍需逐个接线（见 P1-7 契约） |
| **A4** 140 模块零引用 | 🟠 中高 | 🟡 **只出登记表** | `module-registry-2026-10-25.csv`（324 行：活 163 / 孤立 94 / 仅测试 30 / 疑似动态 1 / 包入口 36） |
| **A8** 脚本 65% 零引用 | 🟡 中 | 🟡 **只出登记表** | `script-registry-2026-10-25.csv`（278：被引用 81 / 探针 43 / 零引用待确认 154） |
| **A5** signal_gate 兼库 | 🟠 中高 | ⬜ **未修（需立项）** | 22 个生产引用者，拆解须先建 facade + 影子等价证明 |
| **A6** 统计原语重复 | 🟠 中高 | ⬜ **未修（需立项）** | CUSUM 6 文件 / chi2 8 / SPRT 3；替换须逐位等价证明 |
| **A9** 任务状态不记产出 | 🟡 中 | ⬜ **未修** | 需改 workflow_state 结构，影响 24 任务与前端消费 |
| **A10** sys.path×180 / 双环境 | 🟡 中 | ⬜ **未修** | 属工程改造，非热修 |

## 二、A1 具体做法（唯一真源）

**判据只有一条**：主链产物里的 `history_last_period` == 当前 `pl5_history` 末行期号。

| 情况 | 行为 |
|---|---|
| 相等 | 直接复用（`来源=复用 process_monitor_20261024.json`），省 8.3s |
| 不等（已开新一期） | 旧结论作废，回退重算（`来源=重算(期号不一致…)`） |
| 产物缺失/老格式/损坏 | 回退重算，并注明原因 |

回归锁 7 条：`tests/unit/test_process_monitor_single_source.py`。

> 为什么用期号而不是文件时间：文件可能是昨天写的，但数据没变（新一期 23:21 才入库）；
> 只有期号能唯一判定"这份结论是否覆盖当前数据"。

## 三、A7 具体做法（存量 + 增量两个口径）

| 口径 | 公式 | 当前值 |
|---|---|---|
| 存量分（修复后） | `100 − P0×10 − min(P1×3+P2×1+P3×0.5, 60)` | **40**（原 0） |
| 增量分（新增） | 以上一期报告为基线，`100 − 新增项加权` | 100（无新增时） |

- P0 敏感度不变：1 个 P0 ⇒ 30，4 个 P0 ⇒ 0（`test_p0_still_sinks_to_zero`）。
- 基线取上一期 `daily_check_*.md`，**不新增状态文件**（报告即状态）；找不到上期报告则不出该行（测试环境安全）。

## 四、A2 具体做法

`scripts/build_observability_center.py` 全仓零调用是"状态陈旧"的真正原因。实测运行 **2.3s**、`sources_missing=0`，
故直接建计划任务每天 07:05 跑一次（`--no-rechecks`），产出：

- `models/observability_center_state.json`（built_at 每日刷新）
- `reports/daily/observability_center_<date>.md` + `observability_center_trajectory_<date>.json`

## 五、新增/变更的计划任务

| 任务 | 时间 | 动作 | 备注 |
|---|---|---|---|
| `PL5_DataQualityGate` | 06:25 | `scripts/data_quality_gate.py` | 10-25 早先新增 |
| `PL5_ObservabilityCenter` | **07:05** | `build_observability_center.py --no-rechecks` | 本次新增 |

现共 **6 项** PL5_/WB_ 任务。

## 六、验证

| 项 | 结果 |
|---|---|
| `pytest` 定向 7 文件 | **111 passed** |
| `ruff` | 新增 0（daily_check 仍为既有 I001×2 + W292） |
| `pre_deploy_smoke` | exit 0 |
| 过程监控复用实测 | 0.1s，`status=pass`，`process_status=normal`、`n_viol=0`、KL/PSI 与重算一致 |
| OC 状态实测 | `built_at=2026-10-25T09:00:47`、`period=2026283`、`landable_any=False` |
| 评分函数实测 | `(0,6,62,155)→40`、`(1,6,62,155)→30`、`(0,0,0,0)→100`、`(1,2,3,4)→79` |

## 七、回滚

```bash
git revert --no-edit f6c68a4                       # 代码
Unregister-ScheduledTask -TaskName PL5_ObservabilityCenter -Confirm:$false   # 任务
```

## 八、遗留与建议顺序

1. **A5/A6 需要专门窗口**：两者都要"先证明等价、再替换"，属于跨 3–8 个模块的重构，不宜与热修混做。
2. **A4/A8 的删除需你逐条拍板**：登记表已给出 `suggested_action`，我不擅自删（删错一个动态引用就是生产事故）。
3. **A3 的剩余部分**：每新增一份报告，按 `system-audit` P1-7 的契约写清"消费者/时点/读不到怎么办"，否则不予合入。
