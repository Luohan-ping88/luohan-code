# PL5 日循环复检报告 · 2026-11-29

> 复检轮次：预测目标期号 **2026319**（数据末行 2026318）｜cycle_date 2026-11-28｜分支 `fix/dtz-stage1-nonhotpath`（remote 恒空）
> 复检时间：2026-11-29 06:20｜模式：全自动化收口（五维结论，所有检出项本轮形成终态）
> 主链窗口：2026-11-28 23:17:16 → 2026-11-29 01:26:56（wall 7781s / 带内）
> 报告路径：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-29.md`

## 总评

| 维度 | 结论 |
|---|---|
| ① 生产运行逻辑 §0–6 | 🟢 通过：29/29 全终态、审计一次 GATE_PASS（连续 18 轮）、产出齐全、0 崩溃、drift exit 0 |
| ② 代码质量 §7 | 🟢 通过：本轮 0 代码改动；裸 except 0、静默 pass 24、长函数 37（精确复现基线）；三件套全绿 |
| ③ 应用场景 §8 | 🟢 通过：10 位概率三处一致、i.i.d. 措辞锁在位、统计诚实口径无违规 |
| ④ 运算策略 §9 | 🟢 通过：契约 171、特征 21 组、权重唯一读点、成本真特征工程 18.6%（稳态带内）、6 模型触顶结论未反复重证 |
| ⑤ 技术态势升级 §10 | 🟢 通过：本轮周日无触发条件，模型状态画像已出，无升级候选落地 |

**一句话**：整轮健康通过。本轮复检自身 **0 生产 .py 改动 / 0 门限调整 / 0 新缺陷**；仅 A 类学习产物自动入库 `95e509f`（未 push）。所有 §12 观察项本轮均给出终态，无「待客户裁决」。

---

## 维度① 生产运行逻辑（§0–6）

### §0 前置自检
| 项 | 实测 |
|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath`（实测，非假设 master） |
| remote | 空（恒不 push） |
| git log -3 | `0276a9c`（11-28 复检报告）→ `d6b38c3`（A 类入库）→ `0e4740a`（docs 补记） |
| drift --launch "2026-11-28 23:17" | **REAL_EXIT=0**：42 已跟踪改动中生产 .py=0、未跟踪 2、diff +27834/−26205，「已进入生产：否」 |

> drift 退出码经写文件直取（`>out 2>&1; echo $?`），未经管道。未跟踪 2 项为 `deliverables/supervisory/supervisor_20261128.md`、`supervisor_20261129.md`（交付文档，非生产 .py）。

### §1 主链终态
| 项 | 实测 |
|---|---|
| workflow_state | `workflow_status=completed`，tasks dict **29/29 全 completed**，start 23:17:16.871552、end 01:26:56.432060 |
| finalize | `finalize_cycle: status=completed completed=29/29 pending_or_failed=[]`（日志 L187064） |
| 末段四段式 | ✓ SUCCESS 块齐，Z/W 未出现；[INNER-FAILED]=0 / [INNER-DEGRADED]=0（口径①计数） |
| banner × start_time | 单 banner，主链启动 23:17:15/16，与 workflow start_time 差 <2s（无多轮混淆） |
| cycle_invariants | `generated_at=2026-11-29T01:26:55.893020`，passed=True，failed=[]，**6/6**（workflow_terminal/scheduler_consistency/learning_contract_single_record/learning_contract_current_period/system_health_not_critical/no_active_critical_alert） |

### §2 产出齐全性
| 项 | 实测 |
|---|---|
| 预测归档 | `prediction_archive.json["2026319"]["predictions"]` 五位置齐全（wan/qian/bai/shi/ge） |
| top_k 一致性 | 5/5 精确（argsort(-fused_probs)[:8]） |
| 归档比对 | probabilities[i] vs round(fused_probs[top_k[i]],4) maxdiff=0（1.5e-4 硬门内） |
| ΣP（O-132） | wan 0.8328 / qian 0.8504 / bai 0.8681 / shi 0.8330 / **ge 0.8816（越上界）** → 1 位越 |
| 契约真源 | `enhanced_predictor_v10.pkl` 顶层 feature_cols **171** 列 |
| fusion_trace | +5 行（期号 int 型 2026319）；Σfused=1.0000、p_after_swb→p_final \|Δ\|=0（5/5） |
| 邮件 HTML | `data/archive/reports/email_2026319.html` 存在；覆盖保证说明 ×1；section 5:5、div 237:237；footer 无 datetime/None/{{ 残留 |
| 邮件双证据 | system.log「✓ 邮件发送成功」5 次 >0；`email_send_lock.json` period=2026319 status=sent |
| 模型层探针 | `_recheck_model_layer_state.py` exit 0，verdict=WARN 仅 O-132 展示判据（非缺陷） |

### §3 数据新鲜度与统计探针
| 项 | 实测 |
|---|---|
| 配对串 | 开奖末行 2026318 / 目标 2026319，差恰 1 |
| 连续性脚本 | exit 1（常态）；断号恒 5 期 [2026190,2026202,2026203,2026224,2026233] 未增加；落后=无 |
| 信息哨兵 | n=**95**、σ̂=0.008381、主臂 LLR(H1=.105)=**−15.626** NO_INFORMATION、BF01≈23.4、次级 pos=['ge'] 不告警；仅主臂结论，未做多重比较不宣称信号 |
| pvoted | n=**101**、n_candidates=12、best=fused_only、p_fwer=**0.18784**（<0.05 未达）、periods_needed=502 → 不立项 |
| data_quality_gate | exit 0（恒），severity/reasons 读 `logs/data_quality.json` |
| 任务22 | 日志含【任务22】L186930；[LAO] 采集 A=5(有效5) B=29（无乱码）；history +1（ts 2026-11-29T01:26:39 period=2026318，总 42 条） |
| A 类入库 | 见 §3.6：dry-run 4 候选 → apply `95e509f`（未 push） |

### §4 错误扫描（双口径不混）
| 口径 | 实测 |
|---|---|
| ①主链文件本轮窗（22:20–07:05 切轮） | Traceback=0 / CRITICAL=0 / ERROR=0 / INNER-FAILED=0 / INNER-DEGRADED=0；187065 行 strict UTF-8 全通过（GBK 未复现） |
| ②完整探针窗（`_recheck_systemlog_scan.py --since 22:20 --until 07:05`） | ERROR=0 / CRITICAL=0；WARNING 31 均为设计态留痕（agent_framework 可选依赖回退、C++ 核心未编译回退、TOPK-MARGIN×5、COPULA-RAMP×5、O35-MARGIN/SSWITCH 留痕） |
| 定性 | FUSION-ARB（`weight_arbiter.py:1356`）/COPULA-RAMP/TOPK-MARGIN/degenerate_shadow 均设计态，非缺陷；error_count=0 字段名 "error" 串非缺陷 |

### §5 自愈层
| 项 | 实测 |
|---|---|
| guard/keepalive 唯一性 | 精确匹配（以 pl5_guard.py/pl5_keepalive.py 结尾）：guard pid **7080** ×1 / keepalive pid **10124** ×1（无重复、无误计宿主 bash） |
| freshness | `_recheck_selfheal_freshness.py` exit 0，判定「新鲜」（两进程 11-24 16:11 启动，晚于 monitor/*.py 最新 11-26 08:53）；defer 尾部静默 64s 上界（阈值冻结，不引用作定量结论） |
| restart_cap | restart_day 2026-11-28、restart_count 1、跨零点未翻 |
| 计划任务 | 8 项全 Ready/RC0：PL5_DailyCycle(23:20)/DataQualityGate(06:25)/ObservabilityCenter/PreCycleAuditGate/PreLaunch_FreeMemory/ShapeReport(06:35)/WB_DataCycleSentinel/WB_WorkflowSnapshot |
| pipeline 进程 | 0（psutil cmdline 匹配 pl5_daily.py/auto_scheduler_v8，排除 --task/--wake-only/--status） |

### §6 审计门
| 项 | 实测 |
|---|---|
| pre_cycle_audit_exit.json | status=finished、exit_code=0、mode=real、updated 23:17:07 |
| results/pre_cycle_audit_20261128.md | **GATE_PASS**（连续 18 轮），41 PASS/0 FAIL，FAIL=0 WARN=1；mtime 23:17:03 **早于**主链启动 23:17:16 |
| daily_check 过程监控 | `process_status=normal`、数据审计违规=0、KL 五位置 ok、PSI 五位置全 ok（wan .0167/qian .0138/bai .0091/shi .0265/ge .0126）；数据面体检 severity=ok rows=7792 gaps=0 dup=0 |
| daily_check BUG 模式 | ❌ fail 扫描 341 文件发现 14 模式（连续 21 轮）——已按 §6 根因定量终态：12 静默 except 全旁路 + 2 globals 惰性导出 → 结构性债不改 |
| edge_promote_gate | exit 0，INSUFFICIENT_DATA（影子语料积累期，非缺陷，1/30 有效裁决） |
| mechanism_events.json | 2 事件，confirmed_count=0（全 suspected） |

---

## 维度② 代码质量（§7）

| 项 | 实测 | 趋势 |
|---|---|---|
| 本轮 .py 改动 | 生产 .py=0（drift 已证） | py_compile/ruff 增量核验 N/A |
| 静态扫描口径 | tokenize+AST 剥注释/docstring，src 341 文件 | 精确复现历史基线 |
| 裸 except | **0** | 持平（基线 0） |
| 静默 pass | **24** | 持平（基线 24，均旁路观测/缓存/留痕） |
| 静默 return None | 55 | 存量，非本轮新增 |
| >200 行函数 | **37**（Top5：analyze_and_send:545=1261L、enhanced_predictor:2730=1223L、:2929=781L、prediction:15=642L、self_learning:4631=565L） | 持平（基线 37，历史既有，不强制重构） |
| i.i.d. 措辞锁 | `test_iid_wording_source_lock.py` 在定向锁 66 passed 内通过，全库无「完美 i.i.d.」违规 | 在位 |
| 静态回归锁 | 禁用朴素 in src 匹配；O-126 语义断言、O-130 并列位互换判据在位 | 在位 |
| 测试隔离 | `test_production_write_isolation.py` 66 passed（干净窗口，O-8 硬失败 0） | 在位 |
| 真门禁 | CI/ruff 大文件门禁因 remote 空不执行；真门禁 22:45 审计 P0（本轮 GATE_PASS） | 无新增违规 |

**结论**：本轮 0 代码修复，代码质量指标与基线逐位一致，零回归；无新增吞异常入生产主路径。

---

## 维度③ 应用场景（§8）

| 项 | 实测 |
|---|---|
| 10 位概率三处一致 | 归档（fused_probs 每位 10）+ HTML + 邮件一致；每位置 8 号精准预测交付链完整 |
| HTML 覆盖保证说明 | ×1 存在；section/div 开闭相等；footer 无残留 |
| 客户口径 | 未出现「完美 i.i.d.」「i.i.d. 系统上应恒 normal」；Top-8≈0.80 作条件陈述（若 i.i.d. 成立），未当卖点/保证 |
| 统计诚实性 | 未用「命中 X/5」下结论；Top-8 报告含 p̂+期数+z+MDE；「未检出」有哨兵 NO_INFORMATION 阳性对照口径；O-35 margin 报告在位 |
| O-35 双推理 | C5 期 2026319 5/5 max\|Δp\|=0，最薄 wan margin=0（O-130 并列） |
| 告警通道 | 仅日循环邮件（step16）；wecom/dingtalk/feishu 可选但客户未确认，不擅装——只登记通道缺口事实 |
| 三分层测量 | 池化/短期切片形态/前向验证禁互替；形态层 `short_slice_shape_20261129.json` regime 全 W=S0_NO_SHAPE、self_control 牙口成立（切片级>>池化级）；跨窗用 S=TV·√W 口径 |

---

## 维度④ 运算策略（§9）

| 项 | 实测 |
|---|---|
| 融合权重唯一读点 | `_get_dynamic_weights` 唯一活读点；全等（≤1e-9）放行；矩阵级缓存未启用；本轮 Σfused=1.0000 |
| 特征契约 | 171 列真源=pkl 顶层 feature_cols；`feature_config_v9.json` 21 组（启用 20），`validate_feature_config.py` exit 0 错误0/警告0；新特征组默认关闭 |
| 策略三维度链 | model_weights / feature_selection(rfe,all) / ensemble_method(weighted_average,voting) 真进预测（strategy_combo_weights.json top3=rfe_features/voting_ensemble/copula_dominant） |
| H3 幂等 | `generate_unified_contract(idempotent_same_cycle=True)` 已接线（T04 免做） |
| 成本口径 | `cycle_cost_audit.py --log ... --json-out .tmp`：wall **7781s**；真特征工程 **1447.8s=18.6%**（稳态 17–19% 带内）；FEATURE_ENGINEERING 标签 7/7 实为「训练 6 模型×5 位置」整段（非特征工程） |
| 6 模型状态 | stacking/hmm/copula/bsts/mamba/itransformer 在册；触顶无信息结论未反复重证（len==8 体制 n=310 FUSED top-8 .7677 Bonf 无一显著） |
| 禁 TF/torch | venv numpy 2.4.4 未装 TF/torch；无相关依赖变更 |

---

## 维度⑤ 技术态势驱动的升级迭代（§10）

### 模型实际运行状态画像（每轮必做）
| 指标 | 本轮值 | 解读 |
|---|---|---|
| 信息哨兵 | n=95、主臂 LLR −15.626、BF01≈23.4、NO_INFORMATION | 与 i.i.d. 不可区分，无信息 |
| pvoted | n=101、p_fwer=0.18784、periods_needed=502 | n 达门槛但 p_fwer 未过，不立项 |
| Top-8 fused（全部可比期 end2026318） | 95期/475观测/365命中/p̂**0.768421**/z−1.7206/rank5.4905/MDE80 0.051418 | 条件陈述，未拒绝 0.80 |
| Top-8（上轮口径 end2026317） | 94/470/361/p̂0.768085/z−1.7297/rank5.4936/MDE80 0.051691 | **逐位精确复现上轮** |
| Top-8（end2026316） | 93/465/358/p̂0.769892/z−1.6231/rank5.4882 | 逐位精确复现 |
| O-35 margin | C5 2026319 5/5 max\|Δp\|=0，最薄 wan 0（并列） | 双推理确定性一致 |
| 形态层 C(k)/LSK 动能 | 全窗 S0_NO_SHAPE，三类越界比例 1.00×零期望；self_control 切片级 20/池化级 0 | 无局部形态信号 |
| 边际自转移率 | 池化层面未过门（历史 bai4=11.028% q=0.116、wan lag-8 r=+0.0383 持续监控） | 非本轮新体制 |

### 技术态势检索（触发式）
| 触发条件 | 判定 |
|---|---|
| ①周一 06:20 例行 | 今日 2026-11-29 **周日**，不触发 |
| ②某维度连续 ≥3 轮同一退化信号 | 无（哨兵/pvoted/Top-8 均平滑，BUG 模式已定性结构性债非退化） |
| ③出现新体制或反常 | 无（形态层 S0、哨兵 NO_INFORMATION、Top-8 p̂ 0.768 平滑带内） |
| ④客户点名技术 | 无（本轮任务未点名） |

**结论**：本轮不触发联网检索。无升级候选进入台账；无落地改动。若后续出现触发条件，按「可证伪假设+阳性对照+影子证明+持续值/切换频率验收+反向用例+可回退+全测试」六门验证后才落地。

---

## 修复护栏与自动收口（§11）

| 检出项 | 分级 | 终态 |
|---|---|---|
| O-132 ΣP 越界（ge 0.8816，1 位越） | 判据/展示类 | **已评估·维持门限·不改·证据**：Σfused=1.0000、p_after_swb→p_final\|Δ\|=0(5/5)、根因行号 `:3383`/`:3675`/`:3550` 未漂移；属展示判据非预测主链 |
| BUG 模式 fail（连续 21 轮） | 结构性债 | **已评估·结构性债·不改·证据**：14 模式=12 静默 except（旁路）+2 globals（惰性导出），AST 定量无新增入主路径 |
| O-15 TOPK-MARGIN / O-23 COPULA-RAMP / O-29 PATTERN-SCAN | 设计态留痕 | **不改·证据**：模拟/影子/审计留痕，非缺陷 |
| O-84 邮件 deadline 解析回退 | 测试窗内 INFO 级 | **不改·证据**：`__file__` 未定义的回退缺省属测试上下文，生产已验证邮件双证据齐 |
| FreeMemory 22:50 三方不一致 | 永久红线（schtasks /change 被安全拦截） | **红线阻断·不改**：留 XML 备份 + 报告，禁重试/绕过 |
| 告警通道缺口 | 观察项 | **观察中·事实登记**：仅邮件通道，客户未确认不擅装 |

**永久红线执行检查**：本轮未篡改开奖/预测、未删 backups、未 push、未动审计文件（21:55 外）、未重启 guard/keepalive/审计、未弱化 contract-lock、未改预测主链、未定时 commit 工作树（仅 §3.6 A 类）。

---

## 观察项自动收口台账（§12）

| 编号/项 | 本轮终态 |
|---|---|
| O-132 ΣP 越上界 | 1 位越（ge .8816），维持门限不改·证据（非缺陷） |
| O-62 自愈新鲜度 | exit 0，guard/keepalive 新鲜唯一（红线不主动重启） |
| BUG 模式 fail | 连续 21 轮，结构性债不改·证据（已定量） |
| FreeMemory 22:50 | 红线阻断不改 |
| 告警通道 | 观察中，事实登记（未确认不装） |
| 本轮新编号 | 无（最大仍 O-132） |

**历史闭环勿再当待办**：`428cfc1`/`05c8d29`/`6200668`、`cdaabee`、`fbdb5c3`、`20838bd`、`e0eb941`、`38ab5ab`、`bc07418`(C67)、`eb220a2`、`14a9699`、`6b6f5c6`、`778a862`、`afdeec1`+`0e4740a`、`d6b38c3`+`0276a9c`、`95e509f`（本轮 A 类）。

---

## 收尾（§13）

| 项 | 状态 |
|---|---|
| 全量 pytest | `3186 passed / 4 skipped / 287 warnings / EXIT=0`（562.70s，与上轮持平零回归）；独立 basetemp |
| O-8 全量窗口 | 硬失败 2 = `logs/short_slice_shape_*.json`（06:35 PL5_ShapeReport 外部写，mtime 落窗口），环境坑 11-20 同类，EXIT=0 警告级 |
| 干净窗口总闸 | `tests/unit/test_production_write_isolation.py` **66 passed / EXIT=0 / O-8 硬失败 0**（独立 basetemp）证伪 |
| 定向锁 | 5 文件真实 nodeid **66 passed / EXIT=0**（独立 basetemp） |
| smoke | `pre_deploy_smoke.py` EXIT=0「今晚 23:01 可安全加载新代码」 |
| A 类入库 | `95e509f`（4 JSON，未 push，remote 空） |
| 本轮复检改动 | 0 生产 .py / 0 门限 / 0 新编号；仅 A 类自动 commit |
| 报告副本 | `logs/recheck_2026319_20261129.md`（md5 同源） |
| 登记清单 | `results/morning_check_register_20261129.md`（四块结构，无待裁决栏） |
