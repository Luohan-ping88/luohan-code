# PL5 自学习感知增强（B 路径 + C-0+ + C-1）复检报告

- **复检日期**：2026-09-27（自动化复检轮）
- **复检对象**：监控层→自学习感知接线（B）、跨周期小偏差轨迹追踪（C-0+）、校正建议 advisory（C-1）
- **复检口径**：`trust-but-verify` —— 实测磁盘/运行态，不采信前序摘要
- **范围**：逻辑连贯性、接线 fail-open、影子铁律、配置 kill-switch、可解释性、测试覆盖

---

## 一、实测状态（trust-but-verify）

| 核验项 | 结果 |
|---|---|
| 提交真实性 | `c564382`(B) / `b7df228`(C-0+) / `2c66c8e`(C-1) 均存在于分支 `fix/dtz-stage1-nonhotpath`，未 push（git cat-file 验证通过） |
| 四方法存在 | `_perceive_process_integrity`(L3460) / `_scan_deviation`(L3544) / `_track_deviation_trajectory`(L3598) / `_emit_correction_advisory`(L3683) |
| 接线点 | `generate_structured_suggestions` L1957-1976，三处独立 `try/except` fail-open；三者**均不进 `all_sugs`**，只经 `_log_observation` 写观察台账 |
| 观察类别注册 | `OBSERVATION_CATEGORIES`(L200) 含 `process_integrity`/`deviation_trajectory`/`correction_advisory` → 只写观察台账，绝不入 suggestion_history/auto_apply |
| 配置 kill-switch | `scheduler_config_v8.json` L204-208：`pattern_shadow_enabled`/`deviation_trajectory_enabled`/`correction_advisory_enabled`=true、`min_scales`=2、`min_periods`=2，读取逻辑正确 |
| 测试 | 63 passed（C-0+/C-1 4 + O-8 生产零写入 44 硬失败 0 + health-schema），**零生产写入验证通过** |
| 位置标签正确性 | `load_history` `tokens[2:7]`→万/千/百/十/个（process_monitor.py:110 文档），与 `POSITION_KEYS` 及 `_scan_deviation` `pos_keys` 三元组完全一致 → **标签正确** |

---

## 二、逻辑连贯性逐项评估

| 维度 | 结论 | 说明 |
|---|---|---|
| 影子铁律 | ✅ PASS | `applied` 恒 False，不进 apply 队列；O-8 闸门 0 硬失败 |
| fail-open 接线 | ✅ PASS | 三层兜底（方法内 `except` + 接线点 `except`），监控/数据缺失降级为观察，绝不阻断主链 |
| 跨尺度确认（抗“过敏”） | ✅ PASS | C-1 要求 ≥2 尺度确认 + `max_run≥min_periods`；阈值逐尺度用 `1.5·σ_iid` 标定，尊重“判定尺度铁律” |
| 位置标签正确性 | ✅ PASS | 三处元组一致，无错位风险 |
| 配置读取 | ✅ PASS | kill-switch 正确；读不到配置 fail-open 默认开启 |
| i.i.d. 重新定位 | ✅ PASS | 仅作噪声带标定（基线校正），非拒绝闸门，注释到位 |

---

## 三、关键发现（按严重度）

### F1 〔重要·可解释性硬伤〕`run_len` 标“期”实为“重叠窗位移”，灵敏度被高估约 25–50×

- **机制**：`devs[k]` 是长度 `W` 的滚动窗频率偏差；`devs[k]` 与 `devs[k+1]` 重叠 `W-1` 个元素 → 强自相关。`run_len` 计的是“尾部连续同号且 ≥ 阈值的**窗位移数**”，每个位移 = 1 期，但因窗宽 `W`，要触发 `run_len=2` 须偏差已持续约 `W+1` 期。
- **实测（当前数据 n=7734，latest=2026259）**：最小触发 `run_len=2`（W=50）→ 实际持续 ≈ **51 期**；最长 `run_len=87`（W=100）→ ≈ **186 期**。`distinct run_len = [2,3,4,5,7,8,10,15,16,17,36,37,39,51,65,87]`。
- **影响**：注释与 `rationale` 中“偏差持续 2+ 期就要校正”“同源持续 N 期”误导——真实触发粒度是“持续约 `W` 期（≥51）”，并非 2 期。与用户字面意图“偏差 2+ 期就要校正”不符（目标达成的是“比粗 PSI 及时”，但**不是**“2 期”）。`sustained_periods` 字段若被人读成“偏差持续 N 期”，会误判灵敏度高约 25×。
- **建议（低风险·零模型变更·下周期生效）**：
  1. 注释与 `rationale` 文案把“期”改为“连续重叠窗位移（每位移=1 期，窗宽 W 致有效持续 ≈ `run_len+W−1` 期）”；
  2. advisory payload 增加 `approx_persistence_draws = run_len + (scale−1)` 字段，诚实表达；
  3. **不要**为追求“2 期即校正”而收窄窗宽（W=2..5 会牺牲抗自相关稳定性）——保留宽窗 + 补诚实字段即可。

### F2 〔中·合理性/性能〕每周期重复计算

- C-0+ 与 C-1 各自独立调用 `_scan_deviation`（同参）→ 2× 全量扫描/周期；
- `_perceive_process_integrity` 重跑 `run_process_monitor`(MC=150/150/300) + `psi_full` + 5×`uniformity_scan`(5 尺度) —— 与监控子系统职能重叠（监控层本就产出这些）。
- **影响**：每日建议路径冗余重算（非阻塞、fail-open、无生产风险，但违背“探针勿反复轮询/重算”既往纪律，且本机内存紧张）。
- **建议**：① 监控层结果落盘后感知层直接读取；或 ② C-0+/C-1 合并为一次 `_scan_deviation` 结果复用。优先级低。

### F3 〔低·一致性〕C-0+ 硬编码 `MIN_PERIODS=2` 与配置 `correction_advisory_min_periods` 不同源

- `_track_deviation_trajectory` L3641 硬编码 `MIN_PERIODS=2`；`_emit_correction_advisory` L3713 读配置（默认 2）。数值巧合一致但机制不同。
- **影响**：若运维改 `correction_advisory_min_periods` 收紧/放宽，C-0+ 候选网不会同步 → 候选与建议灵敏度错位。
- **建议**：C-0+ 也读同一配置键（或抽共享常量），保证“2+ 期”语义统一。

### F4 〔低·可维护性〕`SIG_THRESH=1.5` 无配置旋钮

- 两处硬编码 `1.5·σ_iid`。逐尺度标定正确（尊重铁律），但灵敏度不可配置。
- **建议**：可选暴露 `correction_advisory_sigma` 到配置；影子阶段不改数值行为，纯观察，优先级低。

---

## 四、测试覆盖评估

- **覆盖到位**：类别注册(2)、写观察(2)、`applied=False` 铁律(2)、payload schema、真实数据 `ge/digit3` 升级断言、O-8 零生产写入(44)。
- **薄弱点**：
  1. **核心检测数学 `run_len` 无合成数据单测** —— 仅真实数据间接覆盖，语义靠注释自证；建议加合成用例（构造某 digit 连续热 `N` 期 → 断言 `run_len≈N−W+1`），锁定“期 vs 窗”语义防回归。
  2. **kill-switch 无测试**（配置 false → 不写）。
  3. **`_perceive_process_integrity`（B 路径）无独立测试**。
  4. 跨尺度分组逻辑仅在真实数据隐式覆盖。

---

## 五、接线与影子铁律结论

- ✅ **PASS**：三方法只写观察台账，绝不入 `suggestion_history`/`auto_apply`/`apply_suggestion`；O-8 实测 0 硬失败。
- ✅ **零模型行为变更**：预测/重训/融合数值路径未被触及（符合零变更铁律 #5）。

---

## 六、结论与建议（决策菜单）

**总体**：B / C-0+ / C-1 逻辑连贯、接线 fail-open 正确、影子铁律守住、位置标签正确、测试零生产写入 —— **可上线、无生产风险**。唯一实质性问题是 **F1 可解释性硬伤**（“期”语义错位，敏感度被高估 25–50×），属诚实报告范畴，建议修。

**默认处置（本无人值守复检不擅改生产代码）**：仅交付本报告；F1–F4 修复列为待拍板清单。

**建议优先项**（均零风险、下周期生效）：
1. **F1**：修注释/文案 + 加 `approx_persistence_draws` 字段（诚实表达有效持续期数）；
2. **补 run_len 合成单测** + kill-switch 测试 + B 路径测试。

> 说明：本复检未修改任何生产文件；如需执行 F1 及测试补充，请确认后照做（零风险、可逆、下周期 22:00 生效）。
