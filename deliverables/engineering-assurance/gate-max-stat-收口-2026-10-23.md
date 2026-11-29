# 信号门控两处必修改动 · 收口报告

- 日期：2026-10-23
- 授权来源：客户「P0-2 改用 max-statistic + α_eff 校准回 5%」拍板
- 范围：只改 1 个生产模块 + 2 个配置文件；**未触碰** `_permutation_gate` / `_derive_grid` /
  `selective_sharpen` / 预测链路 / `models/` 权重
- 状态：**待 commit**（未 commit、未 push）

---

## 1. 改了什么

### 改动 1 · 配置接线（`gate_mode` 唯一真源）

| 文件 | 变化 |
|---|---|
| `config/scheduler_config_v8.json:146-150` | 新增 `gate_mode: "max"`、`max_stat_gate.n_sim: 2000`；同步改写 `note` |
| `config/model_config.yaml:239-241` | **删除**原先误放在这里的 `gate_mode` / `max_stat_gate`（改为指向 JSON 的注释） |

为什么要改：`task_signal_gate_sweep` 的 cfg 取自 `self.config`，而 `self.config` 在
`auto_scheduler_v8.py:98/142` 加载的是 **`scheduler_config_v8.json`**，`model_config.yaml`
的 `signal_gate` 块不是它的消费者（`grep 'gate_mode' -r --include=*.py` 在改动前只命中
`model_config.yaml` 自身）。
放在 YAML 里 ⇒ **回滚开关是死的**：改 YAML 不生效，真实行为永远来自代码默认值。

验收证据（T6）：JSON 有键 ✓、YAML 无键 ✓、同一份数据只改 `cfg["gate_mode"]` 实跑，
`max`↔`legacy` 两种口径即刻切换（下表）。

| 请求 | 实得 `gate_mode` | `p_max` | `edge_detected` |
|---|---|---|---|
| `max` | `max` | 0.5235 | False |
| `legacy` | `legacy` | — | False |

> ⚠️ 更正我上一轮的说法：我当时判断「`enabled` 从未被读」是**错的**。`enabled` 在
> `auto_scheduler_v8.py:622` 被读，决定是否插入 `custom_tasks` ⇒ 开关是活的。
> 真正的问题只是 `model_config.yaml` 那份 `enabled: false` **无人消费**，且与
> `scheduler_config_v8.json` 的 `enabled: true` 相反 —— 照前一份文件判断会得出完全错误的结论。

### 改动 2 · FPR 校准到 5%（mid-p）

`src/core/adaptive/signal_gate.py:551-553`：

```python
# 旧（+1 校正，并列全计在拒绝侧）
p_max = (1.0 + int(np.sum(null_max >= max_stat))) / (1.0 + int(n_sim))

# 新（mid-p，并列折半）
n_gt = int(np.sum(null_max > max_stat))
n_eq = int(np.sum(null_max == max_stat))
p_max = (0.5 + float(n_gt) + 0.5 * float(n_eq)) / (1.0 + int(n_sim))
```

选「0.5 偏移」版本而非纯 `(n_gt + 0.5·n_eq)/n_sim` 的理由：
① 保留「p 严格 > 0」的项目既有不变量；② QA 在同样 1200 个 H0 数据集上实测的就是这一
写法（0.0550，CI 覆盖 0.05）；③ 二者渐近等价，差 `0.5/(n_sim+1) ≈ 2.5e-4`。

同步改写了同文件 3 处过期表述（`:25` / `:224` / `:626`）——文档与实现不一致是本项目已
出过 4 次的事故类型，不允许再留。

**注意：`legacy` 分支与零分布构造函数 `_max_stat_null` 完全没动。**

---

## 2. 复验结果（换种子、独立于改造前报告）

脚本：`scripts/validate_midp_recheck.py`（只读，直呼生产 `evaluate_signal_gate`）
种子：[20261123, 20261124, 20261125, 20261126]（改造前用的是 20260814 邻域，**全部换新**）
命令见 §6。

| 项 | 改造前 | 本次 | 判据 | 判定 |
|---|---|---|---|---|
| **T1 FPR**（H0，3200 集合并） | 0.0336（2200 集，CI 不含 0.05） | **0.0516**，Wilson CI [0.0444, 0.0598] | CI 覆盖 0.05 且点估 ≤ 0.06 | **PASS** |
| ├ p_max 均值 | 0.5286（系统性偏大） | **0.5031** | ≈0.5 | ✓ |
| ├ KS（U(0,1)） | D=0.0635, p=1.2e-4（**拒绝**） | D=0.0198, **p=0.1625**（不拒绝） | 不拒绝 | ✓ |
| **T2 功效**（600 期 / 5pp） | 0.327（100 集，SE≈0.047） | 0.3125（800 集，CI [0.280, 0.345]） | 见 T7 | **PASS** |
| **T3 MDE**（207 期，80% 功效） | 12.86 pp | **12.42 pp** | ≤ 12.86 | **PASS** |
| **T4 确定性** | — | 8 字段两次调用逐字段一致 | 一致 | **PASS** |
| **T5 legacy 等价** | HEAD vs 现版本 | 10 用例（含 5 个 **EDGE_DETECTED**）× 10 字段全一致 | 逐字段相同 | **PASS** |
| **T6 配置接线** | — | 真源唯一 + 回滚开关存活 | 见 §1 | **PASS** |

### T7 配对 A/B —— 决定性证据

T2 的点估计比较会误导人（两套抽样各自抖动）。真正的归因用**配对**：同一份数据、同一批
bootstrap 零分布，只换 p 值公式。

| 场景 | 数据集 | 期数 | Δ | 旧「+1 校正」 | **mid-p** | Δ | 只旧检出 | 只新检出 |
|---|---|---|---|---|---|---|---|---|
| H0（假阳性率） | 8000 | 207 | 0 | 0.0389 | **0.0511** | +0.0123 | **0** | 98 |
| H1（功效） | 3200 | 600 | 5 pp | 0.3247 | **0.3384** | +0.0138 | **0** | 44 |

**解析结论**：`p_old − p_new = (0.5 + 0.5·n_eq)/(1 + n_sim) > 0` 恒成立 ⇒ mid-p 的 p 值
严格小于旧写法，判定只能由「未检出」翻为「检出」，**反向为 0**。因此「这次校准让功效
下降」在数学上不可能；T2 那个 0.3125 vs 0.327 只能是抽样噪声（旧值 n=100，SE≈0.047）。
上表两行「只旧检出 = 0」是这条恒等式的实测印证。

---

## 3. 真实数据安全检查（最要紧的一条）

用**生产真实数据**（`build_historical_pairs()`，207 期）跑两种口径：

| 口径 | verdict | p_max | max_stat | null_q95 | n_cells | mde_pp (basis n) |
|---|---|---|---|---|---|---|
| `max`（新默认） | **BELOW_GATE** | 0.8908 | 0.6202 | 2.3191 | 10 | 10.98 (n=82) |
| `legacy`（回滚） | **BELOW_GATE** | — | — | — | 10 | 10.98 (n=82) |

⇒ 换了口径**没有凭空造出信号**。`p_max` 从改造前的 0.908 降到 0.8908，方向与 mid-p 一致、
幅度为 `(0.5+0.5·n_eq)/2001`（对应约 3.4% 并列），量级自洽。

---

## 4. 已知局限（不修饰）

1. **V3 基线假设未被校准**（`VALIDATION.md` §6(3) 已记录，本次**刻意未动**）。零分布把
   命中率钉在 0.8，若某位置真实边际命中率偏离（+5pp ⇒ FPR 12.2%），门会把它当成信号。
   在「看下划线 vs 绝对基线 0.8」这一口径下这是**设计语义**而非 bug ⇒ 归为已知局限，不修。
2. **`selective_sharpen` 半接线（当前休眠，不是活跃 bug）**：
   `enhanced_predictor.py:3441` 要求 `_edge = fdr_edge ∧ perm_passed` 才允许锐化；而 max 模式下
   state 里 `perm_passed` 恒为 `None` ⇒ `_edge` 恒 False。今天 `model_config.yaml`
   `signal_gate.auto_apply: false`，锐化路径根本不走，所以**生产行为零变化**；但谁哪天把
   `auto_apply` 打开，锐化将**永不触发**。要不要接 `edge_detected` 属口径变更，留待裁决。
3. **`mde_pp` 的 basis 是 n=82 而不是 207**（阈值子集只吃 ~40% 期数）。已在结果字典里
   同时给出 `mde_basis_n` 与 `mde_pp_at_n_periods`，避免误读。
4. `VALIDATION.md` §1.3 仍写着 `config/model_config.yaml:232` 作为配置位置 —— **已过时**，
   真源是 `scheduler_config_v8.json`。建议随本次一并更正该段。
5. 本文档所有 MC 数字的误差：FPR CI 半宽 ±0.008（3200 集）；功效 CI 半宽 ±0.016（800 集）。
   **不要把点估计当成精确值引用。**

---

## 5. 待裁决事项（我不自行决定）

| # | 事项 | 建议 |
|---|---|---|
| A | 是否现在 commit（本地、不 push） | 建议 commit。未 commit 也不影响今晚 23:01 —— 新进程从工作树加载 bytecode，不读 git |
| B | `selective_sharpen` 是否改接 `edge_detected` | 属口径变更，且当前休眠 ⇒ 建议另立专项，不与本次混提 |
| C | 同级 conserving 门（见 `memory` §遗留）仍用旧双门组合 | 建议先做只读清点，暂不改 |
| D | `model_config.yaml` 的 `signal_gate.enabled: false` 死键 | 建议删除或加交叉校验；需确认无文档/脚本依赖后再动 |

---

## 6. 复现命令

```bash
# ① 单测（35 例，含新增 4 例 mid-p 公式钉死）
PYTHONIOENCODING=utf-8 PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
    -m pytest tests/unit/test_signal_gate_max_stat.py -q

# ② 定向复验（含 T7 配对 A/B，约 11 分钟，只读）
PYTHONIOENCODING=utf-8 PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
    scripts/validate_midp_recheck.py --n-fpr 800 --n-power 200 --n-sim 2000 \
    --n-fpr-ab 2000 --n-power-ab 800 \
    --seeds 20261123,20261124,20261125,20261126 \
    --json deliverables/engineering-assurance/qa_gate_max/midp_recheck.json

# ③ 真实数据两种口径对照（只读）
PYTHONIOENCODING=utf-8 PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe -c "
import sys; sys.path.insert(0,'.')
from src.core.adaptive import signal_gate as sg
p=sg.build_historical_pairs()
for m in ('max','legacy'):
    r=sg.evaluate_signal_gate(p, n_sim=2000, seed=20260814, gate_mode=m)
    print(m, r['verdict'], r.get('p_max'), r.get('max_stat'), r.get('null_q95'))
"
```

原始数字：`deliverables/engineering-assurance/qa_gate_max/midp_recheck.json`
标准输出：`deliverables/engineering-assurance/qa_gate_max/midp_recheck_stdout.txt`
