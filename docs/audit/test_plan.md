# PL5 系统 — 测试计划（功能 / 性能 / 安全 / 兼容性）

> 配套文档：[技术审计报告 technical_audit_report.md](./technical_audit_report.md)
> 版本：V10.7（本次修复后）
> 目标：验证全面优化后的系统达到预期指标。

---

## 1. 测试策略概览

| 类别 | 目标 | 主要手段 |
|------|------|----------|
| 功能 | 修复点行为正确、流程完整 | 单元测试 + 集成回放 |
| 性能 | 训练/内存/响应在预算内 | 基准计时 + 内存采样 |
| 安全 | 绝不误杀外部进程、无数据泄漏 | 误杀防护用例 + 静态检查 |
| 兼容 | 多 Python 版本 / Windows 路径 / 脚本可启动 | 环境矩阵 + 脚本冒烟 |

---

## 2. 功能测试

### 2.1 进程识别（核心修复 B1）
| 用例 | 输入（模拟 cmdline/cwd） | 期望 |
|------|--------------------------|------|
| PL5 调度器（模块） | `python -m src.app.auto_scheduler_v8`, cwd=F:/PL5 | 识别为 PL5 |
| PL5 监控脚本 | `pythonw monitor/prevent_sleep.py`, cwd=F:/PL5 | 识别为 PL5 |
| 项目内临时脚本 | `python tools/my_adhoc.py`, cwd=F:/PL5 | **不识别**（防误杀） |
| pytest 含子串 | `python -m pytest tests/.../auto_scheduler_v8.py` | **不识别** |
| 他处同名模块 | `C:/Users/me/python -m src.app.auto_scheduler_v8` | **不识别** |
| 命令行含项目路径但非脚本 | `python -c "open('f:/pl5/x')"` | **不识别** |
| 非 python 进程 | `notepad.exe` | **不识别** |

- **停止安全**：`python scripts/deploy/stop_pl5_processes.py --dry-run` 在混合环境下，列杀列表**仅含**本系统进程。
- **PID 二次校验**：构造「PID 复用」场景（原 PID 现为无关进程），确认跳过不杀。

### 2.2 佐证链一致性（D1/D2/D4）
- **D1**：构造 `verification_results` 含 `verification_predictions` 键，断言 `_calculate_verification_consistency` 计入最终佐证（一致性分数变化）。
- **D2**：注入一个任务 `FAILED` 的 `results`，断言 `current_status['last_successful_run']` **不更新**，`last_run_success=False`，`last_failed_tasks` 含该任务。
- **D4**：连续两轮 `run_full_pipeline`（首轮 fresh，次轮 resume），断言首轮开始时 5 个证据文件被清理，续跑轮保留。

### 2.3 动态特征组（2.1）
- 正常路径：`DynamicFeatureValidator` 对候选网格选出最优 `select_top/method`，且 `best_feature_config.json` 格式与预测端一致。
- **失败回退（B5）**：mock 验证全部异常，断言回落 `select_top=100`（非 None）；再断言 `extract_all_features(select_top=100)` 不触发全量特征。
- 指标统一：验证用 top-8 准确率；佐证一致性用 top-3 交集——记录两者 k 差异，确认文档已说明。

### 2.4 日循环集成（2.2）
- 全流程 `--run-once` 冒烟：14 步均执行，状态文件字段完整（`last_run_success` 等）。
- 佐证缺失闸门（建议项）：当 `verification_count < 2` 时，对外预测应降级或标注，断言 `pre_sale_prediction` 行为符合预期。

---

## 3. 性能测试

| 指标 | 基线（修复前） | 验收目标 | 测量方式 |
|------|----------------|----------|----------|
| 特征选择失败时的特征数 | 2000+（全量，OOM 风险） | ≤100（安全上限） | 注入失败，统计 `df_features.shape[1]` |
| HPO 耗时 | ~15min/周期（空转） | 保留但记录「无信号」告警 | 计时 `run_hyperparameter_optimization` |
| 单次预测响应 | — | <2s（单期） | `predict()` 计时 |
| 峰值内存（训练） | 历史 OOM | 单线程下 <可用内存 80% | `psutil.Process.memory_info()` 采样 |
| 日循环单轮总耗时 | — | 记录并环比 | `run_full_pipeline` 计时 |

- **回归**：对比修复前后 `extract_all_features` 在同等数据下的列数与耗时。

---

## 4. 安全测试

- **误杀防护（最高优先）**：在测试机启动若干「诱饵」外部 python 进程（pytest、jupyter kernel、项目内临时脚本），执行 `stop_pl5_processes.py`，断言诱饵进程全部存活、仅 PL5 进程终止。
- **数据泄漏**：HPO/训练使用 `TimeSeriesSplit` 且无 shuffle；静态确认无 `fit` 后泄露测试标签到特征。
- **凭证/路径**：启动脚本无硬编码绝对路径（除项目根动态推断）；`config/` 不含明文密钥（人工核查）。
- **异常不吞**：关键 handler 失败应上抛/记录，不静默返回成功（D2 已加固状态）。

---

## 5. 兼容性测试

| 维度 | 覆盖 |
|------|------|
| Python | 3.12.9 / 3.13.12 各执行 `start.bat` 依赖检查与 `--run-once` 冒烟 |
| 操作系统 | Windows（路径分隔符、GBK 日志、CRLF）；脚本 `chcp 65001` 已设 |
| 启动脚本 | `start.bat` / `start_daemon.bat` / `start_pl5_*.bat` / `stop_service.bat` 均可无错执行 |
| 依赖 | `requirements.txt` 安装后 `import fastapi, uvicorn, numpy, pandas, psutil` 通过 |
| 版本标记 | 各脚本版本号统一为 V10.7（修复不一致） |

---

## 6. 验收门槛（Go / No-Go）

- ✅ **Go**：2.1 全部误杀防护用例通过；D1/D2/D4 单元用例通过；B5 回退用例通过；启动脚本在 3.12/3.13 均冒烟通过。
- ⚠️ **条件 Go**：B6（回测乐观偏差）、B7（numpy 序列化）、B8（硬编码）为已知待修项，需在下一迭代处理，不阻断本次部署。
- ❌ **No-Go**：任一误杀防护用例失败，或停止流程误杀外部进程。

---

## 7. 回归与持续验证

- 将 2.1/2.2 用例固化为 `tests/` 下单元测试，纳入 CI。
- 每次部署前执行 `stop_pl5_processes.py --dry-run` 作为「安全门禁」，列杀列表非空且含外部进程即阻断。
- 内存安全环境变量（`LOKY_MAX_CPU_COUNT=1` 等）作为部署前置检查项。
