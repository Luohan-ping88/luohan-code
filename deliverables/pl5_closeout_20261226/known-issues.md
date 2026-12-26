# Known Issues / 环境差异记录（2026-12-26）

本文件只记录**无法在本轮闭环、或闭环后仍需持续注意**的事项；31 条既有红灯已全部修复，
没有使用版本条件跳过，因此不存在「已知红测试」条目。

## 1. 环境与依赖

| 项 | 实测 | 项目声明 / 锁定 | 影响与处置 |
|---|---|---|---|
| Python | 3.13.5（`/home/trae/venv-pl5`） | 3.10–3.12（CI 固定 3.12） | 全部用例在该解释器通过；语义未使用 3.12 之后的特性。上 CI 前建议再用 3.12 跑一次全量 |
| pandas | 3.0.5 | 历史锁定 2.3.3 | 本轮 4 类红灯直接来自 3.0 语义变化（`corr().values` 只读、timedelta `fillna`、`select_dtypes` 含 timedelta、字符串 dtype 为 `str`）。修复均写成**跨版本等价**，2.3.3 下行为不变 |
| numpy | 2.5.1 | 2.5.1 | 一致 |
| pytest | 9.1.0 | — | 一致使用；`-o addopts=""` 用于避开 `-v` 噪声 |

若后续把 pandas 锁回 2.3.3：本轮 4 处修复仍成立（`to_numpy(copy=True)` 在 2.x 同样可写；
`select_dtypes` 反推 dtype 集合与旧实现逐版本等价；`isetitem` 在 1.5+ 可用；
`object`/`str` 断言同时接受两种 dtype）。

## 2. SMTP 真投递：受阻（非缺陷）

- 环境不存在任何有效邮箱配置（`PL5_EMAIL` / `PL5_AUTH_CODE` / `config/email_config*.json`
  均缺失；仅探测存在性，未读取内容）；
- 已用本地捕获服务器完成**真实 SMTP 协议**端到端验证（连接/认证/MAIL/RCPT/DATA/中文主题/
  双段正文/535 与连接失败负路径）；
- 因此**没有 message-id**。拿到有效配置后，用 `EmailSender.send_report` 真投一次并回填
  `logs/` 中的 message-id 即可闭环该子项；测试无需改动。

## 3. GitHub 写凭据：受阻（非缺陷）

- `git push --dry-run` 失败（无凭据）；未 force push、未改历史；
- 已导出 `closeout-2026-12-26.patch` 与 `luohan-code-closeout-2026-12-26.bundle`，
  在具备凭据的环境按 `replay.md` 重放后可 `--ff-only` 快进 main（当前 main 未分叉）。

## 4. gate_v2 双写的已知边界

- `enforce` 模式是**预留位**，当前与 `shadow` 同行为（只记录），不要据此认为 gate_v2 已接管；
- 每条记录显式写 `decision_authority="legacy"` / `applied=false`，看板不得把 gate_v2 裁决当作已生效；
- 影子日志按行追加，`max_records_per_run` 默认 200（单次评估）；**尚未做轮转/压缩**，
  长期运行需纳入日志治理（下一轮建议）；
- 影子记录依赖旧 block 的 `n` 与 `delta_nll`；若某策略缺 `proper_scoring`，该策略静默跳过
  （不臆造证据），属预期行为；
- 分歧原因码是稳定字符串（`v2_underpowered_not_hold` / `v2_has_power_to_reject` /
  `v2_stricter_alpha` / `v2_conflict` / `agree*`），新增组合会落到 `unmapped` 并需补登记。

## 5. 分支现状（只读结论）

- 140 个分支中 64 个与 main **无共同祖先**（历史孤立快照），`ahead` 数字不代表可合并内容；
- 62 个已分叉分支含生产代码改动但从未合并，建议先归档（patch/tar）再弃用；
- 12 个已合并分支可直接删除；`research/*` 两个分支保留评审；
- 本轮**未删除任何分支、未改写历史**，处置动作留待负责人确认。

## 6. 其它注意

- `.gitattributes` 新增 `*.bat text eol=crlf`：Linux/CI 检出后 `.bat` 为 CRLF；
  若本地工作区已有 LF 的 `.bat`，需 `git rm --cached` + 重新检出（本轮已在云端副本执行）；
- `models/feature_config_v9.json` 新增 `pl5_morphology`（`enabled:false` 候选组）：
  **未过 walk-forward 三门不得置 true**；`use_config=False` 路径已把它列入
  `NO_CONFIG_EXCLUDED`，避免静默启用改变特征列数；
- `scripts/daily_check.py` 的 git 解析新增 POSIX 绝对位兜底（`/usr/bin/git` 等），
  Windows 计划任务行为不变。
