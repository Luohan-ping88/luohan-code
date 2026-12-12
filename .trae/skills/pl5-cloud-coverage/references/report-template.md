# coverage_task 日报模板

保存为 `docs/reports/coverage_task_YYYY-MM-DD.md`（Asia/Shanghai 日期）。
六节固定结构；数据缺失写"未采集"，禁止编造。当日已有同名报告时追加"当日追加"节，不覆盖。

```markdown
# 云端仓库回归测试覆盖补齐（YYYY-MM-DD）

## 1. 工作目录校验结果

| 校验项 | 证据 | 结果 |
|---|---|---|
| 执行目录 | `cd F:\cloud\luohan-code` | 通过 |
| 仓库根 | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code` | 通过 |
| 分支基线 | 开工时 `HEAD == origin/main == <短SHA>`；推送后对齐为 `<短SHA>` | 通过 |
| 工作目录护栏 | `python scripts/guard/workdir_boundary.py` → `{"ok": true, ...}` | 通过 |

- 未读取、修改、创建、删除 `F:\PL5` 下任何文件；未在 `F:\PL5` 执行 git 命令。
- 未提交 `data/`、`models/`、`logs/` 运行态改动。

## 2. 审查的提交（<起止日期> 非文档提交）

| 提交 | 主题 | 对应测试 | 结论 |
|---|---|---|---|
| `<短SHA>` | <主题> | <测试文件与用例数，或"无"> | 已覆盖 / **有缺口 → 本轮补齐** / 无需测试 |

## 3. 覆盖率前后对比

- 工具口径：pytest + pytest-cov，`--cov=src --cov-report=term-missing:skip-covered`，语句覆盖率；
  仅定向跑相关用例，未跑全量长耗时套件。
- 基线测量 commit：`<短SHA>`（本轮开工 origin/main）。
- 补测后测量 commit：`<短SHA>`（本轮测试提交）。
- 测量用例集：`<测试文件列表>`。

| 文件 | 基线 | 补测后 | 说明 |
|---|---|---|---|
| `src/...` | NN%（N 语句，miss M） | NN%（N 语句，miss M） | 哪些行号区间从 missing 消除；大模块百分比不变时用 missing 区间佐证 |

## 4. 新增测试与结果

逐条列出新增用例：构造什么输入、命中哪个分支、断言哪些具体契约（返回值/reason/日志/落盘/调用次数）。
夹具隔离点单独说明（如 monkeypatch 生产写路径，消除 O-8 隐患）。

**执行结果**
- 相关文件合计 `N passed`，用时 Ns。
- O-8 生产零写入哨兵：`硬失败项 0`。
- `ruff check`：All checks passed。
- 是否修改生产逻辑（默认未修改）；若修复生产缺陷，附前后证据并注明单独提交 SHA。

## 5. 提交 SHA

- 测试提交：`<短SHA>` — <提交信息>（文件清单）。
- 推送方式：HTTPS 不可用，改用 GitHub 接口 `push_files` 写入，随后
  `git fetch origin main` + `git reset --soft origin/main` 对齐；
  对齐后 `git diff origin/main` 无实际差异，重跑测试通过。
- 本报告提交：远端 HEAD 以 `git rev-parse origin/main` 实测为准。

## 6. 未覆盖遗留项

1. <历史未覆盖分支与行号>。
2. <需重型夹具的接线/路径>。
3. 本轮仅定向 pytest + coverage，未执行全量长耗时套件，未采集全仓覆盖率。
```
