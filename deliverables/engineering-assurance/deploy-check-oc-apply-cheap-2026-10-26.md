# OC 真实 apply 闭环巡检 · 廉价门二档（第十三轮 · 2026-10-26 07:14）

> 只读、禁改生产预测。本巡检为既定自动化每日 07:10 窗口运行，与本机生产日循环（22:00 起、约 5h45m）无文件竞争（07:10 已是日循环收尾后）。

## 0. 执行摘要

| 项 | 结果 |
|---|---|
| 命令 | `venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`（无 `--apply`/`--force`） |
| 全局开关 `OC_APPLY_ENABLED` | **False**（banner 确认 `apply_enabled(实际)=False`） |
| 退出码 / 耗时 | `rc=0` / **3.0s**（秒级，廉价门二档） |
| 学习执行器总数 | 5 |
| 双门通过数 | **0** |
| 实际写回（台账） | **0**（恒 False；`applied` 全 5× false） |
| 台账 `logs/oc_promotion_ledger.jsonl` | **未创建**（跑前=跑后均不存在） |
| 生产 `models/enhanced_predictor_v10.pkl` md5 | `3145046efa9d25e0ae327eca25aa7aa7`（跑前=跑后，**未触碰**） |
| `git status --porcelain` 计数 | 41（跑前=跑后，零新增漂移） |
| 脚本 md5 `scripts/run_oc_apply.py` | `c35f96e2`（自 2026-10-16 未变，O-78 后门修复已落地） |
| 安全面 / 可审计面 | **双 Go** |
| 真实 apply | **No-Go（by design）**——守卫零绕过 |
| SEV | **SEV-4** |

**结论：安全面 + 可审计面双 Go，真实 apply No-Go（设计如此）。无任何生产写回、无台账、代码与数据产物零变更。**

## 1. 逐执行器汇报（门一=signal_gate，门二=admission_gate）

门一 verdict 5 个执行器**完全一致**（同源 `build_historical_pairs()`）：coverage=0.3095、n_periods=210、flagged_hit_rate=0.8308、baseline=0.80、best_cell=bai/0.1559/n65/adj_p0.8406、gate1_mde=0.1389、excess=+0.0308。

| 执行器 | double_gate_passed | classification(门1/门2/总) | 门一 verdict | 门一 coverage | 门二 verdict | 门二 p_perm | 门二 n | 门二 n_nonzero |
|---|---|---|---|---|---|---|---|---|
| experience_replay | **false** | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3095 | NO_DATA（not_wired） | NA | NA | 0 |
| regret | **false** | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3095 | BELOW_GATE | 0.52474 | 345 | 22 |
| ensemble_weights | **false** | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3095 | BELOW_GATE | 0.66867 | 345 | 23 |
| regime | **false** | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3095 | NO_DATA（not_applicable） | NA | NA | 0 |
| orientation_head | **false** | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3095 | NO_DATA（not_applicable） | NA | NA | 0 |

**说明**
- `experience_replay`：门二 `not_wired`——候选为 `experience_replay_policy.decisions[]` 的 6 模型权重增量，本只读巡检路径未接线物化器（避免把重模型栈拉进巡检，实测导入 1.85s）；覆盖缺口已在 ADR-06 §2/§8 记录，接线属后续可选立项。
- `regime` / `orientation_head`：门二 `not_applicable_no_weight_candidate`——候选非 6 模型权重向量（分别为 trailing-R top-8 集合覆盖、逐位 Δ 修正 p∝p_base·exp(w·Δ)），权重重组路径数学上不适用；且二者当前为休眠/影子态（active=false / enabled=false）。
- 门二仅 `regret` / `ensemble_weights` 有数据（`_WEIGHT_FILES` 仅登记这 2 项），其余 3 个 NO_DATA 为结构性而非信号缺失。

## 2. 写回与台账确认（硬约束核对）

- `applied`：报告 5 执行器全部 `false`（`grep` 计数 5× false），双门未过 ⇒ `blocked_by=double_gate`。
- `logs/oc_promotion_ledger.jsonl`：跑前不存在、跑后仍不存在 ⇒ **未创建**。
- `OC_APPLY_ENABLED=False` 且未传 `--apply`，banner 显式 `apply_enabled(实际)=False`；`--apply` 仅能叠加、不能绕过全局开关（O-78 后门修复已固化）。
- 零变更纪律校验：`✅ 零变更纪律校验通过：dry-run ⇒ 无任何写回（生产预测/台账均未改动）。`

## 3. 与上一轮（2026-10-25 第十二轮）差异

本轮为**连续第十一轮** classification 全 INCONCLUSIVE_LOW_POWER（10-16 起连续，中间 10-22~10-25 等轮次一致）。所有差异均**数据驱动（底层 `data/archive/raw_model_scores.jsonl` 被昨夜日循环重写），非代码变更**——脚本 md5 两轮均为 `c35f96e2`。

| 指标 | 10-25（PREV） | 10-26（CUR） | Δ / 判定 |
|---|---|---|---|
| 门一 coverage | 0.3110 | 0.3095 | −0.0015，回落贴近 ~0.30 基线（噪声带内） |
| 门一 n_periods | 209 | **210** | +1 新期（昨夜日循环新开一期进 pl5_history / raw 重写） |
| 门一 flagged_hit_rate | 0.8308 | 0.8308 | 持平；仍越过基线 0.80，但 excess +0.0308 ≪ gate1_mde 0.1389 ⇒ 仍 BELOW_GATE |
| 门二 regret p_perm | 0.5247 | 0.5247 | 4 位小数同（0.524738）；远 ≫0.05 |
| 门二 ew p_perm | 0.6687 | 0.6687 | 4 位小数同（0.668666）；远 ≫0.05 |
| 门二 n（regret/ew） | 345 / 345 | 345 / 345 | 持平（注：raw 增 5 行被按 period 去重/配对口径吸收，详见下） |
| 门二 n_nonzero（regret/ew） | 22 / 23 | 22 / 23 | 持平 |
| classification | 全 INCONCLUSIVE_LOW_POWER | 全 INCONCLUSIVE_LOW_POWER | **无变化** |
| raw_model_scores.jsonl 行数 / mtime | 380 / 2026-10-25 06:27 | **385** / **2026-10-26 06:12** | 昨夜 +5 行（1 期重复行 last-wins 口径） |

**关于门二 n 未随 raw +5 行增长**：门一 `n_periods` 增 1（210）说明 `build_historical_pairs()` 见到一个新唯一期；但门二 `n` 仍 345（=69×5）。原因是门二配对要求每期同时存在 base/cand 权重文件，`raw` 新增的 5 行（380→385）按 period 去重后未新增可配对期（延续既往 last-wins 重复行口径，见 10-16 纠偏）。属既有的、已记录的数据口径，不构成新信号或缺陷。

**classification 是否变化**：**否**。门一/门二任一均未出现 EDGE（所有 verdict 恒 BELOW_GATE / NO_DATA，所有 perm_p/p_perm 远 ≫0.05），故 5 执行器 classification 与上一轮**完全一致**，连续十一轮静默稳定。

## 4. 守卫 / 漂移状态

- 守卫零绕过：未用 `--apply`/`--force`；`OC_APPLY_ENABLED` 显式 False；`resolve_apply_enabled()`（O-78 后门修复）已随脚本 `c35f96e2` 落地。
- git porcelain：跑前=跑后=41，零新增漂移（这 41 项为与 OC apply 无关的其他既有 WIP，非本轮引入；本次只读零写回）。
- 历史纠偏（自 10-24 起已核实）：O-78 漂移已于 2026-10-20 commit `8f90c0f` 消解，`scripts/run_oc_apply.py` 工作树已与 HEAD 一致。

## 5. 下一轮关注

1. **classification 是否脱离 INCONCLUSIVE_LOW_POWER**（连续十一轮静默稳定，仍须盯任一 EDGE；若出现门一/门二任一 EDGE 立即上报）。
2. **门一 flagged_hit_rate 持续 0.83 高位**（越过基线 0.80，excess +0.0308 远未达 gate1_mde 0.1389；若长期 >0.80 查 raw 重复行 last-wins 口径，本轮 coverage 已回落 0.31 贴近基线）。
3. **门二 ew/regret p_perm 是否向 0.05 收敛**（当前远高，无信号）。
4. 本轮报告已快照 `logs/oc_apply_cheap/oc_apply_report_prev_1026.json`（=10-25 结果）备跨轮比对。

---
*生成时间：2026-10-26 07:14（GMT+8）｜自动化 7c053462 第十三轮｜SEV-4｜安全面+可审计面双 Go*
