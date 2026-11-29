# 闸门改善：非劣效判据 + 闸门自校准诊断（2026-09-22 落地）

> 对应问题：「原有闸门逻辑被长期 i.i.d. 均匀锁住，如何改善。」
> 落地范围：**只新增模块 + 实验 + 接线，未改任何生产主路径**。

---

## 1. 根因（先结论）

`src/core/self_learn_guidance/admission_gate.py::adjudicate` 是一个
**优效性（superiority）双侧置换检验**：

```
H0: mean(candidate - baseline) == 0     p_perm = P*(|mean(eps*d)| >= |mean(d)|)
p_perm < FDR_ALPHA(0.05)  ->  EDGE_DETECTED
```

排列五已实证为**完美 i.i.d.**（7728 期，卡方 / 自相关 / 跨位相关全部通过），
所以**任何预测类改动的真效应恒为 0**。在真效应 ≡ 0 的前提下：

| 主张类型 | 真值 | 优效门的产出 |
|---|---|---|
| 预测增益类（改特征/改权重/改模型） | μ ≡ 0 | 假设恒不为真 ⇒ 只有 **α 比例的假阳**能通过 |
| 治理类（冻结 apply / 样本降权 / 归因屏蔽） | μ ≡ 0（**不产生增益**） | **结构性死门**：证据再充分也不可能合法通过 |

**关键区分**：

- 对**预测增益类**，「锁住」是**正确行为**，不是缺陷。放宽 α 只会让更多噪声通过。
- 对**治理类**，用优效门裁决是**判据错配**——治理规则的价值是「不使基线变差」，
  它根本不该被问「你提升了多少命中率」。

**结论：改善不是调阈值/调参，是换判据。**

---

## 2. 数学判据

### 2.1 非劣效（non-inferiority）

```
d_i = candidate_i - baseline_i
H0: μ_d <= -margin   （候选劣于基线超过 margin）
H1: μ_d >  -margin   （未观测到超过 margin 的劣化）
```

实现（平移 + 右尾符号翻转置换）：

```
e_i = d_i + margin
p_ni = P*( mean(eps * e) >= mean(e) )        # 单侧右尾，(count+1)/(n_perm+1) 平滑
p_ni < alpha  ->  NON_INFERIOR_PASS
```

**为什么这样就「解锁」了**：真效应 = 0 时 `0 > -margin` **恒真**，
非劣效假设本来就是真的 ⇒ 门**数理可达**，误判率 = α（可测、可控），
不再依赖「碰巧出现一个 α 级假阳」。

### 2.2 族内 Bonferroni

非劣效裁决**不进 FDR-BH**（不同主张族，语义不同）；族内多重比较用
`alpha / K`。治理卡族固定 K=3 → `alpha_eff = 0.05/3 = 0.01667`。

> 依据（本项目既有铁律）：K 个并列检验各自用 α，族系假阳率 = `1-(1-α)^K`。
> 已在过程监控多尺度扫描中实测：K=5 时族系假阳率从 5% 膨胀到 55%。

### 2.3 闸门自校准诊断

在指定真效应下蒙特卡洛实测两类门通过率，与 α 的 3σ 二项带比较：

| gate_health | 含义 |
|---|---|
| `calibrated` | 通过率落在 `[α-3σ, α+3σ]`：闸门健康 |
| `anti_conservative` | 显著高于 α：闸门偏松，疑似 p 值实现缺陷 |
| `conservative` | 显著低于 α：结构可达但偏紧，通常样本/轮数不足 |
| `structurally_unreachable` | 闭式判不可达（死门），与信号强度无关 |
| `not_applicable_effect_nonzero` | 真效应非 0：通过率是**检验功效**，不是假阳率，不做校准判定 |

`metric_meaning` 字段显式标注本轮通过率的含义（`false_positive_rate` / `power`），
避免把「功效高」误读成「闸门偏松」。

---

## 3. API

模块：`src/core/self_learn_guidance/noninferiority_gate.py`

| 函数 / 常量 | 说明 |
|---|---|
| `VERDICT_NON_INFERIOR = "NON_INFERIOR_PASS"` | 新裁决：未观测到超过 margin 的劣化 |
| `DEFAULT_MARGIN = 0.02` | 默认非劣效界（命中率绝对差 2pp） |
| `family_alpha(alpha, k)` | 族内 Bonferroni：`alpha / max(k,1)` |
| `adjudicate_non_inferiority(backtest, margin, alpha)` | 非劣效裁决（复用既有 `adjudicate` 取六字段，不重复实现置换） |
| `adjudicate_claim(backtest)` | 按 `claim_type` 路由；`superiority` 分支完全等价于既有路径（**零改动**） |
| `calibrate_gate_null(...)` | 闸门自校准诊断，返回 `gate_health` / `metric_meaning` / `diagnosis` |
| `gate_governance_rules(rules, backtests)` | 治理卡族裁决（深拷贝，恒 `applied=False`，缺数据诚实判 `insufficient`） |

### margin = 0.02 的口径依据

by_model 单位置基线 0.80 是**刀锋值**（n=15 → 0.796 触发降权，n=16 零 miss → 0.806
触发提权），单期噪声量级约 ±0.006~0.01。取 2pp 作为「不可接受的劣化」门槛，
留出约 2× 余量。可在 `backtest["margin"]` 中按卡覆盖。

---

## 4. 实测结论（`results/s3_gate_self_calibration_20260922.md`）

参数：`n=200, σ=0.05, n_perm=200, seed=20260922, margin=0.02, α=0.05`。

### T1 零效应校准（trials=120）

| 指标 | 实测 |
|---|---|
| 优效门 EDGE 通过率 | **0.0500**（α=0.05，3σ 带 [0.0000, 0.1097]） |
| 非劣效门通过率 | **1.0000** |
| gate_health | **calibrated** |

**读数**：优效门在真效应 0 下的通过率**精确等于 α** ——
这正说明「锁住」是**正确行为**，且通过者**不可与 α 级噪声区分**。
同一份数据走非劣效门则 100% 可达——治理类决策从此有合法通路。

### T2 效应扫描

| 真效应 | 优效门通过率 | 非劣效门通过率 | 通过率含义 | gate_health |
|---|---|---|---|---|
| -0.040 | 1.0000 | 0.0000 | power | not_applicable_effect_nonzero |
| -0.020 | 1.0000 | **0.0417** | power | not_applicable_effect_nonzero |
| +0.000 | 0.0417 | 1.0000 | false_positive_rate | calibrated |
| +0.020 | 1.0000 | 1.0000 | power | not_applicable_effect_nonzero |
| +0.040 | 1.0000 | 1.0000 | power | not_applicable_effect_nonzero |

**两处关键证据**：

- `真效应 = -0.020 = -margin`（非劣效边界）→ 非劣效通过率 **0.0417 ≈ α**：
  这是**检验水平（size）**的实测验证，说明门既不死也不松。
- `真效应 = -0.040`（真劣化）→ 非劣效通过率 **0.0000**：正确拦截劣化。

### T3 治理卡接线

- 真实路径（无影子配对数据）→ 三张卡全部 `BELOW_GATE` + `insufficient_sample=True`，
  **不伪造数据**。
- 合成示意（非生产证据）→ 三张卡 `NON_INFERIOR_PASS`（p=0.00498 < α_eff=0.01667），
  但 `applied` 恒 `False`。

---

## 5. 边界与诚实声明

1. **`NON_INFERIOR_PASS` ≠ `EDGE_DETECTED`**。前者只声明「未观测到超过 margin 的劣化」，
   **不构成预测增益证据**，不得据此提权 / 锐化 / 纳入可信集。
2. **优效门通过率 ≈ α 是正确行为，不是缺陷**。i.i.d. 下真效应恒为 0，
   任何声称有增益的通过都不可与 α 级噪声区分。改善靠换判据，不靠放宽 α。
3. **非劣效不进 FDR-BH**（不同主张族），族内用 Bonferroni α/K。
4. **治理卡即便通过非劣效门也恒为 `applied=False`**（影子），
   需 30 期影子对照 + 显式 promote 才可能落地（P-5 / recency_ab_gate 同款纪律）。
5. 自校准用高斯配对差值近似真实回测分布，**结论为量级参考**；
   真实裁决必须用真实影子数据。
6. 本次**未改** `admission_gate.py`、`direction_card.py`、`signal_gate.py` 任何一行；
   `tests/test_admission_gate.py` + `tests/test_process_monitor.py` 42 项全绿（零回归）。

---

## 6. 落地文件

| 文件 | 类型 | 说明 |
|---|---|---|
| `src/core/self_learn_guidance/noninferiority_gate.py` | 新增 | 核心模块（约 470 行） |
| `tests/test_noninferiority_gate.py` | 新增 | 12 项回归护栏 |
| `experiments/s3_gate_self_calibration.py` | 新增 | T1/T2/T3 实验 |
| `experiments/s2_prototype_process_rules.py` | 增量 | 治理卡 gate 段接线（含 import 失败降级） |
| `results/s3_gate_self_calibration_20260922.{json,md}` | 产物 | 实测报告 |
| `results/process_rule_cards_20260922.{json,md}` | 产物 | 治理卡（gate 段带新键） |

---

## 7. 后续接线步骤（待拍板）

1. **影子数据采集**（阻塞项）：为 R1/R2/R3 各开一路影子对照，累计 **30 期**配对差值
   （开启 vs 未开启的样本外稳定性/命中率）。在此之前非劣效门只能诚实判
   `insufficient_sample`。
2. 采集完成后把 `backtests` 传给 `gate_governance_rules`，`verdict` 自动从
   `BELOW_GATE` 变为 `NON_INFERIOR_PASS`（或继续保持 `BELOW_GATE` —— 两者都是有效结论）。
3. **是否允许 R1（漂移窗口冻结 auto_apply）在通过非劣效门后自动生效**：
   该规则是零成本保险（不影响预测输出，只暂停自我改造），建议**单独评审**。
   本轮未启用，`applied` 恒 False。
4. 若后续治理规则族扩张到 K > 3，`alpha_eff = 0.05/K` 会自动收紧——
   产卡数超过 ~100/族时会重新逼近死门，需同步提升 `n_perm` 或细分族。
