# 推送与合并记录 · 2027-01-01 夜轮（合并与收口）

> 本轮只做**合并、文档与归档**，不改任何行为逻辑。代码轨内容全部来自 `eng/quality-20270101`，
> 研究轨内容全部来自 `research/radical-eve-20270101`，合并提交本身不含任何代码改动。

## 1. 基线与分支（动手前复核）

| 项 | 值 |
|---|---|
| 远端 `main`（`git ls-remote origin refs/heads/main`） | `b4ceb3fe9eb64eaac31c1fcd55d471f7dcce624d`（与本地 `main` 逐字一致） |
| 落地轨分支 | `eng/quality-20270101` → **`84cfdf56393a8abc7e81d42975a6f0e7b3474b42`** |
| 探索轨分支 | `research/radical-eve-20270101` → **`47296f17e7a07cc92b64ba6c16b297c5fd5a37a4`** |
| 取分支方式 | 按精确 refspec 从各自 bundle 取，避免两个 bundle 的 `main` 互相覆盖（见 §2） |
| 两分支共同 merge-base | `b4ceb3fe9eb64eaac31c1fcd55d471f7dcce624d`（均为基线直接子提交，无交叉历史） |

## 2. 取分支命令（精确 refspec）

```bash
git fetch /home/trae/pl5-archive/2027-01-01/engineering/luohan-code-20270101-all.bundle \
    refs/heads/eng/quality-20270101:refs/heads/eng/quality-20270101
git fetch /home/trae/pl5-archive/2027-01-01/research/branch.bundle \
    refs/heads/research/radical-eve-20270101:refs/heads/research/radical-eve-20270101
```

两条 `git rev-parse` 回读分别得 `84cfdf5…`、`47296f1…`，与交接值一致。

## 3. 合并提交

| # | 合并提交 | 父 | 分支 | 变更 | 冲突 |
|---|---|---|---|---|---|
| 1 | **`3846eac`** | `b4ceb3f` + `84cfdf5` | `eng/quality-20270101` | `src/core/models/mamba_predictor.py`（+27/−13）、`tests/unit/test_mamba_forward_equivalence.py`（新增 184 行） | 0 |
| 2 | **`75eedce`** | `3846eac` + `47296f1` | `research/radical-eve-20270101` | `deliverables/radical_eve_20270101/` 29 份（docs 4 / code 7 / data 1 / results 17），纯增量 | 0 |

两次均 `git merge --no-ff`，未 rebase、未 force、未改写任何既有历史；因两分支文件集完全不相交
（代码/测试 vs `deliverables/` 研究包），**冲突 0**，未触发口径裁决（"代码取落地轨、研究与文档取探索轨"本无需动用）。

## 4. 合并后门禁实测（本轮实际执行，非引用）

环境：`/home/trae/venv-pl5-312/bin/python`（Python 3.12.14 / numpy 2.5.3 / scipy 1.18.0 / pytest 9.1.1 / ruff 0.17.6）。
日志原样归档在 `deliverables/archive/2027-01-01/engineering/gates/`。

| # | 门禁 | 命令 | 结果 | 实际数字 |
|---|---|---|---|---|
| 1 | ruff（CI 口径） | `ruff check src scripts` | PASS | `All checks passed!`，rc=0 |
| 2 | ruff（合并改动文件） | `ruff check src/core/models/mamba_predictor.py tests/unit/test_mamba_forward_equivalence.py` | PASS | `All checks passed!`，rc=0 |
| 3 | big_file | `python scripts/lint/big_file_gate.py --check` | PASS | 阈值 4000；6 个监控文件 0 增长（`auto_scheduler_v8.py 6378` / 基线 6891 → −513，`enhanced_predictor.py 4673` → −36，`engineer.py 2265` → −14） |
| 4 | 宽泛 except 棘轮 | `python scripts/lint/check_no_new_broad_except.py --check` | **FAIL（基线既有红）** | 全树 **1848 > 1843（+5）**，rc=1；分项 `src 1283`（= 基线）、`monitor 89`（= 基线）、`scripts 476`（基线 471） |
| 5 | 运行态入库 | `python scripts/lint/runtime_vcs_gate.py --check` | PASS | **379 == 基线 379**（无新增路径） |
| 6 | 相关 pytest | `pytest tests/unit/{test_mamba_predictor,test_mamba_forward_equivalence,test_enhanced_predictor_pure,test_inference_stages_20261229,test_predictor}.py -q` | PASS | **394 passed**，68.42 s |
| 7 | 等价性回归锁 | `pytest tests/unit/test_mamba_forward_equivalence.py -q` | PASS | **15 passed**，13.15 s |
| 8 | 主链冒烟 | `pytest tests/e2e/test_full_pipeline.py -q` | PASS | **7 passed**，147.06 s（509 warnings） |
| 9 | 入口冒烟 | `python main.py --help`；`python -c "from src.app.auto_scheduler_v8 import AutoSchedulerV8"`；`python main.py status` | PASS | 三条 rc=0；`IMPORT_OK AutoSchedulerV8`；`status` 读到 `记录数量 7826`、最新期号 `2026351` |
| 10 | `pytest -m smoke` | `pytest -m smoke -q` | **不适用（rc=5）** | 仓库无 `smoke` 标记用例：采集 **5065 deselected / 0 selected**，rc=5 属"未选中任何用例"，非失败；故以第 8 项 `tests/e2e/test_full_pipeline.py` 作分钟级主链冒烟口径 |

### 4.1 第 4 项定性（与基线红项的关系）

- 合并后读数与落地轨归档 `GATES_20270101.md` 第 4 项**逐项一致**（1848 / 1843 / src 1283 / monitor 89 / scripts 476），
  即合并**未新增**任何宽泛 `except`。
- 该红项在基线 `b4ceb3f` 的纯净导出树（`git archive` → `/tmp/pl5-baseline-20270101`）里同样复现（落地轨已留痕 `gate_broad_except_pristine_baseline.log`），
  属**基线既有红**，本轮按边界不修（修它要走代码轨，超出"只做合并/文档"）。

### 4.2 第 10 项定性（`smoke` 标记与 O-8 哨兵）

- `pytest -m smoke` 在**基线纯净导出树**上同样返回 `rc=5`（采集 5050 deselected / 0 selected），
  与合并后 5065（+15 条新增等价性测试）之差即为本轮代码轨新增用例数 ⇒ 非合并引入。
- 该命令在合并树与基线树**都**触发同一条 O-8 哨兵读数：`[HARD] 新增文件 config/.secrets_salt (32B)` +
  `logs/cycle_sentinel.log`、`logs/pl5_guard.log` 两个 live 槽。根因：测试采集期导入 `tests/test_security.py`
  → `src/ai/security.py`（归档层，模块导入即持久化盐文件），与 `mamba_predictor` 改动及研究包**无任何调用关系**；
  该文件命中 `.gitignore:171`，合并后 `git status --short` 为空。证据：`gates/pytest_smoke_baseline.log`。

## 5. 推送状态：**未推送（本沙箱无凭据，按边界不接触）**

本轮**未执行** `git push`。无凭据的事实核查（只读命令）：

| 检查 | 实测 |
|---|---|
| `git config --get-all credential.helper` | 空（未配置任何凭据助手） |
| `env` 中 `GH_TOKEN` / `GITHUB_TOKEN` / `GIT_ASKPASS` / `SSH_AUTH_SOCK` | 均未设置 |
| `gh auth status` | `You are not logged into any GitHub hosts` |
| `~/.netrc`、`~/.git-credentials` | 均不存在 |

- 未配置 `credential.*`、未读取/写入任何 token 或 SSH 私钥、未尝试替代协议；`git config` 仅设置
  仓库级 `user.name=trae-agent` / `user.email=trae-agent@local`（提交身份，非凭据）。
- **推送由协调端执行**；推送完成后请回填下列两项（本文档不预写未知值）：

| 待回填项 | 值 |
|---|---|
| 推送后远端 `main` SHA | `待协调端回填` |
| 推送方式 / 结果 | `待协调端回填`（建议 `git push origin main`，本次为 `b4ceb3f..75eedce` 的可 fast-forward 追加） |

## 6. 交接产物

| 产物 | 路径 | 校验 |
|---|---|---|
| 自足 bundle（本轮收口） | `/home/trae/pl5-archive/2027-01-01/engineering/main-20270101-all.bundle` | `git bundle create --all`；空目录克隆校验日志见共享归档 `/home/trae/pl5-archive/2027-01-01/engineering/BUNDLE_VERIFY_MAIN_20270101.log`（不入库，避免日志记录 HEAD 造成的自引用循环） |
| 日循环运行报告与对账 | `deliverables/archive/2027-01-01/daily_loop/`（20 份） | 与共享归档逐字节一致（`ARCHIVE_META.txt` 有 sha256） |
| 门禁原始日志 | `deliverables/archive/2027-01-01/engineering/gates/` | 本轮实测原样落盘 |

## 7. 回滚点

- 合并前基线：`b4ceb3fe9eb64eaac31c1fcd55d471f7dcce624d`
- 撤销研究轨：`git revert -m 1 75eedce`；撤销落地轨：`git revert -m 1 3846eac`
- 代码回滚最小面：`git revert 84cfdf5`（仅 `mamba_predictor.py` 一处性能改动，无数据迁移）
