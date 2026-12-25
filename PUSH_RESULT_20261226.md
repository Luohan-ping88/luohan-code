# 推送结果记录（2026-12-25 轮次，执行于 2026-12-26）

## 结论：全部成功

- 认证复核：`gh auth status` 显示已登录 `Luohan-ping88`（`GH_TOKEN`，经 gh credential helper 提供，全程未暴露 token）。
- 工程提交：`main` 已 fast-forward 推送 `7a78f72..1c8c6ab`（4 个提交）。
- 探索提交：远端分支 `research/pl5-radical-20261225` 已存在且 SHA 与 bundle 完全一致（`208f95a`），本地已建立同名跟踪分支，推送结果为 `Everything up-to-date`；未合入 `main`。
- 未使用 merge / rebase / force push；未改写任何既有报告或归档。

## 时间

- 执行时间：2026-12-26T04:38:53+08:00 ～ 2026-12-26T04:40:26+08:00（Asia/Shanghai）
- 结果记录生成：2026-12-26T04:40:26+08:00

## 远端 SHA（git ls-remote）

| 引用 | 推送前 | 推送后 |
|---|---|---|
| `refs/heads/main` | `7a78f725dca99ec55f29ff85eb880dd168ef3a9b` | `1c8c6ab3a70aae3519feb86308397b3c62c6d0d0` |
| `refs/heads/research/pl5-radical-20261225` | `208f95a04d9de8e69c12a1f1f73309e706e80346` | `208f95a04d9de8e69c12a1f1f73309e706e80346` |

- 推送前核对：远端 `main` 与本地基线一致，均为 `7a78f725dca99ec55f29ff85eb880dd168ef3a9b`，无前进，继续执行。
- 推送后核对：远端 `main` = `1c8c6ab3a70aae3519feb86308397b3c62c6d0d0`；探索分支未变。

## 执行命令与结果

### 1. 认证复核

```bash
gh auth status
# → Logged in to github.com account Luohan-ping88 (GH_TOKEN)，active account: true
```

### 2. 克隆与基线确认

```bash
git -c credential.helper='!gh auth git-credential' clone \
  https://github.com/Luohan-ping88/luohan-code.git /workspace/push-20261225
cd /workspace/push-20261225
git config credential.helper '!gh auth git-credential'   # 仅本地仓库配置
git rev-parse main                                        # 7a78f725dca99ec55f29ff85eb880dd168ef3a9b
git ls-remote origin refs/heads/main refs/heads/research/pl5-radical-20261225
# 7a78f725dca99ec55f29ff85eb880dd168ef3a9b refs/heads/main
# 208f95a04d9de8e69c12a1f1f73309e706e80346 refs/heads/research/pl5-radical-20261225
```

### 3. 工程 bundle 校验、导入与 fast-forward

```bash
git bundle verify /home/trae/pl5-archive/2026-12-25/engineering/luohan-code-main-20261225-incremental.bundle
# 可以；需要 7a78f72；含 1c8c6ab refs/heads/main
git bundle list-heads /home/trae/pl5-archive/2026-12-25/engineering/luohan-code-main-20261225-incremental.bundle
# 1c8c6ab3a70aae3519feb86308397b3c62c6d0d0 refs/heads/main
git fetch /home/trae/pl5-archive/2026-12-25/engineering/luohan-code-main-20261225-incremental.bundle refs/heads/main:refs/tmp/eng
git merge-base --is-ancestor 7a78f725dca99ec55f29ff85eb880dd168ef3a9b refs/tmp/eng   # ANCESTOR_OK
git rev-list --reverse --parents 7a78f725dca99ec55f29ff85eb880dd168ef3a9b..refs/tmp/eng
# f07b01e -> 7a78f72
# 22971cb -> f07b01e
# 9759514 -> 22971cb
# 1c8c6ab -> 9759514   （单亲线性，无 merge 提交）
git merge --ff-only refs/tmp/eng
# Fast-forward 7a78f72..1c8c6ab
```

4 个提交：
- `f07b01e` feat(evaluation): 合入 gate_v2 分级验收原型（五类主张/三值/双轨道，默认关闭）
- `22971cb` refactor(app): 特征契约与任务图单点化，删除 5 份重复真相
- `9759514` chore(ci): 覆盖率门禁增加 per-file 棘轮并收敛宽泛 except 基线
- `1c8c6ab` docs(deliverables): 2026-12-25 夜间迭代报告与门控校准证据

### 4. 最小 smoke（推送前，于 ff 后工作树执行）

```bash
cd /workspace/push-20261225
PYTHONDONTWRITEBYTECODE=1 /home/trae/venv-pl5/bin/python - <<'PY'
import importlib
for m in ["main", "src.app.auto_scheduler_v8", "src.app.analyze_and_send", "src.core.evaluation.gate_v2"]:
    importlib.import_module(m)
from src.core.evaluation.gate_v2 import enabled
print("gate_v2.enabled() =", enabled())
PY
```

结果：
- `IMPORT_OK main`
- `IMPORT_OK src.app.auto_scheduler_v8`
- `IMPORT_OK src.app.analyze_and_send`
- `IMPORT_OK src.core.evaluation.gate_v2`
- `gate_v2.enabled() = False`
- 工作树干净（`git status --short` 无输出）
- 说明：首次用系统 `python3` 尝试时缺 `yaml/pandas/numpy`（`ModuleNotFoundError`），改用已存在的 `/home/trae/venv-pl5` 后全部通过。

### 5. 推送工程 main

```bash
git push origin main
# To https://github.com/Luohan-ping88/luohan-code.git
#    7a78f72..1c8c6ab  main -> main
# PUSH_EXIT=0
```

### 6. 探索 bundle 校验、分支建立与推送

```bash
git bundle verify /home/trae/pl5-archive/2026-12-25/research/pl5-radical-20261225.bundle
# 可以；需要 7a78f72；含 208f95a refs/heads/research/pl5-radical-20261225
git bundle list-heads /home/trae/pl5-archive/2026-12-25/research/pl5-radical-20261225.bundle
# 208f95a04d9de8e69c12a1f1f73309e706e80346 refs/heads/research/pl5-radical-20261225
git fetch /home/trae/pl5-archive/2026-12-25/research/pl5-radical-20261225.bundle \
  refs/heads/research/pl5-radical-20261225:refs/tmp/research
git log --oneline --parents 7a78f725dca99ec55f29ff85eb880dd168ef3a9b..refs/tmp/research
# 208f95a b95d0bc docs(radical-20261225): 记录 push 失败与 bundle+patch 零冲突重放验证
# b95d0bc 7a78f72 research(radical-20261225): 算法可压缩性/确定性微观状态/覆盖设计/在线训练四线探索
git merge-base --is-ancestor 7a78f725dca99ec55f29ff85eb880dd168ef3a9b refs/tmp/research   # BASE_OK
git branch -f research/pl5-radical-20261225 refs/tmp/research
git push -u origin research/pl5-radical-20261225
# Everything up-to-date
# 分支 'research/pl5-radical-20261225' 设置为跟踪 'origin/research/pl5-radical-20261225'。
# PUSH_EXIT=0
git merge-base --is-ancestor research/pl5-radical-20261225 main   # 非祖先 → 未合入 main
```

说明：远端该分支在本次执行前已存在，SHA（`208f95a`）与 bundle 分支头完全一致，故本次无需改动远端，`git push` 为 no-op；分支基点 `7a78f72`，两个提交 `b95d0bc`、`208f95a` 线性继承，未合入 `main`。

### 7. 收尾核对

```bash
git update-ref -d refs/tmp/eng
git update-ref -d refs/tmp/research
git rev-parse main research/pl5-radical-20261225
# 1c8c6ab3a70aae3519feb86308397b3c62c6d0d0
# 208f95a04d9de8e69c12a1f1f73309e706e80346
git ls-remote origin refs/heads/main refs/heads/research/pl5-radical-20261225
# 1c8c6ab3a70aae3519feb86308397b3c62c6d0d0 refs/heads/main
# 208f95a04d9de8e69c12a1f1f73309e706e80346 refs/heads/research/pl5-radical-20261225
```

## 失败原因

- 无。本轮无认证失败、无远端前进、无 push 拒绝。
- 历史参照：2026-12-25 当晚推送失败原因为子代理沙箱无 GitHub 写凭据（`could not read Username`），本轮在团队助理环境用已登录的 gh credential helper 完成，未获取或写入任何凭据/token。

## 安全声明

- 本记录不含任何 token、cookie、SMTP 口令或 `.env` 内容。
- 凭据仅通过 `gh auth git-credential` 临时作为 git credential helper 使用，未写入日志、文件或 URL。
- 未触碰本地 `F:\PL5`，未启动日循环，未改写既有报告。
