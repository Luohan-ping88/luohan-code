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
| 两个调度器同时触发 | 文件锁保证只有一个执行 |
| 心跳超过 26 小时未更新 | B 判定 `stale` 并发告警 |

## 验证清单

```bash
# 判定逻辑单测
python -m pytest tests/unit/test_cloud_schedule_policy.py -q

# 决策干跑（不执行日循环）
python scripts/cloud/guard_run.py --dry-run

# 健康检查（不告警）
python scripts/cloud/daily_healthcheck.py

# 指定时间复现 12-14 漏跑场景
python scripts/cloud/guard_run.py --dry-run --now 2026-12-14T09:00:00+08:00
```

## 回滚

```bash
sudo systemctl disable --now pl5-daily-cycle.timer
sudo rm /etc/systemd/system/pl5-daily-cycle.{service,timer}
sudo systemctl daemon-reload
```

代码侧无破坏性改动：新增文件全部是独立脚本与 workflow，删除即回到原状态；
`run_cloud_daily_cycle.py` 未修改。

## 本机与云端的执行权切换

迁移完成后必须只保留一个执行点，否则会双跑：

1. 云端 A 首次成功、心跳正常；
2. 再停用本机 Windows 任务 `PL5_Cloud_DailyCycle`；
3. 本机 Trae 的两个定时任务（`bf3b2c9a`、`b24238d5`）改为只做巡检/报告，不再作为唯一执行点。

顺序不能反：先启用云端并验证，再停本机。

## 未验证项（如实声明）

- 本次未在真实云主机上执行 `bootstrap.sh` / `install.sh`，仅在仓库内完成脚本与单测；
- 未配置真实 GitHub Secrets，方案 B 的邮件链路未端到端验证；
- `git pull --ff-only` 在"上一轮回写失败导致本地有未提交产物"时的行为，需在真机首次运行时观察日志。
