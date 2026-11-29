# 过程治理接线：让升级真正被消费（2026-09-22）

> 客户要求：「必须落地并被消费，否则这些升级就没有实际意义（但要求需稳中求进）」。

## 1. 问题

前两轮交付停在「能算、能出报告」，**未进入生产调用链**：

| 交付 | 状态 |
|---|---|
| 过程监控子系统（含 10 期观测窗） | 只能由 CLI `scripts/process_monitor_report.py` 手动跑，日循环不消费 |
| 非劣效判据 `noninferiority_gate` | 只被 `experiments/s2_*` 原型脚本调用，生产不消费 |

本轮把这两条接进自进化的 `auto_apply_suggestions` 前置门。

## 2. 消费链路

```
results/process_monitor_*.json            （只读，不重算）
        │
        ▼
process_governance.evaluate()
        ├─ 判定族（W=50~1000）是否触发漂移   ← 观测族 W=10/20 无判定权
        ├─ R1/R2/R3 治理卡 → noninferiority_gate.gate_governance_rules()
        │     （族内 Bonferroni α/3 = 0.01667；无配对数据 → 诚实判 insufficient）
        └─ 写 logs/process_governance_decisions.jsonl   ← 影子期证据累积
        │
        ▼
SelfLearningSystem.auto_apply_suggestions()  前置门（src/core/self_learning.py:4151）
        ├─ mode="shadow"   → 只留痕，照常应用（默认）
        └─ mode="enforce"  → 漂移窗口内全部 pending 建议跳过，不写生产权重
```

## 3. 三条稳定约束（稳中求进的落点）

| 约束 | 实现 | 取证 |
|---|---|---|
| **fail-open** | 任何异常（缺文件 / 解析失败 / 依赖不可用）一律 `blocked=False` | T3：results 指向空目录（enforce 模式）→ 照常应用 2 条 |
| **默认影子** | 配置缺失或非法 mode 一律回退 `shadow`；只有显式 `enforce` 才有判定权 | T2：shadow + 2 条建议 → applied=2、skipped=0 |
| **只读不重算** | 不触发 process_monitor 重算（重算在主链外由 CLI 负责）；读不到即「无证据」→ 不冻结 | T3 同上 |

## 4. 落地改动

| 文件 | 改动 |
|---|---|
| `src/core/self_learn_guidance/process_governance.py` | **新增**（约 330 行）：`load_governance_config` / `evaluate` / `gate_auto_apply` / `record_decision` / `drift_windows` / `_build_rules` |
| `src/core/self_learning.py:4151-4193` | **增量接线**：`auto_apply_suggestions` 中 `pending_sorted` 之后、`for record` 之前插入前置门；`dry_run` 不冻结（演练需可见完整决策） |
| `config/scheduler_config_v8.json` | 新增 `process_governance` 段：`enabled=true, mode="shadow", shadow_periods_required=30`（已备份 `backups/scheduler_config_v8_20260922_021736.json`） |
| `tests/conftest.py:305,321` | 把新模块加入 `_isolate_selflearn_ledgers` 隔离 targets —— **测试永不写生产台账**（已验证：回归 73 项后台账行数不变） |
| `tests/test_process_governance.py` | **新增** 16 项护栏 |
| `experiments/s4_governance_wiring_check.py` | **新增** 端到端接线取证脚本 |

## 5. 端到端验证（`experiments/s4_governance_wiring_check.py` → VERDICT: PASS）

| 场景 | 配置 | 结果 |
|---|---|---|
| **T1 真实链路** | 真实 config + 真实 `results/process_monitor_20260922.json` | 台账 0→1 行；`process_status=normal` → 不冻结；R1/R2/R3 经非劣效门裁决 = `BELOW_GATE` |
| **T2 shadow** | shadow + 2 条 pending | applied=**2**、skipped=0、无 `process_governance` 块 → **影子不拦截** |
| **T2b enforce+漂移** | enforce + 构造 anomaly 报告 | applied=**0**、skipped=**2**（reason 含「过程治理冻结」）、返回带 `process_governance` 块 → **接线会真拦截** |
| **T3 无证据** | enforce + 空 results | applied=**2** → **fail-open 放行** |

回归：`tests/test_process_governance.py` + `test_noninferiority_gate.py` + `test_admission_gate.py` + `test_process_monitor.py` = **73 passed**。

## 6. 影子期进度与 promote 门槛

- 台账：`logs/process_governance_decisions.jsonl`（每周期 1 行，已写入第 1 期）。
- 门槛：**30 期**影子证据（对齐 P-5 / recency_ab_gate 纪律）。届时：
  1. 统计漂移窗口触发次数 vs 台账中的治理决策；
  2. 补齐 R1/R2/R3 的**真实配对数据**（开启 vs 未开启的样本外稳定性/命中率）；
  3. 非劣效门从 `insufficient_sample` 变为可裁决 → 才可能产出 `NON_INFERIOR_PASS`；
  4. 由客户显式把 `mode` 置为 `enforce`。

在此之前 R1（漂移窗口冻结 auto_apply）**虽有代码接线，但无判定权**。

## 7. 边界声明

1. **本期不改变任何生产行为**。`mode=shadow` 是默认值，第 6 节的门槛未达成前不应改 `enforce`。
2. **非劣效裁决当前恒为 `BELOW_GATE`** —— 因为没有 30 期配对数据。这是诚实结果，
   不是门被卡死；台账的作用正是累积这批证据。**绝不伪造配对样本**。
3. 观测族（W=10/20）的 verdict **不参与**漂移判定（双族设计），只进报告。
4. 前置门只在 `dry_run=False` 时介入；演练保持完整可见。
5. 任何异常一律放行 —— 宁可漏治（少冻结一次），不可误停（阻断整个自进化主链）。

## 8. 如何观察它真的在跑

```bash
F:/PL5/venv/Scripts/python.exe -c "
import sys; sys.path.insert(0,'.')
from src.core.self_learn_guidance.process_governance import gate_auto_apply
d = gate_auto_apply(); print(d.blocked, d.mode, d.process_status, d.reason)
"
tail -n 5 logs/process_governance_decisions.jsonl
```

每完成一个日循环，台账应新增 1 行。
