# P-8 · K5 / 硬编豁免维持（客户铁律，仅文档化）

> 来源：《智能自学习子系统 — 产出-消费可达性深查与优化方案报告》v1.0 第 6 节 P-8、第 9 节（D 类 L2/K5 恒禁，决策 X-11）。
> 处置口径：**不解除（客户铁律），仅文档化**。本文件为 P-8 交付物，确认豁免为有意为之、并告诫维护者不得误删。

## 1. 范围与性质

P-8 不涉及任何代码行为变更，仅把两条"客户政策级硬编豁免"显式记录为**不可移除护栏**：

| 豁免 | 含义 | 性质 |
|------|------|------|
| L2 硬覆盖 `hard_set_enabled` | 自学习不得对生产配置做"硬覆盖"（整段替换） | 客户铁律（PR-O1 / §0-2），恒禁 |
| K5 训练侧通道 `k5_training_enabled` | 自学习训练侧方向指导（样本权乘子/训练窗口）默认不生效 | 客户政策（O1/O5），默认 OFF |

二者均属报告 §9 四分类中的 **D 类（死门）**——直接锁死特定能力，按客户铁律维持，不随"去硬化"重构而放开。

## 2. 当前代码真值（2026-09-13 复核，行号为本次实测）

### L2 硬覆盖 `hard_set_enabled`（代码级强制 False）
- `src/core/self_learn_guidance/__init__.py:29` — 默认值 `hard_set_enabled: bool = False  # L2 硬覆盖（代码级恒 false）`
- `src/core/self_learn_guidance/__init__.py:61` — 读取配置 `hard = bool(raw.get("hard_set_enabled", False))`
- `src/core/self_learn_guidance/__init__.py:66-72` — **铁律守卫**：若配置写 `true`，记录告警并强制回退 `false`，绝不生效：
  ```python
  if hard:
      logger.warning(
          "[guidance] 检测到 hard_set_enabled=true，按铁律(PR-O1)强制回退 false："
          "L2 硬覆盖本期禁用，不允许生效。"
      )
      hard = False
  ```

### K5 训练侧通道 `k5_training_enabled`（默认 OFF）
- `src/core/self_learn_guidance/__init__.py:30` — 默认值 `k5_training_enabled: bool = False  # K5 训练侧通道（默认 OFF，O1/O5）`
- `src/core/self_learn_guidance/guidance_bridge.py:503` — 默认 `enabled==False` → **mc 逐样本不变**，直接返回（零行为改动）：
  ```python
  # 默认 enabled==False（k5_training_enabled 恒 false）→ mc 逐样本不变，直接返回
  ```
- `guidance_bridge.py:71-72` + `:541` — K5 仅允许改动 `K5_FIELD_WHITELIST` 既有 mc 字段，有界（样本权乘子 ∈[0.80,1.25]、训练窗口 ≤±15%），**绝不触碰** `research_lock` 白名单键。

## 3. 为什么必须维持（不解除的理由）

1. 前期为抑制自学习"激进行为"设的硬顶/上限，进化中确已出现"无配置通道的字面量硬化"痕迹（报告 §9 G 类），但 **L2/K5 属客户政策，不在"去硬化"范围内**。
2. 静默把 `hard_set_enabled`/`k5_training_enabled` 翻转为 `true`，等于绕过客户铁律、把未经验证的硬编码能力直接注入生产训练路径——与"稳定性 > 提速""新特征默认关须过门"的总原则相悖。
3. 当前"零行为改动"是可验证基线：K5 OFF 时 mc 逐样本不变、`test_param_accumulation.py` 的机制测试依赖此不变性。

## 4. 给维护者的告诫（防误删）

- **不要把 `hard_set_enabled=False` / `k5_training_enabled=False` 当作"死代码 / 未使用变量 / 可清理项"删除**——它们是客户铁律护栏，删除即破坏政策。
- 若未来确有启用需求（如 K5 通道正式上线），**必须走独立评审**：先按 D-21 把阈值参数化（K5 样本权乘子、窗口百分比迁到 config），再经客户拍板显式开启，**不得静默翻转默认值**。
- 任何对 `__init__.py:66-72` 铁律守卫的"简化/重构"都需保留"配置 true → 强制回退 false"语义；该守卫是 P-8 的运行时保障，不是冗余代码。

## 5. 验收

- [x] 代码真值确认：`hard_set_enabled` 恒 False、`k5_training_enabled` 恒 False（已实测行号）。
- [x] 铁律守卫存在且生效（配置 true → 告警 + 回退 false）。
- [x] 文档化完成，明确"不解除、仅文档化"及防误删告诫。
- [x] 无代码行为变更（符合 P-8 "仅文档化"口径）。

---
*P-8 状态：已实施（文档化）。关联决策 X-11；关联重构任务 D-21（参数化，仅在未来显式启用时触发）。*
