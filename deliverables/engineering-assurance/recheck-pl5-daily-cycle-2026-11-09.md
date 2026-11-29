# PL5 日循环复检报告 — 2026-11-09

> **数据末尾期号 2026298 / 预测目标期号 2026299**
> 本轮日志 `logs/daily_cycle_run_PROD_20261108.log`（32 MB，366939 行，**含 2 轮**；本轮切片 L195850–366939，23:09:08 → 01:20:00）
> 分支实测 `fix/dtz-stage1-nonhotpath`；起点 HEAD `cb8b258`；`git remote -v` 恒空、**未 push**
> 复检窗口 2026-11-09 06:20–06:45 GMT+8（全自动化无人值守）

## 结论

🟢 **通过（有条件）** —— 26/26 全终态、产出齐全、审计**一次 GATE_PASS**、0 崩溃。
**1 起确定性真缺陷已按第 7 条护栏根治并验证**（OC 双门自动巡检在 GBK 控制台下恒失败，见 §8）；
A 类学习产物入库 `d80f037`（4 个 `models/*.json`，未 push）；4 项观察项只登记、不改门限、未造新编号。

| 条款 | 结果 | 判定 |
|---|---|---|
| 0 前置自检 | drift 起点/收尾均 **exit 0**；最后 banner `23:09:08` vs `workflow_state.start_time 23:09:09.899` 差 1.9s | ✅ |
| 1 主链终态 | 26/26 completed、`workflow_status=completed`、`pending_or_failed=[]`、Z/W=0/0、INNER 0/0 | ✅ |
| 2 产出齐全性 | 归档/邮件/契约/融合轨迹全齐；top_k 与 maxdiff 无缺陷；**ΣP 三位越上界仅登记** | ✅ |
| 3 数据+只读探针 | 配对差恰 1、断号恒 5 期、哨兵 NO_INFORMATION、3.6 A 类 commit、3.7~3.9 全过 | ✅ |
| 4 错误扫描 | 口径① Traceback/ERROR/CRITICAL/裸except **全 0**；口径② ERROR 1 属 guard 自愈留痕 | ✅ |
| 5 自愈层 | guard 3824 / keepalive 3552 各 1、defer 五字段齐、cap 1/6、7 计划任务齐；⚠️ O-62 exit 2 红线内不修 | ✅ |
| 6 审计门 | `status=finished/exit_code=0` 真源 + GATE_PASS + daily_check 真出数；无机密 BLOCK | ✅ |
| 7 修复 | 1 项真缺陷修复 + 反向/正向用例 + 静态回归锁 + 全量 **2782 passed / 3 skipped / EXIT=0** | ✅ |
| 8 观察项 | O-132 / O-62 / pvoted / 展示语义文案，均只登记 | 只登记 |
| 9 收尾 | 报告入库、副本、提示词滚动、记忆、投递 | ✅ |

---

## 0 前置自检

| 项 | 实测 |
|---|---|
| 分支 / remote / log -3 | `fix/dtz-stage1-nonhotpath`；remote 空；`cb8b258` / `ca5d7b8` / `6aea33b`（11-08 收尾加固轮） |
| `git status` 起点 | 31 个改动**全为 config/models 的 JSON**（B 类状态文件，无 .py）；无未跟踪文件；无并行会话在写 .py ⇒ 未覆盖任何内容 |
| `_recheck_worktree_drift.py --launch "2026-11-08 23:09"` | 起点 **exit 0**：.py 0 / 生产路径 .py 0 / 未跟踪 0 / 「已进入生产: 否」；收尾 **exit 0**（详见 §7 末） |
| 多轮切分 | banner 共 2 个：`[00:21:38]`（上轮 2026298）/ `[23:09:08]`（本轮 2026299）；取最后一个，与 `start_time` 差 **1.9s ≤ 120s** |
| 主链启动/终止 | `23:09:09.899417+08:00` → `01:20:00.861289+08:00`，wall **7851.0s**（7500–9000s 正常带） |
| 前置闸门 | workflow 全终态 ✅ / pipeline 进程 **0** ✅ / 距 21:55–23:01 缓冲 >14h ✅ |

## 1 主链终态

| 判据 | 实测 | 判定 |
|---|---|---|
| `logs/workflow_state.json` | `tasks` 为 **dict、26 项全 `completed`**；`workflow_status=completed`；`cycle_date=2026-11-08` | ✅ |
| finalize 日志（本轮末行 L366938） | `finalize_cycle: status=completed completed=26/26 pending_or_failed=[]` → `单次流程执行成功` | ✅ |
| 四段式末段 SUCCESS 块 | `26/26 完成, 耗时 7850.2s（主链执行 26 / 复用回调链结果 0 / 未执行(槽位超时) 0 / 失败 0 / 依赖阻断 0）` ⇒ **Z=0 W=0** | ✅ |
| `scheduler_v8_status.json` | `last_run_success=true`、26/26、`last_failed_tasks=[]`、`last_timeout_tasks=[]`、`last_blocked_tasks=[]` | ✅ |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| 头部昨日轮 | 日志头 L1–195848 为上轮（00:21:38→02:34:59）；按时间戳切轮，未误判 | ✅ |
| `cycle_invariants` 影子证明 | `generated_at=2026-11-09T01:19:59.635697`（本轮终态）、`passed=True`、`failed_checks=[]`、6 项全 True；`workflow_terminal.detail` 含 `excluded_self=observability_center_sweep, other_pending=[]` | ✅ |

## 2 产出齐全性

| 产物 | 实测 |
|---|---|
| `data/archive/prediction_archive.json` | 225 条，含 `[2026299]`；`predicted_at=2026-11-09T01:17:36+08:00`（早于当晚 21:25 开奖）；5 位置齐 |
| `data/archive/reports/email_2026299.html` | 61,893 B @01:19；「覆盖保证说明」1 处；`section` **5/5**、`div` **382/382**、`</html>` 唯一且在末尾；footer 与全文均无 `datetime/None/{{` 残留 |
| 邮件双证据 | `logs/system.log:13132` `✓ 邮件发送成功: lhp871096134@qq.com`（01:19:20，2 行）；`logs/email_send_lock.json` = `{"period":"2026299","status":"sent"}` |
| 契约真源 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171 列**（list） |
| `fusion_trace.jsonl` | 真路径 `data/archive/`；总 100 行，本轮 `2026299` **恰 +5 行**（wan/qian/bai/shi/ge） |
| `_recheck_model_layer_state.py` | `verdict=WARN`，唯一 issue = ΣP 越界；config enabled、trace 100/80 calib、raw_scores 50/50 全绿 |

### top_k / ΣP / 硬门（第二命令实算）

| 位 | ΣP | 带 [0.81,0.87] | top_k vs `argsort(-fused)[:8]` | Δp(8−9) | maxdiff | 1−p_min1−p_min2 |
|---|---|---|---|---|---|---|
| wan | **0.8768** | ❌ 越上界 | 一致 | 0.01525 | **0.00000000** | 0.87665 |
| qian | 0.8477 | ✅ | 一致 | 0.00238 | **0.00000000** | 0.84772 |
| bai | **0.8785** | ❌ 越上界 | 一致 | 0.00328 | **0.00000000** | 0.87866 |
| shi | 0.8541 | ✅ | **第 2/3 名互换** | 0.00334 | **0.00000000** | 0.85420 |
| ge | **0.8830** | ❌ 越上界 | 一致 | 0.00833 | **0.00000000** | 0.88295 |

- `probabilities[i]` vs `round(float(fused_probs[top_k[i]]),4)`：**五位 maxdiff 全 0 ≤ 1.5e-4 硬门** ✅
- **O-130 先量 Δp**：shi 归档 `[5,2,3,...]` vs argsort `[5,3,2,...]`，实测 `fused[2]=fused[3]=0.12294` ⇒ **Δp=0.0 ≤ TIE_EPS 1e-9**，严格并列位互换 ⇒ **非缺陷**
- **O-132**：恒等式 `ΣP ≡ 1−p_min1−p_min2` 逐位吻合（差 ≤1.6e-4，仅 4 位四舍五入残差），越界位随 SWB 窗口轮换；按 §8 **只记录「展示判据需重定稿」，复检轮不改门限、不实施**

## 3 数据新鲜度与只读探针

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 本轮切片 `截止期号: 2026298` ×10、`预测目标期: 2026299` ×9、`目标期号 2026299` ×1 ⇒ **差恰 1**（1 处 `2026297` 为回溯引用） | ✅ |
| `check_prediction_archive_continuity.py` | **exit 1**（常态）；断号恒 **5 期** `[2026190,2026202,2026203,2026224,2026233]` 未增加、`落后=无` | ✅ |
| §3.5 信息哨兵（只读） | `n_period=75`、`σ̂=0.008414`、主臂 **LLR(H1=.105)=−12.550**、`NO_INFORMATION`、`BF01≈21.0`；**exit 0**（无需标红）；σ 漂移疑似 ratio=0.66 属内置诊断，只观察不宣称信号 | ✅ |
| §3.6 A 类 commit | 前置闸门满足；dry-run exit 2（4 文件）→ `--apply` ⇒ **`d80f037`**，仅 `models/{best_feature_config,best_hyperparams,data_version,strategy_combo_weights}.json`，`commit -F`、**未 push** | ✅ |
| §3.7 任务22 | 日志 `【任务22】` L171007 / `[LAO] 采集 A=5 B=27 M=2 period=2026298` L171012，U+FFFD 乱码 **0**；`oc_learning_artifacts_history.jsonl` 本轮 `ts=2026-11-09T01:19:46`、`period=2026298`、`n_period=75` **恰 +1**（上轮 11-08 02:34:57 / 74） | ✅ |
| §3.8 pvoted | `n_periods=81`、`p_fwer=0.0713`、`best=fused_only`、`verdict=未达门`；n<100 ⇒ 维持不立项 | ✅ |
| §3.9 数据质量门 | `data_quality_gate.py` **exit 0**；`logs/data_quality.json`：`severity=ok`、`reasons=[]`、`rows=7773`、`digit_violations=0`、`dup=0`、`gaps=0` | ✅ |
| §6 边缘门 | `edge_promote=False`、剔除 9 条回退污染裁决、有效裁决 1/30 ⇒ `INSUFFICIENT_DATA`（影子语料积累期，非缺陷） | ✅ |
| `mechanism_events.json` | 2 条事件 `confidence` **全 suspected**；`confirmed` 字样仅出现在 schema 文档串（L8/L10/L11/L22） | ✅ |

## 4 错误扫描（双口径，不混用）

| 口径 | 窗口 | Traceback | ERROR | 裸except | CRITICAL | INNER-F/DEG | WARNING |
|---|---|---|---|---|---|---|---|
| ① 主链日志本轮切轮 | 23:09:08–01:20:00（171,090 行） | **0** | **0** | **0** | **0** | **0 / 0** | 19 |
| ② `_recheck_systemlog_scan.py` | 11-08 22:20 → 11-09 07:05（in-window 34,044 行） | — | **1** | — | **0** | **0 / 0** | 26 |

- 口径② 唯一 ERROR：`2026-11-08 23:09:08 | ERROR | __main__ | pipeline DOWN -> restarting (restart #1 today, free mem 3562MB)` ⇒ guard 检测 pipeline DOWN 后拉起主链，**与 `restart_cap` 1/6 一致，属自愈设计态留痕，非缺陷**。
- 设计态排除项已核：口径① `COPULA-RAMP` 5 / `PyTorch` 1 / `retired` 1；口径② `COPULA-RAMP` 5、`TOPK-MARGIN` 5、`O-35/S-SWITCH` 74、`agent_monitor` 可选依赖回退，均非缺陷；`degenerate_shadow` 本轮 0。
- ⚠️ 口径② WARNING 中 **`[oc_decision_sweep] 学习写回双门巡检失败(非阻断): UnicodeEncodeError('gbk', 'ℹ️ ...')`** ⇒ **本轮唯一真缺陷，已修复，见 §8**（不是设计态留痕，不得按 §4 豁免）。

## 5 自愈层与计划任务

| 项 | 实测 | 判定 |
|---|---|---|
| guard / keepalive | 严格 `python.exe` 名过滤：`monitor/pl5_guard.py → [3824]`、`monitor/pl5_keepalive.py → [3552]`，各 **1 个**（修复前后各复核一次，未受扰动） | ✅ |
| `_recheck_selfheal_freshness.py` | **exit 2**：两进程仍 2026-10-31 10:24 启动，晚于 `src/core/utils/logger.py`（11-08 15:17）与 `alert_center.py` | ⚠️ **O-62 再现**；唯一破局=外部重启 guard 属红线 ⇒ 不修、待人工授权 |
| `restart_cap.json` | `restart_day=2026-11-08`、`restart_count=1`、`last_restart_at=2026-11-08T23:09:08`、`corrupt_events=0` ⇒ **23:01 翻转、跨零点未翻**、cap **1/6** | ✅ |
| defer 五字段 | `pl5_guard.log:305419` `[23:06:01] ... blocked=False reason=pre-cycle audit running valid_until=- lock_pid=17476 lock_age=865.9s defer_held=1242s` ⇒ 五字段齐 | ✅ |
| 计划任务（独立 PowerShell 逐项 -TaskName/-TaskPath） | **7 项**：`PL5_DailyCycle` Disabled/267011（预期）；`PL5_DataQualityGate` 0；`PL5_ObservabilityCenter` 0；`PL5_PreCycleAuditGate` **0**（本轮一次通过）；`PL5_PreLaunch_FreeMemory` 0；`WB_DataCycleSentinel` 267009（正在运行，预期）；`WB_WorkflowSnapshot` 0 | ✅ |

## 6 审计门

| 判据 | 实测 | 判定 |
|---|---|---|
| `pre_cycle_audit_exit.json` | `status=finished`、`exit_code=0`（GATE_PASS）、`mode=real`、`updated_at=2026-11-08T23:08:54` | ✅ 真源 |
| `results/pre_cycle_audit_20261108.md` | L5 `**放行判定**: GATE_PASS`；`FAIL=0 WARN=1`、`RESULT: 41 PASS / 0 FAIL`、`ALL_SELFCHECK_PASS`；mtime **23:08 早于主链 23:09:08**；**本轮无 pass1 副本**（22:45 常驻审计一次通过） | ✅ |
| `reports/daily/daily_check_2026-11-08.md` | 「过程监控」**✅ pass**；PSI 五位置全 ok（wan .0145 / qian .0148 / bai .0101 / shi .0279 / ge .0128）；`数据面体检: severity=ok rows=7772 gaps=0 dup=0 数字越界=0`；Git 节 ⚠️ warn（26 修改 / 0 未跟踪，B 类状态文件预期）；Pytest 收集 **3150 / 通过 3146 / 失败 0 / 跳过 4** | ✅ rc=0 且真出数 |
| INCONCLUSIVE / verdict==FAIL | 无 INCONCLUSIVE；`FAIL=0`，RVR 技术债 1 项（P3/bandit_low 34 项 DEBT 白名单）不阻塞，已落 DEBT | ✅ |
| `config/mechanism_events.json` | 见 §3；无 confirmed 事件 | ✅ |

---

## 8 本轮真缺陷：OC 双门自动巡检在 GBK 控制台下恒失败（已修复）

> **编号纪律**：MEMORY.md §0/§1 现存最大编号为 O-132；按 §8「勿造新号」，本项**不编号**，仅登记为「2026-11-09 复检新发现（已修复，未入库）」。

### 8.1 根因链（先取证后分级）

| 步 | 证据 |
|---|---|
| ① 生产异常串 | `logs/system.log:13224` `2026-11-09 01:19:45 \| WARNING \| scheduler \| [oc_decision_sweep] 学习写回双门巡检失败(非阻断): UnicodeEncodeError('gbk', 'ℹ️  --apply 模式：双门通过者自动生效…', 0, 1, 'illegal multibyte sequence') (1.6s)` |
| ② 调用方 | `src/app/auto_scheduler_v8.py:4693`（A1 接线注释）、`:4705` `import scripts.run_oc_apply as _oc_apply_cli`、`:4707` **`_oc_apply_cli.main([...])` 同进程调用**（非子进程 ⇒ `PYTHONIOENCODING` 环境变量无效）、`:4713/:4715` `except Exception` 把异常吞成非阻断 WARNING，`_apply_rc` 保持 `None` |
| ③ 触发点 | 备份 `backups/20261109_063120_run_oc_apply.py:299/304/306/:308` 共 **4 处 emoji**（❌/✅/ℹ️/ℹ️）；本轮走 `:308` |
| ④ 零写入影子证明 | 纯编码复现：`'ℹ️  --apply 模式…'.encode('gbk')` / `cp936` ⇒ **必抛** `UnicodeEncodeError('gbk', …, 0, 1, 'illegal multibyte sequence')`；`utf-8` OK。与生产异常串**逐字一致** |
| ⑤ 影响面 | 巡检 `main()` 未跑完、`apply_gate_rc=None`、全库 `学习写回双门巡检完成` **0 次 / 失败 1 次**（含轮转日志 .1/.2/.3 均 0）⇒ 11-08 客户令 A1 接线**首次生产执行即失效**，主链 26/26 与产出不受影响（位于 send_report 之后、非阻断），但「智能决策为主」的自动巡检链路形同虚设 |

**分级**：P2 确定性功能缺陷（非判据/门限/展示语义定稿），客户第 7 条已全权授权「发现问题即修复」⇒ 立即根治。

### 8.2 修复

- **备份**：`cp -p` → `backups/20261109_063120_run_oc_apply.py`（md5 `3dc73d30…` 与原件一致）。
- **方案**：`scripts/run_oc_apply.py` 新增 `_RAW_PRINT = print`（`:150`）与 `_emit()`（`:153`），把 **25 处**裸 `print(` 调用统一改为 `_emit(`；仅在捕获 `UnicodeEncodeError` 时对**不可编码字符**做 `gbk/backslashreplace` 回退后重发。正常 UTF-8 环境输出逐字不变；**退出码、写盘、零写回判据、双门逻辑一律未动**；`file=sys.stderr` 参数完整保留。
- **完整 diff（151 行）见本报告附录**；`git diff --numstat` = `+50 / -26`。

| 替换批次 | 原行号（备份）→ 现行号 | 内容 |
|---|---|---|
| 1 | `:146` → `:170` | `[WARN] 无法读取 --effect-data` → stderr |
| 2 | `:174–:181` → `:199–:206` | 巡检抬头 7 行 |
| 3 | `:229` → `:254`、`:249/:253/:257` → `:274/:278/:282` | 双门/写回通道明细 |
| 4 | `:265/:273/:287` → `:290/:298/:312` | 3 处 `[FAIL] …落盘失败` → stderr |
| 5 | `:290–:294` → `:315–:319` | 汇总 5 行 |
| 6 | `:299/:301/:304/:306/:308` → `:324/:326/:329/:331/:333` | **4 处 emoji + 1 处明细**（含触发点） |
| 7 | `:310` → `:335` | 分隔线 |

- **静态回归锁**（新建 `tests/unit/test_oc_apply_console_encoding.py`，3 项）：
  - **反向用例**：裸 `print` 在 `io.TextIOWrapper(gbk, strict)` 下 `pytest.raises(UnicodeEncodeError)` 必抛；`_emit()` 同流不抛、中文 `模式` 保留、emoji 变 `\u2139` ASCII 转义 ⇒ 证明修复不是掩盖。
  - **正向用例**：UTF-8 流下 `_emit()` 输出与原文逐字相等（未削输出、未改语义）。
  - **静态锁**：`tokenize` 剥注释（只认 NAME，全文仅允许 `_RAW_PRINT = print` 1 处）+ `ast` 剥所有 docstring；断言 `main()` 内裸 `print` 调用 **0**、`_emit` 调用 **≥20**（防空表/误删）、`_emit` 必须且只需 1 个 `UnicodeEncodeError` handler（正向断言）。

### 8.3 验证三件套

| 项 | 结果 |
|---|---|
| `py_compile`（脚本 + 新测试） | **OK / OK** |
| `ruff check`（脚本） | 基线（备份）已有 1 项 `E402`（`sys.path.insert` 后 import 的设计态必需）；修复后**同为 1 项 E402 ⇒ 零新增**（曾出现 I001，已通过把 `_emit` 定义移到 `main()` 前消除，未用 `--fix`） |
| `ruff check`（新测试） | **All checks passed** |
| 定向测试 | **37 passed**（新 3 项 + `test_oc_guard_hardening` / `test_intelligent_decision_automation` / `test_oc_apply_history` / `test_first_night_gaps_fix`）；O-8 零写入哨兵硬失败 **0** |
| 定向三锁 | `test_o59` + `test_o81` + `test_production_write_isolation.py` ⇒ **72 passed**（六锁未回归） |
| `pre_deploy_smoke.py` | **exit 0**，6 组全过（pkl 兼容 / O-30 零影响 / 形态 v2 / 阻尼收缩 / selection_bias / OC 双门不变量） |
| 全量 `pytest tests/unit` | `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000` + `--basetemp` 真实绝对路径 + UTF8 ⇒ **2782 passed / 3 skipped / 287 warnings / EXIT=0**（479.33s）；O-8 零写入哨兵硬失败 **0** / 共享写槽追加 3 |
| 收尾 drift | **exit 0**：`已跟踪改动 28（.py 1，生产路径 .py 0）`、未跟踪 1、`启动前已改动 0 个生产 .py`、`已进入生产: 否` |
| 红线 | 未篡改开奖/预测、未删 backups、未 push、未动审计文件、未重启 guard/keepalive/审计 schtasks、未弱化 contract-lock、**未自动 commit 工作树**（唯一例外 §3.6 已单独执行） |

⛔ **两项 .py 改动未入库**（`M scripts/run_oc_apply.py` + `?? tests/unit/test_oc_apply_console_encoding.py`），系红线「自动化定时 commit 工作树」约束；按 §7「改 .py 默认下周期生效」，**22:00 新进程加载生效**，登记建议人工确认。复检自身零写入 `logs/`：近 20min 变更文件全部是生产脚本/常驻进程自写（sentinel/dq/pvoted/cost/learning_artifact_commit/system.log/guard.log/cycle_sentinel.log），探针输出全部落 `%TEMP%`。

## 9 观察项 / 下轮必查（10 条；编号以 MEMORY.md §0/§1 为真源，未造新号）

| # | 项目 | 本轮实测 | 分级 |
|---|---|---|---|
| ① | **O-132** ΣP 越上界 | **中断后复发且扩散**：11-08 五位全 IN → 本轮 **wan .8768 / bai .8785 / ge .8830 三位越 0.87**（qian .8477 / shi .8541 IN）；恒等式逐位吻合、越界位随 SWB 窗口轮换；⛔ **根因行号再漂移**，第二命令实测 `enhanced_predictor.py:2594`(定义)/`:3358`(α_max=0.20)/`:3367`(`_snap_after_swb`)/`:3621`(trace 注入)，旧 `2595/3365-3368/3457-3464/3483` 作废；`baselines/predict-delta0.json` 仍缺回放+正反用例 | **立项不实施**：判据/展示语义类，不改门限 |
| ② | pvoted | n=**81** / `p_fwer=0.0713`（上轮 80/0.0596），继续出界 | n<100 维持不立项 |
| ③ | O-129 | 已关闭 | 勿再查 |
| ④ | test_o59 六锁 | 定向三锁 **72 passed**、全量 2782 passed 覆盖；新静态锁 3 passed | 通过 |
| ⑤ | O-35 / 双推理 | C5 期 `2026299`、`n_matched=5/5`、整体 `max|Δp|=0`；最薄 **qian 2.380e-03**（连续 2 轮相同）；本轮无 `margin(1/2)=0` 并列位，shi 3.100e-04 最薄次之 | 通过 |
| ⑥ | restart / 计划任务 | 23:01 翻转 cap **1/6**、跨零点未翻、defer 五字段齐；7 项齐，**PreCycleAuditGate Result=0**（本轮一次通过，与上轮 Result=2/GATE_BLOCK 不同） | 通过 |
| ⑦ | A 类 commit | 只认 `models/` 显式 JSON，本轮 **`d80f037`**（4 JSON，未 push） | 通过 |
| ⑧ | Top-8 fused | **75 期 / 375 观测 / 286 命中 / p̂=0.762667 / z=−1.8074**、平均名次 **5.5333**、MDE80 **0.057869**（连续 2 轮在 −1.96 带内）；反算 74期 282/0.762162/−1.8196/5.5351、73期 277/0.758904/−1.9628/5.5342、72期 273/0.758333/−1.9764/5.5306 **逐位精确复现** ⇒ 口径=固定起点 2026222 累积窗口 | 只登记，禁「命中 X/5」下结论 |
| ⑨ | 信息哨兵 | n=**75**、主臂 LLR **−12.550**（上轮 −12.280）无跳变；σ 漂移疑似 ratio=0.66 属 `information_sentinel.py:113/:198/:279` 内置诊断（alert=false / watching=[]） | 只报主臂，不宣称信号 |
| ⑩ | **O-62** | selfheal **exit 2** 再现（guard 3824 / keepalive 3552 仍 10-31 启动、未获人工授权；O-81 锁 72 passed 中无回归） | 红线不重启，待人工授权 |

**本轮新归因（禁当新缺陷）**：① 22:45 审计**一次 GATE_PASS**、无 pass1/无 RVR 闭环事件（PreCycleAuditGate Result=0 印证）；② 口径② 唯一 ERROR `pipeline DOWN -> restarting` 属 guard 自愈留痕；③ `_recheck_model_layer_state.py:118` 的文案「**跌破下沿**属展示判据需重定稿」与实际「**越上界**」方向不符 ⇒ **展示语义类，只登记根因 + 候选 patch**（改为「越出带（上/下沿）」），本轮不实施；④ OC 编码缺陷已按真缺陷根治（§8），其修复未入库属红线约束。

**已登记未做（禁当新缺陷）**：O-128c `PARKED_FOR_REPLAY` 收敛、O-126d 逐位 None、`ai_instruction_ledger` 三件套、guard 对确定性错误烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、§8 两项 .py 改动人工确认入库。

## 统计纪律与成本

| 指标 | 值 |
|---|---|
| Top-8 fused | 75 期 / 375 观测 / 286 命中 / p̂ 0.762667 / **z = −1.8074** / 平均名次 **5.5333** / **MDE80 0.057869** |
| O-35 | C5 5/5、`max|Δp| = 0`、最薄 qian 2.380e-03 |
| 真特征工程（`cycle_cost_audit.py --log <path>`） | **1485.3s = 18.9%**（51 次，全量 49 / 命中 2，p50 29.9s；稳态 17–19%） |
| ⛔ 标签纠错 | `FEATURE_ENGINEERING` 14 次 / 11750.6s 实为「训练 6 模型×5 位置」整段，**不得**当特征工程引用 |
| 周期耗时 | **7850.2s**（成本脚本切轮 7852s，7500–9000s 正常带） |

## file:line 实测（第二命令复核）

| 引用 | 内容 |
|---|---|
| `src/app/auto_scheduler_v8.py:4693/:4705/:4707/:4713/:4715` | A1 接线注释 / import / 同进程 `main()` 调用 / `except Exception` / 失败 WARNING |
| `backups/20261109_063120_run_oc_apply.py:299/:304/:306/:308` | 4 处 emoji 字面量（触发点 `:308`） |
| `scripts/run_oc_apply.py:150/:153/:174` | `_RAW_PRINT` / `def _emit` / `def main` |
| `src/core/models/enhanced_predictor.py:2594/:3358/:3367/:3621` | `_apply_short_window_break_blend` / `swb_alpha_max=0.20` / `_snap_after_swb` / `p_after_swb` 注入 |
| `scripts/_recheck_model_layer_state.py:118` | 「跌破下沿」展示文案（方向瑕疵，只登记） |
| `scripts/information_sentinel.py:113/:198/:279` | `sigma_drift_flag` 定义 / 计算 / 「σ 漂移疑似」打印 |
| `scripts/commit_learning_artifacts.py:50/:238` | A 类 5 条显式白名单 / `git commit -F` |

---

*报告生成：2026-11-09 06:45｜主报告 `deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-09.md`；交付副本 `logs/recheck_2026299_20261109.md`；探针输出全部走 `%TEMP%`，复检自身在 `logs/` 零临时文件写入。*

## 附录：完整 diff（git diff -- scripts/run_oc_apply.py，151 行）

```diff
diff --git a/scripts/run_oc_apply.py b/scripts/run_oc_apply.py
index 6d76697..c867121 100644
--- a/scripts/run_oc_apply.py
+++ b/scripts/run_oc_apply.py
@@ -143,10 +143,34 @@ def _load_effect_data(path):
         obj = json.loads(Path(path).read_text(encoding="utf-8"))
         return obj if isinstance(obj, dict) else {}
     except Exception as e:
-        print(f"[WARN] 无法读取 --effect-data {path}: {e}", file=sys.stderr)
+        _emit(f"[WARN] 无法读取 --effect-data {path}: {e}", file=sys.stderr)
         return {}
 
 
+_RAW_PRINT = print  # 内置输出原始引用，作为编码回退的最终落点（避免回退路径递归）
+
+
+def _emit(*args, **kwargs) -> None:
+    """控制台输出统一入口（编码安全，不改任何业务逻辑）。
+
+    根因（2026-11-09 复检实锤）：主链 ``oc_decision_sweep`` 是 import 后**同进程**
+    调用本模块 ``main()``，stdout 继承 Windows 控制台 GBK 编码；展示文案含
+    emoji 时内置输出直接抛 UnicodeEncodeError，整个双门巡检被上层 except 吞成
+    「学习写回双门巡检失败(非阻断)」，``apply_gate_rc`` 恒为 None ⇒ A1 接线从未跑完。
+
+    这里只对**不可编码字符**做 backslashreplace 回退：正常 UTF-8 环境输出逐字不变，
+    GBK 环境把不可编码字符转义为 ASCII 后重发。退出码、写盘、双门判据一律不变。
+    """
+    try:
+        _RAW_PRINT(*args, **kwargs)
+    except UnicodeEncodeError:
+        safe = tuple(
+            a.encode("gbk", "backslashreplace").decode("gbk") if isinstance(a, str) else a
+            for a in args
+        )
+        _RAW_PRINT(*safe, **kwargs)
+
+
 def main(argv=None):
     ap = argparse.ArgumentParser(description="OC apply 闭环离线巡检（默认 dry-run）")
     ap.add_argument("--repo", default=str(_ROOT), help="仓库根目录（默认脚本上级目录）")
@@ -171,14 +195,14 @@ def main(argv=None):
     bus = OcBus(out / "oc_apply_bus.jsonl", mode="w")
     builder = OcStateBuilder(out)
 
-    print("=" * 78)
-    print("OC 真实 apply 闭环离线巡检")
-    print(f"  仓库根 : {repo}")
-    print(f"  输出目录 : {out}")
+    _emit("=" * 78)
+    _emit("OC 真实 apply 闭环离线巡检")
+    _emit(f"  仓库根 : {repo}")
+    _emit(f"  输出目录 : {out}")
     apply_enabled = resolve_apply_enabled(args.apply)
-    print(f"  全局开关 OC_APPLY_ENABLED = {OC_APPLY_ENABLED}")
-    print(f"  本次 apply_enabled(实际) = {apply_enabled}（--apply 只能叠加，不能绕过全局开关）")
-    print("=" * 78)
+    _emit(f"  全局开关 OC_APPLY_ENABLED = {OC_APPLY_ENABLED}")
+    _emit(f"  本次 apply_enabled(实际) = {apply_enabled}（--apply 只能叠加，不能绕过全局开关）")
+    _emit("=" * 78)
 
     findings = collect_learning_actuators(bus, builder, repo)
     # dead_code 是扫描结果而非真实执行器，排除出 apply 循环
@@ -226,7 +250,7 @@ def main(argv=None):
         rows.append((name, passed, res.get("apply_enabled"), applied,
                      (res.get("detail") or {}).get("signal_gate"),
                      (res.get("detail") or {}).get("admission_gate")))
-        print(f"- {name:20s} 双门通过={passed}  apply_enabled={res.get('apply_enabled')}  "
+        _emit(f"- {name:20s} 双门通过={passed}  apply_enabled={res.get('apply_enabled')}  "
               f"applied={applied}  gate2_status={res.get('gate2_status')}")
 
     # ── 产物写回通道自动评估+执行（2026-11-08 客户令「智能决策为主，无需客户拍板」）──
@@ -246,15 +270,15 @@ def main(argv=None):
             if _r.get("evaluated"):
                 rows.append((_art, _r.get("double_gate_passed"), apply_enabled,
                              _r.get("applied"), None, None))
-                print(f"- [写回通道] {_art:24s} 提案={'有' if _r.get('had_proposal') else '无'}  "
+                _emit(f"- [写回通道] {_art:24s} 提案={'有' if _r.get('had_proposal') else '无'}  "
                       f"双门通过={_r.get('double_gate_passed')}  applied={_r.get('applied')}  "
                       f"生产落盘={_r.get('production_applied')}")
             else:
-                print(f"- [写回通道] {_art:24s} 跳过({_r.get('reason') or _r.get('error')})")
+                _emit(f"- [写回通道] {_art:24s} 跳过({_r.get('reason') or _r.get('error')})")
         # 防重复：collect_learning_actuators 扫 logs/ 产物，与 models/ 候选天然不相交
         # （如未来相交，phase-1 与 phase-2 各自的 apply_promotion 独立判门，台账可分辨）
     except Exception as _wb_exc:
-        print(f"[WARN] 写回通道评估异常（非阻断，sweep 继续）: {type(_wb_exc).__name__}:{_wb_exc}",
+        _emit(f"[WARN] 写回通道评估异常（非阻断，sweep 继续）: {type(_wb_exc).__name__}:{_wb_exc}",
               file=sys.stderr)
 
     # ── 落盘（F3：失败不得静默；巡检自身产物不可信 ⇒ 退出码 3）────────────────
@@ -262,7 +286,7 @@ def main(argv=None):
     try:
         bus.flush()
     except Exception as e:
-        print(f"[FAIL] bus.flush() 落盘失败：{e!r}", file=sys.stderr)
+        _emit(f"[FAIL] bus.flush() 落盘失败：{e!r}", file=sys.stderr)
         rc_persist = 3
     try:
         (out / "oc_apply_report.json").write_text(
@@ -270,7 +294,7 @@ def main(argv=None):
             encoding="utf-8",
         )
     except Exception as e:
-        print(f"[FAIL] oc_apply_report.json 落盘失败：{e!r}", file=sys.stderr)
+        _emit(f"[FAIL] oc_apply_report.json 落盘失败：{e!r}", file=sys.stderr)
         rc_persist = 3
 
     # ── W1：追加式历史留存（跨轮可比；与台账 / 零写回校验**解耦**）────────────
@@ -284,30 +308,30 @@ def main(argv=None):
         with (out / HISTORY_REL).open("a", encoding="utf-8") as fh:
             fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
     except Exception as e:
-        print(f"[FAIL] 历史留存落盘失败：{e!r}", file=sys.stderr)
+        _emit(f"[FAIL] 历史留存落盘失败：{e!r}", file=sys.stderr)
         rc_persist = 3
 
-    print("-" * 78)
-    print(f"学习执行器总数 : {len(actuators)}")
-    print(f"双门通过数     : {sum(1 for r in rows if r[1])}")
-    print(f"实际写回(台账) : {applied_count}")
-    print(f"全局开关       : {OC_APPLY_ENABLED}")
+    _emit("-" * 78)
+    _emit(f"学习执行器总数 : {len(actuators)}")
+    _emit(f"双门通过数     : {sum(1 for r in rows if r[1])}")
+    _emit(f"实际写回(台账) : {applied_count}")
+    _emit(f"全局开关       : {OC_APPLY_ENABLED}")
     if not apply_enabled:
         # 零变更纪律校验：显式分支 + 非零退出码（**不用 assert** —— python -O 会剥离 assert）
         violations = _zero_write_violations(applied_count, ledger_path, ledger_size_before)
         if violations:
-            print("❌ 未生效模式出现写回，违反零变更纪律！", file=sys.stderr)
+            _emit("❌ 未生效模式出现写回，违反零变更纪律！", file=sys.stderr)
             for m in violations:
-                print(f"   - {m}", file=sys.stderr)
+                _emit(f"   - {m}", file=sys.stderr)
             return 2                      # 2 = 零写回违约（红线，优先级高于 3）
         why = "dry-run" if not args.apply else "全局开关 OC_APPLY_ENABLED=False"
-        print(f"✅ 零变更纪律校验通过：{why} ⇒ 无任何写回（生产预测/台账均未改动）。")
+        _emit(f"✅ 零变更纪律校验通过：{why} ⇒ 无任何写回（生产预测/台账均未改动）。")
         if args.apply:
-            print("ℹ️  已指定 --apply，但代码级全局开关未开启 ⇒ 不写台账（红线：禁止绕过开关）。")
+            _emit("ℹ️  已指定 --apply，但代码级全局开关未开启 ⇒ 不写台账（红线：禁止绕过开关）。")
     else:
-        print("ℹ️  --apply 模式：双门通过者自动生效（晋升台账 + 产物落盘，proposed 驱动可回退；"
+        _emit("ℹ️  --apply 模式：双门通过者自动生效（晋升台账 + 产物落盘，proposed 驱动可回退；"
               "2026-11-08 客户令：智能决策为主，无人工确认环节）。")
-    print("=" * 78)
+    _emit("=" * 78)
     return rc_persist                    # 3 = 巡检产物落盘失败；0 = 全绿
 
 
```
