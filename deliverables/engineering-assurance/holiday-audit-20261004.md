# PL5 休市期优化升级项深度审计报告（2026-10-04，22:00 重启前）

审计范围：2026-09-30 22:00 ~ 2026-10-04 冻结前的全部优化升级（git 21 个提交）。
方法：4 个只读 Explore 子代理分域深挖 + 主线程对 HIGH 项抽样复核（均带 file:line 真实证据）。**本轮冻结期，未改任何 .py。**

## 总体结论

休市期优化**方向正确、非破坏、诚实报告纪律到位**——均围绕「可观测性 / 评测纪律 / 算法防御」而非硬堆拟合。但发现 **3 项 HIGH + 6 项 MED** 问题，集中在两类：**O-32 日志迁移不完整**（非主链 INFO 静默丢弃）+ **自学习链路数学上近似空转**（enabled=false / 双熔断 / deadzone 空转）。

**今晚 22:00 重启安全性判定：安全放行。** 理由：
- orientation_head 默认 `enabled=false` + `apply_weight<=0` 双熔断 → 生产预测路径无任何影响；
- regret 权重 `apply=true` 但 i.i.d. 下 regret≈0 触发 deadzone 常态化跳过 → 权重恒驻 anchor，预测等同冻结前；
- walkforward / HPO / selection_bias 均为**评测期**逻辑，不进生产 predict 路径；
- O-32 遗漏仅损 telemetry，不改数值输出。
即：今晚产出与 09-30 前行为基本一致，无回归风险。**3 项 HIGH 建议登记为解冻后队列，不影响开奖。**

---

## 一、O-32 日志命名空间迁移（A-01~A-05）

| ID | 类别 | 严重度 | 位置 | 问题 | 证据 |
|---|---|---|---|---|---|
| F1 | 适应性/逻辑 | **HIGH** | `src/core/self_learn_guidance/*.py`（9 文件，如 admission_gate.py:38 / guidance_bridge.py:50 / noninferiority_gate.py:69 / process_governance.py:43） | 全族用 `logging.getLogger("self_learn_guidance.*")`（无 PL5 前缀），非 PL5 子树 → 经 root WARNING handler，INFO **永不落 system.log**。O-32 主链迁移完成，但**漏掉整个 self_learn_guidance 子包** | grep 确认 9 文件全为非 PL5 名 |
| F6 | 逻辑 | **HIGH** | `tests/unit/test_o37_logger_namespace.py:29,24` | 回归锁正则 `_PLAIN/_FN` 仅匹配 `getLogger("PL5.x")` 与 `get_logger("x")` 字面量；对 `logging.getLogger("非PL5名")` 与 `getLogger(__name__)` **完全盲区** → 对 O-32 原始「__name__ 不在 PL5」问题假绿 | 复现脚本判 0 violation，但 F1/F2/F3 均漏检 |
| F2 | 逻辑 | MED | `monitor/pl5_guard.py:69/97`、`cycle_sentinel.py:87`、`pl5_proc_utils.py:21` | 自愈层部分仍裸名/`getLogger(__name__)`（pl5_guard 另有独立 log，影响小） | grep |
| F3 | 逻辑 | MED | `scripts/phase2_ab_gate.py:44`、`recency_ab_gate.py:44`、`deploy/process_watchdog.py:44("PL5_Watchdog")` | 脚本层部分仍非 PL5 子树名 → INFO 丢弃 | grep |
| F4 | 逻辑 | OK | `experience_replay.py:396`、`pl5_guard.py:69` | B-02 AST 控制流零变更成立（插入 warning 后原 continue/return/None 保留） | 抽样 |
| F7 | 质量 | LOW | `config.py:139/313/335/442`、`rl/__init__.py:19,39` | 同模块重复 logger 定义（无害） | grep |
| F8 | 质量 | LOW | `config_v8.py:72`、`data/config.py:43`、`features/config.py:50` | `setup_logging(name)` 用变量名建 logger 并自挂 console，`name` 非 PL5 则 INFO 不入 system.log | grep |

**判定**：主链「INFO 全落盘」目标**未全面达成**，非主链（self_learn_guidance / monitor / scripts 部分）仍有 INFO 静默丢弃；回归测试因正则盲区呈假绿。

---

## 二、自学习算法（regret 阻尼 + orientation_head / Δ-head）

| ID | 类别 | 严重度 | 位置 | 问题 | 证据 |
|---|---|---|---|---|---|
| S1 | 算法设计 | **HIGH** | `orientation_head.py:47-56,109,600-617` | apply 源码自陈「零假设 Δ=0.00530 vs 注入+10% 信号 Δ=0.00537 不可区分，修正≈0.05% << margin 0.7% → 近似恒等」；`enabled:False`(:109) + `get_apply_weight` 默认 `0.0`(:610) **双熔断** → 通道贯通但常态不生效 | 源码自证 |
| S2 | 逻辑/适应性 | **HIGH** | `online_regret_weights.py:135,139` | `DECISION_FLOOR_DEFAULT=1e-4` 按全局死区，但**未逐位校准 margin**（实测曾低至 8e-6）。当某位置 margin∈(8e-6,1e-4)，Δw 仍会翻转 Top-8，门却判「无效应」→ **漏写真实更新（静默误跳）** | 常数与注释；margin 值见记忆 O-35 |
| S3 | 适应性 | **HIGH** | `online_regret_weights.py:101-108,298-308`；`orientation_head.py:503` | regret 真写盘但 i.i.d. 下各模型 rate≈0.80→regret≈0→Δw≈0→`W-DEADZONE` 常态化跳过（近乎空转）；orientation_head `enabled=false` 下 `run_shadow` 直接 return None 连 state 不更新 | 源码 |
| S4 | 算法 | LOW | `online_regret_weights.py:119-124,270-272` | `shrink=0.30` 为 187 期影子回放 λ=0.3 经验拐点（震荡 −80.9%），无理论最优证明；数学上保证 `new_w=w/sum` 归一、收敛到 anchor | 注释 |
| S5 | 算法 | OK | `online_regret_weights.py:74-98` | `_round_normalized` 最大余数法已修 round(6) 破坏 sum=1（commit 3a002cb） | 源码 |
| S6 | 适应性 | MED | `noninferiority_gate.py:82-84`、`merit_quality.py:7-11` | merit 刀锋 n=16 lo=0.8064 / by_model 0.80 地板：i.i.d. 下真效应≡0 → merit ledger 25/25 `proxy=true` 零判别力 → 门只产假阳；靠 `discriminative` 守卫(:178-186) fail-closed 兜底不消费 | 源码 |

**判定**：自学习链路是「**接线了但数学上近似空转**」的观测/占位型——有真实落盘与代码接线，但在 i.i.d. 零假设参照下不产生可观测效应；反转条件均为人工给出方向性证据后的重标定（与 PARADIGM 一致）。非缺陷，但须如实标注为「未激活」而非「已生效」。

---

## 三、评测纪律 D-01（选择偏差 / HPO / FDR / 置换）

| ID | 类别 | 严重度 | 位置 | 问题 | 证据 |
|---|---|---|---|---|---|
| E1 | 算法设计 | **MED-HIGH** | `walkforward_evaluator.py:62-63,127-156,191` | 重叠窗口（window=300, step=1）下 hits 非独立，二项检验 `binomial_two_sided_p` 把相关伯努利当 i.i.d.→显著率膨胀；**仅 FDR-BH，缺置换双门**；**未声明 MDE 不可检出区** | grep 仅 binomial+FDR，无 permutation |
| E2 | 逻辑/适应性 | MED | `hyperparam_tuner.py:392,398` | `if cv >= 0.12: 按准确率选择` —— 0.12 阈值**未按 se×E[max of M] 标定**；一旦越阈即切「准确率优先」= 恢复赢家诅咒选择偏差（注释自认风险再激活） | 源码 |
| E3 | 算法设计 | OK | `scripts/selection_bias.py:44,13,93` | `E[MAX_NORMAL[6]]=1.2672`、偏差 `se×1.2672≈4.14pp` 正确；用 max 零分布（未当普通均值）；零分布先验已冻结 | 计算复核 |
| E4 | 算法设计 | OK | `noninferiority_gate.py:40-41` | `NON_INFERIOR_PASS ≠ EDGE_DETECTED`，禁提权/锐化；族内 Bonferroni | 源码 |
| E5 | 逻辑 | OK | 全仓 grep | 无把 i.i.d. 当否决判据/反向利用选择偏差的硬堆拟合分支 | grep |

**判定**：D-01 **基本落实**诚实报告纪律；selection_bias / noninferiority_gate 统计正确，HPO 已拆除棘轮且无「攒 N 等过门」逻辑。未闭环 2 处（E1/E2）属方法学未闭合，非现行反模式。

---

## 四、治理接线 / O-37 锁 / C-01 / 质量扫雷

| ID | 类别 | 严重度 | 位置 | 问题 | 证据 |
|---|---|---|---|---|---|
| G1 | 逻辑 | MED | `test_o37_logger_namespace.py:29,24,32-47` | 结构性扫描 `_SCAN_ROOTS=("src","monitor","scripts")` 写死三目录；`_FN` 正则是给的 4 个函数名；新增顶层目录/新型封装不被扫 → 漂移可漏检。豁免 `test_exemptions_are_live` 为**存在级**非语义级 | 源码 |
| G2 | 适应性 | MED | `src/research/review_to_research_bridge.py:71,109,143`、`src/ai/security.py:991,2100`、`src/ai/tools/pl5.py:117,139`、`src/ai/memory/long_term_memory.py:92,108,136,145` | B-01/B-02 静默 except 加固**仍有 4+ 处裸吞兜底**（research/ai 下）未加固、无 logger | grep |
| G3 | 集成 | OK | `auto_scheduler_v8.py:5471-5494`、orientation_head.py:503,735 | 三硬约束满足：`is_enabled()` 前置门 + `get_apply_weight()>0` 双门；fail-open（apply 异常→prediction 原样）；enabled=false 真走 shadow 不 apply | 源码 |
| G4 | 集成 | OK | 提交 7258b6c | C-01 超长函数拆分**确认未落地**（仅出方案，未引入新超大模块） | git show --stat |
| G5 | 质量 | OK | src/core 全仓 grep | 无裸 `except:`、无裸 eval/exec/globals、无 `assert(` 比较、except 块内无 print；质量门未被绕过 | grep |

---

## 五、解冻后建议队列（按优先级）

1. **P0（HIGH）** 补 O-32 遗漏：`self_learn_guidance` 9 文件 + monitor/scripts 裸名 → 统一 `get_logger("PL5....")`；同步扩 `test_o37` 正则盲区（覆盖 `getLogger(__name__)` 与非 PL5 名）。
2. **P0（HIGH）** 校准 regret 决策影响门死区：用逐位实测 margin（曾 8e-6）替代全局 1e-4，或加「margin 实测门禁」防漏写；并明确 orientation_head 状态为「未激活/占位」写入运行报告，避免误读为已生效。
3. **P1（MED-HIGH）** walkforward 加置换双门 + FPC/重叠窗口相关性修正 + MDE 不可检出区声明；HPO 0.12 阈值按 se×E[max of M] 重标定或改守卫。
4. **P1（MED）** 清偿 research/ai 下裸吞兜底（G2）；O-37 扫描目录/豁免语义级加固（G1）。
5. **P2** merit/by_model 0.80 刀锋语义别处争议、shrink=0.30 理论依据补证（文档化即可）。

## 六、今晚 22:00 放行检查单（已在上一轮冻结核验完成）

- 门锁 blocked=true / valid_until=2026-10-04T22:00:00 ✅
- 无 pipeline 残留；guard 4512 / keepalive 9508 在位 ✅
- draw_calendar 含 10/01~10/04 休市；数据末尾 2026263 → 目标 2026264 ✅
- pre_deploy_smoke exit=0；全量 pytest 1324 passed（O-8 哨兵 7 项已处置，data_version.json 已恢复 HEAD）✅
- **本轮未改任何 .py**，工作树 0 残留
