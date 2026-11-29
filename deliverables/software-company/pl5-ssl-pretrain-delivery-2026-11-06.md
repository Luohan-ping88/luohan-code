# PL5 自监督预训练可验证升级 · 交付与验证结果（2026-11-06）

- **工作流**：software-company 标准 SOP（产品经理 PRD → 架构师设计 → 工程师实现 → QA 验证 → 单点修复回归）
- **真源**：本机 `F:\PL5`；HEAD `2000cc5`；分支 `fix/dtz-stage1-nonhotpath`；无远端、未 commit / 未 push
- **结论一句话**：**代码、配置项、量化验证全部交付且回归全绿；但本次升级在预注册判据下为 `NOT_ADMITTED`，⛔ 不能声称「适应能力提升」** —— 这不是实现失败，而是把「适应能力」变成可证伪量化量之后的诚实终态。

---

## 1. TL;DR 与交付概览

| 项 | 结果 |
|---|---|
| 交付状态 | ✅ 完成（9 个实现文件 + 4 个测试文件 + 4 份设计文档 + 量化对照报告 + AST 等价凭证） |
| 测试通过率 | **177 passed / 0 failed / EXIT=0**（定向回归 8 文件 = 总闸 `test_production_write_isolation.py` 60 项 + O-37 锁 9 项 + 纪律门 5 项 + F821 门 11 项 + SSL 新增 92 项）。修复前为 168，本轮 **+9**：回滚契约参数化 5 项、O-37 AST 层 4 项 |
| 已知问题 | **0 个代码缺陷**；3 个已修复（同一类 P1，均属「静默无痕」）：① `stage.py::_run_active` 裸调 `logging.disable(INFO)` 不复原（同进程此后所有 INFO 永久静默，实测 `manager.disable` 由 0 变 20）→ 已包进 try/finally；② `scripts/run_ssl_pretrain_offline.py::main` 同样的裸调用（CLI 可被同进程调用，泄漏形态一致）→ 已同模式修复；③ `stats.py` 对 `src.core.analysis.iid_breakout_monitor`（**缺 `PL5.` 前缀的孤立 logger**）跨通道 `setLevel(WARNING)`，既越界改他人 logger 又完全无效 → 已整段删除。遗留「结论性」事项见 §4 / §8 |
| 生产影响 | **零**：6 个受保护生产文件（`auto_scheduler_v8.py` / `enhanced_predictor.py` / `collector.py` / `tests/conftest.py` / `scripts/daily_check.py` / `requirements.txt` / `CONTRACT_LOCK.json`）`git status --porcelain` 全为空、171 列契约 / 推理接口 / 依赖零改动、5 个生产根新增删除 hard 项 = 0、漂移复检 ✅ 无漂移。⚠️ `git status -- '*.py'` 中**存在唯一一条 ` M`**：`tests/unit/test_o37_logger_namespace.py`（O-37 锁加固，测试代码、非生产） |
| 性能基线 | off 臂在线增量 **0.0000 s**；on 臂离线阶段 8.29–8.46 s（单列，⛔ 不计入 `training_duration`） |
| 最终裁定 | **`NOT_ADMITTED`**（未过 G1 / G3 / G4）；退出码 0 |

## 2. 「适应能力」的可验证定义（为什么不写成命中率）

PL5 序列经 7762+ 期检验，频率 / 卡方 / 序列 / 跨位相关性全部**未拒绝** i.i.d.（偏差 ±0.70pp CI 半宽）；i.i.d. 是**工作假设**非已证事实。在此前提下，任何「预测增益 / 命中率提升 / Top-8 提升」的真效应恒等于 0：H0 下拒绝率恒等于 α 且与 N 无关，**门锁住是系统正确稳态**。

⇒ 本升级把客户原话「超强适应」翻译成 6 个可证伪、可测量的**工程性质**（M1–M6），价值定位为「**i.i.d. 前提守护 + 表征鲁棒性**」，不含任何预测增益分子。护栏（`iid-gain-test-trap`）是**度量工具**，不是立项禁令（一致性核对见 `pl5-ssl-pretrain-guardrail-consistency-2026-11-06.md`）。

## 3. 量化验证结果（两轮独立实测，非挑种子）

| 指标 | 定义 | 工程师（seed 20261106 / N=200）表观 / 样本外 | QA 复现（seed 20261107 / N=300）表观 / 样本外 | 判定 |
|---|---|---|---|---|
| M1 | 样本外重建/一致性退化相对差 `ΔL` | -0.001146 / -0.001063（q=0.0000） | -0.001052 / -0.001012（q=0.0000） | **FAIL** |
| M2 | 表征稳定性 `S_rep` | -0.004300 / -0.005635（q=0.0818） | -0.003648 / -0.006005（q=0.0281） | **FAIL** |
| M3 | 合成漂移守护检出率 `power(λ)` | λ0–λ3 = 0.040 / 0.415 / 0.980 / 1.000 | 0.0667 / 0.4367 / 0.990 / 1.000 | **PASS**（单调、λ3 Wilson 下限 0.9812 > α） |
| M4 | 真实数据空报率 `FPR` | 0.040（8/200），带 [0.0038, 0.0962] | 0.0467（14/300），带 [0.0123, 0.0877] | **PASS**（α 校准在带内） |
| M5 | 推理输出等价性 TOST（50 格） | ±0.5pp 0/50；max\|diff\| 3.000pp | ±0.5pp 0/50；max\|diff\| 2.644/2.100pp | **FAIL**（`SHIFT_DETECTED__D5_ROLLBACK`） |
| M6 | 性能基线不劣化 | 在线 0.0000 s / 离线 8.2910 s | 在线 0.0000 s / 离线 8.4626 s | **PASS** |

- 每个指标均同时给**表观（训练窗）**与**样本外（留出窗）**双列 + `Gap_M` + Wilson CI + BH-FDR q；以样本外为准；Type M / winner's curse 参照虚高 ≈ 4.0pp（M=6）已并列报告。
- 阴性对照越界 ⇒ 退出码 2 禁准入（已实测注入验证）；TOST 自检变异注入 `+2pp` ⇒ `DETECTED`（验证器不恒真）。
- 放行门：**G0 PASS / G1 FAIL / G2 PASS / G3 FAIL / G4 FAIL / G5 PASS** ⇒ `FINAL VERDICT: NOT_ADMITTED`；两轮换 seed / 换 repeats **稳定复现**。
- ⛔ 未调低任何门限、未缩小作用域、未跳过总闸、未事后换零分布。
- ⚠️ **M1 行的 β / p / q 数字一律禁引**（`objective.py:113` 零掩码行记 0 损失的伪影占 β 的 96.97%），见 §4；唯一有效证据是 **M2**。

## 4. 归因链断裂（本轮最重要的诚实结论）

QA 独立读源码（`evaluate.py:342-350, 611-632, 683, 704-713`、`stats.py:267-274, 315-367`；⚠️ 行号为**修复前**口径，本轮 5 项修复使行号整体后移，语义未变）确认：

> **M3 `power(λ)` 与 M4 `FPR` 与 on/off 预训练臂解耦** —— 它们只依赖既有检测器 `uniformity_scan.drift_any` + 合成序列 / H0 MC + seed / repeats / λ；删掉 on 臂这两个数不变。

⇒ M3/M4 证明的是**检测器 α 校准与合成漂移可检出**（度量工具已校准），**不能归因于自监督预训练升级**。与 on/off 相对差**相关**的只有 M1 / M2 / M5，但三者可信度**并不对等**——**真正承载该相对差的只有 M2 一项**：

- **唯一有效证据是 M2**：6/6 个种子全为负，`seed 2031` 的 `q=0.025` 显著（本报告 `M2.oos=−0.005635`、`M2.apparent=−0.004300`）。
- **M1 是已知失效仪器**：`objective.py:113` 对「零掩码行」记 0 损失，该伪影占 β 的 **96.97%**。⇒ **M1 的 β / p / q 数字一律禁引**（本报告 `M1.oos=−0.001063`、`M1.apparent=−0.001146`、`q=1.7e-08` 均为伪影产物，不得作为「预训练无效」的证据）。
- **M5 的判据数学不可达**：±0.5pp 严格等价界需要 `n>19480`，实有 6770（表观）/ 1000（留出）；本报告 `max|diff|` = 2.289513 / 3.000000 pp。⇒ 它的 FAIL 是**样本量决定的必然后果**，不构成 on 臂劣化的证据。

⇒ **「适应能力提升」在本次实现下不能声称**。终态措辞：**未达准入门**，不是失败、不是样本不足；按 D2「未检出≠不存在」、D6「未验证不进生产」；⛔ 不设任何「继续攒样本将来可达」的等待计划。M5 的偏移是**离线推理输出代理**两臂重建边际差（max 3.0pp），生产 `predict` / `predict_position` 由 AST 凭证证明 `IDENTICAL`，⛔ 不写成「线上推理基线已被破坏」。

> **「锁住」到底意味着什么（收窄表述，⛔ 不得外推）**
> - **G1 那把锁是不可达阈值**（M5 需 `n>19480`，实有 6770/1000），**不是「系统正确稳态」**，是判据在当前样本量下永远打不开的算术事实。
> - **G3 / G4 由 M2 实质决定**：`M2.oos=−0.005635`、`M2.apparent=−0.004300`（与 M1 无关）。
> - ⇒ 整体裁定**仍有真实数据成分**（M2 是真实的、方向为负的效应）；但**不得把「锁住」当作数据性质证据**，也⛔ 不得写成「系统正确稳态」。

## 5. 交付文件清单

### 5.1 实现代码（9 文件 / **3852 行**，可直接合入）
| 路径 | 行数 | 职责 |
|---|---:|---|
| `src/core/ssl_pretrain/__init__.py` | 41 | PEP 562 惰性导出，顶层不 import 重模块 |
| `src/core/ssl_pretrain/config.py` | 292 | `SSLConfig` + `resolve_config`，8 开关默认全关、`.tmp/` 白名单、**回滚契约**（总开关关时跳过启用态专属开关校验） |
| `src/core/ssl_pretrain/data.py` | 448 | 只读快照 + 四类 × 四档可控扰动 + 22 跳空锚 / 280 行非模式标注 |
| `src/core/ssl_pretrain/objective.py` | 705 | F1 掩码位重建 + 去噪一致性（纯 numpy/sklearn）；`n_components` / `mask_rate` 冻结为模块常量，不一致显式抛错 |
| `src/core/ssl_pretrain/stats.py` | 430 | `StatAdapter` 唯一防腐层，复用 7 项既有统计设施，import 失败显式抛异常；**不再改任何外部 logger 级别** |
| `src/core/ssl_pretrain/evaluate.py` | 1210 | M1–M6 双列 / 阳性阴性对照 / TOST / G0–G5 放行门 |
| `src/core/ssl_pretrain/stage.py` | 279 | 编排器；off 臂立即返回零成本；**日志静默 try/finally 复原 `manager.disable`** |
| `scripts/run_ssl_pretrain_offline.py` | 141 | 独立离线 CLI（退出码 0/2/3）；**日志静默同样 try/finally 可复原** |
| `scripts/verify_ssl_equivalence.py` | 306 | off 臂 AST 等价凭证 + 自检变异注入 |

> 行数为本轮修复后的实测值（`wc -l`）。修复前合计 3731 行（`stats.py` 413 / `config.py` 270 / `objective.py` 681 / `evaluate.py` 1171 / `stage.py` 270）；本轮 6 项代码修复净增 121 行（含回滚契约、两处 try/finally、显式拒绝、如实措辞与注释）。文档早期版本的 `3728` / `stats.py 410` 为修复前笔误。

### 5.2 回归测试（4 文件 / **46 个 `def test_`** / **92 个收集项**，QA 产出）
`tests/unit/test_ssl_pretrain_{config,perturbation,evaluator,stage}.py`

- 两个数各是什么：**46** = 源码里 `def test_` 的函数个数；**92** = `pytest --collect-only` 的收集项（差额 46 来自 `@pytest.mark.parametrize` 展开）。
- 逐文件收集项：`config` 48 / `perturbation` 14 / `evaluator` 13 / `stage` 17。
- 修复前为 45 个 `def test_` / 87 个收集项；本轮 **+1 个函数、+5 个收集项**（`PL5_SSL_PRETRAIN=0` 时启用态专属开关非法值不抛的回滚契约用例）。早期文档的「4 文件 / 86 项」为错误计数。

### 5.3 设计文档（4 份）
`deliverables/software-company/pl5-ssl-pretrain-{context,guardrail-consistency,prd,architecture}-2026-11-06.md`

### 5.4 验证产物（`.tmp/`，⛔ 未落 `logs/`）
`.tmp/ssl_pretrain_20261106/{control_report.json,control_report.txt,equivalence_proof.json}`、`.tmp/ssl_pretrain_qa/QA_VERIFICATION_REPORT.md`、`.tmp/ssl_pretrain_fix/`

> ⚠️ **取证方法学提醒**：`.gitignore:18` 忽略 `/logs/`，因此**用 `git status` 证明「`logs/` 零写入」是空断言**（被忽略的目录根本不会出现在 `git status` 里）。要证明零写入，必须用下面任一**内容级**手段，⛔ 不得再用 `git status`：
> 1. `size + mtime_ns` 插桩：跑前/跑后对 `logs/**` 逐文件记录 `(size, st_mtime_ns)`，比对差异；
> 2. 字节偏移 diff：跑前记录各文件长度，跑后按 `offset` 读取新增字节，断言为空；
> 3. 或直接对 `logs/` 做只读快照哈希（`sha256` 全量）前后比对。
> 同理，`models/` / `data/` / `config/` / `health/` 的写入证明也不得只依赖 `git status`（这些目录**不是**全量忽略，但仅凭 porcelain 状态无法区分「未变」与「被 .gitignore 遮蔽」）。
>
> **实测坐实（2026-11-06 修复轮次）**：一轮作业 40 分钟内，`logs/cycle_sentinel.log`（每 5 min 心跳）、`logs/pl5_guard.log`（每 ~60 s keep-alive）、`logs/system.log` **持续增长**（来源是常驻守护进程 + `pre_deploy_smoke.py` 自身的日志通道，17:37:04–05 追加 2 行），而 `git status --porcelain` 一条都看不见 —— 该空断言由此被直接坐实。对照：`grep -c "ssl_pretrain"` 在 `logs/system.log` / `cycle_sentinel.log` / `pl5_guard.log` 中均为 **0**，即 SSL 新代码本身零日志写入。

### 5.5 零改动锚点（明确登记）
`auto_scheduler_v8.py`、`enhanced_predictor.py`、`collector.py`、`tests/conftest.py`、`scripts/daily_check.py`、`requirements.txt`、`CONTRACT_LOCK.json`、`models/enhanced_predictor_v10.pkl`、`check_evolution_discipline.py` / D1–D8、`_archive/.../augmentation.py`（⛔ 不复活，不引入 `imblearn`/SMOTE）。

## 6. 必要配置项（8 个 `PL5_SSL_*`，默认全关）

| 键 | 默认 | 说明 |
|---|---|---|
| `PL5_SSL_PRETRAIN` | `0` | 总开关；不在 `("0","false","off","no","")` 才启用 |
| `PL5_SSL_OBJECTIVE` | `f1_masked_denoise` | 目标族（预注册冻结） |
| `PL5_SSL_DRIFT_LAMBDA` | `0.0,0.05,0.10,0.20` | 合成漂移四档 |
| `PL5_SSL_PERTURB_PROFILE` | `all` | 扰动类别 |
| `PL5_SSL_SEED` | `20261106` | 复现种子 |
| `PL5_SSL_AB_ARM` | `both` | off / on / both |
| `PL5_SSL_REPORT_DIR` | `.tmp/ssl_pretrain_20261106/` | ⛔ 拒绝 `logs/`/`models/`/`data/`/`config/` 与路径穿越 |
| `PL5_SSL_OFFLINE_ONLY` | `1` | 独立离线阶段，不进主链计时（别名 `PL5_SSL_PRETRAIN_OFFLINE_ONLY` 保守收敛） |

**回滚**：把 `PL5_SSL_PRETRAIN` 置 `0`（或全部 unset）即为 off 臂，逐字节等价、零新 import、在线 0 秒；AST 等价凭证 `IDENTICAL` + 自检变异检出 True 已证明「既有生产 `.py` 零改动」。产物全部在 `.tmp/`，删除即回滚，无运行态残留。

> **回滚契约（本轮修复，`config.py::resolve_config`）**：总开关判定为关闭时，`PL5_SSL_OBJECTIVE` / `PL5_SSL_DRIFT_LAMBDA` / `PL5_SSL_PERTURB_PROFILE` / `PL5_SSL_AB_ARM` 属**启用态专属开关**，其取值**不再解释、不再校验**，直接返回 dormant 配置（安全默认值）。此前 `PL5_SSL_PRETRAIN=0` + 任一非法值（如 `PL5_SSL_OBJECTIVE=''`、`PL5_SSL_DRIFT_LAMBDA='0'`）仍会抛 `SSLContractViolation`，回滚开关形同虚设。`PL5_SSL_SEED` 与 `PL5_SSL_REPORT_DIR` 与总开关无关，仍无条件校验。

## 7. 复现命令

```bash
cd /f/PL5
export PATH="/c/Users/Administrator/AppData/Local/Programs/Python/Python312:/c/Users/Administrator/AppData/Local/Programs/Python/Python312/DLLs:$PATH"
PY=venv/Scripts/python.exe

# 量化对照（默认 N=2000，快速验证可减小 repeats）
$PY scripts/run_ssl_pretrain_offline.py --arm both --repeats 200 --seed 20261106 \
    --report-dir .tmp/ssl_pretrain_20261106/

# off 臂等价性凭证
$PY scripts/verify_ssl_equivalence.py

# 定向回归（⚠️ 必须走 build_clean_env()，裸 pytest 会 111 passed + 57 errors）
# 原因：本仓 tests/conftest.py 会注入「周期守卫 / 互锁门」等环境变量，
# 裸跑时这些守卫对 ssl_pretrain 的离线用例生效并直接 error；
# scripts/run_audit_clean.py::build_clean_env() 会剥离守卫注入、给出干净 env
# （另需 PL5_SKIP_INTERCYCLE_GATE=1 跳过跨周期门）。⛔ 不要用「调低阈值 env」代替。
$PY -c "
import subprocess, sys
sys.path.insert(0, r'F:\PL5')
from scripts.run_audit_clean import build_clean_env
env = build_clean_env(); env['PL5_SKIP_INTERCYCLE_GATE'] = '1'
r = subprocess.run([sys.executable, '-m', 'pytest',
  'tests/unit/test_ssl_pretrain_config.py', 'tests/unit/test_ssl_pretrain_perturbation.py',
  'tests/unit/test_ssl_pretrain_evaluator.py', 'tests/unit/test_ssl_pretrain_stage.py',
  'tests/unit/test_o37_logger_namespace.py', 'tests/unit/test_evolution_discipline.py',
  'tests/unit/test_ruff_f821_gate.py', 'tests/unit/test_production_write_isolation.py',
  '-q', '-p', 'no:cacheprovider',
  '--basetemp=F:/PL5/.tmp/ssl_fix_basetemp',
  '-o', 'log_file=F:/PL5/.tmp/ssl_fix_pytest.log'], cwd=r'F:\PL5', env=env)
print('RC', r.returncode); sys.exit(r.returncode)"

$PY scripts/pre_deploy_smoke.py
$PY scripts/check_evolution_discipline.py --quiet
```

## 8. 边界与遗留（诚实）

- **待客户拍板**：Q-A 预训练是否允许作为独立离线阶段（默认允许）、Q-B 覆盖基线允许增加秒数（默认 0 秒）、Q-C 等价界档位（默认 ±0.5pp 严格 / ±1.0pp 宽松并列取保守者）。
- **护栏核对**：「后续升级演进须明确排除相关约束」这一精确表述在真源中不存在；客户历史决定废止的是「i.i.d. 作为上限 / 停止优化 / 先验判噪声 / 禁止新增特征模型的禁令」（已落地当前配置，非仅面向未来），**明确保留**零假设 / 置换 / FDR（D8）。默认按解读 A 继续，⛔ 未删护栏、未改 D1–D8、未改验收方向。射程若需改为 B/C，须客户明确同意并走 D8 修订流程。
- **M5 口径**：离线代理偏移按 D5 判回退、D6 不进生产路由；它不是线上推理基线被破坏的本体结论。
- **⚠️「零写入」取证方法学**：`.gitignore:18` 忽略 `/logs/`（`:17` 忽略 `/data/`），所以**用 `git status` 证明「`logs/` 零写入」是空断言**——被忽略的目录不会出现在 `git status` 里，写入了也看不见。必须改用 `size + mtime_ns` 插桩、按字节偏移 diff、或前后 `sha256` 全量比对（详见 §5.4）。本报告此前的「5 个生产根新增删除 hard 项 = 0」由 `test_production_write_isolation.py` 的插桩式哨兵支持，**不是**由 `git status` 支持。
- **⚠️「锁住」语义已收窄**：**G1 那把锁是不可达阈值**（±0.5pp 需 `n>19480`，实有 6770/1000），不是「系统正确稳态」；**G3/G4 由 M2 实质决定**（`M2.oos=−0.005635`、`M2.apparent=−0.004300`，与 M1 无关）。整体裁定仍有真实数据成分，但**不得把「锁住」当数据性质证据**。M1 的 β / p / q 因 `objective.py:113` 的零掩码行伪影（占 β 的 96.97%）**一律禁引**。
- **未验证项**：未跑全量 `pytest tests`（本轮已由前序 B-2 实测 2868 passed / 42.60% 覆盖率，无重复必要）；on 臂未接入生产路由（按设计默认不接）；动态导入侧未审计。
- **⛔ 不做**：不删护栏、不改纪律、不调门限、不缩小 `--cov`、不跳过总闸、不复活 SMOTE 归档模块、不把 280 重复行当模式、不设等待计划、不 commit/push、不动 `backups/`。

---

**终态**：升级可回滚、可对比、可复现，回归网全绿、生产零影响；在预注册判据下**未达准入门**，`FINAL VERDICT: NOT_ADMITTED` —— 维持 off 臂为生产默认。⚠️ 但「锁住」不等于「系统正确稳态」：G1 是不可达阈值（`n>19480` vs 实有 6770/1000），真正有数据成分的是 **M2**（`oos=−0.005635`、`apparent=−0.004300`，6/6 种子为负、seed 2031 `q=0.025` 显著），而 M1 的 β/p/q 因零掩码行伪影禁引。任何把本次结果包装成「适应能力已提升」的表述都与实测数字相悖，不予采纳。
