# PL5 云端副本 · 结构与代码质量评审（2026-12-18）

> 对象：`Luohan-ping88/luohan-code` 云端副本（`/workspace/luohan-code-yhnzevwi`，`main`）。
> 本轮只读分析 + 已在副本内落地的改动；未访问、未回写本地 `F:\PL5`。
> 所有数字均给出可复核来源；无法测量的项目如实标注。

## 0. 结论摘要

1. **主链路云端可运行性存在硬阻断**：`monitor/pl5_proc_utils.py` 模块级 `import msvcrt`
   使 POSIX 下整条数据链（`src/core/data/collector.py`）无法导入 → 本轮已修（`fcntl` 分支）。
2. **漂移检测的 KS 通道是永久 no-op**：KS 与自身比较，恒 0.0，且 `ks_threshold`
   配置键从未被消费 → 本轮已修（分箱 CDF 还原 + 分辨率修正阈值），有前后对照证据。
3. **校准熔断缺少"连续监看"的统计保证**：固定阈值 + 每日重复看窗口，没有误报率上界。
   → 本轮自主构造 SAVCE（顺序校准 e-process），给出 Ville 保证并以真实归档完成举证；
   仅观测、不参与 halt。
4. 结构性债务集中在：巨型文件（74 个 >600 行，最大 6891 行）、重复实现（两套漂移检测）、
   1325 处 `except Exception`、入口重复、`scripts/` 72.9k 行一次性脚本无归档策略。

## 1. 模块地图与主链调用链

```
main.py / pl5_daily.py / scripts/run_cloud_daily_cycle.py
        └─ AutoSchedulerV8.run_full_pipeline()
             ├─ data_fetch        src/core/data/collector.py（HTTP 17500 / 本地 raw）
             ├─ reconcile_archive src/core/evaluation/*（对账 + 校准矩阵 refit）
             ├─ evaluation        评估/Brier/ECE/覆盖
             ├─ optimization      超参/权重/特征选择
             ├─ training          src/core/models/enhanced_predictor.py（6 模型融合）
             ├─ self_evolve       src/core/adaptive/engine.py
             │     ├─ DriftDetector（PSI/KS/KL/JS）      ← 本轮修复 KS
             │     ├─ AdaptiveLRController / StrategyAdaptor / SuperLearning
             ├─ *_prediction_verification（三次预测验证）
             ├─ deep_strategy_optimization / prediction_preview / final_prediction
             ├─ pre_sale_prediction → send_report（calibration_drift_guard 熔断）← 本轮接入 SAVCE 观测
             └─ 挂载任务：research_sweep / signal_gate / horizon_drift / OC / M2 影子 / 学习产物
```

数据流：`data/raw/pl5_history.txt`（7813 期，本轮 data_fetch 实抓）→ `data/processed`
→ 特征（生产契约 171 列）→ `models/*.pkl` → `data/archive/prediction_archive.json`
→ `data/archive/reports/email_*.html` + `deliverables/supervisory/*.md`。

## 2. 量化画像（可复核）

| 指标 | 数值 | 来源 |
|---|---|---|
| Python 文件 / 行数（src） | 358 / 146,538 | `find src -name '*.py' -exec wc -l {} +` |
| 分目录行数 | core 99,835 / app 13,857 / tools 9,041 / agents 5,896 / research 3,674 | 同上 |
|  >600 行文件 | 74 个 | `find src -name '*.py' -exec wc -l` |
| 最大文件 | `auto_scheduler_v8.py` 6,891；`enhanced_predictor.py` 4,709；`self_learning.py` 3,958 | wc -l |
| `except Exception` | 1,325 处 | `grep -rn` |
| 测试文件 / 行数 | 323 / 69,429 | `find tests` |
| 一次性脚本 | `scripts/` 72,884 行 | wc -l |
| CI 门禁范围 | ruff + big_file_gate 只覆盖 `src` + `scripts`（不含 tests / monitor） | `.github/workflows/ci-cd.yml` |
| 配置/状态膨胀 | `config/` 27 个文件（含 25,954 B scheduler、20,247 B state_registry） | `ls config` |

## 3. 问题清单（问题 → 影响 → 建议 → 优先级）

### P0-1 ｜POSIX 下数据链不可导入（已修）
- **问题**：`monitor/pl5_proc_utils.py:21` 模块级 `import msvcrt`（Windows-only）。
- **影响**：`src/core/data/collector.py` 依赖该模块 → Linux 云端副本上 `ImportError`，
  e2e 测试无法收集（实测 `ModuleNotFoundError: No module named 'msvcrt'`），主链路不可运行。
- **建议/落地**：按平台探测 `msvcrt` / `fcntl`，互斥锁语义保持一致（`_lock_acquire_nb` /
  `_lock_release`），并用真实子进程验证互斥未退化。
- **优先级**：P0（阻塞）。

### P0-2 ｜依赖版本漂移导致 e2e 假失败（环境面）
- **问题**：`requirements.txt` 的部分 pin（如 `uvicorn==0.45.0`）在镜像/ Python 3.13 下不存在；
  装"最新可用"会拿到 pandas 3.0.5，测试报 `ValueError: underlying array is read-only`（Copy-on-Write）。
- **影响**：云端副本自建环境时 e2e 5 项失败，容易被误判为代码回归。
- **建议**：云端用 Python 3.12 + `requirements-lock.txt`；或在 CI 增加"`import + main status` 冒烟"
  与 `pandas<3` 上限；把云端实测可用组合写入部署说明。
- **优先级**：P0（环境可复现性）。

### P1-1 ｜Windows-only 监控模块阻碍云端测试（未修，建议单独立项）
- **问题**：`monitor/cycle_sentinel.py:84`、`monitor/pl5_guard.py:189` 在模块级取
  `subprocess.CREATE_NEW_PROCESS_GROUP` 等 Windows 常量；POSIX 上导入即 `AttributeError`。
- **影响**：`tests/unit/test_restart_cap.py` 等监控用例在云端不可收集；云端无法启用守护链。
- **建议**：仿照 `scripts/cloud/guard_run.py` 做平台分支（`os.name == "nt"`），
  POSIX 用 `start_new_session=True`；同时把 monitor 纳入 CI 的 ruff 门禁。
- **优先级**：P1。

### P1-2 ｜KS 漂移通道永久 no-op（已修）
- **问题**：`DriftDetector.detect` 里 `rq = col`（残留 `if False`），对自身做
  `ks_2samp(col, rq)` → KS 恒 0.0；`drift_detection.ks_threshold` 是死键。
- **影响**：漂移报告中的 KS 字段没有任何信息量；配置项给人"已生效"的错觉。
- **建议/落地**：用基线已存的 `edges+hist` 还原分段线性参考 CDF，计算单样本 KS；
  判定阈值 = `ks_threshold + 1/(2·n_bins)`（补偿分箱还原分辨率），并在报告中汇总
  `max_ks / ks_flagged_count`。前后证据见 `docs/reports/drift_ks_before_after_2026-12-18.json`。
- **优先级**：P1。

### P1-3 ｜校准熔断缺乏连续监看的误报保证（已提供观测方案）
- **问题**：`calibration_drift_guard` 用固定阈值（ECE 0.09 / 覆盖容差 0.06），
  每日对同一窗口重复"看"，但阈值没有对应的 α 保证。
- **影响**：阈值是经验值；窗口/频次变化会改变实际误报率，无法给出统计承诺。
- **建议/落地**：新增 SAVCE（顺序 e-process）作为**观测通道**：Ville 保证
  `P(∃t: K_t ≥ 20) ≤ 0.05`，逐日增量、幂等回放；不改变 halt、不影响预测。
- **优先级**：P1（已完成观测闭环，转正式门控需单独评审）。

### P1-4 ｜重复实现：两套漂移检测
- **问题**：`src/core/adaptive/drift_detector.py`（PSI/KS/KL/JS）与
  `src/core/features/feature_support.py::FeatureDriftDetector`（PSI/Z）职责重叠，
  另有 `src/core/monitoring/psi.py`。
- **影响**：阈值语义、分箱口径、告警口径三处漂移；修改一处不影响另一处。
- **建议**：明确"特征级漂移"与"自进化级漂移"的边界，抽公共分箱/PSI 纯函数；
  用契约测试锁定两侧输出字段。**优先级**：P1。

### P1-5 ｜巨型文件与低内聚
- **问题**：6,891 行的调度器 + 4,709 行预测器 + 3,958 行自学习；74 个文件 >600 行。
- **影响**：改动面大、审查成本高、并行开发冲突；big_file_gate 只能"只减不增"。
- **建议**：按"任务处理器 / 融合权重 / 序列模型"继续外移；先做无行为变化的纯函数抽取，
  每步配 golden 等价性测试。**优先级**：P1。

### P1-6 ｜`except Exception` 面广（1,325 处）
- **问题**：绝大多数已带日志留痕（前期治理成果），但仍有"吞掉后继续"的路径。
- **影响**：故障可观测性依赖日志纪律，缺少结构化错误码/计数。
- **建议**：给关键路径（数据、训练、发信、归档）定义错误码并计数；
  对 `pass`/`return None` 的静默点做定向复核。**优先级**：P1。

### P2-1 ｜入口重复
- **问题**：`main.py`、`pl5_daily.py`（隐蔽入口）、`pl5_launcher.py`、`launch_simple.py`、
  `start_*.bat`（5 个）、`scripts/run_cloud_daily_cycle.py`、`start_sentinel.py` 并存。
- **影响**：运维口径不唯一，"到底哪个入口是生产"需要读文档才知道。
- **建议**：在 README/部署文档固化"生产入口 = 计划任务 → run_cloud_daily_cycle.py"，
  其余标注用途与弃用状态。**优先级**：P2。

### P2-2 ｜`scripts/` 一次性脚本无归档策略
- **问题**：72.9k 行脚本，多为一次性审计/回放（含日期命名）。
- **影响**：检索成本高、误用风险（部分脚本会写生产目录）。
- **建议**：按 `scripts/{deploy,lint,guard,analysis,legacy}` 分层；一次性脚本移入
  `scripts/legacy/` 并在 README 标注只读。**优先级**：P2。

### P2-3 ｜配置与运行态状态文件膨胀
- **问题**：`config/` 27 个文件 + `models/` 数十个 JSON 状态；`state_registry.yaml` 20KB。
- **影响**：状态契约散落，新增字段易漏登记。
- **建议**：延续既有 `state_registry.yaml` + 归档元数据登记表，把新增状态字段纳入契约测试。
  **优先级**：P2。

## 4. 本轮已实施改动

| 文件 | 改动 | 性质 |
|---|---|---|
| `monitor/pl5_proc_utils.py` | msvcrt/fcntl 双平台锁 + 空文件写 1 字节 | P0 修复 |
| `src/core/adaptive/drift_detector.py` | KS 通道真实化 + 分辨率修正阈值 + 报告汇总 + 分箱边界复用 | P1 修复 |
| `src/core/monitoring/calibration_eprocess.py` | 新增 SAVCE 顺序 e-process（纯函数、状态幂等） | 自主创新 |
| `src/core/monitor/calibration_drift_guard.py` | 接入 e-process 观测字段（不改 halt） | 观测接线 |
| `src/app/tasks/reporting.py` | 传入 e-process 状态路径 + 日志 | 观测接线 |
| `scripts/analysis/savce_evidence.py` | 举证脚本（鞅/Ville/功效/真实数据） | 举证 |
| `scripts/analysis/drift_ks_evidence.py` | KS before/after 举证脚本 | 举证 |
| `tests/unit/*` | 3 个新测试文件（22 例）+ 复用既有自进化/熔断用例 | 护栏 |

## 5. 验证结果

| 项 | 结果 |
|---|---|
| 聚焦回归（golden + 跨周期 + e2e） | **23 passed**（与基线 23 一致；修复前 e2e 无法收集） |
| 新增/受影响单测 | **38 passed**（e-process 15 / KS 5 / 锁 2 / 自进化 6 / 熔断等 10） |
| ruff（改动文件） | 新增/修改文件 **All checks passed**；`pl5_proc_utils.py` 12 项均为存量问题（基线 13 项，未新增） |
| big_file_gate | **PASS**（无增长、无新巨文件） |
| workdir_boundary | `{"ok": true, "staged_count": 0, "errors": []}` |
| 日循环 | 已在云端副本启动（见当日报告第 7 节） |

## 6. 分阶段建议（下一轮起的执行顺序）

1. **P0**：固化云端可复现环境（Python 3.12 + lock 文件）与 5 分钟冒烟脚本；
   让"下载→依赖→启动→status"一条命令验证。
2. **P1**：`monitor/` 平台化（cycle_sentinel / pl5_guard），使云端监控与监控类单测可用，
   同时把 monitor 纳入 ruff 门禁。
3. **P1**：漂移检测合并（P1-4），以契约测试锁定字段与阈值语义。
4. **P1**：SAVCE 从"观测"走向"影子预警带"——需要先积累 ≥90 天真实 e-value 轨迹，
   再评估是否作为 ECE 熔断的补充（不替换原有阈值）。
5. **P2**：入口与脚本治理（P2-1/P2-2），以及状态契约登记（P2-3）。

> 诚实声明：本评审不构成预测能力提升证据。PL5 近 IID，top1 信号上限约 +0.4~0.8pp；
> 本轮所有改动均不改变预测数值、top-k 排序、融合权重与既有门控阈值。
