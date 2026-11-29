# 智能自学习子系统「学到了什么」零假设审计

- 日期：2026-10-06
- 触发：客户质疑「智能自学习子模型根本没起作用……数据变化的模式和形态特征这类比较简单的总应该多多少少学到一点点吧」
- 方法：架构取证 + **纯随机零假设蒙特卡洛验伪** + **同窗对称对照（hot vs cold）**
- 结论：**客户的判断成立，且比"学不精"更严重——它学到的东西与其反面对照在统计上无法区分。**

---

## 一、直接回答「总该学到一点点吧」

用**同窗对称对照**回答（这是消除选择偏差的唯一正确方法：不只测"超频数字"，同时测同一事件的"低频数字"）：

| 检验 | 值 |
|---|---|
| 事件关闭后 **超频数字（hot）** 后续 10 期频率 | 0.1289 |
| 事件关闭后 **低频数字（cold）** 后续 10 期频率 | 0.1083 |
| **hot − cold（配对差）** | 0.0206 |
| 配对 se | 0.0193 |
| **配对 z** | **1.067** |
| 配对 t 检验 | t=1.067, **p=0.2937** |
| Wilcoxon 符号秩 | **p=0.4465** |

> **读法**：hot 看起来"高于均匀 0.10"（0.1289），但 **cold 同样高**（0.1083）。
> 两者都偏高是这 35 个回测窗口的**共同环境**，不是"超频数字"特有的预测力。
> 唯一能证明"学到了"的判据是 **hot − cold**，而它 **z=1.067、p=0.29/0.45 —— 与零不可区分**。
>
> **⇒ 自学习挑出的"突破口"，与它自己认定的"冷门号"在后续表现上没有差别。学到的 = 零信息。**

---

## 二、零假设验伪：检测器在纯随机下的表现

用**纯均匀随机数字**（i.i.d. 零假设：不存在任何模式）喂**真实生产函数**
（脚本：`scripts/verify_selflearn_pattern_null.py`，可随时复跑）。

### A. 变点突破口甄别 `_post_verify`（`changepoint_ledger.py:180`）

零假设下 `mean_over_freq` 分布（trials=6000）：

| 分位 | P50 | P75 | P90 | **P95** | P99 |
|---|---|---|---|---|---|
| 值 | 0.1000 | 0.1333 | 0.1667 | **0.2000** | 0.2333 |

（均值 0.1006 ≈ 理论 0.10 ✓ 模拟器正确性自证）

| 阈值 | 纯随机下 continue 误报率 |
|---|---|
| **0.12（原生产值）** | **34.83%** |
| **0.20（零分布 P95，新值）** | **1.23%** |

> 原阈值是拍脑袋值，从未校准。**纯随机下三分之一会被记成"疑似真结构/突破口候选"。**

### B. 局部状态动能延续 `evaluate_signature`（`local_state_kinetics.py:147`）

| 项 | 实测（纯随机） | 名义值 |
|---|---|---|
| 「延续条件 satisfied」率 | **47.37%** | 25.00% |
| band 落高位（HIGH+EXTREME_HIGH） | 44.07% | 25.00% |
| `percentile_now` 均值 | 0.6113 | 0.5000 |

成因：①动能取 k/w 离散值，`now >= p75` 遇并列膨胀；②当前位置被 `idx + k_fwd <= n-1`
排除在类比集外，与类比集不同源。**纯随机下近半数即"满足"，不构成任何证据。**

---

## 三、真实台账取证：37 个"变化点事件"的成色

数据源 `logs/changepoint_events.json`（n=37）：

| 指标 | 实测 |
|---|---|
| `adj_p_value` 中位数 | **0.6677** |
| `adj_p_value` < 0.05 的事件 | **1 / 37（2.7%）** |
| 靠 `consensus` 后门纳入 | **37 / 37（100%）** |
| 关闭后超频数字实测频率均值 | 0.1289（cold 对照 0.1083） |

**缺陷**：`_extract_active`（`changepoint_ledger.py:164`）判据为
`if (not sig or strength <= 0) and not cons: continue` ——
`consensus=True` 时**无条件纳入，完全绕过 FDR 显著性门槛**。
而 37/37 事件都是靠这条进来的，其中 36 个统计上极不显著。

> 即：台账里 97.3% 的"变化点"，是**统计不显著、靠共识后门混入**的。

---

## 四、架构层面：为什么"根本没起作用"是必然

| 层 | 事实 | 证据 |
|---|---|---|
| 观察族 9 项 | **100% 只写台账，永不进生产** | `self_learning.py:3979-3981` 硬隔离 `continue` |
| 观察族产出 | `expected_gain_pct` **恒为 0.0**、`improvement_range` 恒 `[0,0,0]` | `logs/self_learning_observations.jsonl` 368 条实测 |
| **Δ-head（唯一被设计来学数据模式的在线学习器）** | **`enabled=false`，`logs/shadow/` 目录根本不存在 → 一次都没跑过** | `scheduler_config_v8.json:217`；`orientation_head_shadow` 观察 **0 条** |
| 效果回写闭环 | `record_suggestion_outcome` **零调用**；`update_effect_model` **全仓不存在**（仅出现在字符串里） | 全仓 grep |
| 真实闭环进生产的 | 仅 3 条：regret / experience_replay / ensemble_weights，**学的都是"模型权重"不是"数据模式"** | `enhanced_predictor.py:2266/2341/2312` |

> 唯一为「学数据变化模式」而建的模块（Δ-head，120 维 = 5位置×8窗口×share/z/top2_hot）
> **从上线至今一次都没执行过**。这是"没起作用"最直接的根因。

---

## 五、已落地的优化

| # | 文件 | 改动 |
|---|---|---|
| 1 | `src/core/analysis/changepoint_ledger.py` | `_CONTINUE_THRESHOLD` **0.12 → 0.20**（对齐零分布 P95，误报 34.83% → 1.23%）；新增冻结常量 `_NULL_P95_OVER_FREQ`；`_post_verify` 返回自带 `null_baseline`（含 `uniform_expect` / `p95_over_freq` / `exceeds_null_p95`），每条 verdict 可自证 |
| 2 | `src/core/analysis/local_state_kinetics.py` | 新增冻结常量 `NULL_CONTINUATION_SATISFIED_RATE = 0.4737`；延续条件读数附带 `null_satisfied_rate` + 防误读 note（明确"纯随机下即有 47.4% 满足，satisfied=True 不构成学到模式的证据"） |
| 3 | `tests/unit/test_selflearn_null_baseline_guard.py` | **新增 8 条结构性回归锁**：阈值≥零分布P95 / 纯随机 continue<5% / `test_has_teeth` 反证旧阈值必>20%（防空转）/ post_verify 自带基准 / LSK 基准>名义+0.10 / LSK note 防误读 / 观察族隔离契约 / 抽样器可复现 |
| 4 | `scripts/verify_selflearn_pattern_null.py` | 可复跑的零假设验伪脚本（import 真实生产函数，禁复刻实现） |

**验证**：`pytest` 相关 **38 passed** · `ruff check` **All passed** · `pre_deploy_smoke.py` **exit 0** · 主链 PID 11504 存活（CPU 99.8%）。
改动只改 .py 与观察层，**不碰生产预测数值**，下一周期 22:00 生效。

**修正后重审 37 事件**：continue 7→6、revert 28→10、neutral 0→19（原先"非 revert 即 continue"的假二分被纠正，
19 个事件现在如实归入 neutral 而非被强行判成突破口）。

---

## 六、诚实结论与建议

1. **客户的判断正确，且性质比"学不精"更严重**：不是超参/训推策略没调好，
   而是这套"数据模式学习"在 i.i.d. 前提下**产出的信息与它的反面对照无法区分**（hot−cold z=1.07, p=0.29）。
2. **架构上是必然**：9 个观察族设计上就硬隔离、产出增益恒 0；唯一的在线模式学习器 Δ-head 从未运行过。
3. **已修的两处是"不再自欺"**，不是"让它产生增益"：
   变点阈值误报 34.83%→1.23%；LSK 延续条件不再被误读为模式证据。
4. **不建议**为了"让它起作用"而把观察族接进生产 —— 在已验证 i.i.d. 下
   `P(hit)=|Top8|/10=0.80` 恒成立，接线只会引入 churn，不提升期望命中率。

### 若要它真正"起作用"，唯一有学理的路径（需客户拍板）

| 方案 | 内容 | 风险 | 建议 |
|---|---|---|---|
| **P1** | 启用 Δ-head（`orientation_head.enabled=true`），**纯影子**跑 60 期，只评估不接线 | 零（影子） | ⭐ 推荐——至少让它真正运行并留下可判定的证据 |
| **P2** | 建「自学习有效性看板」：每期自动报 hot−cold 配对 z、各检测器相对零分布超额 | 零 | ⭐ 推荐 |
| **P3** | 修 `_extract_active` 的 consensus 后门（要求 consensus 位也过最小显著性） | 低（观察层） | 可选——会让事件数骤降 |
| **P4** | 补 `record_suggestion_outcome` 调用，打通效果回写 | 中 | 可选 |
| **P5** | 把观察族接进生产预测 | **高：i.i.d. 下增益 0，只增 churn** | ❌ 不建议 |

---

## 七、可复跑

```bash
F:/PL5/venv/Scripts/python.exe F:/PL5/scripts/verify_selflearn_pattern_null.py
F:/PL5/venv/Scripts/python.exe -m pytest F:/PL5/tests/unit/test_selflearn_null_baseline_guard.py -q
```
