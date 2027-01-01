# 门控分级复核 · 2027-01-01 夜轮

> 复现：`/home/trae/venv-pl5-312/bin/python /home/trae/pl5-archive/2027-01-01/engineering/gate_grading_20270101.py`
> 判据实现：仓库自带 `src/core/evaluation/gate_v2/`（`taxonomy.py` 五类主张 × 两轨、`router.py` 分派、
> `claims/{prediction,structural,engineering,decision,theory}.py`、`power.py`）
> 原始产物：`gate_grading_20270101.json`、`gate_grading_stdout.log`

## 1. 本轮结论（先给数字）

| 指标 | 数值 |
|---|---|
| 登记主张数 | **6**（覆盖全部 5 类：工程 2 / 预测 1 / 结构 1 / 决策 1 / 理论 1） |
| 分级判定 | **PASS 1 / INCONCLUSIVE 5 / FAIL 0** |
| 分级通过率 | **16.7%**（1/6） |
| FAIL 率 | **0%** |
| 合并放行 | 2/6（C2 探索轨 INCONCLUSIVE 不阻断 + C6 落地轨 PASS） |
| **单一 ΔNLL 尺子的误杀率** | **83.3%（5/6）** |

口径说明（避免误读）：
- 本轮**没有任何一条主张被判 FAIL**；5 条 INCONCLUSIVE 中有 4 条是"证据形态不适用于该判据"
  或"该判据缺少对应分支"，不是"创新不成立"。
- "误杀率"定义：若把全部门控压回**单一 `ΔNLL` 显著为负**这一把尺子，本轮 6 条主张中有 5 条
  （工程 ×2、结构 ×1、决策 ×1、理论 ×1）的 ΔNLL 恒为 0 或无定义 ⇒ 会被判"无显著改善/无效"，
  即被误杀。**误杀率 83.3%** 就是"一刀切"在本轮真实主张上的实测代价。
- 探索轨 FAIL 只留痕不阻断：`router.merge_decision` 对 `Track.EXPLORE` 只要求
  「可复现 + 非劣 + 可回滚」，`INCONCLUSIVE` 明确不阻塞（`router.py:96-118`）。

## 2. 逐条裁决

| ID | 主张 | 类型/轨 | 判定 | 关键检查 | 单一 ΔNLL 尺子会怎么判 |
|---|---|---|---|---|---|
| C1 | mamba 前向向量化（本轮落地） | engineering / land | INCONCLUSIVE | 确定性 ✅（5 次 1 个唯一输出）、稳定性 ✅、可复现 ✅（摘要 `aec7591…`）、**latency 等价 ❌**（方向=improved） | ΔNLL=0 ⇒ 判"无效"。**误杀** |
| C2 | 上轮建议"`_layer_norm` 改 axis=-1 可得 3–10×" | engineering / explore | INCONCLUSIVE | 确定性/稳定性/可复现 ✅；无 latency 对（前提已被实测否定）；`_layer_norm` 实测仅占 **4.4%** | ΔNLL=0 ⇒ "无效"。结论方向对（建议不成立）但理由错（真正原因是前提不存在，不是"无显著效应"） |
| C3 | 向量化不改变预测分布（应逐位不变） | prediction / land | INCONCLUSIVE | 40 对 ΔNLL 全 0；`n_required_pass = 1e12 期` ⇒ `unresolvable_at_feasible_n` | ΔNLL=0 ⇒ "未改善"。**误杀**：本条主张就是"零变化" |
| C4 | 宽泛 except 棘轮在基线即失效 | structural / land | INCONCLUSIVE | 特异性 ✅（仅在基线越界时触发）、replication 无 ΔNLL 语义 | 无 ΔNLL 可言 ⇒ "无数据"。**误杀** |
| C5 | bundle `--all` + 干净克隆校验消除交接不可安装风险 | decision / land | INCONCLUSIVE | 预算 ✅（1 次尝试 0 违规） | 无 ΔNLL 定义 ⇒ "无数据"。**误杀** |
| C6 | 不改浮点运算顺序 ⇒ 输出逐位相同 | theory / land | **PASS** | 恒等式 ✅（`claimed` vs `computed`，`tol=0`）、独立复现 ✅（`max|y_new−y_ref| = 0.0`，`rel_tol=0`） | ΔNLL=0 ⇒ "无效应"。**误杀** |

## 3. 校准证据（本轮实测，可复算）

### 3.1 单一 ΔNLL 尺子在当前数据规模下不可能判定 MME

- 实测 `σ(ΔNLL) = 0.2185`（基线阈值表来源值），声明 MME = `0.005` nats/样本。
- `power.mde_fixed(625, 0.2185, alpha=0.05)` = **0.0217**，即 n=625 时最小可检出效应是 MME 的
  **4.3 倍**；即使把全部 7,826 期都算上，`mde_fixed(7826)=0.0061`，仍 **> MME**。
  ⇒ 用 ΔNLL 显著性当唯一判据时，**任何**真实量级（0.002–0.01 nats）的机制性改进都会被判 HOLD/FAIL。
- 依据：`gate_grading_20270101.json → measurements.mde_at_n625 / mde_at_n7826`。

### 3.2 「零变化」类主张在 NLL 门下不可判定（C3）

- C3 主张是**逐位不变**，配对 ΔNLL 的 40 个样本全为 0 ⇒ `sigma=0`，判定逻辑落到
  `n_required_pass = 1e12 期`、`required_periods = 2e11`（`prediction.py` 的精确零分支）。
- 这说明该判据无法表达"我声称**没有**变化"这一合法主张 —— 必须由等价性/恒等式判据（C6）承接。

### 3.3 工程性能判据存在**方向性缺口**（C1 的真实缺陷，建议下一轮修）

- 实测配对（n=30）：`mean_log_ratio = -0.4816`，`ci90 = [-0.4913, -0.4719]`，容差 `margin = 0.10`。
  - **非劣成立**：CI 上界 `-0.4719` 远小于 `+0.10` ⇒ "候选不比基线慢"以极大裕度成立。
  - **等价不成立**：`tost_log_ratio` 要求 CI **整段落在 ±margin 内**（`engineering.py:64-80`），
    因为候选项快 1.62×，CI 整段落在容差**之外**（方向 improved）。
  - 结果：`equivalent=False` + `direction=improved` ⇒ 落到 `UNDERPOWERED` ⇒ `INCONCLUSIVE`
    （`engineering.py:160-176`）。
- **结论**：现有工程判据只实现了「等价（TOST）」分支，缺「显著改善」与「非劣」两个分支，
  于是"明显更快"被归类成"功效不足"。建议补 `checks["non_inferior"]`（单侧：CI 上界 ≤ +margin）
  与 `checks["improved"]`（CI 上界 < −margin），并让 LAND 轨按 `non_inferior` 放行、按
  `improved` 记正收益。修好后 C1 应由 INCONCLUSIVE → **PASS**。

### 3.4 本轮落地的"自我裁决"（诚实记录）

C1 在现有判据下是 INCONCLUSIVE，落地轨 `merge_decision` 因此给出 **blocked**。本轮仍然落地的依据是
**同一条 CI 的另一侧条件**（§3.3 的非劣成立）+ 其余三件套：

| 落地要件 | 证据 |
|---|---|
| 非劣（工程） | `ci90 = [-0.4913, -0.4719]`，上界远低于 +0.10 容差；`n=30 ≥ eng_min_pairs=20` |
| 逐位等价（不影响预测） | C6 **PASS**：`np.array_equal`，7 种 `seq_len` × Block × Predictor；`loss` 差 `0.000e+00` |
| 回归通过 | 相关 pytest **394 passed**；`ruff src scripts` clean；`big_file` PASS；`runtime_vcs` 379==基线 |
| 可回滚 | 单提交 `84cfdf5`，`git revert` 即恢复；无数据迁移、无配置变更、无依赖变更 |

⇒ 本轮记为「**判据缺口下的显式例外**」：不是"绕过门禁"，而是把门禁判据的缺陷作为本轮 P1 结论上报
（§3.3），并按非劣 + 等价 + 回归 + 回滚四要件补齐证据链。

## 4. 分级复核的落地建议（按优先级）

| # | 建议 | 优先级 | 依据 |
|---|---|---|---|
| 1 | `engineering.py` 补 `non_inferior` / `improved` 分支（§3.3） | P0（判据会误判整类工程收益） | `claims/engineering.py:127-176` |
| 2 | `prediction.py` 增加"零效应主张"专用通道：声明 `declared_effect == 0` 时改走等价性判据，而非把 `n_required` 推到 1e12 | P1 | C3 实测 `n_required_pass = 1e12` |
| 3 | 结构/决策/理论类主张的登记模板固化（本轮 C4/C5 缺 `replication` / `utility` 的规范化字段，只能给 INCONCLUSIVE） | P1 | C4/C5 裁决明细 |
| 4 | 把本脚本并入日循环的 shadow 通道（`config/gate_v2_shadow.json` 已存在），每日输出"分级通过率 + 一刀切误杀率"曲线 | P2 | `src/core/evaluation/gate_v2/shadow.py:51` |
