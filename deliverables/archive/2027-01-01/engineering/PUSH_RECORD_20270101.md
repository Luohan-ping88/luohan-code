# 交接与推送记录 · 2027-01-01 夜轮

## 1. 分支与提交

| 项 | 值 |
|---|---|
| 基线（远端 `main`，动手前 `git ls-remote` 复核） | `b4ceb3fe9eb64eaac31c1fcd55d471f7dcce624d` |
| 工作分支 | `eng/quality-20270101`（从基线新建，非 detached HEAD） |
| 本轮提交 | **`84cfdf56393a8abc7e81d42975a6f0e7b3474b42`** |
| 提交内容 | `src/core/models/mamba_predictor.py`（+27/−13）、`tests/unit/test_mamba_forward_equivalence.py`（新增 184 行） |
| 提交后工作树 | 干净（`git status --short` 空） |
| 本地分支历史深度 | 424 commits（本轮为打包做了一次 `git fetch --unshallow`，从 depth=1 补全历史） |

`git log --oneline -3`：

```
84cfdf5 perf(mamba): SSM 前向两处逐时间步循环向量化（逐位等价，实测 1.39-1.62x）(2027-01-01)
b4ceb3f feat(sum_tail): 和尾约束逐位候选推理接入（训练/推理/自学习台账回封）(2027-01-01)
```

## 2. 推送结果：**未推送（环境无凭据）**

```
$ GIT_TERMINAL_PROMPT=0 git push -u origin eng/quality-20270101
致命错误：could not read Username for 'https://github.com': terminal prompts disabled
PUSH_EXIT=128
```

处置（遵守边界：不接触、不写入任何凭据）：

- 未配置 `credential.*`、未设置/读取任何 token、未尝试替代协议。
- 改走 **bundle 交接**（见 §3），远端 `main` 与 `eng/quality-20270101` 均未被本任务修改。

## 3. bundle 自足交接（上轮遗留项，本轮闭环）

| 项 | 值 |
|---|---|
| 产物 | `/home/trae/pl5-archive/2027-01-01/engineering/luohan-code-20270101-all.bundle`（35 MB） |
| 生成命令 | `git bundle create <f> --all`（**不再**是上一轮的 `main..` 增量包） |
| `git bundle list-heads` | `84cfdf5 refs/heads/eng/quality-20270101`；`b4ceb3f refs/heads/main`；`b4ceb3f refs/heads/trae/agent-5daafa390a09aa45`；`84cfdf5 HEAD` |
| `git bundle verify` | **"这个归档包记录一个完整历史"**（sha1） |
| **空目录安装校验** | `git clone --no-local <bundle> work` → **成功**，`HEAD=84cfdf5`，分支 `eng/quality-20270101`，`rev-list --count HEAD = 424` |
| 克隆内可运行校验 | `python -m compileall -q src` exit 0；`pytest tests/unit/test_mamba_forward_equivalence.py` → **15 passed**（9.56 s） |
| 克隆内依赖校验 | `pip install --dry-run -r requirements.txt` → **失败**：`uvicorn==0.45.0` 不在索引（最高 0.44.0）。与 bundle 无关，属仓库依赖清单缺陷（已登记 P1） |

完整日志：`BUNDLE_VERIFY_20270101.log`。

### 恢复步骤（拿到 bundle 即可用，无需前置提交）

```bash
git clone --no-local /home/trae/pl5-archive/2027-01-01/engineering/luohan-code-20270101-all.bundle work
cd work && git rev-parse HEAD     # 期望 84cfdf56393a8abc7e81d42975a6f0e7b3474b42
git checkout eng/quality-20270101 # 已默认在该分支
# 若要送回远端（有凭据的环境）：
git remote add origin https://github.com/Luohan-ping88/luohan-code.git
git push -u origin eng/quality-20270101
```

## 4. 交接清单

| 文件 | 内容 |
|---|---|
| `QUALITY_REVIEW_20270101.md` | 结构与质量梳理（问题→影响→建议→优先级，含前 5 条与文件行号） |
| `GATE_GRADING_20270101.md` | 门控分级复核（通过率 / 误杀率 / 校准证据 / 判据缺口） |
| `GATE_GRADING_20270101.json` | 6 条主张的逐条裁决（含 checks / stats / CI / 合并裁决） |
| `gate_grading_20270101.py` | 分级复核复现脚本（只读） |
| `GATES_20270101.md` | 本轮门禁实际数字汇总 |
| `gate_ruff.log` / `gate_big_file.log` / `gate_broad_except.log` / `gate_broad_except_pristine_baseline.log` / `gate_runtime_vcs.log` | 各门禁原始日志 |
| `broad_except_per_file_current.json` / `…_prev_round.json` | 宽泛 except 逐文件对账（定位 +5 的来源） |
| `pytest_related.log` / `smoke_e2e_full_pipeline.log` / `smoke_main_help.log` | 测试与冒烟日志 |
| `bench_20270101.log` + `bench_*.py` / `verify_mamba_equiv.py` | 性能与等价性实测（可复跑） |
| `CHANGE_DIFF_20270101.patch` | `b4ceb3f..84cfdf5` 完整 diff |
| `git_status.txt` / `head_sha.txt` / `git_log.txt` / `git_refs.txt` / `tracked_file_count.txt` | git 状态取证 |
| `luohan-code-20270101-all.bundle` | 对象自足交接包（完整历史 424 commits） |
