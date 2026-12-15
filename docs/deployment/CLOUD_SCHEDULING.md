# 云端定时执行部署（方案 A + B）

## 背景

此前日循环只在本机 Windows 计划任务上跑，存在结构性缺陷：

- `WakeToRun=False`：睡眠不会唤醒；
- `LogonType=Interactive` + 未配置自动登录：重启停在登录界面就不跑；
- 2026-12-14 实测 `StartWhenAvailable=True` 未真正补跑，最终靠 07:56 人工补跑。

目标：执行落在云端，代码以 `Luohan-ping88/luohan-code` 为准，本机只做查看。

## 架构

```
方案 A（主执行，云主机常开）
  systemd timer 01:00 Asia/Shanghai
    └─ run_cycle.sh
         ├─ git pull --ff-only
         ├─ guard_run.py      幂等 + 补跑判定 + 文件锁
         ├─ run_cloud_daily_cycle.py
         ├─ heartbeat.py      写 data/archive/cloud_cycle_heartbeat.json
         ├─ publish_results.sh 回写 data/ models/ docs/reports/
         └─ 失败 → daily_healthcheck.py --alert

方案 B（兜底，GitHub Actions）
  cron 17:20 UTC（= 次日 01:20 Asia/Shanghai）
    └─ daily_healthcheck.py --alert --max-age-hours 26
         读心跳 → 断档/失败就发告警并让 job 变红
```

B 不跑训练，只判定。原因是单轮约 4 小时，托管运行器不适合承担，费用也会超额度。

## 方案 A：云主机部署

前置：Ubuntu 22.04/24.04 或 Debian 12，能出网访问 GitHub 与数据源。

```bash
# 1) 拉代码（放到任意目录，下文以 /opt/luohan-code 为例）
git clone https://github.com/Luohan-ping88/luohan-code.git /opt/luohan-code
cd /opt/luohan-code

# 2) 初始化（装系统依赖、建 .venv-cloud、装锁定依赖）
bash scripts/deploy/cloud/bootstrap.sh

# 3) 配置邮件凭据（与主程序同一套环境变量）
sudo tee -a /etc/environment >/dev/null <<'EOF'
PL5_EMAIL=发件邮箱
PL5_AUTH_CODE=邮箱授权码
PL5_RECIPIENT=收件邮箱
EOF

# 4) 安装并启用定时器（Persistent=true 保证关机期间漏掉的轮次开机补跑）
bash scripts/deploy/cloud/install.sh

# 5) 立即试跑一轮
sudo systemctl start pl5-daily-cycle.service
journalctl -u pl5-daily-cycle.service -n 100 --no-pager
```

可选环境变量（方案 A）：

| 变量 | 作用 | 默认 |
|---|---|---|
| `PL5_PYTHON` | 指定解释器 | `.venv-cloud/bin/python`，缺失回退 `python3` |
| `PL5_GIT_TOKEN` | 回写推送用 token | 未设置则用本机 git 凭据 |
| `PL5_GIT_REPO` | 推送目标仓库 | `Luohan-ping88/luohan-code` |
| `PL5_SMTP_SERVER` / `PL5_SMTP_PORT` | 告警 SMTP | `smtp.qq.com:465` |

## 方案 B：GitHub Actions 兜底

文件：[cloud-fallback.yml](file:///F:/cloud/luohan-code/.github/workflows/cloud-fallback.yml)

需要在仓库 Settings 配置：

| 类型 | 名称 | 必填 | 说明 |
|---|---|---|---|
| Secret | `PL5_EMAIL` | 是 | 发件邮箱 |
| Secret | `PL5_AUTH_CODE` | 是 | 邮箱授权码 |
| Secret | `PL5_RECIPIENT` | 是 | 收件邮箱 |
| Variable | `PL5_SMTP_SERVER` | 否 | 默认 `smtp.qq.com` |
| Variable | `PL5_SMTP_PORT` | 否 | 默认 `465` |

启用前提：**方案 A 至少成功跑过一次并提交心跳**，否则 B 会如实告警"无记录"。
可先在 Actions 页面用 `Run workflow` 手动触发验证。

## 关键行为（已用单测锁定）

| 场景 | 行为 |
|---|---|
| 当天已成功跑完 | 再触发时跳过，不重复跑 |
| 当天已开跑但失败 | 不自动重跑（单轮 4 小时），但返回失败码让 unit 变红并告警 |
| 已过 01:30 当天仍无记录 | 立即补跑（对应 2026-12-14 场景） |
| 两个调度器同时触发 | 文件锁保证只有一个执行（锁文件写 1 字节占位，Windows 下也能锁） |
| 心跳 `enabled=false` | 视为"云端未启用"，不告警（避免 Actions 每日误报 no_history） |
| 心跳 26 小时未更新 | B 判定 `stale` 并发告警 |

### 退出码（run_cycle.sh）

| 码 | 含义 | 触发条件 |
|---|---|---|
| 0 | 全部正常 | — |
| 1 | 日循环失败 | guard_run 返回非 0 |
| 2 | 心跳写入失败 | 心跳文件未能生成 |
| 3 | 产物回写失败 | 护栏 / commit / push 失败 |
| 4 | 代码拉取失败 | `git pull --ff-only` 失败 |

任一阶段失败都会让 unit 变红，并在同一轮发出告警（正文附带 `cycle/heartbeat/publish/pull` 明细）。

## 已执行的本地验证（2026-12-15）

| 项 | 命令 | 结果 |
|---|---|---|
| 判定/补跑/锁/失败传播/退出码/告警 fail-safe | `pytest tests/unit/test_cloud_{schedule_policy,exit_code,healthcheck_gate,guard_run}.py -q` | **47 passed** |
| 首轮心跳门控 | `python scripts/cloud/daily_healthcheck.py` | `cloud_not_enabled`，退出 0，不误报 |
| 12-14 漏跑复现 | `python scripts/cloud/guard_run.py --dry-run --now 2026-12-14T05:00:00+08:00` | `missed_today`，会补跑 |
| 幂等 | 集成测试连续两次调用 | 第二次 `already_started_today`，历史不增加 |
| 退出码合成 | `python scripts/cloud/exit_code.py --publish 1 --text` | `3 产物回写失败` |

集成测试用桩入口（stub 日循环）在临时仓库里真实走完"子进程 + 文件 + 锁 + 历史"路径，
但**没有**执行真实的 4 小时日循环。

## 必须由客户提供或操作（我无法代办）

| # | 事项 | 具体内容 |
|---|---|---|
| 1 | 云主机 | 地址 / 系统 / 登录方式；建议 4 核 8GB、Ubuntu 22.04+、磁盘 ≥ 20GB、可出网 |
| 2 | Actions Secrets | `PL5_EMAIL`、`PL5_AUTH_CODE`、`PL5_RECIPIENT`（必填）；Variables `PL5_SMTP_SERVER`、`PL5_SMTP_PORT`（可选） |
| 3 | SMTP 凭证 | 发件邮箱 + 授权码（不是登录密码），需允许 SMTP_SSL 465 |
| 4 | `PL5_GIT_TOKEN` | 细粒度 PAT，仅限本仓库，`Contents: Read and write`；不要给 admin 权限 |
| 5 | 仓库写入许可 | 确认允许云端提交 `data/ models/ docs/reports/` 到 main（或改为 PR 模式） |
| 6 | 数据源出网 | 云端需能访问日循环抓取的数据源域名 |

就绪前心跳保持 `enabled=false`，方案 B 不会告警；这属于"尚未启用"，不是故障。

## 回滚

```bash
sudo systemctl disable --now pl5-daily-cycle.timer
sudo rm /etc/systemd/system/pl5-daily-cycle.{service,timer}
sudo systemctl daemon-reload
```

代码侧无破坏性改动：新增文件全部是独立脚本与 workflow，删除即回到原状态；
`run_cloud_daily_cycle.py` 未修改。

## 上线顺序（不能颠倒）

1. 云端执行 `bootstrap.sh`，配置环境变量，再执行 `install.sh`；
2. 手动 `systemctl start pl5-daily-cycle.service` 跑一轮，确认心跳 `enabled=true` 且 `exit_code=0`；
3. 配置 Actions Secrets，手动触发一次 workflow，确认告警链路符合预期；
4. 以上验证通过后，再停用本机 Windows 任务 `PL5_Cloud_DailyCycle`；
5. 本机 Trae 任务 `bf3b2c9a`、`b24238d5` 改为巡检与报告。

顺序不能反：先启用云端并验证，再停本机，否则会双跑。

