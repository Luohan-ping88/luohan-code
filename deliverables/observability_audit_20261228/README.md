# 观测中心审计交付包（2026-12-28）

> 主报告：[审计报告_20261228.md](审计报告_20261228.md)

## 目录

| 路径 | 内容 |
|---|---|
| `审计报告_20261228.md` | 12-27 闭环核对、观测中心审计、预测 vs 实际复算、偏差清单、缺口与优先级 |
| `docs/模块与数据流_20261228.md` | 模块读/算/写/回馈表、mermaid 数据流图与时序图、结构性缺口 |
| `docs/F运行态3失败_判定与修复_20261228.md` | 50 vs 171、`self_evolve` 写点、`top_k` vs `fused_probs`、`precomputed_reuse`、修复与验收 |
| `docs/深度学习能力加强设计_20261228.md` | 校准层/表示层/在线层/集成/走查验证/门控/回滚/验收/风险/开发任务 |
| `data/metrics_summary.json` | 覆盖、NLL、校准、rank、偏置、漂移、陈旧度汇总 |
| `data/per_period_metrics.csv` | 每期每位置明细（实际、top_k、rank、NLL、top1 概率等） |
| `data/archive_gap.json` | 归档断号与对账覆盖 |
| `data/artifact_consistency.json` | 2026348 final/archive/ledger 三处产物一致性 |
| `data/calibration_bins.csv` | top-1 置信度分箱 |
| `data/rolling_windows.csv` | 滚动窗口 NLL / Top-8 |
| `data/position_bias.csv` | 每位置实际频率、预测 argmax 频率、卡方、KL |
| `data/flow4_checks.csv` | 4 个 Flow 待处理项的状态与证据 |
| `data/claim_checks.csv` | 现有报告 14 条论断逐条核对 |
| `data/f_runtime_state_repro.json` | F: 3 failed 的本地模拟复现结果 |
| `data/archive_fix_2026347.json` | 2026347/ge 字段修正规格（旧/新 top_k、实际 5、影响命中） |
| `scripts/audit_predictions.py` | 只读复算脚本（仅标准库） |
| `commands.md` | 复现命令、单测、模拟、生产侧只读核对 |

## 一句话

12-27 的“任务跑完”成立，“预测有效/观测闭环”不成立：归档断 28 期、校准输入停在 2026319、模型 NLL 差于均匀、Top-8 低于基线；F: 3 failed 是 171/50 契约与 top_k/fused 字段的运行态失败，不是源码回归。
