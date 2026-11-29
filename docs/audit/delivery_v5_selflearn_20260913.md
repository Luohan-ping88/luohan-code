# 智能自学习子系统 — 产出-消费可达性修复 交付报告

- **日期**: 2026-09-14（实现 2026-09-13 17:30 ~ 09-14 08:35，限流中断后恢复完成）
- **对应规格**: 《智能自学习子系统 — 产出-消费可达性深查与优化方案报告》v1.0（2026-09-13）P-1~P-7
- **执行模式**: 主理人编排 + 双工程师并行实现（文件分区不重叠）+ lead 独立复核（trust-but-verify）
- **生效时间**: 今晚 22:00 新进程加载 bytecode 自动生效（跑的是工作树，无需重启）

---

## 1. 交付总览（8 项全部落地）

| 项 | 内容 | 落点 | 状态 |
|---|---|---|---|
| P-2 | 方向卡连续 ≥3 期全 BELOW_GATE 时，推理侧回退放行 K1/K2/K3 各 1 张兜底卡（保留 BELOW_GATE 裁决、不伪造 EDGE、过期卡 fail-closed 剔除、K5 训练路径不受影响），计数持久化 `logs/direction_card_gate_stats.json` | `src/core/self_learn_guidance/guidance_bridge.py` :66-68/:111-182/:185/:259-283 | ✅ |
| P-3 | 经验回放 by_model 门控基线由 5-of-5 复合天花板 ≈0.99968（boost 需 n≥12002 不可达 / degrade 上界任一 miss 即过触发）改为**单位置 0.80**，boost/degrade 统一**下界判定**（lo≥baseline→boost / lo<baseline→degrade），n≈200 双向可达 | `src/core/learning/experience_replay.py` :504-505/:536-565 | ✅ |
| P-4 | 6 个观察类（changepoint_insight/polarization_state/direction_arbiter/regime_exploiter/local_state_kinetics/short_window_break）只追加写 `logs/self_learning_observations.jsonl`，**单一咽喉点过滤绝不入 pending apply 队列**；方向卡旁路与报告渲染行为不变 | `src/core/self_learning.py` :200/:3295/:3329-3337 | ✅ |
| P-5 | 融合策略默认**仅影子**：`fusion_action.promote_to_production` 缺省/缺失/损坏一律 False；False 时剥离策略文件中的提权标记（防走私），绝不写生产融合权重 | `src/core/fusion/window_winners_fusion.py` :44-64/:155-178/:328-353 | ✅ |
| P-6a | A/B 实验生命周期：`TTL_DAYS=21`，evaluate() 超龄经既有 `_write_exp_status` 自动转 paused（`auto_paused: TTL exceeded`），杜绝"永久 running" | `scripts/phase2_ab_gate.py` :52/:91-100/:215-243 | ✅ |
| P-6b | 调度器每周期 best-effort 自动 evaluate（防御性 import + 双重 try/except 吞错，绝不抛进日循环） | `src/app/auto_scheduler_v8.py` :2602-2625/:2786-2790（仅新增） | ✅ |
| P-6c | SUG 写盘门控：apply_suggestion 写盘前直读 `logs/phase2_ab_experiment.json`（零 import 耦合），status∈{running,paused} → feature/fusion/param 类建议不落盘、保留 pending、记 deferred_reason 留痕 | `src/core/self_learning.py` :215/:3510/:3641-3663 | ✅ |
| P-7 | 参数写盘后用**全新 ModelConfig() 从磁盘重读**校验（缓存单例读不到落盘值），未固化 → 追加 `ALERT_PARAM_NOT_PERSISTED` 到 param_changes.jsonl，只告警不重试 | `src/core/self_learning.py` :3532/:3940/:3962 | ✅ |
| P-1 | 根因回归测试：锁定当前契约（platform_bus 段缺失/False → gating False → tuner 把累计 120 重置回 100）+ xfail(strict=False) 标注修复后期望。**行为变更（启用 research_lock）DEFERRED 待用户拍板** | `tests/test_param_accumulation.py`（新建） | ✅ 测试落地 / ⏸ 启用待拍板 |

## 2. 改动文件清单（6 改 + 5 测试）

| 文件 | 改动 |
|---|---|
| `src/core/learning/experience_replay.py` | P-3 基线+判定逻辑 + 6 处文案修正（docstring 反向表述、flag 感知 reason、ledger scope 等） |
| `scripts/phase2_ab_gate.py` | TTL_DAYS=21 + 超龄 auto-pause |
| `src/app/auto_scheduler_v8.py` | 仅新增 `_phase2_ab_autoeval` 钩子（未动既有逻辑、未加 mc.save、未启 research_lock） |
| `src/core/self_learning.py` | P-4/P-7/P-6c |
| `src/core/self_learn_guidance/guidance_bridge.py` | P-2（⚠️ 报告原文路径 `src/core/guidance_bridge.py` 有误，实际在 `self_learn_guidance/` 子目录） |
| `src/core/fusion/window_winners_fusion.py` | P-5 |
| `tests/test_selflearn_reachability_fixes.py` | 新建 11 用例（P-2×5 / P-4×3 / P-5×3） |
| `tests/test_experience_replay_boost.py` | 新建 8 用例（boost/degrade 可达性矩阵） |
| `tests/test_phase2_ab_ttl.py` | 新建 5 用例（超龄转 paused/边界/常量护栏） |
| `tests/test_param_accumulation.py` | 新建 6 用例（P-1 根因锁定 + xfail + 白名单护栏） |
| `tests/test_experience_replay_baseline.py` | 重写 9 用例（旧文件锁定已废弃契约，不改则套件永久红；lead 裁决接受） |

## 3. Lead 独立复核记录（全部重测，非采信自报）

| 验证项 | 结果 |
|---|---|
| pytest：P-2/P-4/P-5/P-7 批（11 新 + 5 回归文件） | **42 passed** RC=0 |
| pytest：P-3/P-6/P-1 批（4 文件） | **27 passed + 1 xfailed** RC=0（xfail=P-1 DEFERRED 追踪项，符合预期） |
| 铁律护栏回归 | `sg09_segment3_short_circuit_intact` / `sg09_feature_contract_locked` / `sg09_no_pkl_mutation` / `sg09_guidance_modules_readonly` 全过——受保护不变量未触碰 |
| py_compile（全部改动文件） | 零错误 |
| ruff 单文件（7 文件） | 全部 All checks passed |
| **全量 CI 门 `ruff check src scripts`** | **RC=0** |
| 实现标记 grep | 13 个标记全部落位（_GATE_STATS_PATH/_ALL_REJECT_STREAK/OBSERVATION_CATEGORIES/is_promotion_enabled/TTL_DAYS/_phase2_ab_autoeval/_BY_MODEL_P=0.80 等） |
| 文案残留反向 grep | "恒判定"/"下游不得据此"/"已完全不参与任何判定"/错位 ≈0.99968 **全部清零** |

**trust-but-verify 实际抓获的问题**（均已修复）：
1. 子代理报告声称"merit_ledger 审计声明 :441-458 已重写"→ 盘上未动（编辑静默丢失）；docstring 甚至残留与现行实现**完全相反**的旧表述。→ 派 6 处纯文本微修，本轮每处修改后 Read+Grep 落盘核验，最终反向 grep 清零。
2. 任务书合成数值失实：n=200/rate=0.85 的 Wilson 下界 ≈0.7939 < 0.80，boost 实际不触发 → 工程师自行改用 0.88/500 口径，测试内 lo/hi 由 `er._wilson` 现算。

## 4. 报告原文（v1.0）失实修正汇总（5 处）

1. `fusion_policy.json` 实际存在（2026-08-25T19:09:06 写入，choice=blend，SUG-473B01F9），非"永不写出"；
2. "09-13 04:17 写 blend" 时间戳失实（实为 08-25）；
3. "三日同值" 实为 **7 个独立日**（09-06→09-12，self_learning_param_changes.jsonl）；
4. `guidance_bridge.py` 实际路径为 `src/core/self_learn_guidance/guidance_bridge.py`；
5. `_run_window_winners_fusion_shadow` 实际位于 `src/app/auto_scheduler_v8.py:2311`（非 window_winners_fusion.py 内）。

## 5. 需用户知晓 / 拍板

| # | 事项 | 说明 |
|---|---|---|
| 1 | **P-1 启用 research_lock（待拍板）** | 根因已锁（`platform_bus` 段不存在→恒 False→tuner 每轮覆盖累计参数）。启用需在 `config/model_config.yaml` 加 `platform_bus.research_lock_enabled: true` + auto_scheduler_v8 补 `mc.save()`。当前仅回归测试锁定契约，生产行为未变。**默认建议：暂不启用**，观察一轮 |
| 2 | **全划分 degrade 设计特性** | lo≥0.80→boost / lo<0.80→degrade 无中性带：i.i.d. 下恰好基线表现的模型（n=200, p=0.80, lo≈0.74）每周期稳定 −0.02。如需缓冲可加迟滞带（一行改动），当前按报告规格执行 |
| 3 | **A/B 实验今晚将自动暂停** | 实验 08-24 起卡 running，今晚 22:00 autoeval 判 26 天 > TTL 21 天 → auto-paused。paused 期间 SUG 写盘持续 deferred（留痕非静默），直到 promote 成 completed 或人工清理/重新 register |
| 4 | **git 提交未做** | 全部改动在工作树未提交（铁律：禁 `git add -A`，hunk 级提交推迟至非启动窗）。今晚加载的是工作树内容，生效不受影响，但**无回滚点**——建议尽快安排 hunk 级提交 |

## 6. 遗留与下一步

- Task-01 git hunk 级提交（unborn 分支 + 808 暂存）仍推迟至非启动窗；
- Task-05 全量 605 套件（OOM 风险）推迟空闲窗，本轮 69+1 新增/回归测试已独立验证；
- P-8（报告原文未给出可执行细则）未实施；
- 今晚 21:55 审计门照常持锁体检 → 22:00 主链加载本批改动。
