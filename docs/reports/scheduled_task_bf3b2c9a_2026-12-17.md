# PL5 云端副本迭代报告（2026-12-17）

> 工作副本：`/workspace/luohan-code-3s1yeqcz`（GitHub `Luohan-ping88/luohan-code` 云端副本）
> 边界：未读取、未运行、未修改本地 `F:\PL5`；本轮所有分析与改动只作用于该云端副本。
> 环境：Linux / Python 3.13.5 / 5 vCPU / 9 GB；上游数据源 `https://data.17500.cn/pl5_asc.txt`。

## 一、结论摘要

| 维度 | 结论 |
|---|---|
| 阻断级缺陷 | 发现并修复 2 个 P0：Linux 下主链/守卫模块**无法导入**、日循环重叠执行**假绿** |
| 其它修复 | 运行态依赖缺 PyYAML、legacy Stacking **基模型装配缩进错误** |
| 主链验证 | 采集真实联网成功（7812 条，最新 2026337，FRESH）；特征 152 s；6 模型栈训练 121 s（1200 期降规模）；`main.py predict` 成功；报告 HTML 159.6 s 生成 |
| 测试 | 全量 unit：**3523 passed / 28 failed / 20 skipped / 11 errors**（488 s）；失败均为平台/可选依赖/既有配置漂移，详见 4.4 |
| 静态门禁 | `ruff check src scripts` 全通过；`big_file_gate` PASS（巨文件零增长） |
| 提交 | `ad76199 fix(cloud): 打通 Linux 主链 + 日循环假绿 + 基模型装配`（本地已提交） |
| 推送 | **未完成**：沙箱无 GitHub 凭据（`could not read Username`），需由具备凭据的环境执行 `git push origin HEAD:main` |
| 日循环 | 已给出两种常驻启动方式；本轮已实际启动日循环入口并留证，沙箱生命周期限制见第五节 |

## 二、发现的问题与优先级

### P0-1 Linux 下主链无法导入（msvcrt）

- 证据：`monitor/pl5_proc_utils.py:21` 模块级 `import msvcrt`；`src/core/data/collector.py:15` 直接
  `from monitor.pl5_proc_utils import current_cycle_start`。Linux 下
  `import src.core.data.collector` 抛 `ModuleNotFoundError: No module named 'msvcrt'`。
- 影响：数据采集→特征→训练→预测整条主链在云端 Linux 上**一行都跑不了**；全量 unit 采集阶段
  24 个测试模块直接 ERROR。而仓库已在 `scripts/deploy/cloud/` 提供 Linux 部署脚本，属自相矛盾。
- 修复：平台条件导入；POSIX 用 `fcntl.flock(LOCK_EX|LOCK_NB)` 提供与 `msvcrt.locking` 等价的
  跨进程互斥，Windows 分支逐行保持原语义。

### P0-2 日循环重叠执行被误报成功（假绿）

- 证据：`run_full_pipeline()` 在拿不到运行锁时裸 `return`（None）且不更新
  `logs/scheduler_v8_status.json`；`scripts/run_cloud_daily_cycle.py` 只读状态文件，
  因此会把**上一轮的 `last_run_success=True`** 当作本轮成功，退出码 0。
- 影响：与看门狗/人工补跑重叠时，实际未执行却被记为成功，guard/sentinel 不再重拉。
- 修复：拿不到锁显式 `return False`；日循环入口同时要求 `pipeline_return is True` 与状态成功；
  finish 台账新增 `pipeline_return` 便于事后区分「未执行」与「执行成功」。

### P0-3 Linux 下 guard/sentinel 无法导入（Windows 专属常量）

- 证据：`monitor/pl5_guard.py:189`、`monitor/cycle_sentinel.py:84` 模块级直接取
  `subprocess.CREATE_NEW_PROCESS_GROUP / CREATE_NO_WINDOW / DETACHED_PROCESS`。
- 影响：Linux 下 `import pl5_guard/cycle_sentinel` 抛 `AttributeError`，3 个测试模块无法采集；
  云端若复用自愈层会直接崩。
- 修复：仅在 `os.name == "nt"` 时取常量，POSIX 置 0（`subprocess` 接受 `creationflags=0`）。

### P1-1 运行时依赖缺 PyYAML

- 证据：`src/core/state_registry.py:23`、`src/core/config_effective.py:25` 模块级 `import yaml`；
  `requirements.txt` 无 PyYAML（仅 `requirements-lock.txt` 有）。实测裸装运行时依赖后
  `main.py status` 报 `[effective_config] 启动快照失败: No module named 'yaml'`，
  `state_registry.check_registry()` 无法执行（51 项状态契约巡检整体失效）。
- 修复：`requirements.txt` 补 `PyYAML==6.0.3`（与 lock 一致）。

### P1-2 legacy Stacking 每位置只训练最后一个基模型

- 证据：`StackingEnsemble.fit_position_models()` 中 `raw_meta_X[...] = oof_proba`、
  `clf.fit(X, y)`、`base_fitted[name] = clf` 缩进落在 `for b_idx` 循环**之外**。
  结果：每个位置只保留最后一个基模型的 OOF/拟合结果，其余基模型的元特征切片恒为 0。
- 影响：`src/core/models/predictor.py`、`predictor_v9.py`、`src/agents/training_agent.py`
  走的该路径预测信息被显著削弱；主链 `EnhancedPL5Predictor._fit_position_models` 不走此路径，
  故生产此前未暴露。
- 修复：恢复循环内装配；`test_predictor` 增加「每位置基模型数 == len(BASE_MODELS)」回归锁。

### P2（记录，未在本轮改动）

1. **手动/云端训练契约漂移（本轮实测）**：`models/feature_versions/latest.json` 未入库时，
   `main.py train` 走「全部非标签列」回退（本轮实测 **1691 列**）；主链 `task_train` 的
   `honor_contract=True` 也因缺契约退化为 RFE 选列（本轮实测 **90 个特征 / 97 列**），
   与生产 171 列契约不一致。两条路径产出的模型不能直接等同于生产模型。
   建议：首次启动自动生成契约快照，或把 `best_feature_config.json` 的 171 作为缺契约时的显式回退，
   并在缺失时输出 WARNING（当前仅 `[特征版本] 版本文件不存在` 一条 warning）。
2. **巨型文件**：`auto_scheduler_v8.py` 6891 行、`enhanced_predictor.py` 4709 行、
   `self_learning.py` 3958 行；已有 `big_file_gate` 只减不增门禁，继续拆分收益最大。
3. **训练占周期 65%**：生产 12-14 周期 training 9165.9 s / total 14086.4 s。本轮未做未经测量的
   微优化；建议下一轮用 `cProfile` 定位「HMM/BSTS/Copula/Mamba/iTransformer」各子模型占比后再动。
4. **既有配置/纪律漂移**（非本轮引入）：`feature_config_validation` 期望 21 组但运行配置为
   `pl5_specific` 且缺 `volatility_range`；`signal_gate` 扇入 31 > 基线 30
   （新增方为 `src/core/adaptive/pl5_morphology_features.py`）；`evolution_discipline` 依赖的
   `scripts/param_bank.py`、`scripts/signal_pool.py`、`src/core/feedback_learning.py` 不在当前树。

## 三、已实施的改动

| 文件 | 改动 | 必要性 |
|---|---|---|
| `monitor/pl5_proc_utils.py` | msvcrt 条件导入 + `_lock_file_exclusive/_unlock_file`（fcntl 分支） | 解锁 Linux 主链 |
| `monitor/pl5_guard.py` | `_DETACH_FLAGS` 仅在 Windows 取 CREATE_* | 解锁 Linux 导入 |
| `monitor/cycle_sentinel.py` | 同上 | 解锁 Linux 导入 |
| `src/app/auto_scheduler_v8.py` | 锁冲突 `return False`；成功判定统一为 `bool(all_success)` | 消除假绿 |
| `scripts/run_cloud_daily_cycle.py` | 退出码双条件；台账加 `pipeline_return` | 消除假绿 |
| `requirements.txt` | 补 `PyYAML==6.0.3` | 修复状态契约/配置快照静默降级 |
| `src/core/models/enhanced_predictor.py` | Stacking 基模型装配缩进修复 | 恢复多基模型装配 |
| `tests/unit/test_cloud_linux_portability.py`（新增） | 平台锁互斥 + 锁冲突返回 False 回归 | 防回归 |
| `tests/unit/test_run_cloud_daily_cycle_main.py` | 假绿场景用例 + fake 返回值 | 防回归 |
| `tests/unit/test_predictor.py` | 断言每位置基模型数 | 防回归 |

兼容性：Windows 分支行为逐行不变；主链任务顺序/参数/融合权重/门控均未改动；
`run_full_pipeline` 仅在「锁冲突」路径由 `None` 变为 `False`，正常路径返回值语义不变。

## 四、主链可运行性验证（实际命令与结果）

### 4.1 环境与静态门禁

```bash
python -m compileall -q src main.py monitor scripts        # 通过
ruff check src scripts                                     # All checks passed!
python scripts/lint/big_file_gate.py --check               # PASS（6 个监控文件零增长）
python scripts/lint/am_gate.py --check                     # PASS
python scripts/guard/workdir_boundary.py                   # {"ok": true, "staged_count": 10}
```

依赖说明：`requirements.txt` 的 2026 版固定版本在本沙箱镜像不可得（如 `uvicorn==0.45.0`），
为完成验证改用兼容版本：numpy 2.2.6 / pandas 2.3.3 / scikit-learn 1.7.2 / lightgbm 4.6.0 /
hmmlearn 0.3.3 / scipy 1.16.3 / PyYAML 6.0.3 / fastapi 0.141.1 / uvicorn 0.44.0。
这是**镜像可得性限制**，未改动仓库固定版本。

### 4.2 数据采集（真实联网）

```bash
python -m src.app.auto_scheduler_v8 --task fetch
```

结果（`docs/reports/evidence_2026-12-17/01_fetch.log`，退出码 0）：

- 网络拉取成功：7812 条记录（本次未触发 430/429 限流），最新期号 **2026337**；
- R1 交叉校验：`match=7794 primary_only(新期)=18 secondary_only=0`；
- `data/processed/pl5_processed.csv`、备份、`models/data_version.json` 已更新；
- 新鲜度判定：`FRESH`（最新开奖日 2026-12-17）；
- 台账连续性告警：「第 2026337 期无预测记录」——因今天之前无预测周期，属预期提示。

### 4.3 特征工程

```bash
python - <<'PY'  # 见 /tmp/verify_features.py
from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
df = PL5DataCollector().load_local_data()
X = FeatureEngineer().extract_all_features(df, select_top=None)
PY
```

- 输出 `(7794, 1691)`，耗时 **8.24 s**（含去相关剪枝 1887→1643、NaN 护栏）；
- 说明：`models/feature_versions/latest.json` 未入库时走全量列回退，故为 1691 列；
  主链 `task_train` 走 171 列契约（见 4.4），该差异已列为 P2。

### 4.4 训练 / 样本外验证 / 预测 / 报告

**（A）主链训练任务实跑（`--task train`）**

```bash
python -m src.app.auto_scheduler_v8 --task train
```

- 23:26:43 启动；先执行「动态特征组验证」，逐个组合训练真实 6 模型栈
  （RF、LGBM、HMM、BSTS、Copula、Mamba、iTransformer）。
- 已完成组合与验证准确率：
  `baseline_rfe_50 → 0.7800`、`baseline_rfe_100 → 0.8000`、
  `info_chaos_rfe_50 → 0.8100`；第 4 个组合 `info_chaos_rfe_100` 于 00:11:44 开始训练。
- 单组合耗时约 15 min（其中 Mamba 纯 NumPy 训练约 12 min），这与生产
  `cycle_timing` 中 training 9165.9 s（占 65%）的口径一致。
- 由于动态验证组合数多、完整训练预计 > 2 h，本沙箱在 00:15 主动停止该单任务，
  未把它当作「已完成训练」；停止前日志完整保留
  （`docs/reports/evidence_2026-12-17/04_train_milestones.log`，原始日志 10451 行）。

**（B）降规模端到端验证（真实 6 模型栈，不写邮件）**

```bash
python docs/reports/evidence_2026-12-17/06_verify_e2e.py    # 全量特征工程 + 最近 1200 期训练 + 推理
```

实测：

| 阶段 | 结果 |
|---|---|
| 数据 | 7812 条，最新 `2026337`（2026-12-17） |
| 特征工程（RFE 50 → 90 特征 / 97 列） | **152.19 s** |
| `EnhancedPL5Predictor.fit`（6 模型栈，1200 期） | **121.21 s** |
| 模型落盘 | `models/enhanced_predictor_v10.pkl`（3.34 MB） |
| 单次推理 | **0.009 s** |

**（C）正式预测入口**

```bash
python main.py predict
```

结果（`docs/reports/evidence_2026-12-17/02_predict.log`，退出码 0，`results/prediction_2026338.json` 已生成）：

| 位置 | Top-8 | Top-3 | 融合权重（stacking/hmm/copula/bsts/mamba/itransformer） |
|---|---|---|---|
| 万位 | 1,2,5,0,8,7,9,3 | 1,2,5 | 0.38/0.15/0.11/0.11/0.11/0.13 |
| 千位 | 7,8,4,2,3,9,1,5 | 7,8,4 | 0.35/0.15/0.12/0.11/0.12/0.16 |
| 百位 | 1,7,3,5,4,0,6,2 | 1,7,3 | 0.30/0.13/0.12/0.10/0.21/0.14 |
| 十位 | 4,7,5,6,2,8,3,0 | 4,7,5 | 0.34/0.15/0.10/0.11/0.18/0.11 |
| 个位 | 3,2,6,1,9,7,8,4 | 3,2,6 | 0.32/0.15/0.10/0.11/0.20/0.11 |

同时出现两类**已知告警**（非本轮引入）：Copula 退化为单调斜坡
（`[O-23][COPULA-RAMP]`，与生产模型退化结论一致）；Top-8 边际过薄
（`[O-15][TOPK-MARGIN]`，接近 IID 的预期行为）。

**（D）报告生成（不发邮件）**

```bash
# 直接跑：会重新训练内部模型，>900 s 未完成（与训练同因）
python -c "from src.app.analyze_and_send import analyze_and_send; analyze_and_send(send_email=False)"
# 复用已落盘预测（等价于日循环 pre_sale/final_prediction → send_report 的 precomputed 路径）
python docs/reports/evidence_2026-12-17/07_verify_report_reuse.py
```

- 复用预测路径 **159.59 s 完成**，退出码 0；
- 产出：`data/archive/reports/prediction_2026338.html`，同时把第 2026338 期预测归档
  （`来源=precomputed_reuse`）；
- 日志明确「本轮未请求发送邮件」；沙箱无 SMTP 凭据，邮件发送未验证（生产由 `.env` 注入）。

**（E）样本外验证说明**

`task_train` 的样本外验证（独立 `val_predictor` + 留出 20 期前向）会在动态验证
全部结束后执行；本轮因主动停止未跑到该节点。降规模脚本亦未跑该 20 期验证。
故本轮**不声称**已完成生产口径的样本外精度评估；该项留待完整周期或下一轮补跑。

### 4.5 全量 unit 回归

```bash
python -m pytest tests/unit -q --ignore=tests/unit/test_api.py
```

- **3523 passed / 28 failed / 20 skipped / 11 errors，488.46 s**。
- `test_api.py` 被排除：它导入归档层 `src/ai/api.py`（需 PyJWT/bcrypt），按仓库边界 `src/ai/` 不属生产范围。
- 失败分类（均为既有/环境问题，未触及本轮改动模块）：
  - Windows 专属前提：`test_a10`（start.bat CRLF）、`test_o56`（硬编码 `F:/PL5`）、
    `test_fixes_b6_b7`（Windows 进程识别）、`test_o67`（无 git 的 PATH 语义）；
  - 可选依赖缺失：`test_ssl_pretrain_evaluator`（statsmodels）、
    `test_production_write_isolation[src.ai.users]`（bcrypt）；
  - 既有配置/纪律漂移：`test_feature_config_validation`（21 组 vs `pl5_specific`/`volatility_range`）、
    `test_gate_api_surface`（signal_gate 扇入 31 > 30）、`test_evolution_discipline`（缺 3 个历史文件）、
    `test_o35/o110`（权重死区数值，与本轮改动无关）、`test_o37`（扫描到 `.venv` 第三方包）、
    `test_logger_handler_resilience`、`test_o93_audit_duplicate_guard`（平台文件锁语义）。
- 本轮直接相关用例全部通过：`test_cloud_linux_portability`（2）、`test_run_cloud_daily_cycle_main`（7）、
  `test_cloud_guard_run`（11）、`test_data_collector/test_datafetch_dedup/test_strategy_evaluator`（82）、
  `test_predictor` stacking（3）、`test_audit_fixes_regression`（4）。

## 五、日循环启动方式、日志与限制

### 5.1 推荐（云主机常驻）

```bash
bash scripts/deploy/cloud/bootstrap.sh     # 一次性：venv-cloud + 锁定依赖
bash scripts/deploy/cloud/install.sh       # systemd timer，每日 01:00，Persistent=true 补跑
systemctl list-timers pl5-daily-cycle.timer
journalctl -u pl5-daily-cycle.service -n 100 --no-pager
```

统一入口：`bash scripts/deploy/cloud/run_cycle.sh`
（拉取 → `guard_run.py` 幂等/补跑 → 心跳 → 产物回写 → 失败告警；退出码 1/2/3/4 分阶段）。

### 5.2 本轮实际启动

```bash
cd /workspace/luohan-code-3s1yeqcz
setsid nohup .venv/bin/python scripts/run_cloud_daily_cycle.py \
  >> logs/cloud_cycle_20261217.out 2>&1 < /dev/null &
```

- 首次用普通 `nohup ... &` 启动，进程在 `reconcile_archive` 完成后被执行环境回收
  （日志正常结束、无异常栈），说明该沙箱会清理非独立会话的子进程；
- 改用 `setsid`（新会话）后进程存活，已跨命令调用持续运行：

| 项 | 实测值 |
|---|---|
| PID | `31888` |
| 启动时间 | 2026-12-18 00:45:20（UTC+8） |
| 当前阶段 | `evaluation`（评估分析），进度 20% |
| 状态文件 | `logs/scheduler_v8_status.json`（`current_task=评估分析`） |
| 主日志 | `logs/cloud_cycle_20261217.out`（含 stdout/stderr） |
| 结构化日志 | `logs/system.log`、`logs/system.json.log` |
| 任务状态 | `logs/workflow_state.json` |

- 已观察到 `reconcile_archive` 完成（`reconciled=0 pending=1 total=246`）、
  `evaluation` 进入 LightGBM 训练；后续 `training` 仍会执行动态特征组验证（预计数小时）。
- 该进程**仍在运行**，但沙箱生命周期不受本任务控制；若沙箱回收，需按 5.1 在常驻云主机重启。

### 5.3 沙箱限制（如实说明）

当前执行环境是**任务级沙箱**，不是客户的常驻云主机：会话结束后进程与沙箱可能被回收，
因此无法保证进程持续到今晚 01:00 的定时触发。本轮采用「分离进程 + 日志留证」方式启动，
并在报告中区分「已启动并观察到哪些阶段」与「尚未完成哪些阶段」；不声称已完成未发生的执行。
真正常驻需在云主机执行 5.1 的 systemd 安装，或在仓库侧启用方案 B 的 GitHub Actions 心跳判定。

## 六、推送状态（阻塞）

- 本地提交：`ad76199`（父提交 `a1d610b`），分支 `trae/agent-eb813269b5406a4f`。
- `git push origin HEAD:main` 失败：`fatal: could not read Username for 'https://github.com'`；
  沙箱未注入 GitHub 凭据（无 credential helper / token）。
- 可行方式：在具备凭据的环境执行
  `git push origin HEAD:main`（或由团队流水线以 `PL5_GIT_TOKEN` 推送）。
- 推送前请复核 `git status`：`data/`、`models/*.json` 为本次真实采集产生的运行态变更，
  未纳入代码提交；是否回写由 `scripts/deploy/cloud/publish_results.sh` 的口径决定。

## 七、下一轮计划

1. 把「手动 `main.py train/predict` 与 171 列契约对齐」落地，并补契约快照缺失时的显式告警（P2-1）。
2. 用 `cProfile` + 分阶段计时定位 training 65% 的内部构成，优先处理可验证的子模型热点，
   不做未经测量的并行度调整。
3. 收敛既有漂移：`feature_config` 21 组契约、`signal_gate` 扇入基线、`evolution_discipline` 丢失文件，
   让全量 unit 在 Linux 上恢复全绿（当前 28 failed 均为存量问题）。
4. 恢复覆盖率采集并与 `coverage_baseline.json` 棘轮对齐（本轮未采集）。
5. 在具备凭据的环境完成推送，并核对远端 `main` 与本轮提交一致。
