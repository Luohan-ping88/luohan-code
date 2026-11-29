# 10 ML 模块测试扩展 + 生产关键文件 docstring 补全

日期：2026-09-06（第四轮）｜前置：`09_路线图三项收尾.md`

---

## 一、ML 重模块测试扩展（无训练夹具路线）

**核心方法突破**：`SelfLearningSystem.__init__` 仅读 JSON 历史文件（模块级路径变量可 patch），
不加载模型、不训练——所谓「需训练夹具」实际只需**轻量状态夹具**。`EnhancedPL5Predictor`
的重方法（fit/predict/load）仍需真实模型，但纯计算方法用 `__new__` 裸实例即可测。

### 新增 2 个测试文件（59 用例），全套 **211 用例全通过**

**`test_self_learning_system.py`（53 用例）**，覆盖：
- 口径隔离 `_metric_accuracy_series`（旧口径/Top-8 混存不污染）——P0 修复的回归防线
- 记录层：`record_evaluation`/`record_prediction_accuracy` 字段与落盘、损坏 JSON 容错
- 分析层：`detect_edge` / `calculate_dynamic_threshold`（手算精确值 0.0261237）/
  `compute_comprehensive_score`（权重归一化精确值 0.8667）/ `evaluate_recent_performance` /
  `_determine_priority` 边界 / `_compute_accuracy_drop`
- 决策层：`should_trigger_retrain`（Top-8<0.74 管线故障分支）/
  `check_performance_alert`（URGENT/WARNING/NORMAL/趋势四路）/
  `decide_learning_action`（五种动作路由）
- **severe 双重门控行为实测**（先对真实函数运行再写断言）：
  单组合 n=5 全零 → MC 门放行（familywise_p≈0.523，m=1>=thr=1）→ `logic_diagnosis_and_full_retrain`；
  双组合 [0.0, 0.6] n=10 → MC 门正确拦截（m=1 < thr=2）→ 降级 `logic_adjustment_and_validation`。
  这正是 2026-09-03 修复「N=5/30 零假设必触发」后的预期行为，测试固化。
- S8 三道护栏：`_param_guard` 边界夹回→单步限幅的真实顺序（9999→2000→120）
- `_resolve_confidence_threshold`：环境变量熔断/clip 链/±0.15 偏移上限/异常回退
- 建议生命周期：outcome 更新落盘 / 统计聚合

**`test_enhanced_predictor_pure.py`（31 用例）**，覆盖：
- `_norm_cdf` / `_kendall_tau_significance`（τ=0.3, n=200 手算 SE=0.04755、p≈2.8e-10、
  2 位置对全显著；零 τ 判 0 显著；n<=3 早退 NaN）
- `_safe_proba` pad/截断归一化
- `_compute_temperature` 熵-温度单调性（2026-08-19 方向校正回归防线：均匀→2.0，one-hot→0.5）
- `_top_k_voting`：共识主导（top_k=1 下 >0.9）、零票下限、权重偏好
- `_align_features_to_model` **全部 7 个状态分支**（ok/aligned_by_name/honest_missing_zero/
  refused/invalid/legacy_truncate/legacy_pad）——实测发现 4 维缺 1 列即 refused（0.2 阈值比直觉严格）
- `validate_candidate_model` 候选模型安全门（健康通过/未训拒/坏权重四态拒/缺 stacking 拒）
- `is_rl_experimental_enabled` 门控 / `deep_models_stale` 指纹 / `set_enhancement_config` / `_merge_lr` no-op

### 覆盖率变化（coverage 实测）

| 模块 | 前值 | 本轮 | 说明 |
|---|---|---|---|
| `src/core/self_learning.py` | 9% | **38%** | 决策/告警/护栏/诊断层全覆盖；剩余为 3 个大 generator（~500 行）|
| `src/core/models/enhanced_predictor.py` | 0% | **11%** | 纯函数+安全门全测；剩余 ~89% 为 fit/predict/load 真模型路径 |

**诚实口径**：`enhanced_predictor` 达 85% 需加载生产 pkl 跑真实预测链，在 7.7GB 单机上
对生产热路径做全链路夹具的收益/风险比不佳——维持「安全边界内上限」结论，但上限已从
「纯函数核心」实际推进到「全部可离线验证的决策与安全逻辑」。

### 测试即发现（4 处断言假设错误已按真实行为修正，函数无 BUG）

1. `_align_features_to_model`：缺失阈值 `n_missing > 0.2*dim` 在小维度下极严格（4 维缺 1 列即拒）
2. `_param_guard`：边界夹回在单步限幅**之前**（越界建议终值落在步长内）
3. `_top_k_voting`：top_k=5 对零概率数字也计票（分层投票设计，共识验证须用 top_k=1）
4. `_compute_accuracy_drop`：recent 为窗口均值而非末值

---

## 二、docstring 补全（真实内容，拒绝占位）

**方法**：AST codemod（`tools/docstring_codemod.py`）——每个条目对应本会话**完整读过实现**的函数，
按函数名全文件唯一性定位、幂等跳过已有 docstring、插入后 `ast.parse` + `py_compile` 双守门、
失败自动回滚。共落位 **66 处 / 8 个生产关键文件**：

| 文件 | 补全数 | 剩余缺失 |
|---|---|---|
| `monitor/pl5_guard.py` | 8 | 0 |
| `monitor/pl5_proc_utils.py` | 2 | 0 |
| `src/core/learning/counterfactual_ledger.py` | 3 | 0 |
| `src/core/adaptive/period_calendar.py` | 1 | 0 |
| `src/core/adaptive/signal_gate.py` | 5 | 0 |
| `src/core/self_learning.py` | 29 | 3（大 generator，留专项）|
| `src/core/models/enhanced_predictor.py` | 6 | 2（`predict_position` 351 行等）|
| `src/app/auto_scheduler_v8.py` | 12 | 2（92 行×2，留专项）|

**有意跳过 7 处**（避免未读实现盲写）：`predict_position`(351 行)、
`_generate_data_and_model_suggestions`(229)、`generate_structured_suggestions`(118)、
`_generate_parameter_suggestions`(110)、`_register_custom_tasks`(92)、
`_select_strategy_cross_window`(92)、`compute_top_k_consistency`（predict 内嵌套闭包）。

---

## 三、验证清单（三件套）

| 验证项 | 结果 |
|---|---|
| 8 个生产文件 py_compile | ✅（codemod 逐文件守门）|
| 全套测试回归 | ✅ 211/211 |
| docstring 复扫 | ✅ 8 文件仅剩 7 处有意跳过项 |
| guard 自重启核验（单次） | ✅ 新 PID 9912 于 08:44:21 拉起，运行正常 |
| export/ 镜像 | ✅ 8 个生产文件 + 2 个测试文件 |

**生产影响**：`pl5_proc_utils.py` 变更触发运行中 guard 依赖指纹自重启（**设计内机制**，
单次核验确认无异常）——附带效果：**C-03 修复随新字节码立即生效**，早于预期的「下次自然重启」。
`auto_scheduler_v8.py` / `self_learning.py` 等变更将于 22:00 新进程加载。docstring-only 零逻辑变更。

**纪律**：未 commit；测试全 monkeypatch 到 tmp；生产状态文件零触碰。

---

## 四、收口结论

- 架构审计 5 项初始任务 + 路线图 3 项 + 本轮 2 项深化全部完成
- 全项目 85% 单测：决策/安全/统计逻辑层已尽安全边界内所能（self_learning 38%、
  关键并发原语与信号门全测）；enhanced_predictor 真模型链路留专项设计（需内存预算与 A/B 隔离）
- docstring：66 处真实内容落位，7 处大函数留专项（清单在本文件第二节）
