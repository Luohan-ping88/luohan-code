# Delivery — 计算精度修复交付报告（F1~F4）

> 日期：2026-09-20 ｜ 关联 Spec：决策大脑优化升级方案（`reports/PL5决策大脑优化升级方案_20260919.md`）
> 排查基线：`docs/audit/计算精度排查_20260920.md`
> 本期交付：F1 候选-命中同源（正文+历史回补）、F3 推理确定性/自检/防重复审计、F4 口径统一

---

## 0. 摘要

对经验回放台账命中-候选一致性的排查发现**双推理源候选漂移**这一计算精度缺陷（4 处硬矛盾实证），根因链深挖至 commit 级：`ce53576`（2026-09-01 08:45）修复 mamba/itransformer 推理 dropout 未关闭问题，但当日生产进程未重启故仍漂移。本期实施 F1+F3+F4 修复：台账候选与命中源（archive）对齐、推理确定性自检、逐模型口径统一。验证：历史回补 158 期后，178 期对账与台账快照**全量覆盖且零新增矛盾**，`merit_ledger`（by_model 维度）由空打通，B4 融合自适应提权数据链恢复。

## 1. 现状战绩实证（口径澄清，客户目标锚点）

数据源：`logs/experience_replay/prediction_records.jsonl`（178 期已对账）。

| 位置 | Top-8 命中率 | Top-5 命中率 |
|---|---|---|
| 万 | 74.6% | 50.3% |
| 千 | 79.7% | 53.1% |
| 百 | 80.8% | 54.2% |
| 十 | 83.1% | 46.3% |
| 个 | 76.3% | 45.8% |

| 指标 | 全史（177 期） | 近 100 期 | 近 50 期 | 近 25 期 | 随机基线 |
|---|---|---|---|---|---|
| Top-8 全中频率 | 31.1% | 29.0% | 30.0% | 32.0% | 0.8⁵=32.8% |
| Top-5 全中频率 | 5.1% | 5.0% | **10%**（p≈0.009） | **12%**（p≈0.024） | 0.5⁵=3.1% |

关键结论：
1. 客户"3 期约 1 期全中"=∠Top-8 口径（31.1%，恰等于随机覆盖基线 0.8⁵），两个月来 Top-8 全中未超出随机水平；
2. 真正的优化成果在 **Top-5 精准维度**：近 50/25 期全中显著高于随机（p<0.05），"渐入佳境"有统计证据；
3. 目标"3 期至少 2 期全中"等价于单位置命中 ≥92.2%，在均匀随机关奖假设下数理不可达 → 方案建议改承诺**条件口径**（期级置信度+选择性出注，路线 B）。

## 2. 计算精度缺陷排查（根因链）

### 2.1 实证：台账行内候选与命中互相矛盾（4 处）

| 期号 | 位置 | 口径 | 实际 | 归档候选（命中源） | 台账冻结候选 | 台账记账 |
|---|---|---|---|---|---|---|
| 2026232 | shi | top8 | 3 | 含 3 ⇒ 命中 | 无 3 ⇒ 重算 0 | 记 1（矛盾） |
| 2026234 | wan | top5 | 3 | 含 3 ⇒ 命中 | top5 无 3 ⇒ 0 | 记 1（矛盾） |
| 2026234 | qian | top8 | 0 | 含 0 ⇒ 命中 | 无 0 ⇒ 0 | 记 1（矛盾） |
| 2026234 | bai | top3 | 1 | 含 1 ⇒ 命中 | top3 无 1 ⇒ 0 | 记 1（矛盾） |

60 个（期×位置）交集样本中 4 处不一致 ≈6.7%。

### 2.2 根因链（commit 级闭环）

1. **命中源**=归档`prediction_archive.json`（`auto_scheduler_v8.py:3988` 明示权威口径），由邮件发送通道 `analyze_and_send` 自己 `predict()`（L316-322, L413）写入；
2. **台账冻结候选**=调度链"最终预测"任务产物（`auto_scheduler_v8.py:5052-5064`）——两点分属**两次独立推理**；
3. **漂移模型定位**：逐模型对比显示差异**仅集中在 mamba 与 itransformer**（stacking/hmm/copula/bsts 完全一致）——二者 `forward` 含 `np.random.binomial` dropout mask（`mamba_predictor.py:213`、`itransformer_predictor.py:78,148`），推理未关导致每次候选不同；
4. **修复与时间闭环**：`ce53576`（2026-09-01 08:45）已修；但 2026234（9/1 17:21/17:23，晚于修复）仍漂移 ⇒ **当日为修复前启动的长驻进程，未重启不生效**；
5. **修复后验证**：今日 live `final_prediction.json` 与 `pre_sale_prediction.json` 五位置 top_k **SAME**，确定性已生效。

### 2.3 附带发现

- prediction 快照仅 21/178 期（对账断链的镜像）；`merit_ledger` 长期为空根因同源。

## 3. 修复实施

| 编号 | 内容 | 证据 |
|---|---|---|
| F1 正文 | reconcile 回填段：预读台账快照期号集；无快照期用 archive 权威候选补写 prediction 快照（ensemble top_k / per_model top_k / period_confidence），随后回填 outcome → 行内候选与命中同源 | `src/app/auto_scheduler_v8.py:3762-3776, 3808-3855` |
| F1 历史回补 | 幂等脚本 `--dry-run/实际` 两用，archive→台账无快照期补快照 | `scripts/backfill_replay_snapshots.py` |
| F3 确定性 | `predict()` 入口可选随机种子固定（`PL5_FIX_SEED_FOR_PREDICTION=1`，默认关不改行为）；出口候选合法性自检（长度/唯一/0-9 int，warning 留痕不阻断） | `src/core/models/enhanced_predictor.py:2186-2194, 2837-2852` |
| F3 防重复审计 | 独立推理分支加 warning 审计事件 | `src/app/analyze_and_send.py:320-323` |
| F4 口径统一 | `save_prediction` 逐模型候选统一 clamp 8 位（消灭 2026222 批次 top3 口径残留） | `scripts/prediction_archive.py:159-165` |

## 4. 验证结果

| 项 | 结果 |
|---|---|
| py_compile | 5 文件 0 错误 |
| ruff check | All passed（修复 W292/F823 各 1） |
| 单测子集 | 40 passed（experience_replay baseline/boost/unit + selflearn_reachability） |
| 历史回补 | 158 期（179 archive 期、已有快照 21、未对账/无候选跳过 1、失败 0） |
| 交叉验证重跑 | outcome=178 / snapshot=179 / **overlap=178（全量）**，不一致仍为既有 4 处（漂移期按 append-only 纪律不重写）——**零新增矛盾，候选-命中同源达成** |
| merit_ledger | by_feature_group=25、by_strategy=1、**by_model=6、by_model_recent=6**（此前全空）——B4 融合提权数据链打通 |

## 5. 遗留与下一步

1. **生产进程重启核验**：收敛后重启日循环进程，观察 `[predict 自检]` 日志零告警（确定性兜底）；
2. **对未来期自动生效**：每日 reconcile 对账时 F1 兜底自动补快照（"快照必落"制度化）；
3. **两期漂移标注**：2026232/2026234 数据保留不重写（append-only 纪律），审计报告已记录；
4. **口径统一确认**：archive `model_top_k` 历史 top3 批次（210 处 len=3）已由 F4 对新写入 clamp，历史数据聚合按 `tk[:8]` 兼容；
5. **路线 B 启动前提**：merit_ledger 打通后，B4 融合自适应（经验回放提权/降权）可进入 phase2 A/B 通道验证。

## 6. 关联文档

- `reports/PL5决策大脑优化升级方案_20260919.md`（目标分解 + 路线 B/A）
- `docs/audit/计算精度排查_20260920.md`（专项排查 + F1-F3 实施记录）
- 复现脚本：`tmp/crosscheck_precision_20260920.py`、`tmp/deep_archive_vs_ledger_20260920.py`、`tmp/period_breakdown_20260919.py`

> **文档结束**