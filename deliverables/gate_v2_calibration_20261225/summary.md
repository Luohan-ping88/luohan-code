# gate_v2 校准复核（2026-12-25 夜间轮，按当前 main 复跑）

- 代码来源：`patches/0001-feat-gate-v2-tiered-acceptance.patch`（22 个新文件），
  `git apply --check` 通过后零冲突合入 main（commit 见报告）。
- 复跑命令（只读仓库，不启动日循环、不写 data/models）：
  ```bash
  export PL5_REPO=/workspace/luohan-code-xn347qcp
  export CALIB_OUT=<本目录>/results
  python calibration/scripts/01_audit_incumbent.py
  python calibration/scripts/02_synthetic_power.py
  python calibration/scripts/03_replay_candidates.py
  # 04_assets 需在 results 同级目录运行（脚本硬编码 ROOT/results）
  ```
- 结果文件：`results/01_audit.json`、`results/02_power.json`、`results/03_candidates.json`；
  表与图：`tables/*.md`、`figures/*.svg`。

## 1. 通过率 / 误杀率（本轮实测）

| 指标 | 数值 | 口径 |
|---|---|---|
| 预测类候选 PASS 率（落地轨） | **0/8 = 0%** | 8 个历史候选，ΔNLL 均值全部 ≥ 0 |
| 预测类候选 FAIL 率（落地轨） | **7/8 = 87.5%** | 6 个显著伤害 + stacking 判定 `signal_absent` |
| 预测类候选 INCONCLUSIVE（落地轨） | **1/8 = 12.5%** | bsts（欠功效，非否决） |
| 非预测类主张 PASS 率 | **3/4 = 75%** | 覆盖优化 / 过程监测 / RME |
| 非预测类主张 INCONCLUSIVE | **1/4 = 25%** | SAVCE（产物缺失，不得据此判否） |
| 零技能/噪声误放行率（落地轨） | **0.000**（n=100…38,970） | `null_uniform` + `null_noise` 各 400 流 |
| 真效应被误判 FAIL 率（落地轨，n=625） | **0.75%**（效应 0.005）/ **0.5%**（效应 0.01） | 其余为 INCONCLUSIVE，非 FAIL |
| 错向候选放行率 | **0.000** | `misaligned_effect_0.02` 全 n |
| 旧门控同数据结论 | 8/8 HOLD（无 FAIL 能力） | `old_verdict` 字段 |

> 「误杀」定义为：真实存在声明效应（aligned）却被落地轨判 FAIL。实测 ≤0.75%，
> 且随 n 增大归零；欠功效一律落到 INCONCLUSIVE，符合设计文档 §3.1 判定优先级。

## 2. 功效复核表（`tables/power.md`，400 条模拟流）

| 真实效应 | 旧门控 n=625 | n=2500 | n=10000 | 新探索轨 n=625 | 新落地轨 n=5000 |
|---|---|---|---|---|---|
| 0.002 | 0.16 | 0.45 | 0.91 | 0.26 | 0.00 |
| 0.005 | 0.30 | 0.78 | 1.00 | **0.62** | 0.00 |
| 0.01 | 0.47 | 0.96 | 1.00 | **0.86** | 0.01 |
| 0.02 | 0.75 | 0.99 | 1.00 | 0.96 | 0.90 |
| 0.05 | 0.96 | 1.00 | 1.00 | 1.00 | 1.00 |

所需样本量（解析解，`results/02_power.json:required_n`）：

| 效应 | 旧固定样本 n80 | 新落地 n80 | 新探索 n80 | 可判定性 |
|---|---|---|---|---|
| 0.002 | 10,000 | 不可达 | 12,601 | 落地轨在可行样本内不可判定 |
| 0.005 | 5,000 | **不可达** | **2,896** | 落地轨 UNRESOLVABLE，探索轨可达 |
| 0.01 | 2,500 | 38,970 | 1,058 | 落地轨需接近全史样本 |
| 0.02 | 1,250 | 5,000 | 418 | 落地轨可达 |

**晋升点（本轮明确写下）**：探索轨在 n≈2,896 可对 0.005 效应达到 80% 功效；
落地轨若要接受 0.005，需要 ~39k 位置-期（≈全史 7,794 期 × 5 位），
在此之前一律 `INCONCLUSIVE / UNRESOLVABLE_AT_FEASIBLE_N`，不得写成 FAIL。

## 3. MDE 复核（`tables/mde.md`）

| n | MDE 单侧 | MDE 双侧 |
|---|---|---|
| 625 | 0.021682 | 0.024430 |
| 10,000 | 0.005421 | 0.006107 |
| 38,970 | 0.002746 | 0.003094 |

与设计文档/任务书的 0.0244（n=625）与 0.0061（n=10000）逐位一致，说明当前仓库数据
（`data/archive/prediction_archive.json`，n=480，sd=0.217978）与原型校准同源。

## 4. 三值语义与双轨道复核

- `tests/unit/test_gate_v2_*.py` = **82 passed**（当前仓库、Python 3.13 venv）。
- 三值：每个候选都返回 `PASS/INCONCLUSIVE/FAIL` 之一；bsts 与 SAVCE 均为
  `INCONCLUSIVE` 且带 `required_n`/缺失字段，未被当成否定。
- 双轨道：同一条候选在落地轨 FAIL、探索轨可能 INCONCLUSIVE（如 stacking），
  合并规则由 `router.merge_decision` 单点实现；探索轨 `INCONCLUSIVE` 可合并（带标记），
  落地轨必须 `PASS + 回归 + 回滚`。
- 五类判据：预测（e 值）、结构（复现/特异性/消融）、工程（TOST 等价）、决策（精确枚举/效用）、
  理论（恒等式 + MC 界 + 独立复现）均有独立测试与负对照。

## 5. 生产隔离（opt-in）复核

- `legacy.enabled()` 仅在 `PL5_GATE_V2` / `PL5_GATE_V2_ENABLED` 为真值时返回 True，默认 False。
- `tests/unit/test_gate_v2_isolation.py` 断言：生产模块不 import `gate_v2`、导入无写副作用。
- 本轮未接主链；回滚 = 删除 `src/core/evaluation/gate_v2/` 与其测试。

## 6. 局限（如实记录）

- 校准 02/03 使用仓库内已提交的归档快照；真实日循环新增数据后，数值会小幅移动，结论方向不变。
- 落地轨对 0.002/0.005 效应在可行样本内不可判定是**数学事实**，不是实现缺陷。
- 03 中 stacking 的 `signal_absent` 由非劣/缺席判据触发（CI 上界不含声明效应），
  与「显著伤害」是两种不同的合法 FAIL 理由。
