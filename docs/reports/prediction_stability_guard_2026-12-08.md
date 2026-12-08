# 预测稳定性与重复候选监控（2026-12-08）

## 结论

已把「同位置 Top8 集合重复」和「同底模完整排名恒定」纳入日级归档对账后的自动审计。改动仅增加检测、独立 JSON 产物和 WARNING 日志，**不修改预测概率、融合权重、Top-K 候选或排序**。

## 用户异常到代码口径

- **Top8 集合重复**：对每位置 `top_k[:8]` 做集合归一化，仅排序变化仍视为重复；从最新期向前连续 >=3 期触发 `top8_set_repeat`。
- **底模排名恒定**：对 `frequency / bayesian / markov / pattern / lstm / transformer / ensemble` 分别比较完整 `model_top_k`；连续 >=10 期触发 `model_rank_constant`。
- **融合变化量**：相邻期融合概率计算 `KL(current || previous)`；零概率用 `1e-12` 平滑。
- **Top8 边界稳定性**：按融合概率降序，记录第 8 名与第 9 名的概率差 `top8_boundary_margin`，用于区分稳定重复与边界微弱波动。

## 接入与产物

`scripts/prediction_archive.py::reconcile_all` 每次对账后调用 `build_stability_audit` 与 `log_stability_alerts`。默认产物：

`data/archive/stability_report.json`

调用方 `src/app/_scheduler_task_handlers.py::task_reconcile` 将报告路径放入本次对账结果。检测或写盘异常仅 WARNING，不阻断对账和主循环。

## 验证与回滚

- 契约测试：`tests/unit/test_prediction_stability_audit.py`
- 覆盖：3 期集合重复、纯排序变化、最新集合变化重置、10 期底模恒定、KL/margin 数值、日级产物与告警、异常 fail-open。
- 回滚：删除 `reconcile_all` 中稳定性调用及 `task_reconcile` 的显式产物路径即可恢复原行为；归档历史数据无需迁移。

## 边界声明

这是可观测性与异常检测改进，不是预测命中率提升证据。真实告警需结合模型供给、特征快照与融合权重排查；不得将重复候选直接解释为信号增强。
