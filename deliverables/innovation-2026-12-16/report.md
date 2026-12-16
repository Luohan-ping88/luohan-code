# PL5 云端副本 · 2026-12-16 轮次报告

> 工作区：`/workspace/luohan-code-3wjcy39b`（GitHub `Luohan-ping88/luohan-code` 云端副本）
> 约束遵守：未从本地 `F:\PL5` 同步、未回写本地、未清理仓库原有内容。
> 本轮口径：只改云端副本；日循环在云端副本上实跑。

---

## 1. 环境与仓库状态（先确认再动手）

| 项 | 状态 |
|---|---|
| 起点提交 | `7bc2fed feat: update workspace`（单压缩提交，工作树干净；上轮的 `d97cc99`/`7e3e588` **不在**本快照历史中） |
| 远程 | `origin = https://github.com/Luohan-ping88/luohan-code.git`，`main` 上轮记录为 `a1d610b` |
| 写凭据 | **无**（无 `GH_TOKEN`、无 `~/.git-credentials`）→ 本轮只能本地提交 |
| Python | 系统 Python 3.13.5；仓库内**没有** `.venv`（上一轮的 venv 不在本快照） |
| 数据 | `data/processed/pl5_processed.csv` 7811 行，起点最新期 `2026335`；本轮 `data_fetch` 拉到 `2026336` |
| CPU | `nproc=5`；日循环 `evaluation` 约占 1 核，实验统一 `nice -n 15` |

**首个拦路问题**：全新 venv 上 `pip install -r requirements.txt` **整体失败** ——
`uvicorn==0.45.0` 在 PyPI 上不存在（最高 0.44.0）。pip 是一次性解析，导致连 numpy 都没装上，
主链根本无法启动。已修（见 §3.1）。

---

## 2. 结构与质量问题清单（问题 → 影响 → 建议 → 优先级）

### P0（本轮已修，属「阻断级」）

1. **依赖清单钉了不存在的版本**：`requirements.txt:29 uvicorn==0.45.0`。
   → 影响：任何人在干净机器/CI 上按清单建环境必失败，主链 0 可用。
   → 建议（已实施）：钉到实际存在的 `0.44.0`，并留注释说明「为什么改」。
2. **监控层在 Linux 上 import 即崩**：`monitor/cycle_sentinel.py:84` 在**模块级**使用
   `subprocess.CREATE_NO_WINDOW / DETACHED_PROCESS`（仅 Windows 存在）。
   → 影响：Linux/云端副本上 `import monitor.cycle_sentinel` 直接 `AttributeError`，
   `tests/unit/test_restart_cap*.py`、`test_o22_audit_defer_observability.py` 全部收集失败。
   这与 2026-12-15 审计里 `msvcrt` 那次是**同一类事故**（修了一处、漏了三处）。
   → 建议（已实施）：改为 `sys.platform == "win32"` 分支，POSIX 传 0；
   并让既有单测成为回归护栏（它们现在在 Linux 上真的能跑了）。

### P1（本轮完成评估或部分实施）

3. **门控语义与日循环不匹配**：M4 的 KL 门控是固定样本量检验，但生产是「每天看一眼」，
   属连续窥视。→ 影响：名义 5% 的误报率在连续监控下实测 **36%~43%**（本文 A2 阶段）。
   → 建议：改用任意时刻有效的 e-process 门控；**本轮已交付内核 + 验证**（§4），
   接入 `signal_gate` 留作 P3（需与既有 `BELOW_GATE` 语义对齐）。
4. **融合层输出劣于均匀**（上一轮结论延续）：生产 `fused_probs` log-loss 2.31949
   vs 均匀 2.30259；向 HD-EB 收缩边际做 log-linear 回拉 w=0.75 可显著改善（后 46 期
   Δ=−0.0214，95% CI [−0.0385,−0.0042]）。
   → 建议：证据样本量不足，先走**影子通道**累积。**本轮已实施**（§3.2）。
5. **κ 估计被固定上界截断**：`fit_kappa(hi=1e5)` 在「位置无差异」的数据上必然顶到边界，
   把「越收缩越好」误读成「κ 恰为 1e5」。→ 建议：剖面似然 + 似然比区间 + 截断标记。
   **本轮已实施**（§3.3）。

### P2（未实施，建议下轮）

6. `src/core/models/enhanced_predictor.py`（3700+ 行）单文件承担融合/校准/台账/复现，
   是全仓最高耦合点；`fused_probs` 的口径修补注释从 2026-09 叠到 2026-12（第 3180、
   3494、3613、3694 行附近），已难判断哪条仍生效。→ 建议：先抽「概率出口」纯函数层，
   再逐步拆文件；改动需配套「复现率」回归（现注释提到复现率曾仅 22.2%）。
7. `src/app/auto_scheduler_v8.py` 6507 行，任务注册与执行混在一个类里；
   `_scheduler_task_handlers.py` 里还存在与 `prediction.py` 重复的 `fused_probs` 口径判断
   （第 1627 行附近与 `prediction.py:445` 同源逻辑两份）。
   → 建议：把「口径」收敛为单一函数，两处都调用它；否则下一次口径修复仍会漏一处。
8. `logs/` 在快照中不存在（gitignore），首次运行依赖代码隐式建目录；`monitor/cycle_sentinel.py`
   在 import 时即 `LOGS.mkdir` + `basicConfig`（副作用式导入）。→ 建议：改为显式 `init_logging()`，
   避免「导入即写入」。

---

## 3. 已实施的改动（文件 + 位置）

### 3.1 可运行性修复

| 文件 | 位置 | 改动 |
|---|---|---|
| `requirements.txt` | 第 27–31 行 | `uvicorn==0.45.0` → `0.44.0`（原版本不存在，导致全新 venv 安装整体失败），附原因注释 |
| `monitor/cycle_sentinel.py` | 第 83–89 行 | `_DETACH_FLAGS` 改为 `sys.platform == "win32"` 分支，POSIX 取 0 |

验证：`.venv` 从零建起，按修好的清单装齐 numpy 2.4.4 / pandas 2.3.3 / sklearn 1.8.0 /
lightgbm 4.6.0 / hmmlearn 0.3.3 / fastapi 0.136.1 / uvicorn 0.44.0；
`import monitor.cycle_sentinel` 在 Linux 上返回 `flags=0`。

### 3.2 融合层「向收缩边际回拉」影子通道（P0 遗留项落地）

| 文件 | 说明 |
|---|---|
| `src/core/fusion/prior_shrink_shadow.py`（新增，约 380 行） | `log_linear_pullback`（`p' ∝ p^{1−w}·π^{w}`）、`load_config`、`is_enabled`、`run_shadow` |
| `config/fusion_prior_shadow.json`（新增） | `enabled=true`、`shadow_weight=0.75`、`apply_weight=0.0`、`prior_window=200` |
| `src/app/tasks/feedback.py` | 第 298–316 行：照 `orientation_head` 既有范式挂 fail-open 影子钩子 |
| `tests/unit/test_prior_shrink_shadow.py`（新增，12 例） | 数学性质 / 保险丝 / 只读生产 / 训练窗不含目标期 |

三条硬约束（均有单测）：
1. **只读生产**：跑完 `run_shadow` 后 `models/prediction_history.json` **字节不变**（单测断言）；
   唯一写入是 `logs/shadow/fusion_prior_shadow.jsonl`。
2. **保险丝**：`apply_weight` 即使被配成 0.9 也会被强制归零并告警；`enabled=false` 时零副作用。
3. **无前视**：先验只用**目标期之前**的 200 期拟合（`periods.index(target)` 切分）。

真实数据首跑（期号 `2026319`，窗 200，w=0.75）：
`TV(prod, shadow)=0.0621`、`Top-8 重合=0.900`、`κ̂=19124`；
当期开奖已知，两臂 log-loss：生产 2.2056 / 影子 2.2638（**影子这期更差**）。
—— 这正是影子通道的价值：单期结果与上一轮 46 期结论方向相反，必须累积 N 期再判。

### 3.3 κ 无界化（P1 遗留项落地）

| 文件 | 位置 | 改动 |
|---|---|---|
| `src/research/pl5_bayes_decoder.py` | 第 276–403 行 | 新增 `ProfileKappaFit` + `fit_kappa_profile`：`log10 κ ∈ [−8, 8]` 宽搜、三点抛物线细化、**似然比区间**（二分到 1e-12 级）、`censored_upper/lower` 显式标记 |
| `tests/unit/test_bayes_decoder.py` | 追加 3 例 | 真值量级回收 + 区间随 N 收窄；i.i.d. 均匀上正确标记截断且 `ci_lo > 1e3`；参数校验 |

关键点：**不再假装「κ = 1e5」**。纯均匀数据上边际似然关于 κ 单调递增，现在如实输出
`censored_upper=True` 与很大的 `ci_lo`，语义变成「数据支持退化为池化边际」。
旧 `fit_kappa` 保留（向后兼容，实验脚本仍可用），新函数为增量 API。

---

## 4. 本轮创新：任意时刻有效序贯证据门控（E1 / E2）

> 完整推导、命题与证明见 `deliverables/innovation-2026-12-16/theory.md`
> 内核 `src/research/pl5_eprocess_gate.py`（纯 numpy、零 IO、零隐式随机）
> 实验 `scripts/research/run_eprocess_experiment.py`（seed 20261216，10.4 s）
> 单测 `tests/unit/test_eprocess_gate.py`（14 例，3.8 s）
> 原始数字 `deliverables/innovation-2026-12-16/results.json`

### 4.1 理论贡献（4 条命题 + 1 条反例）

- **命题 1**：固定 `q` 时 `E_{H0}[q(d)/u(d)] = 1` ⇒ 似然比乘积是非负鞅。
- **命题 2（Ville）**：`P(∃t: M_t ≥ 1/α) ≤ α` ⇒ **任意时刻停都不破坏水平**；
  推论 `p_t = min(1, 1/max_{s≤t}M_s)` 是 always-valid p 值（可直接进日报）。
- **命题 3（预烧窗独立性）**：`q` 来自独立预烧窗时，对预烧窗取条件后鞅性不变。
  **反例**：in-sample 估 `q` ⇒ 误报率 0.70（名义 0.05）。
- **命题 4/5（增长率与停时）**：E1 的增长率 `r_k = KL(p‖u) − KL(p‖q_k)`，
  停时上界 `(log(1/α) + log K)/r*`（Chernoff–Stein 型、非渐近）。
- **命题 6/7（E2）**：Dirichlet 混合贝叶斯因子有**闭式**（只用 `log Γ`），
  对固定先验是鞅；**对 κ 做固定网格混合仍是鞅，但用数据估 κ 就不是**——
  这条区分给出了「日循环里哪些自适应是合法自适应」的判据。

### 4.2 数值验证（全部可复现）

| 验证项 | 结果 | 判定 |
|---|---|---|
| H₀ 校准（1000×300 期） | E1 3.3% / E2 2.0%（α=5%）；E1 0.4% / E2 0.2%（α=1%） | ≤ α ✔（保守） |
| 固定样本门控连续窥视 | 200/400/800/1600 期 → **35.6%/36.4%/39.9%/43.3%** | 名义 5%，膨胀 7~9 倍 |
| E1 方向已知 | 检出 98.7%，中位停时 **39 期**（理论上界 61.8） | 上界成立 |
| E2 通用 | 检出 62.7%，中位停时 99.5 期 | 方向未知的代价 |
| E1 预烧窗取自 H₀（变点） | 检出 **5.3%** | 已知失效模式，已写进局限 |
| in-sample 估 q 反例 | 误报 **0.70** | 反例成立 |
| 真实数据 7810 期（E2） | 最大 log BF 0.0997，末期 −79.42，**always-valid p = 0.905** | 不越界 |
| 真实数据滚动 27 窗（E1） | 0/27 越界，单窗最大 e=18.67（阈值 20） | 与「无系统偏离」一致 |
| 固定样本 G 检验（对照） | `2ΣN_i·KL = 41.35` vs `χ²₄₅,0.95 = 67.50` | 不拒绝 |

**与基线对比**：上一轮 M4 只能说「四窗口 BELOW_GATE（单次固定样本语义）」；
本轮在**连续监控语义**下同样得到「无证据」，而且给出了误报率不随期数膨胀的保证 ——
这是语义上的实质增强，不是换个说法。

### 4.3 可复核性

- 每个数字都由显式 seed 决定，`results.json` 里带 `seed`、`trials`、`n_periods`、`elapsed_s`；
- 单测把「数学恒等式」而不是「历史数值」钉住（`lgamma` 与 `math.lgamma` 差 2.8e-14、
  闭式 BF 与对先验的蒙特卡洛积分一致、增量接口与批量接口逐位相同）；
- 反例（in-sample、窥视膨胀）都以**可执行断言**形式留在单测里，不是文档里的说法。

---

## 5. 主链路与日循环运行验证

| 项 | 结果 |
|---|---|
| 依赖环境 | 从零建 `.venv` 成功（修好 uvicorn pin 后），生产版本对齐 `numpy 2.4.4 / pandas 2.3.3 / sklearn 1.8.0 / lightgbm 4.6.0` |
| 新代码对主链的侵入 | **零**：新增模块都为增量；`feedback.py` 只加一段 fail-open 影子钩子（异常只 warning） |
| 单元测试（全量） | `4220 passed, 32 failed, 20 skipped`（8 分 11 秒） |
| 32 个失败是否本轮引入 | **否**：把 `HEAD` 导出到 `/tmp/base` 原样复跑同样 12 个测试文件，得到**同样 32 个失败**（`11.90s, 32 failed, 95 passed`）。全部是既有的「解析源码结构 / Windows 路径 / 多进程互斥」型断言，与本轮改动无关 |
| 新增单测 | `test_eprocess_gate.py` 14 例、`test_prior_shrink_shadow.py` 12 例、`test_bayes_decoder.py` 追加 3 例，**全绿**；架构边界 / 无静默吞异常两条护栏亦通过 |
| 日循环 | `.venv/bin/python pl5_daily.py schedule --once`（`setsid` 独立会话，PPID=1 存活） |
| 推进情况 | `data_fetch` 完成（7811 条，最新期 **2026336**）→ `evaluation` 完成（23:21:00 → 23:53:54，约 33 分钟；结论 `should_retrain=True`，Top-3 准确率 0.3067，最佳策略 `default` score 0.7867）→ `optimization` 进行中 |
| 日志 | `logs/cloud_daily_cycle_20261216_232031.log`、状态 `logs/workflow_state.json` |

> 首启一次在 23:16:47 被工具会话回收（日志停在「滚动窗口」），已改用 `setsid + </dev/null`
> 重启，实测 PPID=1 常驻。这条经验写进下轮启动清单。

---

## 6. 剩余风险

1. **影子结论未定**：单期实测影子更差（2.2638 vs 2.2056），与上一轮 46 期结论相反。
   需要累积 ≥50 期才有判别力，**当前绝不能 apply**（`apply_weight` 已被强制归零）。
2. **E2 的零假设口径**仍是「均匀」，不是 M4 的「位置 = 池化边际」。要替换需把 `u` 换成
   由独立历史估计的 `m`，本轮内核已留 `prior_mean` 参数但**未做该口径的实测**。
3. **E1 在变点场景无效**（检出 5.3%）。若下轮把 E1 接进 `signal_gate`，只能在「外层模型
   已给出候选方向」时使用，否则会静默失效。
4. **依赖清单仍有历史风险**：`requirements-lock.txt` 与 `requirements.txt` 是否一致本轮未复核；
   本轮只修了导致安装整体失败的那一个 pin。
5. 无 GitHub 写凭据，改动只在本地（见 §7）。

---

## 7. 提交与推送

- 本轮改动**本地提交**，未推送（无可用写凭据）。
- 推送方式（有凭据时）：`git -C /workspace/luohan-code-3wjcy39b push origin main`。
- 注意：`scripts/research/` 被 `.gitignore` 忽略（第 165 行），提交需 `git add -f`。

---

## 8. 下一轮计划（按优先级）

| 优先级 | 事项 | 验收标准 |
|---|---|---|
| P0 | 影子通道累积到 ≥50 期并做配对 bootstrap 判优 | 给出 Δlog-loss 与 95% CI；结论为正才谈 apply |
| P0 | E2 换成「池化边际」零假设（`m` 由独立历史估计） | 真实数据上复跑 A/C 阶段，校准仍 ≤ α |
| P1 | e-process 接入 `signal_gate`（只读旁路，先影子） | 与 `BELOW_GATE` 语义对齐；主链逐位不变 |
| P1 | `enhanced_predictor` 概率出口抽纯函数 + 复现率回归 | 复现率 100%；两处重复口径收敛为一处 |
| P2 | 和值联合 e-process（利用 M3 的对数线性结构） | 闭式或可算的联合 BF；null FPR ≤ α |
| P2 | `requirements-lock.txt` 与 runtime 清单一致性巡检 | 干净 venv 一次装通；CI 加一条安装冒烟 |
