# PL5 日循环复检报告 — 2026-11-05 06:20（目标期号 2026295）

> 复检对象：2026-11-04 22:45 审计门放行、23:11:35 启动、11-05 01:20:44 finalize 的日循环轮
> 结论：🟢 **通过** —— 26/26 全绿、产出齐全、审计 GATE_PASS、0 崩溃、**零缺陷零代码改动**；
> 必查 10 项全核对（①③⑥⑦⑧⑨⑩ 过，② 已入库，④ O-129 关闭，⑤ pvoted 回升不立项）；
> 1 项延续登记：**ΣP 越上界未回落且扩散**（改号 O-132，见 §观察项编号说明）。

## 1. 前置与漂移

| 项 | 结果 |
|---|---|
| 分支 / remote | fix/dtz-stage1-nonhotpath / 空（未 push）✓ |
| git log -3 | `6bd2ce6`(归档时间戳修正) / `d1478b0`(docs) / `3f97398`(F821 门控收尾) |
| drift 探针 | **exit 0**（生产路径 .py 与 HEAD 一致；31 个改动文件全为 models/config JSON=B 类） |
| 必查② | analyze_and_send.py 修复**已入库**（`3e10e2e` datetime NameError + `4f02377` F821→P0）✓ |

## 2. 主链终态

| 项 | 结果 |
|---|---|
| 窗口 | 23:11:35 → 01:20:44，wall **7749s**（带内第 8 轮，7500–9000s） |
| tasks | **26/26 completed**、workflow_status=completed、retry 全 0 |
| INNER-FAILED / DEGRADED | **0 / 0** |
| 说明 | 日志文件头 02:04–02:08 的 5 条 `finalize failed 19/26` 属**昨日已闭环事故轮**（send_report NameError），非本轮 |

## 3. 产出齐全性

| 项 | 结果 |
|---|---|
| prediction_archive 2026295 | ✓ 5 位置齐全；top_k ≡ argsort(-fused)[:8] **5/5**；归档比对 maxdiff **全 0** |
| ΣP（8 号概率和） | wan **0.8745 越上界**｜bai **0.8790 越上界**｜qian 0.8606｜shi 0.8509｜ge 0.8438（带 0.81–0.87） |
| 邮件三证 | email_2026295.html ✓（53KB, 01:20）；system.log「✓ 邮件发送成功」=1；lock status=sent/period=2026295 |
| 邮件结构 | 覆盖保证说明 1；section 5/5；div 307/307；footer **无 datetime/None/未插值残留**（必查⑦全链成功） |
| 契约 | enhanced_predictor_v10.pkl feature_cols = **171** ✓ |
| fusion_trace | 80 行 = 16 期 ×5，末 6 行含 2026295 ✓；raw_scores 50/50 含 calib |
| model layer | PENDING 无异常；ΣP min/max（0.8438/0.879）被工具独立复认 |

## 4. 数据与统计（统计纪律口径）

| 项 | 结果 |
|---|---|
| 期号配对 | 末行 2026294 / 目标 2026295，差 1 ✓ |
| continuity | exit 1 常态；断号恒 5 期 [190,202,203,224,233] **未增加**、落后=无 ✓ |
| 哨兵 | n_period=**71**、σ̂=0.008504、主臂 LLR(H1=.105)=**−11.812** NO_INFORMATION、BF01≈20.4、触界 3、exit 0 |
| Top-8 fused | **71期/355观测 = 0.7606**（z=**−1.858** 未越±1.96）、平均名次 **5.5408**（期望 5.5） |
| pvoted（必查⑤） | **p_fwer=0.0636 回升出界**（前 2 轮 0.0489/0.04755 连续<0.05 断链）；mde80=0.0160、periods_needed=217；verdict=未达门 → **维持不立项**，只读继续 |
| O-35（必查⑨） | 本轮 margin(8/9) 最薄 **bai 4.700e-04**（上轮最薄 ge 4.70e-04，同值换位）；max\|Δp\| **全 0**（双推理逐位一致）；C5 期对照 ge 4.70e-04 |
| 真特征工程 | 1444.3s = **18.6%**（稳态带 17–19%） |
| dq | severity=ok、reasons=[]、exit 0 |

## 5. 自愈层与审计门

| 项 | 结果 |
|---|---|
| guard/keepalive | 唯一且新鲜（3824/3552）；selfheal exit 0 |
| restart_cap（必查⑥） | **23:01 翻转生效**：restart_day=2026-11-04、count=**1/6**（仅 23:11:34 首轮拉起）；corrupt 0 |
| 首轮拉起链 | 23:06:22 defer（审计锁 pid=3596，age 869s，字段全）→ 23:10:55 审计 finished → 23:11:34 restart #1 → 一次成功 |
| 计划任务 | **7/7**：DailyCycle Disabled(267011 预期)、其余 6 项 Result=0 ✓ |
| 审计门 | exit.json finished/**0** @23:10:55；md **GATE_PASS**；mtime 23:10 早于启动 23:11:35 ✓ |
| daily_check | 过程监控 pass、KL/PSI 五位置全 ok、数据面体检 severity=ok rows=7768 gaps=0、Git 节 ✓ |
| edge gate | INSUFFICIENT_DATA（影子语料 1/30 积累期，非缺陷）；mechanism_events **无 confirmed 事件**（4 处均为 schema 文档串） |

## 6. 错误扫描

| 口径 | 结果 |
|---|---|
| 本轮 banner 切片（行 1082–末） | Traceback **0**、ERROR/CRITICAL **0**、WARNING 17（COPULA-RAMP 5 + FUSION 5 + PyTorch 导入 1 + 实验 retired 1 + O-15 thin margin 等，全为已知设计态留痕） |
| 探针窗 22:20–07:05 | INNER 0/0；无新增异常家族 |

## 7. 观察项核对（必查 10 项）

| # | 项 | 结果 |
|---|---|---|
| ① | ΣP 越上界 | ⚠️ **未回落且扩散**：wan 0.8955→0.8745（回落 0.021 但仍越 0.0045）+ **bai 0.8790 新越界**；连续 2 轮越上界；根因候选仍指 _swb_blend（本轮日志 swb_wan_bias 推荐 over_digits=[2,4]）。判据重定稿须单独立项，本轮只登记 → **改号 O-132 延续** |
| ② | analyze_and_send.py 入库 | ✓ 已入库（3e10e2e），drift exit 0 |
| ③ | 6 sweep + 任务22 + excluded_self | ✓ 6 sweep 全 SUCCESS；【任务22】+ [LAO] 1 行无乱码 + history +1（ts=2026-11-05T01:20:43 本轮窗口）；cycle_invariants 检查时刻 detail `excluded_self=observability_center_sweep, other_pending=[]` **恢复** |
| ④ | O-129 | ✓ **未再现 3/3 → 关闭**（本轮持锁来源=审计门自身 pid 3596、有 exit 产物、一次拉起成功，与 O-129「持锁来源未定+无产物」模式不同） |
| ⑤ | pvoted | p_fwer=0.0636 回升出界（连续<0.05 断链 2 轮后），n<100，不立项，继续只读 |
| ⑥ | cap 翻转 + 7 任务 | ✓ 1/6、7/7 |
| ⑦ | 修复后首个完整周期 | ✓ send_report 全链成功（SUCCESS + 邮件三证 + footer 无残留） |
| ⑧ | test_o59 六锁 | ✓ **6 passed** |
| ⑨ | O-35 | ✓ 最薄 bai 4.70e-04、max\|Δp\|=0、Top-8 fused 0.7606 z=−1.858 |
| ⑩ | A 类 commit | ✓ `cc0589b`（仅 models/ 4 JSON：best_feature_config/best_hyperparams/data_version/strategy_combo_weights），未 push |

### 观察项编号说明
MEMORY.md §0 为编号真源：**O-131 = F821 事故（已闭环，4f02377 入库）**。11-04 复检曾把「ΣP 越上界」也记作 O-131，系撞号。本报告起 ΣP 越上界改记 **O-132**（当前计数：连续 2 轮越上界；≥3 轮且有只读影子证明才升真缺陷；判据类改动须单独立项）。

## 8. 修复动作

**无** —— 本轮零缺陷、零代码改动、零回滚。全量回归 `pytest tests/unit` 见 §10。

## 9. 已登记未做（禁当新缺陷）

O-128c PARKED_FOR_REPLAY 收敛、O-126d 逐位 None、ai_instruction_ledger 三件套、guard 对确定性错误烧满配额、提交前 ruff 守门缺口（F821 本可拦 9c1ac7e，3f97398 已收口）、O-132 判据重定稿。

## 10. 收尾验证

- 全量回归：`pytest tests/unit` → **2502 passed / 3 skipped / exit 0**（440s，--basetemp=%TEMP%）
- A 类入库：cc0589b（唯一 commit，未 push）
- 环境无污染：pytest --basetemp 指向 %TEMP%；logs/ 零写入

---
*复检执行：WorkBuddy 自动化（63f247f2）；证据均来自本机实测命令输出。*
