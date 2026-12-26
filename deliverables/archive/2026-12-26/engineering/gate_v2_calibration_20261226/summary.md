# gate_v2 校准复跑摘要（2026-12-26）

- 预测候选：8 条；落地轨 PASS 0 / FAIL 7 / INCONCLUSIVE 1
- σ(真实归档) = 0.217978；MDE@625 单侧 = 0.021682
- 逐期偷看误报：固定 t = 0.48，e 过程 = 0.0
- 非预测：coverage=PASS，process_monitor=PASS，rme=PASS，savce=INCONCLUSIVE
- 真效应 0.005@625：旧 0.3025 → 探索轨 0.6175，落地轨 0.0

完整数字见 results/01_audit.json、02_power.json、03_candidates.json。
