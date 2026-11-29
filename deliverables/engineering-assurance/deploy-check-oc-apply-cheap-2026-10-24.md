# OC 真实 apply 闭环巡检 · 廉价门二档（只读）— 2026-10-24

> 自动化 7c053462 · 第十一轮（连续第九轮 classification 静默稳定）
> 执行时间：2026-10-24 07:10 (GMT+8) | 命令：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`
> rc=0，elapsed **1.897s**（对比重活档首轮 44.7min，廉价档稳定秒级）

## 0. 守卫与硬约束（先确认红线）

| 项 | 结果 |
|---|---|
| `OC_APPLY_ENABLED` | `False` @ `src/core/observability/oc_control.py:140` ✓ |
| 启动 banner `apply_enabled(实际)` | `False`（--apply 仅叠加、无法绕过全局开关）✓ |
| 命令行 | 仅 `--provider file --out logs/oc_apply_cheap`；**未用 --apply / --force** ✓ |
| 脚本 md5 | `c35f96e2`（自 10-16 起未变，无代码改动）✓ |

## 1. 逐执行器汇报（5 个）

| 执行器 | double_gate_passed | classification(overall) | 门一 verdict / coverage / n_periods / flagged_hit / excess | 门二 verdict / p_perm / n / n_nonzero / paired_diff |
|---|---|---|---|---|
| experience_replay | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3125 / 208 / 0.8308 / +0.0308 | NO_DATA（not_wired）|
| regret | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3125 / 208 / 0.8308 / +0.0308 | BELOW_GATE / 0.5107 / 340 / 22 / 0.01176 |
| ensemble_weights | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3125 / 208 / 0.8308 / +0.0308 | BELOW_GATE / 0.6642 / 340 / 23 / 0.00882 |
| regime | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3125 / 208 / 0.8308 / +0.0308 | NO_DATA（not_applicable_no_weight_candidate）|
| orientation_head | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3125 / 208 / 0.8308 / +0.0308 | NO_DATA（not_applicable_no_weight_candidate）|

- 门一 excess = `flagged_hit_rate − baseline(0.80)`。本轮 **+0.0308**（正值 ⇒ flagged 候选命中高于基线，方向为"改善"而非"劣化"），但 ≪ gate1_mde **0.1389** ⇒ 仍 BELOW_GATE、不可判 EDGE。
- 门二 `n_nonzero`：regret 22 / ew 23（有效非零配对样本，已按零膨胀修正）；paired_diff 量级 ~0.01，p_perm 均 ≫0.05 ⇒ BELOW_GATE。
- 其余 3 个 NO_DATA：experience_replay（巡检路径未接线物化器，ADR-06 §2/§8 记录）、regime / orientation_head（非 6 模型权重向量候选，数学不适用且休眠/影子态）。

## 2. 写回纪律校验（安全面）

| 项 | 结果 |
|---|---|
| 各执行器 `applied` | 全 `false`（5/5）✓ |
| `logs/oc_promotion_ledger.jsonl` | **未被创建** ✓ |
| 生产 pkl `models/enhanced_predictor_v10.pkl` md5 | `68b7806811aedbece263302d69743bf6`（mtime 2026-10-24 01:10:33，早于本轮，**零触碰**）✓ |
| git porcelain | 跑前=跑后 **47**（27 已跟踪 M + 20 未跟踪，均为日循环产物/既有 WIP；本轮只读零新增漂移）✓ |

→ **安全面 Go + 可审计面 Go**，真实 apply **No-Go(by design)**，SEV-4。

## 3. 与上一轮（10-23）差异（数据驱动，非代码）

classification：**5 个执行器全部仍为 INCONCLUSIVE_LOW_POWER，无变化**（自 10-16 起连续第九轮静默稳定；门一/门二任一 EDGE 均无）。

 notable 数值位移（均 < 或 ≈ 1×MC-sd 噪声带，**不改变结论**）：

| 指标 | 10-23 | 10-24 | Δ | 解读 |
|---|---|---|---|---|
| 门一 flagged_hit_rate | 0.6769 | **0.8308** | +0.1538 | 越过基线 0.80，方向由负 excess(−0.1231) 翻为正 excess(+0.0308)；仍 ≪ MDE |
| 门一 perm_p（signal_gate）| 1.0 | None | — | 方向翻正后劣化置换检验不再适用（非代码变更，脚本 md5 不变）|
| 门二 ew p_perm | 0.5237 | **0.6642** | +0.1404 | 离 0.05 更远，BELOW_GATE 更稳 |
| 门二 regret p_perm | 0.5237 | 0.5107 | −0.0130 | 基本持平 |
| 门一 n_periods | 207 | 208 | +1 | 昨夜日循环新增一期 |
| 门二 n | 335 | 340 | +5 | 同上（5 位全计入）|
| raw_model_scores.jsonl | 370 行 | 375 行 | +5 | mtime 2026-10-24 05:39，被日循环重写 |

根因同历轮：底层 `data/archive/raw_model_scores.jsonl` 被日循环重写（375 行 / 61 期号口径），`build_historical_pairs()` 随新期滚动。所有 p_perm/p ≫0.05 ⇒ verdict 恒 BELOW_GATE/NO_DATA。

## 4. 历史纠偏（重要）

**O-78 漂移已于 2026-10-20 由 commit `8f90c0f`「固化已上生产未提交的遗留改动（O-78 漂移处置）」消解**。`git diff HEAD -- scripts/run_oc_apply.py` 为空（干净）、`src/core/observability/` 亦无 M。此前 10-21~10-23 的记忆笔记持续写"O-78 漂移待人工 commit"属**过时误记**，本轮纠正：
- 现 27 个已跟踪-M 文件为**与 OC apply 无关的其他既有 WIP 堆**，非本巡检引入；
- 本巡检 `OC_APPLY_ENABLED` 守卫 + `resolve_apply_enabled()` 后门修复均已落地且已提交，红线稳固。

## 5. 下一轮关注

1. classification 是否脱离 INCONCLUSIVE_LOW_POWER（连续九轮静默稳定，仍须盯门一/门二任一 EDGE）。
2. 门一 flagged_hit_rate 是否回稳 ~0.30 基线区间（本轮 0.831 为越过基线的异常高值，但 excess 远未达 MDE；若持续 >0.80 需查 raw 重复行 last-wins 口径）。
3. 门二 ew p_perm 0.6642 / regret 0.5107 是否向 0.05 收敛（当前均远高，无信号）。

---
基线快照：`logs/oc_apply_cheap/oc_apply_report_prev_1024.json`（= 10-23 结果，供跨轮比对）
