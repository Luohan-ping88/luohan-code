# 耦合振子 consensus 执行机制升级报告（2026-11-24）

> 主题：以 Kuramoto 耦合振子原理升级闭环监督子系统的执行行为机制——「没有人为控制，混沌如何走向有序」。
> 纪律：纯函数实现、fail-safe 单调、无信号不行动；验收只看持续值（R/锁定）与切换频率（ω），不用命中率/Brier/名次；i.i.d. 仅为工作假设。

## 一、原理→机制映射

| 耦合振子概念 | 监督子系统映射 | 真源 |
|---|---|---|
| 振子 i | 六维监督维度（training_runtime / logic_strategy / learning_feedback / function_application / hyperparameter_activation / closed_loop） | `build_supervisor_report.py:429` DIMENSIONS |
| 相位 θᵢ | verdict→θ：PASS=0、WARN=π/2、FAIL=π；UNKNOWN 不参与 | 新增 `phase_coupling.py:VERDICT_PHASE` |
| 固有频率 ωᵢ | 该维 verdict 相邻周期切换占比（切换频率）；高 ω=噪声振子 → 按 (1−ω) 降权 | `phase_coupling.py:switch_frequencies` |
| 耦合 K | 权重指数（默认 1.0，留待真实样本标定） | `phase_coupling.py:order_parameter` |
| 序参量 R·eⁱΨ | R=共识强度（持续值）、Ψ=集体相位方向；R=|Σw·eⁱθ|/Σw | `phase_coupling.py:order_parameter` |
| 相变同步 | 四态分类：coherent_ok / coherent_fail / incoherent / insufficient / partial | `phase_coupling.py:classify` |

**核心优于现状之处**：现网 worst-of 聚合（`build_supervisor_report.py:578`）= 单一 FAIL 全盘阻断，且方案 A 的只读豁免是**硬编码白名单**（`READONLY_ACTIONS=("validate_signal",)`）。耦合振子用**数据驱动的相干性**替代：高 ω 的噪声少数派被降权、不再功能性地阻断；低 ω 的稳定少数派保留否决权（coherent_fail→全阻断）。秩序从六维局部耦合中涌现，而非人为写死「谁可以豁免」。

## 二、Self-control 对照（合成数据，仅证明算子有牙齿，不宣称实盘有效）

| 对照 | 输入 | R | Ψ | 状态 | gate 效果 |
|---|---|---|---|---|---|
| 相干健康 | 六维全 PASS ×10 周期 | 1.0 | 0° | coherent_ok | no_change |
| 相干故障 | 六维全 FAIL ×10 周期 | 1.0 | 180° | coherent_fail | **block_all** |
| 高频噪声 | PASS/FAIL 交替 ×10 | — | — | incoherent（ω=1.0） | execute→observe |
| 样本不足 | 全 FAIL ×2 周期 | — | — | insufficient | **no_change** |
| 真实单快照 | 现网 6 维、0 历史 | 0.471 | 45° | insufficient | **no_change** |

**fail-safe 单调性**：遍历 5 状态 × 4 baseline（20 组合），gate 输出严格度全部 ≥ baseline，`will_execute` 只关不启。即新机制**只会更严、不会更松**——不会因引入耦合而放行原本被阻断的动作。

## 三、真实数据约束与诚实披露

- 现网只有 **1 份** supervisor 快照（`logs/supervisor_snapshot.json`）+ 2 行动作台账，**没有 verdict 时序历史**。
- 因此真实数据下共识态恒为 `insufficient`（样本门槛 8），gate **不介入**——这是「无信号不行动」，不是缺陷。
- 相干 FAIL 阻断、高频噪声降级均为**受控注入对照**（`--verdicts` + 合成历史，脚本显式标注 `verdict_injected=true`），不作为实盘结论。
- 样本不足 8 周期前，**不得**据 R/Ψ 下任何「有/无信号」结论；达门槛后仍须按持续值+切换频率验收，且阈值 0.75/0.40 需真实样本再标定。

## 四、代码改动（file path + line number + diff 摘要）

### 新增（纯函数，零 I/O）
| 文件 | 行数 | 职责 |
|---|---|---|
| `src/core/supervisor/phase_coupling.py` | 243 | verdict→相位、ω 估计、序参量、四态分类、fail-safe gate、self_control |
| `scripts/supervisor/phase_coupling_shadow.py` | 114 | 只读影子验证入口（可 `--json` / `--history` / `--verdicts` 受控注入） |
| `tests/unit/test_phase_coupling.py` | 166 | 17 项：映射/序参量/ω/分类/gate 单调/真实快照无信号/self_control |

### 修改（1 处，向后兼容）
`src/core/supervisor/action_arbiter.py`：

```diff
@@ -47,6 +47,7 @@ def arbitrate(
     guard: dict[str, Any] | None = None,
     exempt_readonly: bool = False,
+    consensus: dict[str, Any] | None = None,
 ) -> dict[str, Any]:
@@ -145,7 +146,8 @@
-    return {
+    result: dict[str, Any] = {
         ...（原字段不变）
     }
+    # 阶段 4（可选，默认关闭）：耦合振子共识门
+    if isinstance(consensus, dict) and consensus:
+        from src.core.supervisor.phase_coupling import gate_decision
+        result = gate_decision(result, consensus)
+    return result
```

**关键**：`consensus` 默认 None，不传时行为与改动前完全一致。现网 `run_auto_action.py` **未传**该参数 ⇒ 生产执行行为**零改变**。这是 opt-in 灰度：待真实样本达标并验收后再接线启用。

## 五、验收门禁（逐项真值）

| 检查 | 结果 | 证据 |
|---|---|---|
| py_compile（8 个相关 .py） | 8/8 通过 | `.tmp` 实跑 |
| ruff（4 个新改文件） | All checks passed | REAL_EXIT=0 |
| `test_phase_coupling.py` | 17 passed | 含 self_control 与单调性 |
| `test_action_arbiter.py`（现网 24 项） | 24 passed | 向后兼容证明 |
| 监督子系统相关回归 | 98 passed | 8 文件 |
| 生产零写入总闸 `test_production_write_isolation.py` | 66 passed / 硬失败 0 | REAL_EXIT=0 |
| 影子 A/B | 真实=no_change；相干 FAIL=block；噪声=observe | SHA256 生产文件未变 |
| git | HEAD `b3bbf87` 未动、remote 空、未 commit/push | 生产 .py diff=43 行（未提交） |

> 说明：全仓 py_compile 一次因资源/时限 SIGTERM（环境问题非缺陷），改为对 8 个相关文件窄范围编译全过。

## 六、探索留痕（3 个月自由探索期纪律）

- **改了什么**：新增纯耦合振子算子 + 只读影子入口 + 17 项测试；仲裁器加一个默认 None 的可选门控参数（不传零影响）。
- **依据读数**：持续值 R（相干 1.0 / 真实 0.471）、切换频率 ω（交替序列 1.0）、gate 单调性 20 组合全过。
- **结论**：机制层升级完成、fail-safe 有据；**实盘未接线、未放行**——真实历史不足 8 周期，结论=已评估、暂不启用。
- **下一步（需样本）**：积累 ≥8 周期 verdict 时序 → 跑 `phase_coupling_shadow.py --history` → 按持续值/切换频率验收 → 再决定是否把 consensus 接入 `run_auto_action.py` 与标定阈值。

## 七、用户下一步建议（决策菜单）

1. **保持默认关闭（建议）**：现网执行行为零改变，影子脚本随日循环之外手动跑、积累 verdict 历史。
2. **启用 verdict 历史落盘**：让 build_supervisor_report 每周期追加一条 verdict 快照（需改生产 .py，下一周期生效），这是真实标定的前置条件。
3. **接线 consensus 门**：样本达标后，在 `run_auto_action.py` 传 `consensus=consensus_state(...)`，配置开关默认 false 灰度。
4. **阈值标定**：用 ≥20 周期真实样本跑标定，确定 coherent_r / incoherent_r，不用先验 0.75/0.40。

> 本报告不虚报实盘有效性；所有「阻断/降级」证据均来自受控对照与真实快照的 insufficient 判定。

---

## 八、自动运转接线（2026-11-24 14:40 追加）

> 用户要求「得让它自动动起来」。本节把 opt-in 门从"纯模块"升级为"日循环自动运转"，同时保持默认灰度关闭。

### 8.1 三处改动

| 位置 | 改动 | 作用 |
|---|---|---|
| `scripts/supervisor/run_auto_action.py` | 新增 `_verdicts_from_snapshot` / `_append_verdict_history` / `_read_verdict_history` | 每周期自动从快照提取六维 verdict 并追加 `logs/verdict_history.jsonl`，**按 cycle 去重**（重跑不污染） |
| 同上 `main()` | 读 `phase_coupling.enabled`（默认 false）；true 时算 consensus 传 `arbitrate(consensus=...)` | 历史落盘恒执行（积累样本），门控只在开启时介入 |
| `config/scheduler_config_v8.json` | 新增 `phase_coupling` 块：`enabled=false` / `history_path` / `min_history=8` / `coherent_r=0.75` / `incoherent_r=0.40` | 一键回退；阈值注释标明须真实样本标定后再调 |

### 8.2 自动运转语义

- **历史自动积累**：每个日循环周期，`auto_action_sweep`（在 `supervisor_sweep` 之后，读本周期新快照）自动追加一条 verdict 快照到台账——这是此前缺失的数据地基。
- **门默认关闭**：`enabled=false` 时不传 consensus ⇒ 执行行为零改变；但历史仍积累，为将来标定备料。
- **开启后样本门槛**：`enabled=true` 且历史 <8 周期 ⇒ 共识态 `insufficient` ⇒ gate `no_change`（与关闭态等价）；满 8 周期后才按 R/Ψ 介入。
- **生效时机**：`auto_scheduler_v8.py:4864` 每周期 `subprocess.run([sys.executable, "run_auto_action.py", ...])` 起独立新进程加载工作树代码 ⇒ 下一次 auto_action_sweep 触发即加载，**不需等常驻进程重启**。

### 8.3 端到端影子验证（全路径重定向 .tmp，生产零写入）

| 状态 | consensus 传入 | verdict 历史 | phase_gate 字段 | decision | 结论 |
|---|---|---|---|---|---|
| `enabled=false`（关闭） | 不传（ABSENT） | 自动新增 | 缺席 | execute | 与改动前一致 ✅ |
| `enabled=true` + 0 历史 | 传（insufficient） | 去重未新增 | 缺席 | execute | 样本不足不介入 ✅ |
| 受控注入 coherent_fail | 传 | 合成 | 落盘 block_all | blocked | 门有牙齿 ✅ |

- SHA256 三项生产文件（ledger / state / config）前后完全一致 ⇒ **生产零写入实证**。
- ⛔ 过程纠错：首轮影子测试用 `--root F:/PL5` 但 history_path 按 root 解析，误写生产 `logs/verdict_history.jsonl`（测试前不存在）。已①加 `--verdict-history-path` CLI 参数使路径可隔离 ②删除该测试副作用文件恢复原状 ③用隔离路径重跑确认生产零写入。**属探针隔离缺陷，非系统缺陷。**

### 8.4 自动接线后的验收门禁

| 检查 | 结果 |
|---|---|
| ruff（6 文件） | All checks passed |
| py_compile（6 文件） | 6/6 |
| 监督子系统全测试（11 文件） | **146 passed** |
| 新增接线测试 `test_auto_action_phase_wiring.py` | 5 passed（提历史/去重/损坏降级） |
| 生产零写入总闸 | **66 passed / 硬失败 0** |

### 8.5 现在起会自动发生什么

1. 每个日循环周期：自动向 `logs/verdict_history.jsonl` 追加一条六维 verdict（按 cycle 去重）——**从今天起开始积累真实样本**。
2. `config.phase_coupling.enabled` 默认 false：门不介入，现网执行行为不变。
3. 待样本 ≥8 且经真实持续值 R / 切换频率 ω 验收后，把 enabled 设 true 即可**无需改代码**地开启门控；一键回退设回 false。

---

## 九、提示词自动推进（2026-11-24 14:45 追加）

> 用户要求「优化提示词，避免依赖人工提示」。本节把「攒样本→持续值 R / 切换频率 ω 验收→开闸/维持/回退」整链写进 22:59 日循环提示词，AI 每周期自跑，不等人提醒。

### 9.1 新增确定性入口脚本
`scripts/supervisor/phase_coupling_auto_review.py`（只读真实历史 + 可选 `--apply`）：
- 读 `logs/verdict_history.jsonl` → 内置 `self_control` 牙齿检查 → 逐周期重算 R（mean/sd/达标占比）+ 各维 ω（切换频率均值）→ 输出 `VERDICT` + `ACTION` → append 留痕 `results/phase_coupling_auto_review_<date>.md`。
- 判定规则（脚本编码，AI 禁绕过）：
  | VERDICT | 条件 | ACTION |
  |---|---|---|
  | TEETH_FAIL | coherent_fail 未阻断 / insufficient 未 no_change | STOP（不改 config，报 QA） |
  | INSUFFICIENT | 真实历史 < min_history(8) | NO_CHANGE（保持 false，禁凑样本） |
  | QUALIFIED | R≥coherent_r 占比≥0.75 且 ω 均值≤0.30 | PROMOTE（原子写 enabled=true + 备份 config） |
  | NOT_QUALIFIED | 其余 | ROLLBACK（若已开）/ NO_CHANGE（若未开） |
- 影子验证（临时路径）：真实无历史→INSUFFICIENT/NO_CHANGE；合成 8 周期全 PASS→QUALIFIED/PROMOTE（enabled false→true）；合成交替→NOT_QUALIFIED/ROLLBACK（true→false）；生产 config SHA256 全程未变。

### 9.2 提示词改动
22:59 automation（`automation-1783408385184`）在「第三步」与「收尾」之间新增 **第三步半：耦合振子门自动推进（每周期自跑，无需人工提示）**：
- 每周期必跑 `python scripts/supervisor/phase_coupling_auto_review.py --root F:/PL5 --apply`，退出码直取。
- 列明四态判定规则 + trust-but-verify（先 dry-run 再 `--apply`、回源复算 R/ω）+ 禁止项（禁伪造样本/跳过门槛/用命中率开闸）。
- 已 view 回读确认新节持久化。

### 9.3 从此不再依赖人工提示的链路
1. 每周期 `auto_action_sweep` 自动追加 verdict 历史（已接线）；
2. 22:59 日循环自动跑复核脚本：`INSUFFICIENT` 时保持关闭，`QUALIFIED` 时自动开闸，`NOT_QUALIFIED` 时自动回退；
3. 每周期 append 留痕到 results/，AI 在 memory 追加 VERDICT/ACTION/R/ω；
4. 门槛内不满足时永久保持 NO_CHANGE——**无信号不行动**，不因"想让它生效"而人工放行。

### 9.4 门禁
ruff（8 文件）All passed；新增自动复核测试 10 passed（牙齿/门槛/PROMOTE/ROLLBACK）；三相位测试合计 34 passed；含总闸的终验 124 passed。

