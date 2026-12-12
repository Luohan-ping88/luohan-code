---
name: pl5-cloud-coverage
description: 在 F:\cloud\luohan-code 执行回归测试覆盖补齐，含近 10 天提交审查、定向 coverage、缺口补测、O-8 生产写入隔离、coverage_task 日报与 API 推送对齐。当用户要求补齐回归覆盖、排查测试缺口或执行每日 coverage 任务时使用。不用于 F:\PL5，不用于生产逻辑迭代。
---

# PL5 云端回归测试覆盖补齐

目标：审查近期并入 main 的非文档提交，找出测试缺口并补齐回归测试，附覆盖率前后证据与日报。
只补测试，不主动改生产逻辑；发现生产缺陷可修，但必须单独提交并附前后证据。

## 0. 硬约束（任何步骤之前）

1. 第一步 `cd F:\cloud\luohan-code` 并 `git rev-parse --show-toplevel`，输出必须是
   `F:/cloud/luohan-code` 且 exit 0；否则停止全部代码操作，报告写"环境不可用"+证据。
2. **禁止读取/修改/创建/删除 `F:\PL5`**，禁止在该目录执行 git。不得用其他目录代替。
3. 提交前必须 `python scripts/guard/workdir_boundary.py`，`ok=true` 才允许提交。
4. 运行态产物（`data/`、`models/`、`logs/` 的日循环输出）保持工作区脏状态，**不随测试提交入库**；
   推送时只显式列出测试与报告文件。
5. 开工先记录基线：`git fetch origin main`，确认 `HEAD == origin/main` 并记下短 SHA 作为
   覆盖率基线测量 commit；并发进程可能推进 origin/main，推送前必须重新 fetch。

## 1. 审查提交找缺口

- `git log --since="<10 天前>" --date=short --pretty=format:"%h|%ad|%s"`，剔除 `docs(...)`、
  `test(...)`、`chore` 纯配置提交，逐个确认剩余提交是否有对应测试。
- 优先看：**新增函数、异常分支、降级路径、handler/调度接线**。生产函数自带部分测试时，
  用 coverage 找它没盖到的分支，而不是默认"已有测试=无缺口"。
- 接线类改动同时检查**测试隔离隐患**：既有用例若会真实调用新接线（如写生产文件的
  `refit_default()`），必须在夹具层默认 monkeypatch 隔离，再单独写接线契约用例。
- 参考前一日 `docs/reports/coverage_task_*.md` 的遗留项，避免重复劳动。

## 2. 定向 coverage 测量

- 口径：pytest + pytest-cov，`--cov=src --cov-report=term-missing:skip-covered`，语句覆盖率；
  只跑相关测试文件，**不跑全量长耗时套件**，未采集全仓覆盖率如实写明。
- 坑：`--cov=src.core.models.<module>` 会 "No data collected"，必须用目录级 `--cov=src` 再
  从输出里取目标模块行。
- 记录基线 commit 与补测后 commit 各自的模块覆盖率、missing 行号区间；
  大模块整模块百分比可能不变，用 missing 区间的消失证明目标分支已覆盖。

## 3. 补测规范

- 断言**真实行为契约与具体值**（返回值、reason 字符串、日志关键子串、文件是否落盘、
  调用次数、complete_task vs fail_task），禁止只断言"不抛错"。
- 不得修改生产逻辑迁就测试。夹具 monkeypatch 只替换外部写路径与重型依赖。
- O-8 生产零写入：所有会触达生产 `data/`、`models/`、`logs/` 的路径必须隔离；
  跑完看哨兵行 `【O-8 生产零写入哨兵】硬失败项 0`，非 0 不得提交。
- 闸门类补测配**阴性对照**（真正违规仍判失败）；降级路径断言"告警且主链仍完成"。

## 4. 验证（全过才提交）

1. 相关测试文件全量 `python -m pytest <files> -q`，记录通过数与用时。
2. O-8 哨兵硬失败 0。
3. `python -m ruff check <改动文件>` → All checks passed。
4. `python scripts/guard/workdir_boundary.py` → `ok=true`。

## 5. 报告与提交推送

- 报告 `docs/reports/coverage_task_YYYY-MM-DD.md`（Asia/Shanghai 日期），六节固定结构，
  模板见 [references/report-template.md](references/report-template.md)；
  当日已有同名报告则追加"当日追加"节。数据缺失写"未采集"，禁止编造。
- 提交信息中文、含覆盖点与验证数字；测试与报告可分两个提交。
- HTTPS `git push` 不可用（凭据交互失败、无 SSH 私钥、无 gh）：改用 GitHub 接口
  `push_files`（owner `Luohan-ping88`、repo `luohan-code`、branch `main`），
  文件内容用字面多行字符串传入，只列测试与报告文件。
- 推送后必须对齐并验证：
  1. `git fetch origin main`（网络抖动时 5–20s 间隔重试）；
  2. `git reset --soft origin/main`，再 `git add` 推送过的文件使 index 同步；
  3. `git diff origin/main -- <推送文件>` 无实际差异、`HEAD == origin/main`；
  4. **重跑测试与 ruff**，确认 API 写入未损坏内容（发现转写错误时按 diff 修正重推）。
- 报告中的自身提交 SHA 去绝对化：写"远端 HEAD 以 `git rev-parse origin/main` 实测为准"。

## 6. 遗留与复用

- 报告末节列未覆盖遗留（历史分支、重型夹具需求、未跑全量套件），次日优先承接。
- 新出现的坑（测量口径、隔离点、推送故障）写回本技能，形成可复用经验。
