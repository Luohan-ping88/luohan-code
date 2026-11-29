# PL5 日循环复检报告 · 2026-11-28

> 复检轮次：预测目标期号 **2026318**（数据末行 2026317）｜cycle_date 2026-11-27｜分支 `fix/dtz-stage1-nonhotpath`（remote 恒空）
> 复检时间：2026-11-28 06:20｜模式：全自动化收口（五维结论，所有检出项本轮形成终态）
> 主链窗口：2026-11-27 23:16:15 → 2026-11-28 01:32:11（wall 8156s / 带内）
> 报告路径：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-28.md`

## 总评

| 维度 | 结论 |
|---|---|
| ① 生产运行逻辑 §0–6 | 🟢 通过：29/29 全终态、审计一次 GATE_PASS（连续 17 轮）、产出齐全、0 崩溃、drift exit 0 |
| ② 代码质量 §7 | 🟢 通过：本轮 0 代码改动；裸 except 0、静默 pass 24（结构性债已定量评估）；三件套全绿 |
| ③ 应用场景 §8 | 🟢 通过：10 位概率三处一致、i.i.d. 措辞锁在位、统计诚实口径无违规 |
| ④ 运算策略 §9 | 🟢 通过：契约 171、权重唯一读点、成本真特征工程 18.3%（稳态带内）、6 模型触顶结论未反复重证 |
| ⑤ 技术态势升级 §10 | 🟢 通过：本轮周六无触发条件，模型状态画像已出，无升级候选落地 |

**一句话**：整轮健康通过。本轮复检自身 **0 生产 .py 改动 / 0 门限调整 / 0 新缺陷**；仅 A 类学习产物自动入库 `d6b38c3`（未 push）。所有 §12 观察项本轮均给出终态，无「待客户裁决」。

---

## 维度① 生产运行逻辑（§0–6）

### §0 前置自检
| 项 | 实测 |
|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath`（实测，非假设 master） |
| remote | 空（恒不 push） |
| git log -3 | `0e4740a`（docs 补记）→ `afdeec1`（data_fetch 去重）→ `83cea39`（A 类入库） |
| drift --launch "2026-11-27 23:16" | **REAL_EXIT=0**：42 已跟踪改动中生产 .py=0、未跟踪 1、diff +4008/−3350，「已进入生产：否」 |

上轮 exit 2 的 data_fetch 4 生产 .py + 1 测试已由客户 11-27 08:09 裁决提交 `afdeec1` 闭环，本轮无未提交生产代码进入生产。

### §1 主链终态
- `workflow_state.json`：tasks（dict）**29/29 全 completed**、`workflow_status=completed`、`start_time=2026-11-27T23:16:15.854+08:00`。
- finalize 日志：`finalize_cycle: status=completed completed=29/29 pending_or_failed=[]`（L183496）。
- `scheduler_v8_status.json`：`last_run_success=true`、`last_run_success_count=29`、`last_successful_run=2026-11-28T01:32:11`。
- 四段式：口径①（本轮时间戳切片）Traceback/CRITICAL/ERROR/INNER-FAILED/INNER-DEGRADED **全 0**。

### §2 产出齐全性
| 项 | 实测 |
|---|---|
| prediction_archive.json[2026318] | 存在，5 位齐全 |
| top_k ≡ argsort(−fused_probs)[:8] | 5/5 精确一致；归档 probabilities vs round(fused[top_k],4) **maxdiff=0** |
| ΣP（8 位 probabilities 之和） | wan .8345 / qian **.8895** / bai **.8715** / shi .8343 / ge **.8948** → **3 位越 O-132 上界**（上轮 2 位 bai/ge） |
| O-132 恒等式 | Σfused=1.0000（5/5）、p_after_swb→p_final max\|Δ\|=0（5/5）⇒ 越界是 top-8 展示和口径，非预测主链缺陷 |
| 根因行号（第二命令实测） | `:3383`（_snap_after_swb）/`:3675`（trace 写点）/`:3550`（probabilities 展示）——与上轮一致未漂移 |
| email_<期号>.html | 存在，37015 字符；覆盖保证说明在；section 5/5、div 237/237；footer 无 datetime/None/{{ 残留 |
| 邮件双证据 | system.log「✓ 邮件发送成功」>0 且 `email_send_lock.json status==sent` |
| 契约真源 | models/enhanced_predictor_v10.pkl 顶层 feature_cols **171 列** |
| fusion_trace.jsonl | 每期 +5 行、period 为数字型（int），验证 2026318 五行齐全 |
| cycle_invariants | generated_at 2026-11-28T01:32:11，**6/6 True**（含 workflow_terminal detail.excluded_self） |

### §3 数据新鲜度 / 统计探针
- 配对串：末行 2026317 / 目标 2026318，差恰 1。
- 连续性脚本 exit 1（常态）：断号恒 5 期 `[2026190,2026202,2026203,2026224,2026233]` 未增加、落后=无。
- **信息哨兵**：n_period=**94**、σ̂=0.008419、主臂 LLR(H1=.105)=**−15.087**、NO_INFORMATION、BF01≈22.9、σ suspected 需比 ratio（次级 pos=['ge'] 不告警不占 α）、alert=False。较上轮 n=93/LLR −14.598，变化 = 跨 1 期新增 2026317 + σ̂ 0.008460→0.008419 全序列重算，非跳变。
- **pvoted**：n_periods=**100**（首达 n≥100 门槛）、p_fwer=**0.22029**（>0.05）、periods_needed=557 ⇒ **未过门不立项**。
- 任务22：`logs/oc_learning_artifacts_history.jsonl` 每轮 +1，ts=2026-11-28T01:31:51 落本轮窗口，[LAO] 无乱码。
- data_quality_gate.py：exit 0，severity=ok（数据面体检 rows=7791 gaps=0 dup=0 异常提示 200）。

### §4 错误扫描（两口径不混）
- 口径①（本轮主链文件按时间戳切片）：Traceback=0 / CRITICAL=0 / ERROR=0 / INNER=0/0。
- 口径②（22:20–次日 07:05 完整探针窗，`_recheck_systemlog_scan.py`）：ERROR=0 / CRITICAL=0；WARNING 30 项均为设计态留痕（僵尸告警退场 2、O-35 权重回落、TOPK-MARGIN 5、COPULA-RAMP 5、PATTERN-SCAN 1 等）；INNER 0/0。

### §5 自愈层
- `_recheck_selfheal_freshness.py` exit 0：guard pid 7080 / keepalive pid 10124（11-24 16:11 启动）均新鲜、唯一；defer 尾部静默 313s（上界，阈值判据冻结不引用）。O-62 红线不主动重启。
- restart_cap：restart_day 2026-11-27、count 1、跨零点未翻。
- 计划任务（PowerShell 逐项查询）：PL5_* 6 项 + WB_* 2 项 = **8 项全 Ready / RC=0**；DailyCycle 23:20:20（guard 审计 GATE_PASS 后拉起，正常轮）。

### §6 审计门
- `pre_cycle_audit_exit.json`：status=finished、exit_code=**0**（GATE_PASS）、mode=real、updated_at 2026-11-27T23:16:09（早于主链 23:16:15）。
- `results/pre_cycle_audit_20261127.md`：**GATE_PASS — 放行启动日循环**，Run-Lock 41 PASS/0 FAIL，过程完整性闸门 PASS（n=7791、α_fam=0.00200 全族系 Bonferroni）。
- `reports/daily/daily_check_2026-11-27.md`：过程监控 ✅pass（KL 五位置 ok、PSI 五位置 ok）、数据面体检 ok、Git 节 warn 1（models JSON 未提交属 B 类常态）。
- BUG 模式检测 fail（14 个模式）连续 **20** 轮——见 §7 根因定量终态。
- `_recheck_edge_promote_gate.py`：INSUFFICIENT_DATA（影子语料积累期，非缺陷）。
- `config/mechanism_events.json`：status=confirmed 事件 **0**（全部 suspected）。

---

## 维度② 代码质量（§7）

本轮复检自身 **0 代码改动**，无需 ruff/py_compile 对比。

| 指标（tokenize 剥注释 + AST 剥 docstring 精确扫描，341 文件） | 实测 | 终态 |
|---|---|---|
| 裸 `except:` | **0** | 无 |
| 静默 `except ...: pass` | **24** | 结构性债（见下） |
| >200 行长函数 | **37**，Top5=analyze_and_send(1261)/predict(1223)/predict_position(781)/run_final_prediction(642)/apply_suggestion(565) | 历史既有生产主链，不强制重构（稳定性优先） |

**BUG 模式 fail 根因定量（§6 要求连续 >20 轮做一次）**：daily_check 报 14 个模式 = **12 处 `except Exception: pass` + 2 处 `globals()`**。逐类取证：12 处全为**非关键旁路**——emit_span 遥测（auto_scheduler_v8:1611）、supervisor 采集（:4801）、DISCARDED 留痕（weight_arbiter:265）、hmm 旁路缓存（enhanced_predictor:2948）等，吞异常不影响预测/重试主逻辑；2 处 globals() 为惰性导出的标准 lazy-import（`src/core/ssl_pretrain/__init__.py:56/62`）。
**终态：已评估·结构性债·本轮不改·证据**。理由：修复需触及 8 个生产 .py 且只增加日志噪音、不改善判据，稳定性风险大于收益；审计门 P3 已将其设为 DEBT 白名单不阻塞。非主路径缺陷，不自动收口。

**验证三件套（本轮无 .py 改动，仍全跑做回归基线）**：
- 全量 `pytest tests/unit --basetemp`：**3186 passed / 4 skipped / 287 warnings / EXIT=0**（566.85s，较上轮 3186 持平，零回归）。
- 总闸 `test_production_write_isolation.py`（独立 basetemp）：**66 passed / EXIT=0**（A apply 后干净窗口，无 O-8 硬失败）。
- 定向锁 5 文件（test_o126_review_kb_reconciled / test_o37_logger_namespace / test_evolution_discipline / test_iid_wording_source_lock / test_action_verifier，独立 basetemp）：**66 passed / EXIT=0**。
- `pre_deploy_smoke.py`：**EXIT=0**（全部通过）。

---

## 维度③ 应用场景（§8）

| 项 | 结论 |
|---|---|
| 10 位概率三处一致 | 归档 fused_probs 10 位 + email HTML + 邮件 result 三处一致；每位置 top_k 8 号 |
| HTML 覆盖保证说明 | 存在；section/div 开闭相等；footer 无残留 |
| i.i.d. 措辞锁 | `test_iid_wording_source_lock.py` 在定向锁中通过；全库无「完美 i.i.d.」违规措辞 |
| 统计诚实性 | 报告只用平均名次 + 期数 + z + MDE；禁「命中 X/5」；O-35 C5 期 2026318 5/5 max\|Δp\|=0，最薄位 wan margin 9.500e-04 |
| 告警通道 | 仅日循环邮件（step16），无即时异常推送；wecom/dingtalk/feishu 等客户确认前不擅装——本维度只登记事实 |
| 三分层测量 | 池化/短期切片形态/前向验证三层禁互替；Top-8≈0.80 仅条件陈述（若 i.i.d. 成立） |

---

## 维度④ 运算策略（§9）

| 项 | 结论 |
|---|---|
| 融合权重唯一读点 | `_get_dynamic_weights` 唯一活读点；本轮 fusion_trace 显示 strategy_driven 相关权重回落正常、全等≤1e-9 放行语义未动 |
| 特征契约 | 171 列真源 = enhanced_predictor_v10.pkl 顶层 feature_cols；特征策略真源 = models/feature_config_v9.json（21 组，TF 组关） |
| 策略三维度链 | model_weights / feature_selection / ensemble_method 进预测；O-35 S-SWITCH 权重切换留痕（dw_linf=1.2e-1）正常 |
| 成本口径 | `cycle_cost_audit.py --log ... --json-out %TEMP%`：real_feature_engineering=**1489.8s / 18.3%**（wall 8156s，稳态 17–19% 带内）；⛔ 非 FEATURE_ENGINEERING 835s 口径 |
| 周期 | wall 8156s 落 7500–9000s 正常带 |
| 模型状态 | 6 模型（stacking/hmm/copula/bsts/mamba/itransformer）；len==8 体制触顶无信息结论不重证；copula 单调斜坡设计态不告警 |
| 禁 TF/torch | venv numpy 2.4.4 与 TF 不兼容，未引入任何 TF 依赖变更 |

---

## 维度⑤ 技术态势驱动的升级迭代（§10）

**模型实际运行状态画像（本轮）**：
| 指标 | 值 |
|---|---|
| 信息哨兵 | n=94、主臂 LLR −15.087、BF01≈22.9、NO_INFORMATION、σ suspected 诊断值（非信号） |
| pvoted | n=100、p_fwer=0.22029、未过门 |
| Top-8 fused 全部可比期 | 94 期 / 470 观测 / 361 命中 / p̂=0.768085 / z=−1.7297 / rank=5.4936 / MDE80=0.051691 |
| Top-8 上轮口径 end2026316 | 93/465/358/p̂0.769892/z−1.6231/rank5.4882/MDE 0.051968（**逐位精确复现**） |
| Top-8 end2026315 | 92/460/356/p̂0.773913/z−1.3988/rank5.4674/MDE 0.052250（逐位精确复现） |
| O-35 margin | C5 期 2026318 5/5 max\|Δp\|=0，最薄 wan 9.500e-04 |
| 持续值/切换频率 | 哨兵 verdict 连续多轮 NO_INFORMATION、LLR 平滑无跳变；未出现连续 ≥3 轮同一退化信号 |

**技术态势检索触发判定**：本轮周六（非周一例行）、无维度连续 ≥3 轮退化、无新体制/反常、客户未点名技术 ⇒ **不触发**联网检索，无升级候选落地。
**升级纪律**：任何候选须过「可证伪假设+阳性对照 / 影子证明 / 持续值+切换频率验收 / 反向用例 / 可回退 / 全测试六门」，本轮无候选进入。统计红线（无信号须先有阳性对照、K 小用均值+SE、winners 只作 popularity、池化构造性失明、不确定即 known=False）无踩线。

---

## §11 修复护栏与自动收口

本轮复检自身 0 修复（无真缺陷、无判据类误报需改）。已自动收口的历史项本轮复核终态：

| 项 | 终态 |
|---|---|
| data_fetch 去重改造（上轮 drift） | ✅ `afdeec1` 已提交闭环，本轮 drift exit 0 |
| O-132 ΣP 越界 | ✅ 恒等式证明展示口径特性、行号未漂移，**维持门限不改·证据**（非缺陷） |
| A 类学习产物 | ✅ `d6b38c3` 自动入库（4 JSON，未 push，符合 §3.6 唯一自动 commit 例外） |
| BUG 模式 fail 20 轮 | ✅ 已评估·结构性债·不改·证据（见 §7） |
| FreeMemory 22:50 三方不一致 | ✅ 红线阻断（schtasks /change 被安全黑名单拦截，禁重试/绕过），留 XML 备份+报告，不改 |
| O-62 自愈 freshness | ✅ exit 0 新鲜，红线不主动重启 |
| 环境坑（basetemp 复用 / 退出码管道 / O-8 窗口污染） | ✅ 本轮全部规避：独立 basetemp、退出码写文件直取、A apply 在 pytest EXIT=0 后执行，总闸干净窗口 66 passed |

**永久红线**：本轮未触碰（未篡改数据、未删 backups、未 push、未动 guard/keepalive/审计 schtasks、未弱化 contract-lock、未改预测主链、未自动化定时 commit 工作树——A 类除外）。

---

## §12 观察项自动收口台账（终态，无待裁决）

| 编号/项 | 本轮终态 |
|---|---|
| O-132（ΣP 越上界） | 3 位越（qian .8895/bai .8715/ge .8948），恒等式 Σfused=1.0000、Δ=0、行号未漂移 → **维持门限不改·证据** |
| O-35 margin | C5 期 2026318 5/5 max\|Δp\|=0，最薄 wan 9.500e-04 → 正常 |
| BUG 模式 fail（20 轮） | **已评估·结构性债·不改·证据**（§7 定量） |
| GBK 混入 | 本轮口径② UTF-8 全通过、未见 GBK 乱码行，未达连续 3 轮 → 观察中·未复现 |
| σ suspected / 次级 ge | 内置诊断、alert=False、不占 α、不告警 → 非信号非缺陷 |
| verdict_history | 本轮按 cycle +1（2026317），现 4 条 → 正常 |
| FreeMemory 22:50 | 红线阻断·不改·证据 |
| phase_coupling / edge_promote | INSUFFICIENT_DATA 影子积累期 → 非缺陷 |
| 告警通道缺口 | 只登记事实（无即时推送），等客户确认再装 → 非本轮缺陷 |
| 语法/编译门禁 | git remote 空 ⇒ CI/ruff 大文件门禁不执行，真门禁=22:45 审计 P0 → 不把「CI 绿」当质量证据 |

本轮不造新编号（最大 O-132）。

---

## §13 收尾

- 主报告：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-28.md`
- logs 副本：`logs/recheck_2026318_20261128.md`（同源）
- 登记清单：`results/morning_check_register_20261128.md`
- 三件套一并交付。git 提交：仅 A 类 `d6b38c3`（4 JSON）；报告/副本/清单属 logs/results（.gitignore 忽略），仅 deliverables 主报告入 git（按历轮惯例）。
