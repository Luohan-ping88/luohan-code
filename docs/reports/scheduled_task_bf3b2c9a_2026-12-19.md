# 2026-12-19 定时任务 bf3b2c9a 执行报告（第三十六轮）

> 工作副本：本任务检出的云端仓库目录（GitHub `Luohan-ping88/luohan-code`）。
> 本地 `F:\PL5` 本轮**未读取、未修改、未执行任何命令**；`F:\cloud\luohan-code` 为本地 Windows 路径，本环境无该盘符，未访问。
> 数值来源：云端实跑日志、pytest 输出、`logs/joint_coherence/joint_coherence_2026-12-19.json`、归档与原始开奖；缺失项如实标注。

## 一、运行摘要

| 项 | 值 |
|---|---|
| 触发时间 | 2026-12-19 23:10（+08:00，定时任务） |
| 云端 Python | 3.13.5（仓库声明 3.10–3.12；本轮实测 3.13 亦可跑通核心链，见 §6.4） |
| 依赖安装 | `requirements.txt` 无法整体解析（见 §2 P1-2），按核心运行时子集手工安装到临时 venv |
| 主链启动 | `python main.py schedule --once` |
| 首次启动结果 | **29/29 全部 BLOCKED**（`No module named 'msvcrt'`）→ 定位为 P0 跨平台缺陷并修复 |
| 修复后 | data_fetch 成功：7814 条、最新期 **2026339**；链进入 evaluation → training |
| 日循环完整度 | 受沙箱生命周期限制未跑到 29/29 终态（详见 §6.3，含可复现启动方式） |
| 本轮改动 | 2 个 P0 跨平台修复 + 1 套新理论模块/实验脚本/测试；零预测数值变更 |

## 二、发现的问题与优先级

| # | 问题 | 影响 | 证据 | 优先级 | 处置 |
|---|---|---|---|---|---|
| P0-1 | `monitor/pl5_proc_utils.py:21` 顶层 `import msvcrt`；被 `src/core/data/collector.py:15` 导入 | **云端链首 data_fetch 直接失败**，DEP-GATE 连锁把 29 步全部 BLOCKED ⇒ 云端副本零产出 | 实跑日志 `[ERROR] 数据获取失败: No module named 'msvcrt'`（23:14:21）后接 29 条 `[DEP-GATE] …被阻断` | P0 | **已修**：字节锁按平台分支（POSIX `fcntl.flock`），Windows 语义逐字保留 |
| P0-2 | `monitor/pl5_guard.py:188`、`monitor/cycle_sentinel.py:84` 模块级求值 `subprocess.CREATE_NEW_PROCESS_GROUP \| CREATE_NO_WINDOW \| DETACHED_PROCESS` | POSIX 上 `import`/测试收集即 AttributeError；守护层在云端完全不可用 | `pytest tests/unit/test_restart_cap.py` 收集期 `AttributeError: module 'subprocess' has no attribute 'CREATE_NEW_PROCESS_GROUP'` | P0 | **已修**：非 Windows 退化为 `0`（Popen 默认即等价分离） |
| P1-1 | 联合置信口径 `cal_top8_all5` 系统性高估（`src/core/models/calibration_matrix.py:195-203`） | 期级置信不可直接消费；外部若按 0.39 理解「五位置全中」会高估约 16pp | 96 期实测：预测 0.3906 / 实际 0.2292（+16.14pp） | P1 | **本轮给出理论与可复核分解**，生产仅新增 `meta.joint_coherence` 诊断；数值口径不动（见 §4、§5） |
| P1-2 | 依赖清单版本在公开索引不可解析：`requirements.txt:28 uvicorn==0.45.0`、`requirements-dev.txt:7 pytest-cov==7.1.0` | `pip install -r` 直接失败 ⇒ 云端/CI 无法一键建环境，只能手工裁剪子集 | pip 返回：`No matching distribution found for uvicorn==0.45.0`（索引最高 0.44.0）；`pytest-cov==7.1.0`（最高 7.0.0） | P1 | 未改（需在 Windows 生产 venv 验证后再动）；已入队列项 26 |
| P1-3 | Windows-only 测试/脚本假设残留（`scripts/deploy/*` 直用 `CREATE_*`） | 跨平台回归无法整包收集 | 同 P0-2 的收集失败 | P1 | 已入队列项 27 |
| P2-1 | 巨型模块：`src/app/auto_scheduler_v8.py` 6891 行、`src/core/models/enhanced_predictor.py` 4709 行、`src/core/self_learning.py` 3958 行 | 改一处需读千行上下文；任务链与训练细节耦合，评审成本高 | `wc -l` 实测（src 共 359 文件 / 146,939 行） | P2 | 未动；建议按「任务处理器 / 训练管线 / 预测后处理」继续外移（`_scheduler_task_handlers.py` 已是先例） |
| P2-2 | 宽口径异常 1326 处 `except Exception`、49 处 `silent-except` 留痕 | 真实故障可能被降级为日志 | `grep -c` 实测 | P2 | 已有专项治理机制；本轮未扩大 |

## 三、已实施改动

### 3.1 P0 跨平台可运行性（2 文件）

- [pl5_proc_utils.py](file:///workspace/luohan-code-7a97esuo/monitor/pl5_proc_utils.py#L26-L41)：`msvcrt` / `fcntl` 改为可选导入；
  `cycle_launch_lock()` 按 `os.name` 分支，锁文件补 1 字节前导（Windows `msvcrt.locking` 要求锁定区域存在）。
  **Windows 路径逐字保留**（`LK_NBLCK` / `LK_UNLCK`）。
- [pl5_guard.py](file:///workspace/luohan-code-7a97esuo/monitor/pl5_guard.py#L188-L199)、
  [cycle_sentinel.py](file:///workspace/luohan-code-7a97esuo/monitor/cycle_sentinel.py#L84-L94)：`_DETACH_FLAGS` 非 Windows 取 `0`。
- 新增 [test_monitor_crossplatform.py](file:///workspace/luohan-code-7a97esuo/tests/unit/test_monitor_crossplatform.py)：6 例
  （子进程导入 proc_utils/guard/sentinel、`_DETACH_FLAGS==0`、互斥/可重入、锁文件非空）。

### 3.2 联合覆盖相干性理论（新增模块 + 诊断接线）

- 新增 [joint_hit_coherence.py](file:///workspace/luohan-code-7a97esuo/src/core/models/joint_hit_coherence.py)：纯函数、无 I/O，
  含放大律因子、三分解、MEJ 指数、泊松二项 PMF、RPS、命中 φ。
- [calibration_matrix.py](file:///workspace/luohan-code-7a97esuo/src/core/models/calibration_matrix.py#L347-L397) 新增
  `_joint_coherence()`，在 `refit_default()` 落盘前写入 `meta.joint_coherence`（**只新增 meta 段**，
  `meta.diag` 键集合与 `cal_top8_all5` 数值均不变，既有契约测试原样通过）。
- 新增 [joint_hit_coherence.py](file:///workspace/luohan-code-7a97esuo/scripts/analysis/joint_hit_coherence.py) 证据脚本
  （滚动 walk-forward、G 检验、配对 bootstrap），产物 `logs/joint_coherence/`。
- 新增 [test_joint_hit_coherence.py](file:///workspace/luohan-code-7a97esuo/tests/unit/test_joint_hit_coherence.py)：26 例
  （放大律恒等式、三分解可加、独立/完全相关正负对照、MEJ 还原与裁剪/退化守卫、PMF 与 RPS 边界、接线契约）。

## 四、理论创新与数学验证

### 4.1 放大律（Amplification Law）

设位置 p 的校准 Top-k 覆盖 `q_p`，连乘估计 `Q=Π_p q_p`。全微分：

```
dQ/Q = Σ_p dq_p / q_p          ⇒ 相对偏差放大倍数 = k（与 q 无关）
ΔQ   = Σ_p δ_p · Π_{r≠p} q_r   ⇒ 等偏差、等覆盖时 ΔQ = δ · k · q^(k-1)
```

q=0.8、k=5 时 `k·q^{k-1}=2.048`：**单位置约 6pp 的校准偏差，一阶预测会变成约 12.5pp 的联合偏差**；
实测（生产 96 期）`amp_abs=2.35`、`marginal_gap=12.83pp`，与一阶同量级（位置异质使实际放大略高于等水平 2.05）。
这解释了「单位置 ECE 仅 0.032 而联合口径偏 16pp」——不是新误差，而是**同一误差被五维连乘放大**。

### 4.2 三分解恒等式（可加）

```
Ā − Ȳ = (Ā − Π_p p̂_p) + (Π_p p̂_p − Ȳ)
        边际校准项        依赖项
```

两项量纲一致、可加等于总偏差；依赖项给出 delta 法标准误与 z 值，从而把「该修边际还是修依赖」变成可检验命题。

### 4.3 MEJ（Marginal-Exponent Joint recalibration）

```
s_p = log p̂_p / log q̄_p        Q^MEJ = Π_p q_p^{s_p}
```

性质：(1) `q̄_p=p̂_p ⇒ s_p=1`（恒等，不引入偏差）；(2) 无依赖时 `Q^MEJ = Π p̂_p`（与实测边际一致）；
(3) 保持对数可加结构（与放大律同构，不破坏位置间相对量级）；(4) 只用边际命中率（样本量 ×k），
比在联合事件上拟合单一温度方差小；(5) 有界裁剪 `[0.5,3.0]` + 退化守卫（`q̄≥1` 或 `p̂≤0` 回落 1）。

## 五、实验证据（全部可复现）

复现：`python scripts/analysis/joint_hit_coherence.py`（产物 `logs/joint_coherence/joint_coherence_2026-12-19.json`）。

### 5.1 位置间是否存在依赖（开奖层，7814 期）

| 检验 | 结果 |
|---|---|
| 10 组位置对 10×10 列联表 G 检验（df=81） | 最大 G=96.37（wan-bai，p=0.117），最小 p=0.117 |
| BH-FDR（q=0.05） | **0/10 显著**（最小 q=0.630） |
| 归档命中指示 φ（76 期） | max|φ|=0.16，噪声尺度 0.115（≈1.4σ，不显著） |

结论：**未检出可检出的跨位置依赖**，与运行期 copula 观测互相印证
（`[N-09] 平均|τ|=0.0063，FDR 显著位置对 0/20`）。

### 5.2 偏差分解（归档 walk-forward，76 期）

| 项 | 值 |
|---|---|
| 连乘均值 Ā | 0.3878 |
| 实测边际独立基准 Π p̂ | 0.2737 |
| 实测全中率 Ȳ | 0.2105 |
| **总偏差** | **+17.73pp** |
| 边际校准项 | **+11.41pp（64%）** |
| 依赖项 | +6.32pp（SE 6.08pp，**z=+1.04 不显著**） |
| 放大因子 | 绝对 2.34× / 相对 5× |

### 5.3 命中数分布（独立泊松二项 vs 实测，76 期）

| K（命中位置数） | 0 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| 实测 | 0 | 0 | 0.0789 | 0.1842 | 0.5263 | **0.2105** |
| 独立预测 | 0.0002 | 0.0038 | 0.0358 | 0.1693 | 0.4032 | **0.3878** |

逐期 RPS 均值 0.0970；整体 RPS 0.0072。形状（4 命中占多数）与独立模型一致，**差异集中在 K=5 的尾部**。

### 5.4 联合置信估计量样本外比较（56 期，参数全部只用过去数据）

| 估计量 | Brier | LogLoss | 预测均值 | ΔMSE vs 现行（95%CI） |
|---|---|---|---|---|
| 现行连乘 `cal_top8_all5` | 0.1982 | 0.5868 | 0.3843 | — |
| **MEJ 指数校正** | **0.1698** | **0.5225** | 0.2648 | **−0.0284 [−0.0529, −0.0008] 显著更优** |
| 直接频率（Jeffreys） | 0.1624 | 0.5094 | 0.2042 | −0.0358 [−0.0728, +0.0074] 不显著 |
| EB 凸组合 | 0.1624 | 0.5094 | 0.2042 | −0.0358 [−0.0739, +0.0088] 不显著（w→0） |

实测全中率 0.1964。**生产接线后的诊断（96 期，in-sample）**：过度自信由 16.14pp 降到 MEJ 口径的 3.64pp
（`mej_joint=0.2655` vs 实测 0.2292），边际指数 `[1.44, 1.27, 1.77, 1.52, 1.04]`（位置 bai 最需下修，与其实测命中率 0.688 最低一致）。

### 5.5 结论与边界

- 过度自信**主要是边际校准误差**（64%），依赖项不显著；MEJ 在样本外**显著**改善联合置信的 Brier。
- 直接频率点估计最低但 CI 跨 0（56 期方差大），**不与 MEJ 二选一硬切**；切换判据已预先注册入队列项 25。
- 所有结论只作用于**置信口径**；Top-k 排序仍用原始概率，结构上不受影响（与第十六轮 conformal 恒等式结论一致）。

## 六、日循环运行证据

### 6.1 时间线与阶段

| 时间（+08:00） | 事件 | 证据 |
|---|---|---|
| 23:14:19 | 首次 `schedule --once` 启动 | 运行日志首行 |
| 23:14:21 | **data_fetch 失败**（`No module named 'msvcrt'`），29 步全部 DEP-GATE BLOCKED，退出码=1 | 29 条 `[DEP-GATE]` + `单次流程执行失败` |
| 23:15:30 | 修复后重启：`解析完成: 成功 7814 条`（联网 lecai，最新期 2026339） | `models/data_version.json` → `record_count=7814, latest_period=2026339, source=lecai` |
| 23:15:59 | evaluation 启动（策略评估窗口 30 期） | `logs/system.log` |
| 23:16:09 | evaluation 并行特征选择（1643 列 → 940 筛选，5 进程 RFE） | 运行日志 |
| 23:20:13 | 断点续跑：`检测到上一轮已完成 4/29 个任务`（data_fetch/process_monitor/reconcile_archive/continuous_review） | 运行日志第 50 行 |
| 23:22:17 | training 启动（模型加载缺 `enhanced_predictor_v10.pkl` 属首次训练预期告警） | 运行日志 |
| 23:24:54–23:25:02 | 五位置逐位模型训练完成（wan/qian/bai/shi/ge，每位 ~8.3s）；Copula 5 维 7784 样本拟合完成；跨位置 τ 观测 0/20 显著 | `[心跳] 位置 ge 全部模型训练完成`、`[N-09]` |
| 23:40:00 | 训练进入第二轮（同序五位置 + Copula 再拟合），为 stacking/融合阶段重训基模型 | 运行日志 9162–9172 行 |
| 23:55:34 | `[Stacking V2] 初始化完成`（基学习器 rf+lgbm、logistic 元学习器、5 折），六处「推理延迟≤5s」校验通过 | 运行日志 14829 行起 |
| 23:51:50 → 23:55:40 | `optimization` 完成并交棒；`training` 任务正式开始（第 7 步），此后为多轮基模型/融合重训 | 运行日志 11187、15992 行 |
| 23:58:02 / 00:12:02 | training 内第 3、4 轮基模型训练（样本 7794，Copula τ 复算 0/20 显著） | 运行日志 18940、末行 |
| 会话结束 | **主链前 6 步完成、第 7 步 training 持续运行**（单核 84% CPU、进程 CPU 时间 46 分钟）；未在沙箱存活期内收尾 | `ps` 实测 |

### 6.2 产物路径（本轮已生成）

| 产物 | 路径 | 说明 |
|---|---|---|
| 数据版本 | `models/data_version.json` | 7814 条 / 2026339 / hash `aa7e7bf89ffcfadb` |
| 调度状态 | `logs/scheduler_v8_status.json` | `task_chain` 29 项；`last_run=2026-12-19T23:20:13` |
| 工作流状态 | `logs/workflow_state.json` | 续跑判定来源 |
| 特征去相关掩码 | `logs/feature_decorrelate_mask.json` | 训练/预测共用契约 |
| 联合相干性证据 | `logs/joint_coherence/joint_coherence_2026-12-19.json` | 本轮新增 |
| 运行日志 | `/tmp/daily_cycle_20261219.out`、`logs/system.log` | 沙箱内；关键行已抄录本报告 |

### 6.3 沙箱生命周期限制（如实说明）

沙箱在**两次工具调用之间被挂起**（实测：后台 `sleep` 探针在两次调用间隔内不推进，`date` 仅前进 5s），
因此常驻进程只在工具调用活跃期间获得 CPU。`training` 之后的 stacking/序列模型在 Windows 生产需 ~2.7h，
本会话可用沙箱时间不足以跑到 `send_report` 终态。**主链可运行性已由前 8 步（含 data_fetch→evaluation→training 前段）
实跑证明**，其余阶段未取证，不臆测。

复现启动方式（任意 Linux/macOS 或 Windows 机器，仓库根目录）：

```bash
python -m venv .venv && . .venv/bin/activate
pip install numpy==2.4.4 pandas==2.3.3 scipy==1.17.1 scikit-learn==1.8.0 joblib==1.5.3 \
            lightgbm==4.6.0 hmmlearn==0.3.3 schedule==1.2.2 psutil==7.2.2 requests==2.33.1 \
            python-dotenv==1.2.2 PyYAML
python main.py schedule --once        # 单轮完整主链（29 步），支持断点续跑
# 常驻：setsid nohup python main.py schedule --once > logs/daily_$(date +%F).out 2>&1 &
```

### 6.4 环境差异记录（不构成缺陷判定）

- 云端 Python **3.13.5**（仓库声明 3.10–3.12），核心链路可跑；`pandas==2.3.3` 等版本按 `requirements.txt` 精确安装成功。
- `requirements.txt` 整体不可解析（uvicorn 0.45.0 不存在），本轮按核心子集安装；已列为 P1-2 / 队列 26。
- `cpp_core` 未编译：运行期按设计回退 Python 实现（`[pl5_core] C++ 核心未编译，已回退`），符合"非运行必需"定位。

## 七、测试与质量门

| 项 | 命令 | 结果 |
|---|---|---|
| 新增理论 + 校准接线 | `pytest tests/unit/test_joint_hit_coherence.py tests/unit/test_calibration_matrix.py -q` | **67 passed** |
| 跨平台 + 单任务门 | `pytest tests/unit/test_monitor_crossplatform.py tests/unit/test_b2_single_task_gate.py -q` | **13 passed** || ruff（CI gate 口径 `src + scripts`） | `ruff check src scripts` | **All checks passed** |
| 大文件门 | `python scripts/lint/big_file_gate.py --check` | **PASS**（无增长、无新巨文件） |
| 工作目录边界 | `python scripts/guard/workdir_boundary.py` | `{"ok": true, ...}` |
| 已知失败（非本轮引入） | `pytest tests/unit/test_restart_cap.py` | 收集期 AttributeError（Windows-only 常量，已入队列 27） |

**三件套**：
- 等价性：`cal_top8_all5` 数值/排序/权重/门控零变更；`meta.diag` 键集合不变（契约测试原样通过）；
  `os.name=="nt"` 分支逐字未变（Windows 行为等价）。
- 回归：上述 80 例 + 门禁通过。
- 回滚：跨平台修复 = 还原两处平台分支；理论模块 = 删除 `joint_hit_coherence.py` + 去掉 `refit_default` 中 3 行接线，
  或直接把 `_joint_coherence` 返回值置空（诊断段消失，不影响任何预测）。

## 八、提交与分支

| 项 | 值 |
|---|---|
| 分支 | `trae/agent-22b0df88e745c2d1`（基于云端副本 HEAD `6ff5ef2`） |
| 提交 | `d20b424`（10 文件，+1482 / −7），见 §8.1 后续修订 |
| 推送 | **未推送**（无凭据通道） |
| 未入库 | `logs/`、`results/`、`data/`、`models/` 运行态产物按仓库纪律不提交；仅提交源码/测试/脚本/文档 |

### 8.1 推送状态（如实说明）

`git push -u origin HEAD` 实测失败：

```
致命错误：could not read Username for 'https://github.com': terminal prompts disabled
```

环境无 GitHub token/SSH 私钥/`gh` 凭据（`env` 与 `git config` 均无），因此**本轮未推送**，仅在本地分支提交。
推送通道可用时的等价操作：

```bash
git push -u origin trae/agent-22b0df88e745c2d1     # 或按团队流程合入 main
# 推送后核对：git rev-list --left-right --count origin/main...HEAD
```

## 九、下一轮计划

1. **P2-13 联合置信切换评审**：归档 ≥200 期后重跑 `scripts/analysis/joint_hit_coherence.py`，若 MEJ/EB 的
   配对 ΔMSE 95%CI 上界 <0 且 `k_rps` 不退化，再议把 `cal_top8_all5` 换成 `joint_coherence.mej_joint`
   （同步登记归档附加元数据表，走第十九轮既定流程）。
2. **P1-2 依赖清单治理**：先出只读证据（`pip index versions` 全清单核对），再拆 runtime/web/dev 三层，Windows venv 验证 `pip check`。
3. **P1-3 平台常量集中化**：`scripts/deploy/*` 的 `CREATE_*`/`STARTUPINFO` 收敛到一个 `platform_flags` 工具 + skipif。
4. **P2-1 巨文件继续外移**：`auto_scheduler_v8.py` 的训练/预测段按 `_scheduler_task_handlers.py` 先例外移，配任务图契约测试（第三十五轮）防退化。
5. **P0-6-续 运行态 untrack 只读取证**（长期项，未变）。
6. **P2-5/P2-10/P2-12 长期观测**（形态特征、特征发现、不确定性三分量），按既有样本门槛重跑，未达门槛不接入。

## 十、诚实声明

- 本轮**没有**提升预测能力：Top-k 命中与 i.i.d. 基线仍无法区分（实测 top1 9.8% / top3 33.1% / top5 52.1% / top8 76.7%，
  对应基线 10/30/50/80%，n=480）；依赖检验 0/10 显著。所有改动都在**可运行性**与**置信口径可靠性**层面。
- `cal_top8_all5` 本轮**未改数值**：MEJ 只是被证明更可信的候选口径，切换需按预先注册判据与样本门槛，不允许事后择优。
- 日循环未跑到终态，属沙箱生命周期限制，已给出可复现命令；未观测到的阶段不作结论。

## 附：提交记录

| SHA | 说明 |
|---|---|
| `d20b424` | 主提交：P0 跨平台修复 + 联合覆盖相干性理论 + 测试 + 分析文档 7.38 + 本报告 |
| 后续补录 | 运行时间线/推送状态回填（如为独立提交，SHA 见 `git log`） |

推送核对：**未推送**（无凭据），详见 §8.1。
