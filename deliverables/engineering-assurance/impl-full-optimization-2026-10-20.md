# 落地报告：O-99 影子对照 + 算力成本审计 + 双层定位（建议 ⑤⑥⑦）

> 执行：2026-10-20 09:41–09:58 · 授权：客户「全做」
> 前置闸门：workflow **23/23 completed** ✅ / 无 pipeline 进程（argv 精确匹配 `pl5_daily.py`）✅ / 距 21:55·23:01 缓冲充足 ✅
> 分支 `fix/dtz-stage1-nonhotpath`（实测）/ remote 恒空 / **未 push**

---

## ⑤ O-99 影子对照（结构性零落地）

### 5.1 做了什么

在 `enhanced_predictor.py` 混合段之后，**只在内存里多算一个对照分布**并随 `fusion_trace` 落盘：

```python
_c_hat = consistency / consistency.sum()          # 秩加权计数 → 归一成概率
_p_mix_norm = 0.65·p_scaled + 0.25·p_voted + 0.10·_c_hat
```

- **不写回** `p_final`、**不改** `top_k`、**不影响**反饥饿 / SWB / 人工校正 / 任何下游
- 改动量 **+27 / −0**（纯新增）；`_FUSION_TRACE_STAGES` 增加 `p_after_mix_norm`
- `p_after_mix`（生产式）与 `p_after_mix_norm`（归一化）**同层可比**，不受后续 3 层后处理干扰

### 5.2 等价性证明（必须做，因为碰的是预测主链文件）

用备份副本（同目录同深度）与生产文件分别 `load_models()` + 同一份 `feats`/`recent`（`period=None` 不落盘）跑 `predict`：

```
基线样本 wan: [2, 6, 3, 9, 0, 8, 4, 5]
生产样本 wan: [2, 6, 3, 9, 0, 8, 4, 5]
EQUIV_RESULT = PASS 逐位一致（零行为变更）
```

5 位置的 `top_k` / `probabilities` / `fused_probs` / `uncertainty` **逐位相同**。

### 5.3 评估链路（已接进度量脚本，`audit_shadow_normalization`）

三种证据严格区分，不混用：

| 证据 | 是否需要统计检验 | 说明 |
|---|---|---|
| **熵变化** | ❌ 不需要 | 归一化后 consistency 权重 37.9%→10%，平滑分量 44.8%→65% ⇒ 熵必然更接近 1，**代数结果** |
| **top_k 换位数** | ❌ 不需要 | 直接可观测：影子方案会不会改选号 |
| **Brier 方向** | ✅ 需要 | 与 §3 同一把尺子：**<100 期不判方向**（`MIN_PERIODS_FOR_VERDICT`） |

实测（当前无 `fusion_trace` 数据，需从今晚起累积）：

| 项 | 生产式 | 归一化后 |
|---|---|---|
| 有效权重 fused / voted / consistency | 44.8% / 17.2% / **37.9%** | 65% / 25% / **10%** |
| 归一熵 | 0.9912 | 必然 >0.9912 |
| Top-8 选号 | — | 待观测（`same_set_ratio` / `overlap_mean`） |

> **接线条件（预注册）**：≥100 期 + 配对 Brier 置换门通过 + top_k 变更可接受。三者缺一不接。

### 5.4 为什么这样设计而不是直接改

直接改 `p_final` = 改排序 = 改预测主链，属红线（未拿影子证明前不得动）。
影子方案把「信息」和「决策」分开：先攒 100 期的**同层可比证据**，再决定是否接线。

---

## ⑥ 算力成本审计（真实数字）

新增 `scripts/cycle_cost_audit.py`（只读），实测 2026-10-20 那轮：

```
[COST] daily_cycle_run_PROD_20261020.log  wall=23439s (6.51h)
       OP                          次数        总秒    占wall        单次  分类
       TASK_SCHEDULE               24   46942.0   200.3%   1955.92s  container
       FEATURE_ENGINEERING         20   16549.9    70.6%    827.50s  predictive
       PREDICTION                2358     137.4     0.6%      0.06s  predictive
       EMAIL_SEND                   1      38.3     0.2%     38.31s  data_io
       DATA_FETCH                   8       6.4     0.0%      0.80s  data_io
       MODEL_LOAD                  20       4.1     0.0%      0.20s  predictive
       MODEL_SAVE                   2       0.6     0.0%      0.29s  predictive
       DATA_PARSE                   4       0.2     0.0%      0.05s  data_io
       ── 按类汇总（不含 container）
       predictive                 16692.0s    71.2%
       data_io                       44.9s     0.2%
```

### 6.1 三个可直接用的结论

| # | 结论 | 数字 |
|---|---|---|
| 1 | **推理几乎免费** | 单次 0.06s，2358 次合计 137s = **0.6%** wall |
| 2 | **成本几乎全在「特征工程+训练」** | 20 次 × 827.5s = 16550s = **70.6%** wall |
| 3 | `TASK_SCHEDULE` 是容器，占比 200.3% | 与子操作嵌套，**不可相加**（脚本已归 container 类，防重复计数） |

### 6.2 降本靶心：特征工程被重复算了 20 次

- 顶层 `FEATURE_ENGINEERING` **20 次/期**，单次耗时高度一致（825–886s）
- 日志里 `特征工程完成（缓存）` 出现 **12 次**（单次 0.047s ⇒ 命中缓存几乎免费）
- 但 **20 次顶层重算之间没有复用** —— 每次都从零算特征矩阵

⇒ **若各任务输入相同（同一份全量数据 + 同一 171 列契约），最坏可省 19 × 827s ≈ 15700s（67% wall）**。
实际收益取决于各任务的数据切片是否一致，**须先做一次"输入指纹统计"**（各任务的特征输入 md5 是否相同），成本约半天，收益上限 67%。

### 6.3 与「信息不可检出」的关系（诚实标注）

不能因为「信息不可检出」就说这 70.6% 全是浪费：
- 特征工程同时产出**研究资产**（漂移检测、变点、假设台账、PSI）—— 这部分有独立价值
- 但**为「制造区分度」服务的重复计算**（同一矩阵算 20 遍）确实没有边际收益

所以降本动作应该是：**缓存复用**（不动语义、不改结果），而不是「砍模型」。前者零风险、收益可测；后者会改预测输出，需过影子门。

---

## ⑦ 双层定位框架

落盘：`deliverables/engineering-assurance/positioning-two-layer-2026-10-20.md`

要点：
- **交付层**只承诺确定性的三件事：8 个不同号 / 80% 单位置覆盖 / 32.77% 五位全中（+ 工程稳定性）
- **研究层**产出「有无可检出信息」的判断（当前：无，BF01≈18），并在出现时告警
- **KPI 替换**：命中率 → 覆盖合规率（top_k 是否 8 个不同号 / ΣP 0.81–0.87 / 归档 maxdiff ≤1.5e-4）；准确率 → 平均名次；权重优化 → 校准（带期数与 MDE）
- 给了对外/对内的表述模板与风险边界（「无信息」有时效性、多重比较、样本量诱惑）

---

## 8. 三件套验证

| 项 | 结果 |
|---|---|
| `py_compile` | `enhanced_predictor.py` / `prediction_quality_audit.py` / `cycle_cost_audit.py` OK |
| `ruff` 与备份基线**逐码对比** | `enhanced_predictor.py` 改前 **6 errors** → 改后 **6 errors**（零新增，均历史项）；两个脚本 + 新测试 **All passed** |
| **行为等价性** | 见 §5.2，**PASS 逐位一致** |
| 定向测试 | `test_prediction_quality_trace.py` **29 passed**（+c18–c20：影子字段在落盘白名单 / 熵与权重断言 / 空输入）+ `test_cycle_cost_audit.py` **6 passed** |
| 生产健康 | `pre_deploy_smoke.py` **SMOKE_EXIT=0** |
| 环境收尾 | `logs/pre_cycle_audit.lock` 不存在 ✅ / 无 pipeline ✅ / `fusion_trace.jsonl` 测试数据已清 ✅ |

### 新增回归锁

| 编号 | 冻结内容 |
|---|---|
| c18 | `p_after_mix_norm` 必须在 `_FUSION_TRACE_STAGES` 白名单里（否则整条对照链路静默失效） |
| c19 | 归一化后熵更高、有效权重 consistency 37.9%→10%、期数不足时 Brier 必须拒绝判定 |
| c20 | 无 trace 时返回 `{"n": 0}` 而非抛错 |
| cost c1–c6 | 带时间戳前缀的打点必须被聚合（曾因 `continue` 全漏）；`TASK_SCHEDULE` 归 container 不计占比；占比分母恒为 wall；未登记 OP 进 `other` 不丢弃；缺日志返 None；JSON 结构完整 |

> ⛔ 实现期抓到两个问题：① 成本脚本第一版因 `continue` 漏掉全部打点（被首跑直接暴露）② heredoc 追加导致测试段重复两次（F811 抓到），已截断。

---

## 9. 交付物

```
src/core/models/enhanced_predictor.py                     （+O-99 影子对照，+27/−0）
scripts/prediction_quality_audit.py                       （+audit_shadow_normalization + §6 渲染）
scripts/cycle_cost_audit.py                               （新，只读成本审计）
tests/unit/test_prediction_quality_trace.py               （+c18–c20，共 29 passed）
tests/unit/test_cycle_cost_audit.py                       （新，6 passed）
deliverables/engineering-assurance/positioning-two-layer-2026-10-20.md   （⑦ 框架）
deliverables/engineering-assurance/impl-full-optimization-2026-10-20.md  （本报告）
logs/cycle_cost_audit.json                                （首份成本台账，运行时产物）
```

备份：`backups/20261020_094131_enhanced_predictor.py`

---

## 10. 下轮必查

1. 今晚 23:01 后 `data/archive/fusion_trace.jsonl` 首产真实快照，检查 `p_after_mix_norm` 字段存在且 `sum≈1`。
2. `prediction_quality_audit.py` §6 的 O-99 影子段是否出数：熵是否升高、`top_k` 一致率多少（`same_set_ratio`）。
3. 影子 Brier 判定应恒为 `INSUFFICIENT_SAMPLE`（累计满 100 期前）。
4. 成本台账：`FEATURE_ENGINEERING` 占比是否仍 ~70%；是否做"输入指纹统计"以评估缓存复用收益。
5. 复核 `p_final` 与 `p_after_mix_norm` 的 top_k 差异是否 >0（若长期完全一致，说明 O-99 对选号无影响，接线优先级可下调）。
