# PL5 自主迭代 Playbook（命令与模板）

## A. 固定命令

健康检查（只读）：

```powershell
python .trae/skills/pl5-autonomous-solver/scripts/daily_evidence.py   # 含 trigger watchdog 段
python scripts/guard/cycle_trigger_watchdog.py   # 退出码 3 = 触发器失效（01:10 后仍无 start）
```

2026-12-14 起生效：Task Scheduler Operational 日志已开启（`IsEnabled=True`），
触发器丢失/未触发可从事件日志取证；`PL5_Cloud_DailyCycle` 已重建（每日 01:00、
`StartWhenAvailable`、8h 上限），当天 07:56 手动补跑。

当日 ERROR 聚合（注意 `-CaseSensitive`，否则 `src.core.utils.errors` 会误命中）：

```powershell
$e = Select-String -Path logs\*.log -Pattern "YYYY-MM-DD .*\| (ERROR|CRITICAL) " -CaseSensitive
"error_hits=$($e.Count)"
$e | ForEach-Object { $_.Line } | ForEach-Object { $_.Substring(0,[Math]::Min(150,$_.Length)) }
```

WARNING 聚合 Top-N：

```powershell
$w = Select-String -Path logs\*.log -Pattern "YYYY-MM-DD .*\| WARNING  \|" -CaseSensitive
$w | ForEach-Object { ($_.Line -split '\|',3)[2].Trim() } |
  ForEach-Object { $_.Substring(0,[Math]::Min(95,$_.Length)) } |
  Group-Object | Sort-Object Count -Descending | Select-Object -First 12 |
  ForEach-Object { "[$($_.Count)] $($_.Name)" }
```

验证三件套：

```powershell
python -m pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py tests/e2e/test_full_pipeline.py -q
python -m ruff check <改动文件>
python scripts/lint/big_file_gate.py --check
python scripts/guard/workdir_boundary.py   # 必须 ok=true
```

提交（PowerShell 5，无 `&&`；消息文件 UTF-8 无 BOM）：

```powershell
[System.IO.File]::WriteAllText("F:\cloud\_sync\msg.txt", $msg, [System.Text.UTF8Encoding]::new($false))
git add <文件>
python scripts/guard/workdir_boundary.py
git commit -F F:\cloud\_sync\msg.txt
```

DNS 旁路推送 + 同步核验（git stderr 红字不代表失败，看 exit code）：

```powershell
$user = "Luohan-ping88"; $pair = "$user`:$env:GH_TOKEN"
$b64 = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($pair))
foreach ($ip in @("140.82.112.4","140.82.112.3","140.82.112.5")) {
  git -c http.curloptResolve=github.com:443:$ip -c http.version=HTTP/1.1 `
      -c "http.extraHeader=Authorization: Basic $b64" push origin main 2>&1
  $e = $LASTEXITCODE; "ip=$ip exit=$e"
  if ($e -eq 0) { break }
  Start-Sleep -Seconds 20
}
git rev-list --left-right --count origin/main...HEAD   # 必须 0 0
```

全部 IP 失败时：改用 GitHub 接口写入并 `fetch` 对齐，报告记录原因，下次优先补推。

## B. 报告固定 7 节

`docs/reports/scheduled_task_bf3b2c9a_YYYY-MM-DD.md`（Asia/Shanghai 当日；无代码改动也要提交）：

1. 触发时间、完成时间、总耗时、执行状态（无打点写"未采集"）。
2. 按顺序的实际步骤与关键命令，**第 0 步必须是工作目录校验结果**。
3. 测试明细：套件、通过/失败/跳过数；覆盖率测量 commit 与行覆盖率、棘轮基线
   （45.15% @ `022b743`）；未跑/未采集必须写原因。
4. 提交清单：SHA、时间、文件数、行数、摘要。
5. 关键指标前后对比（含日循环 total、训练占比、归档期数、ud 覆盖、告警条数）。
6. 发现的问题、失败原因分类（代码/环境/权限/超时/数据缺失）、遗留项。
7. 与 PL5_Cloud_DailyCycle 当日对照：是否启动、是否完成、训练/推理/预测是否形成、
   邮件与监督报告产物（文件名+字节数+时间）、归档对账。

当日报告已存在时追加"当日追加"节并单独提交，不覆盖旧内容。
推送前 `git check-ignore -v <报告路径>`，exit 1 表示未被忽略。

## C. 已固化的基线事实（不要重复踩坑）

- `_KNOWN_ARCHIVE_HOLES` 10 期（2026190/2026202/2026203/2026224/2026233/2026320–2026324）
  均存在于 `data/raw/pl5_history.txt`，是真实永久丢失，禁止估算回填；新增内部断号
  由 `should_fail_reconcile` 判 FAIL，已知基线不阻断。
- 归档来源是 `logs/pre_sale_prediction.json`（`source=precomputed_reuse`），不是
  `final_prediction.json`；`uncertainty_detail` 缺失时用 `summary_from_record` 兜底重算。
- M2 影子 `degenerate_shadow`（影子臂≡基线）仅 WARNING；fallback/contract_failure 仍 ERROR。
- 融合 R-N4 min-floor：identity 透传（final≡anchor）豁免；真实采纳 sub-floor 仍 fail-closed。
- 校准矩阵：`reconcile_archive` 对账后自动 `refit_default()`；TTL 默认 14 天，
  仅 5 位置全就绪才覆盖旧文件。校准只服务 `cal_top8_*` 置信口径，不改 top-k 排序。
- 训练约 2.7h、日循环约 4h 均属可接受（客户拍板），不要再提训练提速。
- P2-12 样本需 n≥2500 才复算（置换 5000 次、|corr|>2SE 且方向稳定）；之前不接门控、不调 rank。
- 全量 unit 最近一次完整结果 2026-12-04：3294 passed / 10 failed / 17 skipped，
  10 项为预存无关（feature_config / gate_api / o37 / o67 无 git / omission_pool）。

## D. 回复格式

结论先行 → 环境校验结果 → 问题根因 → 前后证据表 → 测试与护栏数字 → 提交 SHA →
日循环当日对照 → 剩余项 → 诚实声明（近 IID、信号上限、未改哪些数值）。
