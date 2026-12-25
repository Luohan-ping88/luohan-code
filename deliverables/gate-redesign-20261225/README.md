# PL5 验证门控体系重设计（2026-12-25）

把"所有创新都过不了门"的结构性问题的诊断、分级验收设计、原型实现、以及新旧门控的对照校准，
一次交清。**只做设计与原型验证：不推远端、不改主链默认行为、不启动日循环、不接触凭据。**

## 30 秒结论

| 问题 | 证据 | 新设计如何解 |
|---|---|---|
| 一把尺子量所有创新 | 6 处门控最终都只吃 `ΔNLL / p_value`（[审计报告](docs/01_审计报告_现有门控.md) §1） | 5 类主张 × 各自判据：预测/结构/工程/决策/理论 |
| 夜间窗口看不见真效应 | `σ=0.218`，`n=625` 的 MDE=0.0217（双侧 0.0244）；0.005 效应检出率仅 **30%** | e 过程（任意时有效）：同窗口 0.005 效应检出 **62%**，0.01 效应 **86%** |
| 每天都看 → α 失效 | 逐期查看的固定样本检验误报率 **0.48**（α=0.05，9.6×） | Ville 界：同数据 **0.000** |
| "证据不足"被当成"否" | 旧口径只有 `ACCEPT/HOLD`，无 `INCONCLUSIVE` | 三值 + 四种子状态，欠功效一律 `INCONCLUSIVE`，并给所需样本量 |
| 结构/工程/决策/理论类创新永远 `HOLD` | 覆盖优化、过程监测、RME 的旧判定都是 `HOLD` | 各自判据下 **PASS**（精确枚举 / MC 界 / 递推恒等式） |
| 显著更差的模型与无信息模型同遇 | 6 个零技能候选 ΔNLL 全 ≥0（itransformer +0.432, t=8.9），旧判定仍 `HOLD` | 反向 e 值 ⇒ **FAIL**（6 条中 5 条命中，0 条 PASS） |

## 交付物

| 文件 | 内容 |
|---|---|
| [docs/01_审计报告_现有门控.md](docs/01_审计报告_现有门控.md) | 现行门控清单（文件:行）、功效/FNR/多重检验/查看次数实测、一刀切问题复现、根因 R1–R6 |
| [docs/02_设计文档_分级验收门控v2.md](docs/02_设计文档_分级验收门控v2.md) | 5 类主张的形式化判据、三值语义与四种子状态、双轨道、统计机器、API、回滚与隔离、局限与下一步 |
| [docs/03_校准报告.md](docs/03_校准报告.md) | 新旧对照：功效曲线、伪信号不放行、历史候选回放、MME 阶梯、所需样本量、局限 |
| `prototype/src/core/evaluation/gate_v2/` | 原型实现（13 个模块，纯函数 + 无 I/O 副作用） |
| `prototype/tests/unit/test_gate_v2_*.py` | **81 项**测试：anytime 有效性、功效、三态语义、五类判据、轨道合并、兼容层、隔离性 |
| `patches/0001-feat-gate-v2-tiered-acceptance.patch` | 可 `git apply -p1` 的补丁（22 个新文件；无任何既有文件改动） |
| `calibration/` | 复现脚本、JSON 结果、markdown 表、SVG 图 |

## 关键数字（均可复现）

```
真实归档:  n=480  mean(ΔNLL)=+0.019824  sd=0.217978  kurtosis=1.90
MDE@625 :  0.021682 (单侧) / 0.024430 (双侧)      ← 与任务书 0.0244 逐位吻合
MDE@10000: 0.005422 (单侧) / 0.006050 (双侧)      ← 与任务书 0.0061 逐位吻合
逐期查看误报率: 固定样本 t 0.480 | e 过程 0.000 (α=0.05)
历史候选: 6 零技能 + 生产融合 → 旧 7/7 HOLD；新 6 FAIL + 1 INCONCLUSIVE，0 PASS
非预测候选: 覆盖优化 PASS | 过程监测 PASS | RME PASS | SAVCE INCONCLUSIVE(产物缺失)
```

## 一键复现

```bash
bash calibration/run_all.sh          # 约 5–8 分钟；只读仓库；固定种子
# 或手动：
python -m pytest tests/unit/test_gate_v2_*.py -q     # 在打完补丁的临时检出里
PL5_REPO=/tmp/verify python calibration/scripts/01_audit_incumbent.py
PL5_REPO=/tmp/verify python calibration/scripts/02_synthetic_power.py
PL5_REPO=/tmp/verify python calibration/scripts/03_replay_candidates.py
python calibration/scripts/04_assets.py
```

## 使用（默认关闭）

```python
from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Track, evaluate, merge_decision

claim = ClaimSpec(claim_id="fused_v3", claim_type=ClaimType.PREDICTION,
                  track=Track.LAND, mme=0.02, reproducible=True, rollback_ready=True)
d = evaluate(claim, {"n": 5000, "delta_sum": -0.02 * 5000})
print(d.verdict, d.reasons, d.required_n, d.power_at_current_n)
print(merge_decision(claim, d, {"regression_passed": True})["allowed"])
```

`PL5_GATE_V2` 未设置 ⇒ `enabled()` 为 `False`；生产链路零引用（AST 扫描测试保证）；
删除 `gate_v2/` 目录即完全回滚。

## 边界声明

- 本轮**没有**、也不应据此声称"找到了信号"：真实候选的 ΔNLL 全部 ≥ 0。
- 新门控的价值是**正确表达不确定性**（`INCONCLUSIVE` + 所需样本量 + 不可判定标记）与
  **识别伤害**（反向 e 值），而不是制造显著性。
- 未接主链；接线需要批准后的双写对照阶段（见设计文档 §9 第 5 条）。
