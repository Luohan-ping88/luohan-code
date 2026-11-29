# F-03 裁决：phase2 自学习权重 A/B 实验退役

**日期**：2026-10-28
**对象**：`phase2_self_learning_weights`（`logs/phase2_ab_experiment.json`）
**裁决**：退役（`status: paused → retired`）
**执行者**：AI（客户已明确授权：完全授权 AI 对系统进行魔改，条件为提升稳健性 / 可靠性 / 训推精确性）

## 一、问题现象

`logs/phase2_ab_experiment.json` 自 `2026-10-06T23:35:56` 起 `status=paused`，持续 22 天。
在这 22 天里：

- `enhanced_predictor._phase2_ab_active()` 恒 `False` ⇒ treatment 权重从未进过生产 predict；
- `self_learning._phase2_ab_state()` 把 `paused` 判为「实验进行中」⇒ `feature_action` /
  `fusion_action` / 参数类建议的**自动写盘被永久冻结**。

已实证后果：`models/suggestion_history.json` 中有一条 `parameter_n_estimators` 建议，
`deferred_reason="phase2 A/B 实验进行中(status=paused), 自动写入暂缓, 待实验结束后重评"`，
`deferred_at=2026-09-28T22:22:39` —— 挂到裁决当日仍未落地。

## 二、四条硬证据（均可复核）

1. **`record_daily()` 全仓零调用方。**
   `grep -rn "record_daily" --include=*.py src/ scripts/ tests/` 只命中
   `scripts/phase2_ab_gate.py:191` 的定义本身（AST 复核：无 `ast.Call`）。
2. **指标日志从未存在过。** `logs/phase2_ab_metrics.jsonl` 不存在。
   ⇒ `evaluate()` 的 `metrics` 恒为空 ⇒ `n_days` 恒 0 ⇒ 任何 promote 判定不可达。
3. **treatment 从未进过生产。** `_phase2_ab_active()` 只认 `running`，而状态自 10-06 起为
   `paused` ⇒ 对照臂与处理臂都没有任何真实观测。
4. **冻结判据与实验编排语义矛盾。** `phase2_ab_gate.py` 自己的文档写
   `pause # 暂停实验(回退 control)`，且 `TTL_DAYS=21` 的自动暂停语义是「等人工裁决」；
   而 `self_learning` 把 `paused` 当作「实验进行中」。

合起来是一个**闭环死锁**：实验不可能产生数据 → 不可能被裁决 → 永远 stays paused/running
→ 永久压制自学习写盘 + 永久压制 treatment。

## 三、三个选项的量化后果

| 选项 | 会发生什么 | 判断 |
|---|---|---|
| **恢复**（`status=running`） | `_phase2_ab_active()` 变 True ⇒ 把一个**从未被验证过**的 treatment 权重放进生产 predict；同时因为证据 1/2 仍成立，实验依旧产不出任何可裁决数据 | **否决**——只有风险没有信息 |
| **采纳**（treatment 作基线） | 把未验证权重写死为默认 | **否决**——零证据；且 `strict_scoring` 62 期去重基线已证明当前体制下权重类改动对 Top-8 的期望增益为 0（i.i.d. 上限） |
| **退役**（`status=retired`） | 解除自学习写盘冻结；treatment 仍恒为 control；裁决留痕 | **采纳** |

## 四、落地改动

| 位置 | 改动 |
|---|---|
| `logs/phase2_ab_experiment.json` | `status: paused → retired`，附 `decision` 块（选项、理由、残留风险、反转方式、原状态留存） |
| `scripts/phase2_ab_gate.py` | 新增 `RETIRED_STATUS` / `TERMINAL_STATUSES`；`register()` 拒绝集合由 `("paused","completed")` 扩为 `TERMINAL_STATUSES`（含 retired）——否则日循环每天无条件 `register()` 会把它复活，等于用自动路径对抗一次显式裁决 |
| `src/core/self_learning.py` | `_phase2_ab_state()` 冻结集合**保持** `{running, paused}`，新增注释说明 `retired` 为何不进集合（判据：冻结只在「存在一个活的对照实验」时成立） |
| `tests/unit/test_phase2_ab_retired.py` | 22 例：冻结集合逐状态表、异常输入降级、`register()` 终态拒复活、`assign_variant` 恒 control、AST 锁 `record_daily` 仍零调用方 |

## 五、验证

生产状态文件上实测（`2026-10-28T12:36`）：

```
exp_status = retired
freeze     = (False, 'retired')        # 原为 (True, 'paused')
assign     = control_default_fusion    # treatment 不进生产
register   = False                     # 不会被日循环复活
```

回归：`tests/unit/test_phase2_ab_retired.py` 22 passed；
`tests/test_phase2_ab_ttl.py` + `tests/unit/test_self_learning_decision.py` 19 passed（163.68s）。

## 六、残留风险与反转

- **残余风险**：若未来确需验证「自学习经验权重」假设，必须先补齐 `record_daily` 接线、
  重新评估该假设的期望效应量，并**新建** `experiment_id`；不得复用本 id。
- **反转**：把 `status` 改回 `running` 即恢复（一条命令），但必须先说明新证据来源。
  届时同步删除 `tests/unit/test_phase2_ab_retired.py` 的
  `test_record_daily_still_has_no_caller` 与 `phase2_ab_gate.py` 顶部的退役注释，
  否则「已退役」的叙述会变成新的失真。
- **持久性缺口**：`logs/` 整体被 `.gitignore` 忽略，状态文件不入库。
  因此本裁决的可追溯性由三处共同保证：① 本文件（入库）；② `phase2_ab_gate.py` 顶部注释（入库）；
  ③ 上述 AST 测试（入库）。

## 七、顺带确认（未改）

**F-02（RPN 450）不修**：`PL5_TASK_TIMEOUT_BLOCKS_SUCCESS` 默认 `"0"` 是**刻意**的。
`auto_scheduler_v8.py:6887-6891` 记录的理由成立——开启后与 `pl5_guard.py` 的
`MAX_RESTARTS` 配额交互，任务只是慢而非坏时会频繁重拉、白耗配额甚至撞日上限，
而「配额打满 ⇒ 整夜不重拉」的爆炸半径远大于一个任务慢。
且「静默作废」这一半已被 2026-10-05 的止血步消掉：
`last_timeout_tasks` 独立字段 + 并入 `last_failed_tasks`（触发 `health_aggregator`
的 `degraded_reasons`）+ ERROR 级日志 + `scripts/run_history_persistence_check.py` 的 L1-1b 告警。
翻默认值属于「用更高概率的重大故障换一个已被观测到的小故障」，不做。
