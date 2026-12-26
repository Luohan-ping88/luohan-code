# 无写凭据场景：patch / bundle 重放说明（2026-12-26）

本轮 `git push` 因环境无 GitHub 写凭据而受阻（`GIT_TERMINAL_PROMPT=0` 下 dry-run 即失败），
按约束未 force push、未改写历史。以下产物可把 `closeout/2026-12-26` 原样搬到任意有凭据的环境。

## 产物

| 文件 | 内容 |
|---|---|
| `closeout-2026-12-26.patch` | 基于 `1c8c6ab` 的两提交补丁序列（`git format-patch 1c8c6ab..HEAD`）：代码 + 交付文档 |
| `luohan-code-closeout-2026-12-26.bundle` | 含 `main @ 1c8c6ab` 与 `closeout/2026-12-26`（代码 505273a + 交付文档）的完整历史 bundle |

## 重放（二选一）

### A. bundle（推荐，保留提交信息与分支）

```bash
git bundle verify luohan-code-closeout-2026-12-26.bundle
git fetch /path/to/luohan-code-closeout-2026-12-26.bundle \
  'refs/heads/*:refs/heads/*'
git switch closeout/2026-12-26           # 已在最新交付提交
# 确认 main 未分叉后可快进（本轮未执行）：
git switch main && git merge --ff-only closeout/2026-12-26
```

### B. patch（只要改动，不要提交历史）

```bash
git switch -c closeout/2026-12-26 1c8c6ab
git am /path/to/closeout-2026-12-26.patch
```

## 已做过的重放验证（本机实测）

在 `/tmp/replay-pl5` 新建空仓库、只从 bundle fetch、再 `git am` 补丁：

- `git bundle verify`：通过（「这个归档包记录一个完整历史」）；
- `git am`：零冲突应用成功；
- **树哈希一致**：重放后 `HEAD^{tree}` 与源仓库 `closeout/2026-12-26^{tree}` 相同 ⇒ 内容逐字节等价。

> 重放提交 sha 不同（作者时间不同），但 tree 相同，故 `git diff` 为空、可直接推送。

## 推送前置检查（有凭据后）

```bash
git fetch origin
git merge-base --is-ancestor 1c8c6ab origin/main && echo "可快进"
GIT_TERMINAL_PROMPT=0 git push origin closeout/2026-12-26
# 无分叉时：
git switch main && git merge --ff-only closeout/2026-12-26 && git push origin main
```

不要使用 `--force`。
