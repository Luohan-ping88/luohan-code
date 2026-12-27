# 门控 v2 校准复核 · 2026-12-27

> 脚本：`deliverables/gate_v2_redesign_20261225/calibration/scripts/{01_audit_incumbent,02_synthetic_power,03_replay_candidates}.py`
> 只读仓库 `PL5_REPO=/workspace/luohan-code-b5iqst11`；原始读数：`results/{01_audit,02_power,03_candidates}.json`。
> 与 2026-12-26 复跑口径一致（确定性脚本，种子固定 20261225）。

## 1. 现状审计（01_audit.json）

| 指标 | 实测 |
|---|---|
| σ（真实归档 480 行 ΔNLL） | 0.217978（mean +0.019824，t=+1.99） |
| MDE@n=625（单侧/双侧） | 0.021682 / 0.024430（等价概率抬升 0.6781） |
| 逐期偷看误报（固定 t 单次 / 逐期 / e 过程） | 0.0567 / **0.480** / **0.000**（CI 0–0.0064，放大 9.6×） |
| 多重检验（m=35, n=625, α=0.05） | 块内任一误发现 0.115；全局 FWER 0.06；Bonferroni 样本税 2.366×；per-test MDE 0.033348 |

## 2. 合成功效（02_power.json）

- 真效应（aligned）误杀率（`new_harm_fail` 全 n 最大值）：effect 0.005 → **0.75%**；0.01 → **1.50%**；0.02 → **1.00%**；0.05 → **0.75%**。
- 真效应被判 `signal_absent`（`new_fail_absent`）：全 effect、全 n **0.00%**（不把真效应说成无信号）。
- 错向候选（misaligned effect=0.02）：`new_land_pass` 0.00%（全 n）；`new_explore_pass` 最大 0.5%；`new_harm_fail` 在 n=625 为 99.25%、n≥2500 为 100%。
- 零假设放行：`null_uniform` 的 land/explore PASS 均 0.00%；`null_noise` 的 land PASS 0.00%、explore PASS 最大 0.5%。
- 探索轨功效（n=625）：effect 0.005 → 0.6175（旧 0.3025）；0.01 → 0.86（旧 0.4725）；0.02 → 0.965；0.05 → 0.9975。
- 落地轨功效（n=625）：effect 0.005/0.01 为 0（数学不可达，所需样本 28,970 / 38,970 量级）；0.02 → 0.01；0.05 → 0.56。

## 3. 历史候选回放（03_candidates.json）

| 类别 | 结果 |
|---|---|
| 预测候选 8 条（land） | 0 PASS / 1 INCONCLUSIVE（bsts）/ 7 FAIL |
| 预测候选 8 条（explore） | 0 PASS / 2 INCONCLUSIVE（stacking, bsts）/ 6 FAIL |
| 非预测 4 条 | 覆盖优化 PASS；过程监测 PASS；RME PASS；SAVCE INCONCLUSIVE（产物缺失） |

## 4. 本轮新裁决（gate_decision_20261227.json）

| 主张 | 类型 | 轨道 | 裁决 | 理由 |
|---|---|---|---|---|
| C1-ENG-COV-NU | engineering | land | **PASS** | 确定性 3/3、复现摘要一致、延迟/内存 TOST 等价（24 对）、回归 24 passed |
| C2-DEC-TOPPI-SYN | decision | explore | **PASS** | 精确验证（分布归一/期望=暴力）、预算可行、效用正、CVaR 不破界 |
| C3-DEC-TOPPI-REAL-OOS | decision | land | **INCONCLUSIVE** | 精确/预算成立，但真实 OOS 效用为负且不显著（−0.0283，SE 0.0237）→ 证据不足 |
| C4-THEORY-CTW-VALIDITY | theory | explore | **PASS** | 恒等式（归一 3.9e-15、在线=递归 1.1e-12）、H0 误报 0.01≤0.10、独立复现、阳性对照确认 |
| C5-THEORY-HENSEL | theory | explore | **PASS** | 恒等式（4 阳性可解且真系数命中、2 阴性否证、真实 0 可解）、独立 GF(p) 秩检验复现 |
| C6-THEORY-W5-COVERAGE | theory | explore | **PASS** | 恒等式（均匀一致 0、k=1 穷举 10^5 零违例）、遗憾界内、独立复现 |
| C7-THEORY-MDL-ADV | theory | explore | **PASS** | 恒等式（5/5 选 k=0）、`|z|≤1.22`、AUC 偏差 ≤ 零校准 max、闭式复现 |

**本轮通过率**：7 条主张 → **6 PASS / 1 INCONCLUSIVE / 0 FAIL**，通过率 **85.7%**（探索轨 5/5 PASS；落地轨 1 PASS + 1 INCONCLUSIVE）。
**误杀率（校准）**：真效应被 `harm-FAIL` 最大 **1.5%**（n=625, effect=0.01），其余 ≤1.0%；`signal_absent` 误杀 0%。
**INCONCLUSIVE 使用复核**：C3 是唯一 INCONCLUSIVE——真实数据 OOS 效用点估计为负（−0.0283）但 90% CI 跨 0（t=−1.20），按规则不判 FAIL；落地轨不可合并、探索轨保留并携带所需样本。

**事前登记预言（探索侧，非门控五类主张，如实记录）**：
- B2′（CTW δ=0.1,n=1000 ≥0.25）→ **REFUTED**（0.03）
- B3（真实 k=8 top-π 差 <1 SE）→ **REFUTED（严格口径）**（1.19 SE，方向为负）
- B7（δ=0.05,n=5000 阶混合 ≥0.8）→ **REFUTED**（0.01）
- B8（MDL 选中阶无显著正增益）→ **CONFIRMED**（5/5 选 k=0，max t=+0.12）
