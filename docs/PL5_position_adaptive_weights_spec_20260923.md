# M7 立项 Spec：六模型权重位置自适应（2026-09-23）

> 状态：**立项文档（未实施）**。属模型行为变更，实施前必须过 FDR / 样本外稳定增益门（2026-09-23 客户拍板「其他可以立即做」的范围仅限本文档，代码改动另行审批）。

## 1. 问题定义

**实测证据（C 路审查）**：2026255/2026256 五位置 `weights_used` **完全相同**：
```
stacking 0.2236 / itransformer 0.207 / hmm·copula·mamba 0.1553 / bsts 0.1035
```
权重由策略驱动预测链（strategy → model_weights）统一给出，**不随位置（万/千/百/十/个）自适应**。

**为什么这是问题**：C 路确认 stacking 本体概率存在残余倾斜（历史：万位对 0 给 71%、对 2/7 给 <0.04%；结构性截断已拆但概率本体未验证）。权重恒等意味着 stacking 的倾斜被**同权重放大到全部五个位置**——若能按位置学习各模型可靠性，可把高可靠性模型分配到其擅长位置。

## 2. 与既有工作的边界

- 不触碰 contract-lock（171 特征、六模型集合均不变）——只调五位置各自的权重向量。
- 不改 `DEFAULT_MODEL_WEIGHTS`（`src/core/self_learn_guidance/constants.py:60`，软偏置基线）——本项属策略层 weights 维度扩展。
- 依赖 SG-12 判据铁律：i.i.d. 下预测增益类门「锁住」是正确行为；本项若过不了门就**不做**，这是预期而非失败。

## 3. 方案草案（三阶段）

| 阶段 | 内容 | 产出/闸门 |
|---|---|---|
| **P0 观测**（只读，1 周） | 从 `logs/experience_replay/prediction_records.jsonl`（180 prediction + 179 outcome，含 per_model_topk）回溯统计「模型 × 位置」命中矩阵；检验各模型五位置 top-k 命中率是否存在**超越噪声的结构性差异**（卡方齐性 + 置换检验，族内 Bonferroni α/K=5） | 若五位置差异 ≡ 噪声 → **项目终止**（诚实报告）；若存在稳定差异 → 进 P1 |
| **P1 离线回测**（只读，1 周） | 用历史窗口做位置级权重优化（方向：按位置 Dirichlet 后验/简单 argmax-soft 归一），与恒等权重基线对比 Top-8 覆盖；**无前缀不变性**约束：位置 i 的权重只依赖截至该窗口的历史 | 样本外 Top-8 增益 ≥ +0.5pp 且跨 ≥3 窗口方向一致 → 进 P2；否则终止 |
| **P2 影子运行**（默认 shadow，2 周） | 在 `scheduler_config_v8.json` 新增 `position_adaptive_weights: {enabled:false, mode:shadow}`；shadow 期只记录「若启用会怎样」不入预测；30 期影子证据后由 process_governance 非劣效门裁决（`p_ni<alpha → NON_INFERIOR_PASS`，**≠提权**） | 非劣效 PASS + 客户拍板 → 转 enforce；BLOCK → 关闭归档 |

## 4. 风险与护栏

1. **i.i.d. 先验**：排列五已验证完美 i.i.d.，模型间命中差异大概率是估计噪声——P0 是低成本证伪关，**预期多数情况在 P0 终止**。
2. 契约铁律：只加不改；`weights_used` 结构扩展（per-position dict）需下游消费方（email 报告/replay 对账）同步兼容，属 L2 改动面，实施前单列 diff 评审。
3. 过拟合防线：任何位置的权重更新须过 `tests/test_prefix_invariance.py`；影子期不足 30 期绝不 enforce。

## 5. 验收标准

- P0 出「结构性差异是否存在」的置换检验报告（含 MDE 声明）。
- 任一阶段失败均以诚实报告收档（`docs/`），不留伪信号。

---

## 6. 【2026-09-23 更新】P0/P0+ 已执行 → 终止并转常态化监控

- **P0**（分格 χ² + 期内置换，12 项 Bonferroni）：全部未过 → 见 `docs/PL5_m7_p0_observation_20260923.md`。
- **P0+ 先进套件**（客户指示「重启条件太严」后升级）：命中深度连续化 + 期内排名 Friedman + 交互 omnibus + Cochran Q + 定向 McNemar。主检验 3 项仍未过（维持终止），但 **MDE 10.4pp→6.4pp（-38%）**，并发现跨方法一致弱信号方向 **stacking/hmm × 百位偏弱**（Cochran 0.0325 / McNemar 12:3·8:1 同向 / Friedman 0.039）→ 已预注册为后续复现方向。详见 `docs/PL5_m7_p0plus_advanced_20260923.md`。
- **重启条件 v2（常态化监控，替代原 §「重启条件」）**：`scripts/position_weights_monitor.py` 每 30 期滚动重估（MDE 随 N 自动收缩），轨迹落 `logs/m7_position_monitor.jsonl`；**升级触发 = 任一主检验 p<0.0167 且方向与上次轨迹一致（跨期复现）**；当前判定=继续常态监控。

（原 §「重启条件：满足其一才重跑 N≥800/栈变化/独立机制证据」由本节 v2 取代。）
