# PL5 日循环复检报告 — 2026-11-03 06:20（目标期号 2026293）

**结论：🟢 通过** —— 主链 26/26 全绿、产出齐全、审计 GATE_PASS、0 崩溃；**无缺陷需修复**；
全部观察项 ①–⑩ 复验通过，1 项统计登记（pvoted p_fwer 首过 0.05 但 n=75<100，不立项）。

## 1. 前置自检（§0）
- 分支 `fix/dtz-stage1-nonhotpath`，remote 空（未 push）✓；log -3：`d2f5d0e` / `22b1124` / `aba501f`。
- drift exit **0**（生产路径 .py 0；已跟踪改动仅 `scripts/benchmark/decision_latency.py`，**已进入生产=否**）。
- 并行会话无冲突写入；本轮日志 `logs/daily_cycle_run_PROD_20261102.log` 含 2 轮，取最后 banner。

## 2. 主链终态（§1）
| 项 | 读数 | 判定 |
|---|---|---|
| banner ↔ start_time | 23:11:10 ↔ 23:11:11（<120s） | ✓ |
| tasks | 26/26 completed，workflow_status=completed | ✓ |
| finalize | pending_or_failed=[] | ✓ |
| 四段式 | 26 / 主链执行 26 / 槽位超时 0 / 失败 0 / 依赖阻断 0 | ✓ |
| INNER-FAILED / INNER-DEGRADED | 0 / 0；retries 全 0 | ✓ |
| wall | 7851s（带内 7500–9000 第 7 轮） | ✓ |
| scheduler_v8_status | success 26/26，failed/timeout/blocked 全空 | ✓ |

## 3. 产出齐全性（§2）
| 项 | 读数 | 判定 |
|---|---|---|
| prediction_archive[2026293] | 5 位置齐，analysis_data 常态 | ✓ |
| ΣP | 0.8126–0.8160（带内贴下沿） | ✓ |
| top_k ≡ argsort | 5/5；maxdiff=0（venv 复算） | ✓ |
| 邮件 HTML | email_2026293.html 61958B；覆盖保证×1；section 5/5；div 382/382 | ✓ |
| 邮件双证据 | 「邮件发送成功」×4 且 email_send_lock status=sent period=2026293 | ✓ |
| 契约 | enhanced_predictor_v10.pkl feature_cols=171 | ✓ |
| model layer | verdict=OK、pending_validation=false | ✓ |
| fusion_trace | 2026293 恰 5 行；mix_weights 和=0.9（设计态） | ✓ |
| raw_model_scores | 01:19 更新，末行 period=2026293 | ✓ |
| 台账连续性 | 2026070–2026293 共 219 条；断号恒 5 期未增、落后=无 | ✓ |
| 配对串 | 末行开奖 2026292 → 目标 2026293，差恰 1 | ✓ |

## 4. 数据新鲜度 / 哨兵 / 统计（§3、§8-⑥⑦⑧）
| 项 | 读数 | 判定 |
|---|---|---|
| 信息哨兵（O-116 口径，只报主臂） | n=69 σ̂=0.008569 **主臂 H1=0.105 LLR=−10.723** NO_INFORMATION、BF01≈19.5、exit 0 | ✓ |
| 任务22 四项 | 【任务22】+ [LAO] 无乱码（A=5 B=27 M=2）/ exit 0 / history 17 行 / ts=01:22:00 本轮窗口；landable_any=False（期望态） | ✓ |
| dq gate | exit 0；logs/data_quality.json severity=ok reasons=[] | ✓ |
| edge_promote | INSUFFICIENT_DATA（1/30 条影子语料，设计态）；mechanism_events 2 条全 suspected | ✓ |
| Top-8（自算 n=218 期/345 观测） | 0.7594（262/345）**z=−1.884** 未越 ±1.96；Brier 0.903497；LogLoss 2.321039 | ✓ |
| O-35 margin | 本轮最薄 ge 3.10e-04；**shi margin(8/9)=1.14e-03 ≥ 1e-5**；双推理 max|Δp| 全 0 | ✓ |
| 成本 | 真特征工程 1464.5s = 18.7%（缓存稳态带内） | ✓ |
| A 类 commit | 「无变化」，无新增入库 | ✓ |

## 5. 错误扫描（§4）
| 口径 | 结果 |
|---|---|
| ① 本轮段（23:11:10 起） | ERROR 0 / Traceback 0 / WARNING 19（常态带） |
| ② 探针窗 22:20–07:05 | INNER 0/0；COPULA-RAMP 留痕（O-23 设计态）；O-35 S-SWITCH 67 正常；exit 0 |

## 6. 自愈层 / 审计门（§5、§6）
| 项 | 读数 | 判定 |
|---|---|---|
| guard / keepalive | pid 3824 / 3552 唯一且新鲜；selfheal exit 0 | ✓ |
| restart_cap | 1/6（day=2026-11-02，last 23:11:10） | ✓ |
| 计划任务 | 7 项全在；DailyCycle Disabled（267011 预期）；其余 Result=0 | ✓ |
| 审计门 | exit.json finished/exit_code=0 @23:10:25；GATE_PASS 放行 | ✓ |
| daily_check | `reports/daily/daily_check_2026-11-02.md` mtime 23:10（早于启动）；过程监控 pass、PSI 五位 ok、数据面 rows=7766 gaps=0、Git 节 warn 常态 | ✓ |
| cycle_invariants | 检查时刻 01:22:01 passed=true；workflow_terminal detail 含 excluded_self、other_pending=[] | ✓ |

## 7. 观察项 ①–⑩ 复验（§8）
| # | 项 | 本轮读数 | 判定 |
|---|---|---|---|
| ① | O-129 首轮静默截断+锁幽灵 | 一次启动 23:11:10 成功、exit.json 23:10:25 正常、cap 1/6 | **未再现**（1/3 轮） |
| ② | kg_attribution 新鲜 + 致用导出 | 23:12:32 导出 2 条（策略 0/超参 1/知识图谱致用 1） | ✓ 恢复 |
| ③ | research_sweep 消费 + KB | 就绪 2 条 → 四重门 0 通过；reconciled=False 仅当前期 1 条（其余 218 条 True） | ✓ |
| ④ | continuous_review 幂等 | 新增推理 1 / 数据变化 1 / 知识库 218 期（=217+1，新开奖 2026292 入库，自洽非重复） | ✓ |
| ⑤ | cycle_invariants | passed=true、excluded_self、other_pending=[] | ✓（O-125 修复维持） |
| ⑥ | 哨兵只报主臂 | LAO 行 SPRT=NO_INFORMATION(LLR −10.723) = 主臂（O-124 口径贯穿） | ✓ |
| ⑦ | O-35 shi margin | 1.14e-03，未跌破 1e-5 | ✓ |
| ⑧ | Top-8 z | −1.884 未越 −1.96 | ✓ |
| ⑨ | drift 口径 + cap + 任务数 | 生产 .py 0、cap 1/6、任务 7 项 | ✓ |
| ⑩ | A 类口径 + test_o59 | 仅 models/ JSON；test_o59 **6 passed** | ✓ |

## 8. 登记（不立项）
- **pvoted p_fwer=0.0489 首过 0.05**：但 n_periods=75 < 100 且无样本外复现 ⇒ 按判据不立专项；
  12 候选多重比较下压线值更可能为噪声（periods_needed=192，MDE80=0.0163）。继续只读观测。
- O-129 / O-128c / O-126d / ai_instruction_ledger 三件套：维持已登记未做状态。

## 9. 修复与提交（§7）
本轮**未修改任何生产 .py**，无备份、无 commit 需求（A 类产物无变化）。未 push。

## 10. 环境
系统 python（3.13）无 numpy/pandas——本轮数值/脚本校验全部经 venv（`venv/Scripts/python.exe`）执行；
PowerShell 查进程走独立工具（Bash 内联调用被安全策略拦截，非环境异常）。
